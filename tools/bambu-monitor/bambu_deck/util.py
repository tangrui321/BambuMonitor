"""Shared LAN helpers: logging, ffmpeg discovery, SSDP discovery and formatting."""
from __future__ import annotations

import concurrent.futures as cf
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import __version__

MCAST_ADDR = "239.255.255.250"
SSDP_PORTS = (2021, 1990)
SSDP_ST = "urn:bambulab-com:device:3dprinter:1"
MQTT_PORT = 8883
CAMERA_PORT = 6000

_log_lock = threading.Lock()
LOG_PATH = Path(os.environ.get("BAMBU_LOG", str(Path.cwd() / "bambu-monitor.log")))


def configure_logging(path: Path) -> None:
    global LOG_PATH
    LOG_PATH = path
    rotate_log()


def rotate_log() -> None:
    try:
        if LOG_PATH.exists() and LOG_PATH.stat().st_size > 2 * 1024 * 1024:
            backup = LOG_PATH.with_suffix(LOG_PATH.suffix + ".1")
            try:
                backup.unlink()
            except OSError:
                pass
            LOG_PATH.replace(backup)
    except OSError:
        pass


def console_print(text: str) -> None:
    if sys.stdout is None:
        return
    try:
        print(text, flush=True)
    except Exception:  # noqa: BLE001 - stdout may be absent in a GUI build
        pass


def log(msg: str) -> None:
    line = time.strftime("[%H:%M:%S] ") + str(msg)
    with _log_lock:
        console_print(line)
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with LOG_PATH.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass


def env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def as_number(value, default=None):
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            return float(text)
        except ValueError:
            return default
    return default


def as_int(value, default=None):
    number = as_number(value)
    return default if number is None else int(number)


def clamp(value, low, high):
    return max(low, min(high, value))


def parse_wifi(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, str):
        matched = re.search(r"-?\d+", value)
        if matched:
            return int(matched.group(0))
    return None


def hex_color(value) -> str:
    """RRGGBBAA / #RRGGBB -> RRGGBB (uppercase), invalid -> empty."""
    if not isinstance(value, str):
        return ""
    text = value.strip().lstrip("#")
    if re.fullmatch(r"[0-9a-fA-F]{6,8}", text):
        return text[:6].upper()
    return ""


def normalize_serial(value: str) -> str:
    text = (value or "").strip()
    if "::" in text:
        text = text.split("::", 1)[0]
    if text.lower().startswith("uuid:"):
        text = text[5:]
    text = text.strip().upper()
    if len(text) < 8 or len(text) > 32 or not re.fullmatch(r"[A-Z0-9]+", text):
        return ""
    return text


# ───────────────────────────── ffmpeg ─────────────────────────────

_FFMPEG_CACHE = {"path": None, "at": 0.0, "explicit": None}
_HW_CACHE = {"key": "", "value": ("", ""), "reason": ""}
_FFMPEG_ENCODER_CACHE: dict = {}  # (exe, mtime_ns, encoder) -> bool; avoid spawning ffmpeg on every /api/state poll


def find_ffmpeg(base_dir: Path | None = None) -> str:
    """Find ffmpeg: explicit env, container mount, PATH, Bambu Studio, app bin."""
    if os.environ.get("BAMBU_DISABLE_FFMPEG", "").strip().lower() in ("1", "true", "yes"):
        return ""
    now = time.time()
    explicit = os.environ.get("BAMBU_FFMPEG", "").strip()
    if _FFMPEG_CACHE["explicit"] != explicit:
        _FFMPEG_CACHE.update({"path": None, "at": 0.0, "explicit": explicit})
    if _FFMPEG_CACHE["path"] is not None and now - _FFMPEG_CACHE["at"] < 30:
        return _FFMPEG_CACHE["path"]
    base = base_dir or Path.cwd()
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if getattr(sys, "frozen", False):
        # Portable Windows build: ffmpeg.exe may be placed next to BambuMonitor.exe or in bin/.
        exe_dir = Path(sys.executable).resolve().parent
        # Fully bundled package keeps FFmpeg in runtime/ next to the exe (takes priority over installed apps).
        candidates.extend([exe_dir / "runtime" / "ffmpeg.exe", exe_dir / "bin" / "ffmpeg.exe", exe_dir / "ffmpeg.exe"])
    candidates.append(Path("/opt/ffmpeg/ffmpeg"))
    which = shutil.which("ffmpeg")
    if which:
        candidates.append(Path(which))
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.extend([
            Path(appdata) / "BambuStudio" / "cameratools" / "ffmpeg.exe",
            Path(appdata) / "OrcaSlicer" / "cameratools" / "ffmpeg.exe",
        ])
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.extend([
            Path(local) / "Programs" / "BambuStudio" / "cameratools" / "ffmpeg.exe",
            Path(local) / "Programs" / "OrcaSlicer" / "cameratools" / "ffmpeg.exe",
        ])
    candidates.extend([
        Path.home() / ".config" / "BambuStudio" / "cameratools" / "ffmpeg",
        Path("/Applications/BambuStudio.app/Contents/Resources/cameratools/ffmpeg"),
        base / "bin" / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
        base / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"),
    ])
    path = ""
    for candidate in candidates:
        try:
            if candidate.is_file():
                path = str(candidate)
                break
        except OSError:
            continue
    _FFMPEG_CACHE["path"] = path
    _FFMPEG_CACHE["at"] = now
    return path


