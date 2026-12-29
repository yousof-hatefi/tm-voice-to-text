#!/usr/bin/env node
/*
 * Offline Persian speech-to-text engine for the desktop hotkey widget.
 *
 * Runs the official TinyASR WebAssembly build (single thread) inside Node.js,
 * so the hotkey path does not need a browser tab to be open. Audio input is a
 * raw mono float32 PCM stream at 16 kHz (little endian), prepared by
 * voice_hotkey.py from the microphone recording with numpy resampling.
 *
 * Usage:
 *   node asr_engine.js --pcm <file.f32> [--lang fa] [--words]
 *
 * Prints exactly one JSON object on stdout:
 *   {"ok":true,"text":"...","lang":"fa","duration":..,"rtf":..,"ms_total":..}
 *   {"ok":false,"error":"..."}   (exit code 1)
 *
 * TinyASR: https://github.com/dkaraush/tinyasr (GPL-3.0), (c) Telegram
 */
'use strict';

const fs = require('fs');
const path = require('path');
const zlib = require('zlib');

const ROOT = __dirname;
const APP = path.join(ROOT, 'app');
const DEFAULT_PATHS = {
  wasm_relaxed: path.join(APP, 'tinyasr-relaxed.wasm'),
  wasm_plain: path.join(APP, 'tinyasr.wasm'),
  model: path.join(APP, 'models', 'fa.tzf.gz'),
  vad: path.join(APP, 'models', 'silero_vad.onnx.gz'),
  para: path.join(APP, 'models', 'tinypar.tpar.gz'),
};
const BEAM = 1; // greedy, same as the official web demo (see index.html worker-src)
const CHUNK = 80000; // 5 s of 16 kHz audio per push, same as the official worker

function parseArgs(argv) {
  const opts = { lang: 'fa', pcm: '', words: false, langId: false, wasm: '', model: '', vad: '', para: '' };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) throw new Error('missing value for ' + a);
      return argv[++i];
    };
    if (a === '--pcm') opts.pcm = next();
    else if (a === '--lang') opts.lang = next();
    else if (a === '--wasm') opts.wasm = next();
    else if (a === '--model') opts.model = next();
    else if (a === '--vad') opts.vad = next();
    else if (a === '--para') opts.para = next();
    else if (a === '--words') opts.words = true;
    else if (a === '--help' || a === '-h') opts.help = true;
    else throw new Error('unknown argument: ' + a);
  }
  return opts;
}

