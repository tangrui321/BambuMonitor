"""Tiny pure-Python Bambu RTSPS client + H.264 RTP depacketizer for the lean Windows build.

No FFmpeg / browser engine is embedded: the Python server authenticates to the printer over
RTSPS (Digest auth), receives H.264 RTP over the interleaved TCP connection and sends Annex-B
access units to the local UI, where the system browser's native WebCodecs VideoDecoder renders
them. Video decoding therefore stays on the viewing device just like the original H.264 path.
"""
from __future__ import annotations

import base64
import hashlib
import re
import socket
import ssl
import struct
import threading
import time
from urllib.parse import unquote, urlsplit

START = b"\x00\x00\x00\x01"


class RtspError(RuntimeError):
    pass


class NativeSession:
    def __init__(self, runtime):
        self.runtime = runtime
        self.sock = None
        self.buf = bytearray()
        self.pending = []
        self.cseq = 0
        self.realm = ""
        self.nonce = ""
        self.session_id = ""
        self.sps = b""
        self.pps = b""
        self.codec = "avc1.641029"
        self.closed = False
        self.stop_event = threading.Event()

    # -- small buffered helpers ------------------------------------------------
    def _fill(self, n: int, timeout: float | None = None) -> None:
        if timeout is not None:
            self.sock.settimeout(timeout)
        while len(self.buf) < n:
            chunk = self.sock.recv(max(65536, n - len(self.buf)))
            if not chunk:
                raise RtspError("打印机关闭了 RTSPS 连接")
            self.buf.extend(chunk)

    def _read_rtsp(self, timeout: float = 8.0):
        """Return (status, headers, body) while queueing any interleaved RTP received in between."""
        deadline = time.monotonic() + timeout
        self.sock.settimeout(0.5)
        while True:
            if time.monotonic() > deadline:
                raise RtspError("RTSP 协商超时")
            if self.buf.startswith(b"$"):
                if len(self.buf) < 4:
                    self._fill(4, 0.5)
                ln = struct.unpack_from(">H", self.buf, 2)[0]
                if len(self.buf) < 4 + ln:
                    self._fill(4 + ln, 0.5)
                ch = self.buf[1]
                payload = bytes(self.buf[4:4 + ln])
                del self.buf[:4 + ln]
                if ch == 0:
                    self.pending.append(payload)
                continue
            if not self.buf:
                try:
                    self._fill(1, 0.5)
                except (socket.timeout, TimeoutError):
                    continue
            if not self.buf.lstrip().startswith(b"RTSP/"):
                # tolerate stray bytes/RTP from an earlier message
                idx = self.buf.find(b"RTSP/")
                if idx < 0:
                    del self.buf[:-4]
                    try:
                        self._fill(max(len(self.buf) + 1, 4), 0.5)
                    except (socket.timeout, TimeoutError):
                        pass
                    continue
                del self.buf[:idx]
            term = self.buf.find(b"\r\n\r\n")
            if term < 0:
                try:
                    self._fill(len(self.buf) + 1, 0.5)
                except (socket.timeout, TimeoutError):
                    continue
                continue
            head = bytes(self.buf[:term]).decode("latin1", "replace")
            lines = head.split("\r\n")
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            try:
                clen = int(headers.get("content-length", "0") or 0)
            except ValueError:
                clen = 0
            total = term + 4 + clen
            if len(self.buf) < total:
                try:
                    self._fill(total, 0.5)
                except (socket.timeout, TimeoutError):
                    continue
            body = bytes(self.buf[term + 4:total])
            del self.buf[:total]
            return lines[0], headers, body

    def _authorization(self, method: str, uri: str) -> str:
        ha1 = hashlib.md5(f"bblp:{self.realm}:{self.password}".encode("utf-8")).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode("utf-8")).hexdigest()
        resp = hashlib.md5(f"{ha1}:{self.nonce}:{ha2}".encode("utf-8")).hexdigest()
        return (f'Digest username="bblp", realm="{self.realm}", nonce="{self.nonce}", '
                f'uri="{uri}", response="{resp}"')

    def _drop_interleaved_while_text(self):
        if self.buf.startswith(b"$"):
            return True
        return False

    def _request(self, method: str, uri: str, extra: dict | None = None, authorize: bool = True):
        self.cseq += 1
        lines = [f"{method} {uri} RTSP/1.0", f"CSeq: {self.cseq}", "User-Agent: BambuDeck-Lean/1.0"]
        if authorize:
            lines.append("Authorization: " + self._authorization(method, uri))
        for k, v in (extra or {}).items():
            lines.append(f"{k}: {v}")
        try:
            self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("latin1"))
        except OSError as exc:
            raise RtspError("RTSPS 发送失败：" + str(exc)) from exc
        # Drain any interleaved RTP that arrives while waiting for the text response.
        status, hdrs, body = self._read_rtsp(8.0)
        if "www-authenticate" in hdrs and (" 401 " in status or " 401" in status):
            m = re.search(r'realm="([^"]*)"', hdrs["www-authenticate"])
            self.realm = m.group(1) if m else self.realm
            m = re.search(r'nonce="([^"]*)"', hdrs["www-authenticate"])
            self.nonce = m.group(1) if m else self.nonce
        return status, hdrs, body

    def connect(self) -> None:
        url = self.runtime.build_rtsp_url()
        if not url:
            raise RtspError("未获取到 RTSPS 地址；请确认打印机已开启局域网实况")
        p = urlsplit(url)
        if not p.hostname:
            raise RtspError("RTSPS 地址无效")
        self.host = p.hostname
        self.port = p.port or 322
        self.path = p.path or "/streaming/live/1"
        self.password = unquote(p.password or "") or str(self.runtime.cfg.get("access_code", ""))
        base = f"rtsps://{self.host}:{self.port}{self.path}"
        self._base = base
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            raw = socket.create_connection((self.host, self.port), timeout=5.0)
            self.sock = ctx.wrap_socket(raw, server_hostname=self.host)
        except OSError as exc:
            raise RtspError("无法连接打印机 RTSPS：" + str(exc)) from exc
        self.sock.settimeout(5.0)

        # OPTIONS (unauthenticated)
        self._request("OPTIONS", base, authorize=False)
        # DESCRIBE: first call obtains the Digest challenge, second authenticates.
        status, hdrs, body = self._request("DESCRIBE", base, {"Accept": "application/sdp"}, authorize=False)
        if " 401" in status:
            status, hdrs, body = self._request("DESCRIBE", base, {"Accept": "application/sdp"}, authorize=True)
        if " 200" not in status:
            raise RtspError("RTSPS 认证失败（HTTP/RTSP 状态：" + status + "）；请检查访问码")
        sdp = body.decode("utf-8", "replace")
        m = re.search(r'a=rtpmap:\d+\s+H264/90000', sdp)
        if not m:
            raise RtspError("打印机视频不是 H.264，精简版不支持此相机格式")
        m = re.search(r'a=fmtp:\d+\s+([^\r\n]+)', sdp)
        fmtp = m.group(1) if m else ""
        m = re.search(r'profile-level-id=([0-9a-fA-F]{6})', fmtp)
        if m:
            self.codec = "avc1." + m.group(1).lower()
        m = re.search(r'sprop-parameter-sets=([^;\r\n\s]+)', fmtp)
        if not m:
            raise RtspError("打印机的 H.264 流缺少 SPS/PPS 参数")
        try:
            parts = m.group(1).strip().split(",")
            self.sps = base64.b64decode(parts[0])
            self.pps = base64.b64decode(parts[1])
        except Exception as exc:  # noqa: BLE001
            raise RtspError("无法解析 H.264 SPS/PPS：" + str(exc)) from exc
        controls = [x.strip() for x in re.findall(r'a=control:([^\r\n]+)', sdp) if x.strip() not in ('', '*')]
        control = controls[-1] if controls else 'track1'
        if control.startswith("rtsp://") or control.startswith("rtsps://"):
            setup_uri = control
        else:
            setup_uri = f"rtsps://{self.host}{self.path.rstrip('/')}/{control.lstrip('/')}"

        status, hdrs, _ = self._request("SETUP", setup_uri,
                                        {"Transport": "RTP/AVP/TCP;unicast;interleaved=0-1"}, authorize=True)
        if " 200" not in status:
            raise RtspError("RTSPS SETUP 失败：" + status)
        self.session_id = hdrs.get("session", "").split(";")[0]
        play_uri = f"rtsps://{self.host}{self.path.rstrip('/')}/"
        status, hdrs, _ = self._request("PLAY", play_uri,
                                        {"Range": "npt=0.000-", "Session": self.session_id}, authorize=True)
        if " 200" not in status:
            raise RtspError("RTSPS PLAY 失败：" + status)
        self.sock.settimeout(1.0)

    # -- RTP / H264 depacketization ------------------------------------------
    def _next_rtp(self):
        if self.pending:
            return self.pending.pop(0)
        deadline = time.monotonic() + 4.0
        while not self.closed and not self.stop_event.is_set():
            if time.monotonic() > deadline:
                raise RtspTimeout("等待相机画面超时")
            if self.buf.startswith(b"$"):
                if len(self.buf) < 4:
                    try:
                        self._fill(4, 0.25)
                    except (socket.timeout, TimeoutError):
                        if self.closed or self.stop_event.is_set():
                            return None
                        continue
                ln = struct.unpack_from(">H", self.buf, 2)[0]
                if len(self.buf) < 4 + ln:
                    try:
                        self._fill(4 + ln, 0.5)
                    except (socket.timeout, TimeoutError):
                        if self.closed or self.stop_event.is_set():
                            return None
                        continue
                ch = self.buf[1]
                payload = bytes(self.buf[4:4 + ln])
                del self.buf[:4 + ln]
                if ch == 0:
                    return payload
                continue
            if self.buf:
                # Server RTSP text/keepalive: consume it and continue.
                try:
                    self._read_rtsp(0.5)
                except (RtspError, RtspTimeout):
                    pass
                continue
            try:
                self._fill(1, 0.25)
            except (socket.timeout, TimeoutError):
                if self.closed or self.stop_event.is_set():
                    return None
                continue
            except (OSError, ssl.SSLError) as exc:
                if self.closed or self.stop_event.is_set():
                    return None
                raise RtspError("相机连接中断：" + str(exc)) from exc
        return None

    def packets(self):
        """Yield framing: >I length, >B flags (bit0 keyframe), >Q timestamp_us, Annex-B payload."""
        state = {"cur_ts": None, "nals": [], "fu": None, "base": None, "last": None, "ext": 0,
                 "seen_key": False, "ts_us": 0}
        def flush():
            nals = state["nals"]; state["nals"] = []
            if not nals:
                return None
            types = {n[0] & 0x1f for n in nals if n}
            has_idr = 5 in types
            has_vcl = bool(types & {1, 2, 3, 4, 5})
            if not has_vcl:
                return None
            if not state["seen_key"]:
                if not has_idr:
                    return None
                state["seen_key"] = True
            out_nals = list(nals)
            if has_idr and not (7 in types and 8 in types):
                out_nals = [self.sps, self.pps] + out_nals
            data = b"".join(START + n for n in out_nals)
            flags = 1 if has_idr else 0
            return struct.pack(">IBQ", len(data), flags, state["ts_us"]) + data

        while not self.closed and not self.stop_event.is_set() and not self.runtime._stop.is_set():
            rtp = self._next_rtp()
            if rtp is None:
                if self.closed or self.stop_event.is_set():
                    break
                continue
            if len(rtp) < 12:
                continue
            b0 = rtp[0]
            if (b0 >> 6) != 2:
                continue
            b1 = rtp[1]; marker = bool(b1 & 0x80); pt = b1 & 0x7f
            seq, ts, _ssrc = struct.unpack(">HII", rtp[2:12])
            off = 12 + 4 * (b0 & 0x0f)
            if b0 & 0x10:
                if len(rtp) < off + 4:
                    continue
                ext_len = struct.unpack(">H", rtp[off + 2:off + 4])[0]
                off += 4 + 4 * ext_len
            payload = rtp[off:]
            if not payload:
                continue
            if state["cur_ts"] is None:
                state["cur_ts"] = ts; state["base"] = ts; state["last"] = ts; state["ext"] = 0
            elif ts != state["cur_ts"]:
                pkt = flush()
                if pkt is not None:
                    yield pkt
                delta = (ts - state["last"]) & 0xFFFFFFFF
                if delta >= 0x80000000:
                    delta -= 0x100000000
                state["ext"] += delta; state["last"] = ts; state["cur_ts"] = ts
            state["ts_us"] = max(0, state["ext"] * 1000000 // 90000)
            typ = payload[0] & 0x1f
            if 1 <= typ <= 23:
                state["nals"].append(payload)
            elif typ == 24:  # STAP-A
                pos = 1
                while pos + 2 <= len(payload):
                    ln = struct.unpack_from(">H", payload, pos)[0]; pos += 2
                    if ln <= 0 or pos + ln > len(payload):
                        break
                    state["nals"].append(payload[pos:pos + ln]); pos += ln
            elif typ == 28:  # FU-A
                if len(payload) < 2:
                    continue
                fu = payload[1]; start = bool(fu & 0x80); end = bool(fu & 0x40); nt = fu & 0x1f
                if start:
                    state["fu"] = bytearray([(payload[0] & 0xe0) | nt]) + bytearray(payload[2:])
                elif state["fu"] is not None:
                    state["fu"].extend(payload[2:])
                    if end:
                        state["nals"].append(bytes(state["fu"])); state["fu"] = None
            if marker:
                pkt = flush()
                if pkt is not None:
                    yield pkt

    def close(self) -> None:
        self.closed = True
        if self.stop_event is not None:
            self.stop_event.set()
        sock = self.sock
        self.sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass


class RtspTimeout(RtspError):
    pass


class NativeCameraOutput:
    """Owner object stored on PrinterRuntime; only one lean raw viewer at a time."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.lock = threading.RLock()
        self.session = None

    def start(self) -> NativeSession:
        with self.lock:
            if self.session is not None and not self.session.closed:
                raise RtspError("原始流预览正在使用；同一台打印机只允许一个原始画质查看页")
            try:
                self.runtime._stop_mjpeg_camera()
                self.runtime.original_camera.stop()
            except Exception:  # noqa: BLE001
                pass
            s = NativeSession(self.runtime)
            s.connect()
            self.session = s
            return s

    def release(self, session=None) -> None:
        with self.lock:
            s = self.session if session is None else session
            if self.session is s:
                self.session = None
        if s is not None:
            s.close()

    def stop(self) -> None:
        with self.lock:
            s = self.session
            self.session = None
        if s is not None:
            s.close()
