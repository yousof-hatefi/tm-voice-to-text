'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');

const CORE = path.join(__dirname, '..', 'app', 'shenava-core.js');
const MODEL_DIR = path.join(__dirname, '..', 'app', 'models', 'shenava');

function core() {
  return require(CORE);
}
function modelMeta() {
  return {
    preprocessor: JSON.parse(fs.readFileSync(path.join(MODEL_DIR, 'preprocessor.json'), 'utf8')),
    tokens: JSON.parse(fs.readFileSync(path.join(MODEL_DIR, 'tokens.json'), 'utf8')),
    melFilters: JSON.parse(fs.readFileSync(path.join(MODEL_DIR, 'mel_filters_slaney_80x257.json'), 'utf8')),
  };
}

test('float16 bit conversion matches reference values', () => {
  const { float32ToFloat16Bits, float16BitsToFloat32 } = core();
  const cases = [
    [0, 0x0000], [-0, 0x8000], [1, 0x3c00], [-2.5, 0xc100],
    [0.00006103515625, 0x0400], [65504, 0x7bff], [1.0009765625, 0x3c01],
  ];
  for (const [value, bits] of cases) {
    assert.equal(float32ToFloat16Bits(value), bits, `encode ${value}`);
    assert.ok(Math.abs(float16BitsToFloat32(bits) - value) <= Math.max(1e-7, Math.abs(value) * 1e-3), `decode ${value}`);
  }
});

test('CTC greedy decoding drops blanks, repeats and special tokens', () => {
  const { decodeCtc } = core();
  const tokens = ['<blank>', '▁سلام', '▁دنیا', '<unk>', '!'];
  const make = rows => {
    const data = new Float32Array(rows.length * tokens.length);
    rows.forEach((id, t) => { data[t * tokens.length + id] = 10; });
    return { data, type: 'float32', dims: [1, rows.length, tokens.length] };
  };
  // A repeated token separated by a blank is emitted twice (standard CTC).
  const out = decodeCtc(make([0, 1, 1, 2, 0, 2, 4, 0]), { tokens, blankId: 0, steps: 8 });
  assert.equal(out.text, 'سلام دنیا دنیا!');
  assert.deepEqual(out.ids, [1, 2, 2, 4]);
  // Without the blank-separated repeat, repeated consecutive frames collapse once.
  const out2 = decodeCtc(make([0, 1, 1, 2, 0, 0, 4, 0]), { tokens, blankId: 0, steps: 8 });
  assert.equal(out2.text, 'سلام دنیا!');
  assert.deepEqual(out2.ids, [1, 2, 4]);
});

test('CTC decoding respects encoded length and float16 logits', () => {
  const { decodeCtc, float32ToFloat16Bits } = core();
  const tokens = ['<blank>', '▁یک', '▁دو'];
  const data = new Uint16Array(3 * 3);
  const rows = [1, 2, 2];
  rows.forEach((id, t) => { data[t * 3 + id] = float32ToFloat16Bits(5); });
  const out = decodeCtc({ data, type: 'float16', dims: [1, 3, 3] }, { tokens, blankId: 0, steps: 2 });
  assert.equal(out.text, 'یک دو');
});

test('log-mel features follow the Shenava manifest shape and padding', () => {
  const { pcmToLogMel } = core();
  const meta = modelMeta();
  const sr = 16000;
  const pcm = new Float32Array(sr); // 1 second
  for (let i = 0; i < pcm.length; i++) pcm[i] = 0.2 * Math.sin(2 * Math.PI * 440 * i / sr);
  const out = pcmToLogMel(pcm, meta.preprocessor, meta.melFilters);
  const fixed = meta.preprocessor.fixed_frames;
  assert.equal(out.frameCount, Math.floor(pcm.length / 160) + 1);
  assert.equal(out.features.length, 80 * fixed);
  for (let m = 0; m < 80; m++) {
    for (let t = 0; t < out.frameCount; t++) {
      assert.ok(Number.isFinite(out.features[m * fixed + t]), `finite at ${m},${t}`);
    }
    for (let t = out.frameCount; t < fixed; t++) {
      assert.equal(out.features[m * fixed + t], 0, `zero padding at ${m},${t}`);
    }
  }
  const maxFrame = meta.preprocessor.fixed_frames;
  const full = pcmToLogMel(new Float32Array(sr * 25), meta.preprocessor, meta.melFilters);
  assert.equal(full.frameCount, maxFrame);
});

