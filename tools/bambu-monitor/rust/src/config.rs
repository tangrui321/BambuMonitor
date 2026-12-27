use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PrinterConfig {
    pub name: String,
    pub ip: String,
    pub serial: String,
    pub access_code: String,
    #[serde(default)]
    pub model: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Features {
    #[serde(default = "default_true")]
    pub camera: bool,
    #[serde(default = "default_true")]
    pub control: bool,
}
fn default_true() -> bool { true }
impl Default for Features { fn default() -> Self { Self { camera: true, control: true } } }

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Config {
    #[serde(default = "default_version")]
    pub version: u32,
    #[serde(default)]
    pub features: Features,
    #[serde(default)]
    pub printers: Vec<PrinterConfig>,
}
fn default_version() -> u32 { 3 }
impl Default for Config { fn default() -> Self { Self { version: 3, features: Features::default(), printers: Vec::new() } } }

#[cfg(feature = "configured")]
const EMBEDDED_CONFIG: Option<&str> = Some(include_str!("../../config.json"));
#[cfg(not(feature = "configured"))]
const EMBEDDED_CONFIG: Option<&str> = None;

pub fn data_dir() -> PathBuf {
    if let Ok(d) = std::env::var("BAMBU_DATA_DIR") { if !d.trim().is_empty() { return PathBuf::from(d); } }
    let profile = std::env::var("BAMBU_PROFILE").unwrap_or_default();
    let local = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| std::env::var("HOME").unwrap_or_else(|_| ".".into()));
    let root = PathBuf::from(local).join("BambuDeckMonitor");
    if profile.is_empty() { root } else { root.join(profile) }
}

pub fn config_path() -> PathBuf { data_dir().join("config.json") }

pub fn normalize_serial(raw: &str) -> Result<String, String> {
    let s = raw.trim().split("::").next().unwrap_or("");
    let s = if s.to_ascii_lowercase().starts_with("uuid:") { &s[5..] } else { s }.trim().to_ascii_uppercase();
    if s.len() < 8 || s.len() > 32 || !s.chars().all(|c| c.is_ascii_alphanumeric()) {
        return Err("序列号不正确（8–32 位字母/数字，可在扫描结果或打印机设置中查看）".into());
    }
    Ok(s)
}

pub fn valid_ipv4(ip: &str) -> bool {
    let parts: Vec<&str> = ip.trim().split('.').collect();
    parts.len() == 4 && parts.iter().all(|p| p.parse::<u8>().is_ok() && !p.is_empty())
}

pub fn load_config() -> Config {
    let p = config_path();
    let cfg = if let Ok(text) = std::fs::read_to_string(&p) {
        serde_json::from_str::<serde_json::Value>(&text).ok().map(|v| migrate(v)).unwrap_or_default()
    } else if let Some(embedded) = EMBEDDED_CONFIG {
        if !p.exists() {
            let _ = std::fs::create_dir_all(p.parent().unwrap_or(Path::new(".")));
            let _ = std::fs::write(&p, embedded);
        }
        serde_json::from_str::<serde_json::Value>(embedded).ok().map(|v| migrate(v)).unwrap_or_default()
    } else { Config::default() };
    cfg
}

fn migrate(mut v: serde_json::Value) -> Config {
    if v.get("version").and_then(|x| x.as_u64()).unwrap_or(0) < 3 || v.get("cloud").is_some() {
        let features = v.get("features").cloned().unwrap_or(serde_json::json!({}));
        let printers = v.get("printers").cloned().unwrap_or(serde_json::json!([]));
        let clean = serde_json::json!({"version":3,"features":features,"printers":printers});
        let c: Config = serde_json::from_value(clean).unwrap_or_default();
        let _ = save_config(&c);
        return c;
    }
    serde_json::from_value(v).unwrap_or_default()
}

pub fn save_config(cfg: &Config) -> Result<(), String> {
    let p = config_path();
    std::fs::create_dir_all(p.parent().unwrap_or(Path::new("."))).map_err(|e| e.to_string())?;
    let tmp = p.with_extension("json.tmp");
    let body = serde_json::to_vec_pretty(cfg).map_err(|e| e.to_string())?;
    std::fs::write(&tmp, body).map_err(|e| e.to_string())?;
    std::fs::rename(&tmp, &p).map_err(|e| e.to_string())?;
    #[cfg(unix)] { use std::os::unix::fs::PermissionsExt; let _ = std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o600)); }
    Ok(())
}
