"""LAN camera fan-out, HLS live output and optional RTMP/SRT forwarding."""
from __future__ import annotations

import os
import queue
import re
import shutil
import socket
import ssl
import struct
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from urllib.parse import quote, urlsplit

from .util import (CAMERA_PORT, detect_hwaccel, env_int, ffmpeg_has_encoder, ffmpeg_help,
                   find_ffmpeg, log)

FRAME_MAX = 8 * 1024 * 1024
RTSP_LIVEVIEW_MSG = ("请在打印机屏幕开启“局域网模式实况”：设置 → 仅局域网 → "
                     "局域网模式实况（LAN Only Liveview）")
LAN_UNREACHABLE_MSG = ("打印机局域网不可达：请确认 NAS 与打印机在同一局域网且 IP 正确；"
                       "H3C 的相机走 RTSPS 322，请确认已开启局域网模式实况。")


class CameraWait(Exception):
    def __init__(self, message: str, delay: float = 10.0):
        super().__init__(message)
        self.delay = delay


def pop_jpeg(buf: bytearray):
    start = buf.find(b"\xff\xd8")
    if start < 0:
        if len(buf) > 2:
            del buf[:-2]
        return None
    end = buf.find(b"\xff\xd9", start + 2)
    if end < 0:
        if start:
            del buf[:start]
        return None
    frame = bytes(buf[start:end + 2])
    del buf[:end + 2]
    return frame


def jpeg_size(data: bytes):
    try:
        if data[:2] != b"\xff\xd8":
            return None
        i = 2
        n = len(data)
        while i + 4 <= n:
            while i < n and data[i] != 0xFF:
                i += 1
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                break
            marker = data[i]
            i += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if i + 2 > n:
                break
            length = struct.unpack(">H", data[i:i + 2])[0]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 7 <= n:
                    height, width = struct.unpack(">HH", data[i + 3:i + 7])
                    return int(width), int(height)
                break
            if length < 2:
                break
            i += length
    except (IndexError, struct.error):
        pass
    return None


def friendly_socket_error(exc: BaseException) -> str:
    text = str(exc)
    errno_value = getattr(exc, "errno", None)
    if isinstance(exc, socket.timeout):
        return "连接超时：请确认打印机已开机、IP 正确且在同一局域网"
    if errno_value in (111, 10061):
        return "连接被拒绝：请确认打印机已开启 LAN 模式/开发者模式"
    if errno_value in (113, 10065):
        return "网络不可达：请检查 NAS 与打印机是否在同一网段"
    if isinstance(exc, ssl.SSLError):
        return f"TLS 握手失败：{text}"
    return text or exc.__class__.__name__


def auth_packet(access_code: str) -> bytes:
    packet = bytearray(80)
    struct.pack_into("<I", packet, 0, 0x40)
    struct.pack_into("<I", packet, 4, 0x3000)
    packet[16:20] = b"bblp"
    code = access_code.encode("utf-8")[:31]
    packet[48:48 + len(code)] = code
    return bytes(packet)


def recv_exact_stoppable(sock, size: int, stopped) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        if stopped():
            raise ConnectionAbortedError("已停止")
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("连接已被对端关闭")
        buf.extend(chunk)
    return bytes(buf)


