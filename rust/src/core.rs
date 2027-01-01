//! Port of `app/shenava-core.js`: log-mel front-end, segmentation, greedy CTC
//! decoding and chunk merging. Precision mirrors the JavaScript original:
//! intermediate math in f64, stored arrays in f32.
use std::f64::consts::PI;
use std::sync::OnceLock;

use regex::Regex;

pub const SAMPLE_RATE: usize = 16000;
pub const ENGINE_NAME: &str = "Shenava Rizeh 32M";
pub const SILENCE_PEAK: f64 = 0.0015;
pub const MAX_SECONDS: f64 = 19.6;
pub const OVERLAP_SECONDS: f64 = 0.6;
pub const MIN_SECONDS: f64 = 6.0;

pub fn is_silent(pcm: &[f32]) -> bool {
    !pcm.iter().any(|v| f64::from(v.abs()) >= SILENCE_PEAK)
}

#[derive(Clone, Debug)]
pub struct MelConfig {
    pub n_fft: usize,
    pub win_length: usize,
    pub hop: usize,
    pub n_mels: usize,
    pub fixed_frames: usize,
    pub center_pad: usize,
    pub preemphasis: f64,
    pub guard: f64,
    pub periodic: bool,
}

impl MelConfig {
    pub fn from_json(v: &serde_json::Value) -> Self {
        let int = |k: &str, d: usize| v[k].as_u64().map_or(d, |x| x as usize);
        let n_fft = int("n_fft", 512);
        MelConfig {
            n_fft,
            win_length: int("win_length", 400),
            hop: int("hop_length", 160),
            n_mels: int("n_mels", 80),
            fixed_frames: int("fixed_frames", 2005),
            center_pad: int("center_pad", n_fft / 2),
            preemphasis: v["preemphasis"].as_f64().unwrap_or(0.97),
            guard: v["log_zero_guard_value"]
                .as_f64()
                .unwrap_or(5.960464477539063e-8),
            periodic: v["window"].as_str() == Some("hann_periodic_true"),
        }
    }
}

