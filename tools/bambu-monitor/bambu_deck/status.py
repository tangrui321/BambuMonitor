"""Telemetry merging and normalization.

The printer's MQTT report is a stream of partial or full snapshots.  We keep a
lossless, recursively merged copy of every telemetry section (the raw view), and
derive a stable UI/API model from it.  No field is discarded from the raw view.
"""
from __future__ import annotations

import copy
import math
from collections import deque
from typing import Any

from .util import as_int, as_number, clamp, hex_color, parse_wifi, normalize_serial

STATE_ALIASES = {
    "PRINTING": "RUNNING", "PAUSE": "PAUSED", "PAUSING": "PAUSED", "FINISH": "FINISHED",
}
SAFE_THERMAL_STATES = {"IDLE", "FINISHED", "FAILED"}

# H3C (N10) air duct part IDs.  Source: BambuStudio DeviceCore/DevFan.*,
# N10.json fan indexes and live H3C captures cross-checked by ha-bambulab.
AIRDUCT_FANS = {
    16: {"key": "part", "label": "模型冷却风扇", "index": 1, "controllable": False,
         "role": "part_cooling", "note": "由切片/固件自动调节"},
    32: {"key": "right_aux", "label": "右侧辅助风扇", "index": 2, "controllable": True,
         "role": "auxiliary", "note": "冷却时辅助散热"},
    48: {"key": "exhaust", "label": "排风风扇", "index": 3, "controllable": False,
         "role": "exhaust", "note": "由气流模式自动调节"},
    160: {"key": "left_aux", "label": "左侧辅助风扇", "index": 10, "controllable": True,
          "role": "auxiliary", "note": "冷却时辅助散热"},
    240: {"key": "chamber", "label": "腔体循环风扇", "index": 15, "controllable": True,
          "role": "chamber", "note": "腔体气流循环"},
}
H3C_CONTROLLABLE_FANS = {spec["key"]: spec["index"] for spec in AIRDUCT_FANS.values() if spec["controllable"]}
# H3C/P3C live-view cameras. Only one feeds the RTSP stream at a time.
# 4 = regular chamber camera, 5 = top-down BirdsEye camera.
LIVEVIEW_CAMERAS = {4: ("chamber", "舱内摄像头"), 5: ("birdseye", "俯视摄像头")}
H3C_PROFILES = {
    "H3C": {"nozzle_max": 350, "bed_max": 120, "chamber_max": 65, "chamber_min_heat": 40},
    "P3C": {"nozzle_max": 350, "bed_max": 120, "chamber_max": 65, "chamber_min_heat": 40},
}
LEGACY_PROFILE = {"nozzle_max": 300, "bed_max": 110, "chamber_max": 60, "chamber_min_heat": 40}


def deep_merge(base: Any, patch: Any) -> Any:
    """Recursively merge dicts; lists/scalars replace, null sets null."""
    if isinstance(base, dict) and isinstance(patch, dict):
        out = dict(base)
        for key, value in patch.items():
            if key in out and isinstance(out[key], dict) and isinstance(value, dict):
                out[key] = deep_merge(out[key], value)
            else:
                out[key] = copy.deepcopy(value)
        return out
    return copy.deepcopy(patch)


