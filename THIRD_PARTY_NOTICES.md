# Third-party notices

TM Voice to Text bundles and builds on the following third-party works. Their
licenses apply to the corresponding files and components.

## Shenava Rizeh (Shenava-1) — Persian speech recognition model

- **Project:** Shenava-1 — <https://github.com/Reza2kn/shenava-1>
- **Model:** `Shenava-Rizeh-v1.0-ONNX-fp16` — <https://huggingface.co/Reza2kn/Shenava-Rizeh-v1.0-ONNX-fp16>
  (collection: <https://huggingface.co/collections/Reza2kn/shenava-10-open-streaming-persian-asr-and-captioning>)
- **Author / copyright:** Reza2kn and the Shenava-1 contributors; see the model
  card and project repository for citation details.
- **License:** Apache License 2.0 (`licenses/Shenava-Rizeh-APACHE-2.0.txt`).
- **Components used in this repository (`app/models/shenava/`):**
  - `shenava-32m-v5_ctc_fixed2005_len_att70_13_fp16_full_io_embedded.onnx` —
    the 32M-parameter fp16 ONNX export with embedded weights (about 59 MB).
  - `tokens.json` — SentencePiece BPE tokenizer (1024 tokens + blank id 1024).
  - `preprocessor.json` — feature extraction / fixed-window configuration
    (16 kHz, 80 log-mel bins, 2005 frames).
  - `mel_filters_slaney_80x257.json` — Slaney-normalized mel filterbank.
- **Integration code written for this project:** `app/shenava-core.js`
  (feature extraction, windowing, silence detection, greedy CTC decoding and
  chunk merging), `app/shenava-worker.js` (browser Web Worker), `asr_engine.js`
  (Node.js fallback engine) and `app/index.html` (web UI).
  These files are original to TM Voice to Text and are not copied from the
  upstream project.

## ONNX Runtime Web

- **Project:** ONNX Runtime — <https://onnxruntime.ai/> ·
  <https://github.com/microsoft/onnxruntime>
- **Copyright:** (c) Microsoft Corporation.
- **License:** MIT (`licenses/ONNX-Runtime-MIT.txt`).
- **Components used in this repository (`app/vendor/ort/`, version 1.26.0):**
  - `ort.wasm.min.js` — ONNX Runtime Web loader (WASM backend).
  - `ort-wasm-simd-threaded.mjs` and `ort-wasm-simd-threaded.wasm` — the
    WebAssembly build, used in single-threaded SIMD mode by both the desktop
    widget fallback (inside Node.js) and the offline web app (inside a Web Worker).

## Runtime dependencies (not bundled)

- **NumPy** — BSD-3-Clause — <https://numpy.org/>
- **python-sounddevice** / PortAudio — MIT — <https://python-sounddevice.readthedocs.io/>
- **ONNX Runtime** (native `onnxruntime.dll`) — MIT — used by the Rust engine.
- **Rust crates** — `ort`, `half`, `serde_json`, `regex`, `tiny_http`,
  `getrandom`, `open` — MIT and/or Apache-2.0; see `rust/Cargo.lock`.
- **Node.js** — MIT — <https://nodejs.org/> (optional, only for the fallback engine).
- **Python / Tcl/Tk** — PSF License / Tcl/Tk License — <https://www.python.org/>
- **GitHub** is only used to host the source code; nothing in this project
  contacts GitHub or any other network service at runtime.

## Trademarks

Wispr Flow, WhisperFlow, Telegram, Google Chrome, OpenAI, and any other product
names mentioned in the documentation are trademarks of their respective owners.
This project is independent and is not affiliated with or endorsed by them.
