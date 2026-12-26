"""HTTP API, native-feeling web shell and streaming endpoints."""
from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import select
import shutil
import socket
import struct
import sys
import threading
import time
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .app import App, DEFAULT_BASE_DIR
from .control import ControlError
from .media import validate_push_url
from .rtsp_live import RtspError
from .util import configure_logging, console_print, detect_hwaccel, discover, find_ffmpeg, hwaccel_reason, log, rotate_log

STATIC_TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webmanifest": "application/manifest+json; charset=utf-8", ".json": "application/json; charset=utf-8",
    ".ico": "image/x-icon", ".woff2": "font/woff2",
}
CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self'; connect-src 'self'; font-src 'self'; media-src 'self' blob:; "
       "frame-ancestors 'self'; base-uri 'none'; form-action 'self'")
HLS_PATH = re.compile(r"^/api/live/hls/([A-Za-z0-9]+)/(index\.m3u8|seg_\d{5}\.ts)$")


class Handler(BaseHTTPRequestHandler):
    app: App = None
    protocol_version = "HTTP/1.1"
    server_version = "BambuDeck/" + __version__

    # -- output helpers ----------------------------------------------------
    def _base_headers(self, content_type: str, length: int, cache: str = "no-store") -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")

    def send_json(self, obj, code: int = 200, extra: dict | None = None) -> None:
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
        self.send_response(code)
        self._base_headers("application/json; charset=utf-8", len(body))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, message: str, code: int = 400) -> None:
        self.send_json({"error": message}, code)

    def read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 64 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ValueError(f"请求 JSON 无效：{exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("请求 JSON 必须是对象")
        return data

    def log_message(self, fmt, *args) -> None:
        pass

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _cross_site(self) -> bool:
        """Reject browser requests coming from another site (CSRF guard, not a login)."""
        origin = self.headers.get("Origin")
        host = (self.headers.get("Host") or "").lower()
        if origin:
            try:
                parsed = urlparse(origin)
                if not parsed.netloc or parsed.netloc.lower() != host:
                    return True
            except ValueError:
                return True
        if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
            return True
        return False

    # -- GET ---------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        try:
            if path in ("/", "/index.html", "/modern", "/modern/", "/modern/index.html"):
                # v3.4: modern is the ONLY console; /modern stays as a bookmark-compatible alias.
                self._serve_static_file("index.html", html=True)
            elif path in ("/tutorial", "/tutorial.html", "/docs"):
                self._serve_static_file("tutorial.html", html=True)
            elif path in ("/api/docs", "/api/docs/"):
                self._serve_static_file("api-docs.html", html=True)
            elif path.startswith("/api/"):
                self._get_api(path, query)
            else:
                self._serve_static_file(unquote(path.lstrip("/")), html=False)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except Exception as exc:  # noqa: BLE001
            log(f"HTTP GET {path} 异常：{exc!r}")
            try:
                self.send_error_json("服务器内部错误", 500)
            except OSError:
                pass

    def _get_api(self, path: str, query: dict) -> None:
        app = self.app
        if path == "/api/state":
            self.send_json(app.state())
        elif path == "/api/health":
            self.send_json({"ok": True, "version": __version__, "lan_only": True, "profile": os.environ.get("BAMBU_PROFILE", "")})
        elif path == "/api/printers":
            self.send_json({"printers": app.public_printers()})
        elif path == "/api/features":
            self.send_json({"features": dict(app.features)})
        elif path == "/api/discover":
            try:
                timeout = float((query.get("timeout") or ["3.5"])[0])
            except ValueError:
                self.send_error_json("timeout 参数无效", 400)
                return
            try:
                devices = app.discover(timeout, sweep=True)
            except RuntimeError as exc:
                self.send_error_json(str(exc), 500)
                return
            self.send_json({"devices": devices})
        elif path == "/api/camera/frame":
            self._serve_frame(query)
        elif path == "/api/camera/stream":
            self._serve_stream(query)
        elif path == "/api/camera/original":
            self._serve_original(query)
        elif path == "/api/camera/native":
            self._serve_native_camera(query)
        elif HLS_PATH.match(path):
            self._serve_hls(path)
        else:
            self.send_error_json("接口不存在", 404)

    def _serve_static_file(self, rel: str, html: bool = False) -> None:
        if "\\" in rel or rel.startswith("/") or ".." in rel.split("/") or "\x00" in rel:
            self.send_error_json("资源不存在", 404)
            return
        web_dir = (self.app.base_dir / "web").resolve()
        target = (web_dir / rel).resolve()
        try:
            target.relative_to(web_dir)
        except ValueError:
            self.send_error_json("资源不存在", 404)
            return
        suffix = target.suffix.lower()
        if not target.is_file() or suffix not in STATIC_TYPES:
            self.send_error_json("资源不存在", 404)
            return
        try:
            body = target.read_bytes()
        except OSError:
            self.send_error_json("资源不存在", 404)
            return
        self.send_response(200)
        self._base_headers(STATIC_TYPES[suffix], len(body), cache="no-cache")
        if html:
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
        if rel.endswith(".webmanifest"):
            self.send_header("Content-Type", STATIC_TYPES[suffix])
        self.end_headers()
        self.wfile.write(body)

    # -- POST --------------------------------------------------------------
    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            if self._cross_site():
                self.send_error_json("已拒绝跨站请求：仅允许本机界面或同源 API 调用", 403)
                return
            data = self.read_json()
            app = self.app
            if path == "/api/client-error":
                log(f"[前端] {str(data.get('message', ''))[:300]} ({str(data.get('source', ''))[:80]}:{data.get('line', '?')})")
                self.send_json({"ok": True})
            elif path == "/api/features":
                self.send_json({"features": app.set_features(data)})
            elif path == "/api/printers":
                if app.demo:
                    self.send_error_json("演示模式不支持添加打印机", 400)
                    return
                try:
                    snapshot = app.add_printer(data)
                except ValueError as exc:
                    self.send_error_json(str(exc), 400)
                    return
                self.send_json({"printer": snapshot}, 201)
            elif path == "/api/refresh":
                rt = app.get(str(data.get("serial", "")))
                if rt is None:
                    self.send_error_json("打印机不存在", 404)
                    return
                rt.request_pushall()
                self.send_json({"ok": True})
            elif path == "/api/control":
                if not app.features.get("control"):
                    self.send_error_json("控制功能已在设置中停用（当前为只读观察模式）", 403)
                    return
                rt = app.get(str(data.get("serial", "")))
                if rt is None:
                    self.send_error_json("打印机不存在", 404)
                    return
                try:
                    result = rt.control(str(data.get("action", "")), data, dry_run=(data.get("dry_run") is True))
                except ControlError as exc:
                    self.send_error_json(str(exc), 400)
                    return
                if result.get("dry_run"):
                    self.send_json({"ok": True, **result})
                else:
                    self.send_json({"ok": True, **result, "receipt_status": "acked" if rt.demo else "sent"})
            elif path == "/api/camera/stop":
                rt = app.get(str(data.get("serial", "")))
                if rt is not None:
                    rt.live.stop()
                    rt.stop_camera()
                self.send_json({"ok": rt is not None})
            elif path == "/api/live/start":
                rt = self._live_target(data)
                if rt is None:
                    return
                self.send_json({"ok": rt.live.meta().get("state") != "error", "live": rt.live.start(), "push": rt.push.meta()})
            elif path == "/api/live/stop":
                rt = self._live_target(data, require_camera=False)
                if rt is None:
                    return
                self.send_json({"ok": True, "live": rt.live.stop(), "push": rt.push.meta()})
            elif path in ("/api/live/push", "/api/live/push/start"):
                rt = self._live_target(data)
                if rt is None:
                    return
                try:
                    target = validate_push_url(str(data.get("url", "")))
                except ValueError as exc:
                    self.send_error_json(str(exc), 400)
                    return
                meta = rt.push.start(target)
                self.send_json({"ok": meta.get("state") != "error", "push": meta, "live": rt.live.meta()})
            elif path == "/api/live/push/stop":
                rt = self._live_target(data, require_camera=False)
                if rt is None:
                    return
                self.send_json({"ok": True, "push": rt.push.stop(), "live": rt.live.meta()})
            else:
                self.send_error_json("接口不存在", 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return
        except ValueError as exc:
            self.send_error_json(str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            log(f"HTTP POST {path} 异常：{exc!r}")
            try:
                self.send_error_json("服务器内部错误", 500)
            except OSError:
                pass

    def _live_target(self, data: dict, require_camera: bool = True):
        if require_camera and not self.app.features.get("camera"):
            self.send_error_json("相机功能已在设置中停用", 409)
            return None
        if require_camera and not self.app.features.get("control", True):
            # Live output is observational; it intentionally does not depend on control.
            pass
        rt = self.app.get(str(data.get("serial", "")))
        if rt is None:
            self.send_error_json("打印机不存在", 404)
            return None
        return rt

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path != "/api/printers":
            self.send_error_json("接口不存在", 404)
            return
        if self._cross_site():
            self.send_error_json("已拒绝跨站请求", 403)
            return
        if self.app.demo:
            self.send_error_json("演示模式不支持删除打印机", 400)
            return
        try:
            removed = self.app.remove_printer((query.get("serial") or [""])[0])
        except ValueError as exc:
            self.send_error_json(str(exc), 400)
            return
        if not removed:
            self.send_error_json("打印机不存在", 404)
            return
        self.send_json({"ok": True})

    # -- camera ------------------------------------------------------------
    def _camera_target(self, query: dict):
        if not self.app.features.get("camera"):
            self.send_error_json("相机功能已在设置中停用", 409)
            return None
        rt = self.app.get((query.get("serial") or [""])[0])
        if rt is None:
            self.send_error_json("打印机不存在", 404)
            return None
        return rt

    def _serve_frame(self, query: dict) -> None:
        rt = self._camera_target(query)
        if rt is None:
            return
        rt.ensure_camera()
        seq, data, content_type = rt.camera.snapshot()
        if not data:
            self.send_error_json(rt.camera.message or "相机暂无画面", 404)
            return
        self.send_response(200)
        self._base_headers(content_type, len(data))
        self.send_header("X-Frame-Seq", str(seq))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _serve_stream(self, query: dict) -> None:
        rt = self._camera_target(query)
        if rt is None:
            return
        problem = rt.camera_preflight()
        if problem:
            rt.camera.set_state("error", problem)
            self.send_error_json(problem, 409)
            return
        rt.camera.add_viewer()
        try:
            rt.ensure_camera()
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            last = -1
            last_frame_at = time.time()
            while not rt._stop.is_set():
                seq, data, content_type = rt.camera.snapshot()
                if data and seq != last:
                    header = (b"--frame\r\nContent-Type: " + content_type.encode("ascii")
                              + b"\r\nContent-Length: " + str(len(data)).encode("ascii") + b"\r\n\r\n")
                    self.wfile.write(header)
                    self.wfile.write(data)
                    self.wfile.write(b"\r\n")
                    self.wfile.flush()
                    last = seq
                    last_frame_at = time.time()
                else:
                    cam_state = rt.camera.meta().get("state")
                    if cam_state == "unsupported":
                        break
                    if time.time() - last_frame_at > 22:
                        break
                try:
                    readable, _, _ = select.select([self.connection], [], [], 0)
                    if readable and not self.connection.recv(1, socket.MSG_PEEK):
                        break
                except OSError:
                    break
                time.sleep(0.008)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return
        finally:
            remaining = rt.camera.remove_viewer()
            if remaining == 0:
                rt.schedule_camera_stop(6.0)

    def _serve_original(self, query: dict) -> None:
        """Stream native H.264 from RTSPS as fragmented MP4 with -c:v copy (no server transcode)."""
        rt = self._camera_target(query)
        if rt is None:
            return
        if not self.app.features.get("camera"):
            self.send_error_json("实时相机已在设置中停用", 409)
            return
        if rt.demo:
            self.send_error_json("离线演示仅提供合成 MJPEG；原始直通需要真实打印机", 409)
            return
        try:
            proc = rt.original_camera.start()
        except (RuntimeError, OSError) as exc:
            self.send_error_json(str(exc), 409)
            return
        try:
            first = proc.stdout.read(65536) if proc.stdout is not None else b""
            if not first:
                detail = rt.original_camera.error_tail() or (f"ffmpeg 退出码 {proc.poll()}" if proc.poll() is not None else "暂未收到视频数据")
                self.send_error_json("原始流启动失败：" + detail, 502)
                return
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("X-Bambu-Video-Mode", "original-h264-copy")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            self.wfile.write(first)
            self.wfile.flush()
            while not rt._stop.is_set():
                chunk = proc.stdout.read(65536) if proc.stdout is not None else b""
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError, ValueError):
            pass
        finally:
            rt.original_camera.stop(proc)

    def _serve_native_camera(self, query: dict) -> None:
        """Lean mode: pure-Python RTSPS -> H.264 Annex-B packets for browser WebCodecs (no FFmpeg)."""
        rt = self._camera_target(query)
        if rt is None:
            return
        if rt.demo:
            self.send_error_json("离线演示仅提供合成 MJPEG；原生直通需要真实打印机", 409)
            return
        if rt.camera_kind() != "rtsp":
            self.send_error_json("当前机型不支持原生 RTSPS H.264 直通", 409)
            return
        session = None
        try:
            session = rt.native_camera.start()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.send_header("Pragma", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("X-Bambu-Video-Mode", "browser-webcodecs-annexb")
            self.send_header("X-Bambu-Video-Codec", session.codec)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.close_connection = True
            for packet in session.packets():
                self.wfile.write(packet)
                self.wfile.flush()
        except (RtspError, OSError, ValueError) as exc:
            if session is None:
                self.send_error_json("原生相机流启动失败：" + str(exc), 502)
            else:
                log(f"原生相机流结束：{exc}")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            if session is not None:
                rt.native_camera.release(session)

    def _serve_hls(self, path: str) -> None:
        match = HLS_PATH.match(path)
        if not match:
            self.send_error_json("资源不存在", 404)
            return
        if not self.app.features.get("camera"):
            self.send_error_json("相机功能已在设置中停用", 409)
            return
        rt = self.app.get(match.group(1))
        if rt is None:
            self.send_error_json("打印机不存在", 404)
            return
        filename = match.group(2)
        if filename == "index.m3u8" and not rt.live.enabled and rt.live.state not in ("starting", "live"):
            rt.live.start()
        target = rt.live.out_dir / filename
        try:
            body = target.read_bytes()
        except OSError:
            self.send_error_json("直播流尚未就绪" if rt.live.enabled else "直播输出未开启", 503)
            return
        ctype = "application/vnd.apple.mpegurl" if filename.endswith(".m3u8") else "video/mp2t"
        self.send_response(200)
        self._base_headers(ctype, len(body), cache="no-store" if filename.endswith(".m3u8") else "public, max-age=2")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)


class MonitorHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True
    request_queue_size = 64


def make_server(host: str, port: int, app: App):
    handler = type("BoundHandler", (Handler,), {"app": app})
    last_error = None
    for candidate in range(port, port + 20):
        try:
            server = MonitorHTTPServer((host, candidate), handler)
            server.daemon_threads = True
            return server, candidate
        except OSError as exc:
            last_error = exc
            if getattr(exc, "errno", None) not in (98, 10048):
                raise
    raise RuntimeError(f"端口 {port}–{port + 19} 均被占用：{last_error}")


_BROWSER_PROCS: list = []
_BROWSER_PROCS_LOCK = threading.Lock()


def _bundled_browser() -> Path | None:
    """Chromium bundled/extracted for the Windows package; avoids using any installed app."""
    roots = []
    bundle = os.environ.get("BAMBU_BUNDLE_DIR", "").strip()
    if bundle:
        roots.append(Path(bundle) / "browser")
    here = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else DEFAULT_BASE_DIR
    roots.extend([here / "browser", here / "browser" / "chrome-win64", here / "runtime" / "chrome", here])
    for root in roots:
        candidate = root / "chrome.exe"
        if candidate.is_file():
            return candidate
    return None

def launch_window(url: str, app_window: bool = True) -> None:
    # Prefer the Chromium runtime shipped inside the full Windows package. No installed Edge/Chrome/Studio is needed.
    if app_window and os.name == "nt":
        bundled = _bundled_browser()
        if bundled is not None:
            profile_env = os.environ.get("BAMBU_BROWSER_PROFILE", "").strip()
            profile = Path(profile_env) if profile_env else Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "BambuDeckMonitor" / "browser-profile"
            try:
                profile.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            args = [str(bundled), f"--app={url}", "--window-size=1520,980", "--no-first-run",
                    "--no-default-browser-check", "--disable-background-mode",
                    "--user-data-dir=" + str(profile)]
            try:
                import subprocess
                proc = subprocess.Popen(args, close_fds=True)
                if os.environ.get("BAMBU_EXIT_WITH_WINDOW") == "1":
                    with _BROWSER_PROCS_LOCK:
                        _BROWSER_PROCS.append(proc)
                return proc
            except OSError as exc:
                log(f"内置浏览器启动失败，尝试系统浏览器：{exc}")
    if app_window and sys.platform == "win32":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        ]
        for exe in candidates:
            if exe.exists():
                try:
                    import subprocess
                    browser_args = [str(exe), f"--app={url}", "--window-size=1520,980"]
                    profile_env = os.environ.get("BAMBU_BROWSER_PROFILE", "").strip()
                    if profile_env:
                        browser_args += ["--user-data-dir=" + profile_env, "--no-first-run", "--no-default-browser-check", "--disable-background-mode"]
                    proc = subprocess.Popen(browser_args, close_fds=True)
                    if os.environ.get("BAMBU_EXIT_WITH_WINDOW") == "1":
                        with _BROWSER_PROCS_LOCK:
                            _BROWSER_PROCS.append(proc)
                    return proc
                except OSError:
                    continue
    webbrowser.open(url)
    return None


def _watch_browser_windows(server) -> None:
    """Exit a single-file edition when all its monitor browser windows are closed."""
    empty_since = None
    while True:
        time.sleep(0.4)
        with _BROWSER_PROCS_LOCK:
            procs = list(_BROWSER_PROCS)
        if not procs:
            continue
        if any(p.poll() is None for p in procs):
            empty_since = None
            continue
        if empty_since is None:
            empty_since = time.monotonic()
        elif time.monotonic() - empty_since >= 1.2:
            log("监控台窗口已关闭，程序退出（如需关闭窗口后驻留托盘，请用 --keep-tray 启动）")
            threading.Thread(target=server.shutdown, daemon=True).start()
            return


_BUNDLE_MAGIC = b"BAMBU_EMB1" + b"\x00" * 6
_BUNDLE_FOOTER = struct.Struct("<16sQQ32s")


class _SliceFile:
    """Read-only, seekable view of a byte range inside the executable (for embedded zip payload)."""

    def __init__(self, fh, offset: int, length: int):
        self._fh = fh
        self._start = offset
        self._length = length
        self._pos = 0
        fh.seek(offset)

    def read(self, size: int = -1) -> bytes:
        left = self._length - self._pos
        if left <= 0:
            return b""
        if size is None or size < 0 or size > left:
            size = left
        data = self._fh.read(size)
        self._pos += len(data)
        return data

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            pos = offset
        elif whence == 1:
            pos = self._pos + offset
        elif whence == 2:
            pos = self._length + offset
        else:
            raise ValueError("invalid whence")
        self._pos = max(0, min(self._length, pos))
        self._fh.seek(self._start + self._pos)
        return self._pos

    def tell(self) -> int:
        return self._pos

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True


def _read_bundle_footer(path: Path):
    """Return (payload_offset, payload_length, sha256_digest) when a single-exe payload is appended."""
    try:
        size = path.stat().st_size
        if size < _BUNDLE_FOOTER.size + 1024:
            return None
        with path.open("rb") as fh:
            fh.seek(-_BUNDLE_FOOTER.size, 2)
            raw = fh.read(_BUNDLE_FOOTER.size)
        magic, offset, length, digest = _BUNDLE_FOOTER.unpack(raw)
        if magic != _BUNDLE_MAGIC or offset + length + _BUNDLE_FOOTER.size != size or not (100 < length < size):
            return None
        return offset, length, digest
    except (OSError, ValueError, struct.error):
        return None


def _embedded_zip_names(exe: Path, footer) -> set:
    offset, length, _digest = footer
    with exe.open("rb") as fh:
        with zipfile.ZipFile(_SliceFile(fh, offset, length)) as z:
            return set(z.namelist())


def _prepare_single_bundle(exe: Path, data_dir: Path) -> bool:
    """Extract the appended runtime payload once to LocalAppData and point the app at it.

    Single-file Windows exe = normal onefile BambuMonitor.exe + appended ZIP of browser/,
    runtime/ffmpeg.exe (and optional config.json for the configured edition). The payload is
    copied/decompressed only on first launch (or after an update); later launches reuse it.
    """
    footer = _read_bundle_footer(exe)
    if footer is None:
        return False
    offset, length, digest = footer
    tag = digest.hex()[:16]
    bundle_root = data_dir / "runtime" / tag
    browser_exe = bundle_root / "browser" / "chrome.exe"
    ffmpeg_exe = bundle_root / "runtime" / "ffmpeg.exe"
    marker = bundle_root / ".ready"
    if not (marker.is_file() and ffmpeg_exe.is_file()):
        # Validate the appended payload and extract safely to a temporary sibling folder.
        tmp = data_dir / "runtime" / (tag + ".extract")
        try:
            log("首次启动：正在准备内嵌组件（仅首次或更新后需要）…")
            if tmp.exists():
                shutil.rmtree(tmp)
            tmp.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with exe.open("rb") as fh:
                fh.seek(offset)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    h.update(chunk)
                    remaining -= len(chunk)
            if remaining != 0 or h.digest() != digest:
                raise RuntimeError("内置运行组件校验失败，请重新下载 exe")
            with exe.open("rb") as fh:
                with zipfile.ZipFile(_SliceFile(fh, offset, length)) as z:
                    for info in z.infolist():
                        if info.is_dir():
                            continue
                        name = info.filename
                        if name not in ("config.json", "lean.flag") and not (name.startswith("browser/") or name.startswith("runtime/")):
                            continue
                        parts = name.split("/")
                        if name.startswith("/") or ".." in parts or "\x00" in name:
                            raise RuntimeError("内置运行组件路径非法")
                        target = tmp / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with z.open(info) as src, target.open("wb") as dst:
                            shutil.copyfileobj(src, dst, 1024 * 1024)
            if not (tmp / "runtime" / "ffmpeg.exe").is_file() and not (tmp / "lean.flag").is_file():
                raise RuntimeError("内置运行组件缺少 FFmpeg")
            (tmp / ".ready").write_text(tag, encoding="ascii")
            if bundle_root.exists():
                shutil.rmtree(bundle_root)
            bundle_root.parent.mkdir(parents=True, exist_ok=True)
            os.replace(str(tmp), str(bundle_root))
            log("内置运行组件已展开：" + str(bundle_root))
        except Exception as exc:  # noqa: BLE001
            log("内置运行组件准备失败：" + repr(exc))
            try:
                if tmp.exists():
                    shutil.rmtree(tmp)
            except OSError:
                pass
            return False
    os.environ.setdefault("BAMBU_BUNDLE_DIR", str(bundle_root))
    if (bundle_root / "lean.flag").is_file():
        # Tiny edition: no bundled browser / FFmpeg; pure-Python RTSPS + WebCodecs.
        os.environ["BAMBU_DISABLE_FFMPEG"] = "1"
    elif (bundle_root / "runtime" / "ffmpeg.exe").is_file():
        os.environ.setdefault("BAMBU_FFMPEG", str(bundle_root / "runtime" / "ffmpeg.exe"))
    # Seed the configured private edition's config.json on first launch without overwriting user edits.
    seeded = bundle_root / "config.json"
    target_cfg = data_dir / "config.json"
    if seeded.is_file() and not target_cfg.exists():
        try:
            shutil.copy2(seeded, target_cfg)
        except OSError as exc:
            log("写入初始配置失败：" + repr(exc))
    return True


def _notify_error(text: str, title: str = "Bambu Deck") -> None:
    """Show start-up errors even in the windowless Windows build (no console to read)."""
    console_print(text)
    log(text)
    if os.name == "nt" and getattr(sys, "stdout", None) is None:
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, str(text), title, 0x10)
        except Exception:  # noqa: BLE001
            pass


