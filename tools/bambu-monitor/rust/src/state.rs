use crate::config::{Config, PrinterConfig, save_config};
use crate::mqtt::{MqttClient, PUSHALL_PAYLOAD, GET_VERSION_PAYLOAD};
use crate::rtsp::{RtspFrame, RtspSession};
use crate::status::{merge_report, normalize};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU64};
use std::sync::Arc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use tokio::sync::{mpsc, Mutex, RwLock};

pub const VERSION: &str = "3.19.4";

#[derive(Debug, Clone)]
pub enum MqttCommand {
    Publish { topic: String, payload: String, qos: u8 },
    Refresh,
    Stop,
}

pub struct PrinterState {
    pub cfg: PrinterConfig,
    pub raw: Mutex<Value>,
    pub status: Mutex<Value>,
    pub service_state: Mutex<String>,
    pub connected: Mutex<bool>,
    pub message: Mutex<String>,
    pub last_report_at: Mutex<Option<f64>>,
    pub reports: Mutex<u64>,
    pub bytes: Mutex<u64>,
    pub seq: Mutex<u64>,
    pub receipts: Mutex<Vec<Value>>,
    pub rtsp: Arc<Mutex<Option<RtspSession>>>,
    pub native_busy: Mutex<bool>,
    pub stream_stop: Arc<AtomicBool>,
    pub stream_epoch: Arc<AtomicU64>,
    pub last_codec: Mutex<String>,
    pub switch_target: Mutex<Option<(i64, f64)>>,
    pub tx: mpsc::Sender<MqttCommand>,
}

impl PrinterState {
    pub fn new(cfg: PrinterConfig, tx: mpsc::Sender<MqttCommand>) -> Self {
        Self {
            status: Mutex::new(normalize(&json!({}), &cfg.serial, &cfg.ip, &cfg.name, &cfg.model)),
            cfg, raw: Mutex::new(json!({"print":{},"info":{}})),
            service_state: Mutex::new("connecting".into()), connected: Mutex::new(false),
            message: Mutex::new("正在连接打印机…".into()), last_report_at: Mutex::new(None),
            reports: Mutex::new(0), bytes: Mutex::new(0), seq: Mutex::new(0),
            receipts: Mutex::new(Vec::new()), rtsp: Arc::new(Mutex::new(None)),
            native_busy: Mutex::new(false), stream_stop: Arc::new(AtomicBool::new(false)), stream_epoch: Arc::new(AtomicU64::new(0)), last_codec: Mutex::new("avc1.641029".into()),
            switch_target: Mutex::new(None), tx,
        }
    }

    pub async fn rtsp_url(&self) -> String {
        let raw = self.status.lock().await.get("rtsp_url").and_then(|v| v.as_str()).unwrap_or("").trim().to_string();
        let code = percent_encoding::utf8_percent_encode(&self.cfg.access_code, percent_encoding::NON_ALPHANUMERIC).to_string();
        let ip = &self.cfg.ip;
        if raw.eq_ignore_ascii_case("disable") { return String::new(); }
        if !raw.is_empty() {
            let rest = raw.split("://").nth(1).unwrap_or("");
            let (hostport, tail) = match rest.find('/') { Some(i) => (&rest[..i], &rest[i..]), None => (rest, "/streaming/live/1") };
            let (scheme, port) = if raw.to_ascii_lowercase().starts_with("rtsps://") { ("rtsps", 322) } else { ("rtsp", 554) };
            let port = hostport.rsplit(':').next().and_then(|p| p.parse::<u16>().ok()).unwrap_or(port);
            let host = if ip.is_empty() { hostport.split(':').next().unwrap_or("") } else { ip.as_str() };
            if !host.is_empty() { return format!("{scheme}://bblp:{code}@{host}:{port}{tail}"); }
        }
        if !ip.is_empty() && !self.cfg.access_code.is_empty() {
            return format!("rtsps://bblp:{code}@{ip}:322/streaming/live/1");
        }
        String::new()
    }

