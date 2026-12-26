import copy
import json
import tempfile
import unittest
from pathlib import Path

from bambu_deck.control import ControlError, build_control
from bambu_deck.runtime import PrinterRuntime, _demo_raw
from bambu_deck.status import normalize_status


class ControlBuilderTests(unittest.TestCase):
    def setUp(self):
        self.running = normalize_status(_demo_raw("printing"), "H3C")
        self.idle = normalize_status(_demo_raw("idle"), "H3C")

    def build(self, status, **params):
        return build_control(status, params, 42)

    def test_native_h3c_temperature_payloads(self):
        payloads, action, summary = self.build(self.idle, action="set_temp", channel="nozzle", value=215)
        self.assertEqual(action, "set_temp")
        self.assertEqual(payloads, [{"print": {"sequence_id": "42", "command": "set_nozzle_temp", "extruder_index": 0, "target_temp": 215}}])
        self.assertIn("215", summary)
        payloads, _, _ = self.build(self.idle, action="set_temp", channel="bed", value=60)
        self.assertEqual(payloads, [{"print": {"sequence_id": "42", "command": "set_bed_temp", "temp": 60}}])
        payloads, _, _ = self.build(self.idle, action="set_temp", channel="chamber", value=50)
        self.assertEqual(payloads, [{"print": {"sequence_id": "42", "command": "set_ctt", "ctt_val": 50}}])
        payloads, _, _ = self.build(self.idle, action="set_temp", channel="chamber", value=0)
        self.assertEqual(payloads[0]["print"]["ctt_val"], 0)

    def test_temperature_ranges_and_chamber_switch_threshold(self):
        for ch, bad in (("nozzle", [-1, 351, 12.5, "200", True, float("nan")]),
                        ("bed", [-1, 121, 65.8]), ("chamber", [-1, 1, 30, 39, 66, 45.5])):
            for value in bad:
                with self.subTest(ch=ch, value=value):
                    with self.assertRaises(ControlError):
                        self.build(self.idle, action="set_temp", channel=ch, value=value)
        self.build(self.idle, action="set_temp", channel="chamber", value=40)
        self.build(self.idle, action="set_temp", channel="chamber", value=65)
        self.build(self.idle, action="set_temp", channel="nozzle", value=350)
        self.build(self.idle, action="set_temp", channel="bed", value=120)
        with self.assertRaises(ControlError):
            self.build(self.idle, action="set_temp", channel="enclosure", value=40)

    def test_thermal_and_fan_writes_locked_while_running_paused_prepare(self):
        for state in ("RUNNING", "PAUSED", "PREPARE"):
            st = copy.deepcopy(self.idle); st["state"] = state; st["capabilities"]["thermal_unlocked"] = False
            for params in ({"action": "set_temp", "channel": "nozzle", "value": 200}, {"action": "fan", "fan": "chamber", "speed": 50}):
                with self.subTest(state=state, action=params["action"]):
                    with self.assertRaises(ControlError) as ctx:
                        build_control(st, params, 1)
                    self.assertIn("锁定", str(ctx.exception))

    def test_native_fan_payloads_and_allowlist(self):
        for key, idx in (("right_aux", 2), ("left_aux", 10), ("chamber", 15)):
            payloads, action, _ = self.build(self.idle, action="fan", fan=key, speed=60)
            self.assertEqual(action, "fan")
            self.assertEqual(payloads, [{"print": {"sequence_id": "42", "command": "set_fan", "fan_index": idx, "speed": 60}}])
        for key in ("part", "exhaust", "heatbreak", "fan_0"):
            with self.assertRaises(ControlError):
                self.build(self.idle, action="fan", fan=key, speed=50)
        for speed in (-10, 55, 105, 33.3, None):
            with self.assertRaises(ControlError):
                self.build(self.idle, action="fan", fan="chamber", speed=speed)

    def test_light_is_chamber_only_and_allowed_during_print(self):
        payloads, action, _ = self.build(self.running, action="light", on=False)
        self.assertEqual(action, "light")
        ctrl = payloads[0]["system"]
        self.assertEqual(ctrl["command"], "ledctrl")
        self.assertEqual(ctrl["led_node"], "chamber_light")
        self.assertEqual(ctrl["led_mode"], "off")
        self.assertEqual(ctrl["sequence_id"], "42")
        with self.assertRaises(ControlError):
            self.build(self.running, action="light", on="false")
        st = copy.deepcopy(self.running); st["lights"] = {}
        with self.assertRaises(ControlError):
            build_control(st, {"action": "light", "on": True}, 1)

    def test_job_flow_and_speed(self):
        for state, action in (("RUNNING", "pause"), ("PAUSED", "resume"), ("PREPARE", "pause")):
            st = copy.deepcopy(self.running); st["state"] = state
            payloads, _, _ = build_control(st, {"action": action}, 9)
            self.assertEqual(payloads, [{"print": {"sequence_id": "9", "command": action}}])
        # Resuming a paused job is valid; nonsensical transitions are rejected.
        st = copy.deepcopy(self.running); st["state"] = "PAUSED"
        self.assertEqual(build_control(st, {"action": "resume"}, 9)[0][0]["print"]["command"], "resume")
        for state, action in (("IDLE", "pause"), ("RUNNING", "resume"), ("FINISHED", "stop"), ("FINISHED", "pause"), ("IDLE", "resume")):
            st = copy.deepcopy(self.running); st["state"] = state
            with self.subTest(state=state, action=action):
                with self.assertRaises(ControlError):
                    build_control(st, {"action": action}, 9)
        payloads, _, _ = build_control(self.running, {"action": "speed", "level": 3}, 5)
        self.assertEqual(payloads, [{"print": {"sequence_id": "5", "command": "print_speed", "param": "3"}}])
        for lvl in (0, 5, "2"):
            with self.assertRaises(ControlError):
                build_control(self.running, {"action": "speed", "level": lvl}, 5)
        with self.assertRaises(ControlError):
            build_control(self.idle, {"action": "speed", "level": 2}, 5)

    def test_motion_gcode_extrusion_and_file_actions_cannot_be_generated(self):
        forbidden = ["home", "jog", "move", "extrude", "gcode", "gcode_line", "print_file", "delete_file",
                     "file_delete", "delete", "firmware_update", "set_fan", "unknown_action"]
        for action in forbidden:
            with self.subTest(action=action):
                with self.assertRaises(ControlError) as ctx:
                    self.build(self.idle, action=action, axis="X", delta=10, lines="M104 S300", path="x.gcode")
                self.assertIn("停用", str(ctx.exception)) if action in ("home", "jog", "move", "extrude", "gcode", "gcode_line", "print_file", "delete_file") else None

    def test_legacy_or_unknown_printer_is_read_only_for_thermal_and_fans(self):
        raw = {"print": {"gcode_state": "IDLE", "bed_temper": 25.0, "nozzle_temper": 26.0, "lights_report": [{"node": "chamber_light", "mode": "off"}],
                         "cooling_fan_speed": "3"}}
        st = normalize_status(raw, "P1S")
        self.assertEqual(st["platform"], "legacy")
        self.assertFalse(st["capabilities"]["temperature"])
        self.assertFalse(st["capabilities"]["fan"])
        with self.assertRaises(ControlError):
            build_control(st, {"action": "set_temp", "channel": "bed", "value": 60}, 1)
        with self.assertRaises(ControlError):
            build_control(st, {"action": "fan", "fan": "part", "speed": 50}, 1)
        # Its reported chamber light remains an explicit, narrow capability.
        payloads, _, _ = build_control(st, {"action": "light", "on": True}, 1)
        self.assertEqual(payloads[0]["system"]["led_node"], "chamber_light")


