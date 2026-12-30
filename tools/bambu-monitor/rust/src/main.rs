#![recursion_limit = "512"]
#![windows_subsystem = "windows"]

mod codec;
mod config;
mod gfx;
mod http;
mod mqtt;
mod native_ui;
mod rtsp;
mod state;
mod status;
mod tray;

use crate::state::{now_sec, AppState};
use std::path::PathBuf;
#[cfg(windows)]
use std::os::windows::ffi::OsStrExt;
use std::process::{Command, Stdio};
use std::sync::atomic::Ordering;
use std::sync::Arc;
use tokio::sync::oneshot;

const ICON: &[u8] = include_bytes!("../bambu.ico");
#[cfg(feature = "configured")]
const DEFAULT_PROFILE: &str = "configured";
#[cfg(not(feature = "configured"))]
const DEFAULT_PROFILE: &str = "clean";

fn write_icon() -> PathBuf {
    let p = config::data_dir().join("bambu.ico");
    let _ = std::fs::create_dir_all(p.parent().unwrap_or(std::path::Path::new(".")));
    if !p.exists() { let _ = std::fs::write(&p, ICON); }
    p
}

fn candidate_browsers() -> Vec<(String, PathBuf, PathBuf)> {
    let pf86 = std::env::var("ProgramFiles(x86)").unwrap_or_else(|_| r"C:\Program Files (x86)".into());
    let pf = std::env::var("ProgramFiles").unwrap_or_else(|_| r"C:\Program Files".into());
    let local = std::env::var("LOCALAPPDATA").unwrap_or_default();
    vec![
        ("Edge".into(), PathBuf::from(&pf86).join(r"Microsoft\Edge\Application\msedge.exe"), PathBuf::from(&local).join(r"Microsoft\Edge\User Data")),
        ("Edge".into(), PathBuf::from(&pf).join(r"Microsoft\Edge\Application\msedge.exe"), PathBuf::from(&local).join(r"Microsoft\Edge\User Data")),
        ("Chrome".into(), PathBuf::from(&pf).join(r"Google\Chrome\Application\chrome.exe"), PathBuf::from(&local).join(r"Google\Chrome\User Data")),
        ("Chrome".into(), PathBuf::from(&pf86).join(r"Google\Chrome\Application\chrome.exe"), PathBuf::from(&local).join(r"Google\Chrome\User Data")),
    ]
}

fn launch_window(url: &str) {
    // Open the web Studio UI as an Edge/Chrome APP window (--app: no address bar / tabs, title = page
    // <title>, taskbar icon = favicon, and NO "[访客]/Guest" tag).
    // IMPORTANT: use the browser's DEFAULT profile (no --user-data-dir) so we REUSE the already-running
    // / "Startup boost" warm Edge instance -> instant window, no multi-second wait cursor. A separate
    // --user-data-dir would force a cold browser launch every time and defeat hot start.
    // We only open a localhost app window; all app data stays in our own backend, so not touching a
    // dedicated profile is safe. Session/sign-in popups are suppressed by the flags below.
    for (_brand, exe, _default_data) in candidate_browsers() {
        if !exe.is_file() { continue; }
        let mut cmd = Command::new(&exe);
        cmd.arg(format!("--app={url}"))
           .arg("--window-size=1520,980")
           .arg("--window-position=80,60")
           .arg("--no-first-run")
           .arg("--no-default-browser-check")
           .arg("--disable-background-mode")
           .arg("--disable-session-crashed-bubble")
           .arg("--hide-crash-restore-bubble")
           .arg("--disable-features=Translate,MediaRouter,CalculateNativeWinOcclusion");
        cmd.stdout(Stdio::null()).stderr(Stdio::null());
        if cmd.spawn().is_ok() { return; }
    }
    let _ = Command::new("cmd").args(["/c", "start", "", url]).stdout(Stdio::null()).stderr(Stdio::null()).spawn();
}

async fn existing_instance(port: u16, profile: &str) -> Option<String> {
    let client = reqwest_like(port).await?;
    if client["ok"].as_bool().unwrap_or(false) && client["lan_only"].as_bool().unwrap_or(false) &&
       (profile.is_empty() || client.get("profile").and_then(|v| v.as_str()) == Some(profile)) {
        Some(format!("http://127.0.0.1:{port}/"))
    } else { None }
}

async fn reqwest_like(port: u16) -> Option<serde_json::Value> {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let mut stream = tokio::time::timeout(std::time::Duration::from_millis(80), tokio::net::TcpStream::connect(("127.0.0.1", port))).await.ok()?.ok()?;
    let _ = stream.write_all(b"GET /api/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n").await;
    let mut buf = Vec::new();
    let _ = tokio::time::timeout(std::time::Duration::from_millis(120), stream.read_to_end(&mut buf)).await;
    let text = String::from_utf8_lossy(&buf);
    let body = text.split("\r\n\r\n").nth(1)?;
    serde_json::from_str(body.trim()).ok()
}

