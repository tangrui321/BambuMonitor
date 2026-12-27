use crate::codec::{decode_annexb, new_decoder, FrameRgba};
use crate::config::PrinterConfig;
use crate::rtsp::RtspSession;
use crate::state::{AppState, VERSION};
use crate::gfx::{self as gx, G, Brush, Path, Pen, argb_from_cr, rgb, with_alpha, lighten};
use std::ffi::OsStr;
use std::iter::once;
use std::os::windows::ffi::OsStrExt;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Receiver, SyncSender};
use std::sync::Arc;
use std::time::{Duration, Instant};
use winapi::ctypes::c_void;
use winapi::shared::minwindef::{LRESULT, LPARAM, UINT, WPARAM};
use winapi::shared::windef::{HDC, HFONT, HWND, POINT, RECT};
use winapi::um::libloaderapi::GetModuleHandleW;
use winapi::um::wingdi::{
    BitBlt, CreateCompatibleBitmap, CreateCompatibleDC, CreateFontW, CreatePen, CreateSolidBrush, DeleteDC,
    DeleteObject, Ellipse, Polygon, RoundRect, SelectObject, SetBkMode, SetTextColor, StretchDIBits,
    BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, FW_BOLD, FW_NORMAL, PS_SOLID, SRCCOPY,
};
use winapi::um::winuser::{
    FillRect, CREATESTRUCTW, WM_QUIT,
    BeginPaint, CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, DrawTextW, EnableWindow,
    EndPaint, FindWindowW, GetClientRect, GetDlgItem, GetMessageW, GetWindowLongPtrW, GetWindowRect,
    GetWindowTextLengthW, GetWindowTextW, InvalidateRect, LoadCursorW, MessageBoxW, MoveWindow, PeekMessageW,
    PostMessageW, PostQuitMessage, RegisterClassW, ReleaseDC, SendMessageW, SetFocus, SetForegroundWindow,
    SetTimer, SetWindowLongPtrW, SetWindowPos, SetWindowTextW, ShowWindow, TranslateMessage, UpdateWindow,
    BS_OWNERDRAW, CS_DBLCLKS, CW_USEDEFAULT, DRAWITEMSTRUCT, DT_CENTER, DT_LEFT, DT_RIGHT, DT_SINGLELINE,
    DT_VCENTER, DT_WORDBREAK, ES_AUTOHSCROLL, ES_PASSWORD, GWLP_USERDATA, IDC_ARROW, MB_ICONINFORMATION, MB_OK,
    MB_YESNO, MB_ICONQUESTION, MSG, PAINTSTRUCT, PM_REMOVE, SW_HIDE, SW_SHOW, WM_CLOSE, WM_COMMAND, WM_DESTROY,
    WM_DRAWITEM, WM_ERASEBKGND, WM_KEYDOWN, WM_LBUTTONDBLCLK, WM_NCCREATE, WM_PAINT, WM_SETFONT, WM_SIZE, WM_TIMER,
    WNDCLASSW, WS_BORDER, WS_CAPTION, WS_CHILD, WS_CLIPCHILDREN, WS_EX_CLIENTEDGE, WS_OVERLAPPEDWINDOW, WS_POPUP,
    WS_SYSMENU, WS_TABSTOP, WS_VISIBLE,
};

fn wide(s: &str) -> Vec<u16> { OsStr::new(s).encode_wide().chain(once(0)).collect() }
fn cr(r: u8, g: u8, b: u8) -> u32 { (r as u32) | ((g as u32) << 8) | ((b as u32) << 16) }

#[derive(Clone, Copy, PartialEq)]
struct Theme {
    bg: u32, bg2: u32, card: u32, border: u32, sidebar: u32, text: u32, muted: u32,
    accent: u32, accent2: u32, accent_soft: u32, accent_text: u32, hud_bg: u32, hud_text: u32, stage_bg: u32,
}
fn light_theme() -> Theme {
    Theme {
        bg: cr(244, 248, 245), bg2: cr(234, 241, 236), card: cr(255, 255, 255), border: cr(228, 235, 230),
        sidebar: cr(238, 244, 239), text: cr(22, 34, 27), muted: cr(120, 134, 124),
        accent: cr(0, 178, 78), accent2: cr(38, 205, 120), accent_soft: cr(222, 246, 231), accent_text: cr(0, 140, 56),
        hud_bg: cr(14, 24, 19), hud_text: cr(255, 255, 255), stage_bg: cr(8, 13, 10),
    }
}
fn dark_theme() -> Theme {
    Theme {
        bg: cr(15, 21, 18), bg2: cr(11, 16, 14), card: cr(26, 36, 30), border: cr(46, 62, 52),
        sidebar: cr(11, 17, 14), text: cr(234, 245, 237), muted: cr(140, 162, 148),
        accent: cr(0, 205, 92), accent2: cr(60, 235, 140), accent_soft: cr(26, 60, 40), accent_text: cr(110, 236, 150),
        hud_bg: cr(16, 26, 21), hud_text: cr(242, 250, 244), stage_bg: cr(4, 8, 6),
    }
}

const WM_APP_SHOW: u32 = winapi::um::winuser::WM_USER + 1;
const WM_APP_FRAME: u32 = winapi::um::winuser::WM_USER + 2;

const B_THEME: i32 = 2001;
const B_ADD: i32 = 2002;
const B_REFRESH: i32 = 2003;
const B_CAM1: i32 = 2011;
const B_CAM2: i32 = 2012;
const B_PLAY: i32 = 2021;
const B_SNAP: i32 = 2022;
const B_FULL: i32 = 2023;
const B_RECONN: i32 = 2024;
const B_LIGHT: i32 = 2031;
const B_PAUSE_PRINT: i32 = 2032;
const B_SPD1: i32 = 2033;
const B_SPD2: i32 = 2034;
const B_SPD3: i32 = 2035;
const B_PRINTER_0: i32 = 2100;

fn make_button(parent: HWND, id: i32, hinst: winapi::shared::minwindef::HINSTANCE, font: HFONT, text: &str) -> HWND {
    unsafe {
        let b = CreateWindowExW(0, wide("BUTTON").as_ptr(), wide(text).as_ptr(),
            WS_CHILD | WS_TABSTOP | BS_OWNERDRAW as u32, 0, 0, 10, 10, parent, id as *mut _, hinst, std::ptr::null_mut());
        SendMessageW(b, WM_SETFONT, font as WPARAM, 1);
        b
    }
}
fn place_btn(parent: HWND, id: i32, x: i32, y: i32, w: i32, h: i32, visible: bool) {
    unsafe {
        let b = GetDlgItem(parent, id);
        if !b.is_null() {
            MoveWindow(b, x, y, w.max(1), h.max(1), 1);
            ShowWindow(b, if visible { SW_SHOW } else { SW_HIDE });
        }
    }
}
fn draw_text(hdc: HDC, x: i32, y: i32, w: i32, h: i32, text: &str, color: u32, font: HFONT, align: u32) {
    unsafe {
        SetBkMode(hdc, 1);
        SetTextColor(hdc, color);
        let old = SelectObject(hdc, font as winapi::shared::windef::HGDIOBJ);
        let mut r = RECT { left: x, top: y, right: x + w.max(0), bottom: y + h.max(0) };
        let wt = wide(text);
        DrawTextW(hdc, wt.as_ptr(), wt.len() as i32 - 1, &mut r, align | DT_SINGLELINE | 0x800);
        SelectObject(hdc, old);
    }
}
fn fill_rrect(hdc: HDC, x: i32, y: i32, w: i32, h: i32, fill: u32, border: u32, r: i32) {
    unsafe {
        let br = CreateSolidBrush(fill); let pen = CreatePen(PS_SOLID as _, 1 as _, border as _);
        let ob = SelectObject(hdc, br as winapi::shared::windef::HGDIOBJ);
        let op = SelectObject(hdc, pen as winapi::shared::windef::HGDIOBJ);
        RoundRect(hdc, x, y, x + w.max(0), y + h.max(0), r, r);
        SelectObject(hdc, op); SelectObject(hdc, ob);
        DeleteObject(br as winapi::shared::windef::HGDIOBJ); DeleteObject(pen as winapi::shared::windef::HGDIOBJ);
    }
}
fn fill_rect(hdc: HDC, x: i32, y: i32, w: i32, h: i32, c: u32) {
    unsafe {
        let br = CreateSolidBrush(c); let r = RECT { left: x, top: y, right: x + w.max(0), bottom: y + h.max(0) };
        FillRect(hdc, &r, br); DeleteObject(br as winapi::shared::windef::HGDIOBJ);
    }
}

struct CamStream {
    tx: SyncSender<FrameRgba>,
    playing: AtomicBool,
    stop: AtomicBool,
    switch_gen: AtomicU64,
}

struct NativeUi {
    hwnd: HWND,
    video_hwnd: HWND,
    state: Arc<AppState>,
    handle: tokio::runtime::Handle,
    font_sm: HFONT,
    font: HFONT,
    font_md: HFONT,
    font_big: HFONT,
    font_num: HFONT,
    theme: Theme,
    fullscreen: bool,
    active_serial: String,
    stream: Option<Arc<CamStream>>,
    rx: Option<Receiver<FrameRgba>>,
    frame: Option<FrameRgba>,
    poster: Option<FrameRgba>,
    status_text: String,
    tray_exit: Arc<AtomicBool>,
    saved_rect: Option<RECT>,
    last_hud: Instant,
    want_exit_on_close: bool,
}

