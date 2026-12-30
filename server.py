#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local launcher + static server for the offline Persian Shenava web app.

Usage (normally started from the desktop shortcut, via pythonw.exe):

    pythonw server.py [audio-or-video files ...]

* First launch: serves ./app on 127.0.0.1, opens the page in the default browser.
* Later launches / files dropped onto the shortcut: the file is forwarded to the
  already running server and the page picks it up and transcribes it.
* The server only listens on localhost and exits by itself a while after the page
  is closed (heartbeat /api/ping).
* Each server run has a random session token (in runtime/session.json and in the
  page URL); stale browser tabs from an earlier run are ignored.
"""
from __future__ import annotations

import collections
import http.client
import json
import mimetypes
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_DIR = ROOT / "app"
RUNTIME_DIR = ROOT / "runtime"
INBOX_DIR = RUNTIME_DIR / "inbox"
SESSION_FILE = RUNTIME_DIR / "session.json"
LOG_FILE = RUNTIME_DIR / "server.log"
APP_ID = "tm-voice-to-text-shenava"
DEFAULT_PORT = int(os.environ.get("TMVOICE_PORT", "8765"))  # override is for tests / unusual setups
PORT_TRIES = 20
IDLE_TIMEOUT = int(os.environ.get("TMVOICE_IDLE", str(20 * 60)))  # no page activity for this long -> exit
PAGE_ALIVE_WINDOW = 7.0  # seconds; the page sends a heartbeat every 3 s
QUEUE_RECHECK = 8.0  # a queued file still waiting after this long gets a browser tab
MAX_UPLOAD = 4 * 1024 ** 3

mimetypes.add_type("application/wasm", ".wasm")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("application/gzip", ".gz")
mimetypes.add_type("audio/ogg", ".ogg")
mimetypes.add_type("audio/ogg", ".oga")
mimetypes.add_type("audio/opus", ".opus")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/wav", ".wav")
mimetypes.add_type("audio/mp4", ".m4a")
mimetypes.add_type("audio/flac", ".flac")
mimetypes.add_type("video/mp4", ".mp4")
mimetypes.add_type("video/webm", ".webm")

SESSION = ""  # random token of this server run, set in main()
state_lock = threading.Lock()
pending: "collections.deque[dict]" = collections.deque()  # queued files, FIFO
files_meta: "dict[str, dict]" = {}  # stored file name -> {mime}
last_activity = time.monotonic()
last_page = 0.0  # last heartbeat / poll from the page of this server run
SERVER_PORT = 0
browser_lock = threading.Lock()
last_browser_open = 0.0


def log(msg: str) -> None:
    try:
        RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def ensure_dirs() -> None:
    APP_DIR.mkdir(exist_ok=True)
    INBOX_DIR.mkdir(parents=True, exist_ok=True)


def clean_inbox() -> None:
    try:
        for p in INBOX_DIR.iterdir():
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def safe_display_name(name: str) -> str:
    name = os.path.basename((name or "").replace("\\", "/")).strip()
    name = "".join(ch for ch in name if ch >= " " and ch != "\x7f")[:200]
    return name or "audio"


def queue_stream(src, name: str, length: int | None = None) -> str:
    """Copy `length` bytes (or until EOF) from binary file object `src` into the inbox and queue it."""
    name = safe_display_name(name)
    ext = os.path.splitext(name)[1].lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        ext = ""
    stored = uuid.uuid4().hex + ext
    dest = INBOX_DIR / stored
    total = 0
    with open(dest, "wb") as out:
        while True:
            want = 1024 * 1024
            if length is not None:
                if total >= length:
                    break
                want = min(want, length - total)
            chunk = src.read(want)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    mime = mimetypes.guess_type(stored)[0] or "application/octet-stream"
    item_id = uuid.uuid4().hex
    with state_lock:
        files_meta[stored] = {"mime": mime}
        pending.append({"id": item_id, "name": name, "stored": stored, "mime": mime})
    log(f"queued {name} ({total} bytes) as {stored}")
    return item_id


def queue_path(path: Path) -> str:
    with open(path, "rb") as fh:
        return queue_stream(fh, path.name, path.stat().st_size)


def page_is_alive() -> bool:
    return last_page > 0 and (time.monotonic() - last_page) < PAGE_ALIVE_WINDOW


def request_browser(port: int, token: str, dropped: bool = True) -> None:
    """Open the app page in the default browser, at most once every few seconds."""
    global last_browser_open
    if os.environ.get("TMVOICE_NO_BROWSER") == "1":  # used by automated tests
        log("browser requested (suppressed by TMVOICE_NO_BROWSER)")
        return
    with browser_lock:
        now = time.monotonic()
        if now - last_browser_open < 5.0:
            return
        last_browser_open = now
    open_browser(port, token, dropped)


def recheck_queued(item_id: str) -> None:
    """A queued file was handed to a live page; if it is still waiting and no page is alive, open one."""
    with state_lock:
        waiting = any(it["id"] == item_id for it in pending)
    if not waiting or page_is_alive():
        return
    log("queued file not picked up by any page; opening browser")
    request_browser(SERVER_PORT, SESSION, True)


def schedule_recheck(item_id: str, delay: float = QUEUE_RECHECK) -> None:
    t = threading.Timer(delay, recheck_queued, args=(item_id,))
    t.daemon = True
    t.start()


class Handler(SimpleHTTPRequestHandler):
    server_version = "TMVoiceToText/2.0"
    protocol_version = "HTTP/1.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(APP_DIR), **kwargs)

    # keep pythonw silent and avoid stderr writes
    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _serve_inbox(self, stored: str) -> None:
        name = os.path.basename(stored)
        if not re.fullmatch(r"[0-9a-f]{32}(\.[a-z0-9]{1,8})?", name):
            return self.send_error(404)
        path = INBOX_DIR / name
        if not path.is_file():
            return self.send_error(404)
        with state_lock:
            meta = files_meta.pop(name, {})
        log(f"page fetched queued file as {name}")
        ctype = meta.get("mime") or mimetypes.guess_type(name)[0] or "application/octet-stream"
        try:
            size = path.stat().st_size
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with open(path, "rb") as fh:
                shutil.copyfileobj(fh, self.wfile, 1024 * 1024)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def do_GET(self):
        global last_activity, last_page
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        token = (urllib.parse.parse_qs(parsed.query).get("s") or [""])[0]
        valid = bool(SESSION) and secrets.compare_digest(token, SESSION)
        now = time.monotonic()

        if path == "/api/ping":
            if valid:
                last_activity = now
                last_page = now
            return self._json({"app": APP_ID, "ok": True, "session": valid,
                               "page": last_page > 0 and (now - last_page) < PAGE_ALIVE_WINDOW})
        if path == "/api/pending":
            if not valid:
                return self._json({"error": "stale or missing session"}, 403)
            last_activity = now
            last_page = now
            with state_lock:
                item = pending.popleft() if pending else None
            if not item:
                return self._json({"id": None})
            return self._json({"id": item["id"], "name": item["name"], "url": f"/inbox/{item['stored']}?s={SESSION}"})
        if path.startswith("/inbox/"):
            if not valid:
                return self._json({"error": "stale or missing session"}, 403)
            last_activity = now
            last_page = now
            return self._serve_inbox(path[len("/inbox/"):])
        if path == "/":
            self.path = "/index.html"
        return super().do_GET()

    def do_POST(self):
        global last_activity, last_page
        parsed = urllib.parse.urlsplit(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        token = (qs.get("s") or [""])[0]
        if not (SESSION and secrets.compare_digest(token, SESSION)):
            return self._json({"ok": False, "error": "stale or missing session"}, 403)
        now = time.monotonic()
        if parsed.path == "/api/close":
            # the page is going away; a queued file will need a fresh tab
            last_page = 0.0
            return self._json({"ok": True})
        if parsed.path != "/api/queue":
            return self.send_error(404)
        last_activity = now
        name = (qs.get("name") or ["audio"])[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            return self._json({"ok": False, "error": "empty body"}, 400)
        if length > MAX_UPLOAD:
            return self._json({"ok": False, "error": "file too large"}, 413)
        try:
            item_id = queue_stream(self.rfile, name, length)
        except Exception as exc:  # disk full etc.
            log(f"queue failed: {exc!r}")
            return self._json({"ok": False, "error": "could not store file"}, 500)
        if page_is_alive():
            # a page is watching the queue; make sure it really picks the file up
            schedule_recheck(item_id)
        else:
            # nobody is watching the queue: open the app page in the default browser
            t = threading.Timer(0.05, request_browser, args=(self.server.server_address[1], SESSION, True))
            t.daemon = True
            t.start()
        return self._json({"ok": True, "id": item_id})


class Server(ThreadingHTTPServer):
    daemon_threads = True  # a browser closing its keep-alive sockets must not block shutdown

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            return  # normal when a tab is closed or reloaded
        log(f"request error from {client_address}: {exc!r}")


# ---------------------------------------------------------------------------------------------------
# launcher side
# ---------------------------------------------------------------------------------------------------

def ping(port: int, timeout: float = 0.8) -> dict | None:
    """Return the /api/ping answer of a TM Voice to Text server, or None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data if isinstance(data, dict) and data.get("app") == APP_ID else None
    except Exception:
        return None