struct Args {
    host: String,
    port: u16,
    no_browser: bool,
    no_window: bool,
    no_tray: bool,
    exit_on_close: bool,
    native_ui: bool,
}

#[cfg(windows)]
fn focus_window_for_pid(target_pid: u32) {
    use std::sync::atomic::{AtomicUsize, Ordering as O};
    static FOUND: AtomicUsize = AtomicUsize::new(0);
    extern "system" fn cb(hwnd: winapi::shared::windef::HWND, _lparam: winapi::shared::minwindef::LPARAM) -> winapi::shared::minwindef::BOOL {
        unsafe {
            let mut pid: u32 = 0;
            winapi::um::winuser::GetWindowThreadProcessId(hwnd, &mut pid);
            let mut cls = [0u16; 64];
            winapi::um::winuser::GetClassNameW(hwnd, cls.as_mut_ptr(), 64);
            let s = String::from_utf16_lossy(&cls[..cls.iter().position(|c| *c == 0).unwrap_or(cls.len())]);
            if s == "BambuDeckNativeWindow" {
                FOUND.store(hwnd as usize, O::SeqCst);
                return 0;
            }
        }
        1
    }
    unsafe {
        FOUND.store(0, O::SeqCst);
        winapi::um::winuser::EnumWindows(Some(cb), 0);
        let h = FOUND.load(O::SeqCst);
        if h != 0 {
            let hwnd = h as winapi::shared::windef::HWND;
            winapi::um::winuser::PostMessageW(hwnd, winapi::um::winuser::WM_USER + 1, 0, 0);
            winapi::um::winuser::ShowWindow(hwnd, winapi::um::winuser::SW_SHOW);
            winapi::um::winuser::SetForegroundWindow(hwnd);
        }
    }
}

#[cfg(windows)]
fn focus_existing_browser_window() -> bool {
    // Find the already-open monitor window (Edge/Chrome --app window) and bring it to front.
    // Window class for Chromium top-level windows is Chrome_WidgetWin_1; the page title always
    // contains "Bambu Deck" (default title or the dynamic "... — Bambu Deck" title).
    use std::sync::atomic::{AtomicUsize, Ordering as O};
    static FOUND: AtomicUsize = AtomicUsize::new(0);
    extern "system" fn cb(hwnd: winapi::shared::windef::HWND, _lparam: winapi::shared::minwindef::LPARAM) -> winapi::shared::minwindef::BOOL {
        unsafe {
            if winapi::um::winuser::IsWindowVisible(hwnd) == 0 { return 1; }
            let mut cls = [0u16; 64];
            let n = winapi::um::winuser::GetClassNameW(hwnd, cls.as_mut_ptr(), 64);
            let cname = String::from_utf16_lossy(&cls[..(n.max(0) as usize)]);
            if cname != "Chrome_WidgetWin_1" { return 1; }
            let mut tbuf = [0u16; 256];
            let tn = winapi::um::winuser::GetWindowTextW(hwnd, tbuf.as_mut_ptr(), 256);
            let title = String::from_utf16_lossy(&tbuf[..(tn.max(0) as usize)]);
            if title.contains("Bambu Deck") {
                FOUND.store(hwnd as usize, O::SeqCst);
                return 0;
            }
        }
        1
    }
    let h = unsafe {
        FOUND.store(0, O::SeqCst);
        winapi::um::winuser::EnumWindows(Some(cb), 0);
        FOUND.load(O::SeqCst)
    };
    if h == 0 { return false; }
    unsafe {
        let hwnd = h as winapi::shared::windef::HWND;
        if winapi::um::winuser::IsIconic(hwnd) != 0 {
            winapi::um::winuser::ShowWindow(hwnd, winapi::um::winuser::SW_RESTORE);
        } else {
            winapi::um::winuser::ShowWindow(hwnd, winapi::um::winuser::SW_SHOW);
        }
        winapi::um::winuser::SetForegroundWindow(hwnd);
    }
    true
}

#[cfg(windows)]
fn open_or_focus_window(url: &str) {
    // Tray click: focus the existing monitor window if there is one; only launch when none exists.
    // Single-flight guard: a double-click emits several tray events in a row — they must not spawn
    // multiple windows while the first one is still starting.
    if focus_existing_browser_window() { return; }
    static OPENING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
    if OPENING.swap(true, Ordering::SeqCst) { return; }
    let u = url.to_string();
    std::thread::spawn(move || {
        launch_window(&u);
        for _ in 0..40 {
            std::thread::sleep(std::time::Duration::from_millis(200));
            if focus_existing_browser_window() { break; }
        }
        OPENING.store(false, Ordering::SeqCst);
    });
}

