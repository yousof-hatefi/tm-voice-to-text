"""End-to-end check of a packaged release folder on Windows.

Usage: python e2e_windows.py <release folder> <sample.wav (16 kHz mono s16)>
Covers the Rust engine, the Python widget, the Rust server and the shortcuts.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np

root = Path(sys.argv[1]).resolve()
with wave.open(sys.argv[2]) as w:
    pcm = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("<f4") / 32768.0
tmp = Path(tempfile.mkdtemp())
sample = tmp / "نمونه صدا.f32"
pcm.tofile(sample)
release = root / "rust" / "target" / "release"


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name, detail, flush=True)
    if not ok:
        sys.exit(1)


def engine(path):
    out = subprocess.run([str(release / "tmvoice-engine.exe"), "--pcm", str(path)],
                         capture_output=True, timeout=300).stdout.decode("utf-8")
    return json.loads(out)


short = engine(sample)
check("engine short", short.get("ok") and "سلام" in short.get("text", ""), json.dumps(short, ensure_ascii=False))
np.tile(pcm, 8).tofile(tmp / "long.f32")
long = engine(tmp / "long.f32")
check("engine long", long.get("ok") and long.get("segments", 0) > 1, "segments=%s ms=%s" % (long.get("segments"), long.get("ms_total")))
np.zeros(16000, "<f4").tofile(tmp / "silent.f32")
check("engine silence", engine(tmp / "silent.f32").get("silent") is True)

# widget: record (simulated audio) -> Rust daemon -> result, twice
sys.path.insert(0, str(root))
import voice_hotkey  # noqa: E402

check("widget uses rust", voice_hotkey.engine_command()[0].endswith("tmvoice-engine.exe"))
cfg = dict(voice_hotkey.DEFAULT_CONFIG, auto_paste=False)
args = argparse.Namespace(simulate_f32=str(sample), instance="e2e", no_single_instance=True, quit_after=0)
widget = voice_hotkey.VoiceWidget(args, cfg, "")
for attempt in (1, 2):
    widget.last_text = ""
    widget._start_recording()
    end = time.time() + 120
    while time.time() < end and not (widget.state in ("done", "error") and widget.last_text):
        widget.root.update()
        time.sleep(0.02)
    check("widget dictation %d" % attempt, "سلام" in widget.last_text, widget.last_text or widget.error_msg)
    widget._set_idle()
widget.quit_app()
voice_hotkey.reset_engine_daemon()

# web server
env = dict(os.environ, TMVOICE_NO_BROWSER="1", TMVOICE_PORT="8941")
exe = str(release / "tmvoice-server.exe")
server = subprocess.Popen([exe], env=env)
try:
    session = root / "runtime" / "session.json"
    for _ in range(50):
        time.sleep(0.2)
        if session.is_file():
            break
    token = json.loads(session.read_text())["token"]
    base = "http://127.0.0.1:8941"

    def get(path):
        with urllib.request.urlopen(base + path, timeout=30) as r:
            return r.read()

    check("server page", b"<html" in get("/").lower())
    model = next((root / "app" / "models" / "shenava").glob("*.onnx"))
    check("server model", len(get("/models/shenava/" + model.name)) == model.stat().st_size)
    upload = tmp / "ویس تلگرام.wav"
    shutil.copy(sys.argv[2], upload)
    subprocess.run([exe, str(upload)], env=env, check=True, timeout=60)
    item = json.loads(get("/api/pending?s=" + token))
    check("server forward", item.get("name") == upload.name and get(item["url"]) == upload.read_bytes())
finally:
    server.kill()

# the two ways a user starts the web app: the .bat file and the shortcut script
def pings():
    for _ in range(50):
        time.sleep(0.2)
        try:
            with urllib.request.urlopen("http://127.0.0.1:8941/api/ping", timeout=2) as r:
                return json.load(r)["ok"]
        except OSError:
            pass
    return False


for name, cmd in (("bat", ["cmd", "/c", str(root / "Start-WebApp.bat")]),
                  ("shortcut script", [sys.executable, str(root / "open_app.py")])):
    subprocess.run(cmd, env=env, check=True, timeout=60)
    check("start via " + name, pings())
    subprocess.run(["taskkill", "/F", "/IM", "tmvoice-server.exe"], capture_output=True)
    time.sleep(1)

# shortcuts (CI runner profile only)
if os.environ.get("CI"):
    r = subprocess.run([sys.executable, str(root / "install_shortcuts.py"), "--no-startup"], capture_output=True)
    check("shortcuts", r.returncode == 0, r.stdout.decode("utf-8", "replace"))
print("ALL PASSED")
