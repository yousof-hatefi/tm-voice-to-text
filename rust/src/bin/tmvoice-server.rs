//! Local launcher and static server for the web app (replaces server.py).
//! Usage: tmvoice-server [audio-or-video files ...]
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

use std::collections::{HashMap, VecDeque};
use std::fs::{self, File};
use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::{Component, Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tiny_http::{Header, Method, Request, Response, Server};

const APP_ID: &str = "tm-voice-to-text-shenava";
const PORT_TRIES: u16 = 20;
const PAGE_ALIVE: Duration = Duration::from_secs(7);
const QUEUE_RECHECK: Duration = Duration::from_secs(8);
const MAX_UPLOAD: u64 = 4 * 1024 * 1024 * 1024;

struct Item {
    id: String,
    name: String,
    stored: String,
}

struct State {
    pending: VecDeque<Item>,
    mimes: HashMap<String, &'static str>,
    last_activity: Instant,
    last_page: Option<Instant>,
    last_browser: Option<Instant>,
}

impl State {
    fn page_alive(&self) -> bool {
        self.last_page.is_some_and(|t| t.elapsed() < PAGE_ALIVE)
    }
    fn touch(&mut self) {
        self.last_activity = Instant::now();
        self.last_page = Some(self.last_activity);
    }
}

struct App {
    app_dir: PathBuf,
    runtime: PathBuf,
    token: String,
    port: u16,
    state: Mutex<State>,
}

fn env_u64(name: &str, default: u64) -> u64 {
    std::env::var(name)
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(default)
}

fn log(runtime: &Path, msg: &str) {
    let _ = fs::create_dir_all(runtime);
    if let Ok(mut f) = fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open(runtime.join("server.log"))
    {
        let secs = std::time::UNIX_EPOCH.elapsed().map_or(0, |d| d.as_secs());
        let _ = writeln!(f, "[{secs}] {msg}");
    }
}

fn random_hex() -> Result<String, getrandom::Error> {
    let mut b = [0u8; 16];
    getrandom::fill(&mut b)?;
    Ok(b.iter().map(|x| format!("{x:02x}")).collect())
}

fn mime(path: &str) -> &'static str {
    let ext = path.rsplit('.').next().unwrap_or("").to_ascii_lowercase();
    match ext.as_str() {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript",
        "json" => "application/json",
        "wasm" => "application/wasm",
        "ico" => "image/x-icon",
        "ogg" | "oga" => "audio/ogg",
        "opus" => "audio/opus",
        "mp3" => "audio/mpeg",
        "wav" => "audio/wav",
        "m4a" => "audio/mp4",
        "flac" => "audio/flac",
        "mp4" => "video/mp4",
        "webm" => "video/webm",
        _ => "application/octet-stream",
    }
}

fn header(k: &str, v: &str) -> Header {
    Header::from_bytes(k.as_bytes(), v.as_bytes()).expect("ascii header")
}

fn respond<R: Read>(req: Request, mut res: Response<R>) {
    for (k, v) in [
        ("Server", "TMVoiceToText/2.0"),
        ("Cross-Origin-Opener-Policy", "same-origin"),
        ("Cross-Origin-Embedder-Policy", "require-corp"),
        ("Cross-Origin-Resource-Policy", "same-origin"),
        ("Cache-Control", "no-cache"),
    ] {
        res.add_header(header(k, v));
    }
    // a closed tab is normal
    let _ = req.respond(res.with_chunked_threshold(usize::MAX));
}

fn reply(req: Request, code: u16, body: Value) {
    let res = Response::from_string(body.to_string())
        .with_status_code(code)
        .with_header(header("Content-Type", "application/json; charset=utf-8"));
    respond(req, res);
}

fn not_found(req: Request) {
    respond(
        req,
        Response::from_string("not found").with_status_code(404),
    );
}

fn percent_decode(s: &str, plus: bool) -> String {
    let b = s.as_bytes();
    let mut out = Vec::with_capacity(b.len());
    let mut i = 0;
    while i < b.len() {
        let hex = |j: usize| b.get(j).and_then(|&c| char::from(c).to_digit(16));
        match (b[i], hex(i + 1), hex(i + 2)) {
            (b'%', Some(h), Some(l)) => {
                out.push((h * 16 + l) as u8);
                i += 3;
                continue;
            }
            (b'+', ..) if plus => out.push(b' '),
            (c, ..) => out.push(c),
        }
        i += 1;
    }
    String::from_utf8_lossy(&out).into_owned()
}