#[cfg(not(windows))]
fn open_or_focus_window(url: &str) { launch_window(url); }

fn parse_args() -> Args {
    let mut a = Args {
        host: std::env::var("BAMBU_HOST").unwrap_or_else(|_| "127.0.0.1".into()),
        port: std::env::var("BAMBU_PORT").ok().and_then(|v| v.parse().ok()).unwrap_or(8770),
        no_browser: false, no_window: false, no_tray: false, exit_on_close: false,
        // Default: Rust backend + system Edge/Chrome guest window (the fast "instant-open" Studio web UI).
        // Opt into the native Win32 window with --native-ui (or BAMBU_NATIVE_UI=1).
        native_ui: std::env::var("BAMBU_NATIVE_UI").map(|v| v == "1").unwrap_or(false),
    };
    let args: Vec<String> = std::env::args().skip(1).collect();
    let mut i = 0;
    while i < args.len() {
        match args[i].as_str() {
            "--host" => { if let Some(v) = args.get(i+1) { a.host = v.clone(); i += 1; } }
            "--port" => { if let Some(v) = args.get(i+1) { a.port = v.parse().unwrap_or(8770); i += 1; } }
            "--no-browser" => a.no_browser = true,
            "--no-window" => a.no_window = true,
            "--no-tray" => a.no_tray = true,
            "--exit-on-close" => a.exit_on_close = true,
            "--native-ui" => a.native_ui = true,
            "--web-ui" => a.native_ui = false,
            "--keep-tray" => {},
            "--isolated-browser" => std::env::set_var("BAMBU_ISOLATED_BROWSER", "1"),
            _ => {},
        }
        i += 1;
    }
    if a.exit_on_close { std::env::set_var("BAMBU_EXIT_WITH_WINDOW", "1"); }
    a
}