def read_session() -> tuple[int, str] | None:
    try:
        data = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        port, token = int(data["port"]), str(data["token"])
        if 1024 <= port <= 65535 and re.fullmatch(r"[0-9a-f]{32}", token):
            return port, token
    except Exception:
        pass
    return None


def post_file(port: int, token: str, path: Path) -> bool:
    """Forward a file to an already running local server (streamed POST)."""
    name = urllib.parse.quote(path.name, safe="")
    size = path.stat().st_size
    if size <= 0 or size > MAX_UPLOAD:
        return False
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=900)
    try:
        conn.putrequest("POST", f"/api/queue?name={name}&s={token}")
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("Content-Length", str(size))
        conn.endheaders()
        with open(path, "rb") as fh:
            while True:
                chunk = fh.read(1024 * 1024)
                if not chunk:
                    break
                conn.send(chunk)
        resp = conn.getresponse()
        body = resp.read()
        return resp.status == 200 and b'"ok": true' in body
    except Exception as exc:
        log(f"forward failed ({path}): {exc!r}")
        return False
    finally:
        try:
            conn.close()
        except Exception:
            pass


def open_browser(port: int, token: str, dropped: bool = False) -> None:
    if os.environ.get("TMVOICE_NO_BROWSER") == "1":  # used by automated tests
        return
    url = f"http://127.0.0.1:{port}/?s={token}" + ("&drop=1" if dropped else "")
    try:
        webbrowser.open(url, new=1)
    except Exception as exc:
        log(f"browser open failed: {exc!r}")