    pub async fn snapshot(&self) -> Value {
        let status = self.status.lock().await.clone();
        let connected = *self.connected.lock().await;
        let service_state = self.service_state.lock().await.clone();
        let message = self.message.lock().await.clone();
        let last_report_at = *self.last_report_at.lock().await;
        let report_age = last_report_at.map(|t| now_sec() - t);
        let reports = *self.reports.lock().await;
        let bytes = *self.bytes.lock().await;
        let receipts: Vec<Value> = self.receipts.lock().await.iter().rev().take(8).cloned().collect();
        let serial = &self.cfg.serial;
        json!({
            "serial": serial,
            "name": self.cfg.name,
            "ip": self.cfg.ip,
            "model": self.cfg.model,
            "machine": status.get("machine").or_else(|| status.get("model")).cloned().unwrap_or(Value::Null),
            "demo": false, "lan_only": true, "source": "lan",
            "service_state": service_state,
            "connected": connected,
            "message": message,
            "report_age": report_age,
            "lan_reachable": if connected { Some(true) } else { None },
            "camera": {"state":"idle","message":"按需原生拉流","seq":0,"mode":"native","decoder":"WebCodecs","has_frame":false,
                       "content_type":"application/octet-stream","viewers":0,"frames":0,"width":0,"height":0,"fps":0.0,
                       "last_frame_at":Value::Null,"frame_age":Value::Null,"bytes":0},
            "live": {"enabled":false,"state":"idle","message":"极简版不含 FFmpeg","frames":0,"started_at":Value::Null,
                     "last_frame_age":Value::Null,"playlist_ready":false,"path":format!("/api/live/hls/{serial}/index.m3u8"),
                     "mode":"hls","video":"copy","container":"fmp4","fps":0,"bitrate_kbps":0},
            "push": {"enabled":false,"state":"idle","message":"极简版不含 FFmpeg","target":"","scheme":"","frames":0,
                     "started_at":Value::Null,"last_frame_age":Value::Null,"mode":""},
            "telemetry": {"reports":reports,"bytes":bytes,"last_bytes":0,"seq":0,"received_at":last_report_at,"age":report_age,
                          "fields":0,"sections":2},
            "receipts": receipts,
            "urls": {"stream":format!("/api/camera/stream?serial={serial}"),"frame":format!("/api/camera/frame?serial={serial}"),
                     "hls":format!("/api/live/hls/{serial}/index.m3u8"),"hls_local":format!("http://{}:8770/api/live/hls/{serial}/index.m3u8", self.cfg.ip)},
            "status": status
        })
    }

    pub async fn next_seq(&self) -> String {
        let mut n = self.seq.lock().await; *n += 1; n.to_string()
    }

    pub async fn add_receipt(&self, seq: &str, action: &str, summary: &str) {
        let item = json!({"sequence_id":seq,"action":action,"summary":summary,"state":"sent","result":Value::Null,
                          "reason":Value::Null,"sent_at":now_sec(),"acked_at":Value::Null});
        let mut list = self.receipts.lock().await;
        list.push(item);
        let n = list.len();
        if n > 24 { list.drain(..n-24); }
    }

    pub async fn control(&self, action: &str, params: &Value) -> Result<Value, String> {
        let status = self.status.lock().await.clone();
        let caps = status.get("capabilities").cloned().unwrap_or(json!({}));
        let seq = self.next_seq().await;
        let (topic, payload, qos, summary): (String, String, u8, String) = match action {
            "camera_switch" | "switch_camera" | "liveview_camera" => {
                if !caps.get("liveview_switch").and_then(|v| v.as_bool()).unwrap_or(false) {
                    return Err("当前机型不支持切换实况摄像头".into());
                }
                let raw = params.get("camera_id").or_else(|| params.get("camera")).or_else(|| params.get("camera_key"))
                    .and_then(|v| v.as_i64()).or_else(|| {
                        params.get("camera_id").or_else(|| params.get("camera")).or_else(|| params.get("camera_key"))
                        .and_then(|v| v.as_str()).and_then(|s| match s {
                            "chamber"|"main"|"内置"|"舱内"|"舱内摄像头"|"4" => Some(4),
                            "birdseye"|"top"|"topdown"|"top-down"|"overview"|"俯视"|"俯视摄像头"|"5" => Some(5),
                            _ => None
                        })
                    });
                let id = raw.ok_or_else(|| "缺少 camera_id".to_string())?;
                let current = status.get("cameras").and_then(|c| c.get("current")).and_then(|v| v.as_i64());
                if current == Some(id) { return Err("已经是该摄像头".into()); }
                let payload = json!({"camera":{"sequence_id":seq,"command":"change_liveview_cam_idx","camera_id":id,"peer_name":"studio","version":1}}).to_string();
                // Stop the background camera reader and invalidate its epoch so it cannot
                // clear native_busy for a newer viewer; the browser will reconnect on the new cam.
                self.stream_stop.store(true, std::sync::atomic::Ordering::SeqCst);
                self.stream_epoch.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                *self.native_busy.lock().await = false;
                let _ = self.rtsp.lock().await.take();
                *self.switch_target.lock().await = Some((id, now_sec() + 7.0));
                (format!("device/{}/request", self.cfg.serial), payload, 1, format!("实况摄像头切换为 {}", if id==4 {"舱内摄像头"} else {"俯视摄像头"}))
            }
            "pause" | "resume" | "stop" => {
                let cmd = match action { "pause"=>"pause", "resume"=>"resume", _=>"stop" };
                let payload = json!({"print":{"sequence_id":seq,"command":cmd}}).to_string();
                (format!("device/{}/request", self.cfg.serial), payload, 0, format!("打印控制：{cmd}"))
            }
            "speed" => {
                let level = params.get("level").and_then(|v| v.as_i64()).unwrap_or(2);
                if !(1..=4).contains(&level) { return Err("速度档位应为 1–4".into()); }
                let payload = json!({"print":{"sequence_id":seq,"command":"print_speed","param":level.to_string()}}).to_string();
                (format!("device/{}/request", self.cfg.serial), payload, 0, format!("打印速度设为 {level} 档"))
            }
            "light" => {
                let on = params.get("on").and_then(|v| v.as_bool()).unwrap_or(false);
                let payload = json!({"system":{"sequence_id":seq,"command":"ledctrl","led_node":"chamber_light","led_mode":if on {"on"} else {"off"},"led_on_time":500,"led_off_time":500,"loop_times":1,"interval_time":1000}}).to_string();
                (format!("device/{}/request", self.cfg.serial), payload, 0, format!("舱内灯 {}", if on {"开"} else {"关"}))
            }
            "refresh" => {
                let _ = self.tx.send(MqttCommand::Refresh).await;
                return Ok(json!({"ok":true}));
            }
            _ => return Err(format!("不支持的操作：{action}")),
        };
        self.add_receipt(&seq, action, &summary).await;
        let _ = self.tx.send(MqttCommand::Publish { topic, payload, qos }).await;
        Ok(json!({"ok":true,"sequence_id":seq,"action":action,"summary":summary,"count":1,"receipt_status":"sent"}))
    }
}

