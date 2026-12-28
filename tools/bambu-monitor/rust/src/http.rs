use crate::config::{normalize_serial, valid_ipv4, PrinterConfig, save_config};
use crate::rtsp::{encode_frame, RtspSession};
use std::sync::atomic::{AtomicBool, Ordering};
use crate::state::{AppState, PrinterState};
use axum::body::{Body, Bytes};
use axum::extract::{Query, State};
use axum::http::{header, HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{delete, get, post};
use axum::{Json, Router};
use futures_util::stream::unfold;
use include_dir::{include_dir, Dir};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::sync::Arc;
use std::time::Duration;

static WEB: Dir<'_> = include_dir!("$CARGO_MANIFEST_DIR/web");
const CSP: &str = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; font-src 'self'; media-src 'self' blob:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'";

fn json_resp(code: StatusCode, obj: Value) -> Response {
    let mut resp = (code, Json(obj)).into_response();
    let h = resp.headers_mut();
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    h.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    h.insert(header::REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    h.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("SAMEORIGIN"));
    resp
}
fn err(code: StatusCode, msg: impl Into<String>) -> Response { json_resp(code, json!({"error": msg.into()})) }

fn check_csrf(headers: &HeaderMap) -> Result<(), Response> {
    if let Some(site) = headers.get("sec-fetch-site") {
        if site == "cross-site" { return Err(err(StatusCode::FORBIDDEN, "跨站请求已拒绝")); }
    }
    if let Some(origin) = headers.get(header::ORIGIN).and_then(|v| v.to_str().ok()) {
        let host = headers.get(header::HOST).and_then(|v| v.to_str().ok()).unwrap_or("");
        let netloc = origin.split("://").nth(1).unwrap_or("").trim_end_matches('/');
        if !netloc.is_empty() && netloc != host { return Err(err(StatusCode::FORBIDDEN, "跨站请求已拒绝")); }
    }
    Ok(())
}

fn mime(ext: &str) -> &'static str {
    match ext {
        "html" => "text/html; charset=utf-8", "css" => "text/css; charset=utf-8",
        "js" => "text/javascript; charset=utf-8", "svg" => "image/svg+xml",
        "png" => "image/png", "jpg"|"jpeg" => "image/jpeg",
        "webmanifest" => "application/manifest+json; charset=utf-8",
        "json" => "application/json; charset=utf-8", "ico" => "image/x-icon",
        "woff2" => "font/woff2", _ => "application/octet-stream",
    }
}

fn static_file(rel: &str) -> Response {
    let rel = rel.trim_start_matches('/');
    if rel.contains('\\') || rel.starts_with('/') || rel.split('/').any(|s| s == "..") || rel.contains('\0') {
        return err(StatusCode::NOT_FOUND, "资源不存在");
    }
    let file = match WEB.get_file(rel) { Some(f) => f, None => return err(StatusCode::NOT_FOUND, "资源不存在") };
    let ext = rel.rsplit('.').next().unwrap_or("");
    let mut resp = (StatusCode::OK, file.contents()).into_response();
    let h = resp.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static(mime(ext)));
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-cache"));
    h.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    h.insert(header::REFERRER_POLICY, HeaderValue::from_static("no-referrer"));
    h.insert(header::X_FRAME_OPTIONS, HeaderValue::from_static("SAMEORIGIN"));
    if ext == "html" { h.insert(header::CONTENT_SECURITY_POLICY, HeaderValue::from_static(CSP)); }
    resp
}

pub fn router(state: Arc<AppState>) -> Router {
    Router::new()
        .route("/", get(|| async { static_file("index.html") }))
        .route("/index.html", get(|| async { static_file("index.html") }))
        .route("/modern", get(|| async { static_file("index.html") }))
        .route("/modern/", get(|| async { static_file("index.html") }))
        .route("/modern/index.html", get(|| async { static_file("index.html") }))
        .route("/tutorial", get(|| async { static_file("tutorial.html") }))
        .route("/tutorial.html", get(|| async { static_file("tutorial.html") }))
        .route("/docs", get(|| async { static_file("tutorial.html") }))
        .route("/api/docs", get(|| async { static_file("api-docs.html") }))
        .route("/api/docs/", get(|| async { static_file("api-docs.html") }))
        .route("/api/health", get(health))
        .route("/api/state", get(api_state))
        .route("/api/printers", get(list_printers).post(add_printer).delete(delete_printer))
        .route("/api/features", get(get_features).post(post_features))
        .route("/api/discover", get(discover))
        .route("/api/refresh", post(refresh))
        .route("/api/control", post(control))
        .route("/api/camera/native", get(camera_native))
        .route("/api/camera/stop", post(camera_stop))
        .route("/api/window-heartbeat", post(window_heartbeat))
        .route("/api/window-close", post(window_close))
        .route("/api/client-error", post(client_error))
        .fallback(get(fallback_static))
        .with_state(state)
}

