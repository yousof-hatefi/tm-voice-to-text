<div align="center">

# TM Voice to Text

**Offline Persian speech-to-text and voice typing for Windows — powered by [Shenava Rizeh 32M](https://huggingface.co/Reza2kn/Shenava-Rizeh-v1.0-ONNX-fp16).**

[![Persian docs](https://img.shields.io/badge/مستندات-فارسی-0f766e)](README.fa.md)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6?logo=windows&logoColor=white)](#requirements)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#requirements)
[![Rust](https://img.shields.io/badge/Rust-stable-000000?logo=rust&logoColor=white)](#requirements)
[![Offline](https://img.shields.io/badge/network-100%25%20offline-16a34a)](#privacy-and-offline-use)
[![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

**[راهنمای فارسی (Persian documentation)](README.fa.md)**

**⬇️ [Download for Windows (Rust, recommended)](https://github.com/yousof-hatefi/tm-voice-to-text/releases/latest/download/tm-voice-to-text-rust-windows.zip)** · [All releases](https://github.com/yousof-hatefi/tm-voice-to-text/releases)

</div>

TM Voice to Text turns a Windows PC into a private Persian dictation machine. It
bundles two applications around the **Shenava Rizeh 32M** Persian speech
recognition model (`Shenava-Rizeh-v1.0-ONNX-fp16`, Apache-2.0, about 59 MB):

| | |
|---|---|
| **Persian Voice Typing** — desktop widget | A small always-on-top pill. Tap **Right Ctrl** once, speak, tap **Right Ctrl** again. The recording is transcribed locally, copied to the clipboard and pasted into the window you were using. |
| **Persian Speech to Text** — local web app | A browser app for transcribing audio and video files — including Telegram voice messages (`ogg/opus`), MP3, WAV, M4A, FLAC, MP4, WebM and MKV — with four themes in dark and light, drag & drop, *Send To* integration, live microphone recording and audio playback. |

Everything runs on your own computer. No audio, text, or telemetry ever leaves
your machine.

![TM Voice to Text v2 overview — web app, widget states and four themes](docs/screenshots/promo.png)

![Voice typing widget states](docs/screenshots/widget-states.png)

![The four themes in dark and light](docs/screenshots/themes.png)

![Persian Speech to Text web app](docs/screenshots/webapp.png)

## Features

### Voice typing widget

- **Single-tap global hotkey** — one short tap of **Right Ctrl** (default) starts
  recording and the next tap stops it. It works from any application without
  stealing focus or changing the active window. Holding Right Ctrl, using
  Right Ctrl in a shortcut (like `Ctrl+C`), or tapping it while another key or
  mouse button is held never triggers recording — so normal keyboard shortcuts
  keep working. Any other combination (for example `Ctrl+Shift+Space`) can be
  assigned in Settings.
- **Local transcription with Shenava Rizeh 32M** — records the microphone and
  transcribes it with the Shenava ONNX fp16 model in a native Rust engine on
  ONNX Runtime; no browser tab or network is needed.
- **Clipboard + auto-paste** — the transcript is copied to the clipboard and
  pasted into the target window with a simulated `Ctrl+V`. If you switch to a
  different window while transcription is running, nothing is force-pasted; the
  text is simply kept on the clipboard.
- **Polished floating pill** — vector microphone icon, pulsing record ring,
  live waveform, timer, processing indicator, transcript preview, drag to move
  (position is remembered), and right-click menu. It stays on top of other windows.
- **Four themes in dark and light** — **کاشی ایرانی** (Kashi, default),
  **کاغذ و مرکب** (Kaghaz), **کربن مات** (Karbon) and **کریسمس** (Christmas),
  each with a dark and a light base (8 looks). The pill has its own static motif
  per theme; the Settings dialog previews every theme live and reverts on Cancel.
- **Safe fallback hotkeys** — if the global keyboard hook cannot be installed
  (for example blocked by security software), the widget automatically tries
  `Ctrl+Shift+Space`, `Ctrl+Alt+Space` and `Ctrl+Shift+F9` through
  `RegisterHotKey` and tells you which one it registered.
- **Settings dialog** — capture a new hotkey (a single tap of Right Ctrl or a
  key combination), choose one of the 4 themes and a dark/light base with live
  preview, toggle auto-paste, set the maximum recording length (10–300 s, default
  120 s), pick a microphone, and toggle *Run at Windows startup*.
- **One-click recording** — click the pill to start/stop without touching the
  keyboard; click a finished transcript to copy it again.
- **Auto-stop** — recordings stop automatically at the configured limit, so a
  forgotten recording can never grow forever.
- **Friendly Persian messages** — silence, very short recordings, missing speech
  and errors are explained in the pill instead of failing silently.
- **Single instance** — launching the widget twice never creates duplicates.
- **Logging** — diagnostics go to `runtime/voice.log` (rotated automatically).
- **v2 keeps your settings** — a v1 config whose hotkey is still the old default
  `Ctrl+Alt+Q` is upgraded to Right Ctrl once; custom hotkeys are kept.

### Local web app (file converter)

- **Persian RTL interface with four themes** — کاشی ایرانی, کاغذ و مرکب,
  کربن مات and کریسمس, each in a dark and a light base. The **پوسته** button
  opens a 2×2 theme picker with a dark/light switch; the choice is saved in the
  browser (`localStorage`).
- **Formats:** `ogg` / `oga` / `opus` (Telegram voice messages), `mp3`, `wav`,
  `m4a`, `flac`, `mp4`, `webm`, `mkv`.
- **Drag & drop** files onto the page, or drop files directly onto the desktop
  shortcut, or right-click a file → **Send To** → *تبدیل صدا به متن فارسی*.
- **Shenava Rizeh 32M in the browser** — ONNX Runtime Web 1.26 (WebAssembly,
  single-threaded with SIMD) runs in a Web Worker; no `SharedArrayBuffer` is
  required. The feature extraction, segmentation and decoding code is the same
  pure-JavaScript core the desktop widget uses.
- **Long recordings and files** — audio is cut into windows of at most 20 seconds
  (preferring quiet moments for the cut) with a 0.6 s overlap, and the chunk
  transcripts are merged into one text.
- **Live microphone recording** in the browser.
- **Audio playback, copy / save / clear** — listen to the file or recording, and
  save the transcript as a UTF-8 `.txt` file.
- **Queue** — files forwarded to the running server while the page is busy are
  queued and picked up one after another.
- **Small native server** — a single Rust executable, bound to localhost only.

## Requirements

| Component | Requirement |
|---|---|
| OS | Windows 10 / 11 (64-bit). Developed and tested on Windows 11. |
| Python | 3.10 or newer (tested with 3.12) with Tkinter, plus `numpy` and `sounddevice` (`pip install -r requirements.txt`). |
| Rust | Stable toolchain, to build the engine and the server. |
| ONNX Runtime | `onnxruntime.dll` 1.22 or newer (x64), next to the built engine. |
| Browser | A Chromium-based browser (Chrome or Edge) for the web app. |
| Microphone | Any input device recognized by Windows / PortAudio. |

The Shenava Rizeh model, its tokenizer and mel-filterbank files, and the ONNX
Runtime Web WASM runtime are already included in `app/` (about 69 MB), so
nothing is downloaded at runtime.

## Installation

> The steps below are for installing from source. The speech engine and the local
> server are written in Rust and built once; the widget is Python.

1. **Install the prerequisites**

   - [Python 3.12 for Windows](https://www.python.org/downloads/windows/) —
     during setup keep **“Add python.exe to PATH”** and **tcl/tk and IDLE** checked.
   - [Rust](https://rustup.rs) (stable) — builds the speech engine and the local server.
   - `onnxruntime.dll` 1.22 or newer, x64, from the
     [ONNX Runtime releases](https://github.com/microsoft/onnxruntime/releases).
   - A Chromium-based browser (Chrome or Edge) for the web app.

2. **Clone the repository**:

   ```powershell
   git clone https://github.com/yousof-hatefi/tm-voice-to-text.git
   cd tm-voice-to-text
   ```

3. **Build the Rust engine and server**

   ```powershell
   cd rust
   cargo build --release
   cd ..
   ```

   Then copy `onnxruntime.dll` into `rust\target\release\`.

4. **Install the Python packages**

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

5. **Create the Windows shortcuts**

   ```powershell
   py -3 install_shortcuts.py
   ```

   This refreshes all shortcuts so they point to the current folder and writes
   a default `voice-config.json` if none exists:

   | Location | Shortcut | Opens |
   |---|---|---|
   | Desktop | *تایپ صوتی فارسی* | Voice typing widget |
   | Desktop | *تبدیل صدا به متن فارسی* | Local web app |
   | Start Menu → Programs | both of the above | |
   | Send To | *تبدیل صدا به متن فارسی* | Right-click → Send To on audio files |
   | Startup | *تایپ صوتی فارسی* | Starts the widget when Windows starts (disable with `--no-startup`) |

6. **Start using it**

   Double-click **تایپ صوتی فارسی** for the widget and **تبدیل صدا به متن فارسی**
   for the web app. Both can run at the same time.

> **Note:** You can clone into any folder name; run
> `python install_shortcuts.py` again after moving or renaming the folder.

### Running without shortcuts

```powershell
# Voice typing widget (no console window)
pythonw voice_hotkey.py

# Local web app (opens the default browser, serves 127.0.0.1 only)
rust\target\release\tmvoice-server.exe

# Optional: forward a file to the running web app (or start it with the file)
rust\target\release\tmvoice-server.exe "C:\path\to\voice.ogg"
```

`install_shortcuts.py --no-startup` creates the Desktop, Start Menu, and Send To
shortcuts without adding the widget to Windows startup. You can also toggle
startup later from the widget's right-click menu or Settings.

## Usage

### 1. Voice typing (widget + global hotkey)

Default hotkey: **single short tap of Right Ctrl**

1. Put the cursor in a text field in any application — Word, a browser, Telegram,
   Notepad, etc.
2. **Tap Right Ctrl** (press and release quickly, less than about half a second).
   The pill turns into its recording state, shows a live waveform and a timer.
   Speak normally (Persian is the default language).
3. **Tap Right Ctrl again.** The pill shows a processing animation, then:
   - the transcript is **copied to the clipboard**, and
   - if the target window is still available, it is **pasted automatically**
     (`Ctrl+V`) into that window.
4. The pill shows the beginning of the transcript and a short status note for a
   few seconds, then returns to its idle state. Tap Right Ctrl again for the
   next sentence.

#### Why Right Ctrl?

Right Ctrl is rarely used on its own, so a **quick tap** is free for dictation
while every normal use of the key keeps working: holding Right Ctrl, pressing
another key or mouse button during the press, or having another key/modifier
already held all cancel the tap and never start a recording. You can still
assign any classic combination (for example `Ctrl+Shift+Space`) in Settings.
If the low-level keyboard/mouse hook cannot be installed, the widget falls back
to `Ctrl+Shift+Space`, `Ctrl+Alt+Space` or `Ctrl+Shift+F9` through
`RegisterHotKey` and shows a notice.

#### Widget interactions

| Action | Result |
|---|---|
| Click the pill | Start recording; while recording, stop and transcribe. |
| Click a finished transcript preview | Copy that transcript to the clipboard again. |
| Drag the pill | Move it anywhere; the position is saved in `runtime/widget-state.json`. |
| Right-click the pill | Open the context menu (see below). |
| Press hotkey while processing | Ignored; wait a moment for the transcript. |

#### Right-click menu

- **شروع ضبط** / **پایان ضبط و تبدیل** — start or stop recording
- **کپی آخرین متن** — copy the last transcript again
- **باز کردن برنامهٔ کامل (تبدیل فایل)** — open the local web app
- **تنظیمات…** — settings dialog
- **راهنمای فارسی** — open the in-app Persian guide (`README-فارسی.txt`)
- **پوشهٔ برنامه** — open the project folder
- **اجرا با شروع ویندوز** — toggle the Startup shortcut
- **خروج** — quit the widget completely

#### Settings dialog

| Setting | Description |
|---|---|
| **کلید میانبر** | Click the field, then either tap **Right Ctrl** once or press a combination and save. Classic combinations need at least one of `Ctrl` or `Alt` plus a letter, digit or special key (Space, Enter, F1–F12, arrows, etc.). The hotkey is suspended while the dialog is open so capture works. If the combination is reserved, the dialog says so. |
| **پوسته** | Four theme cards in a 2×2 grid — کاشی ایرانی, کاغذ و مرکب, کربن مات, کریسمس. Clicking a card previews it immediately; **لغو** restores the previous theme. |
| **پایهٔ رنگ** | **تیره** / **روشن** switch for the selected theme, also previewed live. |
| **متن پس از تبدیل… تایپ (Paste) شود** | Auto-paste on/off. When off, the transcript is only copied to the clipboard. |
| **اجرا با شروع ویندوز** | Create/remove the Startup shortcut. |
| **حداکثر مدت هر ضبط (ثانیه)** | 10–300 seconds; default 120. |
| **میکروفون** | System default or a specific input device. If the chosen device disappears, the widget falls back to the system default. |

#### What happens if the target window changes?

The widget remembers the external window that was focused when you started or
stopped recording. When transcription finishes:

- If that window is still focused — or focus is on the widget itself / empty,
  in which case the widget restores the remembered window — the text is pasted.
- If you deliberately switched to a different window while waiting, nothing is
  pasted into the wrong place. The text stays on the clipboard and the pill
  explains that the target window changed.

Some applications (notably terminals such as Windows Terminal or PowerShell)
do not accept `Ctrl+V` for pasting. The transcript is always on the clipboard,
so use the terminal's own paste shortcut (`Ctrl+Shift+V` or right-click → Paste).

### 2. Local web app (file converter)

1. Double-click **تبدیل صدا به متن فارسی** on the desktop or in the Start Menu.
   The Persian web app opens in your default browser from a small local server
   (`http://127.0.0.1:8765/…`, with a fresh random session token each run).
2. Wait for the status message *آماده است…* (ready). The model itself is loaded
   on first use (about 59 MB from the local server), and the status bar shows
   *در حال بارگذاری مدل شنوا…* while that happens.
3. Add audio:
   - drop files onto the page, or
   - click **انتخاب فایل صوتی** and choose files, or
   - drag files onto the **تبدیل صدا به متن فارسی** desktop shortcut, or
   - right-click a file → **ارسال به (Send To)** → *تبدیل صدا به متن فارسی*.
4. The transcript appears in the result box with the audio player above it. Use
   **کپی متن** to copy it, **ذخیره متن** to save a `.txt` file (UTF-8), or
   **پاک کردن** to clear.
5. Click **ضبط صدا** to record from the microphone in the browser; the first
   time, the browser asks for microphone permission. **توقف ضبط** stops it and
   transcribes the recording; the recording can be saved as a WAV file as well.
6. Click **🎨 پوسته** in the header to switch between the four themes and the
   dark/light base. The selection is stored in the browser for next time.

The local server only listens on `127.0.0.1`. Each run uses a random token in the
page URL; closing the tab and waiting about 20 minutes makes the server exit by
itself. If port 8765 is busy, the next free port up to 8784 is used.

## Configuration

The widget stores its settings in `voice-config.json` in the project folder
(git-ignored; created with defaults by `install_shortcuts.py` or on first run):

```json
{
  "hotkey": "rctrl",
  "auto_paste": true,
  "max_record_seconds": 120,
  "input_device": null,
  "language": "fa",
  "theme": "kashi",
  "base": "dark"
}
```

| Key | Default | Meaning |
|---|---|---|
| `hotkey` | `"rctrl"` | Global hotkey: `"rctrl"` for a single tap of Right Ctrl, or a combination such as `"ctrl+shift+space"`. |
| `auto_paste` | `true` | Paste into the target window after copying. |
| `max_record_seconds` | `120` | Auto-stop limit, 10–300 seconds. |
| `input_device` | `null` | `null` = system default; otherwise a `sounddevice` input device index. |
| `language` | `"fa"` | Language code passed to the engine. |
| `theme` | `"kashi"` | Theme id: `kashi`, `kaghaz`, `karbon` or `christmas`. |
| `base` | `"dark"` | Colour base for the theme: `dark` or `light`. |

**Upgrading from v1:** if `hotkey` is still the old default `"ctrl+alt+q"`, it is
migrated to `"rctrl"` and written back on first launch. A customised hotkey is
kept as-is; a missing or invalid `theme`/`base` falls back to `kashi`/`dark`.

The web app keeps its theme choice in the browser's `localStorage` under
`tmvoice.theme` and `tmvoice.base`; the palettes for both applications live in
`app/themes.json`.

Runtime files live in `runtime/` (git-ignored, recreated automatically):
`voice.log`, `widget-state.json`, `server.log`, `session.json`, `inbox/`, `tmp/`.

## How it works

```text
Global hotkey (low-level keyboard + mouse hook for a clean Right Ctrl tap,
               or RegisterHotKey for classic combinations and fallbacks)
        │
        ▼
voice_hotkey.py  ──►  voice_recorder.py  ──►  sounddevice / PortAudio (mono float32)
  Tkinter pill          resample to 16 kHz mono float32 (numpy windowed-sinc)
  themes (app/themes.json)
        │
        ▼  runtime/tmp/<uuid>.f32
  tmvoice-engine (Rust)  ──►  rust/src/core.rs  ──►  ONNX Runtime (native)
        │                                          └─► app/models/shenava/ (ONNX model, tokens, mel filters)
        ▼  one JSON line: {ok, text, lang, duration, rtf, ms_total, ...}
voice_hotkey.py  ──►  Win32 clipboard (CF_UNICODETEXT)
        │
        ▼
SendInput Ctrl+V into the remembered foreground window (if auto_paste is on)
```

- **`voice_hotkey.py`** — the Tkinter widget: borderless always-on-top pill with
  chroma-key transparency, DPI awareness, full redraw at ~30 fps while active,
  a queue between the hotkey listener thread and the UI, and a generation counter
  so stale worker results are discarded. Config + v1 migration, theme rendering
  with Canvas motifs, selection of the target window, clipboard/paste logic,
  context menu, and the theme-aware settings dialog with live preview live here.
- **`voice_win.py`** — Win32 helpers via `ctypes`: the low-level keyboard and
  mouse hook (`RightCtrlTapListener`) with the pure `RightCtrlTapDetector` state
  machine, `RegisterHotKey` on a dedicated message-loop thread (`MOD_NOREPEAT`)
  for classic combinations and fallbacks, foreground-window helpers, `SendInput`
  keyboard/paste injection, Unicode clipboard get/set with Tk fallback, single
  instance mutex, and `.lnk` shortcut creation (with Unicode filename support)
  for the installer and startup toggle.
- **`voice_recorder.py`** — microphone capture using `sounddevice`, level
  metering for the waveform, device fallback, and high-quality resampling to
  16 kHz float32.
- **`rust/src/bin/tmvoice-engine.rs`** — the speech engine: runs the Shenava
  Rizeh 32M ONNX model on native ONNX Runtime and stays loaded between
  dictations.
- **`rust/src/core.rs`** — log-mel features, silence-aware segmentation, greedy
  CTC decoding and overlap-aware merging.
- **`app/shenava-core.js`** — the web app's inference core, used in the browser
  worker: float16 conversion, resampling, NeMo-compatible
  log-mel feature extraction (Slaney 80×257 filters, 2005 frames), silence
  detection, 20-second window segmentation with silence-aware splits and 0.6 s
  overlap, greedy CTC decoding (blank id 1024, SentencePiece cleanup) and
  overlap-aware merging of chunk transcripts.
- **`app/shenava-worker.js`** — Web Worker for the web app: loads the Shenava
  model, tokens, preprocessor and mel filters from the local server, creates the
  ONNX Runtime session and transcribes PCM sent by the page.
- **`app/themes.json`** — the shared palette definitions for the four themes in
  both dark and light bases, read by the widget and fetched by the web app.
- **`rust/src/bin/tmvoice-server.rs`** — token-protected local server and
  launcher for the web app. It serves the app folder, opens the browser, forwards
  dropped files to the running server, and exits after 20 minutes of inactivity.
- **`asr_engine.js`**, **`server.py`** — the earlier implementations, used only
  when the Rust binaries are not built.
- **`app/index.html`** — the localized Persian web UI: theme picker and CSS/SVG
  motifs, audio decoding to 16 kHz, microphone capture with an AudioWorklet,
  the worker client, drag & drop, the audio player and save/copy actions.
- **`install_shortcuts.py`** — creates/refreshes all shortcuts and the default
  config.

### Engine CLI (optional)

`tmvoice-engine` can be used on its own for testing. It expects raw mono
little-endian float32 PCM at 16 kHz:

```powershell
rust\target\release\tmvoice-engine.exe --pcm speech-16k.f32 [--lang fa]
```

It prints one JSON line, for example
`{"ok":true,"text":"…","lang":"fa","engine":"Shenava Rizeh 32M","duration":13.44,"rtf":0.05,"ms_total":900,…}`,
and exits with code 1 on failure.

### Tests

```powershell
python -m unittest tests.test_v2 -v
node --test tests/shenava_core.test.js
cargo test --release --manifest-path rust/Cargo.toml
```

The Python tests cover the theme palettes, config defaults/migration, hotkey
parsing and the Right Ctrl tap detector; the Node tests cover the shared
inference core (float16 conversion, feature extraction, segmentation, decoding
and transcript merging).

## Project structure

```text
tm-voice-to-text/
├─ voice_hotkey.py          Voice-typing widget (UI, themes, hotkey, clipboard/paste, settings)
├─ voice_win.py             Win32 helpers: hotkey hook + RegisterHotKey, clipboard, SendInput, shortcuts, mutex
├─ voice_recorder.py        Microphone capture + resampling to 16 kHz
├─ rust/                    Speech engine (tmvoice-engine) and local server (tmvoice-server)
├─ rust_bins.py             Locates the built Rust binaries
├─ open_app.py              Shortcut target that starts the web app server
├─ asr_engine.js            Fallback engine (Node.js), used only if Rust is not built
├─ server.py                Fallback server (Python), used only if Rust is not built
├─ install_shortcuts.py     Creates/refreshes Desktop, Start Menu, Send To, Startup shortcuts
├─ requirements.txt         Python packages (numpy, sounddevice)
├─ voice-config.json        Local settings (created automatically; git-ignored)
├─ app.ico                  Application icon
├─ README.md                English documentation (this file)
├─ README.fa.md             Persian documentation
├─ README-فارسی.txt         Persian in-app guide (opened from the widget's menu)
├─ LICENSE                  GNU GPL v3.0 text
├─ THIRD_PARTY_NOTICES.md   Attribution for bundled third-party components
├─ licenses/                Shenava Rizeh Apache-2.0 + ONNX Runtime MIT license texts
├─ docs/screenshots/        Screenshots used in this README
├─ tests/
│  ├─ shenava_core.test.js  Node tests for the shared Shenava core
│  └─ test_v2.py            Python tests for themes, config migration and hotkeys
├─ app/
│  ├─ index.html            Persian web app (themes, UI, worker client, recording)
│  ├─ favicon.ico
│  ├─ themes.json           Shared palettes: 4 themes × dark/light
│  ├─ shenava-core.js       Shared pure-JS Shenava inference core (Node + browser)
│  ├─ shenava-worker.js     Browser Web Worker for the web app
│  ├─ vendor/ort/           ONNX Runtime Web 1.26.0 (WASM, used single-threaded)
│  └─ models/shenava/
│     ├─ shenava-32m-v5_ctc_fixed2005_len_att70_13_fp16_full_io_embedded.onnx
│     │                     Shenava Rizeh 32M fp16 model with embedded weights (~59 MB)
│     ├─ tokens.json        Tokenizer (1024 tokens + blank)
│     ├─ preprocessor.json  Feature extraction / window configuration
│     └─ mel_filters_slaney_80x257.json  Slaney mel filterbank
└─ runtime/                 Logs, saved widget position, temp audio (created at runtime; git-ignored)
```

## Privacy and offline use

- **No network access at runtime.** The widget does not open any port or make any
  outbound request. The web app's server binds only to `127.0.0.1` and is used
  solely to hand local files to your own browser.
- **No telemetry, no accounts, no cloud.** Audio and transcripts stay in local
  memory, the clipboard, and temporary files under `runtime/tmp` that are deleted
  after each transcription.
- **Bundled engine assets.** The model, ONNX Runtime WASM build, tokenizer and
  licences are in this repository so you can inspect exactly what runs; nothing
  is fetched from the internet when the app starts.

## Troubleshooting

- **The widget does not appear.** Start it from the desktop/Start Menu shortcut
  *تایپ صوتی فارسی*. Only one instance can run; if you double-click again nothing
  new appears. Check Task Manager for an existing `pythonw.exe` running
  `voice_hotkey.py`. On launch errors, read `runtime/voice.log`.
- **A Right Ctrl tap does nothing.** Tap quickly (under about 0.45 s) without
  holding another key or mouse button; holding Right Ctrl or using it inside a
  shortcut is intentionally ignored. If security software blocks global
  keyboard hooks, the widget logs it and falls back to `Ctrl+Shift+Space`,
  `Ctrl+Alt+Space` or `Ctrl+Shift+F9`. You can assign another hotkey in
  **تنظیمات…**.
- **A new hotkey is rejected in Settings.** Capture either a single tap of Right
  Ctrl, or a combination with at least one of `Ctrl` or `Alt` plus a letter,
  digit, or special key (Space, Enter, F1–F12, …). Combinations reserved by
  Windows or other apps show an error.
- **No microphone / no sound is transcribed.** Pick the right device in Settings
  or keep *پیش‌فرض سیستم*. Check Windows *Settings → System → Sound → Input* and
  allow microphone access for desktop apps. Speak clearly and close to the mic;
  silence or very quiet audio is rejected with a friendly message.
- **Text is copied but not pasted.** Some apps (terminals) ignore `Ctrl+V`; paste
  manually (`Ctrl+Shift+V`). If you switched windows during transcription, the
  widget intentionally does not steal focus. Check the note shown in the pill.
- **The web app does not open or shows a stale session.** Always start it from
  its shortcut — the page URL contains a random per-run token. If needed, close
  old tabs and launch the shortcut again; the server picks the next free port if
  8765 is occupied. Logs are in `runtime/server.log`.
- **The first transcription takes a few seconds.** The browser loads the 59 MB
  Shenava model and the ONNX Runtime WASM build once per page; later
  transcriptions are much faster (typically several times faster than real time).
- **The shortcut points to the wrong place after moving the folder.** Run
  `python install_shortcuts.py` once in the new location.
- **Logs grow.** `runtime/voice.log` is rotated automatically; `runtime/server.log`
  can be deleted while the app is closed and will be recreated.

## Credits and license

- **Shenava Rizeh 32M** — Persian speech recognition model
  (`Shenava-Rizeh-v1.0-ONNX-fp16`, part of the Shenava-1 family) by Reza2kn and
  contributors: <https://huggingface.co/Reza2kn/Shenava-Rizeh-v1.0-ONNX-fp16> ·
  project hub: <https://github.com/Reza2kn/shenava-1> · Apache License 2.0
  (`licenses/Shenava-Rizeh-APACHE-2.0.txt`).
- **ONNX Runtime Web** — ONNX inference runtime, MIT license
  (`licenses/ONNX-Runtime-MIT.txt`).
- **This project** — © its contributors. Licensed under the **GNU General Public
  License v3.0 or later** (`LICENSE`).
- See `THIRD_PARTY_NOTICES.md` for full attribution.

If you redistribute this project or a modified version, you must keep the
license notices and make the corresponding source available, as required by the
GPL.