class LiveviewCameraTests(unittest.TestCase):
    def setUp(self):
        self.raw = _demo_raw("idle")
        self.status = normalize_status(self.raw, "H3C")

    def test_h3c_reports_two_real_cameras_and_ignores_internal_sensor(self):
        cams = self.status["cameras"]
        self.assertEqual(cams["current"], 5); self.assertEqual(cams["current_key"], "birdseye")
        self.assertTrue(cams["switchable"]); self.assertTrue(self.status["capabilities"]["liveview_switch"])
        self.assertEqual([(c["id"], c["key"], c["label"], c["active"]) for c in cams["options"]],
                         [(4, "chamber", "舱内摄像头", False), (5, "birdseye", "俯视摄像头", True)])
        st4 = normalize_status({"print": {"ipcam": {"current_liveview": 4, "support_liveview_cams": [4, 5], "cam_present": [1, 4, 5]}}}, "H3C")
        self.assertEqual(st4["cameras"]["current_key"], "chamber")
        self.assertEqual([c["active"] for c in st4["cameras"]["options"]], [True, False])

    def test_switch_payload_matches_bambu_studio_protocol(self):
        payloads, action, summary = build_control(self.status, {"action": "camera_switch", "camera": "chamber"}, 73)
        self.assertEqual(action, "camera_switch"); self.assertIn("舱内摄像头", summary)
        self.assertEqual(payloads, [{"camera": {"sequence_id": "73", "command": "change_liveview_cam_idx",
                                                "camera_id": 4, "peer_name": "studio", "version": 1}}])
        st4 = normalize_status({"print": {"ipcam": {"current_liveview": 4, "support_liveview_cams": [4, 5]}}}, "H3C")
        payloads, _, summary = build_control(st4, {"action": "switch_camera", "camera": "俯视摄像头"}, 74)
        self.assertEqual(payloads[0]["camera"]["camera_id"], 5); self.assertIn("俯视摄像头", summary)

    def test_rejects_same_unknown_or_unreported_cameras(self):
        with self.assertRaises(ControlError) as ctx:
            build_control(self.status, {"action": "camera_switch", "camera": "birdseye"}, 1)
        self.assertIn("已经是", str(ctx.exception))
        for cam in ("calibration", 1, 6, True, None):
            with self.assertRaises(ControlError):
                build_control(self.status, {"action": "camera_switch", "camera": cam}, 2)
        single = normalize_status({"print": {"ipcam": {"current_liveview": 4, "support_liveview_cams": [4]}}}, "H3C")
        self.assertFalse(single["capabilities"]["liveview_switch"])
        with self.assertRaises(ControlError):
            build_control(single, {"action": "camera_switch", "camera": "chamber"}, 3)
        legacy = normalize_status({"print": {"ipcam": {"current_liveview": 4, "support_liveview_cams": [4, 5]}}}, "P1S")
        self.assertFalse(legacy["cameras"]["switchable"])

    def test_runtime_publishes_qos1_and_drops_old_picture_until_confirmation(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup); root = Path(tmp.name)
        rt = PrinterRuntime({"serial": "TESTSN00000001", "ip": "127.0.0.1", "access_code": "test-code", "name": "Unit H3C", "model": "H3C"}, root / "web", root / "live")
        rt.telemetry.raw = _demo_raw("idle"); rt.telemetry.last_report_at = rt.last_report = __import__("time").time()
        rt.connected = True; rt.service_state = "connected"; rt.cfg["model"] = "H3C"
        worker = FakeWorker(); rt._mqtt_worker = worker; rt.camera.seq = 9; rt.camera.frame = b"old-camera-frame"
        res = rt.control("camera_switch", {"camera": "chamber"})
        self.assertEqual(res["action"], "camera_switch"); self.assertEqual(worker.qos, [1]); self.assertIn("舱内摄像头", res["summary"])
        self.assertEqual(rt._camera_switch_target, 4); self.assertEqual(rt.camera.frame, b""); self.assertEqual(rt.camera.state, "connecting")
        # An acknowledgement alone does not repaint the view; wait for actual reported current_liveview.
        rt.handle_report(b'{"camera":{"command":"change_liveview_cam_idx","sequence_id":"1","result":0,"reason":""}}')
        self.assertEqual(rt.telemetry.receipts[-1]["state"], "acked"); self.assertEqual(rt._camera_switch_target, 4); self.assertEqual(rt.camera.frame, b"")
        rt.handle_report(b'{"print":{"command":"push_status","gcode_state":"IDLE","ipcam":{"current_liveview":4}}}')
        self.assertIsNone(rt._camera_switch_target); self.assertEqual(rt.telemetry.status()["cameras"]["current_key"], "chamber")
        self.assertEqual(rt.camera.state, "idle")

    def test_runtime_recovers_if_switch_is_not_confirmed(self):
        rt = PrinterRuntime({"serial": "TESTSN00000001", "ip": "127.0.0.1", "access_code": "test-code", "name": "Unit H3C", "model": "H3C"}, Path(tempfile.gettempdir()) / "bambu-unit-none", Path(tempfile.gettempdir()) / "bambu-unit-none-live")
        rt.telemetry.raw = _demo_raw("idle"); rt.cfg["model"] = "H3C"; rt.connected = True
        rt._prepare_camera_switch(4, "舱内摄像头"); rt._camera_switch_deadline = 0.0
        rt._check_camera_switch_report()
        self.assertIsNone(rt._camera_switch_target); self.assertEqual(rt.camera.state, "idle")


