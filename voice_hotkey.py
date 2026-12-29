#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""تایپ صوتی فارسی — TM Voice to Text (widget)

A small always-on-top pill for Windows, completely offline:

  * Global hotkey (default Ctrl+Alt+Q) starts a microphone recording;
    pressing it again stops and transcribes the speech with the official
    TinyASR WebAssembly engine (through asr_engine.js + Node.js).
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
MUTEX_DEFAULT = "TMVoiceToTextWidget_v1"
MIN_RECORD_SECONDS = 0.25
DEFAULT_HOTKEY = "ctrl+alt+q"
FALLBACK_HOTKEYS = ("ctrl+shift+space", "ctrl+alt+space", "ctrl+shift+f9")

DEFAULT_CONFIG = {
    "hotkey": DEFAULT_HOTKEY,
    "auto_paste": True,
    "max_record_seconds": 120,
    "input_device": None,
    "language": "fa",
}

# theme ---------------------------------------------------------------------
CHROMA = "#010203"       # transparent key colour (never used in the pill)
PILL = "#0F172A"
BORDER = "#334155"
TEXT = "#F8FAFC"
MUTED = "#94A3B8"
ACCENT = "#2563EB"
FIELD = "#1E293B"
WIN_BG = "#0B1220"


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
    cfg = dict(DEFAULT_CONFIG)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            if isinstance(data.get("hotkey"), str) and data["hotkey"].strip():
                cfg["hotkey"] = data["hotkey"].strip()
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
        self._engine_ready = bool(self.node_path and ENGINE_JS.is_file())
        self._engine_error = "موتور تبدیل (Node.js یا asr_engine.js) پیدا نشد؛ نصب برنامه را بررسی کنید."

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
        log("widget ready (state=%s, hotkey=%s, auto_paste=%s, node=%s, sim=%s)" % (
            self.state,
            self._active_spec.canonical if self._active_spec else "none",
            config.get("auto_paste"), self.node_path or "missing",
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

    def _draw_mic(self, cx: float, cy: float) -> None:
        c = self.canvas
        self._round_rect(cx - 5, cy - 13, cx + 5, cy + 3, 5, fill="#FFFFFF", outline="")
        self.canvas.create_line(
            cx - 9, cy - 1, cx - 9, cy + 3, cx - 5, cy + 8, cx, cy + 10,
            cx + 5, cy + 8, cx + 9, cy + 3, cx + 9, cy - 1,
            smooth=True, width=2.2, fill="#FFFFFF", capstyle=tk.ROUND, joinstyle=tk.ROUND,
        )
        c.create_line(cx, cy + 10, cx, cy + 14, width=2.2, fill="#FFFFFF", capstyle=tk.ROUND)
        c.create_line(cx - 5, cy + 14, cx + 5, cy + 14, width=2.2, fill="#FFFFFF", capstyle=tk.ROUND)

    def _draw_check(self, cx: float, cy: float) -> None:
        self.canvas.create_line(cx - 8, cy, cx - 2, cy + 6, cx + 9, cy - 7,
                                width=2.8, fill="#FFFFFF", capstyle=tk.ROUND, joinstyle=tk.ROUND)

    def _draw_bang(self, cx: float, cy: float) -> None:
        self.canvas.create_line(cx, cy - 9, cx, cy + 2, width=2.8, fill="#FFFFFF", capstyle=tk.ROUND)
        self.canvas.create_oval(cx - 1.8, cy + 6, cx + 1.8, cy + 9.6, fill="#FFFFFF", outline="")
        # (coordinates above draw a tiny dot just below the stroke)

    def _render(self) -> None:
        if self._closing:
            return
        c = self.canvas
        try:
            c.delete("all")
        except tk.TclError:
            return
        W, H, PAD = self.W, self.H, 6
        # pill background
        self._round_rect(PAD, PAD, W - PAD, H - PAD, 34, fill=PILL, outline=BORDER, width=1)
        cx, cy, R = W - PAD - 38, H / 2.0, 22.0
        tx = cx - R - 14
        state = self.state

        # icon circle ------------------------------------------------
        if state == "idle":
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=ACCENT, outline="")
            self._draw_mic(cx, cy)
            self._render_idle(tx)
        elif state == "recording":
            pulse = 0.5 + 0.5 * math.sin(self._phase * 2.0 * math.pi / 1.05)
            ring_r = R + 4 + pulse * 5
            ring_col = _mix_hex("#7F1D1D", "#F87171", pulse)
            c.create_oval(cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r,
                          outline=ring_col, width=2)
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill="#DC2626", outline="")
            self._round_rect(cx - 5, cy - 5, cx + 5, cy + 5, 2.5, fill="#FFFFFF", outline="")
            self._render_recording(tx, cy)
        elif state == "processing":
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill="#0C4A6E", outline="#1D4ED8", width=1)
            c.create_oval(cx - R + 6, cy - R + 6, cx + R - 6, cy + R - 6,
                          outline="#1E3A5F", width=3.2)
            start = (self._phase * 250.0) % 360.0
            c.create_arc(cx - R + 6, cy - R + 6, cx + R - 6, cy + R - 6,
                         start=start, extent=105, style=tk.ARC,
                         outline="#38BDF8", width=3.2)
            self._render_processing(tx, cy)
        elif state == "done":
            color = "#16A34A" if self.done_icon == "ok" else ACCENT
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill=color, outline="")
            if self.done_icon == "ok":
                self._draw_check(cx, cy)
            else:
                c.create_text(cx, cy - 0.5, text="i", fill="#FFFFFF", font=self.f_icon)
            self._render_done(tx)
        else:  # error
            c.create_oval(cx - R, cy - R, cx + R, cy + R, fill="#B91C1C", outline="")
            self._draw_bang(cx, cy)
            self._render_error(tx)

    def _render_idle(self, tx: float) -> None:
        c = self.canvas
        spec = self._active_spec or self._requested_spec
        chip = spec.display if spec is not None else "—"
        c.create_text(tx, 31, text="تایپ صوتی فارسی", anchor="e", fill=TEXT, font=self.f_title)
        if self._active_spec is not None:
            sub = "کلید میانبر را بزنید و صحبت کنید"
        else:
            sub = "برای تنظیم، راست‌کلیک کنید"
        c.create_text(tx, 52, text=sub, anchor="e", fill=MUTED, font=self.f_sub)
        # hotkey chip on the left
        chip_w = max(92.0, float(self.f_chip.measure(chip)) + 28.0)
        x0, x1 = 24.0, min(24.0 + chip_w, 162.0)
        self._round_rect(x0, 25, x1, 57, 12, fill="#18243B", outline="#334155", width=1)
        c.create_text((x0 + x1) / 2.0, 41, text=chip, anchor="center",
                      fill="#E2E8F0" if self._active_spec is not None else "#F87171",
                      font=self.f_chip)

    def _render_recording(self, tx: float, cy: float) -> None:
        c = self.canvas
        c.create_text(tx, 31, text="در حال ضبط صدا…", anchor="e", fill=TEXT, font=self.f_title)
        c.create_text(tx, 52, text="برای پایان، دوباره کلید را بزنید", anchor="e",
                      fill=MUTED, font=self.f_sub)
        bars = self._bars[-(14):]
        if len(bars) < 14:
            bars = [0.0] * (14 - len(bars)) + bars
        for i, v in enumerate(bars):
            x = 27.0 + i * 6.6
            h = 5.0 + 27.0 * clamp(v, 0.0, 1.0)
            col = "#FECACA" if i == len(bars) - 1 else "#F87171"
            c.create_line(x, cy - h / 2.0, x, cy + h / 2.0, width=3.4,
                          fill=col, capstyle=tk.ROUND)
        elapsed = max(0.0, time.perf_counter() - self._rec_start)
        c.create_text(165, cy + 1, text=fmt_time(elapsed), anchor="e",
                      fill=TEXT, font=self.f_timer)

    def _render_processing(self, tx: float, cy: float) -> None:
        c = self.canvas
        c.create_text(tx, 31, text="در حال تبدیل به متن…", anchor="e", fill=TEXT, font=self.f_title)
        c.create_text(tx, 52, text="موتور آفلاین TinyASR در حال کار است", anchor="e",
                      fill=MUTED, font=self.f_sub)
        for i, x in enumerate((70.0, 82.0, 94.0)):
            dy = 4.5 * math.sin(self._phase * 7.0 - i * 1.15)
            c.create_oval(x - 4, cy - 4 + dy, x + 4, cy + 4 + dy,
                          fill="#60A5FA" if i == 0 else "#38BDF8", outline="")

    def _render_done(self, tx: float) -> None:
        c = self.canvas
        title = self._fit_text(self.done_title, self.f_done, tx - 24)
        note = self._fit_text(self.done_note, self.f_sub, tx - 24)
        c.create_text(tx, 31, text=title, anchor="e", fill=TEXT, font=self.f_done)
        note_col = "#86EFAC" if self.done_icon == "ok" else "#93C5FD"
        c.create_text(tx, 52, text=note, anchor="e", fill=note_col, font=self.f_sub)

    def _render_error(self, tx: float) -> None:
        c = self.canvas
        c.create_text(tx, 31, text="انجام نشد", anchor="e", fill=TEXT, font=self.f_title)
        msg = self._fit_text(self.error_msg, self.f_sub, tx - 24)
        c.create_text(tx, 52, text=msg, anchor="e", fill="#FCA5A5", font=self.f_sub)
        c.create_text(26, 41, text="راست‌کلیک = منو", anchor="w", fill=MUTED, font=self.f_tiny)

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
        cmd = [self.node_path, str(ENGINE_JS), "--pcm", str(pcm_path), "--lang", lang]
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
            subprocess.Popen([pythonw_path(), str(SERVER_PY)], cwd=str(ROOT), close_fds=True)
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

        win = tk.Toplevel(self.root)
        self._settings_win = win
        win.withdraw()
        win.title("تنظیمات " + APP_NAME)
        win.configure(bg=WIN_BG)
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

        main = tk.Frame(win, bg=WIN_BG, padx=24, pady=18)
        main.pack(fill="both", expand=True)
        fl_title = tkfont.Font(family="Segoe UI", size=14, weight="bold")
        fl_label = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        fl_norm = tkfont.Font(family="Segoe UI", size=10)
        fl_small = tkfont.Font(family="Segoe UI", size=9)

        tk.Label(main, text="تنظیمات تایپ صوتی فارسی", font=fl_title, bg=WIN_BG, fg=TEXT,
                 anchor="e").pack(fill="x")
        tk.Label(main, text="تغییرات پس از زدن دکمهٔ «ذخیره» اعمال می‌شوند.", font=fl_small,
                 bg=WIN_BG, fg=MUTED, anchor="e").pack(fill="x", pady=(2, 14))

        # --- hotkey ---------------------------------------------------------
        row = tk.Frame(main, bg=WIN_BG)
        row.pack(fill="x", pady=(0, 5))
        tk.Label(row, text="کلید میانبر:", font=fl_label, bg=WIN_BG, fg=TEXT).pack(side="right")
        initial_spec = self._settings_resume_spec or self._requested_spec
        self._settings_initial_spec = initial_spec
        self._pending_spec = initial_spec
        self._hk_var = tk.StringVar(value=initial_spec.display if initial_spec else "—")
        self._hk_entry = tk.Entry(
            row, textvariable=self._hk_var, font=("Segoe UI", 11, "bold"), bg=FIELD, fg="#FFFFFF",
            readonlybackground=FIELD, insertbackground="#FFFFFF", relief="flat", justify="center",
            width=26, state="readonly", cursor="hand2", highlightthickness=1,
            highlightbackground=BORDER, highlightcolor="#3B82F6",
        )
        self._hk_entry.pack(side="left", ipady=7)
        self._hk_entry.bind("<KeyPress>", self._on_hotkey_capture)
        self._hk_entry.bind("<Button-1>", lambda e: self._hk_entry.focus_set())
        self._hk_hint = tk.Label(
            main, text="روی کادر بالا کلیک کنید و ترکیب دلخواه را فشار دهید؛ مثلاً Ctrl+Alt+Q",
            font=fl_small, bg=WIN_BG, fg=MUTED, anchor="e", justify="right", wraplength=590,
        )
        self._hk_hint.pack(fill="x", pady=(0, 10))

        # --- checkboxes -----------------------------------------------------
        def make_check(text: str, var: tk.BooleanVar) -> tk.Checkbutton:
            return tk.Checkbutton(
                main, text=text, variable=var, font=fl_norm, bg=WIN_BG, fg=TEXT,
                activebackground=WIN_BG, activeforeground=TEXT, selectcolor=FIELD,
                highlightthickness=0, bd=0, anchor="e", justify="right", padx=0, pady=5,
                cursor="hand2",
            )

        self._auto_var = tk.BooleanVar(value=bool(self.config.get("auto_paste", True)))
        make_check("متن پس از تبدیل، به‌صورت خودکار در پنجرهٔ فعال تایپ (Paste) شود", self._auto_var).pack(fill="x")
        self._startup_var = tk.BooleanVar(value=voice_win.startup_enabled())
        make_check("اجرا با شروع ویندوز (همیشه در دسترس باشد)", self._startup_var).pack(fill="x", pady=(0, 8))

        # --- max seconds ----------------------------------------------------
        row = tk.Frame(main, bg=WIN_BG)
        row.pack(fill="x", pady=(4, 8))
        tk.Label(row, text="حداکثر مدت هر ضبط (ثانیه):", font=fl_norm, bg=WIN_BG, fg=TEXT).pack(side="right")
        self._max_var = tk.StringVar(value=str(int(self.config.get("max_record_seconds") or 120)))
        spin = tk.Spinbox(
            row, from_=15, to=300, increment=15, textvariable=self._max_var, width=7,
            font=("Segoe UI", 10), justify="center", bg=FIELD, fg=TEXT, buttonbackground="#334155",
            relief="flat", insertbackground=TEXT, highlightthickness=1, highlightbackground=BORDER,
            highlightcolor="#3B82F6",
        )
        spin.pack(side="left", ipady=2)

        # --- microphone -----------------------------------------------------
        devices = list_input_devices()
        self._device_labels: list[str] = ["پیش‌فرض سیستم — توصیه‌شده"]
        self._device_map: dict[str, int | None] = {self._device_labels[0]: None}
        for d in devices:
            label = "%s — %s" % (d["name"], d["hostapi"]) if d.get("hostapi") else str(d["name"])
            if label in self._device_map:
                label = "%s (%s)" % (label, d["index"])
            self._device_labels.append(label)
            self._device_map[label] = int(d["index"])
        row = tk.Frame(main, bg=WIN_BG)
        row.pack(fill="x", pady=(2, 4))
        tk.Label(row, text="میکروفون:", font=fl_norm, bg=WIN_BG, fg=TEXT).pack(side="right")
        current_label = self._device_labels[0]
        configured = self.config.get("input_device")
        if isinstance(configured, int):
            for label, idx in self._device_map.items():
                if idx == configured:
                    current_label = label
                    break
        self._device_var = tk.StringVar(value=current_label)
        style = ttk.Style(win)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Voice.TCombobox", fieldbackground=FIELD, background="#334155", foreground=TEXT,
            arrowcolor="#E2E8F0", bordercolor=BORDER, lightcolor=FIELD, darkcolor=FIELD,
            selectbackground=FIELD, selectforeground=TEXT, padding=4,
        )
        style.map(
            "Voice.TCombobox",
            fieldbackground=[("readonly", FIELD)], foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
            bordercolor=[("focus", "#3B82F6")],
        )
        win.option_add("*TCombobox*Listbox.background", FIELD)
        win.option_add("*TCombobox*Listbox.foreground", TEXT)
        win.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        win.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        win.option_add("*TCombobox*Listbox.font", "Segoe UI 9")
        combo = ttk.Combobox(row, textvariable=self._device_var, values=self._device_labels,
                             state="readonly", width=54, style="Voice.TCombobox",
                             font=("Segoe UI", 9))
        try:
            combo.configure(justify="right")
        except tk.TclError:
            pass
        combo.pack(side="left")
        tk.Label(
            main, text="اگر میکروفون انتخابی در دسترس نباشد، برنامه از میکروفون پیش‌فرض استفاده می‌کند.",
            font=fl_small, bg=WIN_BG, fg=MUTED, anchor="e",
        ).pack(fill="x", pady=(0, 4))

        # --- buttons --------------------------------------------------------
        btns = tk.Frame(main, bg=WIN_BG)
        btns.pack(fill="x", pady=(16, 0))
        save = tk.Button(
            btns, text="ذخیره", command=self._settings_save, font=fl_label, bg=ACCENT, fg="#FFFFFF",
            activebackground="#1D4ED8", activeforeground="#FFFFFF", relief="flat", bd=0,
            padx=28, pady=8, cursor="hand2",
        )
        save.pack(side="right")
        cancel = tk.Button(
            btns, text="انصراف", command=self._settings_cancel, font=fl_label, bg=FIELD, fg=TEXT,
            activebackground="#334155", activeforeground="#FFFFFF", relief="flat", bd=0,
            padx=22, pady=8, cursor="hand2",
        )
        cancel.pack(side="right", padx=(0, 10))

        win.update_idletasks()
        w = max(640, win.winfo_reqwidth())
        h = max(480, win.winfo_reqheight())
        pw, ph = voice_win.primary_screen_size()
        win.geometry("%dx%d+%d+%d" % (w, h, max(0, (pw - w) // 2), max(0, (ph - h) // 2)))
        win.deiconify()
        win.lift()
        win.focus_force()
        self._hk_entry.focus_set()
        log("settings dialog opened")

    def _set_hk_hint(self, text: str, kind: str = "muted") -> None:
        colors = {"muted": MUTED, "ok": "#86EFAC", "error": "#FCA5A5"}
        try:
            self._hk_hint.configure(text=text, fg=colors.get(kind, MUTED))
        except tk.TclError:
            pass

    def _on_hotkey_capture(self, event):
        ks = event.keysym
        if ks in ("Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R",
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
        log("settings cancelled")
        spec = self._settings_resume_spec
        if spec is None:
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
        self.config["hotkey"] = spec.canonical
        self.config["auto_paste"] = bool(self._auto_var.get())
        self.config["max_record_seconds"] = max_sec
        self.config["input_device"] = device
        self._requested_spec = spec
        self._save_config()
        self._close_settings_window()
        log("settings saved: hotkey=%s auto_paste=%s max=%s device=%s startup=%s" % (
            spec.canonical, self.config["auto_paste"], max_sec, device, want_startup))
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
        if not node_path:
            log("Node.js not found; transcription will not work until it is installed")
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