async fn health(State(st): State<Arc<AppState>>) -> Response {
    json_resp(StatusCode::OK, json!({"ok":true,"version":crate::state::VERSION,"lan_only":true,"profile":st.profile}))
}
async fn api_state(State(st): State<Arc<AppState>>) -> Response { json_resp(StatusCode::OK, st.state_json().await) }
async fn list_printers(State(st): State<Arc<AppState>>) -> Response {
    let out: Vec<Value> = st.config.lock().await.printers.iter().map(|p| json!({"serial":p.serial,"name":p.name,"ip":p.ip,"model":p.model,"demo":false})).collect();
    json_resp(StatusCode::OK, json!({"printers":out}))
}
async fn get_features(State(st): State<Arc<AppState>>) -> Response { json_resp(StatusCode::OK, json!({"features":st.config.lock().await.features})) }
async fn post_features(State(st): State<Arc<AppState>>, headers: HeaderMap, Json(body): Json<Value>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    let mut cfg = st.config.lock().await;
    if let Some(v) = body.get("camera").and_then(|x| x.as_bool()) { cfg.features.camera = v; }
    if let Some(v) = body.get("control").and_then(|x| x.as_bool()) { cfg.features.control = v; }
    let features = cfg.features.clone();
    let _ = save_config(&cfg);
    json_resp(StatusCode::OK, json!({"features":features}))
}
async fn add_printer(State(st): State<Arc<AppState>>, headers: HeaderMap, Json(body): Json<Value>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    let ip = body.get("ip").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    if !valid_ipv4(&ip) { return err(StatusCode::BAD_REQUEST, "IP 地址格式不正确（示例：192.168.31.170）"); }
    let serial = match body.get("serial").and_then(|v| v.as_str()).map(normalize_serial) {
        Some(Ok(s)) => s, _ => return err(StatusCode::BAD_REQUEST, "序列号不正确（8–32 位字母/数字，可在扫描结果或打印机设置中查看）"),
    };
    let mut cfg = st.config.lock().await;
    let existing_code = cfg.printers.iter().find(|p| p.serial == serial).map(|p| p.access_code.clone());
    let code = body.get("access_code").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    let code = if code.is_empty() { existing_code.clone().unwrap_or_default() } else { code };
    if code.len() < 4 || code.len() > 64 || code.chars().any(|c| c.is_whitespace()) {
        return err(StatusCode::BAD_REQUEST, "访问码不正确（打印机屏幕：设置 → 仅局域网 → 访问码）");
    }
    let name = body.get("name").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
    let name = if name.is_empty() { format!("拓竹 {}", &serial[serial.len().saturating_sub(4)..]) } else { name.chars().take(48).collect() };
    let model: String = body.get("model").and_then(|v| v.as_str()).unwrap_or("").trim().chars().take(32).collect();
    let pc = PrinterConfig { name, ip, serial: serial.clone(), access_code: code, model };
    if let Some(p) = cfg.printers.iter_mut().find(|p| p.serial == serial) { *p = pc.clone(); } else { cfg.printers.push(pc.clone()); }
    let _ = save_config(&cfg);
    drop(cfg);
    let handle = st.add_printer(pc).await;
    json_resp(StatusCode::CREATED, json!({"printer":handle.snapshot().await}))
}
async fn delete_printer(State(st): State<Arc<AppState>>, headers: HeaderMap, Query(q): Query<HashMap<String,String>>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    let serial = q.get("serial").cloned().unwrap_or_default();
    if !st.remove_printer(&serial).await { return err(StatusCode::NOT_FOUND, "打印机不存在"); }
    json_resp(StatusCode::OK, json!({"ok":true}))
}
async fn discover(Query(q): Query<HashMap<String,String>>) -> Response {
    let timeout = q.get("timeout").and_then(|v| v.parse::<f32>().ok()).unwrap_or(3.5).clamp(1.0, 6.0);
    let devices = tokio::task::spawn_blocking(move || ssdp_discover(timeout)).await.unwrap_or_default();
    json_resp(StatusCode::OK, json!({"devices": devices}))
}

