"""Allow-listed printer controls.

Only job flow, speed, enclosure light, thermal targets and (on H3C/P3C) native
air-duct fan speeds can be generated here.  There is intentionally no path to
emit axis moves, homing, extrusion, arbitrary G-code, file deletion or print
startup.  Motion commands simply do not exist in this module.
"""
from __future__ import annotations

import math
from typing import Any

from .status import H3C_CONTROLLABLE_FANS, LIVEVIEW_CAMERAS, SAFE_THERMAL_STATES

SPEED_LABELS = {1: "静音", 2: "标准", 3: "运动", 4: "狂暴"}
TEMP_LABELS = {"nozzle": "喷嘴", "bed": "热床", "chamber": "腔体"}
FAN_LABELS = {"right_aux": "右侧辅助风扇", "left_aux": "左侧辅助风扇", "chamber": "腔体循环风扇"}
PRINT_OPTION_LABELS = {"auto_recovery": "自动恢复", "auto_switch_filament": "AMS 自动续料", "air_print_detect": "空气打印检测"}
CALIBRATION_LABELS = {"xcam_cali": "Xcam 校准", "bed_leveling": "热床调平", "vibration": "振动补偿", "motor_noise": "电机噪声", "nozzle_cali": "喷嘴校准", "bed_cali": "热床校准", "clumppos_cali": "夹爪位置"}


class ControlError(ValueError):
    """A rejected control request; message is safe to show in the UI."""


def _number_int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ControlError("参数必须是整数")
    if not math.isfinite(float(value)) or float(value) != int(value):
        raise ControlError("参数必须是整数")
    return int(value)


def _enabled(str_) -> bool:
    return bool(str_.strip())


