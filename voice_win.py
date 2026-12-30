# -*- coding: utf-8 -*-
"""Win32 helpers for TM Voice to Text (no third-party packages needed).

Global hotkeys, clipboard access, focus/paste automation, shortcut creation and
single-instance mutex.  Everything here is used by voice_hotkey.py.
"""
from __future__ import annotations

import base64
import ctypes
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = os.name == "nt"

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
WM_APP = 0x8000

SW_RESTORE = 9
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_RCONTROL = 0xA3

# Low-level hooks (single-tap Right Ctrl). The hook never swallows events.
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_XBUTTONDOWN = 0x020B
WM_NCLBUTTONDOWN = 0x00A1
WM_NCRBUTTONDOWN = 0x00A4
WM_NCMBUTTONDOWN = 0x00A7
WM_APP_TAP = WM_APP + 2

ERROR_HOTKEY_ALREADY_REGISTERED = 1409
ERROR_ALREADY_EXISTS = 183
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

ULONG_PTR = ctypes.c_size_t
HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    # ---- prototypes (64-bit safe!) ----
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = ctypes.c_void_p
    user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
    user32.SystemParametersInfoW.restype = wintypes.BOOL

    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL


def enable_dpi_awareness() -> None:
    """Per-monitor DPI awareness so Tk coordinates match physical pixels."""
    if not IS_WINDOWS:
        return
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


def set_app_user_model_id(app_id: str) -> None:
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# hotkeys
# ---------------------------------------------------------------------------
class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


_MOD_NAMES = {
    "ctrl": ("ctrl", MOD_CONTROL),
    "control": ("ctrl", MOD_CONTROL),
    "alt": ("alt", MOD_ALT),
    "shift": ("shift", MOD_SHIFT),
    "win": ("win", MOD_WIN),
    "windows": ("win", MOD_WIN),
    "super": ("win", MOD_WIN),
    "meta": ("win", MOD_WIN),
}
_SPECIAL_KEYS = {
    "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
    "esc": 0x1B, "escape": 0x1B, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28,
    "left": 0x25, "right": 0x27,
}
_KEY_DISPLAY = {
    0x20: "Space", 0x0D: "Enter", 0x09: "Tab", 0x1B: "Esc", 0x08: "Backspace",
    0x2E: "Delete", 0x2D: "Insert", 0x24: "Home", 0x23: "End",
    0x21: "PageUp", 0x22: "PageDown", 0x26: "Up", 0x28: "Down",
    0x25: "Left", 0x27: "Right",
}


@dataclass(frozen=True)
class HotkeySpec:
    mods: int          # MOD_* flags (without MOD_NOREPEAT)
    vk: int            # virtual-key code
    canonical: str     # e.g. "ctrl+alt+space" or "rctrl"
    display: str       # e.g. "Ctrl+Alt+Space" or "Right Ctrl"
    tap_only: bool = False  # True for the single-tap Right Ctrl listener


def rctrl_spec() -> HotkeySpec:
    """Special hotkey: one short tap of the right Ctrl key (no modifiers)."""
    return HotkeySpec(mods=0, vk=VK_RCONTROL, canonical="rctrl", display="Right Ctrl", tap_only=True)


class RightCtrlTapDetector:
    """Pure state machine deciding whether Right Ctrl was a single short tap.

    A hold that lasts too long, or any other key / mouse click pressed while
    Right Ctrl is held, cancels the tap. Repeats of Right Ctrl itself are
    ignored. No Win32 calls here so it is unit-testable everywhere.
    """

    def __init__(self, max_hold: float = 0.45, min_hold: float = 0.015):
        self.max_hold = float(max_hold)
        self.min_hold = float(min_hold)
        self._down_at = None
        self._invalid = False

    @property
    def is_down(self) -> bool:
        return self._down_at is not None

    def key_down(self, vk: int, now: float, other_down: bool = False) -> bool:
        if int(vk) == VK_RCONTROL:
            # If a previous key-up was lost (e.g. a secure-attention sequence),
            # a much later key-down starts a fresh press instead of staying stuck.
            if self._down_at is not None and (float(now) - self._down_at) > self.max_hold:
                self._down_at = None
            if self._down_at is None:
                self._down_at = float(now)
                self._invalid = bool(other_down)
            return False
        self.other_activity(now)
        return False

    def other_activity(self, now: float = 0.0) -> None:
        if self._down_at is not None:
            self._invalid = True

    def key_up(self, vk: int, now: float) -> bool:
        if int(vk) != VK_RCONTROL or self._down_at is None:
            return False
        held = float(now) - self._down_at
        invalid = self._invalid
        self._down_at = None
        self._invalid = False
        return (not invalid) and (self.min_hold <= held <= self.max_hold)

    def cancel(self) -> None:
        self._down_at = None
        self._invalid = False


