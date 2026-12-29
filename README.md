<div align="center">

# TM Voice to Text

**Offline Persian speech-to-text and voice typing for Windows — powered by [TinyASR](https://github.com/dkaraush/tinyasr).**

[![Persian docs](https://img.shields.io/badge/مستندات-فارسی-0f766e)](README.fa.md)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6?logo=windows&logoColor=white)](#requirements)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#requirements)
[![Node.js](https://img.shields.io/badge/Node.js-18%2B-339933?logo=nodedotjs&logoColor=white)](#requirements)
[![Offline](https://img.shields.io/badge/network-100%25%20offline-16a34a)](#privacy-and-offline-use)
[![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

**[راهنمای فارسی (Persian documentation)](README.fa.md)**

</div>

TM Voice to Text turns a Windows PC into a private Persian dictation machine. It
bundles two applications around Telegram's tiny **TinyASR** speech recognition
engine and its 34.2 MiB Persian model:

| | |
|---|---|
| **Persian Voice Typing** — desktop widget | A small always-on-top pill. Press `Ctrl+Alt+Q`, speak, press `Ctrl+Alt+Q` again. The recording is transcribed locally, copied to the clipboard and pasted into the window you were using. |
| **Persian Speech to Text** — local web app | A browser app for transcribing audio and video files — including Telegram voice messages (`ogg/opus`), MP3, WAV, M4A, FLAC, MP4, WebM and MKV — with drag & drop, *Send To* integration, live microphone recording, and playback from any word. |

Everything runs on your own computer. No audio, text, or telemetry ever leaves
your machine.

![Voice typing widget states](docs/screenshots/widget-states.png)

![Persian Speech to Text web app](docs/screenshots/webapp.png)

## Features

### Voice typing widget

- **Global hotkey** — `Ctrl+Alt+Q` (configurable) works from any application
  without stealing focus or changing the active window.
- **Local transcription** — records the microphone and transcribes it with the
  TinyASR WebAssembly engine inside Node.js; no browser tab or network is needed.
- **Clipboard + auto-paste** — the transcript is copied to the clipboard and
  pasted into the target window with a simulated `Ctrl+V`. If you switch to a
  different window while transcription is running, nothing is force-pasted; the
  text is simply kept on the clipboard.
- **Polished floating pill** — vector microphone icon, pulsing record ring,
  live waveform, timer, processing indicator, transcript preview, drag to move
  (position is remembered), and right-click menu. It stays on top of other windows.
- **Safe fallback hotkeys** — if `Ctrl+Alt+Q` is already taken by another app,
  the widget automatically tries `Ctrl+Shift+Space`, `Ctrl+Alt+Space`, and
  `Ctrl+Shift+F9`, then tells you which one it registered.
- **Settings dialog** — capture a new hotkey by pressing it, toggle auto-paste,
  set the maximum recording length (10–300 s, default 120 s), pick a microphone,
  and toggle *Run at Windows startup*.
- **One-click recording** — click the pill to start/stop without touching the
  keyboard; click a finished transcript to copy it again.
- **Auto-stop** — recordings stop automatically at the configured limit, so a
  forgotten recording can never grow forever.
- **Friendly Persian messages** — silence, very short recordings, missing speech
  and errors are explained in the pill instead of failing silently.
- **Single instance** — launching the widget twice never creates duplicates.
- **Logging** — diagnostics go to `runtime/voice.log` (rotated automatically).

### Local web app (file converter)

- **Persian RTL interface** with a dark theme.
- **Formats:** `ogg` / `oga` / `opus` (Telegram voice messages), `mp3`, `wav`,
  `m4a`, `flac`, `mp4`, `webm`, `mkv`.
- **Drag & drop** files onto the page, or drop files directly onto the desktop
  shortcut, or right-click a file → **Send To** → *تبدیل صدا به متن فارسی*.
- **Multi-threaded WASM** — uses up to 4 threads when the browser supports
  `SharedArrayBuffer` (the local server sends the required COOP/COEP headers),
  with Relaxed SIMD when available and automatic fallbacks.
- **Live microphone recording** in the browser.
- **Word-click playback** — click any word in the transcript to replay the audio
  from that point.
- **Copy / save / clear** — save the transcript as a UTF-8 `.txt` file.
- **Queue** — multiple files are processed one after another.
- **Zero dependencies** — `server.py` only uses the Python standard library.

## Requirements

| Component | Requirement |
|---|---|
| OS | Windows 10 / 11 (64-bit). Developed and tested on Windows 11. |
| Python | 3.10 or newer (tested with 3.12) with Tkinter, plus `numpy` and `sounddevice` (`pip install -r requirements.txt`). |
| Node.js | 18 or newer (tested with 26). Required only for the voice-typing widget, which runs the TinyASR WASM engine in Node.js. |
| Browser | A Chromium-based browser (Chrome or Edge) for the web app. |
| Microphone | Any input device recognized by Windows / PortAudio. |

The TinyASR engine, the Persian model, the VAD model, and the paragraph model
are already included in `app/` (about 39 MB), so nothing is downloaded at
runtime.

## Installation

> The steps below are for installing from source. No build step is needed — the
> Python scripts and the bundled WASM/model files are the application.

1. **Install the prerequisites**

   - [Python 3.12 for Windows](https://www.python.org/downloads/windows/) —
     during setup keep **“Add python.exe to PATH”** and **tcl/tk and IDLE** checked.
   - [Node.js LTS](https://nodejs.org/) — the default installer options are fine.
   - A Chromium-based browser (Chrome or Edge) for the web app.

2. **Clone the repository** (replace `OWNER/REPO` with the repository path):

   ```powershell
   git clone https://github.com/OWNER/REPO.git "TM Voise to Text"
   cd "TM Voise to Text"
   ```

3. **Install the Python packages**

   ```powershell
   py -3 -m pip install -r requirements.txt
   ```

4. **Create the Windows shortcuts**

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

5. **Start using it**

   Double-click **تایپ صوتی فارسی** for the widget and **تبدیل صدا به متن فارسی**
   for the web app. Both can run at the same time.

> **Note:** The app folder name on Windows uses the spelling `TM Voise to Text`
> in this guide's examples. You can clone into any folder name; run
> `python install_shortcuts.py` again after moving or renaming the folder.

### Running without shortcuts

```powershell
# Voice typing widget (no console window)
pythonw voice_hotkey.py

# Local web app (opens the default browser, serves 127.0.0.1 only)
pythonw server.py

# Optional: forward a file to the running web app (or start it with the file)
python server.py "C:\path\to\voice.ogg"
```

`install_shortcuts.py --no-startup` creates the Desktop, Start Menu, and Send To
shortcuts without adding the widget to Windows startup. You can also toggle
startup later from the widget's right-click menu or Settings.

## Usage

### 1. Voice typing (widget + global hotkey)

Default hotkey: **`Ctrl+Alt+Q`**

1. Put the cursor in a text field in any application — Word, a browser, Telegram,
   Notepad, etc.
2. Press **`Ctrl+Alt+Q`**. The pill turns red, shows a live waveform and a timer.
   Speak normally (Persian is the default language).
3. Press **`Ctrl+Alt+Q`** again. The pill shows a processing animation, then:
   - the transcript is **copied to the clipboard**, and
   - if the target window is still available, it is **pasted automatically**
     (`Ctrl+V`) into that window.
4. The pill shows the beginning of the transcript and a short status note for a
   few seconds, then returns to its idle state. Press the hotkey again for the
   next sentence.

#### Why `Ctrl+Alt+Q`?

`Ctrl+Q` is a common “quit” shortcut in browsers and other apps, so it is a poor
global dictation hotkey, and `Ctrl+Alt+Space` was already reserved by another
program on the development machine. `Ctrl+Alt+Q` was free. If it is reserved on
your machine too, the widget automatically falls back to `Ctrl+Shift+Space`,
`Ctrl+Alt+Space`, or `Ctrl+Shift+F9` and shows a notice. You can change the
hotkey at any time: **right-click the pill → تنظیمات… (Settings)**.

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
| **کلید میانبر** | Click the field, press the new combination and save. At least one of `Ctrl` or `Alt` is required; letters, digits and special keys (Space, Enter, F1–F12, arrows, etc.) are accepted. The hotkey is temporarily suspended while the dialog is open so capture works. If the combination is reserved, the dialog says so. |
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
2. Wait for the status message *آماده است — با ۴ هستهٔ پردازشی* (ready), which
   means the model has loaded.
3. Add audio:
   - drop files onto the page, or
   - click **انتخاب فایل صوتی** and choose files, or
   - drag files onto the **تبدیل صدا به متن فارسی** desktop shortcut, or
   - right-click a file → **ارسال به (Send To)** → *تبدیل صدا به متن فارسی*.
4. The transcript appears in the result box. Use **کپی متن** to copy it,
   **ذخیره متن** to save a `.txt` file (UTF-8), or **پاک کردن** to clear.
   Click any word in the transcript to replay the audio from that point.
5. Click **ضبط صدا** to record from the microphone in the browser; the first time,
   the browser asks for microphone permission. **توقف ضبط** stops it, and the
   recording can be saved as a file as well.

The local server only listens on `127.0.0.1`. Each run uses a random token in the
page URL; closing the tab and waiting about 20 minutes makes the server exit by
itself. If port 8765 is busy, the next free port up to 8784 is used.

## Configuration

The widget stores its settings in `voice-config.json` in the project folder
(git-ignored; created with defaults by `install_shortcuts.py` or on first run):

```json
{
  "hotkey": "ctrl+alt+q",
  "auto_paste": true,
  "max_record_seconds": 120,
  "input_device": null,
  "language": "fa"
}
```

| Key | Default | Meaning |
|---|---|---|
| `hotkey` | `"ctrl+alt+q"` | Global hotkey, e.g. `"ctrl+shift+space"`. |
| `auto_paste` | `true` | Paste into the target window after copying. |
| `max_record_seconds` | `120` | Auto-stop limit, 10–300 seconds. |
| `input_device` | `null` | `null` = system default; otherwise a `sounddevice` input device index. |
| `language` | `"fa"` | Language code passed to the engine. |

Runtime files live in `runtime/` (git-ignored, recreated automatically):
`voice.log`, `widget-state.json`, `server.log`, `session.json`, `inbox/`, `tmp/`.

## How it works

```text
Global hotkey (Win32 RegisterHotKey)
        │
        ▼
voice_hotkey.py  ──►  voice_recorder.py  ──►  sounddevice / PortAudio (mono float32)
  Tkinter pill          resample to 16 kHz mono float32 (numpy windowed-sinc)
        │
        ▼  runtime/tmp/<uuid>.f32
  node asr_engine.js  ──►  app/tinyasr[-relaxed].wasm  +  app/models/fa.tzf.gz
        │                  (+ silero_vad.onnx.gz, tinypar.tpar.gz)
        ▼  one JSON line: {ok, text, lang, duration, rtf, ms_total, ...}
voice_hotkey.py  ──►  Win32 clipboard (CF_UNICODETEXT)
        │
        ▼
SendInput Ctrl+V into the remembered foreground window (if auto_paste is on)
```

- **`voice_hotkey.py`** — the Tkinter widget: borderless always-on-top pill with
  chroma-key transparency, DPI awareness, full redraw at ~30 fps while active,
  a queue between the hotkey listener thread and the UI, and a generation counter
  so stale worker results are discarded. Config, selection of the target window,
  clipboard/paste logic, context menu, and settings dialog live here.
- **`voice_win.py`** — Win32 helpers via `ctypes`: `RegisterHotKey` on a dedicated
  message-loop thread (`MOD_NOREPEAT`), foreground-window helpers, `SendInput`
  keyboard/paste injection, Unicode clipboard get/set with Tk fallback, single
  instance mutex, and `.lnk` shortcut creation (with Unicode filename support)
  for the installer and startup toggle.
- **`voice_recorder.py`** — microphone capture using `sounddevice`, level
  metering for the waveform, device fallback, and high-quality resampling to
  16 kHz float32.
- **`asr_engine.js`** — runs the official single-threaded TinyASR WASM build
  inside Node.js (Relaxed SIMD build when supported, plain SIMD otherwise) and
  prints a single JSON result. This is what makes hotkey dictation work without
  an open browser tab.
- **`server.py`** — token-protected local static server / launcher for the web
  app. It serves the COOP/COEP headers needed for `SharedArrayBuffer`, opens the
  browser, forwards files dropped onto the shortcut to the running server, and
  exits after 20 minutes of inactivity.
- **`app/index.html`** — the localized Persian web UI, its Web Worker runners
  for the single-threaded and multi-threaded TinyASR engines, Silero VAD, audio
  decoding, paragraph post-processing, word timing, and recording.
- **`install_shortcuts.py`** — creates/refreshes all shortcuts and the default
  config.

### Engine CLI (optional)

`asr_engine.js` can be used on its own for testing. It expects raw mono
little-endian float32 PCM at 16 kHz:

```powershell
node asr_engine.js --pcm speech-16k.f32 [--lang fa] [--words]
```

It prints one JSON line, for example
`{"ok":true,"text":"…","lang":"fa","duration":15.744,"rtf":0.114,"ms_total":2110,…}`,
and exits with code 1 on failure.

## Project structure

```text
TM Voise to Text/
├─ voice_hotkey.py          Voice-typing widget (UI, hotkey, clipboard/paste, settings)
├─ voice_win.py             Win32 helpers: hotkeys, clipboard, SendInput, shortcuts, mutex
├─ voice_recorder.py        Microphone capture + resampling to 16 kHz
├─ asr_engine.js            Node.js wrapper for the TinyASR WASM engine
├─ server.py                Local server + launcher for the web app (stdlib only)
├─ install_shortcuts.py     Creates/refreshes Desktop, Start Menu, Send To, Startup shortcuts
├─ requirements.txt         Python packages (numpy, sounddevice)
├─ voice-config.json        Local settings (created automatically; git-ignored)
├─ app.ico                  Application icon
├─ README.md                English documentation (this file)
├─ README.fa.md             Persian documentation
├─ README-فارسی.txt         Persian in-app guide (opened from the widget's menu)
├─ LICENSE                  GNU GPL v3.0 text
├─ THIRD_PARTY_NOTICES.md   Attribution for bundled third-party components
├─ licenses/                Additional TinyASR exception + Silero VAD MIT license
├─ docs/screenshots/        Screenshots used in this README
├─ app/
│  ├─ index.html            Persian web app + WASM worker code
│  ├─ favicon.ico
│  ├─ tinyasr*.wasm         TinyASR engine builds (plain/Relaxed SIMD, single/multi-thread)
│  └─ models/
│     ├─ fa.tzf.gz          Persian model (34.2 MiB)
│     ├─ silero_vad.onnx.gz Silero VAD
│     └─ tinypar.tpar.gz    Paragraph / punctuation model
└─ runtime/                 Logs, saved widget position, temp audio (created at runtime; git-ignored)
```

## Privacy and offline use

- **No network access at runtime.** The widget does not open any port or make any
  outbound request. The web app's server binds only to `127.0.0.1` and is used
  solely to hand local files to your own browser.
- **No telemetry, no accounts, no cloud.** Audio and transcripts stay in local
  memory, the clipboard, and temporary files under `runtime/tmp` that are deleted
  after each transcription.
- **Open engine assets.** The engine, models, and licenses are in this repository
  so you can inspect exactly what runs.

## Troubleshooting

- **The widget does not appear.** Start it from the desktop/Start Menu shortcut
  *تایپ صوتی فارسی*. Only one instance can run; if you double-click again nothing
  new appears. Check Task Manager for an existing `pythonw.exe` running
  `voice_hotkey.py`. On launch errors, read `runtime/voice.log`.
- **The hotkey does nothing.** Another program may own the combination. Right-click
  the pill → **تنظیمات…** and record a different one. On startup the widget logs
  which hotkey it registered and shows a notice if it had to fall back.
- **A new hotkey is rejected in Settings.** Use at least `Ctrl` or `Alt` plus a
  letter, digit, or special key (Space, Enter, F1–F12, …). Combinations reserved by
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
- **The shortcut points to the wrong place after moving the folder.** Run
  `python install_shortcuts.py` once in the new location.
- **Logs grow.** `runtime/voice.log` is rotated automatically; `runtime/server.log`
  can be deleted while the app is closed and will be recreated.

## Credits and license

- **TinyASR** — speech recognition engine, Persian and paragraph models, and the
  web demo on which the local UI is based — by dkaraush and contributors:
  <https://github.com/dkaraush/tinyasr> (GPL-3.0-or-later with an app-store
  exception; see `LICENSE` and `licenses/TinyASR-LICENSE-EXCEPTION.md`). Models:
  <https://huggingface.co/TelegramMessenger/TinyASR>.
- **Silero VAD** — voice activity detection, MIT license
  (`licenses/Silero-VAD-LICENSE.txt`).
- **This project** — © its contributors. Licensed under the **GNU General Public
  License v3.0 or later** (`LICENSE`), in compliance with TinyASR's license.
- See `THIRD_PARTY_NOTICES.md` for full attribution.

If you redistribute this project or a modified version, you must keep the
license notices and make the corresponding source available, as required by the
GPL.