class CameraState:
    def __init__(self):
        self.lock = threading.Lock()
        self.seq = 0
        self.frame = b""
        self.content_type = "image/jpeg"
        self.state = "idle"
        self.message = "等待按需拉流"
        self.decoder = ""
        self.viewers = 0
        self.frame_count = 0
        self.last_frame_at = 0.0
        self.width = 0
        self.height = 0
        self._times: deque = deque(maxlen=30)

    def set_state(self, state: str, message: str) -> None:
        with self.lock:
            self.state = state
            self.message = message

    def set_decoder(self, name: str) -> None:
        with self.lock:
            self.decoder = name

    def begin_switch(self, label: str) -> None:
        """Drop the old camera picture at once; the next worker frame is the new view."""
        with self.lock:
            self.frame = b""
            self.width = 0
            self.height = 0
            self.last_frame_at = 0.0
            self._times.clear()
            self.state = "connecting"
            self.message = f"正在切换到{label}…"

    def set_frame(self, data: bytes, content_type: str = "image/jpeg") -> None:
        dims = jpeg_size(data) if content_type == "image/jpeg" else None
        with self.lock:
            was_empty = not self.frame
            self.frame = data
            self.content_type = content_type
            self.seq += 1
            self.frame_count += 1
            now = time.monotonic()
            self.last_frame_at = now
            self._times.append(now)
            if dims:
                self.width, self.height = dims
            self.state = "streaming"
            self.message = "实时画面"
            if was_empty:
                self.decoder = self.decoder or ""

    def add_viewer(self) -> None:
        with self.lock:
            self.viewers += 1

    def remove_viewer(self) -> int:
        with self.lock:
            self.viewers = max(0, self.viewers - 1)
            return self.viewers

    def viewer_count(self) -> int:
        with self.lock:
            return self.viewers

    def fps(self) -> float:
        if len(self._times) < 2:
            return 0.0
        span = self._times[-1] - self._times[0]
        return round((len(self._times) - 1) / span, 1) if span > 0.05 else 0.0

    def meta(self) -> dict:
        with self.lock:
            now = time.monotonic()
            return {
                "state": self.state, "message": self.message, "seq": self.seq, "mode": "mjpeg",
                "decoder": self.decoder, "has_frame": bool(self.frame), "content_type": self.content_type,
                "viewers": self.viewers, "frames": self.frame_count,
                "width": self.width, "height": self.height,
                "fps": round(self.fps(), 1),
                "last_frame_at": time.time() - (now - self.last_frame_at) if self.last_frame_at else None,
                "frame_age": round(now - self.last_frame_at, 2) if self.last_frame_at else None,
                "bytes": len(self.frame),
            }

    def snapshot(self):
        with self.lock:
            return self.seq, self.frame, self.content_type