def _key_name_to_vk(key: str) -> int:
    k = key.strip().lower()
    if k in _SPECIAL_KEYS:
        return _SPECIAL_KEYS[k]
    if len(k) == 1 and k.isalnum() and k.isascii():
        return ord(k.upper())
    if len(k) >= 2 and k[0] == "f" and k[1:].isdigit():
        n = int(k[1:])
        if 1 <= n <= 24:
            return 0x70 + (n - 1)
    raise ValueError("کلید «%s» پشتیبانی نمی‌شود." % key)


def hotkey_from_parts(mods: int, vk: int) -> HotkeySpec:
    """Validate modifier flags + virtual-key and build a HotkeySpec."""
    mods = int(mods) & (MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_WIN)
    if not (mods & (MOD_CONTROL | MOD_ALT | MOD_WIN)):
        raise ValueError("کلید میانبر باید حداقل Ctrl یا Alt داشته باشد.")
    if vk in (0x10, 0x11, 0x12, 0x5B, 0x5C):  # only a modifier was pressed
        raise ValueError("یک کلید حرف، عدد یا کلید ویژه هم لازم است.")
    if vk in _KEY_DISPLAY:
        disp_key = _KEY_DISPLAY[vk]
        canon_key = disp_key.lower()
    elif 0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A:
        disp_key = chr(vk).upper()
        canon_key = disp_key.lower()
    elif 0x70 <= vk <= 0x87:
        disp_key = "F%d" % (vk - 0x70 + 1)
        canon_key = disp_key.lower()
    elif vk == 0x7B:  # F12
        disp_key = "F12"
        canon_key = "f12"
    else:
        raise ValueError("این کلید برای میانبر پشتیبانی نمی‌شود.")
    parts, disp = [], []
    if mods & MOD_CONTROL:
        parts.append("ctrl"); disp.append("Ctrl")
    if mods & MOD_ALT:
        parts.append("alt"); disp.append("Alt")
    if mods & MOD_SHIFT:
        parts.append("shift"); disp.append("Shift")
    if mods & MOD_WIN:
        parts.append("win"); disp.append("Win")
    parts.append(canon_key)
    disp.append(disp_key)
    return HotkeySpec(mods=mods, vk=vk, canonical="+".join(parts), display="+".join(disp))