def _existing_instance_url(host: str, port: int, profile: str = "") -> str:
    """Return the URL of an already running Bambu Deck on this host, if any."""
    import http.client
    display = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    for candidate in range(port, port + 20):
        conn = None
        try:
            conn = http.client.HTTPConnection(display, candidate, timeout=0.25)
            conn.request("GET", "/api/health")
            res = conn.getresponse()
            body = res.read(1024)
            if res.status == 200:
                data = json.loads(body.decode("utf-8"))
                if data.get("ok") and data.get("lan_only") and (not profile or data.get("profile", "") == profile):
                    return f"http://{display}:{candidate}/"
        except Exception:  # noqa: BLE001 - connection refused / unrelated service / timeout
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:  # noqa: BLE001
                    pass
    return ""


def _start_tray(icon_path: Path, url: str, log_path: Path, shutdown, app_window: bool = True):
    """Small Windows notification-area controller for the windowed build."""
    try:
        import pystray
        from PIL import Image
    except Exception as exc:  # noqa: BLE001
        log(f"系统托盘不可用：{exc!r}")
        return None
    try:
        image = Image.open(icon_path)

        def _open(icon, item):
            threading.Thread(target=launch_window, args=(url, app_window), daemon=True).start()

        def _open_log(icon, item):
            try:
                os.startfile(str(log_path))
            except Exception as exc:  # noqa: BLE001
                log(f"无法打开日志：{exc!r}")

        def _quit(icon, item):
            threading.Thread(target=shutdown, daemon=True).start()

        menu = pystray.Menu(
            pystray.MenuItem("打开监控台", _open, default=True),
            pystray.MenuItem("查看运行日志", _open_log),
            pystray.MenuItem("退出 BambuMonitor", _quit),
        )
        icon = pystray.Icon("BambuMonitor", image, "Bambu Deck · 局域网打印监控", menu)
        icon.run_detached()
        log("系统托盘已启动：双击打开监控台；右键可查看日志或退出")
        return icon
    except Exception as exc:  # noqa: BLE001
        log(f"系统托盘启动失败：{exc!r}")
        return None


