// GDI+ via runtime dynamic loading of gdiplus.dll (always present on Windows; no import lib needed).
#![allow(non_snake_case, dead_code)]
use std::ffi::c_void;
use std::sync::OnceLock;
use winapi::shared::windef::HDC;

pub type GpStatus = i32;
pub type GpGraphics = *mut c_void;
pub type GpBrush = *mut c_void;
pub type GpPen = *mut c_void;
pub type GpPath = *mut c_void;
pub type GpImage = *mut c_void;
pub type GpBitmap = *mut c_void;
pub type Real = f32;
pub type ULONG = u32;
pub type UINT = u32;
pub type BOOL = i32;
pub type INT_MODE = i32;

#[repr(C)]
pub struct GdiplusStartupInput {
    pub gdiplus_version: UINT,
    pub debug_event_callback: *mut c_void,
    pub suppress_background_thread: BOOL,
    pub suppress_external_codecs: BOOL,
}
#[repr(C)]
#[derive(Clone, Copy)]
pub struct PointF { pub x: Real, pub y: Real }

pub const SMOOTH_ANTI: INT_MODE = 2;
pub const INTERP_HQ_BICUBIC: INT_MODE = 7;
pub const COMPOSIT_HQ: INT_MODE = 2;
pub const PIXELOFF_HALF: INT_MODE = 2;
pub const FILL_WINDING: INT_MODE = 0;
pub const UNIT_PIXEL: INT_MODE = 2;
pub const WRAP_TILE: INT_MODE = 0;
pub const PIXEL_FMT_32ARGB: INT_MODE = 0x26200A;
pub const CLIP_REPLACE: INT_MODE = 0;

type PStartup = unsafe extern "system" fn(*mut usize, *const GdiplusStartupInput, *mut c_void) -> GpStatus;
type PShutdown = unsafe extern "system" fn(usize);
type PCreateFromHDC = unsafe extern "system" fn(HDC, *mut GpGraphics) -> GpStatus;
type PDelGraphics = unsafe extern "system" fn(GpGraphics) -> GpStatus;
type PSetMode = unsafe extern "system" fn(GpGraphics, INT_MODE) -> GpStatus;
type PCreateSolid = unsafe extern "system" fn(ULONG, *mut GpBrush) -> GpStatus;
type PDelBrush = unsafe extern "system" fn(GpBrush) -> GpStatus;
type PCreateLine = unsafe extern "system" fn(*const PointF, *const PointF, ULONG, ULONG, INT_MODE, *mut GpBrush) -> GpStatus;
type PSetGamma = unsafe extern "system" fn(GpBrush, BOOL) -> GpStatus;
type PCreatePen = unsafe extern "system" fn(ULONG, Real, INT_MODE, *mut GpPen) -> GpStatus;
type PDelPen = unsafe extern "system" fn(GpPen) -> GpStatus;
type PCreatePath = unsafe extern "system" fn(INT_MODE, *mut GpPath) -> GpStatus;
type PDelPath = unsafe extern "system" fn(GpPath) -> GpStatus;
type PAddArc = unsafe extern "system" fn(GpPath, Real, Real, Real, Real, Real, Real) -> GpStatus;
type PAddClose = unsafe extern "system" fn(GpPath) -> GpStatus;
type PAddEllipse = unsafe extern "system" fn(GpPath, Real, Real, Real, Real) -> GpStatus;
type PAddLine = unsafe extern "system" fn(GpPath, Real, Real, Real, Real) -> GpStatus;
type PFillRect = unsafe extern "system" fn(GpGraphics, GpBrush, Real, Real, Real, Real) -> GpStatus;
type PFillEllipse = unsafe extern "system" fn(GpGraphics, GpBrush, Real, Real, Real, Real) -> GpStatus;
type PFillPath = unsafe extern "system" fn(GpGraphics, GpBrush, GpPath) -> GpStatus;
type PDrawPath = unsafe extern "system" fn(GpGraphics, GpPen, GpPath) -> GpStatus;
type PDrawLine = unsafe extern "system" fn(GpGraphics, GpPen, Real, Real, Real, Real) -> GpStatus;
type PSetClip = unsafe extern "system" fn(GpGraphics, GpPath, INT_MODE) -> GpStatus;
type PResetClip = unsafe extern "system" fn(GpGraphics) -> GpStatus;
type PCreateBmp = unsafe extern "system" fn(INT_MODE, INT_MODE, INT_MODE, INT_MODE, *mut u8, *mut GpBitmap) -> GpStatus;
type PDisposeImg = unsafe extern "system" fn(GpImage) -> GpStatus;
type PDrawImg = unsafe extern "system" fn(GpGraphics, GpImage, Real, Real, Real, Real, Real, Real, Real, Real, INT_MODE, *mut c_void, *mut c_void, *mut c_void) -> GpStatus;