fn ssdp_discover(timeout: f32) -> Vec<Value> {
    use std::net::UdpSocket;
    use std::time::{Duration, Instant};
    const MSG: &[u8] = b"M-SEARCH * HTTP/1.1\r\nHOST:239.255.255.250:2021\r\nMAN:\"ssdp:discover\"\r\nMX:2\r\nST:urn:bambulab-com:device:3dprinter:1\r\nUSER-AGENT: BambuDeckRust\r\n\r\n";
    let sock = match UdpSocket::bind("0.0.0.0:0") { Ok(s) => s, Err(_) => return Vec::new() };
    let _ = sock.set_read_timeout(Some(Duration::from_millis(220)));
    let _ = sock.set_multicast_ttl_v4(2);
    let start = Instant::now();
    let mut last_send: Option<Instant> = None;
    let mut found: std::collections::BTreeMap<String, Value> = std::collections::BTreeMap::new();
    let mut buf = [0u8; 4096];
    while start.elapsed().as_secs_f32() < timeout {
        if last_send.map(|t| t.elapsed().as_secs_f32() >= 1.2).unwrap_or(true) {
            let _ = sock.send_to(MSG, "239.255.255.250:2021");
            let _ = sock.send_to(MSG, "239.255.255.250:1990");
            last_send = Some(Instant::now());
        }
        if let Ok((n, addr)) = sock.recv_from(&mut buf) {
            let text = String::from_utf8_lossy(&buf[..n]);
            if let Some(dev) = parse_ssdp_response(&text, &addr.ip().to_string()) {
                let key = dev.get("serial").and_then(|v| v.as_str()).unwrap_or("").to_string();
                if !key.is_empty() { found.insert(key, dev); }
            }
        }
    }
    found.into_values().collect()
}