pub struct AppState {
    pub config: Mutex<Config>,
    pub printers: RwLock<HashMap<String, Arc<PrinterState>>>,
    pub profile: String,
    pub started: Instant,
    pub exit_on_close: bool,
    pub window_beat: Mutex<f64>,
    pub window_closing: Mutex<Option<f64>>,
    pub shutdown_tx: Mutex<Option<tokio::sync::oneshot::Sender<()>>>,
}

impl AppState {
    pub async fn new() -> Arc<Self> {
        let profile = std::env::var("BAMBU_PROFILE").unwrap_or_default();
        let config = crate::config::load_config();
        let printers = RwLock::new(HashMap::new());
        let shutdown_tx = Mutex::new(None);
        let state = Arc::new(Self {
            printers, profile, started: Instant::now(),
            exit_on_close: std::env::var("BAMBU_EXIT_WITH_WINDOW").as_deref() == Ok("1"),
            config: Mutex::new(config.clone()),
            window_beat: Mutex::new(0.0), window_closing: Mutex::new(None), shutdown_tx,
        });
        for cfg in config.printers { state.add_printer(cfg).await; }
        state
    }

    pub async fn add_printer(self: &Arc<Self>, cfg: PrinterConfig) -> Arc<PrinterState> {
        if let Some(existing) = self.printers.read().await.get(&cfg.serial) { return existing.clone(); }
        let (tx, mut rx) = mpsc::channel::<MqttCommand>(32);
        let ps = Arc::new(PrinterState::new(cfg.clone(), tx));
        self.printers.write().await.insert(cfg.serial.clone(), ps.clone());
        let ps2 = ps.clone(); let cfg2 = cfg.clone();
        tokio::spawn(async move {
            let mut delay = 2.0f64;
            loop {
                match MqttClient::connect(&cfg2.ip, &cfg2.serial, &cfg2.access_code).await {
                    Ok(mut client) => {
                        *ps2.service_state.lock().await = "connected".into();
                        *ps2.connected.lock().await = true;
                        *ps2.message.lock().await = "局域网直连".into();
                        delay = 2.0;
                        if let Err(e) = client.subscribe_report(&cfg2.serial).await { log(&format!("[{}] 订阅失败: {}", cfg2.name, e)); }
                        tokio::time::sleep(Duration::from_millis(150)).await;
                        let _ = client.publish("device/{}/request".replace("{}", &cfg2.serial).as_str(), PUSHALL_PAYLOAD, 0).await;
                        let _ = client.publish("device/{}/request".replace("{}", &cfg2.serial).as_str(), GET_VERSION_PAYLOAD, 0).await;
                        let mut last_ping = Instant::now();
                        let mut last_pushall = Instant::now();
                        loop {
                            match client.recv_report(Duration::from_millis(500)).await {
                                Ok(Some(v)) => {
                                    let mut raw = ps2.raw.lock().await;
                                    merge_report(&mut raw, &v);
                                    let norm = normalize(&raw, &cfg2.serial, &cfg2.ip, &cfg2.name, &cfg2.model);
                                    drop(raw);
                                    let target_opt = *ps2.switch_target.lock().await;
                                    if let Some(target) = target_opt {
                                        if norm.get("cameras").and_then(|c| c.get("current")).and_then(|x| x.as_i64()) == Some(target.0) {
                                            *ps2.switch_target.lock().await = None;
                                            *ps2.native_busy.lock().await = false;
                                            let _ = ps2.rtsp.lock().await.take();
                                        } else if now_sec() > target.1 { *ps2.switch_target.lock().await = None; }
                                    }
                                    *ps2.status.lock().await = norm;
                                    *ps2.connected.lock().await = true;
                                    *ps2.service_state.lock().await = "connected".into();
                                    *ps2.last_report_at.lock().await = Some(now_sec());
                                    *ps2.reports.lock().await += 1;
                                }
                                Ok(None) => {}
                                Err(e) => { log(&format!("[{}] MQTT 断开: {}", cfg2.name, e)); break; }
                            }
                            loop {
                                match rx.try_recv() {
                                    Ok(MqttCommand::Publish{topic,payload,qos}) => { let _ = client.publish(&topic,&payload,qos).await; }
                                    Ok(MqttCommand::Refresh) => { let _ = client.publish(&format!("device/{}/request",cfg2.serial), PUSHALL_PAYLOAD, 0).await; }
                                    Ok(MqttCommand::Stop) | Err(tokio::sync::mpsc::error::TryRecvError::Disconnected) => { let _ = client.disconnect().await; return; }
                                    Err(tokio::sync::mpsc::error::TryRecvError::Empty) => break,
                                }
                            }
                            if last_ping.elapsed() >= Duration::from_secs(30) { let _ = client.ping().await; last_ping = Instant::now(); }
                            if last_pushall.elapsed() >= Duration::from_secs(300) { let _ = client.publish(&format!("device/{}/request",cfg2.serial), PUSHALL_PAYLOAD, 0).await; last_pushall = Instant::now(); }
                        }
                        let _ = client.disconnect().await;
                        *ps2.connected.lock().await = false;
                        *ps2.service_state.lock().await = "network_error".into();
                        *ps2.message.lock().await = "连接中断，正在重连…".into();
                    }
                    Err(e) => {
                        *ps2.connected.lock().await = false;
                        let auth = e.contains("访问码") || e.contains("auth");
                        *ps2.service_state.lock().await = if auth { "auth_error" } else { "network_error" }.into();
                        *ps2.message.lock().await = e.clone();
                        log(&format!("[{}] MQTT: {}", cfg2.name, e));
                        delay = if auth { 15.0 } else { (delay * 1.6).min(20.0) };
                    }
                }
                tokio::time::sleep(Duration::from_secs_f64(delay)).await;
            }
        });
        ps
    }