struct Api {
    startup: PStartup, shutdown: PShutdown,
    create_from_hdc: PCreateFromHDC, del_graphics: PDelGraphics,
    set_smooth: PSetMode, set_interp: PSetMode, set_comp: PSetMode, set_pixoff: PSetMode,
    create_solid: PCreateSolid, del_brush: PDelBrush, create_line: PCreateLine, set_gamma: PSetGamma,
    create_pen: PCreatePen, del_pen: PDelPen,
    create_path: PCreatePath, del_path: PDelPath, add_arc: PAddArc, add_close: PAddClose, add_ellipse: PAddEllipse, add_line: PAddLine,
    fill_rect: PFillRect, fill_ellipse: PFillEllipse, fill_path: PFillPath, draw_path: PDrawPath, draw_line: PDrawLine,
    set_clip: PSetClip, reset_clip: PResetClip,
    create_bmp: PCreateBmp, dispose_img: PDisposeImg, draw_img: PDrawImg,
}

static API: OnceLock<Option<Api>> = OnceLock::new();

fn load() -> Option<Api> {
    use winapi::um::libloaderapi::{GetModuleHandleW, GetProcAddress, LoadLibraryW};
    let name: Vec<u16> = "gdiplus.dll".encode_utf16().chain(std::iter::once(0)).collect();
    let h = unsafe { LoadLibraryW(name.as_ptr()) };
    if h.is_null() { return None; }
    let sys = std::env::var("SystemRoot").unwrap_or_else(|_| r"C:\Windows".into());
    let full: Vec<u16> = format!("{}\\System32\\gdiplus.dll", sys).encode_utf16().chain(std::iter::once(0)).collect();
    let h2 = unsafe { GetModuleHandleW(full.as_ptr()) };
    let h = if !h2.is_null() { h2 } else { h };
    macro_rules! p { ($n:expr, $t:ty) => {{
        let mut a: Vec<i8> = $n.bytes().map(|c| c as i8).collect(); a.push(0);
        let f = unsafe { GetProcAddress(h, a.as_ptr()) };
        if f.is_null() { return None; }
        unsafe { std::mem::transmute::<*mut c_void, $t>(f as *mut c_void) }
    }}; }
    Some(Api {
        startup: p!("GdiplusStartup", PStartup), shutdown: p!("GdiplusShutdown", PShutdown),
        create_from_hdc: p!("GdipCreateFromHDC", PCreateFromHDC), del_graphics: p!("GdipDeleteGraphics", PDelGraphics),
        set_smooth: p!("GdipSetSmoothingMode", PSetMode), set_interp: p!("GdipSetInterpolationMode", PSetMode),
        set_comp: p!("GdipSetCompositingQuality", PSetMode), set_pixoff: p!("GdipSetPixelOffsetMode", PSetMode),
        create_solid: p!("GdipCreateSolidFill", PCreateSolid), del_brush: p!("GdipDeleteBrush", PDelBrush),
        create_line: p!("GdipCreateLineBrush", PCreateLine), set_gamma: p!("GdipSetLineGammaCorrection", PSetGamma),
        create_pen: p!("GdipCreatePen1", PCreatePen), del_pen: p!("GdipDeletePen", PDelPen),
        create_path: p!("GdipCreatePath", PCreatePath), del_path: p!("GdipDeletePath", PDelPath),
        add_arc: p!("GdipAddPathArc", PAddArc), add_close: p!("GdipClosePathFigure", PAddClose),
        add_ellipse: p!("GdipAddPathEllipse", PAddEllipse), add_line: p!("GdipAddPathLine", PAddLine),
        fill_rect: p!("GdipFillRectangle", PFillRect), fill_ellipse: p!("GdipFillEllipse", PFillEllipse),
        fill_path: p!("GdipFillPath", PFillPath), draw_path: p!("GdipDrawPath", PDrawPath), draw_line: p!("GdipDrawLine", PDrawLine),
        set_clip: p!("GdipSetClipPath", PSetClip), reset_clip: p!("GdipResetClip", PResetClip),
        create_bmp: p!("GdipCreateBitmapFromScan0", PCreateBmp), dispose_img: p!("GdipDisposeImage", PDisposeImg),
        draw_img: p!("GdipDrawImageRectRect", PDrawImg),
    })
}

