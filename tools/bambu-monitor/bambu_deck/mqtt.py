"""Minimal MQTT 3.1.1 client used for the printer's local TLS broker (QoS 0)."""
from __future__ import annotations

import select
import socket
import ssl
import struct
import threading


class MqttError(Exception):
    pass


class MqttAuthError(MqttError):
    pass


def encode_remaining_length(length: int) -> bytes:
    out = bytearray()
    while True:
        byte = length % 128
        length //= 128
        if length:
            byte |= 0x80
        out.append(byte)
        if not length:
            return bytes(out)


def recv_exact(sock, size: int, stopped=None) -> bytes:
    buf = bytearray()
    while len(buf) < size:
        if stopped is not None and stopped():
            raise ConnectionAbortedError("已停止")
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise ConnectionError("连接已被对端关闭")
        buf.extend(chunk)
    return bytes(buf)


class MqttSession:
    """CONNECT / SUBSCRIBE / PUBLISH QoS0 or QoS1 / PING. One session is owned by one worker thread."""

    def __init__(self, host: str, port: int, username: str, password: str,
                 client_id: str, keepalive: int = 60):
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.client_id = client_id
        self.keepalive = keepalive
        self.sock = None
        self._send_lock = threading.Lock()
        self._packet_id = 0

    def connect(self, timeout: float = 6.0) -> None:
        raw = socket.create_connection((self.host, self.port), timeout)
        try:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # printers use an ephemeral self-signed certificate
        self.sock = ctx.wrap_socket(raw, server_hostname=self.host)
        self.sock.settimeout(timeout)
        self._send_connect()
        self._read_connack()
        self.sock.settimeout(30.0)

    def close(self) -> None:
        sock, self.sock = self.sock, None
        if sock is None:
            return
        try:
            self._send_packet(0xE0, b"")
        except OSError:
            pass
        try:
            sock.close()
        except OSError:
            pass

    @staticmethod
    def _utf8(text: str) -> bytes:
        data = text.encode("utf-8")
        return struct.pack("!H", len(data)) + data

    def _send_packet(self, first_byte: int, payload: bytes) -> None:
        if self.sock is None:
            raise ConnectionError("MQTT 未连接")
        packet = bytes([first_byte]) + encode_remaining_length(len(payload)) + payload
        with self._send_lock:
            self.sock.sendall(packet)

    def _send_connect(self) -> None:
        flags = 0x02
        if self.username:
            flags |= 0x80
        if self.password:
            flags |= 0x40
        variable = self._utf8("MQTT") + bytes([4, flags]) + struct.pack("!H", self.keepalive)
        payload = self._utf8(self.client_id)
        if self.username:
            payload += self._utf8(self.username)
        if self.password:
            payload += self._utf8(self.password)
        self._send_packet(0x10, variable + payload)

    def _read_remaining_length(self) -> int:
        value = 0
        multiplier = 1
        for _ in range(4):
            byte = recv_exact(self.sock, 1)[0]
            value += (byte & 0x7F) * multiplier
            if not (byte & 0x80):
                return value
            multiplier *= 128
        raise MqttError("非法的 MQTT 报文长度")

    def read_packet(self, timeout: float):
        """Return (type, flags, payload), or None on read timeout."""
        if self.sock is None:
            raise ConnectionError("MQTT 未连接")
        if not self.sock.pending():
            readable, _, _ = select.select([self.sock], [], [], timeout)
            if not readable:
                return None
        head = recv_exact(self.sock, 1)[0]
        length = self._read_remaining_length()
        body = recv_exact(self.sock, length) if length else b""
        return head >> 4, head & 0x0F, body

    def _read_connack(self) -> None:
        for _ in range(6):
            packet = self.read_packet(6.0)
            if packet is None:
                raise MqttError("等待 CONNACK 超时")
            ptype, _, body = packet
            if ptype != 2:
                continue
            if len(body) < 2:
                raise MqttError("CONNACK 报文异常")
            code = body[1]
            if code == 0:
                return
            if code in (4, 5):
                raise MqttAuthError("访问码错误（MQTT 认证失败）")
            reasons = {1: "协议版本不被支持", 2: "客户端标识被拒绝", 3: "服务不可用"}
            raise MqttError(reasons.get(code, f"MQTT 连接被拒绝（返回码 {code}）"))
        raise MqttError("未收到 CONNACK")

    def subscribe(self, topic: str) -> None:
        self._packet_id = (self._packet_id % 65535) + 1
        body = struct.pack("!H", self._packet_id) + self._utf8(topic) + b"\x00"
        self._send_packet(0x82, body)

    def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        # MQTT PUBLISH variable header: topic first, then (for QoS1) the packet identifier,
        # then the application payload. Order matters; the broker closes malformed packets.
        body = self._utf8(topic)
        if qos == 1:
            self._packet_id = (self._packet_id % 65535) + 1
            body += struct.pack("!H", self._packet_id)
        body += payload.encode("utf-8")
        self._send_packet(0x32 if qos == 1 else 0x30, body)

    def ping(self) -> None:
        self._send_packet(0xC0, b"")

    @staticmethod
    def parse_publish(flags: int, body: bytes):
        if len(body) < 2:
            return None, None
        topic_len = struct.unpack("!H", body[:2])[0]
        if len(body) < 2 + topic_len:
            return None, None
        topic = body[2:2 + topic_len].decode("utf-8", "replace")
        pos = 2 + topic_len
        qos = (flags >> 1) & 0x03
        if qos > 0:
            pos += 2
        return topic, body[pos:]


PUSHALL_PAYLOAD = '{"pushing":{"sequence_id":"0","command":"pushall","version":1,"push_target":1}}'
GET_VERSION_PAYLOAD = '{"info":{"sequence_id":"0","command":"get_version"}}'
