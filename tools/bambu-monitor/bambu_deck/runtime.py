"""LAN-only printer runtime, MQTT worker and offline demo devices."""
from __future__ import annotations

import base64
import copy
import json
import queue
import random
import ssl
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from .control import ControlError, build_control
from .media import CameraState, CameraWorker, HlsOutput, OriginalCameraOutput, PushOutput, friendly_socket_error, validate_push_url
from .mqtt import GET_VERSION_PAYLOAD, MqttAuthError, MqttError, MqttSession, PUSHALL_PAYLOAD
from .rtsp_live import NativeCameraOutput
from .status import AIRDUCT_FANS, LIVEVIEW_CAMERAS, SAFE_THERMAL_STATES, TelemetryStore, packed_temp
from .util import MQTT_PORT, find_ffmpeg, ffmpeg_help, log, sweep_bambu_hosts

LIVEVIEW_HINT = "请在打印机开启“局域网模式实况”。H3C：设置 → 仅局域网 → 局域网模式实况。"
TINY_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=="
)


class PrinterRuntime:
    def __init__(self, cfg: dict, base_dir: Path, live_dir: Path):
        self.cfg = dict(cfg)
        self.cfg["serial"] = str(cfg.get("serial", "")).upper()
        self.cfg["ip"] = str(cfg.get("ip", "")).strip()
        self.cfg["access_code"] = str(cfg.get("access_code", "")).strip()
        self.cfg["name"] = str(cfg.get("name") or f"拓竹 {self.cfg['serial'][-4:]}")
        self.cfg["model"] = str(cfg.get("model") or "")
        self.base_dir = Path(base_dir)
        self.lock = threading.RLock()
        self.telemetry = TelemetryStore(self.cfg.get("model", ""))
        self.connected = False
        self.service_state = "connecting"
        self.message = "正在连接…"
        self.last_report = 0.0
        self.camera = CameraState()
        self.original_camera = OriginalCameraOutput(self)
        self.native_camera = NativeCameraOutput(self)
        self._stop = threading.Event()
        self._mqtt_worker = None
        self._camera_worker = None
        self._camera_stop_timer = None
        self._camera_switch_target = None
        self._camera_switch_deadline = 0.0
        self._camera_switch_label = ""
        self._cmd_seq = 0
        self.lan_reachable = None
        self._last_relocate = 0.0
        self._persist = None
        self.demo = False
        self.live = HlsOutput(self, live_dir)
        self.push = PushOutput(self)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self._stop.clear()
        if not (self.cfg.get("ip") and self.cfg.get("access_code")):
            self.service_state = "config_error"
            self.message = "缺少局域网 IP 或访问码"
            return
        self.service_state = "connecting"
        self.message = "正在连接打印机…"
        log(f"[{self.cfg['name']}] 局域网直连 {self.cfg['ip']}:{MQTT_PORT}（SN {self.cfg['serial']}）")
        self._mqtt_worker = MqttWorker(self)
        self._mqtt_worker.start()

    def set_link_state(self, _kind: str, state: str, message: str = "") -> None:
        with self.lock:
            self.service_state = state
            self.message = message or {"connected": "已连接", "connecting": "正在连接…"}.get(state, "连接中断")
            self.connected = state == "connected"

    def request_pushall(self) -> None:
        worker = self._mqtt_worker
        if worker is not None:
            worker.request_pushall()

    def relocate_if_needed(self) -> None:
        now = time.time()
        with self.lock:
            if now - self._last_relocate < 300:
                return
            self._last_relocate = now
            old = self.cfg.get("ip") or ""
            code = self.cfg.get("access_code") or ""
        if not code:
            return
        try:
            nets = [old.rsplit(".", 1)[0]] if old.count(".") == 3 else None
            hosts = sweep_bambu_hosts(extra_nets=nets)
        except Exception:  # noqa: BLE001
            return
        for ip in hosts:
            if ip == old:
                continue
            probe = MqttSession(ip, MQTT_PORT, "bblp", code,
                                "bambu-deck-find-" + "".join(random.choice("0123456789abcdef") for _ in range(6)))
            try:
                probe.connect(4.0)
            except (MqttAuthError, OSError, ssl.SSLError, MqttError, ConnectionError):
                continue
            finally:
                try:
                    probe.close()
                except OSError:
                    pass
            with self.lock:
                self.cfg["ip"] = ip
                self.lan_reachable = True
            log(f"[{self.cfg['name']}] 打印机换地址：{old or '?'} → {ip}，已自动切换")
            persist = self._persist
            if persist is not None:
                try:
                    persist()
                except Exception:  # noqa: BLE001
                    pass
            return

    def stop(self) -> None:
        self._stop.set()
        worker = self._mqtt_worker
        if worker is not None:
            worker.close()
        self.live.stop()
        self.push.stop()
        self.stop_camera()
        with self.lock:
            self.connected = False
            self.service_state = "stopped"
            self.message = "已停止"

    # -- telemetry ---------------------------------------------------------
    def handle_report(self, payload: bytes, source: str = "lan") -> None:
        try:
            root = json.loads(payload.decode("utf-8", "replace"))
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(root, dict):
            return
        changed = self.telemetry.apply(root, len(payload))
        self._check_camera_switch_report()
        with self.lock:
            self.last_report = time.time()
            if changed and self.service_state != "connected":
                self.service_state = "connected"
                self.connected = True
            if changed:
                model = self.telemetry.status().get("model")
                if model and model != "Bambu":
                    self.cfg["model"] = model

    # -- controls ----------------------------------------------------------
    def control(self, action: str, params: dict, dry_run: bool = False) -> dict:
        params = dict(params or {})
        params["action"] = action
        if not dry_run and not self.connected:
            raise ControlError("打印机未连接，无法发送控制")
        with self.lock:
            self._cmd_seq += 1
            seq = self._cmd_seq
        status = self.telemetry.status()
        payloads, normalized_action, summary = build_control(status, params, seq)
        if dry_run:
            return {"sequence_id": str(seq), "action": normalized_action, "summary": summary,
                    "payloads": payloads, "dry_run": True}
        worker = self._mqtt_worker
        if worker is None:
            raise ControlError("MQTT 尚未连接")
        data = json.dumps(payloads[0], ensure_ascii=False, separators=(",", ":"))
        camera_cmd = payloads[0].get("camera") if isinstance(payloads[0], dict) else None
        worker.publish_command(data, qos=1 if camera_cmd else 0)
        self.telemetry.register_command(str(seq), normalized_action, summary)
        log(f"[{self.cfg['name']}] 控制 #{seq}：{summary}（{normalized_action}）")
        if normalized_action == "camera_switch" and isinstance(camera_cmd, dict):
            target = int(camera_cmd.get("camera_id", 0))
            _, label = LIVEVIEW_CAMERAS.get(target, ("", "摄像头"))
            self._prepare_camera_switch(target, label)
        return {"sequence_id": str(seq), "action": normalized_action, "summary": summary, "count": len(payloads)}

    # -- camera ------------------------------------------------------------
    def _prepare_camera_switch(self, target: int, label: str) -> None:
        """Invalidate the old view after publishing; wait for telemetry confirmation before reopening."""
        self._camera_switch_target = target
        self._camera_switch_label = label
        self._camera_switch_deadline = time.monotonic() + 7.0
        self.stop_camera()
        self.camera.begin_switch(label)

    def _check_camera_switch_report(self) -> None:
        pending = self._camera_switch_target
        if pending is None:
            return
        cameras = self.telemetry.status().get("cameras") or {}
        confirmed = cameras.get("current") == pending
        expired = time.monotonic() >= self._camera_switch_deadline
        if not confirmed and not expired:
            return
        label = self._camera_switch_label or "摄像头"
        self._camera_switch_target = None
        if confirmed:
            log(f"[{self.cfg['name']}] 实况摄像头已由打印机确认为 {label}（id {pending}）")
        else:
            log(f"[{self.cfg['name']}] 摄像头切换等待超时（目标 id {pending}），恢复当前实况")
        if self.camera.viewer_count() > 0 and not self._stop.is_set():
            self.ensure_camera()
        else:
            self.camera.set_state("idle", "相机已停止（按需拉流）")

    def camera_kind(self) -> str:
        status = self.telemetry.status()
        machine = (status.get("model") or status.get("machine") or self.cfg.get("model") or "").upper()
        return "rtsp" if any(token in machine for token in ("X1", "H2", "H3", "P2S", "X2D")) else "tcp"

    def build_rtsp_url(self) -> str:
        raw = (self.telemetry.status().get("rtsp_url") or "").strip()
        code = quote(self.cfg["access_code"], safe="")
        ip = self.cfg.get("ip") or ""
        if raw.lower() == "disable":
            return ""
        if raw:
            parts = urlsplit(raw)
            scheme = (parts.scheme or "rtsps").lower()
            port = parts.port or (322 if scheme == "rtsps" else 554)
            path = parts.path or "/streaming/live/1"
            query = ("?" + parts.query) if parts.query else ""
            host = ip or parts.hostname or ""
            if host:
                return f"{scheme}://bblp:{code}@{host}:{port}{path}{query}"
        if ip and self.cfg.get("access_code"):
            return f"rtsps://bblp:{code}@{ip}:322/streaming/live/1"
        return ""

    def camera_preflight(self) -> str:
        if self.camera_kind() == "rtsp" and not find_ffmpeg(self.base_dir):
            return ffmpeg_help()
        return ""

    def ensure_camera(self) -> None:
        with self.lock:
            timer, self._camera_stop_timer = self._camera_stop_timer, None
        if timer is not None:
            timer.cancel()
        pending = self._camera_switch_target
        if pending is not None:
            cameras = self.telemetry.status().get("cameras") or {}
            if cameras.get("current") == pending:
                self._camera_switch_target = None
            elif time.monotonic() < self._camera_switch_deadline:
                self.camera.set_state("connecting", f"正在切换到{self._camera_switch_label or '摄像头'}…")
                return
            else:
                self._camera_switch_target = None
                log(f"[{self.cfg['name']}] 摄像头切换等待超时，恢复当前实况")
        problem = self.camera_preflight()
        if problem:
            self.camera.set_state("error", problem)
            return
        with self.lock:
            if self._camera_worker is not None and self._camera_worker.is_alive():
                return
            self.camera.set_state("connecting", "正在唤醒局域网相机…")
            self._camera_worker = CameraWorker(self)
            self._camera_worker.start()

    def schedule_camera_stop(self, delay: float = 6.0) -> None:
        with self.lock:
            if self._camera_stop_timer is not None:
                self._camera_stop_timer.cancel()
            timer = threading.Timer(delay, self._stop_camera_if_idle)
            timer.daemon = True
            self._camera_stop_timer = timer
            timer.start()

    def _stop_camera_if_idle(self) -> None:
        if self.camera.viewer_count() == 0:
            self.stop_camera()

    def _stop_mjpeg_camera(self) -> None:
        with self.lock:
            timer, self._camera_stop_timer = self._camera_stop_timer, None
            worker, self._camera_worker = self._camera_worker, None
        if timer is not None:
            timer.cancel()
        if worker is not None:
            worker.stop()
            if worker is not threading.current_thread():
                worker.join(timeout=2.5)
        self.camera.set_state("idle", "相机已停止（按需拉流）")

    def stop_camera(self) -> None:
        self._stop_mjpeg_camera()
        original = getattr(self, "original_camera", None)
        if original is not None:
            original.stop()
        native = getattr(self, "native_camera", None)
        if native is not None:
            native.stop()

    # -- API snapshot ------------------------------------------------------
    def snapshot(self) -> dict:
        with self.lock:
            now = time.time()
            status = self.telemetry.status()
            age = now - self.last_report if self.last_report else None
            serial = self.cfg["serial"]
            return {
                "serial": serial, "name": self.cfg["name"], "ip": self.cfg["ip"],
                "model": status.get("model") or self.cfg.get("model") or "",
                "machine": status.get("machine") or "",
                "demo": bool(self.demo), "lan_only": True, "source": "lan",
                "service_state": self.service_state, "connected": self.connected, "message": self.message,
                "report_age": round(age, 1) if age is not None else None,
                "lan_reachable": self.lan_reachable,
                "camera": self.camera.meta(), "live": self.live.meta(), "push": self.push.meta(),
                "telemetry": self.telemetry.meta(),
                "receipts": [dict(r) for r in list(self.telemetry.receipts)[-8:]],
                "urls": {
                    "stream": f"/api/camera/stream?serial={serial}",
                    "frame": f"/api/camera/frame?serial={serial}",
                    "hls": f"/api/live/hls/{serial}/index.m3u8",
                    "hls_local": f"http://{self.cfg['ip'] or 'NAS-IP'}:8770/api/live/hls/{serial}/index.m3u8",
                },
                "status": status,
            }