class MqttWireTests(unittest.TestCase):
    def test_qos1_publish_puts_packet_id_after_topic(self):
        import struct
        from bambu_deck.mqtt import MqttSession
        session = MqttSession("127.0.0.1", 8883, "bblp", "test", "unit"); session._packet_id = 41
        sent = []; session._send_packet = lambda head, body: sent.append((head, body))
        payload = '{"camera":{"command":"change_liveview_cam_idx","camera_id":5}}'
        session.publish("device/SN/request", payload, qos=1)
        head, body = sent[-1]; topic_len = struct.unpack("!H", body[:2])[0]
        self.assertEqual(head, 0x32); self.assertEqual(body[2:2 + topic_len], b"device/SN/request")
        self.assertEqual(struct.unpack("!H", body[2 + topic_len:4 + topic_len])[0], 42)
        self.assertEqual(body[4 + topic_len:].decode(), payload)
        session.publish("device/SN/request", "{}"); self.assertEqual(sent[-1][0], 0x30)


class FakeWorker:
    def __init__(self):
        self.sent = []
        self.qos = []
        self.closed = False
        self.requested = 0

    def publish_command(self, payload, qos=0):
        self.sent.append(json.loads(payload)); self.qos.append(qos)

    def close(self):
        self.closed = True

    def request_pushall(self):
        self.requested += 1