fn parse_ssdp_response(payload: &str, from_ip: &str) -> Option<Value> {
    let mut headers: HashMap<String, String> = HashMap::new();
    for line in payload.replace('\r', "").split('\n') {
        if let Some((k, v)) = line.split_once(':') { headers.insert(k.trim().to_ascii_lowercase(), v.trim().to_string()); }
    }
    let st = headers.get("st").map(|s| s.to_ascii_lowercase()).unwrap_or_default();
    let nt = headers.get("nt").map(|s| s.to_ascii_lowercase()).unwrap_or_default();
    let is_bambu = headers.contains_key("devmodel.bambu.com") || headers.contains_key("devname.bambu.com")
        || st == "urn:bambulab-com:device:3dprinter:1" || nt == "urn:bambulab-com:device:3dprinter:1";
    if !is_bambu || from_ip.is_empty() { return None; }
    let usn = headers.get("usn").cloned().unwrap_or_default();
    let serial_raw = usn.rsplit(':').next().unwrap_or("").to_string();
    let serial = crate::config::normalize_serial(&serial_raw).ok()?;
    let model = headers.get("devmodel.bambu.com").cloned().unwrap_or_default();
    let model_name = match model.trim().to_ascii_uppercase().as_str() {
        "C11" => "P1P", "C12" => "P1S", "C13" => "X1E", "N1" => "A1 mini", "N2S" => "A1",
        "N10" => "H3C", "P3C" => "P3C", "X2D" => "X2D", "O1D" => "H2D", _ => model.as_str(),
    }.to_string();
    let name = headers.get("devname.bambu.com").cloned().filter(|s| !s.is_empty())
        .unwrap_or_else(|| serial[serial.len().saturating_sub(6)..].to_string());
    Some(json!({"serial": serial, "ip": from_ip, "name": name, "model": model, "model_name": model_name}))
}
async fn refresh(State(st): State<Arc<AppState>>, headers: HeaderMap, Json(body): Json<Value>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    let serial = body.get("serial").and_then(|v| v.as_str()).unwrap_or("");
    if let Some(ps) = st.printers.read().await.get(serial) { let _ = ps.tx.send(crate::state::MqttCommand::Refresh).await; }
    else { return err(StatusCode::NOT_FOUND, "打印机不存在"); }
    json_resp(StatusCode::OK, json!({"ok":true}))
}
async fn control(State(st): State<Arc<AppState>>, headers: HeaderMap, Json(body): Json<Value>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    if !st.config.lock().await.features.control { return err(StatusCode::FORBIDDEN, "控制功能已在设置中停用"); }
    let serial = body.get("serial").and_then(|v| v.as_str()).unwrap_or("");
    let ps = match st.printers.read().await.get(serial) { Some(p) => p.clone(), None => return err(StatusCode::NOT_FOUND, "打印机不存在") };
    let action = body.get("action").and_then(|v| v.as_str()).unwrap_or("");
    match ps.control(action, &body).await { Ok(v) => json_resp(StatusCode::OK, v), Err(e) => err(StatusCode::BAD_REQUEST, e) }
}
async fn camera_stop(State(st): State<Arc<AppState>>, headers: HeaderMap, Json(body): Json<Value>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    let serial = body.get("serial").and_then(|v| v.as_str()).unwrap_or("");
    if let Some(ps) = st.printers.read().await.get(serial) {
        ps.stream_stop.store(true, Ordering::SeqCst);
        ps.stream_epoch.fetch_add(1, Ordering::SeqCst);
        *ps.native_busy.lock().await = false;
    }
    json_resp(StatusCode::OK, json!({"ok":true}))
}
async fn window_heartbeat(State(st): State<Arc<AppState>>, headers: HeaderMap) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    *st.window_beat.lock().await = crate::state::now_sec();
    *st.window_closing.lock().await = None;
    json_resp(StatusCode::OK, json!({"ok":true}))
}
async fn window_close(State(st): State<Arc<AppState>>, headers: HeaderMap) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    if *st.window_beat.lock().await > 0.0 { *st.window_closing.lock().await = Some(crate::state::now_sec()); }
    json_resp(StatusCode::OK, json!({"ok":true}))
}
async fn client_error(headers: HeaderMap, Json(body): Json<Value>) -> Response {
    if let Err(r) = check_csrf(&headers) { return r; }
    let msg = body.get("message").and_then(|v| v.as_str()).unwrap_or("").chars().take(300).collect::<String>();
    crate::state::log(&format!("[前端] {}", msg));
    json_resp(StatusCode::OK, json!({"ok":true}))
}
async fn fallback_static(State(_st): State<Arc<AppState>>, axum::extract::OriginalUri(uri): axum::extract::OriginalUri) -> Response {
    static_file(uri.path())
}

