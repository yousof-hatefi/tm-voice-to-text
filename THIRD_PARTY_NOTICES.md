# Third-party notices

TM Voice to Text bundles and builds on the following third-party works. Their
licenses apply to the corresponding files and components.

## TinyASR

- **Project:** tinyasr — <https://github.com/dkaraush/tinyasr>
- **Models:** <https://huggingface.co/TelegramMessenger/TinyASR>
- **Author / copyright:** the TinyASR authors (dkaraush / Telegram); see the upstream repository.
- **License:** GNU General Public License v3.0 or later, with an additional
  permission for app stores (`LICENSE` and `licenses/TinyASR-LICENSE-EXCEPTION.md`).
- **Components used in this repository:**
  - `app/tinyasr.wasm`, `app/tinyasr-relaxed.wasm`, `app/tinyasr-mt.wasm`,
    `app/tinyasr-mt-relaxed.wasm` — WebAssembly builds of the TinyASR engine
    (single-threaded and multi-threaded, plain SIMD and Relaxed SIMD).
  - `app/models/fa.tzf.gz` — the Persian (`fa`) INT4 speech recognition model
    (34.2 MiB compressed; about 35.8 MB).
  - `app/models/tinypar.tpar.gz` — the TinyASR paragraph / punctuation model.
  - `app/index.html` — localized Persian user interface and worker code derived
    from the TinyASR web demo and built against the TinyASR WebAssembly API.
  - `asr_engine.js` — Node.js wrapper around the TinyASR WASM build.
- **Source availability:** the corresponding source of TinyASR is available at
  <https://github.com/dkaraush/tinyasr>. The TinyASR model files are trained
  primarily on YODAS v3 (ESPnet, CC BY 3.0); see the upstream repository and
  dataset card for details.

## Silero VAD

- **Project:** Silero VAD — <https://github.com/snakers4/silero-vad>
- **Copyright:** (c) 2020-present Silero Team
- **License:** MIT (`licenses/Silero-VAD-LICENSE.txt`)
- **Component used in this repository:** `app/models/silero_vad.onnx.gz`
  (voice activity detection; used by both the web app and the desktop engine).

## Runtime dependencies (not bundled)

- **NumPy** — BSD-3-Clause — <https://numpy.org/>
- **python-sounddevice** / PortAudio — MIT — <https://python-sounddevice.readthedocs.io/>
- **Node.js** — MIT — <https://nodejs.org/> (required on the machine to run
  `asr_engine.js` for the voice-typing widget; the web app runs the engine in the browser).
- **Python / Tcl/Tk** — PSF License / Tcl/Tk License — <https://www.python.org/>
- **GitHub** is only used to host the source code; nothing in this project
  contacts GitHub or any other network service at runtime.

## Trademarks

Wispr Flow, WhisperFlow, Telegram, Google Chrome, OpenAI, and any other product
names mentioned in the documentation are trademarks of their respective owners.
This project is independent and is not affiliated with or endorsed by them.