pub fn api() -> &'static Api { API.get_or_init(load).as_ref().expect("gdiplus.dll unavailable") }

// Free functions used by native_ui.rs
pub unsafe fn GdiplusStartup(token: *mut usize, input: *const GdiplusStartupInput, out: *mut c_void) -> GpStatus { (api().startup)(token, input, out) }
pub unsafe fn GdiplusShutdown(token: usize) { (api().shutdown)(token) }
pub unsafe fn GdipDrawLine(g: GpGraphics, pen: GpPen, x1: Real, y1: Real, x2: Real, y2: Real) -> GpStatus { (api().draw_line)(g, pen, x1, y1, x2, y2) }
pub unsafe fn GdipAddPathLine(p: GpPath, x1: Real, y1: Real, x2: Real, y2: Real) -> GpStatus { (api().add_line)(p, x1, y1, x2, y2) }
pub unsafe fn GdipAddPathCloseFigure(p: GpPath) -> GpStatus { (api().add_close)(p) }
pub unsafe fn GdipFillPath(g: GpGraphics, b: GpBrush, p: GpPath) -> GpStatus { (api().fill_path)(g, b, p) }

pub fn argb_from_cr(c: u32, a: u8) -> u32 {
    let r = (c & 0xFF) as u32; let g = ((c >> 8) & 0xFF) as u32; let b = ((c >> 16) & 0xFF) as u32;
    ((a as u32) << 24) | (r << 16) | (g << 8) | b
}
pub fn rgb(r: u8, g: u8, b: u8, a: u8) -> u32 { ((a as u32) << 24) | ((r as u32) << 16) | ((g as u32) << 8) | (b as u32) }
pub fn lighten(c: u32, amt: i32) -> u32 {
    let mut r = ((c >> 16) & 0xFF) as i32 + amt; let mut g = ((c >> 8) & 0xFF) as i32 + amt; let mut b = (c & 0xFF) as i32 + amt;
    r = r.clamp(0,255); g = g.clamp(0,255); b = b.clamp(0,255);
    ((c >> 24) << 24) | ((r as u32) << 16) | ((g as u32) << 8) | (b as u32)
}
pub fn with_alpha(c: u32, a: u8) -> u32 { (c & 0x00FFFFFF) | ((a as u32) << 24) }

pub struct Brush(GpBrush);
impl Brush {
    pub fn solid(color: u32) -> Brush { unsafe { let mut b: GpBrush = std::ptr::null_mut(); (api().create_solid)(color, &mut b); Brush(b) } }
    pub fn linear(x1: Real, y1: Real, x2: Real, y2: Real, c1: u32, c2: u32) -> Brush {
        unsafe { let p1 = PointF { x: x1, y: y1 }; let p2 = PointF { x: x2, y: y2 }; let mut b: GpBrush = std::ptr::null_mut();
            if (api().create_line)(&p1, &p2, c1, c2, WRAP_TILE, &mut b) == 0 { (api().set_gamma)(b, 1); } Brush(b) }
    }
    pub fn ptr(&self) -> GpBrush { self.0 }
}
impl Drop for Brush { fn drop(&mut self) { unsafe { (api().del_brush)(self.0); } } }

pub struct Pen(GpPen);
impl Pen {
    pub fn new(color: u32, width: Real) -> Pen { unsafe { let mut p: GpPen = std::ptr::null_mut(); (api().create_pen)(color, width, UNIT_PIXEL, &mut p); Pen(p) } }
    pub fn ptr(&self) -> GpPen { self.0 }
}
impl Drop for Pen { fn drop(&mut self) { unsafe { (api().del_pen)(self.0); } } }

