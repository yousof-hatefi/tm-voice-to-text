#!/usr/bin/env node
/*
 * Offline Persian speech-to-text engine for the desktop widget.
 *
 * Runs Shenava Rizeh 32M (ONNX fp16, embedded weights) with ONNX Runtime Web
 * (WASM backend, single thread) inside Node.js, so the hotkey path does not
 * need a browser tab. Audio input is raw mono float32 PCM at 16 kHz (little
 * endian), prepared by voice_hotkey.py from the microphone recording.
 *
 * Usage:
 *   node asr_engine.js --pcm <file.f32> [--lang fa] [--model <onnx>]
 *
 * Prints exactly one JSON object on stdout:
 *   {"ok":true,"text":"...","lang":"fa","duration":..,"rtf":..,"ms_total":..}
 *   {"ok":false,"error":"..."}   (exit code 1)
 *
 * Shenava Rizeh: https://huggingface.co/Reza2kn/Shenava-Rizeh-v1.0-ONNX-fp16 (Apache-2.0)
 * ONNX Runtime:  https://github.com/microsoft/onnxruntime (MIT)
 */
'use strict';

const fs = require('fs');
const path = require('path');
const Module = require('module');
const { pathToFileURL } = require('url');
const core = require('./app/shenava-core.js');

const ROOT = __dirname;
const APP = path.join(ROOT, 'app');
const DEFAULT_PATHS = {
  vendor: path.join(APP, 'vendor', 'ort'),
  modelDir: path.join(APP, 'models', 'shenava'),
  model: path.join(APP, 'models', 'shenava', 'shenava-32m-v5_ctc_fixed2005_len_att70_13_fp16_full_io_embedded.onnx'),
  tokens: path.join(APP, 'models', 'shenava', 'tokens.json'),
  preprocessor: path.join(APP, 'models', 'shenava', 'preprocessor.json'),
  melFilters: path.join(APP, 'models', 'shenava', 'mel_filters_slaney_80x257.json'),
};

function parseArgs(argv) {
  const opts = { pcm: '', lang: 'fa', model: '', tokens: '', preprocessor: '', melFilters: '', help: false };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) throw new Error('missing value for ' + a);
      return argv[++i];
    };
    if (a === '--pcm') opts.pcm = next();
    else if (a === '--lang') opts.lang = next();
    else if (a === '--model') opts.model = next();
    else if (a === '--tokens') opts.tokens = next();
    else if (a === '--preprocessor') opts.preprocessor = next();
    else if (a === '--mel-filters') opts.melFilters = next();
    else if (a === '--help' || a === '-h') opts.help = true;
    else throw new Error('unknown argument: ' + a);
  }
  return opts;
}

function loadOrt(vendorDir) {
  // ort.wasm.min.js is a browser-style IIFE (var ort = ...), not a CommonJS
  // module. Compile it with a real filename so __dirname/require work.
  const file = path.join(vendorDir, 'ort.wasm.min.js');
  const src = fs.readFileSync(file, 'utf8');
  const mod = new Module(file, module);
  mod.filename = file;
  mod.paths = Module._nodeModulePaths(vendorDir);
  mod._compile(src + '\nmodule.exports = ort;', file);
  const ort = mod.exports;
  ort.env.logLevel = 'error';
  ort.env.wasm.wasmPaths = pathToFileURL(vendorDir + path.sep).href;
  ort.env.wasm.numThreads = 1;
  ort.env.wasm.simd = true;
  ort.env.wasm.proxy = false;
  return ort;
}

function readJson(file) {
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

async function run(opts) {
  const t0 = performance.now();
  if (!opts.pcm) throw new Error('--pcm is required');
  const raw = fs.readFileSync(opts.pcm);
  const sampleCount = Math.floor(raw.byteLength / 4);
  if (sampleCount <= 0) throw new Error('empty audio');
  const pcm = new Float32Array(sampleCount);
  // copy exact bytes, independent of Node's Buffer pool alignment
  Buffer.from(pcm.buffer, pcm.byteOffset, sampleCount * 4).set(raw.subarray(0, sampleCount * 4));

  const modelPath = opts.model || DEFAULT_PATHS.model;
  const tokenPath = opts.tokens || DEFAULT_PATHS.tokens;
  const preprocessorPath = opts.preprocessor || DEFAULT_PATHS.preprocessor;
  const melPath = opts.melFilters || DEFAULT_PATHS.melFilters;
  const [tokens, preprocessor, melFilters] = [
    readJson(tokenPath), readJson(preprocessorPath), readJson(melPath),
  ];
  const ort = loadOrt(DEFAULT_PATHS.vendor);

  // Run exactly one inference window at a time. The Node process is short-lived
  // (one recording per invocation), so the session loads once per call.
  const engine = core.createEngine({
    ort,
    tokens,
    preprocessor,
    melFilters,
    maxSeconds: core.DEFAULT_MAX_SECONDS,
    overlapSeconds: core.DEFAULT_OVERLAP_SECONDS,
    minSeconds: core.DEFAULT_MIN_SECONDS,
    loadSession: () => ort.InferenceSession.create(fs.readFileSync(modelPath), {
      executionProviders: ['wasm'],
      graphOptimizationLevel: 'all',
    }),
  });

  const result = await engine.transcribe(pcm);
  const duration = result.duration;
  const out = {
    ok: true,
    text: result.text,
    lang: opts.lang || 'fa',
    engine: core.ENGINE_NAME,
    duration: Number(duration.toFixed(3)),
    rtf: result.rtf,
    ms_total: Math.round(performance.now() - t0),
    ms_load: result.ms_load,
    ms_asr: result.ms_asr,
    ms_infer: result.ms_infer,
    ms_feature: result.ms_feature,
    ms_decode: result.ms_decode,
    segments: result.segments || 0,
    words_count: result.text ? result.text.split(/\s+/).filter(Boolean).length : 0,
  };
  if (result.silent) out.silent = true;
  return out;
}

function main() {
  let opts;
  try {
    opts = parseArgs(process.argv);
  } catch (err) {
    process.stdout.write(JSON.stringify({ ok: false, error: String((err && err.message) || err) }) + '\n');
    process.exit(2);
  }
  if (opts.help) {
    process.stdout.write(
      'Usage: node asr_engine.js --pcm <raw-float32-16k-mono.f32> [--lang fa]\n' +
      'Optional: --model <model.onnx> --tokens <tokens.json> --preprocessor <preprocessor.json> --mel-filters <mel.json>\n'
    );
    return;
  }
  run(opts).then((result) => {
    process.stdout.write(JSON.stringify(result) + '\n');
  }).catch((err) => {
    process.stdout.write(JSON.stringify({ ok: false, error: String((err && err.stack) || err) }) + '\n');
    process.exitCode = 1;
  });
}

if (require.main === module) main();
module.exports = { parseArgs, loadOrt, run };