    pub async fn remove_printer(&self, serial: &str) -> bool {
        let removed = self.printers.write().await.remove(serial);
        let had = removed.is_some();
        if let Some(ps) = removed { let _ = ps.tx.send(MqttCommand::Stop).await; let _ = ps.rtsp.lock().await.take(); }
        let mut cfg = self.config.lock().await;
        cfg.printers.retain(|p| p.serial != serial);
        let _ = save_config(&cfg);
        had
    }

    pub async fn state_json(&self) -> Value {
        let mut list = Vec::new();
        for ps in self.printers.read().await.values() { list.push(ps.snapshot().await); }
        let cfg = self.config.lock().await;
        json!({
            "app": {
                "name":"Bambu Deck","version":VERSION,"demo":false,"server_time":now_sec(),"lan_only":true,"cloud":false,
                "features": cfg.features,
                "media": {"ffmpeg":false,"libx264":false,"native_video":true}
            },
            "printers": list
        })
    }
}

pub fn now_sec() -> f64 { SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs_f64() }
pub fn log(msg: &str) {
    let line = format!("[{}] {}", chrono_local(), msg);
    eprintln!("{}", line);
    use std::io::Write;
    let path = std::env::var("BAMBU_LOG").ok().filter(|s| !s.trim().is_empty())
        .map(PathBuf::from).unwrap_or_else(|| crate::config::data_dir().join("bambu-monitor.log"));
    if let Some(parent) = path.parent() { let _ = std::fs::create_dir_all(parent); }
    if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(path) {
        let _ = writeln!(f, "{}", line);
    }
}
fn chrono_local() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    let secs = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs() as i64;
    let local = secs + 8 * 3600;
    let h = (local / 3600) % 24; let m = (local / 60) % 60; let s = local % 60;
    format!("{:02}:{:02}:{:02}", h, m, s)
}

pub fn encode_frame(f: &RtspFrame) -> Vec<u8> {
    let mut out = Vec::with_capacity(13 + f.data.len());
    out.extend_from_slice(&(f.data.len() as u32).to_be_bytes());
    out.push(if f.keyframe { 1 } else { 0 });
    out.extend_from_slice(&f.timestamp_us.to_be_bytes());
    out.extend_from_slice(&f.data);
    out
}