fn fft(re: &mut [f32], im: &mut [f32], cos: &[f32], sin: &[f32]) {
    let n = re.len();
    let mut j = 0;
    for i in 1..n {
        let mut bit = n >> 1;
        while j & bit != 0 {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if i < j {
            re.swap(i, j);
            im.swap(i, j);
        }
    }
    let mut len = 2;
    while len <= n {
        let half = len >> 1;
        let step = n / len;
        for i in (0..n).step_by(len) {
            for k in 0..half {
                let (wr, wi) = (f64::from(cos[k * step]), f64::from(sin[k * step]));
                let (a, b) = (i + k, i + k + half);
                let (ur, ui) = (f64::from(re[a]), f64::from(im[a]));
                let (br, bi) = (f64::from(re[b]), f64::from(im[b]));
                let (vr, vi) = (br * wr - bi * wi, br * wi + bi * wr);
                re[a] = (ur + vr) as f32;
                im[a] = (ui + vi) as f32;
                re[b] = (ur - vr) as f32;
                im[b] = (ui - vi) as f32;
            }
        }
        len <<= 1;
    }
}

fn reflect(mut index: isize, length: usize) -> usize {
    let length = length as isize;
    if length <= 1 {
        return 0;
    }
    while index < 0 || index >= length {
        if index < 0 {
            index = -index;
        }
        if index >= length {
            index = 2 * length - index - 2;
        }
    }
    index as usize
}

pub struct Mel {
    /// `[n_mels, fixed_frames]`, row-major.
    pub features: Vec<f32>,
    pub frame_count: usize,
}

/// 16 kHz mono PCM to log-mel features. `n_fft` must be a power of two.
pub fn log_mel(pcm: &[f32], c: &MelConfig, filters: &[Vec<f64>]) -> Result<Mel, String> {
    if filters.len() != c.n_mels {
        return Err("mel filters do not match n_mels".into());
    }
    let bins = c.n_fft / 2 + 1;
    let max_samples = (c.fixed_frames - 1) * c.hop;
    let pcm = &pcm[pcm.len().saturating_sub(max_samples)..];
    let frame_count = (pcm.len() / c.hop + 1).clamp(1, c.fixed_frames);
    let mut features = vec![0f32; c.n_mels * c.fixed_frames];

    let angle = |i: usize| -2.0 * PI * i as f64 / c.n_fft as f64;
    let cos: Vec<f32> = (0..c.n_fft / 2).map(|i| angle(i).cos() as f32).collect();
    let sin: Vec<f32> = (0..c.n_fft / 2).map(|i| angle(i).sin() as f32).collect();
    let denom = if c.periodic {
        c.win_length
    } else {
        (c.win_length - 1).max(1)
    } as f64;
    let hann: Vec<f32> = (0..c.win_length)
        .map(|i| (0.5 - 0.5 * (2.0 * PI * i as f64 / denom).cos()) as f32)
        .collect();

    let mut emph = vec![0f32; pcm.len().max(1)];
    if let Some(&first) = pcm.first() {
        emph[0] = first;
    }
    for i in 1..pcm.len() {
        emph[i] = (f64::from(pcm[i]) - c.preemphasis * f64::from(pcm[i - 1])) as f32;
    }

    let mut re = vec![0f32; c.n_fft];
    let mut im = vec![0f32; c.n_fft];
    let mut power = vec![0f32; bins];
    let offset = (c.n_fft - c.win_length) >> 1;
    for t in 0..frame_count {
        re.fill(0.0);
        im.fill(0.0);
        let start = (t * c.hop) as isize - c.center_pad as isize;
        for j in 0..c.win_length {
            let src = reflect(start + (offset + j) as isize, emph.len());
            re[offset + j] = (f64::from(emph[src]) * f64::from(hann[j])) as f32;
        }
        fft(&mut re, &mut im, &cos, &sin);
        for k in 0..bins {
            let (r, i) = (f64::from(re[k]), f64::from(im[k]));
            power[k] = (r * r + i * i) as f32;
        }
        for (m, f) in filters.iter().enumerate() {
            let energy: f64 = power.iter().zip(f).map(|(&p, &w)| f64::from(p) * w).sum();
            features[m * c.fixed_frames + t] = (energy + c.guard).ln() as f32;
        }
    }
    Ok(Mel {
        features,
        frame_count,
    })
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Segment {
    pub start: usize,
    pub end: usize,
    pub overlap: bool,
}

fn silence_cut(pcm: &[f32], sr: usize, min: usize, max: usize) -> Option<usize> {
    let frame = ((sr as f64 * 0.02).round() as usize).max(1);
    let count = pcm.len() / frame;
    if count < 2 {
        return None;
    }
    let rms: Vec<f32> = pcm
        .chunks_exact(frame)
        .map(|c| {
            let sum: f64 = c.iter().map(|&v| f64::from(v) * f64::from(v)).sum();
            (sum / frame as f64).sqrt() as f32
        })
        .collect();
    let peak = rms.iter().copied().fold(0f32, f32::max);
    let threshold = (f64::from(peak) * 0.08).max(0.003);
    let first = min / frame;
    let last = (count - 1).min(max.div_ceil(frame).saturating_sub(1));
    let mut run: Option<usize> = None;
    let mut best: Option<(usize, usize)> = None;
    for i in first..=last + 1 {
        if i <= last && f64::from(rms[i]) < threshold {
            run.get_or_insert(i);
        } else if let Some(s) = run.take() {
            if i - s >= 4 && best.is_none_or(|(a, b)| i - s > b - a) {
                best = Some((s, i));
            }
        }
    }
    let (s, e) = best?;
    let start = s * frame;
    let end = pcm.len().min(e * frame);
    Some(((start + end).div_ceil(2)).min(max).max(min))
}

/// Split into chunks of at most `MAX_SECONDS`, preferring cuts inside silence.
pub fn segment(pcm: &[f32], sr: usize) -> Vec<Segment> {
    let max = (MAX_SECONDS * sr as f64) as usize;
    let overlap = (max - 1).min((OVERLAP_SECONDS * sr as f64) as usize);
    let min = max.min((MIN_SECONDS * sr as f64) as usize);
    let total = pcm.len();
    let mut segs: Vec<Segment> = Vec::new();
    let mut start = 0;
    let push = |segs: &mut Vec<Segment>, start: usize, end: usize| {
        let overlap = segs.last().is_some_and(|p| start < p.end);
        segs.push(Segment {
            start,
            end,
            overlap,
        });
    };
    while start < total && segs.len() < 1000 {
        let mut end = total.min(start + max);
        if end >= total {
            push(&mut segs, start, total);
            break;
        }
        let from = (end - 1).min((start + sr / 2).max(start + min));
        let mut next = match silence_cut(pcm, sr, from, end) {
            Some(cut) if cut > start && cut < total => {
                end = cut;
                cut
            }
            _ => end - overlap,
        };
        push(&mut segs, start, end);
        if next <= start {
            next = end;
        }
        start = next;
    }
    segs
}

fn is_special(piece: &str) -> bool {
    piece.is_empty()
        || (piece.starts_with('<') && piece.ends_with('>'))
        || (piece.starts_with('[') && piece.ends_with(']'))
}

/// Greedy CTC decode of `steps` rows of `vocab` logits.
pub fn decode_ctc(
    logits: &[f32],
    vocab: usize,
    steps: usize,
    tokens: &[String],
    blank: usize,
) -> String {
    let mut prev = None;
    let mut text = String::new();
    for row in logits.chunks_exact(vocab).take(steps) {
        let mut best = 0;
        let mut best_val = f32::NEG_INFINITY;
        for (i, &v) in row.iter().enumerate() {
            if v > best_val {
                best_val = v;
                best = i;
            }
        }
        if best != blank && prev != Some(best) {
            if let Some(p) = tokens.get(best).filter(|p| !is_special(p)) {
                text.push_str(p);
            }
        }
        prev = Some(best);
    }
    collapse_spaces(&text.replace('\u{2581}', " "))
}

pub fn collapse_spaces(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn re(cell: &'static OnceLock<Regex>, pattern: &str) -> &'static Regex {
    cell.get_or_init(|| Regex::new(pattern).expect("valid regex"))
}

fn norm_word(word: &str) -> String {
    static STRIP: OnceLock<Regex> = OnceLock::new();
    re(
        &STRIP,
        r"[\x{200c}-\x{200f}\x{064b}-\x{065f}\x{0670}\x{0640}]|[^\p{L}\p{N}]",
    )
    .replace_all(word, "")
    .chars()
    .map(|c| match c {
        'ي' | 'ى' => 'ی',
        'ك' => 'ک',
        'ة' => 'ه',
        other => other,
    })
    .collect::<String>()
    .to_lowercase()
}

/// Join two chunk transcripts, dropping the repeated words of an overlap.
pub fn merge_chunks(prev: &str, next: &str, overlap: bool) -> String {
    let (prev, next) = (prev.trim(), next.trim());
    if prev.is_empty() {
        return next.to_string();
    }
    if next.is_empty() {
        return prev.to_string();
    }
    let joined = || format!("{prev} {next}");
    if !overlap {
        return joined();
    }
    let a: Vec<String> = prev
        .split_whitespace()
        .map(norm_word)
        .filter(|w| !w.is_empty())
        .collect();
    let raw: Vec<&str> = next.split_whitespace().collect();
    let b: Vec<(usize, String)> = raw
        .iter()
        .enumerate()
        .map(|(i, w)| (i, norm_word(w)))
        .filter(|(_, w)| !w.is_empty())
        .collect();
    let best = (1..=a.len().min(b.len())).rev().find(|&k| {
        a[a.len() - k..]
            .iter()
            .zip(&b[..k])
            .all(|(x, (_, y))| x == y)
    });
    let Some(k) = best else {
        return joined();
    };
    static TRAIL: OnceLock<Regex> = OnceLock::new();
    static ENDS: OnceLock<Regex> = OnceLock::new();
    let last = b[k - 1].0;
    let mut merged = prev.to_string();
    if let Some(t) = re(&TRAIL, r"[^\p{L}\p{N}]+$").find(raw[last]) {
        if !re(&ENDS, r"[^\p{L}\p{N}\s]$").is_match(&merged) {
            merged.push_str(t.as_str());
        }
    }
    let rest = if k >= b.len() {
        String::new()
    } else {
        raw[last + 1..].join(" ")
    };
    if rest.is_empty() {
        merged
    } else {
        format!("{merged} {rest}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(len: usize, hz: f64, amp: f64) -> Vec<f32> {
        (0..len)
            .map(|i| (amp * (2.0 * PI * hz * i as f64 / 16000.0).sin()) as f32)
            .collect()
    }

    #[test]
    fn ctc_drops_blanks_repeats_and_specials() {
        let tokens: Vec<String> = ["<blank>", "▁سلام", "▁دنیا", "<unk>", "!"]
            .map(String::from)
            .into();
        let ids = [0, 1, 1, 2, 0, 2, 4, 0];
        let mut logits = vec![0f32; ids.len() * 5];
        for (t, id) in ids.iter().enumerate() {
            logits[t * 5 + id] = 10.0;
        }
        assert_eq!(decode_ctc(&logits, 5, 8, &tokens, 0), "سلام دنیا دنیا!");
        assert_eq!(decode_ctc(&logits, 5, 3, &tokens, 0), "سلام");
    }

    #[test]
    fn segmentation_splits_at_silence() {
        let mut pcm = tone(30 * 16000, 220.0, 0.15);
        pcm[11 * 16000..12 * 16000].fill(0.0);
        let segs = segment(&pcm, 16000);
        assert!(segs.len() >= 2);
        let cut = segs[0].end as f64 / 16000.0;
        assert!(cut > 11.1 && cut < 12.0, "{cut}");
        assert_eq!(segs.last().unwrap().end, pcm.len());
    }

    #[test]
    fn segmentation_overlaps_continuous_speech() {
        let pcm = tone((27.3 * 16000.0) as usize, 180.0, 0.2);
        let segs = segment(&pcm, 16000);
        assert!(!segs[0].overlap && segs[1].overlap);
        assert!(segs[0].end > (18.5 * 16000.0) as usize);
        assert_eq!(segs.last().unwrap().end, pcm.len());
    }

    #[test]
    fn merging_removes_repeated_words() {
        assert_eq!(
            merge_chunks("سلام دنیا این یک تست است", "این یک تست است خوب بود", true),
            "سلام دنیا این یک تست است خوب بود"
        );
        assert_eq!(merge_chunks("یک دو", "سه چهار", false), "یک دو سه چهار");
        assert_eq!(merge_chunks("یک دو", "یک دو", true), "یک دو");
        assert_eq!(
            merge_chunks("سلام، دنیا! این تست است", "این تست است؛ خوب بود", true),
            "سلام، دنیا! این تست است؛ خوب بود"
        );
        assert_eq!(merge_chunks("", "شروع", true), "شروع");
    }

    #[test]
    fn silence_detection() {
        assert!(is_silent(&[0.0; 100]));
        assert!(!is_silent(&tone(100, 440.0, 0.2)));
    }
}