def parse_hotkey(text: str) -> HotkeySpec:
    """Parse strings like 'ctrl+alt+space', 'Ctrl + Shift + Q' or 'rctrl'."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("کلید میانبر خالی است.")
    compact = raw.lower().replace("_", "").replace("-", "").replace(" ", "")
    if compact in ("rctrl", "rightctrl"):
        return rctrl_spec()
    tokens = [t.strip() for t in raw.replace(" ", "+").split("+") if t.strip()]
    mods = 0
    key = None
    for tok in tokens:
        low = tok.lower()
        if low in _MOD_NAMES:
            mods |= _MOD_NAMES[low][1]
        elif key is None:
            key = tok
        else:
            raise ValueError("کلید میانبر معتبر نیست: %s" % raw)
    if key is None:
        raise ValueError("یک کلید حرف، عدد یا کلید ویژه هم لازم است.")
    return hotkey_from_parts(mods, _key_name_to_vk(key))


def vk_to_key_name(vk: int) -> str | None:
    """Best-effort VK -> lowercase name used in config (for the settings dialog)."""
    vk = int(vk)
    if vk == VK_RCONTROL:
        return "rctrl"
    if vk in (0x20, 0x0D, 0x09, 0x1B, 0x08, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27):
        return _KEY_DISPLAY[vk].lower()
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    if 0x70 <= vk <= 0x87:
        return "f%d" % (vk - 0x70 + 1)
    return None


class HotkeyError(Exception):
    def __init__(self, message: str, code: int = 0):
        super().__init__(message)
        self.code = code


class HotkeyListener:
    """Registers a global hotkey on its own thread with RegisterHotKey()."""

    def __init__(self, spec: HotkeySpec, callback, hotkey_id: int = 1):
        import threading

        self.spec = spec
        self.callback = callback
        self.hotkey_id = hotkey_id
        self.thread = threading.Thread(target=self._run, name="TMVoiceHotkey", daemon=True)
        self.registered = threading.Event()
        self.ok = False
        self.error_code = 0
        self.tid = 0
        self._stop_requested = False

    def start(self, timeout: float = 3.0) -> bool:
        self.thread.start()
        self.registered.wait(timeout)
        return self.ok

    def _run(self) -> None:
        if not IS_WINDOWS:
            self.registered.set()
            return
        self.tid = kernel32.GetCurrentThreadId()
        ok = user32.RegisterHotKey(None, self.hotkey_id, self.spec.mods | MOD_NOREPEAT, self.spec.vk)
        if not ok:
            self.error_code = ctypes.get_last_error()
            self.registered.set()
            return
        self.ok = True
        self.registered.set()
        msg = wintypes.MSG()
        while True:
            r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            if msg.message == WM_HOTKEY and int(msg.wParam) == self.hotkey_id:
                try:
                    self.callback()
                except Exception:
                    pass
            elif msg.message == WM_APP + 1:
                break
        try:
            user32.UnregisterHotKey(None, self.hotkey_id)
        except Exception:
            pass

    def stop(self) -> None:
        self._stop_requested = True
        if self.tid and IS_WINDOWS:
            try:
                user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self.thread.is_alive():
            self.thread.join(timeout=1.0)


class RightCtrlTapListener:
    """Global low-level hook that fires on one short tap of Right Ctrl.

    The hook only observes keyboard/mouse events and always forwards them to
    the next hook, so normal Ctrl shortcuts keep working. Callback work is
    deferred to the listener thread's message loop; the hook procedure itself
    stays minimal and never blocks.
    """

    def __init__(self, callback):
        import threading

        self.callback = callback
        self.thread = threading.Thread(target=self._run, name="TMVoiceRightCtrl", daemon=True)
        self.registered = threading.Event()
        self.ok = False
        self.error_code = 0
        self.tid = 0
        self._kb_hook = None
        self._mouse_hook = None
        self._kb_cb = None
        self._mouse_cb = None
        self._detector = RightCtrlTapDetector()

    def start(self, timeout: float = 3.0) -> bool:
        self.thread.start()
        self.registered.wait(timeout)
        return self.ok

    def _run(self) -> None:
        if not IS_WINDOWS:
            self.registered.set()
            return
        self.tid = kernel32.GetCurrentThreadId()
        try:
            hmod = kernel32.GetModuleHandleW(None)
            self._kb_cb = HOOKPROC(self._kb_proc)
            self._mouse_cb = HOOKPROC(self._mouse_proc)
            self._kb_hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kb_cb, hmod, 0)
            if not self._kb_hook:
                self.error_code = ctypes.get_last_error()
                self.registered.set()
                return
            try:
                self._mouse_hook = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mouse_cb, hmod, 0)
            except Exception:
                self._mouse_hook = None
            self.ok = True
            self.registered.set()
            msg = wintypes.MSG()
            while True:
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r == 0 or r == -1:
                    break
                if msg.message == WM_APP_TAP:
                    try:
                        self.callback()
                    except Exception:
                        pass
                elif msg.message == WM_APP + 1:
                    break
        except Exception:
            self.error_code = ctypes.get_last_error()
            self.registered.set()
        finally:
            for hook in (self._mouse_hook, self._kb_hook):
                if hook:
                    try:
                        user32.UnhookWindowsHookEx(hook)
                    except Exception:
                        pass
            self._kb_hook = None
            self._mouse_hook = None
            self._detector.cancel()

    def _any_other_down(self) -> bool:
        """True if a mouse button or another modifier is held right now."""
        try:
            for vk in (0x01, 0x02, 0x03, 0x04, 0x05, 0x06,
                       0xA0, 0xA1, 0xA2, 0xA4, 0xA5, 0x5B, 0x5C):
                if user32.GetAsyncKeyState(vk) & 0x8000:
                    return True
        except Exception:
            pass
        return False

    def _kb_proc(self, n_code, w_param, l_param):
        if n_code >= 0:
            try:
                kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                msg = int(w_param)
                vk = int(kb.vkCode)
                now = time.perf_counter()
                if msg in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if vk == VK_RCONTROL:
                        self._detector.key_down(vk, now, other_down=self._any_other_down())
                    elif self._detector.is_down:
                        self._detector.other_activity(now)
                elif msg in (WM_KEYUP, WM_SYSKEYUP) and vk == VK_RCONTROL:
                    if self._detector.key_up(vk, now):
                        try:
                            user32.PostThreadMessageW(self.tid, WM_APP_TAP, 0, 0)
                        except Exception:
                            pass
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def _mouse_proc(self, n_code, w_param, l_param):
        if n_code >= 0 and int(w_param) in (
            WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN,
            WM_NCLBUTTONDOWN, WM_NCRBUTTONDOWN, WM_NCMBUTTONDOWN,
        ):
            try:
                self._detector.other_activity(time.perf_counter())
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, w_param, l_param)

    def stop(self) -> None:
        if self.tid and IS_WINDOWS:
            try:
                user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self.thread.is_alive():
            self.thread.join(timeout=1.0)


def register_hotkey(spec: HotkeySpec, callback, hotkey_id: int = 1):
    """Create + start a listener or raise HotkeyError with a Persian message."""
    if getattr(spec, "tap_only", False):
        tap_listener = RightCtrlTapListener(callback)
        if tap_listener.start():
            return tap_listener
        code = tap_listener.error_code
        raise HotkeyError("فعال‌سازی ضربهٔ کوتاه %s ممکن نشد (کد %d)." % (spec.display, code), code)
    listener = HotkeyListener(spec, callback, hotkey_id)
    if listener.start():
        return listener
    code = listener.error_code
    if code == ERROR_HOTKEY_ALREADY_REGISTERED:
        raise HotkeyError("کلید میانبر %s قبلاً توسط برنامهٔ دیگری رزرو شده است." % spec.display, code)
    raise HotkeyError("ثبت کلید میانبر %s ممکن نشد (کد %d)." % (spec.display, code), code)


# ---------------------------------------------------------------------------
# windows / focus / keyboard injection
# ---------------------------------------------------------------------------
def foreground_window() -> int:
    if not IS_WINDOWS:
        return 0
    return int(user32.GetForegroundWindow() or 0)


def is_window(hwnd: int) -> bool:
    return bool(IS_WINDOWS and hwnd and user32.IsWindow(hwnd))


def window_pid(hwnd: int) -> int:
    if not IS_WINDOWS or not hwnd:
        return 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def is_own_window(hwnd: int) -> bool:
    return bool(hwnd) and window_pid(hwnd) == os.getpid()


def ensure_foreground(hwnd: int) -> bool:
    """Bring hwnd to the foreground (working around Windows' focus lock)."""
    if not IS_WINDOWS or not is_window(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    if int(user32.GetForegroundWindow() or 0) == int(hwnd):
        return True
    cur_tid = kernel32.GetCurrentThreadId()
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached = []
    try:
        if fg_tid and fg_tid != cur_tid:
            if user32.AttachThreadInput(cur_tid, fg_tid, True):
                attached.append(fg_tid)
        if tgt_tid and tgt_tid != cur_tid and tgt_tid not in attached:
            if user32.AttachThreadInput(cur_tid, tgt_tid, True):
                attached.append(tgt_tid)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.04)
        return int(user32.GetForegroundWindow() or 0) == int(hwnd)
    finally:
        for tid in attached:
            try:
                user32.AttachThreadInput(cur_tid, tid, False)
            except Exception:
                pass


def key_down(vk: int) -> bool:
    if not IS_WINDOWS:
        return False
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _key_input(vk: int, up: bool = False) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.u.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=(KEYEVENTF_KEYUP if up else 0), time=0, dwExtraInfo=0)
    return inp