def build_control(status: dict, params: dict, seq: int) -> tuple[list[dict], str, str]:
    """Return (payloads, action, human_summary). Never performs I/O."""
    action = str(params.get("action") or "").strip().lower()
    sid = str(seq)
    state = str(status.get("state") or "UNKNOWN")
    caps = status.get("capabilities") if isinstance(status.get("capabilities"), dict) else {}

    if action in ("pause", "resume", "stop"):
        allowed = {"pause": ("RUNNING", "PREPARE"), "resume": ("PAUSED", "PAUSING"),
                   "stop": ("RUNNING", "PAUSED", "PREPARE", "PAUSING")}
        if state not in allowed[action]:
            raise ControlError("当前打印状态不允许该操作")
        label = {"pause": "暂停打印", "resume": "继续打印", "stop": "停止打印"}[action]
        return [{"print": {"sequence_id": sid, "command": action}}], action, label

    if action == "speed":
        level = _number_int(params.get("level"))
        if level not in (1, 2, 3, 4):
            raise ControlError("速度档位必须是 1–4")
        if state not in ("RUNNING", "PAUSED"):
            raise ControlError("仅打印中或暂停时可切换速度档位")
        payload = {"print": {"sequence_id": sid, "command": "print_speed", "param": str(level)}}
        return [payload], action, f"速度切换为 {SPEED_LABELS[level]}"

    if action == "light":
        if state not in SAFE_THERMAL_STATES and state not in ("RUNNING", "PAUSED", "PREPARE", "PAUSING"):
            raise ControlError("尚未收到打印机状态，请稍候")
        nodes = params.get("nodes")
        if "on" not in params:
            raise ControlError("缺少灯光开关状态 on")
        on = params.get("on")
        if not isinstance(on, bool):
            raise ControlError("on 必须是布尔值")
        lights = status.get("lights") if isinstance(status.get("lights"), dict) else {}
        # Only chamber_light is exposed for control.  work_light is an X1 status
        # indicator and chamber_light2 is absent on H3C; never send blind toggles.
        lamp = lights.get("chamber")
        if not isinstance(lamp, dict) or not lamp.get("controllable"):
            raise ControlError("打印机未上报可控制的舱内照明")
        payload = {"system": {
            "sequence_id": sid, "command": "ledctrl", "led_node": lamp.get("node", "chamber_light"),
            "led_mode": "on" if on else "off", "led_on_time": 500, "led_off_time": 500,
            "loop_times": 1, "interval_time": 1000,
        }}
        return [payload], action, f"舱内照明{'开启' if on else '关闭'}"

    if action in ("set_temp", "set_temperature", "temperature"):
        if not caps.get("temperature"):
            raise ControlError("当前机型未验证原生温控接口，本版本仅开放状态监测")
        channel = str(params.get("channel") or params.get("target") or "").strip().lower()
        if channel not in TEMP_LABELS:
            raise ControlError("未知温控通道，仅支持 nozzle / bed / chamber")
        if not caps.get("thermal_unlocked"):
            raise ControlError("打印机正在执行任务，热管理目标已锁定；请在空闲、完成或失败状态下调节")
        target = _number_int(params.get("value", params.get("temp", params.get("target_temp"))))
        limits = status.get("limits") or {}
        if channel == "nozzle":
            high = int(limits.get("nozzle_max", 350))
            if target < 0 or target > high:
                raise ControlError(f"喷嘴目标温度需在 0–{high} ℃ 之间")
            payload = {"print": {"sequence_id": sid, "command": "set_nozzle_temp",
                                 "extruder_index": 0, "target_temp": target}}
            return [payload], "set_temp", f"喷嘴目标温度设为 {target} ℃"
        if channel == "bed":
            high = int(limits.get("bed_max", 120))
            if target < 0 or target > high:
                raise ControlError(f"热床目标温度需在 0–{high} ℃ 之间")
            payload = {"print": {"sequence_id": sid, "command": "set_bed_temp", "temp": target}}
            return [payload], "set_temp", f"热床目标温度设为 {target} ℃"
        # Chamber heater on H3C.  Below the 40 C switch-on threshold the firmware
        # keeps the heater off and zeroes the target, so reject ambiguous 1..39.
        chamber = status.get("chamber")
        if not isinstance(chamber, dict):
            raise ControlError("打印机未上报腔体加热模块")
        high = int(limits.get("chamber_max", 65))
        low_heat = int(limits.get("chamber_min_heat", 40))
        if target != 0 and not (low_heat <= target <= high):
            raise ControlError(f"腔体目标温度须为 0 ℃（关闭加热）或 {low_heat}–{high} ℃")
        payload = {"print": {"sequence_id": sid, "command": "set_ctt", "ctt_val": target}}
        return [payload], "set_temp", f"腔体目标温度设为 {target} ℃"

    if action == "fan":
        if not caps.get("fan"):
            raise ControlError("当前机型未验证原生风扇控制接口，本版本仅开放转速监测")
        if not caps.get("thermal_unlocked"):
            raise ControlError("打印机正在执行任务，风速已锁定；请在空闲、完成或失败状态下调节")
        key = str(params.get("fan") or params.get("channel") or "").strip().lower()
        allowed = caps.get("fan_channels") or H3C_CONTROLLABLE_FANS
        if key not in allowed:
            raise ControlError("该风扇不支持手动调速；仅右侧辅助、左侧辅助与腔体循环风扇可调")
        fans = status.get("fans") if isinstance(status.get("fans"), dict) else {}
        if key not in fans or not fans[key].get("controllable"):
            raise ControlError("打印机当前未上报该风扇")
        speed = _number_int(params.get("speed", params.get("value")))
        if speed < 0 or speed > 100 or speed % 10 != 0:
            raise ControlError("风速须为 0–100% 且按 10% 步进")
        payload = {"print": {"sequence_id": sid, "command": "set_fan",
                             "fan_index": int(allowed[key]), "speed": speed}}
        return [payload], action, f"{FAN_LABELS.get(key, key)}设为 {speed}%"

    if action in ("ams", "ams_load", "ams_unload"):
        return _ams_change(status, params, sid, action)

    if action in ("camera_switch", "switch_camera", "liveview_camera"):
        # Bambu Studio's camera.change_liveview_cam_idx, verified against the H3C report
        # schema and the community-maintained H3C integration. This selects which
        # built-in camera feeds the single RTSP live view; it is global to all viewers.
        if not caps.get("liveview_switch"):
            raise ControlError("打印机当前未上报两个可切换的实况摄像头")
        cameras = status.get("cameras") if isinstance(status.get("cameras"), dict) else {}
        options = {item.get("id"): item for item in (cameras.get("options") or []) if isinstance(item, dict)}
        raw_camera = params.get("camera", params.get("camera_key", params.get("camera_id")))
        if isinstance(raw_camera, str):
            key = raw_camera.strip().lower()
            aliases = {"chamber": 4, "main": 4, "内置": 4, "舱内": 4, "舱内摄像头": 4,
                       "birdseye": 5, "top": 5, "topdown": 5, "top-down": 5, "overview": 5, "俯视": 5, "俯视摄像头": 5}
            target = aliases.get(key)
        elif isinstance(raw_camera, int) and not isinstance(raw_camera, bool):
            target = raw_camera
        else:
            target = None
        if target is None:
            raise ControlError("camera 必须是 chamber（舱内摄像头）或 birdseye（俯视摄像头）")
        if target not in options:
            raise ControlError("打印机未报告该摄像头，无法切换")
        current = cameras.get("current")
        if target == current:
            raise ControlError("打印机当前已经是这个实况摄像头")
        cam_key, cam_label = LIVEVIEW_CAMERAS[target]
        payload = {"camera": {"sequence_id": sid, "command": "change_liveview_cam_idx",
                              "camera_id": target, "peer_name": "studio", "version": 1}}
        return [payload], "camera_switch", f"实况摄像头切换为{cam_label}"

    # ── firmware 0.4.34 parity: extra whitelist commands (KSDIY bambu_studio_api.c) ──
    if action == "skip_objects":
        if state not in ("RUNNING", "PAUSED"):
            raise ControlError("仅打印中或暂停时可跳过对象")
        raw = params.get("objects", params.get("obj_list", params.get("part_ids")))
        if not isinstance(raw, (list, tuple)) or not raw:
            raise ControlError("objects 必须是非空整数数组（对象 part id）")
        if len(raw) > 64:
            raise ControlError("一次最多跳过 64 个对象")
        ids = []
        for v in raw:
            iv = _number_int(v)
            if iv < 0 or iv > 100000:
                raise ControlError("对象编号无效")
            ids.append(iv)
        payload = {"print": {"sequence_id": sid, "command": "skip_objects", "obj_list": ids}}
        return [payload], action, "跳过对象 " + ", ".join(str(i) for i in ids)

    if action == "clean_print_error":
        err = params.get("print_error", status.get("print_error", 0))
        err = _number_int(err if err is not None else 0)
        if err < 0:
            raise ControlError("print_error 无效")
        subtask = str(params.get("subtask_id") or "0")[:64]
        payload = {"print": {"sequence_id": sid, "command": "clean_print_error", "subtask_id": subtask, "print_error": err}}
        return [payload], action, f"清除打印报错（code {err}）"

    if action == "stop_buzzer":
        payload = {"print": {"sequence_id": sid, "command": "buzzer_ctrl", "mode": 0}}
        return [payload], action, "停止蜂鸣"

    if action == "close_air_filter":
        payload = {"print": {"sequence_id": sid, "command": "close_air_filt"}}
        return [payload], action, "关闭空气过滤"

    if action == "refresh_nozzle":
        payload = {"print": {"sequence_id": sid, "command": "refresh_nozzle"}}
        return [payload], action, "刷新喷嘴信息"

    if action in ("print_option", "options"):
        payloads, labels = [], []
        for key in ("auto_recovery", "auto_switch_filament", "air_print_detect"):
            if key in params:
                on = params.get(key)
                if not isinstance(on, bool):
                    raise ControlError(f"{key} 必须是布尔值")
                body = {"sequence_id": sid, "command": "print_option", key: on}
                if key == "auto_recovery":
                    body["option"] = (1 << 0) if on else 0
                payloads.append({"print": body})
                labels.append(f"{PRINT_OPTION_LABELS[key]}{'开启' if on else '关闭'}")
        if not payloads:
            raise ControlError("print_option 需要 auto_recovery / auto_switch_filament / air_print_detect 之一")
        return payloads, action, "；".join(labels)

    if action == "calibration":
        bit_map = (("xcam_cali", 1 << 0), ("bed_leveling", 1 << 1), ("vibration", 1 << 2),
                   ("motor_noise", 1 << 3), ("nozzle_cali", 1 << 4), ("bed_cali", 1 << 5), ("clumppos_cali", 1 << 6))
        opt, labels = 0, []
        for key, bit in bit_map:
            if params.get(key) is True:
                opt |= bit
                labels.append(CALIBRATION_LABELS[key])
        if not opt:
            raise ControlError("calibration 至少选择一项：vibration / bed_leveling / xcam_cali / motor_noise / nozzle_cali / bed_cali / clumppos_cali")
        if state not in SAFE_THERMAL_STATES:
            raise ControlError("仅空闲、完成或失败状态下可启动校准")
        payload = {"print": {"sequence_id": sid, "command": "calibration", "option": opt}}
        return [payload], action, "开始校准：" + "、".join(labels)

    if action == "ams_reset":
        if not caps.get("ams_feed"):
            raise ControlError("当前机型未上报 AMS 供料机构")
        payload = {"print": {"sequence_id": sid, "command": "ams_reset"}}
        return [payload], action, "重置 AMS"

    if action in ("ams_drying_stop", "ams_dry_stop"):
        if not caps.get("ams_feed"):
            raise ControlError("当前机型未上报 AMS 供料机构")
        payload = {"print": {"sequence_id": sid, "command": "auto_stop_ams_dry"}}
        return [payload], action, "停止 AMS 烘干"

    if action in ("ams_refresh_rfid", "ams_get_rfid"):
        if not caps.get("ams_feed"):
            raise ControlError("当前机型未上报 AMS 供料机构")
        slot = _number_int(params.get("slot", params.get("slot_id", 0)))
        if not 0 <= slot <= 8:
            raise ControlError("槽位需在 0–8")
        ams_id = _number_int(params.get("ams_id", 32))
        payload = {"print": {"sequence_id": sid, "command": "ams_get_rfid", "ams_id": ams_id, "slot_id": slot}}
        return [payload], action, f"刷新 RFID（槽位 {slot + 1}）"

    if action in ("camera_timelapse", "camera_record"):
        on = params.get("enable", params.get("on"))
        if not isinstance(on, bool):
            raise ControlError("enable 必须是布尔值")
        cmd = "ipcam_timelapse" if action == "camera_timelapse" else "ipcam_record_set"
        payload = {"camera": {"sequence_id": sid, "command": cmd, "control": "enable" if on else "disable"}}
        return [payload], action, ("开启" if on else "关闭") + ("延时摄影" if action == "camera_timelapse" else "摄像头录制")

    if action == "camera_resolution":
        res = str(params.get("resolution") or "").strip()
        if not res or len(res) > 16 or not all(ch.isalnum() for ch in res):
            raise ControlError("resolution 无效（如 1080p / 720p）")
        payload = {"camera": {"sequence_id": sid, "command": "ipcam_resolution_set", "resolution": res}}
        return [payload], action, f"摄像头分辨率设为 {res}"

    if action in ("home", "jog", "move", "extrude", "gcode", "gcode_line", "print_file", "delete_file"):
        raise ControlError("本版本已停用运动、归零、挤出、自由 G-code 与文件操作；AMS 请使用 ams_load / ams_unload")
    raise ControlError("未知控制动作")