class MqttWorker(threading.Thread):
    def __init__(self, runtime: PrinterRuntime):
        super().__init__(daemon=True, name=f"mqtt-{runtime.cfg['serial']}")
        self.runtime = runtime
        self._own_stop = threading.Event()
        self.session = None
        self._push_event = threading.Event()
        self._commands: queue.Queue = queue.Queue(maxsize=64)

    def publish_command(self, payload: str, qos: int = 0) -> None:
        try:
            self._commands.put_nowait((payload, qos))
        except queue.Full as exc:
            raise ControlError("控制命令队列已满，请稍后重试") from exc

    def close(self) -> None:
        self._own_stop.set()

    def stopped(self) -> bool:
        return self._own_stop.is_set() or self.runtime._stop.is_set()

    def request_pushall(self) -> None:
        self._push_event.set()

    def _request_topic(self) -> str:
        return f"device/{self.runtime.cfg['serial']}/request"

    def _report_topic(self) -> str:
        return f"device/{self.runtime.cfg['serial']}/report"

    def run(self) -> None:
        delay = 2.0
        failures = 0
        while not self.stopped():
            try:
                self._session()
                delay = 2.0
                failures = 0
            except MqttAuthError as exc:
                self.runtime.set_link_state("lan", "auth_error", str(exc))
                log(f"[{self.runtime.cfg['name']}] {exc}")
                delay = 15.0
            except (OSError, ssl.SSLError, MqttError, ConnectionError, TimeoutError) as exc:
                if self.stopped():
                    break
                message = friendly_socket_error(exc)
                self.runtime.set_link_state("lan", "network_error", message)
                log(f"[{self.runtime.cfg['name']}] {message}")
                failures += 1
                if failures % 3 == 0:
                    threading.Thread(target=self.runtime.relocate_if_needed, daemon=True).start()
                delay = min(delay * 1.6, 20.0)
            except Exception as exc:  # noqa: BLE001
                if self.stopped():
                    break
                self.runtime.set_link_state("lan", "network_error", f"内部错误：{exc}")
                log(f"[{self.runtime.cfg['name']}] 内部错误：{exc!r}")
                delay = 10.0
            self._own_stop.wait(delay)

    def _session(self) -> None:
        rt = self.runtime
        rt.set_link_state("lan", "connecting", "正在连接打印机…")
        client_id = "bambu-deck-" + "".join(random.choice("0123456789abcdef") for _ in range(8))
        session = MqttSession(host=rt.cfg["ip"], port=MQTT_PORT, username="bblp",
                              password=rt.cfg["access_code"], client_id=client_id)
        session.connect(6.0)
        self.session = session
        try:
            session.subscribe(self._report_topic())
            time.sleep(0.15)
            session.publish(self._request_topic(), PUSHALL_PAYLOAD)
            session.publish(self._request_topic(), GET_VERSION_PAYLOAD)
            while True:
                try:
                    self._commands.get_nowait()
                except queue.Empty:
                    break
            rt.set_link_state("lan", "connected", "局域网直连")
            log(f"[{rt.cfg['name']}] MQTT 已连接，订阅 {self._report_topic()}")
            last_rx = time.time()
            last_ping = time.time()
            last_push = time.time()
            while not self.stopped():
                packet = session.read_packet(0.5)
                now = time.time()
                if packet is not None:
                    last_rx = now
                    ptype, flags, body = packet
                    if ptype == 3:
                        topic, payload = MqttSession.parse_publish(flags, body)
                        if topic == self._report_topic() and payload:
                            rt.handle_report(payload)
                    elif ptype == 13:
                        pass
                else:
                    remote = session.sock
                    if remote is not None and remote.fileno() < 0:
                        raise ConnectionError("连接已断开")
                while not self.stopped():
                    try:
                        command, qos = self._commands.get_nowait()
                    except queue.Empty:
                        break
                    session.publish(self._request_topic(), command, qos=qos)
                if now - last_rx > 90:
                    raise MqttError("心跳超时，准备重连")
                if now - last_ping > 30:
                    session.ping()
                    last_ping = now
                if self._push_event.is_set():
                    self._push_event.clear()
                    session.publish(self._request_topic(), PUSHALL_PAYLOAD)
                    last_push = now
                elif now - last_push > 300:
                    session.publish(self._request_topic(), PUSHALL_PAYLOAD)
                    last_push = now
        finally:
            self.session = None
            session.close()
            if not self.stopped():
                rt.set_link_state("lan", "connecting", "连接中断，正在重连…")


