//! Native Windows notification-area tray (Shell_NotifyIconW), no pystray/Pillow.
//! Ported from bambu_deck/server.py::_start_tray for the Rust lean backend.
#![cfg(windows)]

use std::ffi::OsStr;
use std::os::windows::ffi::OsStrExt;
use std::ptr;
use std::sync::{mpsc, Arc};
use std::thread::{self, JoinHandle};

use winapi::shared::minwindef::{FALSE, LPARAM, UINT, WPARAM};
use winapi::shared::windef::{HICON, HWND, HMENU, POINT};
use winapi::um::libloaderapi::GetModuleHandleW;
use winapi::um::shellapi::{Shell_NotifyIconW, ShellExecuteW, NOTIFYICONDATAW, NIM_ADD, NIM_DELETE, NIF_ICON, NIF_MESSAGE, NIF_TIP};
use winapi::um::winuser::{
    AppendMenuW, CreatePopupMenu, CreateWindowExW, DefWindowProcW, DestroyIcon, DestroyMenu,
    DispatchMessageW, GetCursorPos, GetMessageW, GetWindowLongPtrW, LoadImageW, PostMessageW,
    PostQuitMessage, RegisterClassW, SetForegroundWindow, SetWindowLongPtrW, TrackPopupMenu,
    TranslateMessage, WNDCLASSW, MSG, WM_COMMAND, WM_CLOSE, WM_LBUTTONDBLCLK, WM_LBUTTONUP,
    WM_RBUTTONUP, WM_USER,
};

const WM_USER_TRAY: UINT = WM_USER + 1;
const GWLP_USERDATA: i32 = -21;
const IMAGE_ICO: UINT = 1;
const LR_LOADFROMFILE: UINT = 0x0010;
const MF_STRING: UINT = 0x0000;
const TPM_RIGHTBUTTON: UINT = 0x0002;
const TPM_RETURNCMD: UINT = 0x0100;
const SW_SHOWNORMAL: i32 = 1;

fn wide(s: &str) -> Vec<u16> {
    OsStr::new(s).encode_wide().chain(std::iter::once(0)).collect()
}

struct TrayState {
    on_open: Arc<dyn Fn() + Send + Sync>,
    on_exit: Arc<dyn Fn() + Send + Sync>,
}

pub struct TrayHandle {
    hwnd: isize,
    icon: isize,
    thread: Option<JoinHandle<()>>,
}

impl TrayHandle {
    pub fn stop(&mut self) {
        if self.hwnd != 0 {
            unsafe {
                PostMessageW(self.hwnd as HWND, WM_CLOSE, 0, 0);
            }
        }
        if let Some(t) = self.thread.take() { let _ = t.join(); }
    }
}

extern "system" fn wndproc(hwnd: HWND, msg: UINT, wparam: WPARAM, lparam: LPARAM) -> isize {
    if msg == WM_USER_TRAY {
        let low = (lparam & 0xFFFF) as UINT;
        if low == WM_LBUTTONUP || low == WM_LBUTTONDBLCLK {
            if let Some(state) = unsafe { state_from_hwnd(hwnd) } {
                (state.on_open)();
            }
            return 0;
        }
        if low == WM_RBUTTONUP {
            show_menu(hwnd);
            return 0;
        }
        return 0;
    }
    if msg == WM_COMMAND {
        match (wparam & 0xFFFF) as UINT {
            1 => {
                if let Some(state) = unsafe { state_from_hwnd(hwnd) } {
                    (state.on_open)();
                }
            }
            2 => open_log(),
            3 => {
                if let Some(state) = unsafe { state_from_hwnd(hwnd) } {
                    (state.on_exit)();
                }
            }
            _ => {}
        }
        return 0;
    }
    if msg == WM_CLOSE {
        unsafe {
            let mut nid: NOTIFYICONDATAW = std::mem::zeroed();
            nid.cbSize = std::mem::size_of::<NOTIFYICONDATAW>() as u32;
            nid.hWnd = hwnd;
            nid.uID = 1;
            Shell_NotifyIconW(NIM_DELETE, &mut nid);
            PostQuitMessage(0);
        }
        return 0;
    }
    unsafe { DefWindowProcW(hwnd, msg, wparam, lparam) }
}

unsafe fn state_from_hwnd(hwnd: HWND) -> Option<&'static TrayState> {
    let ptr = GetWindowLongPtrW(hwnd, GWLP_USERDATA);
    if ptr == 0 {
        None
    } else {
        Some(&*(ptr as *const TrayState))
    }
}

fn show_menu(hwnd: HWND) {
    unsafe {
        let mut pt: POINT = std::mem::zeroed();
        if GetCursorPos(&mut pt) == FALSE {
            return;
        }
        let menu: HMENU = CreatePopupMenu();
        if menu.is_null() {
            return;
        }
        AppendMenuW(menu, MF_STRING, 1, wide("打开监控台").as_ptr());
        AppendMenuW(menu, MF_STRING, 2, wide("查看运行日志").as_ptr());
        AppendMenuW(menu, MF_STRING, 3, wide("退出 BambuMonitor").as_ptr());
        SetForegroundWindow(hwnd);
        let cmd = TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, ptr::null_mut());
        DestroyMenu(menu);
        if cmd > 0 {
            PostMessageW(hwnd, WM_COMMAND, cmd as WPARAM, 0);
        }
    }
}