fn percent_encode(s: &str) -> String {
    s.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"-._~".contains(&b) {
                char::from(b).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

fn query(q: &str, key: &str) -> Option<String> {
    q.split('&')
        .filter_map(|kv| kv.split_once('='))
        .find(|(k, _)| *k == key)
        .map(|(_, v)| percent_decode(v, true))
}

/// Maps a URL path to a file inside `base`; rejects any attempt to leave it.
fn safe_join(base: &Path, url_path: &str) -> Option<PathBuf> {
    let rel = url_path.trim_start_matches('/');
    let rel = if rel.is_empty() { "index.html" } else { rel };
    if rel.contains('\\') || rel.contains(':') {
        return None;
    }
    let p = Path::new(rel);
    p.components()
        .all(|c| matches!(c, Component::Normal(_)))
        .then(|| base.join(p))
}

fn serve_file(req: Request, path: &Path, ctype: &str) {
    match File::open(path) {
        Ok(f) if path.is_file() => respond(
            req,
            Response::from_file(f).with_header(header("Content-Type", ctype)),
        ),
        _ => not_found(req),
    }
}

impl App {
    fn inbox(&self) -> PathBuf {
        self.runtime.join("inbox")
    }

    fn queue(&self, src: &mut dyn Read, name: &str, length: u64) -> std::io::Result<String> {
        let base = name.replace('\\', "/");
        let name: String = base
            .rsplit('/')
            .next()
            .unwrap_or("")
            .trim()
            .chars()
            .filter(|c| *c >= ' ' && *c != '\x7f')
            .take(200)
            .collect();
        let name = if name.is_empty() {
            "audio".into()
        } else {
            name
        };
        let ext = name
            .rsplit_once('.')
            .map(|(_, e)| e.to_ascii_lowercase())
            .filter(|e| (1..=8).contains(&e.len()) && e.bytes().all(|b| b.is_ascii_alphanumeric()))
            .map_or(String::new(), |e| format!(".{e}"));
        let id = random_hex().map_err(std::io::Error::other)?;
        let stored = format!("{}{ext}", random_hex().map_err(std::io::Error::other)?);
        let dest = self.inbox().join(&stored);
        let copied = std::io::copy(&mut src.take(length), &mut File::create(&dest)?);
        match copied {
            Ok(n) if n == length => {}
            other => {
                let _ = fs::remove_file(&dest);
                return Err(other
                    .err()
                    .unwrap_or_else(|| std::io::ErrorKind::UnexpectedEof.into()));
            }
        }
        let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
        s.mimes.insert(stored.clone(), mime(&stored));
        s.pending.push_back(Item {
            id: id.clone(),
            name,
            stored,
        });
        Ok(id)
    }

    fn open_browser(&self, dropped: bool) {
        if std::env::var("TMVOICE_NO_BROWSER").as_deref() == Ok("1") {
            return;
        }
        {
            let mut s = self.state.lock().unwrap_or_else(|e| e.into_inner());
            if s.last_browser
                .is_some_and(|t| t.elapsed() < Duration::from_secs(5))
            {
                return;
            }
            s.last_browser = Some(Instant::now());
        }
        open_url(&self.runtime, self.port, &self.token, dropped);
    }

    fn handle(self: &Arc<Self>, mut req: Request) {
        let url = req.url().to_string();
        let (path, q) = url.split_once('?').unwrap_or((&url, ""));
        let path = percent_decode(path, false);
        let valid = query(q, "s").as_deref() == Some(&self.token);
        let lock = || self.state.lock().unwrap_or_else(|e| e.into_inner());
        let stale = json!({"ok": false, "error": "stale or missing session"});

        if *req.method() == Method::Post {
            if !valid {
                return reply(req, 403, stale);
            }
            if path == "/api/close" {
                lock().last_page = None;
                return reply(req, 200, json!({"ok": true}));
            }
            if path != "/api/queue" {
                return not_found(req);
            }
            lock().last_activity = Instant::now();
            let length = req.body_length().unwrap_or(0) as u64;
            if length == 0 {
                return reply(req, 400, json!({"ok": false, "error": "empty body"}));
            }
            if length > MAX_UPLOAD {
                return reply(req, 413, json!({"ok": false, "error": "file too large"}));
            }
            let name = query(q, "name").unwrap_or_else(|| "audio".into());
            let id = match self.queue(req.as_reader(), &name, length) {
                Ok(id) => id,
                Err(e) => {
                    log(&self.runtime, &format!("queue failed: {e}"));
                    return reply(
                        req,
                        500,
                        json!({"ok": false, "error": "could not store file"}),
                    );
                }
            };
            let alive = lock().page_alive();
            let app = Arc::clone(self);
            let waiting_id = id.clone();
            thread::spawn(move || {
                if alive {
                    thread::sleep(QUEUE_RECHECK);
                    let s = app.state.lock().unwrap_or_else(|e| e.into_inner());
                    let waiting = s.pending.iter().any(|i| i.id == waiting_id) && !s.page_alive();
                    drop(s);
                    if !waiting {
                        return;
                    }
                }
                app.open_browser(true);
            });
            return reply(req, 200, json!({"ok": true, "id": id}));
        }

        if !matches!(req.method(), Method::Get | Method::Head) {
            return not_found(req);
        }
        if path == "/api/ping" {
            let mut s = lock();
            if valid {
                s.touch();
            }
            let page = s.page_alive();
            drop(s);
            return reply(
                req,
                200,
                json!({"app": APP_ID, "ok": true, "session": valid, "page": page}),
            );
        }
        if path == "/api/pending" {
            if !valid {
                return reply(req, 403, stale);
            }
            let mut s = lock();
            s.touch();
            let item = s.pending.pop_front();
            drop(s);
            let body = match item {
                Some(i) => json!({"id": i.id, "name": i.name,
                                 "url": format!("/inbox/{}?s={}", i.stored, self.token)}),
                None => json!({"id": null}),
            };
            return reply(req, 200, body);
        }
        if let Some(stored) = path.strip_prefix("/inbox/") {
            if !valid {
                return reply(req, 403, stale);
            }
            let mut s = lock();
            s.touch();
            // only names we generated ourselves are ever in this map
            let ctype = s.mimes.remove(stored);
            drop(s);
            let Some(ctype) = ctype else {
                return not_found(req);
            };
            let file = self.inbox().join(stored);
            serve_file(req, &file, ctype);
            let _ = fs::remove_file(file);
            return;
        }
        match safe_join(&self.app_dir, &path) {
            Some(file) => {
                let ctype = mime(&file.to_string_lossy());
                serve_file(req, &file, ctype);
            }
            None => not_found(req),
        }
    }
}

fn open_url(runtime: &Path, port: u16, token: &str, dropped: bool) {
    if std::env::var("TMVOICE_NO_BROWSER").as_deref() == Ok("1") {
        return;
    }
    let extra = if dropped { "&drop=1" } else { "" };
    if let Err(e) = open::that(format!("http://127.0.0.1:{port}/?s={token}{extra}")) {
        log(runtime, &format!("browser open failed: {e}"));
    }
}

/// Minimal HTTP/1.1 client for talking to an already running instance.
fn http(port: u16, method: &str, target: &str, body: Option<&Path>) -> Option<(u16, Value)> {
    let addr = std::net::SocketAddr::from(([127, 0, 0, 1], port));
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_millis(800)).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(if body.is_some() {
        900
    } else {
        2
    })))
    .ok()?;
    let len = match body {
        Some(p) => p.metadata().ok()?.len(),
        None => 0,
    };
    write!(s, "{method} {target} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nContent-Length: {len}\r\n\r\n").ok()?;
    if let Some(p) = body {
        std::io::copy(&mut File::open(p).ok()?, &mut s).ok()?;
    }
    let mut res = String::new();
    s.read_to_string(&mut res).ok()?;
    let code = res.split_whitespace().nth(1)?.parse().ok()?;
    let json = serde_json::from_str(res.split_once("\r\n\r\n")?.1).ok()?;
    Some((code, json))
}

