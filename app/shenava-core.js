/*
 * Shenava Rizeh 32M shared inference core for TM Voice to Text.
 *
 * Pure JavaScript (no dependencies) so the same code runs in:
 *   - Node.js (asr_engine.js for the desktop widget), and
 *   - the browser Web Worker of the offline web app.
 *
 * Includes NeMo-compatible log-mel feature extraction, 20-second window
 * segmentation with silence-aware splitting, greedy CTC decoding and chunk
 * text merging. The ONNX session itself is supplied by the caller.
 *
 * Model: Shenava-Rizeh-v1.0-ONNX-fp16 (Apache-2.0), see THIRD_PARTY_NOTICES.md
 */
(function (root, factory) {
  'use strict';
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.ShenavaCore = factory();
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const SAMPLE_RATE = 16000;
  const ENGINE_NAME = 'Shenava Rizeh 32M';
  const ENGINE_ID = 'shenava-rizeh-32m-v1.0-onnx-fp16';
  const SILENCE_PEAK = 0.0015;
  const DEFAULT_MAX_SECONDS = 19.6;
  const DEFAULT_OVERLAP_SECONDS = 0.6;
  const DEFAULT_MIN_SECONDS = 6;

  const _f32 = new Float32Array(1);
  const _u32 = new Uint32Array(_f32.buffer);

  /** IEEE-754 float32 -> float16 bits (round to nearest, ties to even). */
  function float32ToFloat16Bits(value) {
    _f32[0] = value;
    const x = _u32[0];
    const sign = (x >>> 16) & 0x8000;
    const exp = (x >>> 23) & 0xff;
    let mant = x & 0x007fffff;

    if (exp === 0xff) {
      // NaN (keep it quiet) or infinity
      return sign | 0x7c00 | (mant ? 0x0200 : 0);
    }
    if (exp === 0) return sign; // float32 subnormals underflow to zero in fp16

    const halfExp = exp - 112; // 127 - 15
    if (halfExp >= 31) return sign | 0x7c00; // overflow -> infinity
    if (halfExp <= 0) {
      const shift = 14 - halfExp;
      if (shift > 24) return sign;
      const m = mant | 0x00800000;
      let frac = m >>> shift;
      const rem = m & ((1 << shift) - 1);
      const halfway = 1 << (shift - 1);
      if (rem > halfway || (rem === halfway && (frac & 1))) frac += 1;
      return sign | (frac & 0x03ff) | (frac >= 0x0400 ? 0x0400 : 0);
    }

    const rem = mant & 0x1fff;
    let half = mant >>> 13;
    let h = (halfExp << 10) | half;
    if (rem > 0x1000 || (rem === 0x1000 && (half & 1))) h += 1;
    return sign | (h & 0x7fff);
  }

  /** float16 bits -> float32 number. */
  function float16BitsToFloat32(bits) {
    const sign = bits & 0x8000 ? -1 : 1;
    const exp = (bits >>> 10) & 0x1f;
    const frac = bits & 0x03ff;
    if (exp === 0) return sign * (frac / 1024) * Math.pow(2, -14);
    if (exp === 31) return frac ? NaN : sign * Infinity;
    return sign * (1 + frac / 1024) * Math.pow(2, exp - 15);
  }

  function toMonoFloat32(input) {
    if (input instanceof Float32Array) return input;
    if (input && input.buffer instanceof ArrayBuffer) return new Float32Array(input.buffer, input.byteOffset || 0, input.length || input.byteLength / 4);
    return Float32Array.from(input || []);
  }

  /** Linear-interpolation resampler for microphone / decoded audio. */
  function resampleLinear(input, fromRate, toRate) {
    input = toMonoFloat32(input);
    if (!fromRate || fromRate === toRate) return input.slice();
    const outLen = Math.max(1, Math.round(input.length * toRate / fromRate));
    const out = new Float32Array(outLen);
    const step = fromRate / toRate;
    for (let i = 0; i < outLen; i++) {
      const pos = i * step;
      const j = Math.floor(pos);
      const frac = pos - j;
      const a = input[Math.min(j, input.length - 1)];
      const b = input[Math.min(j + 1, input.length - 1)];
      out[i] = a + (b - a) * frac;
    }
    return out;
  }

  function isSilent(pcm, threshold) {
    const limit = threshold === undefined ? SILENCE_PEAK : threshold;
    if (!pcm || !pcm.length) return true;
    let peak = 0;
    for (let i = 0; i < pcm.length; i++) {
      const v = pcm[i] < 0 ? -pcm[i] : pcm[i];
      if (v > peak) {
        peak = v;
        if (peak >= limit) return false;
      }
    }
    return true;
  }

  // -------------------------------------------------------------------------
  // log-mel front-end
  // -------------------------------------------------------------------------
  const _fftCache = new Map();

  function _fftPlan(nFft, winLength, periodic) {
    const key = nFft + ':' + winLength + ':' + (periodic ? 'p' : 'np');
    let plan = _fftCache.get(key);
    if (plan) return plan;
    const cos = new Float32Array(nFft / 2);
    const sin = new Float32Array(nFft / 2);
    for (let i = 0; i < nFft / 2; i++) {
      cos[i] = Math.cos(-2 * Math.PI * i / nFft);
      sin[i] = Math.sin(-2 * Math.PI * i / nFft);
    }
    const hann = new Float32Array(winLength);
    const denom = periodic ? winLength : Math.max(1, winLength - 1);
    for (let i = 0; i < winLength; i++) hann[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / denom);
    plan = { cos, sin, hann };
    _fftCache.set(key, plan);
    return plan;
  }

  function _fftInPlace(re, im, cos, sin) {
    const n = re.length;
    let j = 0;
    for (let i = 1; i < n; i++) {
      let bit = n >> 1;
      for (; j & bit; bit >>= 1) j ^= bit;
      j ^= bit;
      if (i < j) {
        let t = re[i]; re[i] = re[j]; re[j] = t;
        t = im[i]; im[i] = im[j]; im[j] = t;
      }
    }
    for (let len = 2; len <= n; len <<= 1) {
      const half = len >> 1;
      const step = n / len;
      for (let i = 0; i < n; i += len) {
        for (let k = 0; k < half; k++) {
          const idx = k * step;
          const wr = cos[idx], wi = sin[idx];
          const a = i + k, b = a + half;
          const ur = re[a], ui = im[a];
          const vr = re[b] * wr - im[b] * wi;
          const vi = re[b] * wi + im[b] * wr;
          re[a] = ur + vr; im[a] = ui + vi;
          re[b] = ur - vr; im[b] = ui - vi;
        }
      }
    }
  }

  function _reflectIndex(index, length) {
    if (length <= 1) return 0;
    while (index < 0 || index >= length) {
      if (index < 0) index = -index;
      if (index >= length) index = 2 * length - index - 2;
    }
    return index;
  }

  /**
   * PCM (16 kHz mono float32) -> log-mel features [n_mels, fixed_frames].
   * Follows Shenava's preprocessor.json / NeMo AudioToMelSpectrogramPreprocessor.
   */
  function pcmToLogMel(pcm, preprocessor, melFilters) {
    pcm = toMonoFloat32(pcm);
    const cfg = preprocessor || {};
    const sr = cfg.sample_rate || SAMPLE_RATE;
    const nFft = cfg.n_fft || 512;
    const winLength = cfg.win_length || 400;
    const hop = cfg.hop_length || 160;
    const nMels = cfg.n_mels || 80;
    const fixedFrames = cfg.fixed_frames || 2005;
    const centerPad = cfg.center_pad === undefined ? nFft >> 1 : cfg.center_pad;
    const preemphasis = cfg.preemphasis === undefined ? 0.97 : cfg.preemphasis;
    const guard = cfg.log_zero_guard_value === undefined ? 5.960464477539063e-8 : cfg.log_zero_guard_value;
    const periodic = cfg.window === 'hann_periodic_true';
    const filters = melFilters || [];
    if (filters.length !== nMels) throw new Error('mel filters do not match n_mels');

    const maxSamples = (fixedFrames - 1) * hop;
    if (pcm.length > maxSamples) pcm = pcm.subarray(pcm.length - maxSamples);
    const frameCount = Math.max(1, Math.min(fixedFrames, Math.floor(pcm.length / hop) + 1));
    const features = new Float32Array(nMels * fixedFrames);
    const plan = _fftPlan(nFft, winLength, periodic);

    // pre-emphasis over the whole clip (NeMo order: preemphasis -> STFT)
    const emphasized = new Float32Array(Math.max(1, pcm.length));
    if (pcm.length) emphasized[0] = pcm[0];
    for (let i = 1; i < pcm.length; i++) emphasized[i] = pcm[i] - preemphasis * pcm[i - 1];

    const re = new Float32Array(nFft);
    const im = new Float32Array(nFft);
    const windowOffset = (nFft - winLength) >> 1;
    const bins = nFft / 2 + 1;
    const power = new Float32Array(bins);
    const filterRows = Array.isArray(filters[0]) ? filters : null;

    for (let t = 0; t < frameCount; t++) {
      re.fill(0);
      im.fill(0);
      const frameStart = t * hop - centerPad;
      // Window sits offset inside the centred FFT frame.
      for (let j = 0; j < winLength; j++) {
        const src = _reflectIndex(frameStart + windowOffset + j, emphasized.length);
        re[windowOffset + j] = emphasized[src] * plan.hann[j];
      }
      _fftInPlace(re, im, plan.cos, plan.sin);
      for (let k = 0; k < bins; k++) power[k] = re[k] * re[k] + im[k] * im[k];
      for (let m = 0; m < nMels; m++) {
        const f = filterRows ? filterRows[m] : filters[m];
        let energy = 0;
        for (let k = 0; k < bins; k++) energy += power[k] * f[k];
        features[m * fixedFrames + t] = Math.log(energy + guard);
      }
    }
    return { features, frameCount, fixedFrames, n_mels: nMels };
  }

  // -------------------------------------------------------------------------
  // segmentation for long audio
  // -------------------------------------------------------------------------
  function _findSilenceCut(pcm, sr, minSample, maxSample) {
    const frameLen = Math.max(1, Math.round(sr * 0.02)); // 20 ms
    const frameCount = Math.floor(pcm.length / frameLen);
    if (frameCount < 2) return -1;
    const rms = new Float32Array(frameCount);
    let peakRms = 0;
    for (let i = 0; i < frameCount; i++) {
      let sum = 0;
      const off = i * frameLen;
      for (let j = 0; j < frameLen; j++) {
        const v = pcm[off + j];
        sum += v * v;
      }
      const r = Math.sqrt(sum / frameLen);
      rms[i] = r;
      if (r > peakRms) peakRms = r;
    }
    const threshold = Math.max(0.003, peakRms * 0.08);
    const firstFrame = Math.max(0, Math.floor(minSample / frameLen));
    const lastFrame = Math.min(frameCount - 1, Math.ceil(maxSample / frameLen) - 1);
    let runStart = -1;
    let best = null;
    for (let i = firstFrame; i <= lastFrame + 1; i++) {
      const silent = i <= lastFrame && rms[i] < threshold;
      if (silent) {
        if (runStart < 0) runStart = i;
      } else if (runStart >= 0) {
        const runEnd = i; // exclusive
        const len = runEnd - runStart;
        if (len >= 4 && (!best || len > best.len)) best = { start: runStart, end: runEnd, len };
        runStart = -1;
      }
    }
    if (!best) return -1;
    const startSample = best.start * frameLen;
    const endSample = Math.min(pcm.length, best.end * frameLen);
    const cut = Math.round((startSample + endSample) / 2);
    return Math.max(minSample, Math.min(maxSample, cut));
  }

  /**
   * Split long PCM into <= maxSeconds chunks. Prefers cutting at the middle of
   * a silence inside the window; otherwise falls back to overlapping chunks.
   */
  function segmentAudio(pcm, opts) {
    pcm = toMonoFloat32(pcm);
    const o = opts || {};
    const sr = o.sampleRate || SAMPLE_RATE;
    const maxSeconds = Math.max(1, o.maxSeconds || DEFAULT_MAX_SECONDS);
    const overlapSeconds = Math.max(0, o.overlapSeconds === undefined ? DEFAULT_OVERLAP_SECONDS : o.overlapSeconds);
    const minSeconds = Math.max(0, o.minSeconds === undefined ? DEFAULT_MIN_SECONDS : o.minSeconds);
    const maxSamples = Math.max(1, Math.floor(maxSeconds * sr));
    const overlapSamples = Math.min(maxSamples - 1, Math.floor(overlapSeconds * sr));
    const minSamples = Math.min(maxSamples, Math.floor(minSeconds * sr));
    const total = pcm.length;
    const segs = [];
    if (total === 0) return segs;

    let start = 0;
    let guard = 0;
    while (start < total && guard++ < 1000) {
      let end = Math.min(total, start + maxSamples);
      if (end >= total) {
        segs.push({ start, end: total, audio: pcm.subarray(start, total) });
        break;
      }
      // Look for a silence cut in the last part of the usable window.
      const searchFrom = Math.min(end - 1, Math.max(start + Math.floor(sr * 0.5), start + minSamples));
      const cut = _findSilenceCut(pcm, sr, searchFrom, end);
      let nextStart;
      if (cut > start && cut < total) {
        end = cut;
        nextStart = cut; // no overlap needed when we split at silence
      } else {
        nextStart = end - overlapSamples;
      }
      segs.push({ start, end, audio: pcm.subarray(start, end) });
      if (nextStart <= start) nextStart = end;
      start = nextStart;
    }
    return segs.map((s, i) => ({
      start: s.start,
      end: s.end,
      overlap: i > 0 && s.start < segs[i - 1].end,
      audio: s.audio,
    }));
  }

  // -------------------------------------------------------------------------
  // CTC greedy decoding
  // -------------------------------------------------------------------------
  function _isSpecialToken(piece) {
    return !piece || (piece.charCodeAt(0) === 60 && piece.charCodeAt(piece.length - 1) === 62) || // <...>
      (piece.charCodeAt(0) === 91 && piece.charCodeAt(piece.length - 1) === 93); // [...]
  }

  /**
   * Greedy CTC decode.
   * @param {{data: ArrayLike<number>, type?: string, dims: number[]}} logits [1, steps, vocab]
   * @param {{tokens: string[], blankId?: number, steps?: number}} opts
   */
  function decodeCtc(logits, opts) {
    const tokens = (opts && opts.tokens) || [];
    const blankId = opts && opts.blankId !== undefined ? opts.blankId : 1024;
    const dims = logits.dims || [1, 0, tokens.length];
    const vocab = dims[2] || tokens.length;
    const maxSteps = dims[1] || 0;
    const steps = Math.max(0, Math.min(maxSteps, opts && opts.steps !== undefined ? opts.steps : maxSteps));
    const raw = logits.data;
    // Newer runtimes (e.g. Node 26 / recent Chromium) may return Float16Array
    // with decoded values; older ones return Uint16Array of raw fp16 bits.
    const hasFloat16Array = typeof Float16Array !== 'undefined' && raw instanceof Float16Array;
    const isHalfBits = !hasFloat16Array && (logits.type === 'float16' || raw instanceof Uint16Array);
    let prev = -1;
    const pieces = [];
    const ids = [];
    for (let t = 0; t < steps; t++) {
      const base = t * vocab;
      let best = 0;
      let bestVal = -Infinity;
      for (let v = 0; v < vocab; v++) {
        const val = hasFloat16Array ? raw[base + v] : (isHalfBits ? float16BitsToFloat32(raw[base + v]) : raw[base + v]);
        if (val > bestVal) {
          bestVal = val;
          best = v;
        }
      }
      if (best !== blankId) {
        const piece = tokens[best] || '';
        if (best !== prev && !_isSpecialToken(piece)) {
          pieces.push(piece);
          ids.push(best);
        }
      }
      prev = best;
    }
    let text = pieces.join('').replace(/\u2581/g, ' ').replace(/\s+/g, ' ').trim();
    return { text, ids, pieces, steps };
  }

  // -------------------------------------------------------------------------
  // merging text from overlapping chunks
  // -------------------------------------------------------------------------
  function _normWord(word) {
    return String(word || '')
      .replace(/[\u200c\u200d\u200e\u200f\u064b-\u065f\u0670\u0640]/g, '')
      .replace(/[^\p{L}\p{N}]/gu, '')
      .replace(/[يى]/g, 'ی')
      .replace(/ك/g, 'ک')
      .replace(/ة/g, 'ه')
      .toLowerCase();
  }

  /**
   * Merge two consecutive chunk transcripts. When chunks overlap, the longest
   * matching suffix/prefix (ignoring punctuation and Arabic/Persian letter
   * variants) is removed from the second chunk.
   */
  function mergeChunkTexts(prevText, nextText, overlap) {
    const prev = String(prevText || '').trim();
    const next = String(nextText || '').trim();
    if (!prev) return next;
    if (!next) return prev;
    if (!overlap) return prev + ' ' + next;

    const prevRaw = prev.split(/\s+/);
    const nextRaw = next.split(/\s+/);
    const prevNorm = [];
    for (let i = 0; i < prevRaw.length; i++) {
      const n = _normWord(prevRaw[i]);
      if (n) prevNorm.push(n);
    }
    const nextNorm = [];
    const nextNormRawIndex = [];
    for (let i = 0; i < nextRaw.length; i++) {
      const n = _normWord(nextRaw[i]);
      if (n) {
        nextNorm.push(n);
        nextNormRawIndex.push(i);
      }
    }
    let bestK = 0;
    const maxK = Math.min(prevNorm.length, nextNorm.length);
    for (let k = 1; k <= maxK; k++) {
      let ok = true;
      for (let j = 0; j < k; j++) {
        if (prevNorm[prevNorm.length - k + j] !== nextNorm[j]) {
          ok = false;
          break;
        }
      }
      if (ok) bestK = k;
    }
    if (!bestK) return prev + ' ' + next;
    // Keep punctuation that belonged to the last matched word in the next chunk
    // (e.g. prev "... است" + next "است؛ خوب بود" -> "... است؛ خوب بود").
    const lastMatchedRaw = nextRaw[nextNormRawIndex[bestK - 1]];
    const trailMatch = lastMatchedRaw.match(/[^\p{L}\p{N}]+$/u);
    let merged = prev;
    if (trailMatch && !/[^\p{L}\p{N}\s]$/u.test(merged)) merged += trailMatch[0];
    if (bestK >= nextNorm.length) return merged;
    const cutRaw = nextNormRawIndex[bestK - 1] + 1;
    const rest = nextRaw.slice(cutRaw).join(' ').trim();
    return rest ? merged + ' ' + rest : merged;
  }

  // -------------------------------------------------------------------------
  // engine
  // -------------------------------------------------------------------------
  function _now() {
    if (typeof performance !== 'undefined' && performance.now) return performance.now();
    return Date.now();
  }

  /**
   * Create a lazy Shenava engine.
   *
   * @param {object} options
   *   ort          - ONNX Runtime namespace (Tensor, InferenceSession)
   *   loadSession  - async () => session (called once, only if audio is not silent)
   *   session      - optional already-created session
   *   tokens       - tokens.json object {tokens, blank_id}
   *   preprocessor - preprocessor.json object
   *   melFilters   - mel_filters_slaney_80x257.json array (80 x 257)
   *   maxSeconds / overlapSeconds / minSeconds - segmentation overrides
   */
  function createEngine(options) {
    const o = options || {};
    if (!o.ort) throw new Error('ONNX Runtime is required');
    const tokenData = Array.isArray(o.tokens) ? { tokens: o.tokens, blank_id: o.blankId === undefined ? 1024 : o.blankId } : (o.tokens || {});
    const tokens = tokenData.tokens || [];
    const blankId = tokenData.blank_id === undefined ? 1024 : tokenData.blank_id;
    const preprocessor = o.preprocessor || {};
    const melFilters = o.melFilters || [];
    const fixedFrames = preprocessor.fixed_frames || 2005;
    const nMels = preprocessor.n_mels || 80;
    const segOpts = {
      sampleRate: preprocessor.sample_rate || SAMPLE_RATE,
      maxSeconds: o.maxSeconds || DEFAULT_MAX_SECONDS,
      overlapSeconds: o.overlapSeconds === undefined ? DEFAULT_OVERLAP_SECONDS : o.overlapSeconds,
      minSeconds: o.minSeconds === undefined ? DEFAULT_MIN_SECONDS : o.minSeconds,
    };
    let sessionPromise = o.session || null;
    const stats = { loadMs: 0, featureMs: 0, inferMs: 0, decodeMs: 0 };

    async function getSession() {
      if (!sessionPromise) {
        if (typeof o.loadSession !== 'function') throw new Error('loadSession is required');
        const t0 = _now();
        sessionPromise = Promise.resolve().then(() => o.loadSession()).then((s) => {
          stats.loadMs += _now() - t0;
          return s;
        }).catch((err) => {
          sessionPromise = null;
          throw err;
        });
      }
      return sessionPromise;
    }

    async function inferWindow(session, audio) {
      const tFeat = _now();
      const mel = pcmToLogMel(audio, preprocessor, melFilters);
      const half = new Uint16Array(mel.features.length);
      for (let i = 0; i < mel.features.length; i++) half[i] = float32ToFloat16Bits(mel.features[i]);
      stats.featureMs += _now() - tFeat;

      const input = new o.ort.Tensor('float16', half, [1, nMels, fixedFrames]);
      const lens = new o.ort.Tensor('int64', BigInt64Array.from([BigInt(mel.frameCount)]), [1]);
      const tInfer = _now();
      const out = await session.run({ processed_signal: input, processed_signal_length: lens });
      stats.inferMs += _now() - tInfer;

      const logits = out.logits;
      const encodedRaw = out.encoded_lengths && out.encoded_lengths.data ? out.encoded_lengths.data[0] : undefined;
      const encoded = encodedRaw === undefined ? logits.dims[1] : Number(encodedRaw);
      const steps = Math.max(1, Math.min(Number(encoded), logits.dims[1]));
      const tDec = _now();
      const dec = decodeCtc(logits, { tokens, blankId, steps });
      stats.decodeMs += _now() - tDec;
      return { text: dec.text, ids: dec.ids, frameCount: mel.frameCount, steps };
    }

    /**
     * Transcribe 16 kHz mono float32 PCM. Long audio is segmented automatically.
     * @returns {Promise<{text:string, duration:number, segments:number, ...}>}
     */
    async function transcribe(audio, opts) {
      const t0 = _now();
      const pcm = toMonoFloat32(audio);
      const run = opts || {};
      const duration = pcm.length / segOpts.sampleRate;
      const baseStats = { loadMs: stats.loadMs, featureMs: stats.featureMs, inferMs: stats.inferMs, decodeMs: stats.decodeMs };
      const localStats = { loadMs: 0, featureMs: 0, inferMs: 0, decodeMs: 0 };
      const snapshot = () => ({ loadMs: stats.loadMs, featureMs: stats.featureMs, inferMs: stats.inferMs, decodeMs: stats.decodeMs });
      if (!pcm.length || isSilent(pcm)) {
        const ms = Math.round(_now() - t0);
        return {
          text: '', duration, segments: 0, rtf: 0, ms_total: ms, ms_load: 0, ms_asr: 0,
          ms_feature: 0, ms_infer: 0, ms_decode: 0, engine: ENGINE_ID, silent: true,
        };
      }
      const segs = segmentAudio(pcm, {
        sampleRate: segOpts.sampleRate,
        maxSeconds: run.maxSeconds || segOpts.maxSeconds,
        overlapSeconds: run.overlapSeconds === undefined ? segOpts.overlapSeconds : run.overlapSeconds,
        minSeconds: run.minSeconds === undefined ? segOpts.minSeconds : run.minSeconds,
      });
      let text = '';
      let prevText = '';
      let speechSegments = 0;
      let stepsTotal = 0;
      const details = [];
      for (let i = 0; i < segs.length; i++) {
        const seg = segs[i];
        if (isSilent(seg.audio)) {
          details.push({ start: seg.start, end: seg.end, overlap: seg.overlap, text: '', skipped: true });
          if (typeof run.onProgress === 'function') run.onProgress({ done: i + 1, total: segs.length, text });
          continue;
        }
        const session = await getSession();
        if (!speechSegments) {
          // Record load time attributed to the first active chunk.
          localStats.loadMs += stats.loadMs - baseStats.loadMs;
        }
        const result = await inferWindow(session, seg.audio);
        speechSegments += 1;
        stepsTotal += result.steps;
        details.push({ start: seg.start, end: seg.end, overlap: seg.overlap, text: result.text });
        prevText = text;
        text = mergeChunkTexts(text, result.text, seg.overlap);
        if (typeof run.onProgress === 'function') run.onProgress({ done: i + 1, total: segs.length, text });
      }
      const msTotal = Math.round(_now() - t0);
      const after = snapshot();
      const activeMs = Math.max(0, msTotal - localStats.loadMs);
      return {
        text: text.replace(/\s+/g, ' ').trim(),
        duration,
        segments: segs.length,
        speech_segments: speechSegments,
        steps: stepsTotal,
        rtf: duration > 0 ? Number(((activeMs / 1000) / duration).toFixed(4)) : 0,
        ms_total: msTotal,
        ms_load: Math.round(localStats.loadMs),
        ms_asr: Math.max(0, msTotal - Math.round(localStats.loadMs)),
        ms_feature: Math.round(after.featureMs - baseStats.featureMs),
        ms_infer: Math.round(after.inferMs - baseStats.inferMs),
        ms_decode: Math.round(after.decodeMs - baseStats.decodeMs),
        engine: ENGINE_ID,
        chunks: details,
      };
    }

    return { transcribe, getSession, stats, config: { fixedFrames, nMels, blankId, segOpts } };
  }

  return {
    ENGINE_NAME,
    ENGINE_ID,
    SAMPLE_RATE,
    DEFAULT_MAX_SECONDS,
    DEFAULT_OVERLAP_SECONDS,
    DEFAULT_MIN_SECONDS,
    SILENCE_PEAK,
    float32ToFloat16Bits,
    float16BitsToFloat32,
    resampleLinear,
    isSilent,
    pcmToLogMel,
    segmentAudio,
    decodeCtc,
    mergeChunkTexts,
    createEngine,
  };
});