test('segmentation keeps chunks under the model limit and splits at silence', () => {
  const { segmentAudio } = core();
  const sr = 16000;
  const pcm = new Float32Array(30 * sr);
  for (let i = 0; i < 11 * sr; i++) pcm[i] = 0.15 * Math.sin(2 * Math.PI * 220 * i / sr);
  for (let i = 12 * sr; i < pcm.length; i++) pcm[i] = 0.15 * Math.sin(2 * Math.PI * 330 * i / sr);
  const segs = segmentAudio(pcm, { sampleRate: sr, maxSeconds: 19.6, overlapSeconds: 0.6, minSeconds: 6 });
  assert.ok(segs.length >= 2);
  assert.equal(segs[0].start, 0);
  assert.equal(segs[segs.length - 1].end, pcm.length);
  const firstCut = segs[0].end / sr;
  assert.ok(firstCut > 11.1 && firstCut < 12.0, `cut in silence, got ${firstCut}`);
  for (const s of segs) {
    assert.ok(s.end - s.start <= Math.floor(19.6 * sr), 'chunk length within model window');
    assert.ok(s.end > s.start);
  }
  for (let i = 1; i < segs.length; i++) {
    assert.ok(segs[i].start <= segs[i - 1].end, 'chunks touch or overlap');
    assert.equal(segs[i].overlap, segs[i - 1].end > segs[i].start);
  }
});

test('segmentation uses overlap for continuous speech and covers the tail', () => {
  const { segmentAudio } = core();
  const sr = 16000;
  const pcm = new Float32Array(Math.floor(27.3 * sr));
  for (let i = 0; i < pcm.length; i++) pcm[i] = 0.2 * Math.sin(2 * Math.PI * 180 * i / sr);
  const segs = segmentAudio(pcm, { sampleRate: sr, maxSeconds: 19.6, overlapSeconds: 0.6, minSeconds: 6 });
  assert.ok(segs.length >= 2);
  assert.equal(segs[0].start, 0);
  assert.equal(segs[segs.length - 1].end, pcm.length);
  assert.equal(segs[0].overlap, false);
  assert.ok(segs[1].overlap, 'continuous split uses overlap');
  assert.ok(segs[0].end > 18.5 * sr);
  assert.ok(segs[0].end < pcm.length);
});

test('overlap text merging removes repeated words from the next chunk', () => {
  const { mergeChunkTexts } = core();
  assert.equal(
    mergeChunkTexts('سلام دنیا این یک تست است', 'این یک تست است خوب بود', true),
    'سلام دنیا این یک تست است خوب بود',
  );
  assert.equal(mergeChunkTexts('یک دو', 'سه چهار', false), 'یک دو سه چهار');
  assert.equal(mergeChunkTexts('یک دو', 'یک دو', true), 'یک دو');
  assert.equal(
    mergeChunkTexts('سلام، دنیا! این تست است', 'این تست است؛ خوب بود', true),
    'سلام، دنیا! این تست است؛ خوب بود',
  );
  assert.equal(mergeChunkTexts('', 'شروع', true), 'شروع');
});

test('silent audio is rejected without running the model', async () => {
  const engine = await core().createEngine({
    ort: { env: {}, Tensor: class {}, InferenceSession: { create: async () => { throw new Error('must not load'); } } },
    loadSession: async () => { throw new Error('must not load'); },
    tokens: modelMeta().tokens, preprocessor: modelMeta().preprocessor, melFilters: modelMeta().melFilters,
  });
  const out = await engine.transcribe(new Float32Array(16000));
  assert.equal(out.text, '');
});