def watchdog() -> None:
    interval = max(1.0, min(15.0, IDLE_TIMEOUT / 2))
    while True:
        time.sleep(interval)
        with state_lock:
            idle = not pending
        if idle and (time.monotonic() - last_activity) > IDLE_TIMEOUT:
            log("idle timeout; exiting")
            try:
                sess = read_session()
                if sess and secrets.compare_digest(sess[1], SESSION):
                    SESSION_FILE.unlink(missing_ok=True)
            except OSError:
                pass
            os._exit(0)


def main() -> None:
    global SESSION, last_activity, SERVER_PORT
    ensure_dirs()
    dropped: list[Path] = []
    for arg in sys.argv[1:]:
        try:
            p = Path(arg)
            if p.is_file():
                dropped.append(p)
        except OSError:
            pass

    # 1) is a server of ours already running? forward dropped files to it
    sess = read_session()
    info = ping(sess[0]) if sess else None
    if sess and info:
        port, token = sess
        forwarded = 0
        for p in dropped:
            if post_file(port, token, p):
                forwarded += 1
            else:
                log(f"could not forward {p}")
        if dropped:
            log(f"forwarded {forwarded}/{len(dropped)} file(s) to running server on port {port}")
            # queued files make the server open a browser itself if no page is watching
            if forwarded == 0 and not info.get("page"):
                open_browser(port, token, False)
        elif not info.get("page"):
            # just (re)open the app page when it is not open any more
            request_browser(port, token, False)
        return

    # 2) start a new local server
    httpd = None
    for port in range(DEFAULT_PORT, DEFAULT_PORT + PORT_TRIES):
        try:
            httpd = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    if httpd is None:
        log("no free localhost port available")
        return
    port = httpd.server_address[1]
    SERVER_PORT = port
    SESSION = secrets.token_hex(16)
    try:
        SESSION_FILE.write_text(json.dumps({"port": port, "token": SESSION}), encoding="utf-8")
    except OSError:
        pass
    clean_inbox()
    for p in dropped:
        try:
            queue_path(p)
        except Exception as exc:
            log(f"queue failed ({p}): {exc!r}")

    last_activity = time.monotonic()
    threading.Thread(target=watchdog, daemon=True).start()
    t = threading.Timer(0.25, lambda: request_browser(port, SESSION, bool(dropped)))
    t.daemon = True
    t.start()
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            sess2 = read_session()
            if sess2 and secrets.compare_digest(sess2[1], SESSION):
                SESSION_FILE.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    main()