fn active_printer(state: &Arc<AppState>, handle: &tokio::runtime::Handle, serial: &str) -> Option<(PrinterConfig, serde_json::Value, bool, String)> {
    let st = state.clone(); let serial = serial.to_string();
    handle.block_on(async {
        let list = st.printers.read().await;
        let ps = if serial.is_empty() { list.values().next() } else { list.get(&serial).or_else(|| list.values().next()) }?;
        let status = ps.status.lock().await.clone();
        let conn = *ps.connected.lock().await;
        let msg = ps.message.lock().await.clone();
        let cfg = ps.cfg.clone();
        Some((cfg, status, conn, msg))
    })
}

impl NativeUi {
    unsafe fn layout(&mut self) {
        let mut rc: RECT = std::mem::zeroed();
        GetClientRect(self.hwnd, &mut rc);
        let (w, h) = ((rc.right - rc.left).max(640), (rc.bottom - rc.top).max(460));
        if self.fullscreen {
            MoveWindow(self.video_hwnd, 0, 0, w, h, 1); ShowWindow(self.video_hwnd, SW_SHOW);
            for id in [B_THEME, B_ADD, B_REFRESH, B_LIGHT, B_PAUSE_PRINT, B_SPD1, B_SPD2, B_SPD3] {
                place_btn(self.hwnd, id, 0, 0, 1, 1, false);
            }
            for i in 0..5 { place_btn(self.hwnd, B_PRINTER_0 + i, 0, 0, 1, 1, false); }
        } else {
            place_btn(self.hwnd, B_THEME, w - 286, 20, 54, 34, true);
            place_btn(self.hwnd, B_REFRESH, w - 224, 20, 54, 34, true);
            place_btn(self.hwnd, B_ADD, w - 162, 18, 146, 38, true);
            let count = self.handle.block_on(async { self.state.printers.read().await.len().min(5) });
            for i in 0..5 { place_btn(self.hwnd, B_PRINTER_0 + i, 12, 170 + i * 58, 192, 50, (i as usize) < count); }
            let stage_x = 232;
            let stage_y = 86;
            let stage_w = (w - 564).max(240);
            let stage_h = (h - 86 - 116).min(stage_w * 62 / 100).max(240);
            MoveWindow(self.video_hwnd, stage_x, stage_y, stage_w, stage_h, 1);
            ShowWindow(self.video_hwnd, SW_SHOW);
            let rx = w - 300 - 16;
            place_btn(self.hwnd, B_PAUSE_PRINT, rx + 16, 86 + 168, 128, 34, true);
            place_btn(self.hwnd, B_LIGHT, rx + 154, 86 + 168, 130, 34, true);
            place_btn(self.hwnd, B_SPD1, rx + 16, 86 + 212, 84, 30, true);
            place_btn(self.hwnd, B_SPD2, rx + 108, 86 + 212, 84, 30, true);
            place_btn(self.hwnd, B_SPD3, rx + 200, 86 + 212, 84, 30, true);
        }
        self.layout_video();
        self.update_labels();
        InvalidateRect(self.hwnd, std::ptr::null(), 0);
        InvalidateRect(self.video_hwnd, std::ptr::null(), 0);
    }

    unsafe fn layout_video(&self) {
        let mut rc: RECT = std::mem::zeroed();
        GetClientRect(self.video_hwnd, &mut rc);
        let (vw, vh) = (rc.right - rc.left, rc.bottom - rc.top);
        place_btn(self.video_hwnd, B_CAM1, (vw / 2) - 128, 12, 120, 30, true);
        place_btn(self.video_hwnd, B_CAM2, (vw / 2) + 8, 12, 120, 30, true);
        if self.fullscreen {
            place_btn(self.video_hwnd, B_PLAY, 24, vh - 84, 56, 56, true);
            place_btn(self.video_hwnd, B_RECONN, vw - 262, 20, 70, 32, true);
            place_btn(self.video_hwnd, B_SNAP, vw - 180, 20, 70, 32, true);
            place_btn(self.video_hwnd, B_FULL, vw - 102, 20, 88, 32, true);
        } else {
            place_btn(self.video_hwnd, B_PLAY, 18, vh - 68, 46, 46, true);
            place_btn(self.video_hwnd, B_RECONN, vw - 206, vh - 48, 58, 30, true);
            place_btn(self.video_hwnd, B_SNAP, vw - 142, vh - 48, 58, 30, true);
            place_btn(self.video_hwnd, B_FULL, vw - 78, vh - 48, 64, 30, true);
        }
        SetWindowTextW(GetDlgItem(self.video_hwnd, B_FULL), wide(if self.fullscreen { "退出全屏" } else { "全屏" }).as_ptr());
    }