def ffmpeg_help() -> str:
    if os.name == "nt":
        return ("未找到 ffmpeg：请安装 ffmpeg，或保留 Bambu Studio 自带的 "
                "cameratools/ffmpeg.exe；也可把 ffmpeg.exe 放到 bin/ 或设置 BAMBU_FFMPEG")
    return ("未找到 ffmpeg：请重建镜像（Dockerfile 会安装 ffmpeg），"
            "或把静态 ffmpeg 放到 /opt/ffmpeg/ffmpeg 并设置 BAMBU_FFMPEG")


def ffmpeg_has_encoder(ffmpeg: str, encoder: str = "libx264") -> bool:
    """Probe encoder support once per executable fingerprint (not on every state poll).

    Starting ffmpeg.exe just to list its encoders costs a new process + tens of MB of
    page faults on Windows; the result only changes when the executable changes.
    """
    try:
        stamp = os.stat(ffmpeg).st_mtime_ns
    except OSError:
        stamp = 0
    key = (str(ffmpeg), stamp, str(encoder))
    if key in _FFMPEG_ENCODER_CACHE:
        return _FFMPEG_ENCODER_CACHE[key]
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
                             text=True, timeout=10, errors="replace").stdout
        found = bool(re.search(r"(?<!\w)" + re.escape(encoder) + r"(?!\w)", out))
    except (OSError, subprocess.SubprocessError):
        found = False
    _FFMPEG_ENCODER_CACHE[key] = found
    return found


def ffmpeg_hwaccels(ffmpeg: str) -> set:
    names = set()
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-hwaccels"],
                             capture_output=True, text=True, timeout=8,
                             errors="replace").stdout
        for line in out.splitlines()[1:]:
            name = line.strip().lower()
            if name:
                names.add(name)
    except (OSError, subprocess.SubprocessError):
        pass
    return names


def detect_hwaccel(ffmpeg: str) -> tuple:
    """Return (backend, device). Default is CPU decoding: VAAPI support on NAS is uneven."""
    _HW_CACHE["key"] = ffmpeg + "|" + os.environ.get("BAMBU_HWACCEL", "auto").lower()
    forced = os.environ.get("BAMBU_HWACCEL", "auto").strip().lower()
    if forced in ("none", "off", "cpu", "0"):
        _HW_CACHE.update({"value": ("", ""), "reason": "已关闭（BAMBU_HWACCEL=none）"})
        return _HW_CACHE["value"]
    if os.name == "nt":
        if forced in ("auto", "d3d11va"):
            _HW_CACHE.update({"value": ("d3d11va", ""), "reason": ""})
        else:
            _HW_CACHE.update({"value": ("", ""), "reason": "已关闭"})
        return _HW_CACHE["value"]
    device = os.environ.get("BAMBU_VAAPI_DEVICE", "/dev/dri/renderD128")
    if not os.path.exists(device):
        _HW_CACHE.update({"value": ("", ""), "reason": f"没有 {device}（容器未映射核显）"})
        return _HW_CACHE["value"]
    if forced not in ("auto", "vaapi"):
        _HW_CACHE.update({"value": ("", ""), "reason": "已关闭"})
        return _HW_CACHE["value"]
    if "vaapi" not in ffmpeg_hwaccels(ffmpeg):
        _HW_CACHE.update({"value": ("", ""), "reason": "ffmpeg 不支持 vaapi"})
        return _HW_CACHE["value"]
    reason = ""
    try:
        res = subprocess.run([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-init_hw_device", f"vaapi=va:{device}",
            "-f", "lavfi", "-i", "color=c=black:s=64x64:r=1", "-frames:v", "1", "-f", "null", "-",
        ], capture_output=True, text=True, timeout=20, errors="replace")
        if res.returncode == 0:
            _HW_CACHE.update({"value": ("vaapi", device), "reason": ""})
            return _HW_CACHE["value"]
        lines = [line.strip() for line in (res.stderr or "").splitlines() if line.strip()]
        reason = lines[-1] if lines else f"ffmpeg 退出码 {res.returncode}"
    except (OSError, subprocess.SubprocessError) as exc:
        reason = str(exc)
    _HW_CACHE.update({"value": ("", ""), "reason": reason})
    return _HW_CACHE["value"]


def hwaccel_reason() -> str:
    return str(_HW_CACHE.get("reason") or "")


def probe_port(host: str, port: int, timeout: float = 1.5) -> str:
    try:
        with socket.create_connection((host, port), timeout):
            return "open"
    except ConnectionRefusedError:
        return "closed"
    except (socket.timeout, OSError):
        return "unreachable"


