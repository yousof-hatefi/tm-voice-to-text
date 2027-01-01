//! Offline speech-to-text for the desktop widget (replaces asr_engine.js).
//! Same command line and JSON protocol as the Node.js original.
use std::io::{BufRead, Write};
use std::path::{Path, PathBuf};
use std::time::Instant;

use half::f16;
use ort::environment::Environment;
use ort::session::{builder::GraphOptimizationLevel, Session};
use ort::value::Tensor;
use serde_json::{json, Value};
use tmvoice::core::{self, MelConfig};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

const MODEL: &str = "shenava-32m-v5_ctc_fixed2005_len_att70_13_fp16_full_io_embedded.onnx";

struct Engine {
    model_dir: PathBuf,
    mel: MelConfig,
    filters: Vec<Vec<f64>>,
    tokens: Vec<String>,
    blank: usize,
    session: Option<Session>,
}

fn read_json(path: &Path) -> Result<Value> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(serde_json::from_str(&text)?)
}

fn read_pcm(path: &str) -> Result<Vec<f32>> {
    let raw = std::fs::read(path)?;
    if raw.len() < 4 {
        return Err("empty audio".into());
    }
    Ok(raw
        .chunks_exact(4)
        .map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]]))
        .collect())
}

/// `ORT_DYLIB_PATH`, else a copy next to the executable, else (not on Windows)
/// the system search.
fn init_runtime() -> Result<Environment> {
    let name = if cfg!(windows) {
        "onnxruntime.dll"
    } else if cfg!(target_os = "macos") {
        "libonnxruntime.dylib"
    } else {
        "libonnxruntime.so"
    };
    let path = std::env::var_os("ORT_DYLIB_PATH")
        .map(PathBuf::from)
        .or_else(|| {
            let p = std::env::current_exe().ok()?.with_file_name(name);
            p.is_file().then_some(p)
        })
        // Windows ships an outdated onnxruntime.dll in System32: never search for it there.
        .or_else(|| (!cfg!(windows)).then(|| name.into()))
        .ok_or("put onnxruntime.dll next to tmvoice-engine.exe or set ORT_DYLIB_PATH")?;
    Ok(ort::init_from(&path)?.build()?)
}

impl Engine {
    fn new() -> Result<Self> {
        let root = tmvoice::find_root().ok_or("app folder not found")?;
        let model_dir = root.join("app").join("models").join("shenava");
        let tok = read_json(&model_dir.join("tokens.json"))?;
        Ok(Engine {
            mel: MelConfig::from_json(&read_json(&model_dir.join("preprocessor.json"))?),
            filters: serde_json::from_value(read_json(
                &model_dir.join("mel_filters_slaney_80x257.json"),
            )?)?,
            tokens: serde_json::from_value(tok["tokens"].clone())?,
            blank: tok["blank_id"].as_u64().unwrap_or(1024) as usize,
            session: None,
            model_dir,
        })
    }

    fn load(&mut self) -> Result<()> {
        if self.session.is_none() {
            let env = init_runtime()?;
            let session = Session::builder(&env)?
                .with_optimization_level(GraphOptimizationLevel::All)
                .map_err(|e| e.to_string())?
                .commit_from_file(self.model_dir.join(MODEL))?;
            self.session = Some(session);
        }
        Ok(())
    }