fn read_session(file: &Path) -> Option<(u16, String)> {
    let v: Value = serde_json::from_str(&fs::read_to_string(file).ok()?).ok()?;
    let port = u16::try_from(v["port"].as_u64()?)
        .ok()
        .filter(|p| *p >= 1024)?;
    let token = v["token"].as_str()?;
    (token.len() == 32 && token.bytes().all(|b| b.is_ascii_hexdigit()))
        .then(|| (port, token.to_string()))
}

fn main() {
    let Some(root) = tmvoice::find_root() else {
        eprintln!("app folder not found");
        std::process::exit(1);
    };
    let runtime = root.join("runtime");
    let session_file = runtime.join("session.json");
    let dropped: Vec<PathBuf> = std::env::args_os()
        .skip(1)
        .map(PathBuf::from)
        .filter(|p| p.is_file())
        .collect();

    // 1) forward to a running server of ours
    if let Some((port, token)) = read_session(&session_file) {
        let ping = http(port, "GET", "/api/ping", None).filter(|(_, v)| v["app"] == APP_ID);
        if let Some((_, info)) = ping {
            let page = info["page"].as_bool().unwrap_or(false);
            let mut forwarded = 0;
            for p in &dropped {
                let size = p.metadata().map_or(0, |m| m.len());
                let name = p
                    .file_name()
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default();
                let target = format!("/api/queue?name={}&s={token}", percent_encode(&name));
                let sent = size > 0
                    && size <= MAX_UPLOAD
                    && http(port, "POST", &target, Some(p))
                        .is_some_and(|(c, v)| c == 200 && v["ok"] == true);
                if sent {
                    forwarded += 1;
                } else {
                    log(&runtime, &format!("could not forward {}", p.display()));
                }
            }
            if !page && forwarded == 0 {
                open_url(&runtime, port, &token, false);
            }
            return;
        }
    }

    // 2) start a new server
    let first = u16::try_from(env_u64("TMVOICE_PORT", 8765)).unwrap_or(8765);
    let Some((server, port)) = (first..first.saturating_add(PORT_TRIES))
        .find_map(|p| Server::http(("127.0.0.1", p)).ok().map(|s| (s, p)))
    else {
        return log(&runtime, "no free localhost port available");
    };
    let Ok(token) = random_hex() else {
        return log(&runtime, "no random source");
    };
    let inbox = runtime.join("inbox");
    if let Err(e) = fs::create_dir_all(&inbox) {
        return log(&runtime, &format!("cannot create inbox: {e}"));
    }
    for entry in fs::read_dir(&inbox).into_iter().flatten().flatten() {
        let _ = fs::remove_file(entry.path());
    }
    let _ = fs::write(
        &session_file,
        json!({"port": port, "token": token}).to_string(),
    );

    let app = Arc::new(App {
        app_dir: root.join("app"),
        runtime,
        token,
        port,
        state: Mutex::new(State {
            pending: VecDeque::new(),
            mimes: HashMap::new(),
            last_activity: Instant::now(),
            last_page: None,
            last_browser: None,
        }),
    });
    for p in &dropped {
        let queued = File::open(p).and_then(|mut f| {
            let len = f.metadata()?.len();
            let name = p
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_default();
            app.queue(&mut f, &name, len)
        });
        if let Err(e) = queued {
            log(
                &app.runtime,
                &format!("queue failed ({}): {e}", p.display()),
            );
        }
    }

    let idle = Duration::from_secs(env_u64("TMVOICE_IDLE", 20 * 60));
    let watch = Arc::clone(&app);
    thread::spawn(move || loop {
        thread::sleep(Duration::from_secs((idle.as_secs() / 2).clamp(1, 15)));
        let s = watch.state.lock().unwrap_or_else(|e| e.into_inner());
        if s.pending.is_empty() && s.last_activity.elapsed() > idle {
            if read_session(&session_file).is_some_and(|(_, t)| t == watch.token) {
                let _ = fs::remove_file(&session_file);
            }
            std::process::exit(0);
        }
    });
    let opener = Arc::clone(&app);
    let has_dropped = !dropped.is_empty();
    thread::spawn(move || {
        thread::sleep(Duration::from_millis(250));
        opener.open_browser(has_dropped);
    });

    for req in server.incoming_requests() {
        let app = Arc::clone(&app);
        thread::spawn(move || app.handle(req));
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn static_paths_cannot_escape_the_app_folder() {
        let base = Path::new("app");
        assert_eq!(safe_join(base, "/"), Some(base.join("index.html")));
        for bad in [
            "/../server.py",
            "/a/../../x",
            "//etc/../passwd",
            "/..\\x",
            "/C:/x",
        ] {
            assert_eq!(safe_join(base, bad), None, "{bad}");
        }
    }

    #[test]
    fn percent_coding_round_trips() {
        let name = "ویس تلگرام & 1.ogg";
        assert_eq!(percent_decode(&percent_encode(name), true), name);
    }
}