# ───────────────────────────── discovery ─────────────────────────────

def model_display_name(model: str) -> str:
    text = (model or "").strip().upper()
    exact = {
        "C11": "P1P", "C12": "P1S", "C13": "X1E", "BL-P001": "X1 Carbon", "BL-P002": "X1",
        "3DPRINTER-X1": "X1", "N1": "A1 mini", "N2S": "A1", "O1D": "H2D",
        "N10": "H3C", "P3C": "P3C", "X2D": "X2D",
    }
    if text in exact:
        return exact[text]
    for key, name in (
        ("H3C", "H3C"), ("P1P", "P1P"), ("P1S", "P1S"), ("X1 CARBON", "X1 Carbon"),
        ("X1-CARBON", "X1 Carbon"), ("X1E", "X1E"), ("X1", "X1"), ("A2L", "A2L"),
        ("A1 MINI", "A1 mini"), ("A1-MINI", "A1 mini"), ("A1", "A1"),
        ("H2D", "H2D"), ("H2S", "H2S"), ("H2C", "H2C"), ("P2S", "P2S"), ("P3C", "P3C"),
    ):
        if key in text:
            return name
    return ""


def parse_ssdp(payload: str, from_ip: str) -> dict:
    headers = {}
    for line in payload.replace("\r", "").split("\n"):
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        headers[key.strip().lower()] = value.strip()
    is_bambu = (
        "devmodel.bambu.com" in headers or "devname.bambu.com" in headers
        or headers.get("st", "").lower() == SSDP_ST or headers.get("nt", "").lower() == SSDP_ST
    )
    if not is_bambu:
        return {}
    serial = normalize_serial(headers.get("usn", ""))
    if not serial or not from_ip:
        return {}
    model = headers.get("devmodel.bambu.com", "")
    return {
        "serial": serial, "ip": from_ip,
        "name": headers.get("devname.bambu.com", "") or serial[-6:],
        "model": model, "model_name": model_display_name(model),
    }


def local_ipv4_networks() -> list:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            probe.connect(("223.5.5.5", 53))
            ips.add(probe.getsockname()[0])
        finally:
            probe.close()
    except OSError:
        pass
    nets = []
    for ip in ips:
        if ip.startswith(("127.", "169.254.", "0.")):
            continue
        prefix = ip.rsplit(".", 1)[0]
        if prefix not in nets:
            nets.append(prefix)
    return nets


def sweep_bambu_hosts(timeout: float = 0.35, workers: int = 128, extra_nets: list | None = None) -> list:
    """Fallback discovery for bridges: probe 8883 on /24 networks."""
    nets = []
    for item in list(extra_nets or []) + local_ipv4_networks():
        text = str(item or "").strip()
        if text and text not in nets:
            nets.append(text)
    nets = nets[:4]
    if not nets:
        return []
    own = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            own.add(info[4][0])
    except OSError:
        pass
    targets = [f"{net}.{host}" for net in nets for host in range(1, 255) if f"{net}.{host}" not in own]

    def probe(ip: str):
        sock = socket.socket()
        sock.settimeout(timeout)
        try:
            sock.connect((ip, MQTT_PORT))
            return ip
        except OSError:
            return None
        finally:
            sock.close()

    hosts = []
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        for ip in pool.map(probe, targets):
            if ip:
                hosts.append(ip)
    hosts.sort(key=lambda ip: int(ip.rsplit(".", 1)[1]))
    return hosts


def discover(timeout: float = 3.5) -> list:
    timeout = clamp(float(timeout), 1.0, 10.0)
    message = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST:{MCAST_ADDR}:2021\r\n"
        'MAN:"ssdp:discover"\r\n'
        "MX:2\r\n"
        f"ST:{SSDP_ST}\r\n"
        f"USER-AGENT: BambuDeck/{__version__}\r\n\r\n"
    ).encode("ascii")
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    except OSError:
        pass
    try:
        sock.bind(("", 0))
    except OSError as exc:
        sock.close()
        raise RuntimeError(f"无法创建发现套接字：{exc}") from exc
    sock.setblocking(False)
    found = {}
    deadline = time.time() + timeout
    next_send = 0.0
    while time.time() < deadline:
        now = time.time()
        if now >= next_send:
            for port in SSDP_PORTS:
                try:
                    sock.sendto(message, (MCAST_ADDR, port))
                except OSError:
                    pass
            next_send = now + 1.2
        try:
            readable, _, _ = select.select([sock], [], [], 0.15)
        except OSError:
            break
        if not readable:
            continue
        for _ in range(16):
            try:
                payload, address = sock.recvfrom(4096)
            except (BlockingIOError, OSError):
                break
            device = parse_ssdp(payload.decode("utf-8", "replace"), address[0])
            if device:
                found[device["serial"]] = device
    sock.close()
    return sorted(found.values(), key=lambda item: item["ip"])