class CameraWorker(threading.Thread):
    """Decode RTSPS (or P1/A1 TLS-JPEG, port 6000) into one shared MJPEG frame buffer."""

    def __init__(self, runtime):
        super().__init__(daemon=True, name=f"camera-{runtime.cfg['serial']}")
        self.runtime = runtime
        self._stop_event = threading.Event()
        self._proc = None
        self._hw_disabled = False
        self._first_decoder_set = False

    def _stopped(self) -> bool:
        return self._stop_event.is_set() or self.runtime._stop.is_set()

    def stop(self) -> None:
        self._stop_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def run(self) -> None:
        delay = 1.0
        while not self._stopped():
            try:
                if not self.runtime.cfg.get("ip"):
                    raise CameraWait("未绑定打印机局域网 IP", 30)
                if self.runtime.camera_kind() == "rtsp":
                    self._run_rtsp()
                else:
                    self._run_tcp()
                delay = 1.0
            except CameraWait as exc:
                if self._stopped():
                    break
                self.runtime.camera.set_state("error", str(exc))
                log(f"[{self.runtime.cfg['name']}] 相机：{exc}")
                delay = exc.delay
            except (OSError, ssl.SSLError) as exc:
                if self._stopped():
                    break
                self.runtime.camera.set_state("error", f"相机连接失败：{friendly_socket_error(exc)}")
                delay = min(delay * 1.8, 15.0)
            except Exception as exc:  # noqa: BLE001 - keep camera thread alive
                if self._stopped():
                    break
                self.runtime.camera.set_state("error", f"相机异常：{exc}")
                delay = min(delay * 1.8, 15.0)
            self._stop_event.wait(delay)

    def _run_tcp(self) -> None:
        rt = self.runtime
        rt.camera.set_state("connecting", "正在连接相机…")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            raw = socket.create_connection((rt.cfg["ip"], CAMERA_PORT), 8.0)
        except socket.timeout:
            raise CameraWait(LAN_UNREACHABLE_MSG, 30) from None
        try:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        tls = ctx.wrap_socket(raw, server_hostname=rt.cfg["ip"])
        tls.settimeout(15.0)
        try:
            tls.sendall(auth_packet(rt.cfg["access_code"]))
            rt.camera.set_decoder("6000 · TLS JPEG")
            while not self._stopped():
                header = recv_exact_stoppable(tls, 16, self._stopped)
                size = struct.unpack("<I", header[:4])[0]
                if size < 512 or size > FRAME_MAX:
                    raise CameraWait("6000 端口返回的不是 JPEG 帧；该机型应使用 RTSPS 322。"
                                     "请在打印机开启“局域网模式实况”。", 20)
                data = recv_exact_stoppable(tls, size, self._stopped)
                if data[:2] == b"\xff\xd8":
                    rt.lan_reachable = True
                    rt.camera.set_frame(data, "image/jpeg")
        finally:
            try:
                tls.close()
            except OSError:
                pass
            if not self._stopped():
                rt.camera.set_state("connecting", "相机信号中断，正在重连…")

    def _run_rtsp(self) -> None:
        rt = self.runtime
        ffmpeg = find_ffmpeg(getattr(rt, "base_dir", None))
        if not ffmpeg:
            raise CameraWait(ffmpeg_help(), 30)
        url = rt.build_rtsp_url()
        if not url:
            raise CameraWait(RTSP_LIVEVIEW_MSG, 20)
        parsed = urlsplit(url)
        host = parsed.hostname or rt.cfg["ip"]
        port = parsed.port or 322
        rt.camera.set_state("connecting", "正在连接 RTSPS 相机…")
        started = time.monotonic()
        delivered = False
        hwaccel, hw_device = ("", "") if self._hw_disabled else detect_hwaccel(ffmpeg)
        use_hw = bool(hwaccel)
        width = env_int("BAMBU_CAMERA_WIDTH", 1920, 640, 1920)
        quality = env_int("BAMBU_CAMERA_QUALITY", 2, 2, 15)
        creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        if hwaccel == "d3d11va":
            cmd += ["-hwaccel", "d3d11va"]
        elif hwaccel == "vaapi":
            cmd += ["-hwaccel", "vaapi", "-hwaccel_device", hw_device]
        cmd += [
            "-rtsp_transport", "tcp", "-timeout", "8000000",
            "-fflags", "nobuffer", "-flags", "low_delay",
            "-threads", "2", "-filter_threads", "1",
            "-i", url, "-an", "-vf", f"scale={width}:-2",
            "-fps_mode", "passthrough", "-f", "mjpeg", "-q:v", str(quality), "pipe:1",
        ]
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=creation)
        self._proc = proc
        err_tail: list = []

        def _drain(stream) -> None:
            try:
                for raw_line in iter(stream.readline, b""):
                    line = raw_line.decode("utf-8", "replace").strip()
                    if line:
                        err_tail.append(line)
                        del err_tail[:-12]
            except (OSError, ValueError):
                pass

        threading.Thread(target=_drain, args=(proc.stderr,), daemon=True).start()
        chunks: queue.Queue = queue.Queue(maxsize=4)
        reader = threading.Thread(target=self._pump, args=(proc.stdout, chunks, self._stopped), daemon=True)
        reader.start()
        buf = bytearray()
        last_data = time.monotonic()
        first_frame = True
        try:
            while not self._stopped():
                try:
                    chunk = chunks.get(timeout=1.0)
                except queue.Empty:
                    if proc.poll() is not None and chunks.empty():
                        break
                    if time.monotonic() - last_data > 15:
                        if use_hw:
                            detail = "；".join(err_tail[-2:]) if err_tail else "无输出"
                            log(f"[{rt.cfg['name']}] 硬解无画面，回退软解：{detail}")
                            self._hw_disabled = True
                            raise CameraWait("硬件解码不可用，已切换软件解码", 2)
                        raise CameraWait(
                            "相机 15 秒没有画面：可能被 Bambu Studio / 手机 App 占用，"
                            "或该机型未开启“局域网模式实况”。同一时间仅允许一路相机连接。", 10)
                    continue
                if chunk is None:
                    if first_frame and use_hw and not self._stopped():
                        detail = "；".join(err_tail[-2:]) if err_tail else "无输出"
                        log(f"[{rt.cfg['name']}] 硬解失败，回退软解：{detail}")
                        self._hw_disabled = True
                        raise CameraWait("硬件解码不可用，已切换软件解码", 2)
                    break
                last_data = time.monotonic()
                buf.extend(chunk)
                while True:
                    frame = pop_jpeg(buf)
                    if frame is None:
                        break
                    if first_frame:
                        decoder = ("D3D11VA 硬解" if hwaccel == "d3d11va" else
                                   "VAAPI 硬解" if hwaccel == "vaapi" else "CPU 软解")
                        rt.camera.set_decoder(decoder + " · RTSPS")
                        first_frame = False
                    rt.lan_reachable = True
                    rt.camera.set_frame(frame, "image/jpeg")
                    delivered = True
                if len(buf) > FRAME_MAX:
                    del buf[:len(buf) - 1024]
        finally:
            self._proc = None
            if proc.poll() is None:
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except OSError:
                    pass
            if not self._stopped():
                rt.camera.set_state("connecting", "相机流中断，正在重连…")
        if not self._stopped():
            detail = "；".join(err_tail[-2:]) if err_tail else ""
            if delivered and (time.monotonic() - started) < 30:
                raise CameraWait("RTSPS 拉流被中途断开：打印机同一时间只允许一路预览，"
                                 "请关闭 Bambu Studio / 手机 App 的相机画面后重试。" +
                                 (f"（{detail}）" if detail else ""), 12)
            raise CameraWait("RTSPS 拉流中断：请确认已开启“局域网模式实况”、访问码正确且相机未被其它端占用。" +
                             (f"（{detail}）" if detail else ""), 8)

    @staticmethod
    def _pump(pipe, chunks: queue.Queue, stopped) -> None:
        while not stopped():
            try:
                chunk = pipe.read(65536)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            while not stopped():
                try:
                    chunks.put(chunk, timeout=0.3)
                    break
                except queue.Full:
                    continue
        try:
            chunks.put_nowait(None)
        except queue.Full:
            pass