def send_combo(modifier_vks: list[int], vk: int) -> bool:
    """Press modifier keys + one key via SendInput (all released afterwards)."""
    if not IS_WINDOWS:
        return False
    seq = [_key_input(m, False) for m in modifier_vks]
    seq.append(_key_input(vk, False))
    seq.append(_key_input(vk, True))
    seq.extend(_key_input(m, True) for m in reversed(modifier_vks))
    arr = (INPUT * len(seq))(*seq)
    sent = user32.SendInput(len(seq), ctypes.byref(arr), ctypes.sizeof(INPUT))
    return sent == len(seq)


def paste_clipboard() -> bool:
    """Send Ctrl+V to the foreground window."""
    return send_combo([VK_CONTROL], 0x56)


def send_hotkey_for_test(spec: HotkeySpec) -> bool:
    """Synthesize the global hotkey (used by automated tests)."""
    if getattr(spec, "tap_only", False):
        # a realistic short tap: hold for ~60 ms like a human tap
        down = (_key_input(VK_RCONTROL, False),)
        up = (_key_input(VK_RCONTROL, True),)
        d = (INPUT * 1)(*down)
        u = (INPUT * 1)(*up)
        if user32.SendInput(1, ctypes.byref(d), ctypes.sizeof(INPUT)) != 1:
            return False
        time.sleep(0.06)
        return user32.SendInput(1, ctypes.byref(u), ctypes.sizeof(INPUT)) == 1
    mods = []
    if spec.mods & MOD_CONTROL:
        mods.append(VK_CONTROL)
    if spec.mods & MOD_ALT:
        mods.append(VK_MENU)
    if spec.mods & MOD_SHIFT:
        mods.append(VK_SHIFT)
    if spec.mods & MOD_WIN:
        mods.append(VK_LWIN)
    return send_combo(mods, spec.vk)


