#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تایپ صوتی فارسی — TM Voice to Text (widget)

A small always-on-top pill for Windows, completely offline:

  * Global hotkey (default: one short tap of Right Ctrl) starts a microphone
    recording; pressing it again stops and transcribes the speech with the
    offline Shenava Rizeh 32M engine (through asr_engine.js + Node.js).
    Custom key combinations such as Ctrl+Alt+Q remain supported.
  * The transcript is copied to the clipboard and automatically pasted into
    the window that was active when recording started (WhisperFlow-style).
  * Click the pill to start/stop, drag it anywhere, right-click for the menu
    (copy last text, settings, open the full converter app, startup, exit).

Run with pythonw.exe voice_hotkey.py (desktop / Startup shortcuts do this).

Hidden test switches: --simulate-f32, --config, --log, --state, --instance,
--no-single-instance, --quit-after.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

import numpy as np
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import rust_bins
import voice_win
from voice_recorder import (
    TARGET_SR,
    Recorder,
    list_input_devices,
    read_f32,
    resample_to_16k,
    write_f32,
)

# ---------------------------------------------------------------------------
# paths & constants
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
RUNTIME_DIR = ROOT / "runtime"
TMP_DIR = RUNTIME_DIR / "tmp"
LOG_FILE = RUNTIME_DIR / "voice.log"
CONFIG_FILE = ROOT / "voice-config.json"
STATE_FILE = RUNTIME_DIR / "widget-state.json"
ENGINE_JS = ROOT / "asr_engine.js"
SERVER_PY = ROOT / "server.py"
README_FILE = ROOT / "README-فارسی.txt"
ICON_FILE = ROOT / "app.ico"

APP_NAME = "تایپ صوتی فارسی"
MUTEX_DEFAULT = "TMVoiceToTextWidget_v2"
MIN_RECORD_SECONDS = 0.25
DEFAULT_HOTKEY = "rctrl"
FALLBACK_HOTKEYS = ("ctrl+shift+space", "ctrl+alt+space", "ctrl+shift+f9")
OLD_DEFAULT_HOTKEY = "ctrl+alt+q"

THEMES_FILE = ROOT / "app" / "themes.json"
DEFAULT_THEME = "kashi"
DEFAULT_BASE = "dark"

DEFAULT_CONFIG = {
    "hotkey": DEFAULT_HOTKEY,
    "auto_paste": True,
    "max_record_seconds": 120,
    "input_device": None,
    "language": "fa",
    "theme": DEFAULT_THEME,
    "base": DEFAULT_BASE,
}

# theme ---------------------------------------------------------------------
CHROMA = "#010203"       # transparent key colour (never used in the pill)

_FALLBACK_PALETTE = {
    "bg": "#08131F", "surface": "#0E2233", "surface_alt": "#153149", "border": "#2A4C63",
    "text": "#F1F7FA", "muted": "#9BB7C8", "faint": "#5F8197", "accent": "#22B8CF",
    "accent_2": "#3DD6EA", "on_accent": "#04222B", "field": "#10283C", "field_border": "#2A4C63",
    "chip_bg": "#14324A", "chip_border": "#2E5A78", "chip_text": "#E6F4F8", "live": "#D14343",
    "live_soft": "#FECACA", "success": "#34D399", "success_soft": "#6EE7B7", "info": "#38BDF8",
    "info_soft": "#7DD3FC", "info_bg": "#0C4A6E", "info_border": "#1D4ED8", "error": "#EF4444",
    "error_soft": "#FCA5A5", "hl": "#5B4A1F", "glow": "#22B8CF", "pattern": "#D9A441",
    "pattern_soft": "#163A52", "shadow": "rgba(0, 0, 0, 0.45)",
}
_THEMES_CACHE: dict | None = None


def load_themes(path: Path | None = None) -> dict:
    """Load app/themes.json (shared by the widget and the offline web app)."""
    global _THEMES_CACHE
    if path is None and _THEMES_CACHE is not None:
        return _THEMES_CACHE
    p = Path(path) if path is not None else THEMES_FILE
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("themes"), list) or not data["themes"]:
            raise ValueError("invalid themes file")
    except Exception as exc:
        log("themes not readable, using fallback: %r" % (exc,))
        data = {
            "version": 1,
            "default": {"theme": DEFAULT_THEME, "base": DEFAULT_BASE},
            "themes": [{
                "id": DEFAULT_THEME, "name": "کاشی ایرانی", "tagline": "", "motif": "kashi",
                "bases": {"dark": dict(_FALLBACK_PALETTE), "light": dict(_FALLBACK_PALETTE)},
            }],
        }
    if path is None:
        _THEMES_CACHE = data
    return data


def theme_ids(themes: dict | None = None) -> list[str]:
    data = themes or load_themes()
    return [str(t.get("id")) for t in data.get("themes", []) if isinstance(t, dict) and t.get("id")]


def get_theme(themes: dict, theme_id: str) -> dict:
    for t in themes.get("themes", []):
        if isinstance(t, dict) and t.get("id") == theme_id:
            return t
    return themes["themes"][0]


def normalize_theme(theme, base, themes: dict | None = None) -> tuple[str, str]:
    data = themes or load_themes()
    ids = theme_ids(data)
    t = str(theme or "").strip().lower()
    if t not in ids:
        t = str((data.get("default") or {}).get("theme") or ids[0])
        if t not in ids:
            t = ids[0]
    b = str(base or "").strip().lower()
    if b not in ("dark", "light"):
        b = str((data.get("default") or {}).get("base") or DEFAULT_BASE)
        if b not in ("dark", "light"):
            b = "light" if "dark" not in get_theme(data, t).get("bases", {}) else "dark"
    return t, b


def theme_palette(themes: dict, theme_id: str, base: str) -> dict:
    theme_id, base = normalize_theme(theme_id, base, themes)
    theme = get_theme(themes, theme_id)
    palette = dict(_FALLBACK_PALETTE)
    raw = (theme.get("bases") or {}).get(base) or {}
    if isinstance(raw, dict):
        palette.update({k: v for k, v in raw.items() if isinstance(v, str)})
    return palette