class OriginalCameraOutput:
    """Zero-transcode RTSPS -> fragmented MP4 for browser MSE / native client hardware decode.

    FFmpeg only demuxes the encrypted LAN stream and repackages the original H.264 access units
    (-c:v copy): no resize, no JPEG, no server-side video decode. The browser's video/MSE
    decoder renders the printer's native resolution and frame rate. One viewer per printer is
    allowed because the H3C exposes a single RTSP live connection at a time.
    """

    def __init__(self, runtime):
        self.runtime = runtime
        self.lock = threading.RLock()
        self.proc = None
        self.stderr_tail: deque = deque(maxlen=16)
        self._drainer = None
        self.started_at = 0.0

    def error_tail(self) -> str:
        with self.lock:
            return self.stderr_tail[-1] if self.stderr_tail else ""

    def _drain(self, stream) -> None:
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self.stderr_tail.append(line)
                    log(f"[{self.runtime.cfg['name']}] 原始流 ffmpeg：{line}")
        except (OSError, ValueError):
            pass

    def start(self):
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                raise RuntimeError("原始流预览正在使用；同一台打印机只允许一个原始画质查看页")
            rt = self.runtime
            if rt.camera_kind() != "rtsp":
                raise RuntimeError("当前机型不支持原始 H.264 直通；请改用兼容 MJPEG 模式")
            if rt.live.enabled:
                raise RuntimeError("HLS 直播占用中；请先停止直播输出，再切回原始直通预览")
            ffmpeg = find_ffmpeg(getattr(rt, "base_dir", None))
            if not ffmpeg:
                raise RuntimeError(ffmpeg_help())
            url = rt.build_rtsp_url()
            if not url:
                raise RuntimeError(RTSP_LIVEVIEW_MSG)
            rt._stop_mjpeg_camera()
            self.stderr_tail.clear()
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                   "-rtsp_transport", "tcp", "-timeout", "8000000", "-fflags", "nobuffer", "-flags", "low_delay",
                   "-i", url, "-an", "-c:v", "copy",
                   "-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
            creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, bufsize=0, creationflags=creation)
            self.proc = proc
            self.started_at = time.time()
            self._drainer = threading.Thread(target=self._drain, args=(proc.stderr,), daemon=True,
                                             name=f"original-err-{rt.cfg['serial']}")
            self._drainer.start()
            log(f"[{rt.cfg['name']}] 原始流直通预览已启动（H.264 copy · 客户端解码 · 无尺寸缩放/无服务端转码）")
            return proc

    def stop(self, proc=None) -> None:
        with self.lock:
            current = self.proc
            if current is None or (proc is not None and current is not proc):
                return
            self.proc = None
        exit_code = current.poll()
        if exit_code is not None and self.stderr_tail:
            log(f"[{self.runtime.cfg['name']}] 原始流 ffmpeg 已退出（{exit_code}）：{self.stderr_tail[-1]}")
        if current.poll() is None:
            try:
                current.terminate()
            except OSError:
                pass
            try:
                current.wait(timeout=2.0)
            except Exception:  # noqa: BLE001
                try:
                    current.kill()
                except OSError:
                    pass
        for stream in (current.stdout, current.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass


# ───────────────────────────── live output ─────────────────────────────

PUSH_SCHEMES = {"rtmp", "rtmps", "srt"}


def validate_push_url(url: str) -> str:
    target = str(url or "").strip()
    if not target or len(target) > 2048 or any(ord(ch) < 32 for ch in target):
        raise ValueError("推流地址为空或格式无效")
    parts = urlsplit(target)
    scheme = parts.scheme.lower()
    if scheme not in PUSH_SCHEMES:
        raise ValueError("仅支持 RTMP / RTMPS / SRT 推流地址，例如 rtmp://host/live/key")
    if not parts.hostname or any(ch.isspace() for ch in target):
        raise ValueError("推流地址缺少有效主机名")
    return target


def mask_target(url: str) -> str:
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        host = parts.hostname or ""
        port = f":{parts.port}" if parts.port else ""
        path = parts.path.rstrip("/")
        app = path.rsplit("/", 1)[0] if path.count("/") > 1 else path
        return f"{scheme}://{host}{port}{app}/••••••"
    except ValueError:
        return "推流目标"


class HlsOutput:
    """One on-demand H.264/AAC-less HLS encoder per printer, fed from the shared MJPEG buffer."""

    def __init__(self, runtime, root_dir: Path):
        self.runtime = runtime
        self.root_dir = Path(root_dir)
        self.out_dir = self.root_dir / runtime.cfg["serial"].upper()
        self.lock = threading.RLock()
        self.enabled = False
        self.state = "idle"
        self.message = "未开启"
        self.thread = None
        self.proc = None
        self._stop_event = threading.Event()
        self.started_at = 0.0
        self.frames_written = 0
        self.last_frame_at = 0.0
        self.stderr_tail: deque = deque(maxlen=12)
        self._drainer = None
        self.fps = 15
        self.bitrate_kbps = 2500

    @property
    def playlist(self) -> Path:
        return self.out_dir / "index.m3u8"

    def _set(self, state: str, message: str) -> None:
        with self.lock:
            self.state = state
            self.message = message

    def start(self) -> dict:
        with self.lock:
            if self.thread is not None and self.thread.is_alive():
                return self.meta()
            ffmpeg = find_ffmpeg(getattr(self.runtime, "base_dir", None))
            if not ffmpeg:
                self.enabled = False
                self._set("error", ffmpeg_help())
                return self.meta()
            if not ffmpeg_has_encoder(ffmpeg, "libx264"):
                self.enabled = False
                self._set("error", "当前 ffmpeg 缺少 libx264 编码器，无法输出 HLS；请安装完整版 ffmpeg（Debian 镜像自带）")
                return self.meta()
            try:
                if self.out_dir.exists():
                    shutil.rmtree(self.out_dir, ignore_errors=True)
                self.out_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.enabled = False
                self._set("error", f"无法创建直播缓存目录：{exc}")
                return self.meta()
            fps = env_int("BAMBU_LIVE_FPS", 15, 5, 30)
            bitrate = env_int("BAMBU_LIVE_BITRATE_KBPS", 2500, 400, 12000)
            self.fps, self.bitrate_kbps = fps, bitrate
            gop = fps * 2
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                   "-f", "mjpeg", "-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512", "-i", "pipe:0",
                   "-an", "-vf", f"fps={fps},format=yuv420p",
                   "-c:v", "libx264", "-preset", "veryfast" if os.name != "nt" else "ultrafast",
                   "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-profile:v", "main",
                   "-g", str(gop), "-keyint_min", str(fps), "-sc_threshold", "0",
                   "-b:v", f"{bitrate}k", "-maxrate", f"{bitrate}k", "-bufsize", f"{bitrate * 2}k",
                   "-f", "hls", "-hls_time", "2", "-hls_list_size", "6",
                   "-hls_flags", "delete_segments+independent_segments+omit_endlist+temp_file",
                   "-hls_segment_filename", str(self.out_dir / "seg_%05d.ts"), str(self.playlist)]
            creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE, bufsize=0, creationflags=creation)
            except OSError as exc:
                self.enabled = False
                self._set("error", f"无法启动 HLS 编码器：{exc}")
                return self.meta()
            self.proc = proc
            self.enabled = True
            self.started_at = time.time()
            self.frames_written = 0
            self.last_frame_at = 0.0
            self.stderr_tail.clear()
            self._stop_event = threading.Event()
            self._set("starting", "直播编码器启动中，等待首帧…")
            self._drainer = threading.Thread(target=self._drain, args=(proc.stderr,), daemon=True)
            self._drainer.start()
            self.thread = threading.Thread(target=self._run, args=(proc,), daemon=True,
                                           name=f"hls-{self.runtime.cfg['serial']}")
            self.thread.start()
            log(f"[{self.runtime.cfg['name']}] HLS 直播输出已请求启动（{fps} fps · {bitrate} kbps · H.264）")
            return self.meta()

    def _drain(self, stream) -> None:
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    self.stderr_tail.append(line)
        except (OSError, ValueError):
            pass

    def _run(self, proc) -> None:
        camera = self.runtime.camera
        camera.add_viewer()
        unexpected = False
        try:
            self.runtime.ensure_camera()
            last = -1
            stdin = proc.stdin
            while not self._stop_event.is_set() and self.runtime.camera is not None:
                if proc.poll() is not None:
                    unexpected = True
                    break
                seq, data, ctype = camera.snapshot()
                if data and seq != last and ctype == "image/jpeg":
                    if seq - last > 1 and last >= 0:
                        pass  # always forward the freshest complete JPEG; pacing is handled by ffmpeg
                    last = seq
                    try:
                        stdin.write(data)
                        stdin.flush()
                    except (BrokenPipeError, OSError, ValueError):
                        unexpected = proc.poll() is None or self._stop_event.is_set()
                        break
                    with self.lock:
                        self.frames_written += 1
                        self.last_frame_at = time.time()
                        if self.playlist.exists() and self.state == "starting":
                            self.state = "live"
                            self.message = "HLS 直播输出中"
                else:
                    self._stop_event.wait(0.004)
        except Exception as exc:  # noqa: BLE001
            if not self._stop_event.is_set():
                self.stderr_tail.append(str(exc))
                unexpected = True
        finally:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=2)
                    except Exception:  # noqa: BLE001
                        try:
                            proc.kill()
                        except OSError:
                            pass
            remaining = camera.remove_viewer()
            if remaining == 0 and hasattr(self.runtime, "schedule_camera_stop"):
                self.runtime.schedule_camera_stop(4.0)
            with self.lock:
                if self._stop_event.is_set():
                    self.state = "idle"
                    self.message = "直播输出已关闭"
                elif unexpected or proc.returncode not in (0, None):
                    self.state = "error"
                    detail = self.stderr_tail[-1] if self.stderr_tail else f"ffmpeg 退出码 {proc.returncode}"
                    self.message = f"直播编码器异常退出：{detail}"
                    self.enabled = False
                    log(f"[{self.runtime.cfg['name']}] HLS 异常：{detail}")
                else:
                    self.state = "idle"
                    self.enabled = False
                    self.message = "直播输出已结束"

    def poll(self) -> None:
        with self.lock:
            if self.enabled and self.state == "starting" and self.frames_written > 0:
                if self.playlist.exists():
                    self.state = "live"
                    self.message = "HLS 直播输出中"
                elif time.time() - self.started_at > 20:
                    self.state = "error"
                    self.message = "20 秒内未生成 HLS 播放列表：" + (self.stderr_tail[-1] if self.stderr_tail else "请检查相机画面与 ffmpeg")
                    self.enabled = False

    def stop(self) -> dict:
        with self.lock:
            self.enabled = False
            self._stop_event.set()
            proc = self.proc
            thread = self.thread
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        with self.lock:
            if self.state in ("starting", "live"):
                self.state = "idle"
                self.message = "直播输出已关闭"
        return self.meta()

    def meta(self) -> dict:
        self.poll()
        with self.lock:
            return {
                "enabled": bool(self.enabled), "state": self.state, "message": self.message,
                "frames": self.frames_written, "started_at": self.started_at or None,
                "last_frame_age": round(time.time() - self.last_frame_at, 2) if self.last_frame_at else None,
                "playlist_ready": self.playlist.exists() and self.state in ("live", "starting"),
                "path": f"/api/live/hls/{self.runtime.cfg['serial']}/index.m3u8",
                "mode": "hls", "video": "H.264", "container": "HLS / MPEG-TS",
                "fps": self.fps, "bitrate_kbps": self.bitrate_kbps,
            }