# ───────────────────────────── offline demo ─────────────────────────────

def _demo_ams(trays_spec: list, *, active: int) -> dict:
    trays = []
    for i in range(9):
        if i < len(trays_spec) and trays_spec[i]:
            typ, color, remain = trays_spec[i]
            trays.append({"id": str(i), "tray_type": typ, "tray_color": color + "FF", "cols": [color + "FF"],
                          "remain": str(remain if remain is not None else -1), "remain_g": str(round((remain or 0) * 10)) if remain is not None else "-1",
                          "print_status": 1 if remain is not None else 0, "tray_sub_brands": "演示数据",
                          "nozzle_temp_min": "230" if typ == "PETG" else "190" if typ in ("PLA", "HIPS") else "230",
                          "nozzle_temp_max": "270" if typ == "PETG" else "240" if typ in ("PLA", "HIPS") else "270"})
        else:
            trays.append({"id": str(i)})
    bits = sum(1 << (28 + i) for i in range(len(trays_spec)) if trays_spec[i]) if trays_spec else 0
    return {"ams": [{"id": "32", "info": "240002006", "tray": trays, "zone_info": [
        {"dry_setting": {"dry_duration": -1, "dry_filament": "", "dry_temperature": -1}, "dry_time": 0,
         "humidity": "5", "humidity_raw": "19", "temp": "27.9", "zone_id": 0, "zone_slots": [5, 7]},
        {"dry_setting": {"dry_duration": -1, "dry_filament": "", "dry_temperature": -1}, "dry_time": 0,
         "humidity": "4", "humidity_raw": "19", "temp": "30.2", "zone_id": 1, "zone_slots": [0, 1, 2, 3, 4, 6, 8]},
    ]}], "tray_now": str(active), "tray_exist_bits": format(bits, "x"), "tray_read_done_bits": format(bits, "x")}