function run(opts) {
  const t0 = performance.now();
  const pcmPath = opts.pcm;
  if (!pcmPath) throw new Error('--pcm is required');

  const raw = fs.readFileSync(pcmPath);
  const sampleCount = Math.floor(raw.byteLength / 4);
  if (sampleCount <= 0) throw new Error('empty audio');
  const pcm = new Float32Array(sampleCount);
  // copy exact bytes, independent of Node's Buffer pool alignment
  Buffer.from(pcm.buffer, pcm.byteOffset, sampleCount * 4).set(raw.subarray(0, sampleCount * 4));

  // Pick the relaxed-SIMD build when this CPU/V8 supports it, like the web demo.
  let wasmBytes = null;
  if (opts.wasm) {
    wasmBytes = fs.readFileSync(opts.wasm);
  } else {
    try {
      const relaxed = fs.readFileSync(DEFAULT_PATHS.wasm_relaxed);
      if (WebAssembly.validate(relaxed)) wasmBytes = relaxed;
    } catch (_) { /* fall through to the plain build */ }
    if (!wasmBytes) wasmBytes = fs.readFileSync(DEFAULT_PATHS.wasm_plain);
  }
  const instance = new WebAssembly.Instance(new WebAssembly.Module(wasmBytes), {
    env: { now: () => performance.now() / 1000 },
  });
  const x = instance.exports;
  if (!x.memory) throw new Error('wasm module has no memory export');
  const MEM = x.memory;
  const mem = () => new Uint8Array(MEM.buffer);
  const decoder = new TextDecoder();
  function str(p) {
    if (!p) return null;
    const m = mem();
    let e = p;
    while (m[e]) e++;
    return decoder.decode(m.slice(p, e));
  }
  function put(b) {
    const p = x.tinyasr_alloc(b.length);
    if (!p) throw new Error('wasm allocation failed');
    mem().set(b, p);
    return [p, b.length];
  }
  function free(block) { x.tinyasr_dealloc(block[0], block[1]); }
  function cstr(s) { return put(new TextEncoder().encode(s + '\0')); }
  function create(make, lang) {
    const l = cstr(lang || '');
    const err = x.tinyasr_alloc(512);
    mem()[err] = 0;
    let p, e;
    try {
      p = make(l[0], err, 512);
      e = str(err);
    } finally {
      free(l);
      x.tinyasr_dealloc(err, 512);
    }
    if (!p) throw new Error(e || 'could not start recognition');
    return p;
  }
  function withPcm(a, fn) {
    const p = x.tinyasr_alloc(a.length * 4);
    if (!p) throw new Error('wasm allocation failed');
    new Float32Array(MEM.buffer, p, a.length).set(a);
    try { return fn(p); } finally { x.tinyasr_dealloc(p, a.length * 4); }
  }

  const vad = new Uint8Array(zlib.gunzipSync(fs.readFileSync(opts.vad || DEFAULT_PATHS.vad)));
  let para = null;
  try {
    para = new Uint8Array(zlib.gunzipSync(fs.readFileSync(opts.para || DEFAULT_PATHS.para)));
  } catch (_) { para = null; } // punctuation model is optional, like in the web demo
  const modelBuf = zlib.gunzipSync(fs.readFileSync(opts.model || DEFAULT_PATHS.model));

  const tLoad0 = performance.now();
  const a = put(modelBuf);
  const v = put(vad);
  const err = x.tinyasr_alloc(256);
  let M, e;
  try {
    M = x.tinyasr_load(a[0], a[1], v[0], v[1], err, 256);
    e = str(err);
  } finally {
    free(a); free(v); x.tinyasr_dealloc(err, 256);
  }
  if (!M) throw new Error(e || 'could not load the speech model');
  if (para) {
    const pb = put(para);
    const pe = x.tinyasr_alloc(256);
    try { x.tinyasr_set_para(M, pb[0], pb[1], pe, 256); }
    finally { free(pb); x.tinyasr_dealloc(pe, 256); }
  }
  const tLoad1 = performance.now();

  const f = create((l, errp, n) => x.tinyasr_file_new(M, l, BEAM, errp, n), opts.lang);
  const all = [];
  const drain = () => {
    for (let r; (r = x.tinyasr_file_next(f));) {
      const words = JSON.parse(str(r));
      if (Array.isArray(words)) all.push(...words);
    }
  };
  const tAsr0 = performance.now();
  try {
    for (let off = 0; off < pcm.length; off += CHUNK) {
      const ch = pcm.subarray(off, Math.min(off + CHUNK, pcm.length));
      withPcm(ch, (p) => x.tinyasr_file_push(f, p, ch.length));
      drain();
    }
    x.tinyasr_file_finish(f);
    drain();
  } finally {
    try { x.tinyasr_file_free(f); } catch (_) { /* ignore */ }
  }
  const tAsr1 = performance.now();
  let text = '';
  for (let i = 0; i < all.length; i++) {
    const w = all[i];
    if (!w || typeof w.text !== 'string') continue;
    if (w.text === '\n' || w.text === '\n\n') text += w.text;
    else text += (i && !w.join ? ' ' : '') + w.text;
  }
  text = text.replace(/[ \t]+\n/g, '\n').trim();

  const duration = sampleCount / 16000;
  const msAsr = tAsr1 - tAsr0;
  const result = {
    ok: true,
    text,
    lang: opts.lang,
    duration: Number(duration.toFixed(3)),
    rtf: duration > 0 ? Number(((msAsr / 1000) / duration).toFixed(4)) : 0,
    ms_total: Math.round(tAsr1 - t0),
    ms_load: Math.round(tLoad1 - tLoad0),
    ms_asr: Math.round(msAsr),
    words_count: all.length,
  };
  if (opts.words) result.words = all;
  return result;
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
      'Usage: node asr_engine.js --pcm <raw-float32-16k-mono.f32> [--lang fa] [--words]\n' +
      'Optional: --wasm <file> --model <fa.tzf.gz> --vad <silero_vad.onnx.gz> --para <tinypar.tpar.gz>\n'
    );
    return;
  }
  let result;
  try {
    result = run(opts);
  } catch (err) {
    result = { ok: false, error: String((err && err.stack) || err) };
  }
  process.stdout.write(JSON.stringify(result) + '\n');
  if (!result.ok) process.exit(1);
}

main();
