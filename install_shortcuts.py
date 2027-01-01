#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Create/refresh all Windows shortcuts for TM Voice to Text.

Run:  python install_shortcuts.py [--no-startup]

Creates (replacing existing ones with the same name):
  * Desktop\\تبدیل صدا به متن فارسی.lnk          (full file converter app)
  * Desktop\\تایپ صوتی فارسی.lnk                   (always-on-top voice typing pill)
  * Start Menu\\Programs\\... (both shortcuts)
  * SendTo\\تبدیل صدا به متن فارسی.lnk            (right-click audio file -> Send To)
  * Startup\\تایپ صوتی فارسی.lnk                  (unless --no-startup)

All targets are relative to this folder, so run this script again after moving it.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import voice_win

ROOT = Path(__file__).resolve().parent
ICON = ROOT / "app.ico"
FULL_SHORTCUT = "تبدیل صدا به متن فارسی.lnk"
WIDGET_SHORTCUT = "تایپ صوتی فارسی.lnk"


def pythonw_exe() -> str:
    p = Path(sys.executable).with_name("pythonw.exe")
    return str(p) if p.is_file() else sys.executable


def desktop_dir() -> Path:
    d = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
    return d if d.is_dir() else d


def start_menu_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def sendto_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "SendTo"


def safe_print(text: str) -> None:
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    sys.stdout.write(text.encode(enc, "backslashreplace").decode(enc) + "\n")


def ensure_default_config() -> None:
    cfg = ROOT / "voice-config.json"
    if cfg.exists():
        return
    cfg.write_text(json.dumps({
        "hotkey": "rctrl",
        "auto_paste": True,
        "max_record_seconds": 120,
        "input_device": None,
        "language": "fa",
        "theme": "kashi",
        "base": "dark",
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Create Windows shortcuts for TM Voice to Text")
    parser.add_argument("--no-startup", action="store_true", help="do not create the Startup shortcut")
    args = parser.parse_args(argv)

    pyw = pythonw_exe()
    server = ROOT / "open_app.py"
    widget = ROOT / "voice_hotkey.py"
    icon = "%s,0" % ICON

    jobs: list[tuple[str, Path, str, str]] = []
    # (label, path, script, description)
    jobs.append(("desktop-full", desktop_dir() / FULL_SHORTCUT, str(server), "Persian speech to text (offline, Shenava)"))
    jobs.append(("startmenu-full", start_menu_dir() / FULL_SHORTCUT, str(server), "Persian speech to text (offline, Shenava)"))
    jobs.append(("sendto-full", sendto_dir() / FULL_SHORTCUT, str(server), "Persian speech to text (offline, Shenava)"))
    jobs.append(("desktop-voice", desktop_dir() / WIDGET_SHORTCUT, str(widget), "Persian voice typing (offline, Shenava)"))
    jobs.append(("startmenu-voice", start_menu_dir() / WIDGET_SHORTCUT, str(widget), "Persian voice typing (offline, Shenava)"))
    if not args.no_startup:
        jobs.append(("startup-voice", voice_win.startup_shortcut_path(WIDGET_SHORTCUT), str(widget),
                     "Persian voice typing (offline, Shenava)"))

    ensure_default_config()
    (ROOT / "runtime").mkdir(exist_ok=True)
    (ROOT / "runtime" / "inbox").mkdir(exist_ok=True)

    failed = 0
    for label, lnk, script, desc in jobs:
        ok = voice_win.create_shortcut(
            lnk, target=pyw, arguments='"%s"' % script, working_dir=str(ROOT),
            icon=icon, description=desc,
        )
        safe_print("[%s] %-15s -> %s" % ("ok" if ok else "FAIL", label, lnk))
        if not ok:
            failed += 1
    safe_print("done: %d/%d shortcuts created; run pythonw voice_hotkey.py or use the shortcuts to start."
               % (len(jobs) - failed, len(jobs)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