def _demo_raw(scenario: str) -> dict:
    running = scenario == "printing"
    now_nozzle = [36, 38, 39, 0, 40, 41, 40, 39, 39]
    targets = [0] * 9
    if running:
        now_nozzle[3], targets[3] = 245, 245
    colors = ["61C680", "D8E0E8", "AE96D4", "F4F1E8", "F7D959", "DE5C55", "62B6E8", "F59E42", "444444"]
    types = ["PETG", "PLA", "PETG", "PETG", "PETG", "PETG", "HIPS", "TPU", "PLA"]
    hotends = []
    for i in range(9):
        mounted = running and i == 3
        hotends.append({"addr_id": i, "id": 0 if mounted else 16 + i, "base_type": 0,
                        "color_m": colors[i] + "FF", "diameter": 0.4, "fila_id": "GFG00" if types[i] == "PETG" else "GFA00",
                        "p_t": 31000 + i * 1723, "rfid": 3, "sn": f"DEMO{i:04d}", "snow": 8192 + i,
                        "stat": 160, "temp": (targets[i] << 16) | now_nozzle[i], "tm": 350, "type": "HS01", "wear": 0.0})
    if running:
        states = {16: 20, 32: 10, 48: 30, 160: 10, 240: 30}
        chamber = (0 << 16) | 35
        fans = {"part": 20, "right": 10, "exhaust": 30, "left": 10, "chamber": 30}
    else:
        states = {16: 0, 32: 0, 48: 0, 160: 0, 240: 0}
        chamber = 25
        fans = {}
    funcs = {16: 0, 32: 6, 48: 2, 160: 5, 240: 10}
    raw_print = {
        "command": "push_status", "sequence_id": "2021", "model_id": "N10", "ver": "20018",
        "gcode_state": "RUNNING" if running else "IDLE",
        "mc_percent": 58 if running else 0, "mc_remaining_time": 142 if running else 0, "remain_time": 142 if running else 0,
        "layer_num": 114 if running else 0, "total_layer_num": 196 if running else 0,
        "subtask_name": "Aurora 涡环灯罩 · Plate 1" if running else "",
        "gcode_file": "/data/Metadata/plate_1.gcode" if running else "", "gcode_start_time": "1797936000" if running else "0",
        "task_id": "DEMO-261222-01" if running else "0", "job_id": "DEMO-261222-01" if running else "0",
        "plate_idx": 1, "plate_id": 1,
        "nozzle_temper": targets[3] if running else 32.0, "nozzle_target_temper": targets[3],
        "bed_temper": 70.0 if running else 23.5, "bed_target_temper": 70 if running else 0,
        "spd_lvl": 2 if running else 0, "spd_mag": 100 if running else 0,
        "wifi_signal": "-48dBm", "nozzle_diameter": "0.4", "nozzle_type": "HS01-0.4",
        "fun": "10021FD1BB0F9CB7", "print_error": 0, "mc_err": 0, "fail_reason": "0", "hms": [],
        "print_nozzle_list": [3, 6] if running else [], "print_nozzle_list_cur_idx": 0,
        "lights_report": [{"node": "chamber_light", "mode": "on" if running else "off"},
                          {"node": "work_light", "mode": "flashing" if running else "on"}],
        "ams": _demo_ams([(types[i], colors[i], [None, None, None, 62, None, None, 81, 44][i]) for i in range(8)], active=3),
        "device": {
            "type": 1,
            "bed": {"info": {"temp": ((70 if running else 0) << 16) | (70 if running else 23)}, "state": 2 if running else 0},
            "ctc": {"info": {"temp": chamber}, "state": 1 if running else 0},
            "extruder": {"state": 1, "info": [{"id": 0, "temp": ((targets[3] if running else 0) << 16) | (245 if running else 32), "hnow": 0}]},
            "nozzle": {"info": hotends, "exist": 0x1F700001, "src_id": 19 if running else 0, "tar_id": 19 if running else 0,
                       "state": 2101248 if running else 0, "hc": 511},
            "airduct": {"modeCur": 0, "subMode": 0, "version": 1, "modeList": [{"modeId": 0, "ctrl": [16, 32, 160, 48, 240], "off": []},
                                                                              {"modeId": 1, "ctrl": [16, 160, 240], "off": []}],
                        "parts": [{"id": rid, "func": funcs[rid], "range": 6553600, "state": states[rid], "tar_state": states[rid]}
                                  for rid in (16, 32, 160, 48, 240)]},
            "storage": [{"name": "usb", "total": "61423936", "used": "38251424"}],
            "fan": 415209, "holder": {"pos": 0, "stat": 0, "job": 0},
        },
        "aux": "2801004", "fun2": "2119F833B7F",
        "ipcam": {"rtsp_url": "rtsps://192.168.31.170:322/streaming/live/1", "liveview_preview": True,
                  "cam_present": [1, 5, 4], "current_liveview": 5, "support_liveview_cams": [5, 4],
                  "enable_record_cams": [5, 4], "resolution": "1080p"},
        "cooling_fan_speed": str(round(fans.get("part", 0) * 15 / 100)), "heatbreak_fan_speed": "15" if running else "0",
        "big_fan1_speed": str(round(fans.get("right", 0) * 15 / 100)), "big_fan2_speed": str(round(fans.get("exhaust", 0) * 15 / 100)),
        "fan_gear": int(round(fans.get("exhaust", 0) * 255 / 100)) << 16 | int(round(fans.get("right", 0) * 255 / 100)) << 8 | int(round(fans.get("part", 0) * 255 / 100)),
    }
    info = {"command": "get_version", "sequence_id": "0", "module": [
        {"name": "ota", "product_name": "Bambu Lab H3C", "sw_ver": "01.01.03.39", "hw_ver": "", "visible": True},
        {"name": "n10a", "product_name": "AMS 3H", "sw_ver": "02.10.32.99", "hw_ver": "N10A05", "visible": True},
    ]}
    return {"print": raw_print, "info": info}