#[tokio::main]
async fn main() {
    #[cfg(windows)]
    unsafe {
        let mut msg: winapi::um::winuser::MSG = std::mem::zeroed();
        winapi::um::winuser::PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, winapi::um::winuser::PM_NOREMOVE);
    }
    if std::env::var("BAMBU_PROFILE").ok().map(|s| s.trim().is_empty()).unwrap_or(true) {
        std::env::set_var("BAMBU_PROFILE", DEFAULT_PROFILE);
    }
    let a = parse_args();
    let profile = std::env::var("BAMBU_PROFILE").unwrap_or_default();
    let _args_empty = std::env::args().skip(1).next().is_none();
    // Per-profile single-instance mutex for native UI so configured & clean stay independent,
    // and double-clicking again focuses the existing window instead of spawning another backend.
    #[cfg(windows)]
    let mut _mutex_guard: Option<usize> = None;
    if a.native_ui && !a.no_browser {
        #[cfg(windows)]
        unsafe {
            use std::iter::once;
            let mname: Vec<u16> = std::ffi::OsStr::new(&format!("Local\\BambuDeckNativeMutex_{}", profile)).encode_wide().chain(once(0)).collect();
            extern "system" { fn CreateMutexW(attr: *mut core::ffi::c_void, own: i32, name: *const u16) -> *mut core::ffi::c_void; fn GetLastError() -> u32; fn CloseHandle(h: *mut core::ffi::c_void) -> i32; }
            let h = CreateMutexW(std::ptr::null_mut(), 1, mname.as_ptr());
            if !h.is_null() {
                if GetLastError() == 183 {
                    let pf = config::data_dir().join("native_ui.pid");
                    if let Ok(s) = std::fs::read_to_string(&pf) {
                        if let Ok(pid) = s.trim().parse::<u32>() {
                            focus_window_for_pid(pid);
                        }
                    } else {
                        native_ui::show_existing_window();
                    }
                    CloseHandle(h);
                    return;
                }
                _mutex_guard = Some(h as usize);
            }
            let _ = std::fs::write(config::data_dir().join("native_ui.pid"), std::process::id().to_string());
        }
    }
    let state = AppState::new().await;
    let (shutdown_tx, shutdown_rx) = oneshot::channel::<()>();
    *state.shutdown_tx.lock().await = Some(shutdown_tx);

    let listener = match tokio::net::TcpListener::bind((a.host.as_str(), a.port)).await {
        Ok(l) => l,
        Err(_) => {
            // Port busy. Most likely our own instance is already running for this profile:
            // focus its window and exit (single quick probe instead of scanning 20 ports serially).
            if cfg!(windows) && !a.no_browser {
                if let Some(existing) = existing_instance(a.port, &profile).await {
                    if a.native_ui { native_ui::show_existing_window(); } else { launch_window(&existing); }
                    return;
                }
            }
            let mut bound = None;
            for p in a.port+1..a.port+12 {
                if let Ok(l) = tokio::net::TcpListener::bind((a.host.as_str(), p)).await { bound = Some(l); break; }
            }
            match bound { Some(l) => l, None => { eprintln!("端口 {} 已被占用", a.port); return; } }
        }
    };
    let port = listener.local_addr().map(|p| p.port()).unwrap_or(a.port);
    let display = if a.host == "0.0.0.0" || a.host == "::" { "127.0.0.1" } else { a.host.as_str() };
    let url = format!("http://{display}:{port}/");
    crate::state::log(&format!("Bambu Deck {} (Rust) · {url} · profile={}", state::VERSION, profile));

    if a.native_ui {
        let cfg = state.config.lock().await.printers.first().cloned().unwrap_or_else(|| config::PrinterConfig {
            name: "Bambu Deck".into(), ip: "".into(), serial: "".into(), access_code: "".into(), model: "".into(),
        });
        let tray_exit = Arc::new(std::sync::atomic::AtomicBool::new(false));
        let icon = write_icon();
        if cfg!(windows) && !a.no_tray {
            let st = state.clone();
            let te = tray_exit.clone();
            let on_open = Arc::new(move || { native_ui::show_existing_window(); });
            let on_exit = Arc::new(move || {
                te.store(true, Ordering::SeqCst);
                let st = st.clone();
                tokio::spawn(async move { let _ = st.shutdown_tx.lock().await.take().and_then(|tx| tx.send(()).ok()); });
            });
            let _ = tray::start_tray(icon.to_str().unwrap_or(""), on_open, on_exit);
        }
        crate::state::log("启动 Rust 原生界面（Win32 + OpenH264，不启动 Edge）");
        let router = http::router(state.clone());
        tokio::spawn(async move { axum::serve(listener, router).await.ok(); });
        if !a.no_browser {
            let (ui_tx, ui_rx) = tokio::sync::oneshot::channel::<()>();
            let st_ui = state.clone();
            let te_ui = tray_exit.clone();
            let rt_handle = tokio::runtime::Handle::current();
            let a_exit = a.exit_on_close;
            std::thread::Builder::new().name("native-ui".into()).spawn(move || {
                native_ui::run_native_ui(cfg, st_ui, rt_handle, te_ui, a_exit);
                let _ = ui_tx.send(());
            }).ok();
            let _ = ui_rx.await;
            tray_exit.store(true, Ordering::SeqCst);
            let _ = state.shutdown_tx.lock().await.take().and_then(|tx| tx.send(()).ok());
            for ps in state.printers.read().await.values() { let _ = ps.rtsp.lock().await.take(); }
            tokio::time::sleep(std::time::Duration::from_millis(150)).await;
            return;
        } else {
            // Headless + tray mode
            while !tray_exit.load(Ordering::SeqCst) {
                tokio::time::sleep(std::time::Duration::from_millis(300)).await;
                if let Ok(mut s) = state.window_beat.try_lock() { let _ = &mut s; }
            }
        }
        return;
    }

    if !a.no_browser {
        let u = url.clone();
        tokio::spawn(async move { launch_window(&u); });
    }
    let icon = write_icon();
    if cfg!(windows) && !a.no_tray {
        let st = state.clone(); let u = url.clone();
        let on_open = Arc::new(move || { let u = u.clone(); std::thread::spawn(move || open_or_focus_window(&u)); });
        let on_exit = Arc::new(move || { let st = st.clone(); tokio::spawn(async move { let _ = st.shutdown_tx.lock().await.take().and_then(|tx| tx.send(()).ok()); }); });
        let _ = tray::start_tray(icon.to_str().unwrap_or(""), on_open, on_exit);
    }

    if a.exit_on_close {
        let st = state.clone();
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(std::time::Duration::from_millis(250)).await;
                let beat = *st.window_beat.lock().await;
                if beat <= 0.0 { if st.started.elapsed().as_secs() > 12 { return; } continue; }
                let close = *st.window_closing.lock().await;
                if let Some(at) = close { if now_sec() - at >= 0.55 {
                    let _ = st.shutdown_tx.lock().await.take().and_then(|tx| tx.send(()).ok());
                    return;
                }} else if now_sec() - beat > 6.0 {
                    let _ = st.shutdown_tx.lock().await.take().and_then(|tx| tx.send(()).ok());
                    return;
                }
            }
        });
    }

    let router = http::router(state.clone());
    axum::serve(listener, router).with_graceful_shutdown(async move { let _ = shutdown_rx.await; }).await.ok();
    for ps in state.printers.read().await.values() { let _ = ps.rtsp.lock().await.take(); }
}