def packed_temp(value):
    """New Bambu firmware packs (target << 16) | actual in one integer."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = int(value)
    if number < 0:
        return None
    return number & 0xFFFF, (number >> 16) & 0xFFFF


def clean_task_name(raw_name: Any, gcode_file: Any = "") -> str:
    text = raw_name.strip() if isinstance(raw_name, str) else ""
    # H3C firmware currently replaces non-ASCII bytes in subtask_name with U+FFFD
    # before publishing.  Do not display a string of replacement glyphs.
    if text and "\ufffd" not in text and all(ch.isprintable() for ch in text):
        return text
    gcode = gcode_file.strip() if isinstance(gcode_file, str) else ""
    base = gcode.rsplit("/", 1)[-1]
    if base:
        return base
    return "打印任务" if text else ""


def detect_model_short(raw: dict, cfg_model: str = "") -> str:
    info = raw.get("info") if isinstance(raw.get("info"), dict) else {}
    names = [str(cfg_model or "")]
    if isinstance(info.get("machine"), str):
        names.append(info["machine"])
    for module in info.get("module") or []:
        if isinstance(module, dict) and module.get("name") == "ota":
            names.append(str(module.get("product_name") or ""))
    p = raw.get("print") if isinstance(raw.get("print"), dict) else {}
    if isinstance(p.get("model_id"), str):
        names.append(p["model_id"])
    for text in names:
        upper = text.upper()
        for code in ("H3C", "P3C", "X2D", "H2D", "H2C", "H2S", "P2S", "P1S", "P1P", "X1E", "X1 CARBON", "A1 MINI", "A2L", "A1"):
            if code in upper or (code == "H3C" and "N10" in upper):
                return "H3C" if code == "H3C" else code
    # A device that reports the modern air-duct block is from the H3C/P3C family.
    device = p.get("device")
    if isinstance(device, dict) and isinstance(device.get("airduct"), dict):
        return "H3C"
    return ""


def _legacy_fans(p: dict) -> dict:
    fans = {}
    gear = p.get("fan_gear")
    pct = {}
    if isinstance(gear, (int, float)) and not isinstance(gear, bool) and int(gear) > 0:
        num = int(gear)
        pct = {"part": round(((num & 0xFF) / 255) * 100),
               "aux": round((((num >> 8) & 0xFF) / 255) * 100),
               "chamber": round((((num >> 16) & 0xFF) / 255) * 100)}
    legacy = (("part", "cooling_fan_speed", "模型冷却风扇", 1),
              ("aux", "big_fan1_speed", "辅助风扇", 2),
              ("chamber", "big_fan2_speed", "腔体风扇", 3))
    for key, field, label, index in legacy:
        raw = p.get(field)
        number = as_number(raw)
        if key in pct and 0 <= pct[key] <= 100:
            percent = pct[key]
        elif number is not None:
            percent = int(clamp(round(number * 100 / 15), 0, 100))
        else:
            percent = 0
        fans[key] = {"key": key, "label": label, "index": index, "percent": percent,
                     "controllable": True, "role": key, "note": "由固件反馈"}
    return fans


def _hex_or_int(value) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    text = str(value or "").strip()
    try:
        return int(text, 16)
    except ValueError:
        return 0


def normalize_ams(p: dict) -> dict:
    raw = p.get("ams")
    if not isinstance(raw, dict):
        return {"units": [], "external_spool": None, "active": None, "loaded_count": 0, "slot_count": 0}
    tray_now = as_int(raw.get("tray_now"))
    tray_tar = as_int(raw.get("tray_tar"))
    ams_status = as_int(raw.get("ams_status"))
    exist_bits = _hex_or_int(raw.get("tray_exist_bits"))
    units = []
    active = None
    for unit_index, unit in enumerate(raw.get("ams") or []):
        if not isinstance(unit, dict):
            continue
        unit_id = as_int(unit.get("id"))
        if unit_id is None:
            unit_id = unit_index
        trays = unit.get("tray")
        by_id = {}
        if isinstance(trays, list):
            for position, tray in enumerate(trays):
                if not isinstance(tray, dict):
                    continue
                slot_id = as_int(tray.get("id"), position)
                by_id[slot_id] = tray
        if not by_id:
            continue
        slot_count = min(max(max(by_id) + 1, 4), 16 if unit_id < 16 else 9)
        info_raw = str(unit.get("info") or "")
        low_nibble = None
        if info_raw.isdigit():
            low_nibble = int(info_raw) & 0xF
        if unit_id == 32 or low_nibble == 6:
            unit_name = "AMS 3H"
        elif low_nibble == 7:
            unit_name = "AMS-B"
        elif low_nibble == 4:
            unit_name = "AMS HT"
        else:
            unit_name = f"AMS {unit_id + 1}" if unit_id < 16 else f"AMS {unit_id}"
        slots = []
        for slot_id in range(slot_count):
            tray = by_id.get(slot_id, {})
            if not isinstance(tray, dict):
                tray = {}
            material = str(tray.get("tray_type") or "") if tray.get("tray_type") else ""
            # How to interpret the per-unit existence bitset differs by AMS family.
            if unit_id >= 16:
                physical_bit = 28 + slot_id if unit_id == 32 else None
            elif unit_id < 4:
                physical_bit = unit_id * 4 + slot_id
            else:
                physical_bit = None
            if physical_bit is not None and exist_bits:
                present = bool((exist_bits >> physical_bit) & 1)
            else:
                present = bool(material)
            color = hex_color(tray.get("tray_color")) or (hex_color(tray.get("cols")[0]) if isinstance(tray.get("cols"), list) and tray.get("cols") else "")
            remain = as_int(tray.get("remain"), -1)
            remain_g = as_number(tray.get("remain_g"))
            is_active = bool(present and tray_now is not None and (
                (unit_id >= 16 and tray_now == slot_id) or (unit_id < 16 and tray_now == unit_id * 4 + slot_id)
            ))
            if is_active and active is None:
                active = {"unit": unit_id, "slot": slot_id}
            slots.append({
                "slot": slot_id, "number": slot_id + 1, "present": present,
                "type": material if present else "", "color": color if present else "",
                "remain": remain if present and 0 <= remain <= 100 else None,
                "remain_g": round(remain_g, 1) if present and remain_g is not None and remain_g >= 0 else None,
                "active": is_active, "print_status": as_int(tray.get("print_status")),
                "brand": str(tray.get("tray_sub_brands") or "") if present else "",
                "name": str(tray.get("tray_id_name") or "") if present else "",
                "nozzle_min": as_int(tray.get("nozzle_temp_min")), "nozzle_max": as_int(tray.get("nozzle_temp_max")),
                "drying_temp": as_number(tray.get("drying_temp")),
                "drying_time": as_number(tray.get("drying_time")),
            })
        zones = []
        for zi, zone in enumerate(unit.get("zone_info") or []):
            if not isinstance(zone, dict):
                continue
            setting = zone.get("dry_setting") if isinstance(zone.get("dry_setting"), dict) else {}
            zones.append({
                "index": as_int(zone.get("zone_id"), zi), "temp": as_number(zone.get("temp")),
                "humidity": as_number(zone.get("humidity")), "humidity_raw": as_number(zone.get("humidity_raw")),
                "dry_time": as_int(zone.get("dry_time"), 0),
                "drying": bool((as_number(zone.get("dry_time"), 0) or 0) > 0),
                "dry_setting": dict(setting), "zone_slots": list(zone.get("zone_slots") or []),
            })
        units.append({"unit": unit_id, "name": unit_name, "slots": slots, "zones": zones,
                      "firmware": str(unit.get("firmware") or ""), "info": info_raw})
    external = None
    vt = raw.get("vt_tray")
    if isinstance(vt, dict) and vt.get("tray_type"):
        external = {"type": str(vt.get("tray_type") or ""), "color": hex_color(vt.get("tray_color")),
                    "remain": as_int(vt.get("remain"), -1), "name": str(vt.get("tray_id_name") or "")}
    loaded = sum(1 for unit in units for slot in unit["slots"] if slot["present"])
    total = sum(len(unit["slots"]) for unit in units)
    changing = False
    if tray_tar is not None and tray_now is not None and tray_tar >= 0 and tray_now >= 0 and tray_tar != tray_now:
        changing = True
    if ams_status is not None and ((ams_status >> 8) & 0x7F) == 1:
        changing = True
    return {"units": units, "external_spool": external, "active": active,
            "loaded_count": loaded, "slot_count": total, "tray_now": tray_now,
            "tray_tar": tray_tar, "ams_status": ams_status, "changing": changing}


def normalize_status(raw: dict, cfg_model: str = "") -> dict:
    raw = raw if isinstance(raw, dict) else {}
    p = raw.get("print") if isinstance(raw.get("print"), dict) else {}
    info = raw.get("info") if isinstance(raw.get("info"), dict) else {}
    device = p.get("device") if isinstance(p.get("device"), dict) else {}
    model_short = detect_model_short(raw, cfg_model)
    machine = ""
    fw = ""
    modules = []
    for module in info.get("module") or []:
        if not isinstance(module, dict):
            continue
        name = str(module.get("name") or "")
        if name == "ota":
            machine = str(module.get("product_name") or "") or machine
            fw = str(module.get("sw_ver") or "") or fw
        modules.append({"name": name, "product": str(module.get("product_name") or ""),
                        "hw": str(module.get("hw_ver") or ""), "sw": str(module.get("sw_ver") or ""),
                        "visible": bool(module.get("visible", False))})
    if isinstance(info.get("machine"), str) and info["machine"]:
        machine = info["machine"]
    if isinstance(info.get("version"), str) and info["version"]:
        fw = info["version"]
    if not machine and model_short:
        machine = f"Bambu Lab {model_short}"
    if not model_short:
        model_short = detect_model_short({}, cfg_model)

    state_raw = p.get("gcode_state") if isinstance(p.get("gcode_state"), str) else ""
    state = STATE_ALIASES.get(state_raw.upper(), state_raw.upper()) if state_raw else ("UNKNOWN" if not p else "IDLE")

    # Temperatures: modern packed fields first, then legacy top-level readings.
    nozzle_now = as_number(p.get("nozzle_temper"), 0.0) or 0.0
    nozzle_target = as_number(p.get("nozzle_target_temper"), 0.0) or 0.0
    extruders = (device.get("extruder") or {}).get("info") if isinstance(device.get("extruder"), dict) else None
    if isinstance(extruders, list):
        active_entry = next((item for item in extruders if isinstance(item, dict) and as_int(item.get("id")) == 0), None)
        if active_entry is None:
            active_entry = next((item for item in extruders if isinstance(item, dict)), None)
        if active_entry is not None:
            decoded = packed_temp(active_entry.get("temp"))
            if decoded and decoded[0] <= 400 and decoded[1] <= 400:
                nozzle_now, nozzle_target = float(decoded[0]), float(decoded[1])
    bed_now = as_number(p.get("bed_temper"), 0.0) or 0.0
    bed_target = as_number(p.get("bed_target_temper"), 0.0) or 0.0
    bed_packed = (device.get("bed") or {}).get("info", {}).get("temp") if isinstance(device.get("bed"), dict) and isinstance(device["bed"].get("info"), dict) else None
    decoded = packed_temp(bed_packed)
    if decoded and decoded[0] <= 250 and decoded[1] <= 250:
        bed_now, bed_target = float(decoded[0]), float(decoded[1])
    chamber_now = as_number(p.get("chamber_temper"))
    chamber_target = as_number(p.get("ctt"))
    ctc = device.get("ctc") if isinstance(device.get("ctc"), dict) else {}
    ctc_info = ctc.get("info") if isinstance(ctc.get("info"), dict) else {}
    decoded = packed_temp(ctc_info.get("temp"))
    if decoded and decoded[0] <= 250 and decoded[1] <= 150:
        chamber_now, chamber_target = float(decoded[0]), float(decoded[1])
    has_chamber = chamber_now is not None or model_short in ("H3C", "P3C", "H2D", "H2C", "X1E", "X1 CARBON")
    if has_chamber and chamber_now is None:
        chamber_now = 0.0

    # Hotend rack: H3C reports every PrintTool, with the mounted one using id < 16.
    hotends = []
    active_hotend = None
    nozzle_info = (device.get("nozzle") or {}).get("info") if isinstance(device.get("nozzle"), dict) else None
    if isinstance(nozzle_info, list):
        for entry in nozzle_info:
            if not isinstance(entry, dict):
                continue
            raw_id = as_int(entry.get("id"), 0) or 0
            addr = as_int(entry.get("addr_id"))
            decoded = packed_temp(entry.get("temp")) or (0, 0)
            mounted = raw_id < 16
            slot = addr if addr is not None else raw_id
            color = hex_color(entry.get("color_m"))
            item = {
                "id": raw_id, "slot": slot, "label": f"喷头 {slot + 1:02d}",
                "mounted": mounted, "now": decoded[0], "target": decoded[1],
                "diameter": as_number(entry.get("diameter"), 0.4), "type": str(entry.get("type") or ""),
                "color": color, "material": str(entry.get("fila_id") or ""),
                "wear": as_number(entry.get("wear"), 0.0), "print_time": as_int(entry.get("p_t"), 0),
                "status": as_int(entry.get("stat"), 0), "serial": str(entry.get("sn") or ""),
            }
            hotends.append(item)
            if mounted and active_hotend is None:
                active_hotend = item
        hotends.sort(key=lambda x: (x["slot"] is None, x["slot"] if x["slot"] is not None else 0))
    planned_nozzles = [as_int(x) for x in (p.get("print_nozzle_list") or []) if as_int(x) is not None]
    active_plan_idx = as_int(p.get("print_nozzle_list_cur_idx"), 0) or 0
    planned_slot = planned_nozzles[active_plan_idx] if 0 <= active_plan_idx < len(planned_nozzles) else None
    for h in hotends:
        h["in_plan"] = h["slot"] in planned_nozzles

    # Fans
    fans = {}
    fan_mode = None
    native_fans = False
    airduct = device.get("airduct") if isinstance(device.get("airduct"), dict) else None
    if airduct and isinstance(airduct.get("parts"), list):
        native_fans = True
        for part in airduct["parts"]:
            if not isinstance(part, dict):
                continue
            raw_id = as_int(part.get("id"))
            spec = AIRDUCT_FANS.get(raw_id)
            if not spec:
                continue
            state_val = as_int(part.get("state"), 0) or 0
            percent = state_val & 0xFF
            if percent > 100:
                percent = int(clamp(percent, 0, 100))
            fans[spec["key"]] = {
                "key": spec["key"], "label": spec["label"], "index": spec["index"],
                "percent": percent, "controllable": spec["controllable"], "role": spec["role"],
                "note": spec["note"], "raw_id": raw_id, "raw_state": state_val,
                "is_target": (as_int(part.get("tar_state")) == state_val),
            }
        mode_id = as_int(airduct.get("modeCur"), 0)
        fan_mode = {"id": mode_id, "label": {0: "冷却过滤模式", 1: "加热内循环模式"}.get(mode_id, f"模式 {mode_id}")}
    else:
        fans = _legacy_fans(p)
    hb_raw = as_number(p.get("heatbreak_fan_speed"))
    if hb_raw is not None:
        fans["heatbreak"] = {"key": "heatbreak", "label": "喉管散热风扇", "index": 0,
                             "percent": int(clamp(round(hb_raw * 100 / 15), 0, 100)),
                             "controllable": False, "role": "heatbreak", "note": "仅监测 · 自动调速"}

    # Lights
    lights = {}
    for item in p.get("lights_report") or []:
        if not isinstance(item, dict):
            continue
        node = str(item.get("node") or "")
        if not node:
            continue
        mode = str(item.get("mode") or "unknown")
        if node == "chamber_light":
            key, label, ctl = "chamber", "舱内照明", True
        elif node == "chamber_light2":
            key, label, ctl = "chamber2", "舱内照明 2", True
        elif node == "work_light":
            key, label, ctl = "work", "工作状态灯", False
        else:
            key, label, ctl = node, node, False
        lights[key] = {"key": key, "node": node, "label": label, "mode": mode,
                       "on": mode == "on", "lit": mode in ("on", "flashing"), "controllable": ctl}

    gcode_file = str(p.get("gcode_file") or "")
    task = clean_task_name(p.get("subtask_name"), gcode_file)
    hms = []
    for item in p.get("hms") or []:
        if isinstance(item, dict):
            hms.append({"attr": as_int(item.get("attr"), 0), "code": as_int(item.get("code"), 0),
                        "msg": str(item.get("msg") or "")})
    progress = as_int(p.get("mc_percent"), as_int(p.get("percent"), 0)) or 0
    progress = int(clamp(progress, 0, 100))
    remaining = as_int(p.get("mc_remaining_time"), as_int(p.get("remain_time")))
    layer = as_int(p.get("layer_num"), 0) or 0
    layers = as_int(p.get("total_layer_num"), 0) or 0
    speed_level = as_int(p.get("spd_lvl"), 0) or 0
    speed_mag = as_int(p.get("spd_mag"), 0) or 0
    is_native = model_short in H3C_PROFILES or native_fans
    profile = H3C_PROFILES.get(model_short, LEGACY_PROFILE)
    ams_normalized = normalize_ams(p)
    units_for_caps = ams_normalized["units"]
    chamber_display = bool(has_chamber and (is_native or (chamber_now or 0) > 0.5 or chamber_target is not None))
    # H3C / P3C live-view cameras. IDs measured from ipcam.current_liveview and
    # support_liveview_cams on real hardware / community integrations: 1 in cam_present
    # is an internal calibration sensor, 4 is the regular chamber view, 5 is the
    # top-down BirdsEye camera. The printer streams only one view at a time.
    ipcam = p.get("ipcam") if isinstance(p.get("ipcam"), dict) else {}
    raw_current = ipcam.get("current_liveview")
    current_cam = raw_current if isinstance(raw_current, int) and not isinstance(raw_current, bool) else None
    raw_supported = ipcam.get("support_liveview_cams")
    supported_ids = [v for v in raw_supported if isinstance(v, int) and not isinstance(v, bool)] if isinstance(raw_supported, list) else []
    camera_options = []
    for cam_id, (cam_key, cam_label) in LIVEVIEW_CAMERAS.items():
        if cam_id in supported_ids:
            camera_options.append({"id": cam_id, "key": cam_key, "label": cam_label, "active": current_cam == cam_id})
    current_key = LIVEVIEW_CAMERAS.get(current_cam, (None, None))[0] if current_cam is not None else None
    camera_switchable = bool(is_native and len(camera_options) >= 2 and current_key is not None)
    return {
        "has_data": bool(p),
        "state": state, "state_raw": state_raw or state,
        "progress": progress, "remaining_minutes": remaining,
        "layer": layer, "layers": layers, "task": task, "gcode_file": gcode_file,
        "plate": as_int(p.get("plate_idx"), 0) or 0, "plate_id": as_int(p.get("plate_id"), 0) or 0,
        "nozzle": {"now": round(float(nozzle_now), 1), "target": round(float(nozzle_target), 1)},
        "bed": {"now": round(float(bed_now), 1), "target": round(float(bed_target), 1)},
        "chamber": ({"now": round(float(chamber_now), 1), "target": round(float(chamber_target or 0), 1)}
                    if chamber_display else None),
        "speed_level": speed_level, "speed_mag": speed_mag, "wifi": parse_wifi(p.get("wifi_signal")),
        "fans": fans, "fan_mode": fan_mode, "native_fans": native_fans,
        "lights": lights, "ams": ams_normalized,
        "hotends": hotends, "active_hotend": active_hotend, "planned_nozzles": planned_nozzles,
        "hms": hms[:64], "hms_total": len(p.get("hms") or []),
        "print_error": as_int(p.get("print_error"), 0) or 0,
        "mc_error": as_int(p.get("mc_err"), 0) or 0, "fail_reason": str(p.get("fail_reason") or "0"),
        "fw": fw, "machine": machine, "model": model_short or str(cfg_model or "Bambu"),
        "platform": "h3c" if is_native else "legacy",
        "rtsp_url": str((p.get("ipcam") or {}).get("rtsp_url") or "") if isinstance(p.get("ipcam"), dict) else "",
        "liveview": bool(ipcam.get("liveview_preview", False)),
        "cameras": {"current": current_cam, "current_key": current_key, "options": camera_options, "switchable": camera_switchable},
        "modules": modules, "device_type": as_int(device.get("type")),
        "storage": copy.deepcopy(device.get("storage") or []),
        "nozzle_diameter": str(p.get("nozzle_diameter") or ""),
        "limits": dict(profile),
        "capabilities": {
            "temperature": is_native, "fan": is_native, "light": "chamber" in lights,
            "ams_feed": bool(is_native and any(u.get("unit") == 32 for u in units_for_caps)),
            "liveview_switch": camera_switchable,
            "nozzle_max": profile["nozzle_max"], "bed_max": profile["bed_max"],
            "chamber_max": profile["chamber_max"] if chamber_display else 0,
            "chamber_min_heat": profile["chamber_min_heat"],
            "thermal_unlocked": state in SAFE_THERMAL_STATES,
            "fan_channels": H3C_CONTROLLABLE_FANS if is_native else {"part": 1, "aux": 2, "chamber": 3},
            "light_channels": [key for key, l in lights.items() if l["controllable"]],
        },
    }


class TelemetryStore:
    """Keeps the complete raw telemetry for one printer plus receipt state."""

    def __init__(self, cfg_model: str = ""):
        self.cfg_model = cfg_model
        self.raw: dict = {"print": {}, "info": {}}
        self.reports = 0
        self.bytes = 0
        self.last_report_bytes = 0
        self.last_report_at = 0.0
        self.first_report_at = 0.0
        self.last_raw_seq = 0
        self.acks: deque = deque(maxlen=24)
        self.pending: dict[str, dict] = {}
        self.receipts: deque = deque(maxlen=24)

    def reset(self) -> None:
        self.raw = {"print": {}, "info": {}}
        self.reports = 0
        self.bytes = 0
        self.last_report_bytes = 0
        self.last_report_at = 0.0
        self.first_report_at = 0.0
        self.last_raw_seq = 0
        self.acks.clear()
        self.pending.clear()
        self.receipts.clear()

    def register_command(self, seq: str, action: str, summary: str) -> None:
        item = {"sequence_id": str(seq), "action": action, "summary": summary,
                "state": "sent", "sent_at": __import__("time").time()}
        self.pending[str(seq)] = item
        self.receipts.append(item)
        self.last_raw_seq += 1

    def apply(self, root: dict, payload_size: int) -> bool:
        """Ingest one decoded MQTT JSON object. Returns True if status data changed."""
        import time
        now = time.time()
        changed = False
        # Command acknowledgements can share the same JSON envelope as reports.
        for section, block in root.items():
            if isinstance(block, dict) and "result" in block:
                ack = {"at": now, "section": section, "sequence_id": str(block.get("sequence_id", "")),
                       "command": str(block.get("command", "")), "result": str(block.get("result", "")),
                       "reason": str(block.get("reason", "")), "err_code": block.get("err_code")}
                self.acks.append(ack)
                pending = self.pending.get(ack["sequence_id"])
                if pending is not None:
                    result = ack["result"].lower()
                    # Camera commands acknowledge with numeric result 0 (observed on H3C), print/system with "success".
                    accepted = result in ("success", "ok", "accepted") or (ack["section"] == "camera" and result in ("0", "true"))
                    pending["state"] = "acked" if accepted and not ack["err_code"] else "rejected"
                    pending["result"] = ack["result"]
                    pending["reason"] = ack["reason"]
                    pending["acked_at"] = now
        print_block = root.get("print")
        if isinstance(print_block, dict):
            is_status = (print_block.get("command") == "push_status" or
                         any(k in print_block for k in ("gcode_state", "nozzle_temper", "mc_percent", "device", "bed_temper", "ams", "hms", "lights_report", "fun")))
            if is_status:
                self.raw["print"] = deep_merge(self.raw.get("print") or {}, print_block)
                changed = True
        info_block = root.get("info")
        if isinstance(info_block, dict) and not ("result" in info_block and "module" not in info_block):
            self.raw["info"] = deep_merge(self.raw.get("info") or {}, info_block)
            changed = True
        # Preserve any other telemetry sections the firmware may start sending.
        for section, block in root.items():
            if section in ("print", "info"):
                continue
            if isinstance(block, dict) and "result" not in block:
                self.raw[section] = deep_merge(self.raw.get(section) or {}, block)
                changed = True
        if print_block is not None or info_block is not None:
            if not self.first_report_at:
                self.first_report_at = now
            self.last_report_at = now
            self.reports += 1
            self.bytes += int(payload_size)
            self.last_report_bytes = int(payload_size)
            self.last_raw_seq += 1
        return changed

    def status(self) -> dict:
        return normalize_status(self.raw, self.cfg_model)

    def meta(self) -> dict:
        import time
        now = time.time()
        return {
            "reports": self.reports, "bytes": self.bytes, "last_bytes": self.last_report_bytes,
            "seq": self.last_raw_seq, "received_at": self.last_report_at or None,
            "age": round(now - self.last_report_at, 2) if self.last_report_at else None,
            "fields": count_leaf_fields(self.raw), "sections": [k for k in self.raw if isinstance(self.raw.get(k), dict)],
        }


def count_leaf_fields(value: Any) -> int:
    if isinstance(value, dict):
        return sum(count_leaf_fields(v) for v in value.values()) if value else 0
    if isinstance(value, list):
        return sum(count_leaf_fields(v) for v in value) if value else 0
    return 1