class DemoRuntime(PrinterRuntime):
    """Offline H3C twin with authentic report shape, synthetic frames, instant local state."""

    def __init__(self, cfg: dict, scenario: str, base_dir: Path, live_dir: Path):
        super().__init__(cfg, base_dir, live_dir)
        self.demo = True
        self._scenario = scenario
        self.connected = True
        self.service_state = "connected"
        self.message = "演示数据 · 不连接真实打印机"
        self.lan_reachable = True
        self._frames: list[bytes] = []
        self._demo_thread = None
        raw = _demo_raw(scenario)
        self.telemetry.raw = raw
        self._seed_telemetry()
        self.cfg["model"] = "H3C"

    def _seed_telemetry(self) -> None:
        raw = self.telemetry.raw
        payload = json.dumps(raw, ensure_ascii=False).encode("utf-8")
        now = time.time()
        self.telemetry.reports = 128
        self.telemetry.bytes = len(payload) * 128
        self.telemetry.last_bytes = len(payload)
        self.telemetry.last_report_at = now
        self.telemetry.first_report_at = now - 360
        self.last_report = now

    def start(self) -> None:
        self._stop.clear()
        if not self._frames:
            demo_dir = self.base_dir / "web" / "demo"
            for path in sorted(demo_dir.glob("live-*.jpg")):
                try:
                    self._frames.append(path.read_bytes())
                except OSError:
                    pass
            if not self._frames:
                self._frames = [TINY_JPEG]
        self.camera.set_decoder("DEMO · 合成演示信号")
        self._demo_thread = threading.Thread(target=self._loop, daemon=True, name=f"demo-{self.cfg['serial']}")
        self._demo_thread.start()

    def _loop(self) -> None:
        index = 0
        last_count = time.time()
        while not self._stop.is_set():
            frame = self._frames[index % len(self._frames)]
            index += 1
            self.camera.set_frame(frame, "image/jpeg")
            now = time.time()
            if now - last_count >= 1.0:
                self.telemetry.reports += max(1, int(now - last_count))
                self.telemetry.bytes += len(frame)
                self.telemetry.last_report_at = now
                self.telemetry.last_report_bytes = self.telemetry.last_bytes
                self.telemetry.last_raw_seq += 1
                self.last_report = now
                last_count = now
            self._stop.wait(0.075)

    def ensure_camera(self) -> None:
        return

    def schedule_camera_stop(self, delay: float = 6.0) -> None:
        return

    def stop_camera(self) -> None:
        return

    def request_pushall(self) -> None:
        self._seed_telemetry()

    def camera_preflight(self) -> str:
        return ""

    def stop(self) -> None:
        self.live.stop()
        self.push.stop()
        self._stop.set()
        thread = self._demo_thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def control(self, action: str, params: dict, dry_run: bool = False) -> dict:
        params = dict(params or {})
        params["action"] = action
        with self.lock:
            self._cmd_seq += 1
            seq = self._cmd_seq
            payloads, normalized_action, summary = build_control(self.telemetry.status(), params, seq)
            if not dry_run:
                self._apply_demo(payloads[0])
                self._seed_telemetry()
                self.telemetry.register_command(str(seq), normalized_action, summary)
                item = self.telemetry.pending[str(seq)]
                item.update({"state": "acked", "result": "success", "acked_at": time.time()})
        if dry_run:
            return {"sequence_id": str(seq), "action": normalized_action, "summary": summary,
                    "payloads": payloads, "dry_run": True}
        return {"sequence_id": str(seq), "action": normalized_action, "summary": summary, "count": len(payloads)}

    def _apply_demo(self, payload: dict) -> None:
        raw = self.telemetry.raw
        p = raw["print"]
        if "print" in payload:
            cmd = payload["print"]
            name = str(cmd.get("command") or "")
            if name == "pause":
                p["gcode_state"] = "PAUSED"
            elif name == "resume":
                p["gcode_state"] = "RUNNING"
            elif name == "stop":
                p["gcode_state"] = "IDLE"
                p["mc_percent"] = 0
                p["mc_remaining_time"] = 0
                p["layer_num"] = 0
                p["nozzle_target_temper"] = 0
                p["bed_target_temper"] = 0
                p["device"]["extruder"]["info"][0]["temp"] = int(p["nozzle_temper"]) & 0xFFFF
                p["device"]["bed"]["info"]["temp"] = int(p["bed_temper"]) & 0xFFFF
                for h in p["device"]["nozzle"]["info"]:
                    if h.get("id", 0) < 16:
                        h["temp"] = h["temp"] & 0xFFFF
                p["device"]["ctc"]["info"]["temp"] = p["device"]["ctc"]["info"]["temp"] & 0xFFFF
            elif name == "print_speed":
                p["spd_lvl"] = int(cmd.get("param", 2))
                p["spd_mag"] = {1: 50, 2: 100, 3: 125, 4: 166}.get(p["spd_lvl"], 100)
            elif name == "set_nozzle_temp":
                target = int(cmd["target_temp"])
                p["nozzle_target_temper"] = target
                p["device"]["extruder"]["info"][0]["temp"] = (target << 16) | int(p["nozzle_temper"])
                for h in p["device"]["nozzle"]["info"]:
                    if h.get("id", 0) < 16:
                        h["temp"] = (target << 16) | (h["temp"] & 0xFFFF)
            elif name == "set_bed_temp":
                target = int(cmd["temp"])
                p["bed_target_temper"] = target
                p["device"]["bed"]["info"]["temp"] = (target << 16) | int(p["bed_temper"])
            elif name == "set_ctt":
                target = int(cmd["ctt_val"])
                current = p["device"]["ctc"]["info"]["temp"] & 0xFFFF
                p["device"]["ctc"]["info"]["temp"] = (target << 16) | current
            elif name == "ams_change_filament":
                # Demo twin: reflect the requested feeder immediately. Real AMS 3H
                # progress is reported by the printer asynchronously via tray_now.
                if int(cmd.get("target", -1)) == 255:
                    p["ams"]["tray_now"] = "255"
                else:
                    p["ams"]["tray_now"] = str(int(cmd.get("slot_id", 0)))
            elif name == "set_fan":
                idx = int(cmd["fan_index"])
                for rid, spec in AIRDUCT_FANS.items():
                    if spec["index"] == idx:
                        for part in p["device"]["airduct"]["parts"]:
                            if part["id"] == rid:
                                part["state"] = part["tar_state"] = int(cmd["speed"])
        elif "camera" in payload:
            cmd = payload["camera"]
            if cmd.get("command") == "change_liveview_cam_idx" and isinstance(p.get("ipcam"), dict):
                p["ipcam"]["current_liveview"] = int(cmd["camera_id"])
        elif "system" in payload:
            cmd = payload["system"]
            if cmd.get("command") == "ledctrl" and cmd.get("led_node") == "chamber_light":
                mode = "on" if cmd.get("led_mode") == "on" else "off"
                for light in p.get("lights_report", []):
                    if light.get("node") == "chamber_light":
                        light["mode"] = mode