# ---------------------------------------------------------------------------
# clipboard
# ---------------------------------------------------------------------------
def set_clipboard_text(text: str) -> bool:
    """Put Unicode text on the Windows clipboard (persists after this process exits)."""
    if not IS_WINDOWS:
        return False
    data = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
    raw = data.encode("utf-16-le") + b"\x00\x00"
    opened = False
    for _ in range(15):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        return False
    try:
        if not user32.EmptyClipboard():
            return False
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, raw, len(raw))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True
    finally:
        user32.CloseClipboard()


def get_clipboard_text() -> str:
    """Read back Unicode text from the Windows clipboard (used by tests/menu checks)."""
    if not IS_WINDOWS:
        return ""
    for _ in range(15):
        if user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        return ""
    try:
        if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return ""
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


# ---------------------------------------------------------------------------
# screens, mutex, shortcuts
# ---------------------------------------------------------------------------
def primary_screen_size() -> tuple[int, int]:
    if not IS_WINDOWS:
        return (1920, 1080)
    try:
        return (int(user32.GetSystemMetrics(0)) or 1920, int(user32.GetSystemMetrics(1)) or 1080)
    except Exception:
        return (1920, 1080)


def virtual_screen_bounds() -> tuple[int, int, int, int]:
    if not IS_WINDOWS:
        return (0, 0, 1920, 1080)
    try:
        vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = user32.GetSystemMetrics(77)
        vw = user32.GetSystemMetrics(78) or 1920
        vh = user32.GetSystemMetrics(79) or 1080
        return int(vx), int(vy), int(vw), int(vh)
    except Exception:
        return (0, 0, 1920, 1080)


def acquire_mutex(name: str):
    """Return (handle, created_new). handle is None if the mutex already existed."""
    if not IS_WINDOWS:
        return (None, True)
    handle = kernel32.CreateMutexW(None, False, "Local\\" + name)
    err = ctypes.get_last_error()
    if not handle:
        return (None, True)
    if err == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return (None, False)
    return (handle, True)


def release_mutex(handle) -> None:
    if IS_WINDOWS and handle:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass


def _powershell_exe() -> str:
    sysroot = os.environ.get("SystemRoot", r"C:\Windows")
    p = Path(sysroot) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    return str(p) if p.exists() else "powershell.exe"


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def create_shortcut(
    lnk_path: str | os.PathLike,
    target: str,
    arguments: str = "",
    working_dir: str = "",
    icon: str = "",
    description: str = "",
    window_style: int = 1,
) -> bool:
    """Create/replace a .lnk shortcut.

    The shortcut is first written to an ASCII-only temp path (WScript.Shell
    cannot reliably save Unicode filenames), then copied to lnk_path by Python.
    """
    lnk_path = Path(lnk_path)
    tmpdir = Path(tempfile.gettempdir()) / ("tmvoice-lnk-" + uuid.uuid4().hex[:8])
    try:
        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        tmpdir.mkdir(parents=True, exist_ok=True)
        tmp = tmpdir / "s.lnk"
        lines = [
            "$ErrorActionPreference = 'Stop'",
            "$sh = New-Object -ComObject WScript.Shell",
            "$s = $sh.CreateShortcut(%s)" % _ps_quote(str(tmp)),
            "$s.TargetPath = %s" % _ps_quote(target),
            "$s.Arguments = %s" % _ps_quote(arguments),
            "$s.WorkingDirectory = %s" % _ps_quote(working_dir),
            "$s.Description = %s" % _ps_quote(description),
            "$s.WindowStyle = %d" % int(window_style),
        ]
        if icon:
            lines.append("$s.IconLocation = %s" % _ps_quote(icon))
        lines.append("$s.Save()")
        script = "; ".join(lines)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        proc = subprocess.run(
            [_powershell_exe(), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True, timeout=40, creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode != 0 or not tmp.exists():
            return False
        if lnk_path.exists():
            try:
                lnk_path.unlink()
            except OSError:
                pass
        shutil.copyfile(str(tmp), str(lnk_path))
        return lnk_path.exists()
    except Exception:
        return False
    finally:
        shutil.rmtree(str(tmpdir), ignore_errors=True)


def startup_shortcut_path(name: str = "تایپ صوتی فارسی.lnk") -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / name


def startup_enabled(name: str = "تایپ صوتی فارسی.lnk") -> bool:
    try:
        return startup_shortcut_path(name).is_file()
    except Exception:
        return False


def set_startup(
    enabled: bool,
    script_path: str | os.PathLike,
    icon_path: str | os.PathLike,
    pythonw: str | None = None,
    name: str = "تایپ صوتی فارسی.lnk",
) -> bool:
    """Create or remove the widget's Startup-folder shortcut."""
    lnk = startup_shortcut_path(name)
    if not enabled:
        try:
            if lnk.exists():
                lnk.unlink()
            return not lnk.exists()
        except OSError:
            return False
    target = pythonw or str(Path(os.sys.executable).with_name("pythonw.exe"))
    if not Path(target).exists():
        target = os.sys.executable
    ok = create_shortcut(
        lnk,
        target=target,
        arguments='"%s"' % str(script_path),
        working_dir=str(Path(script_path).resolve().parent),
        icon="%s,0" % icon_path,
        description="Persian voice typing (offline, Shenava Rizeh)",
    )
    return ok and lnk.exists()


# ---------------------------------------------------------------------------
# self-test of keyboard simulation helpers (run: python voice_win.py)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    def _selftest():
        spec = parse_hotkey("ctrl+alt+space")
        assert spec.mods == (MOD_CONTROL | MOD_ALT) and spec.vk == 0x20
        assert spec.display == "Ctrl+Alt+Space", spec.display
        spec2 = parse_hotkey("Ctrl + Shift + Q")
        assert spec2.canonical == "ctrl+shift+q" and spec2.vk == ord("Q")
        assert parse_hotkey("win+shift+f5").vk == 0x74
        assert vk_to_key_name(0x20) == "space" and vk_to_key_name(0x51) == "q"
        for bad in ("", "space", "ctrl", "ctrl+alt", "ctrl+alt+é", "ctrl+alt+q+w"):
            try:
                parse_hotkey(bad)
            except ValueError:
                pass
            else:
                raise AssertionError("should reject %r" % bad)
        assert ctypes.sizeof(INPUT) == 40, ctypes.sizeof(INPUT)
        assert set_clipboard_text("سلام دنیا ۱۲۳")
        assert get_clipboard_text() == "سلام دنیا ۱۲۳", repr(get_clipboard_text())
        assert set_clipboard_text("خط اول\nخط دوم")
        assert get_clipboard_text() == "خط اول\r\nخط دوم", repr(get_clipboard_text())
        ok = create_shortcut(
            Path(tempfile.gettempdir()) / "tmvoice-selftest" / "تست.lnk",
            target=_powershell_exe(),
            arguments="-NoProfile",
            working_dir=str(Path(tempfile.gettempdir())),
            icon="%s,0" % (Path(__file__).resolve().parent / "app.ico"),
            description="selftest",
        )
        assert ok, "create_shortcut failed"
        assert (Path(tempfile.gettempdir()) / "tmvoice-selftest" / "تست.lnk").exists()
        print("voice_win selftest OK; clipboard roundtrip (unicode) verified")

    _selftest()
