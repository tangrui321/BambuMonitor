"""Application state: local-only configuration, device registry and API facade."""
from __future__ import annotations

import ipaddress
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from . import __version__
from .control import ControlError
from .runtime import DemoRuntime, PrinterRuntime
from .util import (discover, find_ffmpeg, ffmpeg_has_encoder, log, normalize_serial,
                   sweep_bambu_hosts)

DEFAULT_BASE_DIR = Path(__file__).resolve().parent.parent


class App:
    def __init__(self, config_path: Path, demo: bool = False, base_dir: Path | None = None,
                 live_dir: Path | None = None):
        self.config_path = Path(config_path)
        self.demo = demo
        self.base_dir = Path(base_dir) if base_dir else DEFAULT_BASE_DIR
        env_live = os.environ.get("BAMBU_LIVE_DIR", "").strip()
        self.live_dir = Path(live_dir) if live_dir else Path(env_live) if env_live else Path(tempfile.gettempdir()) / "bambu-deck-live"
        self.live_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.printers: dict[str, PrinterRuntime] = {}
        self.discover_lock = threading.Lock()
        self.features = {"camera": True, "control": True}
        if demo:
            self._add_demo()
        else:
            self._load_config()

    # -- configuration -----------------------------------------------------
    def _load_config(self) -> None:
        if not self.config_path.exists():
            return
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            log(f"读取配置失败：{exc}")
            return
        if not isinstance(data, dict):
            log("配置文件不是 JSON 对象，已忽略")
            return
        migrate = int(data.get("version") or 0) < 3 or "cloud" in data
        if isinstance(data.get("features"), dict):
            for key in self.features:
                if key in data["features"]:
                    self.features[key] = bool(data["features"][key])
        elif int(data.get("version") or 0) < 3:
            # Legacy v2 module flags: defaults were all-off.  A v2 install with
            # explicit control/camera flags keeps them; otherwise enable both.
            mods = data.get("modules") if isinstance(data.get("modules"), dict) else {}
            if mods:
                self.features["camera"] = bool(mods.get("camera", True))
                self.features["control"] = bool(mods.get("control", True))
        candidates = []
        for item in data.get("printers") or []:
            if isinstance(item, dict):
                candidates.append(item)
        # Recover LAN-bound devices from v2 archives that only kept them in cloud.lan.
        legacy_lan = ((data.get("cloud") or {}).get("lan") if isinstance(data.get("cloud"), dict) else None) or {}
        if isinstance(legacy_lan, dict):
            known = {normalize_serial(str(x.get("serial", ""))) for x in candidates}
            for serial, profile in legacy_lan.items():
                sn = normalize_serial(str(serial))
                if sn and sn not in known and isinstance(profile, dict) and profile.get("ip") and profile.get("access_code"):
                    item = dict(profile)
                    item["serial"] = sn
                    item.setdefault("name", f"拓竹 {sn[-4:]}")
                    candidates.append(item)
        for item in candidates:
            try:
                self.add_printer(item, save=False, announce=False)
            except ValueError as exc:
                log(f"跳过无效配置项：{exc}")
        if migrate:
            self._save_config()
            log("配置已迁移为 v3：仅保留局域网设备，云端令牌/账号字段已移除")
        count = len(self.printers)
        if count:
            log(f"已载入 {count} 台局域网打印机（无云账号依赖）")

    def _save_config(self) -> None:
        if self.demo:
            return
        with self.lock:
            data = {
                "version": 3, "features": dict(self.features),
                "printers": [
                    {"name": rt.cfg["name"], "ip": rt.cfg["ip"], "serial": rt.cfg["serial"],
                     "access_code": rt.cfg["access_code"], "model": rt.cfg.get("model", "")}
                    for rt in self.printers.values()
                ],
            }
        temp = self.config_path.with_suffix(".tmp")
        try:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            os.replace(temp, self.config_path)
            if os.name == "posix":
                try:
                    os.chmod(self.config_path, 0o600)
                except OSError:
                    pass
        except OSError as exc:
            log(f"保存配置失败：{exc}")

    def set_features(self, values: dict) -> dict:
        with self.lock:
            for key in self.features:
                if key in values:
                    self.features[key] = bool(values[key])
            snapshot = dict(self.features)
            runtimes = list(self.printers.values())
        if not snapshot["camera"]:
            for rt in runtimes:
                rt.live.stop()
                rt.push.stop()
                rt.stop_camera()
        self._save_config()
        return snapshot

    def _add_demo(self) -> None:
        common = {"access_code": "DEMO-ONLY", "model": "H3C"}
        first = DemoRuntime({"serial": "DEMO00000000001", "ip": "192.168.31.170", "name": "Aurora 工作台", **common}, "printing", self.base_dir, self.live_dir)
        second = DemoRuntime({"serial": "DEMO00000000002", "ip": "192.168.31.171", "name": "H3C 热管理实验台", **common}, "idle", self.base_dir, self.live_dir)
        self.printers[first.cfg["serial"]] = first
        self.printers[second.cfg["serial"]] = second
        for rt in (first, second):
            rt.start()

    # -- devices -----------------------------------------------------------
    def add_printer(self, data: dict, save: bool = True, announce: bool = True) -> dict:
        if self.demo:
            raise ValueError("演示模式不支持添加打印机")
        if not isinstance(data, dict):
            raise ValueError("请求格式无效")
        ip = str(data.get("ip", "")).strip()
        serial = normalize_serial(str(data.get("serial", "")))
        access_code = str(data.get("access_code", "")).strip()
        name = str(data.get("name", "")).strip()[:48]
        model = str(data.get("model", "")).strip()[:32]
        try:
            ipaddress.IPv4Address(ip)
        except ValueError:
            raise ValueError("IP 地址格式不正确（示例：192.168.31.170）") from None
        if not serial:
            raise ValueError("序列号不正确（8–32 位字母/数字，可在扫描结果或打印机设置中查看）")
        with self.lock:
            old = self.printers.get(serial)
            if old is not None and not access_code:
                access_code = old.cfg.get("access_code", "")
            if not (4 <= len(access_code) <= 64) or any(ch.isspace() for ch in access_code):
                raise ValueError("访问码不正确（打印机屏幕：设置 → 仅局域网 → 访问码）")
            if old is not None:
                name = name or old.cfg.get("name") or f"拓竹 {serial[-4:]}"
                model = model or old.cfg.get("model", "")
                old.stop()
            cfg = {"serial": serial, "ip": ip, "access_code": access_code,
                   "name": name or f"拓竹 {serial[-4:]}", "model": model}
            runtime = PrinterRuntime(cfg, self.base_dir, self.live_dir)
            runtime._persist = self._save_config
            self.printers[serial] = runtime
            runtime.start()
        if save:
            self._save_config()
        if announce:
            log(f"已{'更新' if old is not None else '添加'}局域网打印机 {runtime.cfg['name']}（{ip}）")
        return runtime.snapshot()

    def remove_printer(self, serial: str) -> bool:
        if self.demo:
            raise ValueError("演示模式不支持删除打印机")
        serial = normalize_serial(str(serial or ""))
        with self.lock:
            runtime = self.printers.pop(serial, None)
        if runtime is None:
            return False
        runtime.stop()
        self._save_config()
        log(f"已移除打印机 {serial}")
        return True

    def get(self, serial: str):
        serial = normalize_serial(str(serial or "")) or str(serial or "")
        with self.lock:
            return self.printers.get(serial)

    def public_printers(self) -> list:
        with self.lock:
            return [{"serial": rt.cfg["serial"], "name": rt.cfg["name"], "ip": rt.cfg["ip"],
                     "model": rt.cfg.get("model", ""), "demo": bool(rt.demo)} for rt in self.printers.values()]

    def state(self) -> dict:
        with self.lock:
            runtimes = list(self.printers.values())
        ffmpeg = find_ffmpeg(self.base_dir)
        return {
            "app": {
                "name": "Bambu Deck", "version": __version__, "demo": self.demo,
                "server_time": time.time(), "lan_only": True, "cloud": False,
                "features": dict(self.features),
                "media": {"ffmpeg": bool(ffmpeg), "libx264": bool(ffmpeg and ffmpeg_has_encoder(ffmpeg, "libx264")), "native_video": True},
            },
            "printers": [rt.snapshot() for rt in runtimes],
        }

    # -- discovery ---------------------------------------------------------
    def _scan_networks(self) -> list:
        nets = []
        raw = os.environ.get("BAMBU_SCAN_NETS", "").replace(";", ",")
        for item in raw.split(","):
            item = item.strip()
            if item and item not in nets:
                nets.append(item)
        with self.lock:
            for rt in self.printers.values():
                ip = str(rt.cfg.get("ip") or "")
                if ip.count(".") == 3:
                    prefix = ip.rsplit(".", 1)[0]
                    if prefix not in nets:
                        nets.append(prefix)
        return nets

    def discover(self, timeout: float, sweep: bool = False) -> list:
        if self.demo:
            return []
        with self.discover_lock:
            devices = discover(timeout)
            if devices or not sweep:
                return devices
            hosts = sweep_bambu_hosts(extra_nets=self._scan_networks())
        if not hosts:
            return []
        return [{"serial": "", "ip": ip, "name": "疑似 Bambu 设备", "model": "",
                 "model_name": "端口扫描", "probe": True} for ip in hosts]

    def shutdown(self) -> None:
        with self.lock:
            runtimes = list(self.printers.values())
        for runtime in runtimes:
            runtime.stop()