    fn infer(&mut self, audio: &[f32]) -> Result<String> {
        let mel = core::log_mel(audio, &self.mel, &self.filters)?;
        let half: Vec<f16> = mel.features.iter().map(|&v| f16::from_f32(v)).collect();
        let input = Tensor::from_array(([1, self.mel.n_mels, self.mel.fixed_frames], half))?;
        let lens = Tensor::from_array(([1usize], vec![mel.frame_count as i64]))?;
        let session = self.session.as_mut().ok_or("model not loaded")?;
        let out = session
            .run(ort::inputs!["processed_signal" => input, "processed_signal_length" => lens])?;

        let logits = &out["logits"];
        let (shape, data): (_, Vec<f32>) = match logits.try_extract_tensor::<f16>() {
            Ok((s, d)) => (s, d.iter().map(|v| v.to_f32()).collect()),
            Err(_) => {
                let (s, d) = logits.try_extract_tensor::<f32>()?;
                (s, d.to_vec())
            }
        };
        let (max_steps, vocab) = (shape[1] as usize, shape[2] as usize);
        let encoded = out
            .get("encoded_lengths")
            .and_then(|v| {
                v.try_extract_tensor::<i64>()
                    .map(|(_, d)| d[0])
                    .or_else(|_| v.try_extract_tensor::<i32>().map(|(_, d)| i64::from(d[0])))
                    .ok()
            })
            .map_or(max_steps, |n| n.max(1) as usize);
        Ok(core::decode_ctc(
            &data,
            vocab,
            encoded.min(max_steps),
            &self.tokens,
            self.blank,
        ))
    }

    fn transcribe(&mut self, path: &str, lang: &str) -> Result<Value> {
        let pcm = read_pcm(path)?;
        let t0 = Instant::now();
        let duration = pcm.len() as f64 / core::SAMPLE_RATE as f64;
        let silent = core::is_silent(&pcm);
        let segs = if silent {
            Vec::new()
        } else {
            core::segment(&pcm, core::SAMPLE_RATE)
        };
        let mut text = String::new();
        let mut load_ms = 0;
        for seg in &segs {
            let audio = &pcm[seg.start..seg.end];
            if core::is_silent(audio) {
                continue;
            }
            if self.session.is_none() {
                let t = Instant::now();
                self.load()?;
                load_ms = t.elapsed().as_millis() as u64;
            }
            let part = self.infer(audio)?;
            text = core::merge_chunks(&text, &part, seg.overlap);
        }
        let text = core::collapse_spaces(&text);
        let total = t0.elapsed().as_millis() as u64;
        let asr = total.saturating_sub(load_ms);
        let mut out = json!({
            "ok": true,
            "words_count": text.split_whitespace().count(),
            "text": text,
            "lang": lang,
            "engine": core::ENGINE_NAME,
            "duration": (duration * 1000.0).round() / 1000.0,
            "rtf": if duration > 0.0 { (asr as f64 / duration / 1000.0 * 10000.0).round() / 10000.0 } else { 0.0 },
            "ms_total": total,
            "ms_load": load_ms,
            "ms_asr": asr,
            "segments": segs.len(),
        });
        if silent {
            out["silent"] = json!(true);
        }
        Ok(out)
    }
}

fn emit(v: &Value) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{v}");
    let _ = out.flush();
}

fn run() -> Result<()> {
    let (mut pcm, mut lang, mut daemon) = (None, String::from("fa"), false);
    let mut args = std::env::args().skip(1);
    while let Some(a) = args.next() {
        match a.as_str() {
            "--daemon" => daemon = true,
            "--pcm" => pcm = Some(args.next().ok_or("missing value for --pcm")?),
            "--lang" => lang = args.next().ok_or("missing value for --lang")?,
            other => return Err(format!("unknown argument: {other}").into()),
        }
    }
    let mut engine = Engine::new()?;
    if !daemon {
        emit(&engine.transcribe(&pcm.ok_or("--pcm is required")?, &lang)?);
        return Ok(());
    }
    engine.load()?;
    emit(&json!({"ready": true}));
    for line in std::io::stdin().lock().lines() {
        let Ok(msg) = serde_json::from_str::<Value>(&line?) else {
            continue;
        };
        let Some(path) = msg["pcm"].as_str() else {
            continue;
        };
        match engine.transcribe(path, &lang) {
            Ok(v) => emit(&v),
            Err(e) => emit(&json!({"ok": false, "error": e.to_string()})),
        }
    }
    Ok(())
}

fn main() {
    if let Err(e) = run() {
        emit(&json!({"ok": false, "error": e.to_string()}));
        std::process::exit(1);
    }
}