def main(argv=None, base_dir: Path | None = None) -> int:
    # Source/NAS runs from the project directory. The frozen Windows build keeps read-only web
    # assets in PyInstaller's _MEIPASS, while config/log live next to BambuMonitor.exe.
    frozen = bool(getattr(sys, "frozen", False))
    single_file = False
    single_exe = None
    profile = ""
    footer = None
    if frozen:
        single_exe = Path(sys.executable).resolve()
        footer = _read_bundle_footer(single_exe)
        single_file = footer is not None
        if single_file:
            try:
                profile = "configured" if "config.json" in _embedded_zip_names(single_exe, footer) else "clean"
            except Exception:  # noqa: BLE001
                profile = "clean"
    if base_dir:
        base = Path(base_dir)
        data_base = base
    elif frozen:
        base = Path(getattr(sys, "_MEIPASS", str(Path(sys.executable).resolve().parent)))
        if single_file:
            data_base = Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "BambuDeckMonitor" / profile
            # Isolate per-edition config, logs and browser localStorage. A clean exe must never
            # inherit the printer credentials saved by a configured exe on the same Windows user.
            os.environ["BAMBU_PROFILE"] = profile
            os.environ["BAMBU_BROWSER_PROFILE"] = str(data_base / "browser-profile")
        else:
            data_base = single_exe.parent
    else:
        base = DEFAULT_BASE_DIR
        data_base = DEFAULT_BASE_DIR
    parser = argparse.ArgumentParser(description="Bambu Deck — 拓竹局域网实时监控台（免账号 / NAS）")
    parser.add_argument("--host", default=os.environ.get("BAMBU_HOST", "127.0.0.1"),
                        help="HTTP 监听地址，默认仅本机；容器设 BAMBU_HOST=0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("BAMBU_PORT", "8770")), help="HTTP 端口，默认 8770")
    parser.add_argument("--config", default=os.environ.get("BAMBU_CONFIG", str(data_base / "config.json")), help="配置文件路径")
    parser.add_argument("--demo", action="store_true", help="演示模式：两台模拟 H3C，不访问真实打印机")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开界面")
    parser.add_argument("--no-window", action="store_true", help="用默认浏览器打开而非应用窗口")
    parser.add_argument("--scan", action="store_true", help="只扫描局域网打印机并退出")
    parser.add_argument("--tray", action="store_true", help="强制启用 Windows 系统托盘（窗口版自动启用）")
    parser.add_argument("--no-tray", action="store_true", help="不显示系统托盘图标")
    parser.add_argument("--keep-tray", action="store_true", help="关闭监控台窗口后继续驻留托盘（单文件版默认关闭窗口即退出）")
    args = parser.parse_args(argv)
    if single_file and not args.keep_tray and os.name == "nt":
        os.environ["BAMBU_EXIT_WITH_WINDOW"] = "1"
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    base_log = Path(os.environ.get("BAMBU_LOG", str(data_base / "bambu-monitor.log")))
    configure_logging(base_log)
    if single_file and single_exe is not None and not args.scan:
        try:
            data_base.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        if not _prepare_single_bundle(single_exe, data_base):
            log("内置运行组件未就绪：将尝试使用系统浏览器/FFmpeg，请检查日志与磁盘空间")
    raw_args = list(sys.argv[1:]) if argv is None else list(argv)
    if frozen and os.name == "nt" and not raw_args and not args.demo and not args.no_browser:
        existing = _existing_instance_url(args.host, args.port, os.environ.get("BAMBU_PROFILE", ""))
        if existing:
            launch_window(existing, not args.no_window)
            return 0
    if args.scan:
        try:
            devices = discover(4.0)
        except RuntimeError as exc:
            console_print(str(exc))
            return 1
        if not devices:
            console_print("未发现打印机。请确认打印机已开机、与本机同一局域网，且开启了 LAN 模式。")
            return 1
        for item in devices:
            model = f" [{item['model_name']}]" if item["model_name"] else ""
            console_print(f"{item['ip']:<16} {item['serial']}  {item['name']}{model}")
        return 0
    if not (base / "web" / "index.html").exists():
        _notify_error("界面文件缺失：web/index.html")
        return 1
    try:
        app = App(Path(args.config), demo=args.demo, base_dir=base)
        server, port = make_server(args.host, args.port, app)
    except (RuntimeError, OSError) as exc:
        _notify_error(f"启动失败：{exc}")
        return 1
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{display_host}:{port}/"
    want_tray = os.name == "nt" and not args.no_tray and (frozen or args.tray)
    tray_icon = None
    if want_tray:
        icon_path = base / "bambu.ico"
        if not icon_path.is_file():
            icon_path = DEFAULT_BASE_DIR / "windows" / "bambu.ico"
        tray_icon = _start_tray(icon_path, url, base_log, server.shutdown, not args.no_window)
    if os.environ.get("BAMBU_EXIT_WITH_WINDOW") == "1":
        threading.Thread(target=_watch_browser_windows, args=(server,), daemon=True, name="window-watch").start()

    banner = [
        "", "  Bambu Deck · 拓竹局域网实时监控台",
        f"  版本 {__version__}" + ("（离线演示）" if args.demo else ""),
        f"  界面 {url}",
        "  仅局域网直连 · 免云账号 · 无 XYZ 运动/G-code 控制",
        "  实时相机 MJPEG · OBS/直播软件接口 HLS · 可选 RTMP/SRT 转发",
        "  按 Ctrl+C 退出" if tray_icon is None else "  右键系统托盘图标可查看日志或退出", "",
    ]
    console_print("\n".join(banner))
    ffmpeg = find_ffmpeg(base)
    if not ffmpeg:
        if os.environ.get("BAMBU_DISABLE_FFMPEG") == "1":
            log("媒体：极简模式 · Python 原生 RTSPS + 浏览器 WebCodecs 本机解码（未捆绑 FFmpeg；MJPEG/HLS/推流需另装 FFmpeg）")
        else:
            log("媒体：未找到 ffmpeg（RTSPS 相机与 HLS 推流不可用）")
    else:
        hwaccel, hw_device = detect_hwaccel(ffmpeg)
        if hwaccel == "d3d11va":
            log("媒体：ffmpeg 硬解 D3D11VA")
        elif hwaccel == "vaapi":
            log(f"媒体：ffmpeg 硬解 VAAPI（{hw_device}）")
        else:
            log(f"媒体：ffmpeg CPU 解码（{hwaccel_reason() or '软件解码'}）")
    if not args.no_browser and not args.demo:
        threading.Timer(0.6, lambda: launch_window(url, not args.no_window)).start()
    try:
        import signal
        def _graceful(*_args):
            threading.Thread(target=server.shutdown, daemon=True).start()
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, _graceful)
    except (ImportError, ValueError, OSError):
        pass
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        console_print("\n正在退出…")
    finally:
        if tray_icon is not None:
            try:
                tray_icon.stop()
            except Exception:  # noqa: BLE001
                pass
        server.shutdown()
        server.server_close()
        app.shutdown()
    return 0