    unsafe fn update_labels(&self) {
        SetWindowTextW(GetDlgItem(self.hwnd, B_THEME), wide(if self.theme == dark_theme() { "浅色" } else { "深色" }).as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_ADD), wide("接入打印机").as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_REFRESH), wide("刷新").as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_CAM1), wide("舱内摄像头").as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_CAM2), wide("俯视摄像头").as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_SNAP), wide("截图").as_ptr());
        let info = active_printer(&self.state, &self.handle, &self.active_serial);
        let ps = info.as_ref().map(|i| i.1["state"].as_str().unwrap_or("IDLE").to_string()).unwrap_or_default();
        SetWindowTextW(GetDlgItem(self.hwnd, B_PAUSE_PRINT), wide(if ps == "RUNNING" { "暂停打印" } else { "继续打印" }).as_ptr());
        let light_on = info.as_ref().map(|i| i.1["lights"]["chamber"]["lit"].as_bool().unwrap_or(false)).unwrap_or(false);
        SetWindowTextW(GetDlgItem(self.hwnd, B_LIGHT), wide(if light_on { "舱内灯：开" } else { "舱内灯：关" }).as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_SPD1), wide("静音").as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_SPD2), wide("标准").as_ptr());
        SetWindowTextW(GetDlgItem(self.hwnd, B_SPD3), wide("运动").as_ptr());
        let names: Vec<(String, bool)> = {
            let st = self.state.clone(); let handle = self.handle.clone();
            handle.block_on(async {
                let list = st.printers.read().await;
                let mut out = Vec::new();
                for p in list.values().take(5) {
                    let c = *p.connected.lock().await;
                    out.push((p.cfg.name.clone(), c));
                }
                out
            })
        };
        for i in 0..5i32 {
            if (i as usize) < names.len() {
                let (n, c) = &names[i as usize];
                SetWindowTextW(GetDlgItem(self.hwnd, B_PRINTER_0 + i), wide(&format!("{} {}", if *c { "●" } else { "○" }, n)).as_ptr());
            }
        }
    }

    fn start_camera(&mut self) {
        if self.stream.as_ref().map(|s| s.playing.load(Ordering::SeqCst)).unwrap_or(false) { return; }
        let Some((cfg, _, _, _)) = active_printer(&self.state, &self.handle, &self.active_serial) else {
            self.status_text = "尚未接入打印机：请点击右上角「接入打印机」".into();
            self.invalidate_video();
            return;
        };
        if cfg.ip.is_empty() || cfg.access_code.is_empty() {
            self.status_text = "请先点击右上角「接入打印机」配置 IP 与访问码".into();
            self.invalidate_video();
            return;
        }
        self.active_serial = cfg.serial.clone();
        let (tx, rx) = mpsc::sync_channel::<FrameRgba>(1);
        let stream = Arc::new(CamStream { tx, playing: AtomicBool::new(true), stop: AtomicBool::new(false), switch_gen: AtomicU64::new(0) });
        self.rx = Some(rx);
        self.stream = Some(stream.clone());
        self.status_text = "正在连接原始 RTSPS 流…".into();
        let handle = self.handle.clone();
        let hwnd = self.hwnd as usize;
        std::thread::spawn(move || {
            let res: Result<(), String> = handle.block_on(async {
                crate::state::log(&format!("Native UI: connecting RTSPS {}:322 (cam {})", cfg.ip, cfg.name));
                unsafe { winapi::um::winuser::PostMessageW(hwnd as HWND, winapi::um::winuser::WM_USER + 5, 0, 0); }
                let mut dec = new_decoder()?;
                crate::state::log("Native UI: OpenH264 decoder ready");
                let mut frame_cnt = 0u64;
                let mut cur_gen = stream.switch_gen.load(Ordering::SeqCst);
                while !stream.stop.load(Ordering::Relaxed) {
                    let (host, port, path, pass) = {
                        let code = percent_encoding::utf8_percent_encode(&cfg.access_code, percent_encoding::NON_ALPHANUMERIC).to_string();
                        let url = format!("rtsps://bblp:{code}@{}:322/streaming/live/1", cfg.ip);
                        crate::http::parse_rtsp_url(&url).ok_or("RTSPS 地址无效")?
                    };
                    let mut sess = match RtspSession::connect(&host, port, &path, &pass).await {
                        Ok(s) => s, Err(e) => return Err(format!("RTSPS 连接失败：{e}")),
                    };
                    while !stream.stop.load(Ordering::Relaxed) {
                        if stream.switch_gen.load(Ordering::SeqCst) != cur_gen { break; }
                        let f = match tokio::time::timeout(Duration::from_secs(6), sess.next_frame()).await {
                            Ok(Ok(Some(f))) => f, _ => break,
                        };
                        if let Some(rgba) = decode_annexb(&mut dec, &f.data) {
                            frame_cnt += 1;
                            if frame_cnt <= 3 || frame_cnt % 60 == 0 { crate::state::log(&format!("Native UI: decoded frame #{} ({}x{})", frame_cnt, rgba.width, rgba.height)); }
                            if stream.tx.send(rgba).is_err() { return Ok(()); }
                            unsafe { winapi::um::winuser::PostMessageW(hwnd as HWND, WM_APP_FRAME, 0, 0); }
                        }
                    }
                    cur_gen = stream.switch_gen.load(Ordering::SeqCst);
                    if stream.stop.load(Ordering::Relaxed) { break; }
                    tokio::time::sleep(Duration::from_millis(1000)).await;
                }
                Ok(())
            });
            if let Err(e) = &res { crate::state::log(&format!("Native UI: stream ended: {}", e)); }
            if let Err(e) = res {
                let _ = stream.tx.send(FrameRgba { width: 0, height: 0, rgba: e.into_bytes() });
                unsafe { winapi::um::winuser::PostMessageW(hwnd as HWND, WM_APP_FRAME, 1, 0); }
            }
        });
        self.invalidate_video();
    }

    fn active_title(&self) -> String {
        active_printer(&self.state, &self.handle, &self.active_serial).map(|i| i.0.name).unwrap_or_else(|| "未接入".into())
    }
    fn invalidate_video(&self) { unsafe { InvalidateRect(self.video_hwnd, std::ptr::null(), 0); } }

    fn stop_camera(&mut self) {
        if let Some(st) = &self.stream { st.stop.store(true, Ordering::SeqCst); st.playing.store(false, Ordering::SeqCst); }
        self.stream = None; self.rx = None;
        if let Some(f) = &self.frame { self.poster = Some(f.clone()); }
        self.status_text = "已暂停 · 保留最后一帧".into();
        self.invalidate_video();
        unsafe { InvalidateRect(self.hwnd, std::ptr::null(), 0); }
    }

    fn switch_camera(&self, cam_id: i64) {
        let serial = self.active_serial.clone(); let st = self.state.clone();
        if let Some(stream) = &self.stream { stream.switch_gen.fetch_add(1, Ordering::SeqCst); }
        self.handle.spawn(async move {
            let ps = { let list = st.printers.read().await; list.get(&serial).cloned() };
            if let Some(ps) = ps {
                let seq = ps.next_seq().await;
                let payload = serde_json::json!({"camera":{"sequence_id":seq,"command":"change_liveview_cam_idx","camera_id":cam_id,"peer_name":"studio","version":1}}).to_string();
                let _ = ps.tx.send(crate::state::MqttCommand::Publish { topic: format!("device/{}/request", serial), payload, qos: 1 }).await;
            }
        });
        self.invalidate_video();
    }

    fn send_control(&self, action: &str, params: serde_json::Value) {
        let action = action.to_string();
        let serial = self.active_serial.clone(); let st = self.state.clone();
        self.handle.spawn(async move {
            let ps = { let list = st.printers.read().await; list.get(&serial).cloned() };
            if let Some(ps) = ps { let _ = ps.control(&action, &params).await; }
        });
    }

    fn toggle_fullscreen(&mut self) {
        self.fullscreen = !self.fullscreen;
        unsafe {
            if self.fullscreen {
                let mut sr: RECT = std::mem::zeroed(); GetWindowRect(self.hwnd, &mut sr); self.saved_rect = Some(sr);
                SetWindowLongPtrW(self.hwnd, winapi::um::winuser::GWL_STYLE, (WS_POPUP | WS_CLIPCHILDREN) as isize);
                let mon = winapi::um::winuser::MonitorFromWindow(self.hwnd, 2);
                let mut mi: winapi::um::winuser::MONITORINFO = std::mem::zeroed();
                mi.cbSize = std::mem::size_of::<winapi::um::winuser::MONITORINFO>() as u32;
                winapi::um::winuser::GetMonitorInfoW(mon, &mut mi);
                SetWindowPos(self.hwnd, std::ptr::null_mut(), mi.rcMonitor.left, mi.rcMonitor.top,
                    mi.rcMonitor.right - mi.rcMonitor.left, mi.rcMonitor.bottom - mi.rcMonitor.top, 0x0040);
            } else {
                SetWindowLongPtrW(self.hwnd, winapi::um::winuser::GWL_STYLE, (WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN) as isize);
                if let Some(sr) = self.saved_rect {
                    SetWindowPos(self.hwnd, std::ptr::null_mut(), sr.left, sr.top, sr.right - sr.left, sr.bottom - sr.top, 0x0040);
                }
            }
            self.layout();
        }
    }

    fn save_png(&self) {
        if let Some(f) = self.frame.as_ref().or(self.poster.as_ref()) {
            let dir = crate::config::data_dir().join("screenshots");
            let _ = std::fs::create_dir_all(&dir);
            let secs = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs();
            let path = dir.join(format!("screenshot-{}.png", secs));
            let mut png = Vec::new();
            let res = (|| -> Result<(), String> {
                let mut enc = png::Encoder::new(&mut png, f.width as u32, f.height as u32);
                enc.set_color(png::ColorType::Rgba); enc.set_depth(png::BitDepth::Eight);
                let mut w = enc.write_header().map_err(|e| e.to_string())?;
                w.write_image_data(&f.rgba).map_err(|e| e.to_string())?;
                w.finish().map_err(|e| e.to_string())?;
                std::fs::write(&path, &png).map_err(|e| e.to_string())?;
                Ok(())
            })();
            unsafe {
                let msg = if res.is_ok() { format!("PNG 截图已保存：\n{}", path.display()) } else { "保存截图失败".into() };
                MessageBoxW(self.hwnd, wide(&msg).as_ptr(), wide("Bambu Deck").as_ptr(), MB_OK);
            }
        }
    }

    unsafe fn draw_main(&self, hdc: HDC) {
        let t = self.theme;
        let mut rc: RECT = std::mem::zeroed(); GetClientRect(self.hwnd, &mut rc);
        let (w, h) = (rc.right - rc.left, rc.bottom - rc.top);
        let g = G::from_hdc(hdc);
        // modern vertical gradient background
        let bg = Brush::linear(0.0, 0.0, 0.0, h as f32, argb_from_cr(t.bg, 255), argb_from_cr(t.bg2, 255));
        g.fill(&bg, 0.0, 0.0, w as f32, h as f32);
        if self.fullscreen { return; }

        let card = |g: &G, x: f32, y: f32, cw: f32, ch: f32, r: f32| {
            g.shadow(x, y, cw, ch, r, 46);
            let b = Brush::solid(argb_from_cr(t.card, 255));
            g.fill_rrect(&b, x, y, cw, ch, r);
            let pen = Pen::new(argb_from_cr(t.border, 255), 1.0);
            g.stroke_rrect(&pen, x, y, cw, ch, r);
        };

        // ---- Sidebar ----
        let sb = Brush::solid(argb_from_cr(t.sidebar, 255));
        g.fill(&sb, 0.0, 0.0, 216.0, h as f32);
        let div = Pen::new(argb_from_cr(t.border, 255), 1.0);
        gx::GdipDrawLine(g.g, div.ptr(), 216.0, 0.0, 216.0, h as f32);
        // logo tile with gradient + soft shadow
        g.shadow(16.0, 18.0, 42.0, 42.0, 13.0, 60);
        let logo = Brush::linear(16.0, 18.0, 58.0, 60.0, argb_from_cr(t.accent2, 255), argb_from_cr(t.accent, 255));
        g.fill_rrect(&logo, 16.0, 18.0, 42.0, 42.0, 13.0);
        draw_text(hdc, 16, 18, 42, 42, "B", cr(255,255,255), self.font_big, DT_CENTER | DT_VCENTER);
        draw_text(hdc, 66, 20, 140, 24, "Bambu Deck", t.text, self.font_md, DT_LEFT);
        draw_text(hdc, 66, 45, 140, 16, "LOCAL COCKPIT", t.muted, self.font_sm, DT_LEFT);
        draw_text(hdc, 18, 84, 180, 20, "工作区", t.muted, self.font_sm, DT_LEFT);
        // active nav pill
        let nav = Brush::solid(argb_from_cr(t.accent_soft, 255));
        g.fill_rrect(&nav, 12.0, 110.0, 192.0, 38.0, 11.0);
        let navbar = Brush::solid(argb_from_cr(t.accent, 255));
        g.fill_rrect(&navbar, 12.0, 118.0, 4.0, 22.0, 2.0);
        draw_text(hdc, 30, 110, 170, 38, "总览", t.accent_text, self.font_md, DT_LEFT | DT_VCENTER);
        draw_text(hdc, 18, 150, 180, 20, "打印舱", t.muted, self.font_sm, DT_LEFT);
        // printer cards
        let count = self.handle.block_on(async { self.state.printers.read().await.len().min(5) });
        let printers: Vec<(String, bool)> = {
            let st = self.state.clone(); let handle = self.handle.clone();
            handle.block_on(async { let l = st.printers.read().await; let mut v = Vec::new(); for p in l.values().take(5) { v.push((p.cfg.name.clone(), *p.connected.lock().await)); } v })
        };
        for i in 0..count {
            let y = 170 + i as i32 * 58;
            let is_active = {
                let a = self.active_serial.clone();
                printers.get(i).map(|p| self.handle.block_on(async { let st=self.state.clone(); let l=st.printers.read().await; l.values().nth(i).map(|x| x.cfg.serial==a).unwrap_or(false) })).unwrap_or(false)
            };
            if is_active { g.shadow(12.0, y as f32, 192.0, 50.0, 12.0, 40); }
            let b = Brush::solid(argb_from_cr(if is_active { t.accent_soft } else { t.card }, 255));
            g.fill_rrect(&b, 12.0, y as f32, 192.0, 50.0, 12.0);
            let pen = Pen::new(argb_from_cr(if is_active { t.accent } else { t.border }, 255), if is_active {1.4}else{1.0});
            g.stroke_rrect(&pen, 12.0, y as f32, 192.0, 50.0, 12.0);
            let connected = printers.get(i).map(|p| p.1).unwrap_or(false);
            let dot = Brush::solid(argb_from_cr(if connected { cr(0,200,90) } else { cr(180,188,182) }, 255));
            g.fill_circle(&dot, 30.0, y as f32 + 25.0, 5.0);
            let name = printers.get(i).map(|p| p.0.clone()).unwrap_or_default();
            draw_text(hdc, 44, y + 6, 150, 24, &name, t.text, self.font, DT_LEFT);
            draw_text(hdc, 44, y + 28, 150, 18, if connected { "已连接 · 局域网" } else { "连接中…" }, t.muted, self.font_sm, DT_LEFT);
        }
        // bottom LAN card
        card(&g, 12.0, (h - 108) as f32, 192.0, 62.0, 12.0);
        let dot = Brush::solid(argb_from_cr(t.accent, 255));
        g.fill_circle(&dot, 30.0, (h - 108 + 20) as f32, 5.0);
        draw_text(hdc, 44, h - 104, 150, 24, "仅局域网", t.text, self.font, DT_LEFT);
        draw_text(hdc, 28, h - 78, 170, 24, "免账号 · 不经过云端", t.muted, self.font_sm, DT_LEFT);
        draw_text(hdc, 18, h - 34, 160, 20, &format!("v{VERSION}"), t.muted, self.font_sm, DT_LEFT);

        // ---- Header ----
        let hdr = Brush::solid(argb_from_cr(t.card, 255));
        g.fill_rrect(&hdr, 216.0, -14.0, (w - 216) as f32, 90.0, 16.0);
        let hpen = Pen::new(argb_from_cr(t.border, 255), 1.0);
        gx::GdipDrawLine(g.g, hpen.ptr(), 216.0, 76.0, w as f32, 76.0);
        let info = active_printer(&self.state, &self.handle, &self.active_serial);
        let title = info.as_ref().map(|i| i.0.name.clone()).unwrap_or_else(|| "未接入打印机".into());
        let connected = info.as_ref().map(|i| i.2).unwrap_or(false);
        draw_text(hdc, 236, 8, 200, 18, "设备", t.muted, self.font_sm, DT_LEFT);
        draw_text(hdc, 236, 28, (w - 520).max(200), 32, &title, t.text, self.font_big, DT_LEFT);
        // status chip
        let chip_x = 236 + (title.chars().count() as i32 * 13).min((w - 520).max(200));
        let chip_w = 150;
        let chip = Brush::solid(argb_from_cr(if connected { t.accent_soft } else { cr(240,242,240) }, 255));
        g.fill_rrect(&chip, (w - 470) as f32, 30.0, chip_w as f32, 30.0, 15.0);
        let cdot = Brush::solid(argb_from_cr(if connected { cr(0,200,90) } else { cr(200,120,40) }, 255));
        g.fill_circle(&cdot, (w - 470) as f32 + 18.0, 45.0, 5.0);
        draw_text(hdc, (w - 470) + 30, 30, chip_w - 34, 30, if connected { "局域网可达" } else { "连接中…" }, if connected { t.accent_text } else { t.muted }, self.font_sm, DT_LEFT | DT_VCENTER);
        let sub = info.as_ref().map(|i| format!("H3C · {} · {}", i.0.ip, i.3)).unwrap_or_else(|| "点击右上角「接入打印机」添加局域网打印机".into());
        draw_text(hdc, 236, 56, (w - 640).max(160), 18, &sub, t.muted, self.font_sm, DT_LEFT);

        // ---- Status strip under video ----
        let stage_x = 232; let stage_w = (w - 564).max(240); let stage_h = (h - 86 - 116).min(stage_w * 62 / 100).max(240);
        let sy = 86 + stage_h + 10;
        card(&g, stage_x as f32, sy as f32, stage_w as f32, 34.0, 10.0);
        draw_text(hdc, stage_x + 14, sy, stage_w - 28, 34, &self.status_text, t.muted, self.font_sm, DT_LEFT | DT_VCENTER);
        if sy + 40 < h - 8 {
            card(&g, stage_x as f32, (sy + 44) as f32, stage_w as f32, (h - (sy + 44) - 12).max(24) as f32, 12.0);
            let tip = "原画 H.264 直通 · 双三次高质量缩放 · F11 全屏 / Esc 退出";
            draw_text(hdc, stage_x + 14, sy + 44, stage_w - 28, (h - (sy + 44) - 12).max(24), tip, t.muted, self.font_sm, DT_LEFT | DT_VCENTER);
        }

        // ---- Right cards ----
        let rx = w - 300 - 16; let rw = 300;
        card(&g, rx as f32, 86.0, rw as f32, 250.0, 14.0);
        draw_text(hdc, rx + 18, 98, rw - 36, 26, "当前打印", t.text, self.font_md, DT_LEFT);
        if let Some((_, st, _, _)) = &info {
            let task = st["task"].as_str().filter(|s| !s.is_empty()).unwrap_or("当前无打印任务");
            draw_text(hdc, rx + 18, 128, rw - 36, 28, task, t.text, self.font, DT_LEFT);
            let prog = st["progress"].as_f64().unwrap_or(0.0);
            let layer = st["layer"].as_i64().unwrap_or(0); let layers = st["layers"].as_i64().unwrap_or(0);
            draw_text(hdc, rx + 18, 158, rw - 36, 30, &format!("{:.0}%", prog), t.accent_text, self.font_num, DT_LEFT);
            draw_text(hdc, rx + 92, 166, rw - 110, 24, &format!("层 {}/{}", layer, layers), t.muted, self.font_sm, DT_LEFT);
            // rounded progress bar
            let bar_y = 196.0; let bar_w = (rw - 36) as f32;
            let track = Brush::solid(argb_from_cr(t.bg2, 255));
            g.fill_rrect(&track, rx as f32 + 18.0, bar_y, bar_w, 10.0, 5.0);
            let pw = (bar_w * (prog as f32 / 100.0).clamp(0.0, 1.0)).max(0.0);
            if pw > 6.0 { let fill = Brush::linear(rx as f32+18.0, bar_y, rx as f32+18.0+pw, bar_y, argb_from_cr(t.accent,255), argb_from_cr(t.accent2,255)); g.fill_rrect(&fill, rx as f32 + 18.0, bar_y, pw, 10.0, 5.0); }
            let rem = st["remaining_minutes"].as_i64().unwrap_or(0);
            draw_text(hdc, rx + 18, 214, rw - 36, 24, &format!("剩余约 {} 分钟", rem), t.muted, self.font_sm, DT_LEFT);
        }

        card(&g, rx as f32, 348.0, rw as f32, 150.0, 14.0);
        draw_text(hdc, rx + 18, 358, rw - 36, 26, "温度", t.text, self.font_md, DT_LEFT);
        if let Some((_, st, _, _)) = &info {
            let rows = [("喷嘴", st["nozzle"]["now"].as_f64().unwrap_or(0.0), st["nozzle"]["target"].as_f64().unwrap_or(0.0)),
                        ("热床", st["bed"]["now"].as_f64().unwrap_or(0.0), st["bed"]["target"].as_f64().unwrap_or(0.0)),
                        ("腔体", st["chamber"]["now"].as_f64().unwrap_or(0.0), st["chamber"]["target"].as_f64().unwrap_or(0.0))];
            for (i, (name, now, tgt)) in rows.iter().enumerate() {
                let y = 392 + i as i32 * 34;
                draw_text(hdc, rx + 18, y, 70, 26, name, t.muted, self.font_sm, DT_LEFT | DT_VCENTER);
                draw_text(hdc, rx + 92, y, 120, 26, &format!("{:.0}°C", now), t.text, self.font, DT_LEFT | DT_VCENTER);
                let frac: f32 = if *tgt > 0.0 { (now / tgt).clamp(0.0, 1.0) as f32 } else { 0.0 };
                let tx = rx as f32 + 176.0; let tw = 104.0;
                let track = Brush::solid(argb_from_cr(t.bg2, 255));
                g.fill_rrect(&track, tx, y as f32 + 9.0, tw, 7.0, 3.5);
                if frac > 0.02 { let fl = Brush::linear(tx,0.0,tx+tw,0.0, argb_from_cr(t.accent,255), argb_from_cr(t.accent2,255)); g.fill_rrect(&fl, tx, y as f32 + 9.0, tw*frac, 7.0, 3.5); }
                draw_text(hdc, rx + 214, y, 68, 26, &format!("→{:.0}°", tgt), t.muted, self.font_sm, DT_RIGHT | DT_VCENTER);
            }
        }

        let ay = 510; let ah = (h - ay - 14).max(100);
        card(&g, rx as f32, ay as f32, rw as f32, ah as f32, 14.0);
        draw_text(hdc, rx + 18, ay + 8, rw - 36, 26, "耗材仓 / AMS", t.text, self.font_md, DT_LEFT);
        if let Some((_, st, _, _)) = &info {
            let mut slots_v: Vec<(String, i64, u32)> = Vec::new();
            if let Some(units) = st["ams"]["units"].as_array() {
                for u in units { if let Some(slots) = u["slots"].as_array() {
                    for sl in slots { if sl["present"].as_bool().unwrap_or(false) {
                        let typ = sl["type"].as_str().unwrap_or("PLA").to_string();
                        let rem = sl["remain"].as_i64().unwrap_or(0);
                        let col = sl["color"].as_str().unwrap_or("#CCCCCC").trim_start_matches('#').to_string();
                        let hex = u32::from_str_radix(&col[..col.len().min(6)], 16).unwrap_or(0xCCCCCC);
                        slots_v.push((typ, rem, cr(((hex>>16)&0xFF) as u8, ((hex>>8)&0xFF) as u8, (hex&0xFF) as u8)));
                    }}}
                }
            }
            if slots_v.is_empty() {
                draw_text(hdc, rx + 18, ay + 42, rw - 36, 28, "暂无耗材信息", t.muted, self.font_sm, DT_LEFT);
            } else {
                for (i, (typ, rem, col)) in slots_v.iter().take(8).enumerate() {
                    let cx = (i % 2) as i32; let ry = (i / 2) as i32;
                    let sx = rx + 24 + cx * 134; let sy2 = ay + 48 + ry * 46;
                    if sy2 + 40 > ay + ah { break; }
                    let ring = Brush::solid(argb_from_cr(t.border, 255));
                    g.fill_circle(&ring, sx as f32 + 13.0, sy2 as f32 + 15.0, 14.0);
                    let dot = Brush::solid(argb_from_cr(*col, 255));
                    g.fill_circle(&dot, sx as f32 + 13.0, sy2 as f32 + 15.0, 11.0);
                    draw_text(hdc, sx + 34, sy2 + 2, 96, 22, typ, t.text, self.font_sm, DT_LEFT);
                    draw_text(hdc, sx + 34, sy2 + 20, 96, 20, &format!("余量 {}%", rem), t.muted, self.font_sm, DT_LEFT);
                }
            }
        }
    }

    unsafe fn draw_video(&self, hdc: HDC, w: i32, h: i32) {
        let t = self.theme;
        let g = G::from_hdc(hdc);
        // rounded dark stage
        let stage = Brush::solid(argb_from_cr(t.stage_bg, 255));
        g.fill_rrect(&stage, 0.0, 0.0, w as f32, h as f32, 16.0);
        let playing = self.stream.as_ref().map(|s| s.playing.load(Ordering::SeqCst)).unwrap_or(false);
        let show_frame = if playing { self.frame.as_ref() } else { self.poster.as_ref().or(self.frame.as_ref()) };
        if let Some(f) = show_frame {
            let scale = (w as f32 / f.width as f32).min(h as f32 / f.height as f32);
            let dw = f.width as f32 * scale; let dh = f.height as f32 * scale;
            let ox = (w as f32 - dw) / 2.0; let oy = (h as f32 - dh) / 2.0;
            // convert RGBA -> BGRA for GDI+ 32bppARGB
            let mut bgra = Vec::with_capacity(f.rgba.len());
            for px in f.rgba.chunks_exact(4) { bgra.extend_from_slice(&[px[2], px[1], px[0], 255]); }
            g.clip_rounded(0.0, 0.0, w as f32, h as f32, 16.0);
            g.draw_bgra(&mut bgra, f.width as i32, f.height as i32, ox, oy, dw, dh);
            g.reset_clip();
        } else {
            draw_text(hdc, 24, 68, (w - 220).max(100), 32, "点击左下绿色圆键播放原始画面", t.hud_text, self.font_md, DT_LEFT);
        }
        // subtle inner hairline
        let ipen = Pen::new(argb_from_cr(cr(40,56,48), 200), 1.0);
        g.stroke_rrect(&ipen, 0.5, 0.5, w as f32 - 1.0, h as f32 - 1.0, 16.0);

        let hx = (w - 166).max(8);
        // LIVE pill (translucent)
        let pill = Brush::solid(argb_from_cr(t.hud_bg, 210));
        g.fill_rrect(&pill, 14.0, 13.0, 96.0, 28.0, 14.0);
        let live_dot = Brush::solid(argb_from_cr(if playing { cr(0,230,110) } else { cr(210,210,210) }, 255));
        g.fill_circle(&live_dot, 28.0, 27.0, 4.0);
        let live_txt = if playing { "LIVE" } else if show_frame.is_some() { "已暂停" } else { "待播放" };
        draw_text(hdc, 38, 13, 70, 28, live_txt, if playing { cr(0,230,110) } else { cr(226,226,226) }, self.font_sm, DT_LEFT | DT_VCENTER);
        let rt = if let Some(f) = show_frame { format!("原画 {}×{} · 高质量缩放", f.width, f.height) } else { "原画直通 · OpenH264".into() };
        draw_text(hdc, (hx - 236).max(110), 12, 230, 26, &rt, cr(214,224,218), self.font_sm, DT_RIGHT | DT_VCENTER);

        if let Some((_, st, _, _)) = active_printer(&self.state, &self.handle, &self.active_serial) {
            let prog = st["progress"].as_f64().unwrap_or(0.0);
            let nz = st["nozzle"]["now"].as_f64().unwrap_or(0.0);
            let bd = st["bed"]["now"].as_f64().unwrap_or(0.0);
            let cards = [("进度", format!("{:.0}%", prog)), ("喷嘴", format!("{:.0}°C", nz)), ("热床", format!("{:.0}°C", bd))];
            for (i, (k, v)) in cards.iter().enumerate() {
                let cy = 52.0 + (i as f32) * 68.0;
                let c = Brush::solid(argb_from_cr(t.hud_bg, 205));
                g.fill_rrect(&c, hx as f32, cy, 152.0, 58.0, 14.0);
                let cp = Pen::new(argb_from_cr(cr(70,96,80), 150), 1.0);
                g.stroke_rrect(&cp, hx as f32, cy, 152.0, 58.0, 14.0);
                draw_text(hdc, hx + 14, cy as i32 + 6, 128, 22, k, cr(176,196,184), self.font_sm, DT_LEFT);
                draw_text(hdc, hx + 14, cy as i32 + 26, 128, 30, v, t.hud_text, self.font_md, DT_LEFT);
            }
            let task = st["task"].as_str().filter(|s| !s.is_empty()).unwrap_or("Bambu Deck");
            let layer = st["layer"].as_i64().unwrap_or(0); let layers = st["layers"].as_i64().unwrap_or(0);
            let title_y = if self.fullscreen { h - 124 } else { h - 104 };
            let title_w = (hx - 88).max(120);
            let tb = Brush::solid(argb_from_cr(t.hud_bg, 200));
            g.fill_rrect(&tb, 12.0, (title_y - 4) as f32, (title_w + 18) as f32, 32.0, 10.0);
            draw_text(hdc, 24, title_y, title_w, 26, &format!("{}   ·  层 {}/{}", task, layer, layers), t.hud_text, self.font_sm, DT_LEFT | DT_VCENTER);
        }
    }

    unsafe fn draw_item(&mut self, dis: &DRAWITEMSTRUCT) {
        let id = winapi::um::winuser::GetDlgCtrlID(dis.hwndItem) as i32;
        let hwnd = dis.hwndItem;
        let hdc = dis.hDC;
        let w = (dis.rcItem.right - dis.rcItem.left) as f32;
        let h = (dis.rcItem.bottom - dis.rcItem.top) as f32;
        let t = self.theme;
        let g = G::from_hdc(hdc);
        let pressed = (dis.itemState & winapi::um::winuser::ODS_SELECTED as u32) != 0;
        if id == B_PLAY {
            let playing = self.stream.as_ref().map(|s| s.playing.load(Ordering::SeqCst)).unwrap_or(false);
            let cx = w / 2.0; let cy = h / 2.0; let r = (w.min(h)) / 2.0 - 1.0;
            // glow ring
            let glow = Brush::solid(argb_from_cr(t.accent, if pressed {70} else {40}));
            g.fill_circle(&glow, cx, cy, r + 3.0);
            // main disc with vertical gradient
            let disc = Brush::linear(cx, cy - r, cx, cy + r, argb_from_cr(if pressed { lighten(t.accent, -18) } else { t.accent2 }, 255), argb_from_cr(if pressed { lighten(t.accent, -34) } else { t.accent }, 255));
            g.fill_circle(&disc, cx, cy, r);
            let wr = Brush::solid(argb_from_cr(cr(255,255,255), 255));
            if !playing {
                let p = Path::new();
                gx::GdipAddPathLine(p.ptr(), cx - r*0.28, cy - r*0.5, cx - r*0.28, cy + r*0.5);
                gx::GdipAddPathLine(p.ptr(), cx - r*0.28, cy - r*0.5, cx + r*0.55, cy);
                gx::GdipAddPathLine(p.ptr(), cx + r*0.55, cy, cx - r*0.28, cy + r*0.5);
                gx::GdipAddPathCloseFigure(p.ptr());
                gx::GdipFillPath(g.g, wr.ptr(), p.ptr());
            } else {
                let bw = r * 0.26; let bh = r * 1.0;
                g.fill_rrect(&wr, cx - r*0.5, cy - bh/2.0, bw, bh, bw/2.0);
                g.fill_rrect(&wr, cx + r*0.5 - bw, cy - bh/2.0, bw, bh, bw/2.0);
            }
            return;
        }

        let mut txt_buf = vec![0u16; 128];
        let len = GetWindowTextW(hwnd, txt_buf.as_mut_ptr(), 128);
        let text = String::from_utf16_lossy(&txt_buf[..len.max(0) as usize]);
        let cur_cam = active_printer(&self.state, &self.handle, &self.active_serial).and_then(|(_, st, _, _)| st["cameras"]["current"].as_i64()).unwrap_or(0) as i32;
        let speed_lvl = active_printer(&self.state, &self.handle, &self.active_serial).map(|(_, st, _, _)| st["speed_level"].as_i64().unwrap_or(2)).unwrap_or(2);
        let parent_cls = {
            let p = winapi::um::winuser::GetParent(hwnd);
            let mut cls = [0u16; 64];
            winapi::um::winuser::GetClassNameW(p, cls.as_mut_ptr(), 64);
            String::from_utf16_lossy(&cls[..cls.iter().position(|c| *c == 0).unwrap_or(cls.len())])
        };
        let on_video = parent_cls.starts_with("BambuVideoSurface");
        let active = (id == B_CAM1 && cur_cam == 4) || (id == B_CAM2 && cur_cam == 5)
            || (id == B_SPD1 && speed_lvl == 1) || (id == B_SPD2 && speed_lvl == 2) || (id == B_SPD3 && speed_lvl == 3);
        let primary = id == B_ADD;
        let rad = h / 2.0;
        let (fillc, fg, bordc, border_a) = if on_video {
            if active { (argb_from_cr(t.accent, 255), cr(255,255,255), argb_from_cr(t.accent2, 255), 255u8) }
            else { (argb_from_cr(cr(18,28,23), if pressed {235} else {200}), cr(236,246,238), argb_from_cr(cr(70,96,80), 170), 170u8) }
        } else if primary {
            (argb_from_cr(if pressed { lighten(t.accent,-20) } else { t.accent }, 255), cr(255,255,255), argb_from_cr(t.accent2, 255), 255u8)
        } else if active {
            (argb_from_cr(t.accent_soft, 255), t.accent_text, argb_from_cr(t.accent, 255), 255u8)
        } else {
            (argb_from_cr(if pressed { lighten(t.card,-8) } else { t.card }, 255), t.text, argb_from_cr(t.border, 255), 255u8)
        };
        let b = Brush::solid(fillc);
        g.fill_rrect(&b, 0.5, 0.5, w - 1.0, h - 1.0, rad);
        let pen = Pen::new(bordc, 1.0);
        g.stroke_rrect(&pen, 0.5, 0.5, w - 1.0, h - 1.0, rad);
        let _ = border_a;
        draw_text(hdc, 4, 0, (w - 8.0) as i32, h as i32, &text, fg, self.font_sm, DT_CENTER | DT_VCENTER);
    }
}