class RuntimePublicationTests(unittest.TestCase):
    def make_runtime(self, scenario="idle"):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        rt = PrinterRuntime({"serial": "TESTSN00000001", "ip": "127.0.0.1", "access_code": "test-code", "name": "Unit H3C", "model": "H3C"}, root / "web", root / "live")
        rt.telemetry.raw = _demo_raw(scenario)
        rt.telemetry.last_report_at = rt.last_report = __import__("time").time()
        rt.connected = True; rt.service_state = "connected"
        worker = FakeWorker(); rt._mqtt_worker = worker
        return rt, worker

    def test_publish_only_after_allowlisted_payload_and_link_ack(self):
        rt, worker = self.make_runtime("idle")
        result = rt.control("set_temp", {"channel": "nozzle", "value": 215})
        self.assertEqual(result["sequence_id"], "1")
        self.assertEqual(result["count"], 1)
        self.assertEqual(worker.sent, [{"print": {"sequence_id": "1", "command": "set_nozzle_temp", "extruder_index": 0, "target_temp": 215}}])
        self.assertEqual(rt.telemetry.receipts[-1]["state"], "sent")
        rt.handle_report(b'{"print":{"command":"set_nozzle_temp","sequence_id":"1","result":"success","reason":""}}')
        self.assertEqual(rt.telemetry.receipts[-1]["state"], "acked")
        rt.control("fan", {"fan": "right_aux", "speed": 40})
        self.assertEqual(worker.sent[-1]["print"]["fan_index"], 2)
        with self.assertRaises(ControlError):
            rt.control("home", {})
        self.assertEqual(len(worker.sent), 2)

    def test_dry_run_never_publishes(self):
        rt, worker = self.make_runtime("idle")
        result = rt.control("set_temp", {"channel": "bed", "value": 60}, dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertEqual(worker.sent, [])
        self.assertEqual(len(rt.telemetry.receipts), 0)

    def test_ams_publish_returns_ack_state_and_demo_transitions(self):
        rt, worker = self.make_runtime("idle")
        res = rt.control("ams_load", {"slot": 0})
        self.assertEqual(res["action"], "ams_load")
        self.assertEqual(worker.sent[-1]["print"]["command"], "ams_change_filament")
        rt.handle_report(b'{"print":{"command":"ams_change_filament","sequence_id":"1","result":"success","reason":""}}')
        self.assertEqual(rt.telemetry.receipts[-1]["state"], "acked")

    def test_disconnected_printer_rejects_real_writes(self):
        rt, worker = self.make_runtime("idle")
        rt.connected = False
        with self.assertRaises(ControlError) as ctx:
            rt.control("light", {"on": True})
        self.assertIn("未连接", str(ctx.exception))
        self.assertEqual(worker.sent, [])



class Ams3hControlTests(unittest.TestCase):
    def setUp(self):
        self.idle = normalize_status(_demo_raw("idle"), "H3C")
        self.running = normalize_status(_demo_raw("printing"), "H3C")

    def test_load_uses_native_rack_protocol_and_filament_midpoints(self):
        payloads, action, summary = build_control(self.idle, {"action": "ams_load", "slot": 0}, 51)
        self.assertEqual(action, "ams_load")
        self.assertEqual(payloads, [{"print": {"command": "ams_change_filament", "sequence_id": "51", "ams_id": 32, "target": 32, "slot_id": 0, "extruder_id": 0, "curr_temp": 250, "tar_temp": 250}}])
        self.assertIn("槽位 1", summary)
        # PLA slot 2 targets midpoint 215 C; current mounted PETG tool midpoint stays 250 C.
        payloads, _, _ = build_control(self.idle, {"action": "ams", "load": True, "slot": 1}, 52)
        self.assertEqual(payloads[0]["print"]["target"], 32)
        self.assertEqual(payloads[0]["print"]["slot_id"], 1)
        self.assertEqual((payloads[0]["print"]["curr_temp"], payloads[0]["print"]["tar_temp"]), (250, 215))

    def test_unload_targets_feeder_255_minus_slot_and_only_active_slot(self):
        payloads, action, summary = build_control(self.idle, {"action": "ams_unload", "slot": 3}, 53)
        self.assertEqual(action, "ams_unload")
        self.assertEqual(payloads, [{"print": {"command": "ams_change_filament", "sequence_id": "53", "ams_id": 32, "target": 255, "slot_id": 252, "extruder_id": 0, "curr_temp": 250, "tar_temp": 250}}])
        self.assertIn("手动", summary)
        # Omitting slot chooses the currently feeding slot.
        implicit, _, _ = build_control(self.idle, {"action": "ams_unload"}, 54)
        self.assertEqual(implicit[0]["print"]["slot_id"], 252)
        with self.assertRaises(ControlError):
            build_control(self.idle, {"action": "ams_unload", "slot": 0}, 55)
        payloads, _, _ = build_control(self.idle, {"action": "ams", "load": False, "slot": 3}, 56)
        self.assertEqual(payloads[0]["print"]["target"], 255)

    def test_load_validation_empty_active_unknown_slot_and_ranges(self):
        for params in ({"slot": 8}, {"slot": 3}, {"slot": -1}, {"slot": 9}, {"slot": "1"}, {"slot": True}, {}):
            with self.subTest(params=params):
                with self.assertRaises(ControlError):
                    build_control(self.idle, dict({"action": "ams_load"}, **params), 1)
        with self.assertRaises(ControlError):
            build_control(self.idle, {"action": "ams_load", "slot": 0, "ams_id": 0}, 1)
        with self.assertRaises(ControlError):
            build_control(self.idle, {"action": "ams", "slot": 0}, 1)

    def test_ams_is_locked_during_active_print_and_paused(self):
        for state in ("RUNNING", "PAUSED", "PREPARE"):
            st = copy.deepcopy(self.idle); st["state"] = state; st["capabilities"]["thermal_unlocked"] = False
            for action in ("ams_load", "ams_unload"):
                with self.subTest(state=state, action=action):
                    with self.assertRaises(ControlError) as ctx:
                        build_control(st, {"action": action, "slot": 0}, 1)
                    self.assertIn("禁止进料/退料", str(ctx.exception))

    def test_legacy_platform_has_no_ams_control(self):
        st = normalize_status({"print": {"gcode_state": "IDLE", "ams": {"ams": [{"id": "0", "tray": [{"id": "0", "tray_type": "PLA"}]}]}}}, "P1S")
        self.assertFalse(st["capabilities"]["ams_feed"])
        with self.assertRaises(ControlError):
            build_control(st, {"action": "ams_load", "slot": 0}, 1)


if __name__ == "__main__":
    unittest.main()