fn open_log() {
    let local = std::env::var("LOCALAPPDATA").unwrap_or_default();
    let profile = std::env::var("BAMBU_PROFILE").unwrap_or_default();
    let mut candidates = Vec::new();
    if profile == "configured" || profile == "clean" {
        candidates.push(format!("{}\\BambuDeckMonitor\\{}\\bambu-monitor.log", local, profile));
    } else {
        candidates.push(format!("{}\\BambuDeckMonitor\\configured\\bambu-monitor.log", local));
        candidates.push(format!("{}\\BambuDeckMonitor\\clean\\bambu-monitor.log", local));
        candidates.push(format!("{}\\BambuDeckMonitor\\bambu-monitor.log", local));
    }
    let path = candidates.into_iter().find(|p| std::path::Path::new(p).is_file());
    let target = path.unwrap_or_else(|| format!("{}\\BambuDeckMonitor", local));
    unsafe {
        ShellExecuteW(
            ptr::null_mut(),
            wide("open").as_ptr(),
            wide(&target).as_ptr(),
            ptr::null(),
            ptr::null(),
            SW_SHOWNORMAL,
        );
    }
}

pub fn start_tray(
    icon_path: &str,
    on_open: Arc<dyn Fn() + Send + Sync>,
    on_exit: Arc<dyn Fn() + Send + Sync>,
) -> Result<TrayHandle, String> {
    let state = Arc::new(TrayState { on_open, on_exit });
    let (tx, rx) = mpsc::channel::<Result<(isize, isize), String>>();
    let icon_path = icon_path.to_string();

    let thread = thread::Builder::new()
        .name("native-tray".into())
        .spawn(move || {
            unsafe {
                let hinst = GetModuleHandleW(ptr::null());
                let cls_name = wide("BambuDeckNativeTray");
                let mut cls: WNDCLASSW = std::mem::zeroed();
                cls.lpfnWndProc = Some(wndproc);
                cls.hInstance = hinst;
                cls.lpszClassName = cls_name.as_ptr();
                RegisterClassW(&mut cls);

                let hwnd = CreateWindowExW(
                    0,
                    cls_name.as_ptr(),
                    wide("Bambu Deck Tray").as_ptr(),
                    0,
                    0, 0, 0, 0,
                    ptr::null_mut(),
                    ptr::null_mut(),
                    hinst,
                    ptr::null_mut(),
                );
                if hwnd.is_null() {
                    let _ = tx.send(Err("CreateWindowExW failed".into()));
                    return;
                }
                let hicon: HICON = LoadImageW(
                    ptr::null_mut(),
                    wide(&icon_path).as_ptr(),
                    IMAGE_ICO,
                    0,
                    0,
                    LR_LOADFROMFILE,
                ) as HICON;
                if hicon.is_null() {
                    let _ = tx.send(Err(format!("LoadImageW failed: {}", icon_path)));
                    return;
                }
                let mut nid: NOTIFYICONDATAW = std::mem::zeroed();
                nid.cbSize = std::mem::size_of::<NOTIFYICONDATAW>() as u32;
                nid.hWnd = hwnd;
                nid.uID = 1;
                nid.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
                nid.uCallbackMessage = WM_USER_TRAY;
                nid.hIcon = hicon;
                for (i, c) in "Bambu Deck · 局域网打印监控".encode_utf16().enumerate() {
                    if i >= 127 { break; }
                    nid.szTip[i] = c;
                }
                if Shell_NotifyIconW(NIM_ADD, &mut nid) == FALSE {
                    DestroyIcon(hicon);
                    let _ = tx.send(Err("Shell_NotifyIconW(NIM_ADD) failed".into()));
                    return;
                }
                let state_ptr = Arc::into_raw(Arc::clone(&state)) as isize;
                SetWindowLongPtrW(hwnd, GWLP_USERDATA, state_ptr);
                let _ = tx.send(Ok((hwnd as isize, hicon as isize)));

                let mut msg: MSG = std::mem::zeroed();
                while GetMessageW(&mut msg, ptr::null_mut(), 0, 0) > 0 {
                    TranslateMessage(&msg);
                    DispatchMessageW(&msg);
                }
                let stored = GetWindowLongPtrW(hwnd, GWLP_USERDATA);
                if stored != 0 {
                    SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
                    drop(Arc::from_raw(stored as *const TrayState));
                }
                DestroyIcon(hicon);
            }
        })
        .map_err(|e| e.to_string())?;

    match rx.recv() {
        Ok(Ok((hwnd, icon))) => Ok(TrayHandle { hwnd, icon, thread: Some(thread) }),
        Ok(Err(e)) => { let _ = thread.join(); Err(e) }
        Err(e) => Err(format!("tray init channel closed: {}", e)),
    }
}