class UserError(Exception):
    """An error whose message is written for the user (Persian)."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def log(message: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def rotate_log_if_needed(limit: int = 400_000) -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > limit:
            backup = LOG_FILE.with_suffix(LOG_FILE.suffix + ".1")
            if backup.exists():
                backup.unlink()
            LOG_FILE.rename(backup)
    except Exception:
        pass


def cleanup_tmp() -> None:
    try:
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        for p in TMP_DIR.glob("rec-*.f32"):
            try:
                p.unlink()
            except OSError:
                pass
    except Exception:
        pass


def save_json_atomic(path: Path, data) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:6])
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(str(tmp), str(path))
        return True
    except Exception:
        log("could not write %s: %s" % (path, traceback.format_exc(limit=1).strip()))
        return False


def load_config(path: Path) -> dict:
    """Load voice-config.json, migrating the v1 default hotkey to Right Ctrl.

    * missing or old-default ``ctrl+alt+q`` -> single-tap ``rctrl``
    * any other custom hotkey is preserved untouched
    * missing/invalid ``theme`` and ``base`` fall back to کاشی ایرانی / تیره
    The migrated file is written back so the change survives the next launch.
    """
    cfg = dict(DEFAULT_CONFIG)
    dirty = False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            raw_hotkey = data.get("hotkey")
            if isinstance(raw_hotkey, str) and raw_hotkey.strip():
                hotkey = raw_hotkey.strip()
                try:
                    hotkey = voice_win.parse_hotkey(hotkey).canonical
                except ValueError:
                    pass  # leave invalid custom value for the widget to report/reset
                if hotkey == OLD_DEFAULT_HOTKEY:
                    hotkey = DEFAULT_HOTKEY
                cfg["hotkey"] = hotkey
                if hotkey != raw_hotkey:
                    dirty = True
            else:
                cfg["hotkey"] = DEFAULT_HOTKEY
                dirty = True
            if isinstance(data.get("auto_paste"), bool):
                cfg["auto_paste"] = data["auto_paste"]
            if isinstance(data.get("max_record_seconds"), (int, float)):
                cfg["max_record_seconds"] = max(10, min(300, int(data["max_record_seconds"])))
            if isinstance(data.get("input_device"), int):
                cfg["input_device"] = int(data["input_device"])
            elif data.get("input_device") is None:
                cfg["input_device"] = None
            if isinstance(data.get("language"), str) and data["language"].strip():
                cfg["language"] = data["language"].strip()
            theme, base = normalize_theme(data.get("theme"), data.get("base"), load_themes())
            cfg["theme"], cfg["base"] = theme, base
            if data.get("theme") != theme or data.get("base") != base:
                dirty = True
            if dirty:
                save_json_atomic(path, cfg)
    except FileNotFoundError:
        pass
    except Exception as exc:
        log("config not readable, using defaults: %r" % (exc,))
    return cfg


def clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def fmt_time(seconds: float) -> str:
    s = max(0, int(seconds))
    # Latin digits in a timer stay unambiguous at small sizes (Persian zero is just a dot)
    return "%02d:%02d" % (s // 60, s % 60)


def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _mix_hex(a: str, b: str, t: float) -> str:
    t = clamp(t, 0.0, 1.0)
    ca = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    cb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    cc = [round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3)]
    return "#%02X%02X%02X" % tuple(cc)


def find_node() -> str:
    found = shutil.which("node")
    if found:
        return found
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "nodejs" / "node.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "nodejs" / "node.exe",
        Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "Programs" / "nodejs" / "node.exe",
    ]
    for p in candidates:
        try:
            if p.is_file():
                return str(p)
        except OSError:
            pass
    return ""


_ENGINE_DAEMON: subprocess.Popen | None = None
_ENGINE_DAEMON_LOCK = threading.Lock()


def engine_command() -> list[str]:
    """Prefer the Rust engine; fall back to asr_engine.js on Node.js."""
    rust = rust_bins.engine()
    if rust:
        return [rust]
    node = find_node()
    return [node, str(ENGINE_JS)] if node and ENGINE_JS.is_file() else []


def reset_engine_daemon() -> None:
    """Forget a broken daemon so that the next request starts a fresh one."""
    global _ENGINE_DAEMON
    proc, _ENGINE_DAEMON = _ENGINE_DAEMON, None
    if proc is not None:
        try:
            proc.kill()
        except OSError:
            pass


def get_engine_daemon():
    """Start (once) the persistent `asr_engine.js --daemon` process."""
    global _ENGINE_DAEMON
    if _ENGINE_DAEMON is None:
        command = engine_command()
        if not command:
            raise RuntimeError("no speech engine (Rust binary or Node.js) found")
        proc = subprocess.Popen(
            command + ["--daemon"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            encoding="utf-8",
            cwd=str(ROOT),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        ready = proc.stdout.readline() if proc.stdout is not None else ""
        if not ready or '"ready"' not in ready:
            raise RuntimeError("engine daemon did not become ready: %r" % (ready,))
        _ENGINE_DAEMON = proc
    return _ENGINE_DAEMON


def send_engine_request(payload: dict) -> dict:
    """Send one JSON request to the persistent engine daemon and return its JSON response."""
    proc = get_engine_daemon()
    try:
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
    except (BrokenPipeError, ValueError, OSError):
        reset_engine_daemon()
        raise RuntimeError("engine daemon stdin is closed")
    line = proc.stdout.readline() if proc.stdout is not None else ""
    if not line:
        reset_engine_daemon()
        raise RuntimeError("engine daemon closed stdout")
    return json.loads(line)


def pythonw_path() -> str:
    try:
        p = Path(sys.executable).with_name("pythonw.exe")
        if p.is_file():
            return str(p)
    except Exception:
        pass
    return sys.executable


def _thread_excepthook(args) -> None:
    try:
        log("thread exception (%s): %s" % (
            getattr(args.thread, "name", "?"),
            "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)).strip(),
        ))
    except Exception:
        pass


# ===========================================================================
# the widget
# ===========================================================================
class VoiceWidget:
    def __init__(self, args, config: dict, node_path: str):
        self.args = args
        self.config = config
        self.node_path = node_path or ""
        self._engine_ready = bool(engine_command())
        self._engine_error = "موتور تبدیل (Node.js یا asr_engine.js) پیدا نشد؛ نصب برنامه را بررسی کنید."

        # theme / palette (4 themes x dark/light, shared with the web app)
        self._themes = load_themes()
        self._theme_id, self._base = normalize_theme(config.get("theme"), config.get("base"), self._themes)
        self.theme_meta = get_theme(self._themes, self._theme_id)
        self.palette = theme_palette(self._themes, self._theme_id, self._base)

        # runtime state
        self.state = "idle"                # idle | recording | processing | done | error
        self._gen = 0
        self._closing = False
        self._commands: "queue.Queue[tuple]" = queue.Queue()
        self._recorder: Recorder | None = None
        self._rec_start = 0.0
        self._proc_start = 0.0
        self._phase = 0.0
        self._bars: list[float] = []
        self._levels: list[float] = []
        self._rec_target = 0
        self._sim_audio: np.ndarray | None = None
        self._sim_duration = 0.0
        self._last_external_fg = 0
        self.last_text = ""
        self.done_icon = "ok"
        self.done_title = ""
        self.done_note = ""
        self.error_msg = ""
        self._state_deadline = 0.0
        self._drag = None
        self._pos = [0, 0]
        self._settings_win: tk.Toplevel | None = None
        self._settings_theme = self._theme_id
        self._settings_base = self._base
        self._settings_original = (self._theme_id, self._base)
        self._settings_draft: dict | None = None
        self._hk_hint_kind = "muted"
        self._menu = None
        self._menu_startup_var: tk.BooleanVar | None = None
        self._hotkey_listener = None
        self._active_spec = None
        self._requested_spec = None
        self._hotkey_error = ""
        self._settings_resume_spec = None
        self._pending_spec = None
        self._init_notice = None
        self._init_error = ""
        self._mutex_handle = None

        # test / simulation input
        if getattr(args, "simulate_f32", None):
            try:
                sim = read_f32(args.simulate_f32)
                if sim.size > 0:
                    self._sim_audio = sim
                    self._sim_duration = float(sim.size) / TARGET_SR
                    log("simulation audio loaded: %.2fs" % self._sim_duration)
            except Exception as exc:
                log("could not load simulation audio: %r" % (exc,))

        # misc
        if getattr(args, "instance", MUTEX_DEFAULT) != MUTEX_DEFAULT and not args.no_single_instance:
            self._mutex_handle, created = voice_win.acquire_mutex(args.instance)
            if not created:
                raise RuntimeError("another test instance is already running")
        try:
            self._ui_state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if not isinstance(self._ui_state, dict):
                self._ui_state = {}
        except Exception:
            self._ui_state = {}

        # requested hotkey
        try:
            self._requested_spec = voice_win.parse_hotkey(str(config.get("hotkey") or DEFAULT_HOTKEY))
        except ValueError as exc:
            log("configured hotkey invalid (%r); using default: %s" % (config.get("hotkey"), exc))
            config["hotkey"] = DEFAULT_HOTKEY
            self._requested_spec = voice_win.parse_hotkey(DEFAULT_HOTKEY)

        self._build_ui()
        self._init_hotkey()
        self._render()
        if self._init_notice:
            self._flash_notice(*self._init_notice, seconds=7.0)
        elif self._init_error:
            self._set_error(self._init_error, seconds=9.0)
        log("widget ready (state=%s, hotkey=%s, auto_paste=%s, theme=%s/%s, node=%s, sim=%s)" % (
            self.state,
            self._active_spec.canonical if self._active_spec else "none",
            config.get("auto_paste"), self._theme_id, self._base, self.node_path or "missing",
            "yes" if self._sim_audio is not None else "no",
        ))
        self.root.after(33, self._pump)
        if getattr(args, "quit_after", 0):
            self.root.after(int(float(args.quit_after) * 1000), self.quit_app)

    # ------------------------------------------------------------------ UI setup
    def _build_ui(self) -> None:
        self.root = tk.Tk()
        self.root.title(APP_NAME)
        self.root.overrideredirect(True)
        self.root.configure(bg=CHROMA)
        try:
            self.root.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            self.root.wm_attributes("-transparentcolor", CHROMA)
        except tk.TclError:
            pass
        try:
            if ICON_FILE.is_file():
                self.root.iconbitmap(str(ICON_FILE))
        except tk.TclError:
            pass
        self.W, self.H = 460, 82
        self.canvas = tk.Canvas(self.root, width=self.W, height=self.H, bg=CHROMA,
                                highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        self.f_title = tkfont.Font(family="Segoe UI", size=12, weight="bold")
        self.f_done = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        self.f_sub = tkfont.Font(family="Segoe UI", size=9)
        self.f_chip = tkfont.Font(family="Segoe UI", size=9, weight="bold")
        self.f_timer = tkfont.Font(family="Segoe UI", size=12, weight="bold")
        self.f_tiny = tkfont.Font(family="Segoe UI", size=8)
        self.f_icon = tkfont.Font(family="Segoe UI", size=12, weight="bold")

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", self._on_context_menu)
        self.root.report_callback_exception = self._tk_error

        # initial position: saved position, otherwise top-centre of the primary screen
        saved = self._ui_state.get("position")
        if isinstance(saved, list) and len(saved) == 2 and all(isinstance(v, (int, float)) for v in saved):
            x, y = int(saved[0]), int(saved[1])
        else:
            pw, _ph = voice_win.primary_screen_size()
            x, y = (pw - self.W) // 2, 16
        self._pos = list(self._clamp_pos(x, y))
        self.root.geometry("%dx%d+%d+%d" % (self.W, self.H, self._pos[0], self._pos[1]))

    def _tk_error(self, exc, val, tb) -> None:
        log("Tk error: " + "".join(traceback.format_exception(exc, val, tb)).strip())

    def _clamp_pos(self, x: int, y: int) -> tuple[int, int]:
        try:
            vx, vy, vw, vh = voice_win.virtual_screen_bounds()
        except Exception:
            vx, vy, vw, vh = 0, 0, 1920, 1080
        nx = max(vx, min(int(x), vx + vw - self.W))
        ny = max(vy, min(int(y), vy + vh - self.H))
        return nx, ny

    def _save_ui_state(self) -> None:
        self._ui_state["position"] = [int(self._pos[0]), int(self._pos[1])]
        save_json_atomic(STATE_FILE, self._ui_state)

    def _save_config(self) -> None:
        save_json_atomic(CONFIG_FILE, self.config)

    # ---------------------------------------------------------------- hotkeys
    def _hotkey_callback(self) -> None:
        self._commands.put(("hotkey",))

    def _stop_hotkey(self) -> None:
        listener, self._hotkey_listener = self._hotkey_listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass

    def _try_hotkey(self, spec) -> tuple[bool, str]:
        self._stop_hotkey()
        try:
            listener = voice_win.register_hotkey(spec, self._hotkey_callback)
        except voice_win.HotkeyError as exc:
            self._hotkey_error = str(exc)
            log("hotkey %s not available: %s" % (spec.canonical, exc))
            return False, str(exc)
        self._hotkey_listener = listener
        self._active_spec = spec
        self._hotkey_error = ""
        log("hotkey registered: %s" % spec.display)
        return True, ""

    def _init_hotkey(self) -> None:
        self._active_spec = None
        wanted = self._requested_spec
        ok, err = self._try_hotkey(wanted)
        if not ok:
            # On the default hotkey, silently try a few alternatives if another app owns it.
            if wanted.canonical == DEFAULT_HOTKEY:
                for fb in FALLBACK_HOTKEYS:
                    try:
                        fb_spec = voice_win.parse_hotkey(fb)
                    except ValueError:
                        continue
                    ok2, _err2 = self._try_hotkey(fb_spec)
                    if ok2:
                        self._requested_spec = fb_spec
                        self.config["hotkey"] = fb_spec.canonical
                        self._save_config()
                        self._init_notice = (
                            "کلید میانبر تغییر کرد",
                            "%s قبلاً اشغال بود؛ از %s استفاده می‌شود. برای تغییر: راست‌کلیک ← تنظیمات" % (
                                wanted.display, fb_spec.display),
                        )
                        ok = True
                        break
        if not ok:
            self._active_spec = None
            self._init_error = (
                "کلید میانبر در دسترس نیست (%s). راست‌کلیک ← تنظیمات را باز کنید و کلید دیگری انتخاب کنید." % err
            )

    # ------------------------------------------------------------- drawing
    def _p(self, key: str) -> str:
        return self.palette.get(key) or _FALLBACK_PALETTE.get(key, "#000000")

    @staticmethod
    def _luminance(hex_color: str) -> float:
        try:
            rgb = [int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
            lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
            return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        except Exception:
            return 0.0

    def _ink_on(self, bg: str) -> str:
        """Pick white or a very dark ink, whichever contrasts better with bg."""
        return "#FFFFFF" if self._luminance(bg) <= 0.18 else "#0A141C"

    def _round_rect(self, x0, y0, x1, y1, r, **kwargs):
        r = max(0.0, min(float(r), (x1 - x0) / 2.0, (y1 - y0) / 2.0))
        seg = 9
        pts: list[float] = []
        corners = [
            (x1 - r, y0 + r, -math.pi / 2, 0.0),            # top-right
            (x1 - r, y1 - r, 0.0, math.pi / 2),             # bottom-right
            (x0 + r, y1 - r, math.pi / 2, math.pi),         # bottom-left
            (x0 + r, y0 + r, math.pi, 3 * math.pi / 2),     # top-left
        ]
        for cx, cy, a0, a1 in corners:
            for i in range(seg + 1):
                a = a0 + (a1 - a0) * i / seg
                pts.append(cx + r * math.cos(a))
                pts.append(cy + r * math.sin(a))
        return self.canvas.create_polygon(pts, smooth=False, **kwargs)

    def _fit_text(self, text: str, font: tkfont.Font, max_px: float) -> str:
        text = " ".join((text or "").split())
        if not text:
            return ""
        if font.measure(text) <= max_px:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if font.measure(text[:mid].rstrip() + "…") <= max_px:
                lo = mid
            else:
                hi = mid - 1
        return (text[:lo].rstrip() + "…") if lo > 0 else "…"

    def _draw_mic(self, cx: float, cy: float, color: str = "#FFFFFF") -> None:
        c = self.canvas
        self._round_rect(cx - 5, cy - 13, cx + 5, cy + 3, 5, fill=color, outline="")
        c.create_line(
            cx - 9, cy - 1, cx - 9, cy + 3, cx - 5, cy + 8, cx, cy + 10,
            cx + 5, cy + 8, cx + 9, cy + 3, cx + 9, cy - 1,
            smooth=True, width=2.2, fill=color, capstyle=tk.ROUND, joinstyle=tk.ROUND,
        )
        c.create_line(cx, cy + 10, cx, cy + 14, width=2.2, fill=color, capstyle=tk.ROUND)
        c.create_line(cx - 5, cy + 14, cx + 5, cy + 14, width=2.2, fill=color, capstyle=tk.ROUND)

    def _draw_check(self, cx: float, cy: float, color: str = "#FFFFFF") -> None:
        self.canvas.create_line(cx - 8, cy, cx - 2, cy + 6, cx + 9, cy - 7,
                                width=2.8, fill=color, capstyle=tk.ROUND, joinstyle=tk.ROUND)

    def _draw_bang(self, cx: float, cy: float, color: str = "#FFFFFF") -> None:
        self.canvas.create_line(cx, cy - 9, cx, cy + 2, width=2.8, fill=color, capstyle=tk.ROUND)
        self.canvas.create_oval(cx - 1.8, cy + 6, cx + 1.8, cy + 9.6, fill=color, outline="")

    def _draw_star8(self, cx: float, cy: float, r: float, fill: str, inner: float = 0.46) -> None:
        pts: list[float] = []
        for i in range(16):
            a = -math.pi / 2 + i * math.pi / 8
            rr = r if i % 2 == 0 else r * inner
            pts.extend((cx + rr * math.cos(a), cy + rr * math.sin(a)))
        self.canvas.create_polygon(pts, fill=fill, outline="")

    def _draw_diamond(self, cx: float, cy: float, rx: float, ry: float, fill: str) -> None:
        self.canvas.create_polygon(cx, cy - ry, cx + rx, cy, cx, cy + ry, cx - rx, cy,
                                   fill=fill, outline="")

    def _draw_snowflake(self, cx: float, cy: float, r: float, color: str) -> None:
        c = self.canvas
        for k in range(3):
            a = k * math.pi / 3 + math.pi / 6
            dx, dy = r * math.cos(a), r * math.sin(a)
            c.create_line(cx - dx, cy - dy, cx + dx, cy + dy, fill=color, width=1.2, capstyle=tk.ROUND)
        for k in range(6):
            a = k * math.pi / 3 + math.pi / 6
            bx, by = cx + math.cos(a) * r * 0.62, cy + math.sin(a) * r * 0.62
            for s in (-1, 1):
                b = a + s * math.pi / 3
                c.create_line(bx, by, bx + math.cos(b) * r * 0.3, by + math.sin(b) * r * 0.3,
                              fill=color, width=1.0, capstyle=tk.ROUND)

    def _draw_pine(self, cx: float, cy: float, h: float, fill: str, trunk: str) -> None:
        c = self.canvas
        w = h * 0.64
        c.create_polygon(cx, cy - h * 0.55, cx - w * 0.55, cy - h * 0.02, cx + w * 0.55, cy - h * 0.02,
                         fill=fill, outline="")
        c.create_polygon(cx, cy - h * 0.30, cx - w * 0.42, cy + h * 0.14, cx + w * 0.42, cy + h * 0.14,
                         fill=fill, outline="")
        c.create_rectangle(cx - w * 0.09, cy + h * 0.14, cx + w * 0.09, cy + h * 0.34, fill=trunk, outline="")

    def _draw_pill_motif(self) -> None:
        """Subtle static decoration for the active theme, drawn behind the content."""
        c = self.canvas
        soft, strong = self._p("pattern_soft"), self._p("pattern")
        motif = str(self.theme_meta.get("motif") or self._theme_id)
        by = self.H - 14.0
        if motif == "kashi":
            for i in range(8):
                x = 34.0 + i * 18.0
                if i in (2, 5):
                    self._draw_star8(x, by, 4.6, strong)
                else:
                    self._draw_diamond(x, by, 3.2, 3.2, soft)
            c.create_line(26, self.H - 9, 168, self.H - 9, fill=soft, width=1)
        elif motif == "kaghaz":
            for y in (self.H - 19, self.H - 8):
                c.create_line(26, y, self.W - 96, y, fill=soft, width=1)
            pts: list[float] = []
            for i in range(14):
                pts.extend((32.0 + i * 6.4, self.H - 13.5 + 2.0 * math.sin(i * 0.7)))
            c.create_line(*pts, fill=strong, width=1.4, smooth=True, capstyle=tk.ROUND)
            c.create_oval(104, self.H - 16.5, 109, self.H - 11.5, fill=strong, outline="")
        elif motif == "karbon":
            y0, y1, span = self.H - 24.0, self.H - 9.0, 14.0
            x = 26.0
            while x < 168.0:
                c.create_line(x, y0, x + span / 2.0, y1, fill=soft, width=1)
                c.create_line(x + span / 2.0, y1, x + span, y0, fill=soft, width=1)
                x += span
            c.create_line(26, y1 + 2.0, 168, y1 + 2.0, fill=strong, width=1)
        elif motif == "christmas":
            for i, x in enumerate((34.0, 58.0, 82.0)):
                self._draw_snowflake(x, by, 5.2, strong if i == 1 else soft)
            self._draw_pine(112.0, by - 1.0, 14.0, soft, strong)
            self._draw_star8(138.0, by, 3.6, strong)
            c.create_line(28, self.H - 8.8, 154, self.H - 8.8, fill=soft, width=1)

    def _render(self) -> None:
        if self._closing:
            return
        c = self.canvas
        try:
            c.delete("all")
        except tk.TclError:
            return
        W, H, PAD = self.W, self.H, 6
        p = self._p
        # pill background + static theme motif
        self._round_rect(PAD, PAD, W - PAD, H - PAD, 34, fill=p("surface"), outline=p("border"), width=1)
        self._draw_pill_motif()
        cx, cy, R = W - PAD - 38, H / 2.0, 22.0
        tx = cx - R - 14
        state = self.state

        # icon circle ------------------------------------------------
        if state == "idle":
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=p("accent"), outline="")
            self._draw_mic(cx, cy, self._ink_on(p("accent")))
            self._render_idle(tx)
        elif state == "recording":
            pulse = 0.5 + 0.5 * math.sin(self._phase * 2.0 * math.pi / 1.05)
            ring_r = R + 4 + pulse * 5
            ring_col = _mix_hex(p("surface_alt"), p("live"), 0.35 + 0.65 * pulse)
            c.create_oval(cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r,
                          outline=ring_col, width=2)
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=p("live"), outline="")
            self._round_rect(cx - 5, cy - 5, cx + 5, cy + 5, 2.5, fill=self._ink_on(p("live")), outline="")
            self._render_recording(tx, cy)
        elif state == "processing":
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=p("info_bg"), outline=p("info_border"), width=1)
            c.create_oval(cx - R + 6, cy - R + 6, cx + R - 6, cy + R - 6,
                          outline=p("surface_alt"), width=3.2)
            start = (self._phase * 250.0) % 360.0
            c.create_arc(cx - R + 6, cy - R + 6, cx + R - 6, cy + R - 6,
                         start=start, extent=105, style=tk.ARC,
                         outline=p("info"), width=3.2)
            self._render_processing(tx, cy)
        elif state == "done":
            fill = p("success") if self.done_icon == "ok" else p("accent")
            ink = self._ink_on(fill)
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=fill, outline="")
            if self.done_icon == "ok":
                self._draw_check(cx, cy, ink)
            else:
                c.create_text(cx, cy - 0.5, text="i", fill=ink, font=self.f_icon)
            self._render_done(tx)
        else:  # error
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=p("error"), outline="")
            self._draw_bang(cx, cy, self._ink_on(p("error")))
            self._render_error(tx)

    def _active_is_tap(self) -> bool:
        spec = self._active_spec or self._requested_spec
        return bool(spec is not None and getattr(spec, "tap_only", False))

    def _render_idle(self, tx: float) -> None:
        c = self.canvas
        p = self._p
        spec = self._active_spec or self._requested_spec
        chip = spec.display if spec is not None else "—"
        c.create_text(tx, 31, text="تایپ صوتی فارسی", anchor="e", fill=p("text"), font=self.f_title)
        if self._active_spec is not None:
            if self._active_is_tap():
                sub = "یک ضربهٔ کوتاه Right Ctrl بزنید و صحبت کنید"
            else:
                sub = "کلید میانبر را بزنید و صحبت کنید"
        else:
            sub = "برای تنظیم، راست‌کلیک کنید"
        c.create_text(tx, 52, text=sub, anchor="e", fill=p("muted"), font=self.f_sub)
        # hotkey chip on the left
        chip_w = max(92.0, float(self.f_chip.measure(chip)) + 28.0)
        x0, x1 = 24.0, min(24.0 + chip_w, 178.0)
        self._round_rect(x0, 25, x1, 57, 12, fill=p("chip_bg"), outline=p("chip_border"), width=1)
        c.create_text((x0 + x1) / 2.0, 41, text=chip, anchor="center",
                      fill=p("chip_text") if self._active_spec is not None else p("error_soft"),
                      font=self.f_chip)

    def _render_recording(self, tx: float, cy: float) -> None:
        c = self.canvas
        p = self._p
        c.create_text(tx, 31, text="در حال ضبط صدا…", anchor="e", fill=p("text"), font=self.f_title)
        stop_sub = "برای پایان، دوباره Right Ctrl را بزنید" if self._active_is_tap() else "برای پایان، دوباره کلید میانبر را بزنید"
        c.create_text(tx, 52, text=stop_sub, anchor="e", fill=p("muted"), font=self.f_sub)
        bars = self._bars[-(14):]
        if len(bars) < 14:
            bars = [0.0] * (14 - len(bars)) + bars
        for i, v in enumerate(bars):
            x = 27.0 + i * 6.6
            h = 5.0 + 24.0 * clamp(v, 0.0, 1.0)
            col = p("live_soft") if i == len(bars) - 1 else p("live")
            c.create_line(x, cy - h / 2.0, x, cy + h / 2.0, width=3.4, fill=col, capstyle=tk.ROUND)
        elapsed = max(0.0, time.perf_counter() - self._rec_start)
        c.create_text(165, cy + 1, text=fmt_time(elapsed), anchor="e", fill=p("text"), font=self.f_timer)

    def _render_processing(self, tx: float, cy: float) -> None:
        c = self.canvas
        p = self._p
        c.create_text(tx, 31, text="در حال تبدیل به متن…", anchor="e", fill=p("text"), font=self.f_title)
        c.create_text(tx, 52, text="موتور آفلاین Shenava Rizeh در حال کار است", anchor="e",
                      fill=p("muted"), font=self.f_sub)
        for i, x in enumerate((70.0, 82.0, 94.0)):
            dy = 4.5 * math.sin(self._phase * 7.0 - i * 1.15)
            c.create_oval(x - 4, cy - 4 + dy, x + 4, cy + 4 + dy,
                          fill=p("info") if i == 0 else p("info_soft"), outline="")

    def _render_done(self, tx: float) -> None:
        c = self.canvas
        p = self._p
        title = self._fit_text(self.done_title, self.f_done, tx - 24)
        note = self._fit_text(self.done_note, self.f_sub, tx - 24)
        c.create_text(tx, 31, text=title, anchor="e", fill=p("text"), font=self.f_done)
        note_col = p("success_soft") if self.done_icon == "ok" else p("info_soft")
        c.create_text(tx, 52, text=note, anchor="e", fill=note_col, font=self.f_sub)

    def _render_error(self, tx: float) -> None:
        c = self.canvas
        p = self._p
        c.create_text(tx, 31, text="انجام نشد", anchor="e", fill=p("text"), font=self.f_title)
        msg = self._fit_text(self.error_msg, self.f_sub, tx - 24)
        c.create_text(tx, 52, text=msg, anchor="e", fill=p("error_soft"), font=self.f_sub)
        c.create_text(26, 41, text="راست‌کلیک = منو", anchor="w", fill=p("muted"), font=self.f_tiny)

    # -------------------------------------------------------- state changes
    def _set_idle(self) -> None:
        self.state = "idle"
        self._state_deadline = 0.0
        self._bars = []
        self._levels = []
        self._render()

    def _set_error(self, message: str, seconds: float = 4.8) -> None:
        self.state = "error"
        self.error_msg = message
        self._state_deadline = time.monotonic() + seconds
        self._render()
        log("error state: %s" % message)

    def _flash_text(self, text: str, note: str, seconds: float = 3.0) -> None:
        self.state = "done"
        self.done_icon = "ok"
        self.done_title = " ".join((text or "").split())
        self.done_note = note
        self._state_deadline = time.monotonic() + seconds
        self._render()

    def _flash_notice(self, title: str, note: str, seconds: float = 3.0) -> None:
        self.state = "done"
        self.done_icon = "info"
        self.done_title = title
        self.done_note = note
        self._state_deadline = time.monotonic() + seconds
        self._render()

    def _target_window(self) -> int:
        fg = voice_win.foreground_window()
        if fg and not voice_win.is_own_window(fg):
            return fg
        return self._last_external_fg

    # ------------------------------------------------------ mouse / dragging
    def _on_press(self, event) -> None:
        self._drag = {
            "wx": self._pos[0], "wy": self._pos[1],
            "sx": event.x_root, "sy": event.y_root, "moved": False,
        }

    def _on_drag(self, event) -> None:
        d = self._drag
        if not d:
            return
        dx = event.x_root - d["sx"]
        dy = event.y_root - d["sy"]
        if not d["moved"] and abs(dx) + abs(dy) > 4:
            d["moved"] = True
        if d["moved"]:
            nx, ny = self._clamp_pos(d["wx"] + dx, d["wy"] + dy)
            if [nx, ny] != self._pos:
                self._pos = [nx, ny]
                self.root.geometry("%dx%d+%d+%d" % (self.W, self.H, nx, ny))

    def _on_release(self, event) -> None:
        d, self._drag = self._drag, None
        if not d:
            return
        if d["moved"]:
            self._save_ui_state()
            return
        # a plain click (no drag) toggles the microphone / copies the last text
        if self.state == "recording":
            self._stop_and_process()
        elif self.state == "processing":
            pass
        elif self.state == "done":
            if self.done_icon == "ok" and self.last_text:
                self._copy_last(flash=True)
            else:
                self._start_recording()
        else:
            self._start_recording()

    # ------------------------------------------------------------ main loop
    def _pump(self) -> None:
        if self._closing:
            return
        try:
            fg = voice_win.foreground_window()
            if fg and not voice_win.is_own_window(fg):
                self._last_external_fg = fg

            while True:
                try:
                    event = self._commands.get_nowait()
                except queue.Empty:
                    break
                self._handle_event(event)

            if self.state == "recording":
                self._record_tick()
                if self.state == "recording":
                    self._render()
            elif self.state == "processing":
                self._phase = time.perf_counter() - self._proc_start
                self._render()
            elif self.state == "done":
                if time.monotonic() >= self._state_deadline:
                    self._set_idle()
            elif self.state == "error":
                if time.monotonic() >= self._state_deadline and self._active_spec is not None:
                    self._set_idle()
        except Exception:
            log("pump error: " + traceback.format_exc().strip())
        finally:
            if not self._closing:
                try:
                    self.root.after(33, self._pump)
                except tk.TclError:
                    pass

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "hotkey":
            self._toggle_recording()
        elif kind == "asr_done":
            _, gen, payload = event
            if gen == self._gen and self.state == "processing":
                self._finish_asr(payload)

    def _toggle_recording(self) -> None:
        if self.state == "processing":
            return
        if self.state == "recording":
            self._stop_and_process()
        else:
            self._start_recording()

    # ----------------------------------------------------------- recording
    def _start_recording(self) -> None:
        if self.state == "recording":
            return
        if self.state == "processing":
            return
        if not self._engine_ready:
            self._set_error(self._engine_error, seconds=6.0)
            return
        self._gen += 1
        self._rec_target = self._target_window()
        self._rec_start = time.perf_counter()
        self._phase = 0.0
        self._bars = []
        self._levels = []
        if self._sim_audio is not None:
            self._recorder = None
        else:
            rec = Recorder(self.config.get("input_device"))
            try:
                rec.start()
            except Exception as exc:
                log("microphone start failed: %r" % (exc,))
                try:
                    rec.abort()
                except Exception:
                    pass
                self._recorder = None
                self._set_error("دسترسی به میکروفون ممکن نشد؛ اتصال میکروفون را بررسی کنید.", seconds=5.5)
                return
            self._recorder = rec
        self.state = "recording"
        self._state_deadline = 0.0
        self._render()
        log("recording started (sim=%s, target=%s)" % (self._sim_audio is not None, self._rec_target))

    def _record_tick(self) -> None:
        wall = max(0.0, time.perf_counter() - self._rec_start)
        max_seconds = int(self.config.get("max_record_seconds") or 120)
        if self._sim_audio is not None:
            self._phase = wall
            lvl = 0.10 + 0.12 * abs(math.sin(wall * 5.1)) + 0.06 * abs(math.sin(wall * 11.7 + 0.8))
            bar = clamp(math.sqrt(lvl * 3.2) + 0.03 * math.sin(wall * 19.0), 0.05, 1.0)
            self._bars.append(bar)
            self._bars = self._bars[-14:]
            if wall >= min(self._sim_duration, max_seconds) and self._sim_duration > 0:
                self._stop_and_process()
            return
        rec = self._recorder
        if rec is None:
            self._stop_and_process()
            return
        if rec.last_exception is not None:
            exc = rec.last_exception
            rec.last_exception = None
            log("microphone callback error: %r" % (exc,))
            self._recorder = None
            try:
                rec.abort()
            except Exception:
                pass
            self._gen += 1
            self._set_error("میکروفون قطع شد؛ دوباره تلاش کنید.", seconds=4.5)
            return
        self._phase = wall
        lvl = rec.level
        self._levels.append(lvl)
        self._levels = self._levels[-40:]
        bar = clamp(math.sqrt(max(lvl, 0.0) * 9.0) + 0.02 * math.sin(wall * 21.0), 0.05, 1.0)
        self._bars.append(bar)
        self._bars = self._bars[-14:]
        if wall >= max_seconds:
            self._stop_and_process()

    def _stop_and_process(self) -> None:
        if self.state != "recording":
            return
        self._gen += 1
        gen = self._gen
        self.state = "processing"
        self._proc_start = time.perf_counter()
        self._phase = 0.0
        fg = voice_win.foreground_window()
        if fg and not voice_win.is_own_window(fg):
            target = fg
        else:
            target = self._rec_target
        rec, self._recorder = self._recorder, None
        sim = self._sim_audio is not None
        wall = max(0.0, time.perf_counter() - self._rec_start)
        cfg = dict(self.config)
        self._render()
        log("recording stopped after %.2fs; processing" % wall)
        worker = threading.Thread(
            target=self._process_worker, args=(gen, rec, sim, target, wall, cfg),
            name="TMVoiceASR", daemon=True,
        )
        worker.start()

    def _run_engine(self, pcm_path: Path, lang: str) -> dict:
        try:
            data = send_engine_request({"pcm": str(pcm_path)})
            if not isinstance(data, dict):
                raise RuntimeError("engine daemon returned non-JSON")
            if not data.get("ok"):
                log("engine error: %s" % str(data.get("error", ""))[:900])
            return data
        except Exception:
            # fall back to the one-shot node invocation
            cmd = engine_command() + ["--pcm", str(pcm_path), "--lang", lang]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, timeout=300,
                                  creationflags=flags)
            stdout = proc.stdout.decode("utf-8", "replace").strip()
            stderr = proc.stderr.decode("utf-8", "replace").strip()
            if stderr:
                log("engine stderr: %s" % stderr[-700:])
            if not stdout:
                raise RuntimeError("engine produced no output (exit %s): %s" % (proc.returncode, stderr[-400:]))
            try:
                data = json.loads(stdout.splitlines()[-1])
            except Exception as exc:
                raise RuntimeError("engine output was not JSON: %r (%r)" % (stdout[-300:], exc))
            if not isinstance(data, dict):
                raise RuntimeError("engine output was not a JSON object")
            if not data.get("ok"):
                log("engine error: %s" % str(data.get("error", ""))[:900])
            return data

    def _process_worker(self, gen: int, rec: Recorder | None, sim: bool, target: int,
                        wall: float, cfg: dict) -> None:
        tmp_path: Path | None = None
        try:
            if sim:
                audio = self._sim_audio
                sr = TARGET_SR
            else:
                if rec is None:
                    raise UserError("صدایی ضبط نشد؛ دوباره تلاش کنید.")
                audio, sr = rec.stop()
            if audio is None or len(audio) == 0:
                raise UserError("صدایی ضبط نشد؛ دوباره تلاش کنید.")
            pcm = resample_to_16k(audio, sr)
            duration = float(len(pcm)) / TARGET_SR
            if duration < MIN_RECORD_SECONDS:
                raise UserError("صدای ضبط‌شده خیلی کوتاه بود؛ دوباره تلاش کنید.")
            peak = float(np.max(np.abs(pcm)))
            if peak < 0.0015:
                raise UserError("صدایی شنیده نشد؛ اتصال میکروفون را بررسی کنید.")
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            tmp_path = TMP_DIR / ("rec-%s.f32" % uuid.uuid4().hex[:12])
            write_f32(tmp_path, pcm)
            result = self._run_engine(tmp_path, str(cfg.get("language") or "fa"))
            if not result.get("ok"):
                raise UserError("تبدیل صدا ناموفق بود؛ جزئیات در runtime\\voice.log")
            text = clean_text(str(result.get("text") or ""))
            if not text:
                raise UserError("گفتاری تشخیص داده نشد؛ واضح‌تر صحبت کنید.")
            payload = {
                "ok": True, "text": text, "target": target, "duration": duration,
                "wall": wall, "timings": {
                    "ms_total": result.get("ms_total"), "ms_load": result.get("ms_load"),
                    "ms_asr": result.get("ms_asr"), "rtf": result.get("rtf"),
                },
            }
            self._commands.put(("asr_done", gen, payload))
        except UserError as exc:
            log("transcription stopped: %s" % exc)
            self._commands.put(("asr_done", gen, {"ok": False, "message": str(exc)}))
        except Exception as exc:
            log("transcription failed: " + "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)).strip())
            self._commands.put(("asr_done", gen, {
                "ok": False, "message": "تبدیل صدا ناموفق بود؛ جزئیات در runtime\\voice.log",
            }))
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    # ---------------------------------------------------- finished / copy
    def _tk_copy(self, text: str) -> bool:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
            return True
        except tk.TclError:
            return False

    def _finish_asr(self, payload: dict) -> None:
        if not payload.get("ok"):
            self._set_error(str(payload.get("message") or "تبدیل صدا ناموفق بود."))
            return
        text = str(payload.get("text") or "")
        target = int(payload.get("target") or 0)
        copied = voice_win.set_clipboard_text(text)
        if not copied:
            copied = self._tk_copy(text)
        self.last_text = text
        auto_paste = bool(self.config.get("auto_paste", True))
        pasted = False
        if not copied:
            note = "متن آماده شد ولی کپی در کلیپ‌بورد ممکن نشد"
        elif not auto_paste:
            note = "در کلیپ‌بورد کپی شد (تایپ خودکار خاموش است)"
        elif not target or not voice_win.is_window(target) or voice_win.is_own_window(target):
            note = "در کلیپ‌بورد کپی شد؛ پنجرهٔ مقصدی برای تایپ پیدا نشد"
        else:
            fg = voice_win.foreground_window()
            if fg == target:
                ok_to_paste = True
            elif fg == 0 or voice_win.is_own_window(fg):
                # clicked the pill or hotkey was pressed while the widget had focus
                ok_to_paste = voice_win.ensure_foreground(target)
            else:
                ok_to_paste = False  # the user moved to another window meanwhile
            if ok_to_paste:
                time.sleep(0.05)
                pasted = voice_win.paste_clipboard()
                if pasted:
                    note = "در کلیپ‌بورد کپی شد و در پنجرهٔ فعال تایپ شد"
                else:
                    note = "در کلیپ‌بورد کپی شد (تایپ خودکار انجام نشد)"
            else:
                note = "در کلیپ‌بورد کپی شد (پنجرهٔ مقصد تغییر کرده بود)"
        self._flash_text(text, note, 3.4 if pasted else 3.0)
        log("done: chars=%d duration=%.2fs copied=%s pasted=%s auto_paste=%s timings=%s" % (
            len(text), float(payload.get("duration") or 0), copied, pasted, auto_paste,
            json.dumps(payload.get("timings") or {}, ensure_ascii=False),
        ))

    def _copy_last(self, flash: bool = True) -> None:
        text = self.last_text
        if not text:
            return
        copied = voice_win.set_clipboard_text(text) or self._tk_copy(text)
        log("last text copied again: %s" % copied)
        if not flash or self.state in ("recording", "processing"):
            return
        if copied:
            self._flash_text(text, "دوباره در کلیپ‌بورد کپی شد", 2.4)
        else:
            self._set_error("کپی متن در کلیپ‌بورد ممکن نشد.")

    def _inform_error(self, message: str) -> None:
        log("user-facing error: %s" % message)
        if self.state not in ("recording", "processing"):
            self._set_error(message)

    # ---------------------------------------------------- menu & actions
    def _set_startup(self, enabled: bool) -> bool:
        ok = voice_win.set_startup(enabled, ROOT / "voice_hotkey.py", ICON_FILE, pythonw=pythonw_path())
        log("startup shortcut %s: %s" % ("enabled" if enabled else "disabled", ok))
        return ok

    def _menu_toggle_startup(self) -> None:
        want = bool(self._menu_startup_var.get()) if self._menu_startup_var is not None else False
        if self.state in ("recording", "processing"):
            return
        if self._set_startup(want):
            if want:
                self._flash_notice("اجرا با ویندوز فعال شد",
                                   "از این پس با روشن‌شدن ویندوز، تایپ صوتی در دسترس است.", 3.2)
            else:
                self._flash_notice("اجرا با ویندوز غیرفعال شد",
                                   "هر وقت لازم شد، از شورتکات دسکتاپ اجرا کنید.", 3.2)
        else:
            self._set_error("تغییر «اجرا با شروع ویندوز» ممکن نشد.")

    def _open_full_app(self) -> None:
        try:
            server = rust_bins.binary("tmvoice-server")
            command = [server] if server else [pythonw_path(), str(SERVER_PY)]
            subprocess.Popen(command, cwd=str(ROOT), close_fds=True)
            log("opened full converter app")
        except Exception as exc:
            log("could not open full app: %r" % (exc,))
            self._inform_error("باز کردن برنامهٔ کامل ممکن نشد.")

    def _open_readme(self) -> None:
        try:
            if not README_FILE.is_file():
                self._inform_error("فایل راهنما پیدا نشد.")
                return
            os.startfile(str(README_FILE))  # type: ignore[attr-defined]
        except Exception as exc:
            log("could not open readme: %r" % (exc,))
            self._inform_error("باز کردن راهنما ممکن نشد.")

    def _open_folder(self) -> None:
        try:
            os.startfile(str(ROOT))  # type: ignore[attr-defined]
        except Exception as exc:
            log("could not open folder: %r" % (exc,))
            self._inform_error("باز کردن پوشه ممکن نشد.")

    def _on_context_menu(self, event) -> None:
        state = self.state
        idle_like = state in ("idle", "done", "error")
        m = tk.Menu(self.root, tearoff=0)
        self._menu = m
        if state == "recording":
            m.add_command(label="پایان ضبط و تبدیل", command=self._stop_and_process)
        elif state == "processing":
            m.add_command(label="در حال تبدیل صدا به متن…", state="disabled")
        else:
            m.add_command(label="شروع ضبط", command=self._start_recording)
        m.add_separator()
        m.add_command(label="کپی آخرین متن", command=lambda: self._copy_last(flash=True),
                      state="normal" if self.last_text else "disabled")
        m.add_command(label="باز کردن برنامهٔ کامل (تبدیل فایل)", command=self._open_full_app)
        m.add_command(label="تنظیمات…", command=self._open_settings,
                      state="normal" if idle_like else "disabled")
        m.add_command(label="راهنمای فارسی", command=self._open_readme)
        m.add_command(label="پوشهٔ برنامه", command=self._open_folder)
        m.add_separator()
        self._menu_startup_var = tk.BooleanVar(value=voice_win.startup_enabled())
        m.add_checkbutton(label="اجرا با شروع ویندوز", variable=self._menu_startup_var,
                          command=self._menu_toggle_startup,
                          state="normal" if idle_like else "disabled")
        m.add_separator()
        m.add_command(label="خروج", command=self.quit_app)
        try:
            m.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                m.grab_release()
            except tk.TclError:
                pass

    # -------------------------------------------------------- settings UI
    def _open_settings(self) -> None:
        if self.state in ("recording", "processing"):
            return
        if self._settings_win is not None:
            try:
                if self._settings_win.winfo_exists():
                    self._settings_win.lift()
                    self._settings_win.focus_force()
                    return
            except tk.TclError:
                self._settings_win = None
        self._settings_resume_spec = self._active_spec or self._requested_spec
        self._stop_hotkey()
        initial_spec = self._settings_resume_spec or self._requested_spec
        self._settings_theme, self._settings_base = self._theme_id, self._base
        self._settings_original = (self._theme_id, self._base)
        self._settings_draft = {
            "pending_spec": initial_spec,
            "initial_spec": initial_spec,
            "hk_text": initial_spec.display if initial_spec else "—",
            "hint": "روی کادر بالا کلیک کنید و ترکیب دلخواه را فشار دهید؛ مثلاً Ctrl+Alt+Q — یا یک ضربهٔ کوتاه Right Ctrl",
            "hint_kind": "muted",
            "auto": bool(self.config.get("auto_paste", True)),
            "startup": bool(voice_win.startup_enabled()),
            "max": str(int(self.config.get("max_record_seconds") or 120)),
            "device_label": None,
        }
        self._build_settings_window()
        log("settings dialog opened")

    def _build_settings_window(self) -> None:
        draft = self._settings_draft
        if draft is None:
            return
        pal = self.palette
        bg, surface, surface_alt = pal["bg"], pal["surface"], pal["surface_alt"]
        border, text, muted = pal["border"], pal["text"], pal["muted"]
        field, field_border = pal["field"], pal["field_border"]
        accent, accent_2, on_accent = pal["accent"], pal["accent_2"], pal["on_accent"]

        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.withdraw()
        win.title("تنظیمات " + APP_NAME)
        win.configure(bg=bg)
        win.resizable(False, False)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            if ICON_FILE.is_file():
                win.iconbitmap(str(ICON_FILE))
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self._settings_cancel)
        win.bind("<Escape>", lambda e: self._settings_cancel())

        tk.Frame(win, bg=accent, height=4).pack(fill="x")
        main = tk.Frame(win, bg=bg, padx=22, pady=14)
        main.pack(fill="both", expand=True)
        fl_title = tkfont.Font(family="Segoe UI", size=14, weight="bold")
        fl_label = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        fl_norm = tkfont.Font(family="Segoe UI", size=10)
        fl_small = tkfont.Font(family="Segoe UI", size=9)

        tk.Label(main, text="تنظیمات تایپ صوتی فارسی", font=fl_title, bg=bg, fg=text,
                 anchor="e").pack(fill="x")
        tk.Label(main, text="تغییرات پس از زدن دکمهٔ «ذخیره» اعمال می‌شوند؛ پوسته فوراً پیش‌نمایش داده می‌شود.",
                 font=fl_small, bg=bg, fg=muted, anchor="e").pack(fill="x", pady=(2, 10))

        # --- hotkey ---------------------------------------------------------
        row = tk.Frame(main, bg=bg)
        row.pack(fill="x", pady=(0, 4))
        tk.Label(row, text="کلید میانبر:", font=fl_label, bg=bg, fg=text).pack(side="right")
        initial_spec = draft.get("pending_spec") or draft.get("initial_spec")
        self._settings_initial_spec = draft.get("initial_spec")
        self._pending_spec = initial_spec
        self._hk_var = tk.StringVar(value=str(draft.get("hk_text") or (initial_spec.display if initial_spec else "—")))
        self._hk_entry = tk.Entry(
            row, textvariable=self._hk_var, font=("Segoe UI", 11, "bold"), bg=field, fg=text,
            readonlybackground=field, insertbackground=text, relief="flat", justify="center",
            width=26, state="readonly", cursor="hand2", highlightthickness=1,
            highlightbackground=field_border, highlightcolor=accent,
        )
        self._hk_entry.pack(side="left", ipady=6)
        self._hk_entry.bind("<KeyPress>", self._on_hotkey_capture)
        self._hk_entry.bind("<Button-1>", lambda e: self._hk_entry.focus_set())
        self._hk_hint = tk.Label(
            main, text=str(draft.get("hint") or ""), font=fl_small, bg=bg, fg=muted,
            anchor="e", justify="right", wraplength=640,
        )
        self._hk_hint.pack(fill="x", pady=(0, 8))
        self._set_hk_hint(str(draft.get("hint") or ""), str(draft.get("hint_kind") or "muted"))

        # --- theme picker (2x2 grid) + dark/light toggle --------------------
        head = tk.Frame(main, bg=bg)
        head.pack(fill="x", pady=(2, 3))
        tk.Label(head, text="پوسته:", font=fl_label, bg=bg, fg=text).pack(side="right")
        tk.Label(head, text="۴ پوسته × ۲ پایهٔ تیره و روشن", font=fl_small, bg=bg, fg=muted).pack(side="right", padx=(0, 8))
        grid = tk.Frame(main, bg=bg)
        grid.pack(fill="x")
        grid.columnconfigure(0, weight=1, uniform="themes")
        grid.columnconfigure(1, weight=1, uniform="themes")

        def bind_card(widget, target):
            widget.bind("<Button-1>", lambda e, t=target: self._on_theme_card(t))
            for child in widget.winfo_children():
                bind_card(child, target)

        for idx, theme in enumerate(self._themes.get("themes", [])):
            tid = str(theme.get("id") or "")
            selected = tid == self._settings_theme
            card_bg = surface_alt if selected else surface
            card = tk.Frame(grid, bg=card_bg, highlightthickness=2,
                            highlightbackground=accent if selected else border, padx=10, pady=6, cursor="hand2")
            r, c = divmod(idx, 2)
            card.grid(row=r, column=1 - c, sticky="nsew", padx=4, pady=4)
            tpal = theme_palette(self._themes, tid, self._settings_base)
            top = tk.Frame(card, bg=card_bg)
            top.pack(fill="x")
            tk.Label(top, text=str(theme.get("name") or tid), font=fl_label, bg=card_bg, fg=text,
                     anchor="e").pack(side="right")
            if selected:
                tk.Label(top, text="✓", font=fl_label, bg=card_bg, fg=accent).pack(side="left")
            tk.Label(card, text=str(theme.get("tagline") or ""), font=fl_small, bg=card_bg, fg=muted,
                     anchor="e", justify="right", wraplength=290).pack(fill="x", pady=(0, 5))
            sw = tk.Frame(card, bg=card_bg)
            sw.pack(fill="x")
            for key in ("bg", "surface_alt", "accent", "pattern", "live"):
                box = tk.Frame(sw, bg=tpal.get(key, "#000000"), width=28, height=9,
                               highlightthickness=1, highlightbackground=tpal.get("border", border))
                box.pack(side="right", padx=(4, 0))
                box.pack_propagate(False)
            bind_card(card, tid)

        base_row = tk.Frame(main, bg=bg)
        base_row.pack(fill="x", pady=(4, 6))
        tk.Label(base_row, text="پایهٔ رنگ:", font=fl_norm, bg=bg, fg=text).pack(side="right")
        for value, label in (("dark", "تیره"), ("light", "روشن")):
            chosen = value == self._settings_base
            btn = tk.Button(
                base_row, text=label, command=lambda v=value: self._on_base_change(v), font=fl_label,
                bg=accent if chosen else field, fg=on_accent if chosen else text,
                activebackground=accent_2 if chosen else surface_alt,
                activeforeground=on_accent if chosen else text,
                relief="flat", bd=0, padx=20, pady=4, cursor="hand2", highlightthickness=0,
            )
            btn.pack(side="right", padx=(8, 0))

        # --- checkboxes -----------------------------------------------------
        def make_check(text_: str, var: tk.BooleanVar) -> tk.Checkbutton:
            return tk.Checkbutton(
                main, text=text_, variable=var, font=fl_norm, bg=bg, fg=text,
                activebackground=bg, activeforeground=text, selectcolor=field,
                highlightthickness=0, bd=0, anchor="e", justify="right", padx=0, pady=4,
                cursor="hand2",
            )

        self._auto_var = tk.BooleanVar(value=bool(draft.get("auto", True)))
        make_check("متن پس از تبدیل، به‌صورت خودکار در پنجرهٔ فعال تایپ (Paste) شود", self._auto_var).pack(fill="x")
        self._startup_var = tk.BooleanVar(value=bool(draft.get("startup", False)))
        make_check("اجرا با شروع ویندوز (همیشه در دسترس باشد)", self._startup_var).pack(fill="x", pady=(0, 6))

        # --- max seconds ----------------------------------------------------
        row = tk.Frame(main, bg=bg)
        row.pack(fill="x", pady=(2, 6))
        tk.Label(row, text="حداکثر مدت هر ضبط (ثانیه):", font=fl_norm, bg=bg, fg=text).pack(side="right")
        self._max_var = tk.StringVar(value=str(draft.get("max") or "120"))
        spin = tk.Spinbox(
            row, from_=15, to=300, increment=15, textvariable=self._max_var, width=7,
            font=("Segoe UI", 10), justify="center", bg=field, fg=text, buttonbackground=surface_alt,
            relief="flat", insertbackground=text, highlightthickness=1, highlightbackground=field_border,
            highlightcolor=accent,
        )
        spin.pack(side="left", ipady=2)

        # --- microphone -----------------------------------------------------
        devices = list_input_devices()
        self._device_labels = ["پیش‌فرض سیستم — توصیه‌شده"]
        self._device_map = {self._device_labels[0]: None}
        for d in devices:
            label = "%s — %s" % (d["name"], d["hostapi"]) if d.get("hostapi") else str(d["name"])
            if label in self._device_map:
                label = "%s (%s)" % (label, d["index"])
            self._device_labels.append(label)
            self._device_map[label] = int(d["index"])
        want_label = draft.get("device_label")
        if want_label not in self._device_map:
            want_label = self._device_labels[0]
            configured = self.config.get("input_device")
            if isinstance(configured, int):
                for label, idx in self._device_map.items():
                    if idx == configured:
                        want_label = label
                        break
        row = tk.Frame(main, bg=bg)
        row.pack(fill="x", pady=(0, 2))
        tk.Label(row, text="میکروفون:", font=fl_norm, bg=bg, fg=text).pack(side="right")
        self._device_var = tk.StringVar(value=want_label)
        style = ttk.Style(win)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Voice.TCombobox", fieldbackground=field, background=surface_alt, foreground=text,
            arrowcolor=text, bordercolor=field_border, lightcolor=field, darkcolor=field,
            selectbackground=field, selectforeground=text, padding=4,
        )
        style.map(
            "Voice.TCombobox",
            fieldbackground=[("readonly", field)], foreground=[("readonly", text)],
            selectbackground=[("readonly", field)], selectforeground=[("readonly", text)],
            bordercolor=[("focus", accent)],
        )
        win.option_add("*TCombobox*Listbox.background", field)
        win.option_add("*TCombobox*Listbox.foreground", text)
        win.option_add("*TCombobox*Listbox.selectBackground", accent)
        win.option_add("*TCombobox*Listbox.selectForeground", on_accent)
        win.option_add("*TCombobox*Listbox.font", "Segoe UI 9")
        combo = ttk.Combobox(row, textvariable=self._device_var, values=self._device_labels,
                             state="readonly", width=54, style="Voice.TCombobox", font=("Segoe UI", 9))
        try:
            combo.configure(justify="right")
        except tk.TclError:
            pass
        combo.pack(side="left")
        tk.Label(
            main, text="اگر میکروفون انتخابی در دسترس نباشد، برنامه از میکروفون پیش‌فرض استفاده می‌کند.",
            font=fl_small, bg=bg, fg=muted, anchor="e",
        ).pack(fill="x", pady=(0, 2))

        # --- buttons --------------------------------------------------------
        btns = tk.Frame(main, bg=bg)
        btns.pack(fill="x", pady=(12, 0))
        save = tk.Button(
            btns, text="ذخیره", command=self._settings_save, font=fl_label, bg=accent, fg=on_accent,
            activebackground=accent_2, activeforeground=on_accent, relief="flat", bd=0,
            padx=28, pady=7, cursor="hand2",
        )
        save.pack(side="right")
        cancel = tk.Button(
            btns, text="انصراف", command=self._settings_cancel, font=fl_label, bg=field, fg=text,
            activebackground=surface_alt, activeforeground=text, relief="flat", bd=0,
            padx=22, pady=7, cursor="hand2",
        )
        cancel.pack(side="right", padx=(0, 10))

        win.update_idletasks()
        pw, ph = voice_win.primary_screen_size()
        w = min(max(700, win.winfo_reqwidth()), max(360, pw - 40))
        h = min(max(540, win.winfo_reqheight()), max(360, ph - 70))
        win.geometry("%dx%d+%d+%d" % (w, h, max(0, (pw - w) // 2), max(0, (ph - h) // 2)))
        win.deiconify()
        win.lift()
        win.focus_force()
        self._hk_entry.focus_set()

    def _capture_settings_draft(self) -> None:
        d = self._settings_draft
        if d is None:
            return
        try:
            d["auto"] = bool(self._auto_var.get())
            d["startup"] = bool(self._startup_var.get())
            d["max"] = str(self._max_var.get())
            d["device_label"] = self._device_var.get()
            d["pending_spec"] = self._pending_spec
            d["hk_text"] = self._hk_var.get()
            d["hint"] = str(self._hk_hint.cget("text"))
            d["hint_kind"] = self._hk_hint_kind
        except (tk.TclError, AttributeError):
            pass

    def _apply_theme_preview(self) -> None:
        self._settings_theme, self._settings_base = normalize_theme(
            self._settings_theme, self._settings_base, self._themes)
        self._theme_id, self._base = self._settings_theme, self._settings_base
        self.theme_meta = get_theme(self._themes, self._theme_id)
        self.palette = theme_palette(self._themes, self._theme_id, self._base)
        self._render()
        self._close_settings_window()
        try:
            self.root.after(1, self._build_settings_window)
        except tk.TclError:
            pass

    def _on_theme_card(self, theme_id: str) -> None:
        if self._settings_draft is None or theme_id == self._settings_theme:
            return
        self._capture_settings_draft()
        self._settings_theme = theme_id
        self._apply_theme_preview()

    def _on_base_change(self, base: str) -> None:
        if self._settings_draft is None or base not in ("dark", "light") or base == self._settings_base:
            return
        self._capture_settings_draft()
        self._settings_base = base
        self._apply_theme_preview()

    def _set_hk_hint(self, text: str, kind: str = "muted") -> None:
        self._hk_hint_kind = kind
        colors = {"muted": self._p("muted"), "ok": self._p("success_soft"), "error": self._p("error_soft")}
        try:
            self._hk_hint.configure(text=text, fg=colors.get(kind, self._p("muted")))
        except tk.TclError:
            pass

    def _on_hotkey_capture(self, event):
        ks = event.keysym
        if ks == "Control_R":
            # A lone tap of Right Ctrl becomes the single-tap hotkey. If another
            # modifier is already held it is probably serving as the modifier
            # of a classic combo, so wait for the main key instead.
            others = any(voice_win.key_down(v) for v in (0xA2, 0x12, 0x10, 0x5B, 0x5C))
            if not others:
                spec = voice_win.rctrl_spec()
                self._pending_spec = spec
                self._hk_var.set(spec.display)
                self._set_hk_hint("کلید جدید: Right Ctrl (یک ضربهٔ کوتاه) — برای ثبت، «ذخیره» را بزنید.", "ok")
            return "break"
        if ks in ("Control_L", "Alt_L", "Alt_R", "Shift_L", "Shift_R",
                  "Win_L", "Win_R", "Super_L", "Super_R", "Meta_L", "Meta_R",
                  "Caps_Lock", "Num_Lock"):
            return "break"
        if ks == "Escape":
            if self._settings_initial_spec is not None:
                self._pending_spec = self._settings_initial_spec
                self._hk_var.set(self._settings_initial_spec.display)
            self._set_hk_hint("تغییر کلید لغو شد.", "muted")
            return "break"
        mods = 0
        if voice_win.key_down(voice_win.VK_CONTROL):
            mods |= voice_win.MOD_CONTROL
        if voice_win.key_down(voice_win.VK_MENU):
            mods |= voice_win.MOD_ALT
        if voice_win.key_down(voice_win.VK_SHIFT):
            mods |= voice_win.MOD_SHIFT
        if ks in ("Return", "KP_Enter") and mods == 0:
            # bare Enter saves the settings; Ctrl/Alt+Enter can still be captured as a hotkey
            self.root.after_idle(self._settings_save)
            return "break"
        vk = int(getattr(event, "keycode", 0) or 0)
        try:
            spec = voice_win.hotkey_from_parts(mods, vk)
        except ValueError as exc:
            self._set_hk_hint("%s برای نمونه Ctrl+Alt+Q را امتحان کنید." % exc, "error")
            try:
                self._hk_entry.bell()
            except tk.TclError:
                pass
            return "break"
        self._pending_spec = spec
        self._hk_var.set(spec.display)
        self._set_hk_hint("کلید جدید: %s — برای ثبت، «ذخیره» را بزنید." % spec.display, "ok")
        return "break"

    def _close_settings_window(self) -> None:
        win, self._settings_win = self._settings_win, None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    def _settings_cancel(self) -> None:
        self._close_settings_window()
        self._settings_draft = None
        log("settings cancelled")
        original = getattr(self, "_settings_original", None) or (self._theme_id, self._base)
        self._theme_id, self._base = normalize_theme(original[0], original[1], self._themes)
        self.theme_meta = get_theme(self._themes, self._theme_id)
        self.palette = theme_palette(self._themes, self._theme_id, self._base)
        spec = self._settings_resume_spec
        if spec is None:
            self._render()
            return
        ok, err = self._try_hotkey(spec)
        if not ok:
            self._active_spec = None
            self._set_error("کلید میانبر در دسترس نیست؛ راست‌کلیک ← تنظیمات را باز کنید.", seconds=8.0)
        else:
            if self.state == "error":
                self._set_idle()
            else:
                self._render()

    def _settings_save(self) -> None:
        self._capture_settings_draft()
        try:
            max_sec = int(str(self._max_var.get()).strip())
            if not (10 <= max_sec <= 300):
                raise ValueError
        except Exception:
            self._set_hk_hint("مدت زمان باید عددی بین ۱۰ تا ۳۰۰ ثانیه باشد.", "error")
            return
        spec = self._pending_spec or self._settings_initial_spec
        if spec is None:
            self._set_hk_hint("کلید میانبر معتبر نیست.", "error")
            return
        ok, err = self._try_hotkey(spec)
        if not ok:
            self._set_hk_hint(err + " کلید دیگری انتخاب کنید.", "error")
            return
        want_startup = bool(self._startup_var.get())
        if want_startup != voice_win.startup_enabled():
            if not self._set_startup(want_startup):
                self._stop_hotkey()
                self._set_hk_hint("تغییر «اجرا با شروع ویندوز» ممکن نشد.", "error")
                return
        device = self._device_map.get(self._device_var.get())
        theme_id, base = normalize_theme(self._settings_theme, self._settings_base, self._themes)
        self._theme_id, self._base = theme_id, base
        self.theme_meta = get_theme(self._themes, theme_id)
        self.palette = theme_palette(self._themes, theme_id, base)
        self.config["hotkey"] = spec.canonical
        self.config["auto_paste"] = bool(self._auto_var.get())
        self.config["max_record_seconds"] = max_sec
        self.config["input_device"] = device
        self.config["theme"] = theme_id
        self.config["base"] = base
        self._requested_spec = spec
        self._save_config()
        self._settings_draft = None
        self._close_settings_window()
        log("settings saved: hotkey=%s auto_paste=%s max=%s device=%s startup=%s theme=%s/%s" % (
            spec.canonical, self.config["auto_paste"], max_sec, device, want_startup, theme_id, base))
        if self.state == "error":
            self._set_idle()
        else:
            self._render()

    # ------------------------------------------------------------- shutdown
    def quit_app(self) -> None:
        if self._closing:
            return
        self._closing = True
        log("quit requested")
        self._stop_hotkey()
        rec, self._recorder = self._recorder, None
        if rec is not None:
            try:
                rec.abort()
            except Exception:
                pass
        self._close_settings_window()
        try:
            self._save_ui_state()
        except Exception:
            pass
        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def shutdown_cleanup(self) -> None:
        self._closing = True
        self._stop_hotkey()
        rec, self._recorder = self._recorder, None
        if rec is not None:
            try:
                rec.abort()
            except Exception:
                pass
        self._close_settings_window()
        try:
            self._save_ui_state()
        except Exception:
            pass
        if self._mutex_handle is not None:
            voice_win.release_mutex(self._mutex_handle)
            self._mutex_handle = None


# ===========================================================================
# entry point
# ===========================================================================
def parse_args(argv=None):
    parser = argparse.ArgumentParser(add_help=True, description="Persian offline voice typing widget")
    parser.add_argument("--simulate-f32", help=argparse.SUPPRESS)
    parser.add_argument("--config", help=argparse.SUPPRESS)
    parser.add_argument("--log", help=argparse.SUPPRESS)
    parser.add_argument("--state", help=argparse.SUPPRESS)
    parser.add_argument("--instance", default=MUTEX_DEFAULT, help=argparse.SUPPRESS)
    parser.add_argument("--no-single-instance", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--quit-after", type=float, default=0.0, help=argparse.SUPPRESS)
    parser.add_argument("--version", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def main(argv=None) -> int:
    global CONFIG_FILE, LOG_FILE, STATE_FILE
    args = parse_args(argv)
    if args.version:
        return 0
    if args.config:
        CONFIG_FILE = Path(args.config)
    if args.log:
        LOG_FILE = Path(args.log)
    if args.state:
        STATE_FILE = Path(args.state)

    # directories + log
    try:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        TMP_DIR.mkdir(parents=True, exist_ok=True)
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    rotate_log_if_needed()
    log("--- widget starting (pid %d) ---" % os.getpid())
    cleanup_tmp()

    # one widget per Windows session; test instances can use a custom mutex name
    main_mutex = None
    if not args.no_single_instance and args.instance == MUTEX_DEFAULT:
        main_mutex, created = voice_win.acquire_mutex(MUTEX_DEFAULT)
        if not created:
            log("another widget instance is already running; exiting")
            return 0

    voice_win.enable_dpi_awareness()
    voice_win.set_app_user_model_id("TM.VoiceToText.Persian")

    widget = None
    code = 0
    try:
        config = load_config(CONFIG_FILE)
        node_path = find_node()
        if not engine_command():
            log("no speech engine found; build rust/ or install Node.js")
        widget = VoiceWidget(args, config, node_path)
        widget.root.mainloop()
    except Exception:
        log("fatal: " + traceback.format_exc().strip())
        code = 1
    finally:
        if widget is not None:
            try:
                widget.shutdown_cleanup()
            except Exception:
                log("cleanup error: " + traceback.format_exc().strip())
        voice_win.release_mutex(main_mutex)
        log("widget exited (code %s)" % code)
    return code


if __name__ == "__main__":
    threading.excepthook = _thread_excepthook
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        try:
            log("unhandled: " + traceback.format_exc().strip())
        except Exception:
            pass
        raise