pub struct Path(GpPath);
impl Path {
    pub fn new() -> Path { unsafe { let mut p: GpPath = std::ptr::null_mut(); (api().create_path)(FILL_WINDING, &mut p); Path(p) } }
    pub fn rounded(x: Real, y: Real, w: Real, h: Real, r: Real) -> Path {
        let p = Path::new(); unsafe { let r = r.min(w/2.0).min(h/2.0);
            (api().add_arc)(p.0, x, y, r*2.0, r*2.0, 180.0, 90.0);
            (api().add_arc)(p.0, x+w-r*2.0, y, r*2.0, r*2.0, 270.0, 90.0);
            (api().add_arc)(p.0, x+w-r*2.0, y+h-r*2.0, r*2.0, r*2.0, 0.0, 90.0);
            (api().add_arc)(p.0, x, y+h-r*2.0, r*2.0, r*2.0, 90.0, 90.0);
            (api().add_close)(p.0); } p
    }
    pub fn ptr(&self) -> GpPath { self.0 }
}
impl Drop for Path { fn drop(&mut self) { unsafe { (api().del_path)(self.0); } } }

pub struct G { pub g: GpGraphics }
impl G {
    pub fn from_hdc(hdc: HDC) -> G {
        unsafe { let mut g: GpGraphics = std::ptr::null_mut(); (api().create_from_hdc)(hdc, &mut g);
            (api().set_smooth)(g, SMOOTH_ANTI); (api().set_interp)(g, INTERP_HQ_BICUBIC); (api().set_comp)(g, COMPOSIT_HQ); (api().set_pixoff)(g, PIXELOFF_HALF);
            G { g } }
    }
    pub fn fill(&self, b: &Brush, x: Real, y: Real, w: Real, h: Real) { unsafe { (api().fill_rect)(self.g, b.ptr(), x, y, w, h); } }
    pub fn fill_rrect(&self, b: &Brush, x: Real, y: Real, w: Real, h: Real, r: Real) { let p = Path::rounded(x,y,w,h,r); unsafe { (api().fill_path)(self.g, b.ptr(), p.ptr()); } }
    pub fn stroke_rrect(&self, pen: &Pen, x: Real, y: Real, w: Real, h: Real, r: Real) { let p = Path::rounded(x,y,w,h,r); unsafe { (api().draw_path)(self.g, pen.ptr(), p.ptr()); } }
    pub fn fill_circle(&self, b: &Brush, cx: Real, cy: Real, r: Real) { unsafe { (api().fill_ellipse)(self.g, b.ptr(), cx-r, cy-r, r*2.0, r*2.0); } }
    pub fn clip_rounded(&self, x: Real, y: Real, w: Real, h: Real, r: Real) { let p = Path::rounded(x,y,w,h,r); unsafe { (api().set_clip)(self.g, p.ptr(), CLIP_REPLACE); } }
    pub fn reset_clip(&self) { unsafe { (api().reset_clip)(self.g); } }
    pub fn shadow(&self, x: Real, y: Real, w: Real, h: Real, r: Real, strength: u8) {
        for i in 1..=4i32 { let a = (strength as i32 / i).max(2) as u8; let b = Brush::solid(rgb(18,28,22, a)); let off = i as f32 * 1.5;
            self.fill_rrect(&b, x - off*0.5, y + off, w + off, h + off*1.3, r + off); }
    }
    pub fn draw_bgra(&self, buf: &mut [u8], fw: i32, fh: i32, dx: Real, dy: Real, dw: Real, dh: Real) {
        unsafe { let stride = fw * 4; let mut bmp: GpBitmap = std::ptr::null_mut();
            if (api().create_bmp)(fw, fh, stride, PIXEL_FMT_32ARGB, buf.as_mut_ptr(), &mut bmp) == 0 && !bmp.is_null() {
                (api().draw_img)(self.g, bmp as GpImage, dx, dy, dw, dh, 0.0, 0.0, fw as Real, fh as Real, UNIT_PIXEL, std::ptr::null_mut(), std::ptr::null_mut(), std::ptr::null_mut());
                (api().dispose_img)(bmp as GpImage);
            } }
    }
}
impl Drop for G { fn drop(&mut self) { unsafe { (api().del_graphics)(self.g); } } }
