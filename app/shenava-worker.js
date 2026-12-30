/*
 * Shenava Rizeh 32M recognition worker for the offline web app.
 *
 * Loads ONNX Runtime Web (WASM, single thread) and the shared pure-JS core,
 * fetches the local model + tokenizer + mel filters once, and transcribes
 * 16 kHz mono float32 PCM sent by the page.
 *
 * Protocol (page -> worker):
 *   { type: "warm" }
 *   { type: "transcribe", id, pcm: Float32Array }
 * Worker -> page:
 *   { type: "stage", stage: "model" }
 *   { type: "progress", id, done, total }
 *   { type: "result", id, text, duration, rtf, segments, silent, ms_total, ms_load, ms_asr }
 *   { type: "error", id, error }
 */
'use strict';

importScripts('vendor/ort/ort.wasm.min.js', 'shenava-core.js');

const MODEL_DIR = new URL('models/shenava/', self.location.href).href;
const ORT_DIR = new URL('vendor/ort/', self.location.href).href;
const MODEL_FILE = 'shenava-32m-v5_ctc_fixed2005_len_att70_13_fp16_full_io_embedded.onnx';

ort.env.logLevel = 'error';
ort.env.wasm.wasmPaths = ORT_DIR;
ort.env.wasm.numThreads = 1;
ort.env.wasm.simd = true;
ort.env.wasm.proxy = false;

let enginePromise = null;
let sessionPromise = null;
let assetsPromise = null;

async function fetchJson(name) {
  const r = await fetch(new URL(name, MODEL_DIR));
  if (!r.ok) throw new Error(`${name}: ${r.status} ${r.statusText}`);
  return r.json();
}

function getAssets() {
  if (!assetsPromise) {
    assetsPromise = Promise.all([
      fetchJson('tokens.json'),
      fetchJson('preprocessor.json'),
      fetchJson('mel_filters_slaney_80x257.json'),
    ]).then(([tokens, preprocessor, melFilters]) => ({ tokens, preprocessor, melFilters }));
    assetsPromise.catch(() => { assetsPromise = null; });
  }
  return assetsPromise;
}

function getSession() {
  if (!sessionPromise) {
    sessionPromise = (async () => {
      postMessage({ type: 'stage', stage: 'model' });
      const r = await fetch(new URL(MODEL_FILE, MODEL_DIR));
      if (!r.ok) throw new Error(`model: ${r.status} ${r.statusText}`);
      const buf = await r.arrayBuffer();
      return ort.InferenceSession.create(buf, {
        executionProviders: ['wasm'],
        graphOptimizationLevel: 'all',
      });
    })();
    sessionPromise.catch(() => { sessionPromise = null; });
  }
  return sessionPromise;
}

function getEngine() {
  if (!enginePromise) {
    enginePromise = (async () => {
      const assets = await getAssets();
      return ShenavaCore.createEngine({
        ort,
        tokens: assets.tokens,
        preprocessor: assets.preprocessor,
        melFilters: assets.melFilters,
        loadSession: getSession,
      });
    })();
    enginePromise.catch(() => { enginePromise = null; });
  }
  return enginePromise;
}

self.onmessage = async (ev) => {
  const m = ev.data || {};
  if (m.type === 'warm') {
    try {
      await getEngine();
      await getSession();
    } catch (err) {
      // A real transcription will retry and report the error to the page.
    }
    return;
  }
  if (m.type !== 'transcribe') return;
  const id = m.id;
  try {
    const engine = await getEngine();
    const pcm = m.pcm instanceof Float32Array ? m.pcm : new Float32Array(m.pcm || []);
    const res = await engine.transcribe(pcm, {
      onProgress: (p) => postMessage({ type: 'progress', id, done: p.done, total: p.total }),
    });
    postMessage({
      type: 'result',
      id,
      text: res.text || '',
      duration: res.duration || 0,
      rtf: res.rtf || 0,
      segments: res.segments || 0,
      silent: !!res.silent,
      ms_total: res.ms_total || 0,
      ms_load: res.ms_load || 0,
      ms_asr: res.ms_asr || 0,
    });
  } catch (err) {
    postMessage({ type: 'error', id, error: String((err && err.message) || err) });
  }
};
