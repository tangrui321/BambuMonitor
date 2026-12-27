use openh264::decoder::{Decoder, DecoderConfig};
use openh264::formats::YUVSource;
use openh264::{nal_units, OpenH264API};
use std::io::Read;

#[derive(Clone)]
pub struct FrameRgba {
    pub width: usize,
    pub height: usize,
    pub rgba: Vec<u8>,
}

pub fn ensure_dll() -> Result<std::path::PathBuf, String> {
    let local = std::env::var("LOCALAPPDATA").unwrap_or_else(|_| ".".into());
    let dir = std::path::PathBuf::from(local).join("BambuDeckMonitor").join("openh264");
    std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    crate::state::log(&format!("OpenH264 runtime directory: {}", dir.display()));
    let dll = dir.join("openh264-2.6.0-win64.dll");
    if dll.is_file() {
        if OpenH264API::from_blob_path(&dll).is_ok() { return Ok(dll); }
        let _ = std::fs::remove_file(&dll);
    }
    let bz2 = dir.join("openh264-2.6.0-win64.dll.bz2");
    let url = "https://ciscobinary.openh264.org/openh264-2.6.0-win64.dll.bz2";
    crate::state::log("首次使用正在从 Cisco 官方服务器下载开源 OpenH264 解码器（约 0.6MB）…");
    let status = std::process::Command::new("curl.exe")
        .args(["-L", "--fail", "--silent", "--show-error", "--max-time", "60", "-o"])
        .arg(&bz2).arg(url).status().map_err(|e| format!("curl 启动失败：{e}"))?;
    if !status.success() { return Err("下载 Cisco OpenH264 官方二进制失败（首次运行需联网）".into()); }
    let compressed = std::fs::read(&bz2).map_err(|e| e.to_string())?;
    let mut raw = Vec::new();
    bzip2::read::BzDecoder::new(compressed.as_slice()).read_to_end(&mut raw).map_err(|e| format!("bzip2 解压失败：{e}"))?;
    std::fs::write(&dll, &raw).map_err(|e| e.to_string())?;
    let _ = std::fs::remove_file(&bz2);
    OpenH264API::from_blob_path(&dll).map_err(|e| format!("OpenH264 校验失败：{e}"))?;
    Ok(dll)
}

pub fn new_decoder() -> Result<Decoder, String> {
    let dll = ensure_dll()?;
    let api = unsafe { OpenH264API::from_blob_path(&dll).map_err(|e| format!("OpenH264 加载失败：{e}"))? };
    let cfg = DecoderConfig::new();
    Decoder::with_api_config(api, cfg).map_err(|e| format!("OpenH264 解码器初始化失败：{e}"))
}

pub fn decode_annexb(dec: &mut Decoder, annexb: &[u8]) -> Option<FrameRgba> {
    let mut out = None;
    for nal in nal_units(annexb) {
        if let Ok(Some(yuv)) = dec.decode(nal) {
            let (w, h) = yuv.dimensions();
            let mut rgba = vec![0u8; yuv.rgba8_len()];
            yuv.write_rgba8(&mut rgba);
            out = Some(FrameRgba { width: w, height: h, rgba });
        }
    }
    out
}