def _ams_change(status: dict, params: dict, sid: str, action: str) -> tuple[list[dict], str, str]:
    """H3C / P3C AMS 3H (direct-connected rack) feed / retract.

    Wire format cross-checked against BambuStudio 02.09 PageFilament.cpp,
    DevFilaSystem and the community live-validated H3C integration:
      load   -> ams_id=32, target=32, slot_id=k, extruder_id=0
      unload -> ams_id=32, target=255, slot_id=255-k, extruder_id=0
    AMS 3H cannot rewind; an unload ends with pulling the remaining filament out.
    """
    caps = status.get("capabilities") if isinstance(status.get("capabilities"), dict) else {}
    if not caps.get("ams_feed"):
        raise ControlError("当前机型未上报可控制的 AMS 3H 供料机构，本次仅监测")
    if not caps.get("thermal_unlocked"):
        raise ControlError("打印、暂停或准备期间禁止进料/退料；请等任务结束并确认喷头空闲")
    if action == "ams":
        load = params.get("load")
        if not isinstance(load, bool):
            raise ControlError("action=ams 时 load 必须是布尔值")
    else:
        load = action == "ams_load"
    ams = status.get("ams") if isinstance(status.get("ams"), dict) else {}
    units = [u for u in (ams.get("units") or []) if isinstance(u, dict) and u.get("unit") == 32]
    if not units:
        raise ControlError("当前没有上报 AMS 3H 单元（id 32）")
    unit = units[0]
    slots = unit.get("slots") or []
    raw_unit = params.get("unit", params.get("ams_id", 32))
    if raw_unit is not None and raw_unit != "":
        if _number_int(raw_unit) != 32:
            raise ControlError("当前仅支持 H3C 的 AMS 3H 单元（ams_id=32）")
    raw_slot = params.get("slot", params.get("slot_id"))
    if raw_slot is None:
        if load:
            raise ControlError("进料必须指定目标槽位 slot（0–8）")
        active = ams.get("active") or {}
        if active.get("unit") != 32:
            raise ControlError("当前没有正在供料的 AMS 3H 槽位可退料")
        slot_id = _number_int(active.get("slot"))
    else:
        slot_id = _number_int(raw_slot)
    if not 0 <= slot_id < len(slots):
        raise ControlError("AMS 3H 槽位无效（0–8）")
    slot = slots[slot_id]

    def midpoint(item):
        low, high = item.get("nozzle_min"), item.get("nozzle_max")
        if isinstance(low, (int, float)) and isinstance(high, (int, float)) and low > 0 and high > 0:
            return int((low + high) // 2)
        return -1

    active = ams.get("active") or {}
    active_slot = active.get("slot") if active.get("unit") == 32 else None
    on_head = slots[active_slot] if isinstance(active_slot, int) and 0 <= active_slot < len(slots) else None
    if load:
        if not slot.get("present") or not slot.get("type"):
            raise ControlError("目标槽位没有耗材：AMS 3H 必须先装好线材并识别到类型")
        if active_slot == slot_id:
            raise ControlError("该槽位已经在供料中，无需重复进料")
        curr_temp = midpoint(on_head) if on_head else -1
        tar_temp = midpoint(slot)
        title = f"AMS 3H 槽位 {slot_id + 1}（{slot.get('type') or '耗材'}）开始进料"
        normalized = "ams_load"
    else:
        if active_slot is None:
            raise ControlError("当前没有正在供料的 AMS 3H 槽位可退料")
        if slot_id != active_slot:
            raise ControlError(f"仅可为当前供料中的 AMS 3H 槽位 {active_slot + 1} 退料；请先选择正在供料的槽位")
        if not slot.get("present") or not slot.get("type"):
            raise ControlError("当前供料槽位未上报耗材信息，无法计算退料温度")
        curr_temp = tar_temp = midpoint(slot)
        title = f"AMS 3H 槽位 {slot_id + 1} 开始退料（结束后可能需手动抽出余丝）"
        normalized = "ams_unload"
    payload = {"print": {
        "command": "ams_change_filament", "sequence_id": sid, "ams_id": 32,
        "target": 32 if load else 255, "slot_id": slot_id if load else 255 - slot_id,
        "extruder_id": 0, "curr_temp": curr_temp, "tar_temp": tar_temp,
    }}
    return [payload], normalized, title