async fn camera_native(State(st): State<Arc<AppState>>, Query(q): Query<HashMap<String,String>>) -> Response {
    if !st.config.lock().await.features.camera { return err(StatusCode::CONFLICT, "相机功能已在设置中停用"); }
    let serial = q.get("serial").cloned().unwrap_or_default();
    let ps: Arc<PrinterState> = match st.printers.read().await.get(&serial) { Some(p) => p.clone(), None => return err(StatusCode::NOT_FOUND, "打印机不存在") };
    {
        let mut busy = ps.native_busy.lock().await;
        if *busy { return err(StatusCode::CONFLICT, "原始流预览正在使用；同一台打印机只允许一个原始画质查看页"); }
        *busy = true;
    }
    let url = ps.rtsp_url().await;
    if url.is_empty() { *ps.native_busy.lock().await = false; return err(StatusCode::CONFLICT, "未获取到 RTSPS 地址；请确认打印机已开启局域网实况"); }
    let parsed = parse_rtsp_url(&url).unwrap_or_else(|| (ps.cfg.ip.clone(), 322, "/streaming/live/1".into(), ps.cfg.access_code.clone()));
    let codec = { let c = ps.last_codec.lock().await.clone(); if c.is_empty() { "avc1.641029".into() } else { c } };
    // Background reader keeps the RTSPS socket drained at its own pace and always exposes ONLY the
    // latest encoded frame via a watch channel. The HTTP body sends the newest frame each poll, so a
    // slow decoder / flaky network drops stale frames instead of letting latency pile up (fixes stutter).
    ps.stream_stop.store(true, Ordering::SeqCst);
    let epoch = ps.stream_epoch.fetch_add(1, Ordering::SeqCst) + 1;
    let stop = ps.stream_stop.clone();
    stop.store(false, Ordering::SeqCst);
    // Bounded FIFO: normally delivers every frame in order (smooth 30fps). Only when the viewer is
    // slower than the camera (queue full) do we drop frames and require the next IDR to resync,
    // so WebCodecs never receives P frames with a missing reference (no mosaic / blocky corruption).
    let (tx, mut rx) = tokio::sync::mpsc::channel::<Vec<u8>>(3);
    let need_key = std::sync::Arc::new(AtomicBool::new(true));
    let ps2 = ps.clone();
    let (host, port, path, password) = parsed;
    let epoch2 = ps.stream_epoch.clone();
    let nk = need_key.clone();
    tokio::spawn(async move {
        let mut sess: Option<RtspSession> = None;
        loop {
            if stop.load(Ordering::SeqCst) || tx.is_closed() { break; }
            if sess.is_none() {
                match tokio::time::timeout(Duration::from_secs(8), RtspSession::connect(&host, port, &path, &password)).await {
                    Ok(Ok(s)) => {
                        let c = if s.codec.is_empty() { "avc1.641029".to_string() } else { s.codec.clone() };
                        *ps2.last_codec.lock().await = c;
                        sess = Some(s);
                    }
                    Ok(Err(e)) => { crate::state::log(&format!("原生相机流启动失败：{e}")); break; }
                    Err(_) => { crate::state::log("原生相机流启动超时"); break; }
                }
            }
            let keep = match sess.as_mut() {
                Some(s) => match tokio::time::timeout(Duration::from_secs(6), s.next_frame()).await {
                    Ok(Ok(Some(f))) => {
                        if nk.load(Ordering::SeqCst) && !f.keyframe {
                            // Waiting for an IDR after a backlog; drop delta frames.
                            true
                        } else {
                            match tx.try_send(encode_frame(&f)) {
                                Ok(()) => { nk.store(false, Ordering::SeqCst); true }
                                Err(_) => {
                                    // Consumer is behind: queued frames are contiguous, but after
                                    // them we must resync on the next IDR.
                                    nk.store(true, Ordering::SeqCst);
                                    true
                                }
                            }
                        }
                    }
                    Ok(Ok(None)) => false,
                    Ok(Err(e)) => { crate::state::log(&format!("相机流中断，重连：{e}")); sess = None; true }
                    Err(_) => { crate::state::log("相机流停滞，重连"); sess = None; true }
                },
                None => false,
            };
            if !keep { break; }
        }
        // Only the active epoch may clear native_busy (a camera switch or newer viewer may own it now).
        if epoch2.load(Ordering::SeqCst) == epoch {
            *ps2.native_busy.lock().await = false;
        }
    });
    let stream = unfold(rx, move |mut rx| async move {
        match rx.recv().await {
            Some(v) => Some((Ok::<Bytes, std::io::Error>(Bytes::from(v)), rx)),
            None => None,
        }
    });
    let mut resp = Response::new(Body::from_stream(stream));
    *resp.status_mut() = StatusCode::OK;
    let h = resp.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static("application/octet-stream"));
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store, no-cache, must-revalidate"));
    h.insert(header::PRAGMA, HeaderValue::from_static("no-cache"));
    h.insert(header::CONNECTION, HeaderValue::from_static("close"));
    h.insert("x-accel-buffering", HeaderValue::from_static("no"));
    h.insert("x-bambu-video-mode", HeaderValue::from_static("browser-webcodecs-annexb"));
    h.insert("x-bambu-video-codec", HeaderValue::from_str(&codec).unwrap_or(HeaderValue::from_static("avc1.641029")));
    h.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    resp
}

pub fn parse_rtsp_url(url: &str) -> Option<(String, u16, String, String)> {
    let rest = url.split("://").nth(1)?;
    let (auth_hostport, tail) = match rest.find('/') { Some(i) => (&rest[..i], &rest[i..]), None => (rest, "/streaming/live/1") };
    let (userinfo, hostport) = match auth_hostport.rfind('@') { Some(i) => (&auth_hostport[..i], &auth_hostport[i+1..]), None => ("", auth_hostport) };
    let pass = userinfo.split_once(':').map(|(_,p)| percent_encoding::percent_decode_str(p).decode_utf8_lossy().to_string()).unwrap_or_default();
    let (host, port) = match hostport.rsplit_once(':') { Some((h,p)) => (h.to_string(), p.parse::<u16>().unwrap_or(322)), None => (hostport.to_string(), 322) };
    Some((host, port, tail.to_string(), pass))
}