class PushOutput:
    """Optional direct RTMP/RTMPS/SRT forwarding. Target URLs are held in memory only."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.lock = threading.RLock()
        self.enabled = False
        self.state = "idle"
        self.message = "未配置推流"
        self.thread = None
        self.proc = None
        self._stop_event = threading.Event()
        self.target = ""
        self.target_masked = ""
        self.started_at = 0.0
        self.frames_written = 0
        self.last_frame_at = 0.0
        self.stderr_tail: deque = deque(maxlen=12)

    def _set(self, state: str, message: str) -> None:
        with self.lock:
            self.state = state
            self.message = message

    def start(self, url: str) -> dict:
        target = validate_push_url(url)
        with self.lock:
            running = self.thread is not None and self.thread.is_alive()
            same_target = self.target == target
        if running:
            if same_target:
                return self.meta()
            self.stop()
        with self.lock:
            ffmpeg = find_ffmpeg(getattr(self.runtime, "base_dir", None))
            if not ffmpeg:
                self._set("error", ffmpeg_help())
                return self.meta()
            if not ffmpeg_has_encoder(ffmpeg, "libx264"):
                self._set("error", "当前 ffmpeg 缺少 libx264 编码器，无法转发推流")
                return self.meta()
            scheme = urlsplit(target).scheme.lower()
            fps = env_int("BAMBU_LIVE_FPS", 15, 5, 30)
            bitrate = env_int("BAMBU_LIVE_BITRATE_KBPS", 2500, 400, 12000)
            cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
                   "-f", "mjpeg", "-use_wallclock_as_timestamps", "1", "-thread_queue_size", "512", "-i", "pipe:0",
                   "-an", "-vf", f"fps={fps},format=yuv420p", "-c:v", "libx264", "-preset", "veryfast",
                   "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-profile:v", "main",
                   "-g", str(fps * 2), "-keyint_min", str(fps), "-sc_threshold", "0",
                   "-b:v", f"{bitrate}k", "-maxrate", f"{bitrate}k", "-bufsize", f"{bitrate * 2}k"]
            if scheme in ("rtmp", "rtmps"):
                cmd += ["-f", "flv"]
            else:
                cmd += ["-f", "mpegts"]
            cmd += [target]
            creation = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.PIPE, bufsize=0, creationflags=creation)
            except OSError as exc:
                self.enabled = False
                self._set("error", f"无法启动推流器：{exc}")
                return self.meta()
            self.proc = proc
            self.target = target
            self.target_masked = mask_target(target)
            self.enabled = True
            self.started_at = time.time()
            self.frames_written = 0
            self.last_frame_at = 0.0
            self.stderr_tail.clear()
            self._stop_event = threading.Event()
            self._set("starting", f"正在连接 {self.target_masked} …")
            threading.Thread(target=self._drain, args=(proc.stderr,), daemon=True).start()
            self.thread = threading.Thread(target=self._run, args=(proc,), daemon=True,
                                           name=f"push-{self.runtime.cfg['serial']}")
            self.thread.start()
            log(f"[{self.runtime.cfg['name']}] 推流转发已请求：{self.target_masked}（{scheme.upper()}）")
            return self.meta()

    def _drain(self, stream) -> None:
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", "replace").strip()
                # Never persist/log a target URL that may contain a stream key.
                if self.target:
                    line = line.replace(self.target, self.target_masked)
                if line and self.target:
                    key = urlsplit(self.target).path.rsplit("/", 1)[-1]
                    if len(key) >= 6:
                        line = line.replace(key, "••••••")
                if line:
                    self.stderr_tail.append(line[-400:])
        except (OSError, ValueError):
            pass

    def _run(self, proc) -> None:
        camera = self.runtime.camera
        camera.add_viewer()
        unexpected = False
        try:
            self.runtime.ensure_camera()
            last = -1
            started = time.monotonic()
            while not self._stop_event.is_set():
                if proc.poll() is not None:
                    unexpected = True
                    break
                seq, data, ctype = camera.snapshot()
                if data and seq != last and ctype == "image/jpeg":
                    last = seq
                    try:
                        proc.stdin.write(data)
                        proc.stdin.flush()
                    except (BrokenPipeError, OSError, ValueError):
                        unexpected = not self._stop_event.is_set()
                        break
                    with self.lock:
                        self.frames_written += 1
                        self.last_frame_at = time.time()
                        if self.state == "starting" and (self.frames_written >= 3 or time.monotonic() - started > 2.5) and proc.poll() is None:
                            self.state = "live"
                            self.message = "推流转发中"
                else:
                    self._stop_event.wait(0.004)
        except Exception as exc:  # noqa: BLE001
            if not self._stop_event.is_set():
                self.stderr_tail.append(str(exc))
                unexpected = True
        finally:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    try:
                        proc.wait(timeout=2)
                    except Exception:  # noqa: BLE001
                        try:
                            proc.kill()
                        except OSError:
                            pass
            remaining = camera.remove_viewer()
            if remaining == 0 and hasattr(self.runtime, "schedule_camera_stop"):
                self.runtime.schedule_camera_stop(4.0)
            with self.lock:
                if self._stop_event.is_set():
                    self.state = "idle"
                    self.message = "推流已停止"
                elif unexpected or proc.returncode not in (0, None):
                    self.state = "error"
                    detail = self.stderr_tail[-1] if self.stderr_tail else f"ffmpeg 退出码 {proc.returncode}"
                    self.message = f"推流连接中断：{detail}"
                    log(f"[{self.runtime.cfg['name']}] 推流中断：{detail}")
                else:
                    self.state = "idle"
                    self.message = "推流已结束"
                self.enabled = False

    def stop(self) -> dict:
        with self.lock:
            self.enabled = False
            self._stop_event.set()
            proc = self.proc
            thread = self.thread
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)
        with self.lock:
            if self.state in ("starting", "live"):
                self.state = "idle"
                self.message = "推流已停止"
        return self.meta()

    def meta(self) -> dict:
        with self.lock:
            return {
                "enabled": bool(self.enabled), "state": self.state, "message": self.message,
                "target": self.target_masked or None, "scheme": urlsplit(self.target).scheme.upper() if self.target else None,
                "frames": self.frames_written, "started_at": self.started_at or None,
                "last_frame_age": round(time.time() - self.last_frame_at, 2) if self.last_frame_at else None,
                "mode": "push",
            }