extern "system" fn main_wndproc(hwnd: HWND, msg: UINT, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    unsafe {
        if msg == WM_NCCREATE {
            let cs = lparam as *const CREATESTRUCTW;
            if !cs.is_null() { SetWindowLongPtrW(hwnd, GWLP_USERDATA, (*cs).lpCreateParams as isize); }
            return DefWindowProcW(hwnd, msg, wparam, lparam);
        }
        let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut NativeUi;
        if !ptr.is_null() {
            let ui = &mut *ptr;
            match msg {
                WM_COMMAND => {
                    let id = (wparam & 0xFFFF) as i32;
                    match id {
                        B_THEME => { ui.theme = if ui.theme == light_theme() { dark_theme() } else { light_theme() }; ui.layout(); }
                        B_ADD => {
                            if let Some(pc) = open_add_dialog(hwnd, ui.font) {
                                let serial = pc.serial.clone(); let st = ui.state.clone(); let handle = ui.handle.clone();
                                ui.active_serial = serial;
                                handle.block_on(async {
                                    {
                                        let mut cfg = st.config.lock().await;
                                        if let Some(ex) = cfg.printers.iter_mut().find(|p| p.serial == pc.serial) { *ex = pc.clone(); } else { cfg.printers.push(pc.clone()); }
                                        let _ = crate::config::save_config(&cfg);
                                    }
                                    // remove old runtime for same serial? Add_printer returns existing if present; update config in place.
                                    st.add_printer(pc).await;
                                });
                                ui.status_text = "已保存打印机配置并连接…".into();
                                ui.layout();
                            }
                        }
                        B_REFRESH => {
                            let serial = ui.active_serial.clone(); let st = ui.state.clone();
                            ui.handle.spawn(async move {
                                let list = st.printers.read().await;
                                if let Some(ps) = list.get(&serial).or_else(|| list.values().next()) { let _ = ps.tx.send(crate::state::MqttCommand::Refresh).await; }
                            });
                            ui.status_text = "已请求全量状态…".into();
                            InvalidateRect(hwnd, std::ptr::null(), 0);
                        }
                        B_CAM1 => ui.switch_camera(4),
                        B_CAM2 => ui.switch_camera(5),
                        B_PLAY => { if ui.stream.as_ref().map(|s| s.playing.load(Ordering::SeqCst)).unwrap_or(false) { ui.stop_camera(); } else { ui.start_camera(); } }
                        B_SNAP => ui.save_png(),
                        B_FULL => ui.toggle_fullscreen(),
                        B_RECONN => { ui.stop_camera(); ui.status_text = "正在重新连接…".into(); ui.start_camera(); }
                        B_LIGHT => {
                            let on = active_printer(&ui.state, &ui.handle, &ui.active_serial).map(|(_, st, _, _)| !st["lights"]["chamber"]["lit"].as_bool().unwrap_or(false)).unwrap_or(false);
                            ui.send_control("light", serde_json::json!({"on": on}));
                        }
                        B_PAUSE_PRINT => {
                            let s = active_printer(&ui.state, &ui.handle, &ui.active_serial).map(|(_, st, _, _)| st["state"].as_str().unwrap_or("").to_string()).unwrap_or_default();
                            if s == "RUNNING" { ui.send_control("pause", serde_json::json!({})); } else { ui.send_control("resume", serde_json::json!({})); }
                        }
                        B_SPD1 => ui.send_control("speed", serde_json::json!({"level": 1})),
                        B_SPD2 => ui.send_control("speed", serde_json::json!({"level": 2})),
                        B_SPD3 => ui.send_control("speed", serde_json::json!({"level": 3})),
                        id if (B_PRINTER_0..B_PRINTER_0 + 5).contains(&id) => {
                            let idx = (id - B_PRINTER_0) as usize;
                            let ser: Option<String> = ui.handle.block_on(async {
                                let list = ui.state.printers.read().await;
                                list.values().nth(idx).map(|p| p.cfg.serial.clone())
                            });
                            if let Some(s) = ser { ui.active_serial = s; if let Some(st) = &ui.stream { st.stop.store(true, Ordering::SeqCst); } ui.stream = None; ui.rx = None; ui.frame = None; ui.layout(); }
                        }
                        _ => {}
                    }
                    return 0;
                }
                WM_DRAWITEM => {
                    let dis = lparam as *const DRAWITEMSTRUCT;
                    if !dis.is_null() { ui.draw_item(&*dis); }
                    return 1;
                }
                WM_ERASEBKGND => return 1,
                WM_SIZE => { ui.layout(); return 0; }
                WM_PAINT => {
                    let mut ps: PAINTSTRUCT = std::mem::zeroed();
                    let hdc = BeginPaint(hwnd, &mut ps);
                    let mut rc: RECT = std::mem::zeroed(); GetClientRect(hwnd, &mut rc);
                    let (w, h) = (rc.right - rc.left, rc.bottom - rc.top);
                    if w > 0 && h > 0 {
                        let mem = CreateCompatibleDC(hdc);
                        let bmp = CreateCompatibleBitmap(hdc, w, h);
                        let old = SelectObject(mem, bmp as winapi::shared::windef::HGDIOBJ);
                        ui.draw_main(mem);
                        BitBlt(hdc, 0, 0, w, h, mem, 0, 0, SRCCOPY);
                        SelectObject(mem, old);
                        DeleteObject(bmp as winapi::shared::windef::HGDIOBJ);
                        DeleteDC(mem);
                    }
                    EndPaint(hwnd, &ps);
                    return 0;
                }
                WM_KEYDOWN => {
                    if wparam == 0x74 { ui.toggle_fullscreen(); return 0; } // VK_F11
                    if wparam == 0x1B && ui.fullscreen { ui.toggle_fullscreen(); return 0; } // VK_ESCAPE
                }
                WM_APP_SHOW => { ShowWindow(hwnd, SW_SHOW); SetForegroundWindow(hwnd); ui.layout(); return 0; }
                m if m == winapi::um::winuser::WM_USER + 5 => {
                    ui.status_text = "首次播放准备解码器：正在从 Cisco 下载开源 OpenH264（仅首次）…".into();
                    InvalidateRect(hwnd, std::ptr::null(), 0);
                    return 0;
                }
                WM_APP_FRAME => {
                    if wparam == 1 {
                        if let Some(rx) = &ui.rx { if let Ok(f) = rx.try_recv() { ui.status_text = format!("错误：{}", String::from_utf8_lossy(&f.rgba)); } }
                        if let Some(st) = &ui.stream { st.stop.store(true, Ordering::SeqCst); }
                        ui.stream = None; ui.rx = None;
                        ui.invalidate_video();
                        InvalidateRect(hwnd, std::ptr::null(), 0);
                        return 0;
                    }
                    while let Some(rx) = &ui.rx {
                        match rx.try_recv() { Ok(f) => { if f.width > 0 { ui.status_text = format!("LIVE · {}×{} · 原画 H.264 · OpenH264 解码", f.width, f.height); ui.frame = Some(f); } }, Err(_) => break }
                    }
                    InvalidateRect(hwnd, std::ptr::null(), 0);
                    let title = format!("Bambu Deck · 局域网打印舱 · {}", if ui.stream.is_some() { &ui.status_text } else { "已暂停" });
                    SetWindowTextW(hwnd, wide(&title).as_ptr());
                    ui.invalidate_video();
                    return 0;
                }
                WM_TIMER => {
                    if ui.tray_exit.load(Ordering::SeqCst) {
                        if ui.fullscreen { ui.toggle_fullscreen(); }
                        ui.stop_camera();
                        let _ = Box::from_raw(ptr);
                        SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
                        DestroyWindow(hwnd);
                        PostQuitMessage(0);
                        return 0;
                    }
                    if ui.last_hud.elapsed().as_millis() >= 800 {
                        ui.last_hud = Instant::now();
                        ui.update_labels();
                        let title = format!("Bambu Deck · {} · {}", ui.active_title(), ui.status_text);
                        SetWindowTextW(hwnd, wide(&title).as_ptr());
                        ui.invalidate_video();
                        InvalidateRect(hwnd, std::ptr::null(), 0);
                    }
                    return 0;
                }
                WM_CLOSE => {
                    if ui.want_exit_on_close {
                        ui.stop_camera();
                        let _ = Box::from_raw(ptr);
                        SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
                        DestroyWindow(hwnd);
                        PostQuitMessage(0);
                    } else {
                        ui.stop_camera();
                        ShowWindow(hwnd, SW_HIDE);
                    }
                    return 0;
                }
                WM_DESTROY => { PostQuitMessage(0); return 0; }
                _ => {}
            }
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }
}

extern "system" fn video_wndproc(hwnd: HWND, msg: UINT, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    unsafe {
        let parent = winapi::um::winuser::GetParent(hwnd);
        let ptr = GetWindowLongPtrW(parent, GWLP_USERDATA) as *mut NativeUi;
        match msg {
            WM_ERASEBKGND => return 1,
            WM_PAINT => {
                let mut ps: PAINTSTRUCT = std::mem::zeroed();
                let hdc = BeginPaint(hwnd, &mut ps);
                let mut rc: RECT = std::mem::zeroed(); GetClientRect(hwnd, &mut rc);
                let (w, h) = (rc.right - rc.left, rc.bottom - rc.top);
                if !ptr.is_null() && w > 0 && h > 0 {
                    let ui = &*ptr;
                    let mem = CreateCompatibleDC(hdc);
                    let bmp = CreateCompatibleBitmap(hdc, w, h);
                    let old = SelectObject(mem, bmp as winapi::shared::windef::HGDIOBJ);
                    ui.draw_video(mem, w, h);
                    BitBlt(hdc, 0, 0, w, h, mem, 0, 0, SRCCOPY);
                    SelectObject(mem, old);
                    DeleteObject(bmp as winapi::shared::windef::HGDIOBJ);
                    DeleteDC(mem);
                } else { fill_rect(hdc, 0, 0, w, h, cr(7, 12, 9)); }
                EndPaint(hwnd, &ps);
                return 0;
            }
            WM_COMMAND => {
                if !parent.is_null() { PostMessageW(parent, WM_COMMAND, wparam, lparam); }
                return 0;
            }
            WM_DRAWITEM => {
                if !parent.is_null() { return SendMessageW(parent, WM_DRAWITEM, wparam, lparam); }
                return 0;
            }
            WM_LBUTTONDBLCLK => {
                if !ptr.is_null() { (*ptr).toggle_fullscreen(); }
                return 0;
            }
            _ => {}
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }
}

struct AddDialogState {
    done: bool,
    cancelled: bool,
    result: Option<PrinterConfig>,
    hwnd: HWND,
    parent: HWND,
    font: HFONT,
}

extern "system" fn add_dialog_proc(hwnd: HWND, msg: UINT, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    unsafe {
        if msg == WM_NCCREATE {
            let cs = lparam as *const CREATESTRUCTW;
            if !cs.is_null() { SetWindowLongPtrW(hwnd, GWLP_USERDATA, (*cs).lpCreateParams as isize); }
            return DefWindowProcW(hwnd, msg, wparam, lparam);
        }
        let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA) as *mut AddDialogState;
        if !ptr.is_null() {
            let st = &mut *ptr;
            match msg {
                WM_COMMAND => {
                    let id = (wparam & 0xFFFF) as i32;
                    if id == 9001 {
                        let get_t = |cid: i32| -> String {
                            let h = GetDlgItem(hwnd, cid); let n = GetWindowTextLengthW(h);
                            let mut b = vec![0u16; (n + 2) as usize];
                            let l = GetWindowTextW(h, b.as_mut_ptr(), n + 2);
                            String::from_utf16_lossy(&b[..l.max(0) as usize]).trim().to_string()
                        };
                        let ip = get_t(9011); let serial = get_t(9012); let code = get_t(9013);
                        let ok_ip = crate::config::valid_ipv4(&ip);
                        let ser = crate::config::normalize_serial(&serial);
                        let ok_code = code.len() >= 4;
                        if !ok_ip || ser.is_err() || !ok_code {
                            let m = if !ok_ip { "IP 地址格式不正确" } else if ser.is_err() { "序列号格式不正确（8–32位字母数字）" } else { "访问码至少 4 位" };
                            crate::state::log("Add dialog validation failed (input format)");
                            MessageBoxW(hwnd, wide(m).as_ptr(), wide("Bambu Deck").as_ptr(), MB_OK);
                            return 0;
                        }
                        let serial = ser.unwrap();
                        let name = format!("拓竹 {}", &serial[serial.len().saturating_sub(4)..]);
                        crate::state::log(&format!("Add dialog accepted serial={} ip={}", serial, ip));
                        st.result = Some(PrinterConfig { name, ip, serial, access_code: code, model: "H3C".into() });
                        st.done = true;
                        EnableWindow(st.parent, 1);
                        DestroyWindow(hwnd);
                        return 0;
                    } else if id == 9002 || id == winapi::um::winuser::IDCANCEL {
                        st.done = true; st.cancelled = true;
                        EnableWindow(st.parent, 1);
                        DestroyWindow(hwnd);
                        return 0;
                    }
                }
                WM_PAINT => {
                    let mut ps: PAINTSTRUCT = std::mem::zeroed();
                    let hdc = BeginPaint(hwnd, &mut ps);
                    fill_rect(hdc, 0, 0, 460, 340, cr(246, 249, 246));
                    draw_text(hdc, 24, 18, 400, 28, "接入局域网打印机（免云账号）", cr(20,30,24), st.font, DT_LEFT);
                    draw_text(hdc, 24, 70, 100, 26, "打印机 IP", cr(90,100,90), st.font_sm(), DT_LEFT);
                    draw_text(hdc, 24, 122, 100, 26, "序列号 SN", cr(90,100,90), st.font_sm(), DT_LEFT);
                    draw_text(hdc, 24, 174, 100, 26, "访问码", cr(90,100,90), st.font_sm(), DT_LEFT);
                    draw_text(hdc, 24, 218, 410, 44, "请在打印机屏幕「设置 → 仅局域网 → 访问码」查看。数据只保存在本机。此项不经过云端。", cr(120,130,120), st.font_sm(), DT_LEFT | DT_WORDBREAK);
                    EndPaint(hwnd, &ps);
                    return 0;
                }
                WM_CLOSE => {
                    st.done = true; st.cancelled = true;
                    EnableWindow(st.parent, 1);
                    DestroyWindow(hwnd);
                    return 0;
                }
                _ => {}
            }
        }
        DefWindowProcW(hwnd, msg, wparam, lparam)
    }
}

trait DlgFont { fn font_sm(&self) -> HFONT; }
impl DlgFont for AddDialogState { fn font_sm(&self) -> HFONT { self.font } }

fn open_add_dialog(parent: HWND, font: HFONT) -> Option<PrinterConfig> {
    unsafe {
        EnableWindow(parent, 0);
        let hinst = GetModuleHandleW(std::ptr::null());
        let cls = wide("BambuAddDialog");
        let mut wc: WNDCLASSW = std::mem::zeroed();
        wc.lpfnWndProc = Some(add_dialog_proc); wc.hInstance = hinst; wc.lpszClassName = cls.as_ptr();
        wc.hCursor = LoadCursorW(std::ptr::null_mut(), IDC_ARROW);
        RegisterClassW(&wc);
        let mut pr: RECT = std::mem::zeroed(); GetWindowRect(parent, &mut pr);
        let x = pr.left + ((pr.right - pr.left - 470) / 2).max(0);
        let y = pr.top + ((pr.bottom - pr.top - 360) / 2).max(0);
        let mut st = AddDialogState { done: false, cancelled: false, result: None, hwnd: 0 as HWND, parent, font };
        let hwnd = CreateWindowExW(0, cls.as_ptr(), wide("接入局域网打印机").as_ptr(),
            WS_POPUP | WS_CAPTION | WS_SYSMENU | WS_VISIBLE, x, y, 470, 360, parent, std::ptr::null_mut(), hinst, &mut st as *mut _ as *mut c_void);
        if hwnd.is_null() { EnableWindow(parent, 1); return None; }
        st.hwnd = hwnd;
        let mk_edit = |cid: i32, y: i32, hint: &str, pw: bool| -> HWND {
            let style = WS_CHILD | WS_TABSTOP | WS_BORDER | ES_AUTOHSCROLL as u32 | if pw { ES_PASSWORD as u32 } else { 0 };
            let e = CreateWindowExW(WS_EX_CLIENTEDGE, wide("EDIT").as_ptr(), wide(hint).as_ptr(), style, 130, y, 290, 28, hwnd, cid as *mut _, hinst, std::ptr::null_mut());
            SendMessageW(e, WM_SETFONT, font as WPARAM, 1);
            ShowWindow(e, SW_SHOW);
            e
        };
        let e1 = mk_edit(9011, 68, "例如 192.168.31.170", false);
        let e2 = mk_edit(9012, 120, "打印机序列号", false);
        let e3 = mk_edit(9013, 172, "访问码", true);
        for (id, text, is_ok) in [(9001, "确定接入", true), (9002, "取消", false)] {
            let b = CreateWindowExW(0, wide("BUTTON").as_ptr(), wide(text).as_ptr(),
                WS_CHILD | WS_TABSTOP, if is_ok { 140 } else { 260 }, 272, 110, 34, hwnd, id as *mut _, hinst, std::ptr::null_mut());
            SendMessageW(b, WM_SETFONT, font as WPARAM, 1);
            ShowWindow(b, SW_SHOW);
        }
        let _ = (e1, e2, e3);
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, &mut st as *mut _ as isize);
        SetFocus(GetDlgItem(hwnd, 9011).pipe_nonzero(e1));
        UpdateWindow(hwnd);
        let mut msg: MSG = std::mem::zeroed();
        while !st.done {
            if GetMessageW(&mut msg, std::ptr::null_mut(), 0, 0) <= 0 { break; }
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        EnableWindow(parent, 1);
        SetForegroundWindow(parent);
        st.result
    }
}
trait PipeN { fn pipe_nonzero(self, a: HWND) -> HWND; }
impl PipeN for HWND { fn pipe_nonzero(self, a: HWND) -> HWND { if self.is_null() { a } else { self } } }

pub fn show_existing_window() -> bool {
    unsafe {
        let hwnd = FindWindowW(wide("BambuDeckNativeWindow").as_ptr(), std::ptr::null());
        if hwnd.is_null() { return false; }
        PostMessageW(hwnd, WM_APP_SHOW, 0, 0);
        ShowWindow(hwnd, SW_SHOW);
        SetForegroundWindow(hwnd);
        true
    }
}

pub fn run_native_ui(cfg: PrinterConfig, state: Arc<AppState>, handle: tokio::runtime::Handle, tray_exit: Arc<AtomicBool>, exit_on_close: bool) -> bool {
    unsafe {
        let mut gdiplus_token: usize = 0;
        let input = gx::GdiplusStartupInput { gdiplus_version: 1, debug_event_callback: std::ptr::null_mut(), suppress_background_thread: 0, suppress_external_codecs: 0 };
        gx::GdiplusStartup(&mut gdiplus_token, &input, std::ptr::null_mut());
        let hinst = GetModuleHandleW(std::ptr::null());
        let vcls = wide("BambuVideoSurface");
        let mut vwc: WNDCLASSW = std::mem::zeroed();
        vwc.lpfnWndProc = Some(video_wndproc); vwc.hInstance = hinst; vwc.lpszClassName = vcls.as_ptr();
        vwc.style = CS_DBLCLKS; vwc.hCursor = LoadCursorW(std::ptr::null_mut(), IDC_ARROW);
        RegisterClassW(&vwc);

        let cls = wide("BambuDeckNativeWindow");
        let mut wc: WNDCLASSW = std::mem::zeroed();
        wc.lpfnWndProc = Some(main_wndproc); wc.hInstance = hinst; wc.lpszClassName = cls.as_ptr();
        wc.hCursor = LoadCursorW(std::ptr::null_mut(), IDC_ARROW);
        RegisterClassW(&wc);

        let ico_path = crate::config::data_dir().join("bambu.ico");
        if !ico_path.exists() { let _ = std::fs::write(&ico_path, include_bytes!("../bambu.ico")); }
        let hicon = winapi::um::winuser::LoadImageW(std::ptr::null_mut(), wide(ico_path.to_str().unwrap_or("")).as_ptr(), winapi::um::winuser::IMAGE_ICON, 32, 32, winapi::um::winuser::LR_LOADFROMFILE) as winapi::shared::windef::HICON;
        if !hicon.is_null() { wc.hIcon = hicon; }
        RegisterClassW(&wc);
        let hwnd = CreateWindowExW(0, cls.as_ptr(), wide("Bambu Deck · 局域网打印舱").as_ptr(),
            WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, CW_USEDEFAULT, CW_USEDEFAULT, 1440, 920,
            std::ptr::null_mut(), std::ptr::null_mut(), hinst, std::ptr::null_mut());
        if hwnd.is_null() { return false; }

        let video = CreateWindowExW(0, vcls.as_ptr(), std::ptr::null(), WS_CHILD | WS_VISIBLE | WS_CLIPCHILDREN,
            232, 86, 640, 420, hwnd, std::ptr::null_mut(), hinst, std::ptr::null_mut());

        let font_sm = CreateFontW(15, 0, 0, 0, FW_NORMAL as i32, 0, 0, 0, 1, 0, 0, 5, 0, wide("Microsoft YaHei").as_ptr());
        let font = CreateFontW(17, 0, 0, 0, FW_NORMAL as i32, 0, 0, 0, 1, 0, 0, 5, 0, wide("Microsoft YaHei").as_ptr());
        let font_md = CreateFontW(19, 0, 0, 0, FW_BOLD as i32, 0, 0, 0, 1, 0, 0, 5, 0, wide("Microsoft YaHei").as_ptr());
        let font_big = CreateFontW(24, 0, 0, 0, FW_BOLD as i32, 0, 0, 0, 1, 0, 0, 5, 0, wide("Microsoft YaHei").as_ptr());
        let font_num = CreateFontW(30, 0, 0, 0, FW_BOLD as i32, 0, 0, 0, 1, 0, 0, 5, 0, wide("Microsoft YaHei").as_ptr());

        make_button(hwnd, B_THEME, hinst, font_sm, "深色");
        make_button(hwnd, B_ADD, hinst, font_sm, "接入打印机");
        make_button(hwnd, B_REFRESH, hinst, font_sm, "刷新");
        for i in 0..5 { make_button(hwnd, B_PRINTER_0 + i, hinst, font_sm, "打印机"); }
        make_button(hwnd, B_PAUSE_PRINT, hinst, font_sm, "暂停打印");
        make_button(hwnd, B_LIGHT, hinst, font_sm, "舱内灯");
        make_button(hwnd, B_SPD1, hinst, font_sm, "静音");
        make_button(hwnd, B_SPD2, hinst, font_sm, "标准");
        make_button(hwnd, B_SPD3, hinst, font_sm, "运动");

        make_button(video, B_CAM1, hinst, font_sm, "舱内摄像头");
        make_button(video, B_CAM2, hinst, font_sm, "俯视摄像头");
        make_button(video, B_PLAY, hinst, font_sm, "");
        make_button(video, B_SNAP, hinst, font_sm, "截图");
        make_button(video, B_RECONN, hinst, font_sm, "重连");
        make_button(video, B_FULL, hinst, font_sm, "全屏");

        let mut ui = Box::new(NativeUi {
            hwnd, video_hwnd: video, state, handle, font_sm, font, font_md, font_big, font_num, theme: light_theme(),
            fullscreen: false, active_serial: cfg.serial.clone(), stream: None, rx: None, frame: None, poster: None,
            status_text: if cfg.serial.is_empty() { "尚未接入打印机：请点击右上角「接入打印机」".into() } else { "点击左下角绿色圆键开始播放（首页不自动播放）".into() },
            tray_exit, saved_rect: None, last_hud: Instant::now(), want_exit_on_close: exit_on_close,
        });
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, &mut *ui as *mut NativeUi as isize);
        ui.layout();
        ShowWindow(hwnd, SW_SHOW);
        SetForegroundWindow(hwnd);
        UpdateWindow(hwnd);
        SetTimer(hwnd, 1, 250, None);

        let mut msg: MSG = std::mem::zeroed();
        loop {
            while PeekMessageW(&mut msg, std::ptr::null_mut(), 0, 0, PM_REMOVE) != 0 {
                if msg.message == WM_QUIT {
                    ui.stop_camera();
                    for f in [font_sm, font, font_md, font_big, font_num] { DeleteObject(f as winapi::shared::windef::HGDIOBJ); }
                    gx::GdiplusShutdown(gdiplus_token);
                    return true;
                }
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
            std::thread::sleep(Duration::from_millis(12));
        }
    }
}
