import copy
import time
import unittest

from bambu_deck.runtime import _demo_raw
from bambu_deck.status import TelemetryStore, deep_merge, normalize_status, packed_temp, count_leaf_fields


class StatusNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.raw = _demo_raw("printing")
        self.st = normalize_status(self.raw, "H3C")

    def test_packed_temperatures_are_decoded(self):
        self.assertEqual(packed_temp((245 << 16) | 38), (38, 245))
        self.assertEqual(self.st["nozzle"], {"now": 245.0, "target": 245.0})
        self.assertEqual(self.st["bed"], {"now": 70.0, "target": 70.0})
        self.assertEqual(self.st["chamber"], {"now": 35.0, "target": 0.0})
        self.assertEqual(self.st["model"], "H3C")
        self.assertEqual(self.st["machine"], "Bambu Lab H3C")
        self.assertEqual(self.st["fw"], "01.01.03.39")

    def test_h3c_airduct_fans_and_control_channels(self):
        fans = self.st["fans"]
        self.assertEqual([fans[k]["percent"] for k in ("part", "right_aux", "exhaust", "left_aux", "chamber")], [20, 10, 30, 10, 30])
        self.assertEqual([fans[k]["index"] for k in ("right_aux", "left_aux", "chamber")], [2, 10, 15])
        self.assertFalse(fans["part"]["controllable"])
        self.assertFalse(fans["exhaust"]["controllable"])
        self.assertTrue(fans["chamber"]["controllable"])
        self.assertEqual(self.st["capabilities"]["fan_channels"], {"right_aux": 2, "left_aux": 10, "chamber": 15})
        self.assertEqual(self.st["fan_mode"]["id"], 0)

    def test_control_interlock_during_print(self):
        cap = self.st["capabilities"]
        self.assertEqual(self.st["state"], "RUNNING")
        self.assertTrue(cap["temperature"] and cap["fan"] and cap["light"])
        self.assertFalse(cap["thermal_unlocked"])
        self.assertEqual(self.st["lights"]["chamber"]["mode"], "on")
        self.assertTrue(self.st["lights"]["chamber"]["controllable"])
        self.assertFalse(self.st["lights"]["work"]["controllable"])

    def test_nine_hotend_rack(self):
        self.assertEqual(len(self.st["hotends"]), 9)
        active = self.st["active_hotend"]
        self.assertEqual(active["slot"], 3)
        self.assertEqual((active["now"], active["target"]), (245, 245))
        self.assertTrue(active["mounted"])
        self.assertEqual(sum(1 for h in self.st["hotends"] if h["mounted"]), 1)

    def test_ams3h_existence_bits_not_inferred_from_stale_types(self):
        raw = {"ams": {"tray_now": "3", "tray_exist_bits": "7f0000000", "ams": [{"id": "32", "info": "240002006", "tray": [
            {"id": "0", "tray_type": "PETG", "tray_color": "61C680FF", "remain": "-1"},
            {"id": "1", "tray_type": "PLA", "tray_color": "000000FF"},
            {"id": "2", "tray_type": "PETG", "tray_color": "AE96D4FF"},
            {"id": "3", "tray_type": "PETG", "tray_color": "F4F1E8FF", "remain": "62", "remain_g": "623"},
            {"id": "4", "tray_type": "PETG", "tray_color": "F7D959FF"},
            {"id": "5", "tray_type": "PETG", "tray_color": "DE4343FF"},
            {"id": "6", "tray_type": "HIPS", "tray_color": "F4F1E8FF"},
            {"id": "7", "tray_type": "PLA", "tray_color": "FFFFFFFF"},
            {"id": "8", "tray_type": "PLA", "tray_color": "FFFFFFFF"},
        ], "zone_info": [{"zone_id": 0, "temp": "27.9", "humidity": "5"}, {"zone_id": 1, "temp": "30.2", "humidity": "4"}]}]}}
        st = normalize_status({"print": raw}, "H3C")
        ams = st["ams"]
        self.assertEqual(ams["loaded_count"], 7)
        self.assertEqual(ams["slot_count"], 9)
        unit = ams["units"][0]
        self.assertEqual(unit["name"], "AMS 3H")
        self.assertTrue(unit["slots"][3]["present"] and unit["slots"][3]["active"])
        self.assertFalse(unit["slots"][7]["present"])
        self.assertEqual(unit["slots"][3]["remain"], 62)
        self.assertIsNone(unit["slots"][0]["remain"])
        self.assertEqual(ams["active"], {"unit": 32, "slot": 3})
        self.assertEqual(unit["zones"][0]["temp"], 27.9)

    def test_partial_updates_merge_without_losing_unknown_fields(self):
        base = {"print": {"gcode_state": "IDLE", "vendor_x": {"a": 1, "keep": True}}, "info": {"version": "x"}}
        patch = {"print": {"nozzle_temper": 33.2, "vendor_x": {"b": 2}}}
        merged = deep_merge(base, patch)
        self.assertEqual(merged["print"]["gcode_state"], "IDLE")
        self.assertEqual(merged["print"]["vendor_x"], {"a": 1, "keep": True, "b": 2})
        self.assertEqual(base["print"]["vendor_x"], {"a": 1, "keep": True})
        self.assertEqual(merged["info"], {"version": "x"})
        self.assertGreater(count_leaf_fields(self.raw), 100)


class TelemetryStoreTests(unittest.TestCase):
    def test_raw_store_keeps_all_sections_and_command_receipts(self):
        store = TelemetryStore("H3C")
        store.apply(_demo_raw("printing"), 1000)
        store.apply({"info": {"command": "get_version", "module": [{"name": "ota", "product_name": "Bambu Lab H3C", "sw_ver": "9.9"}]}}, 128)
        store.apply({"print": {"gcode_state": "PAUSED"}}, 20)
        self.assertEqual(store.raw["print"]["gcode_state"], "PAUSED")
        self.assertEqual(store.raw["print"]["device"]["airduct"]["modeCur"], 0)
        store.apply({"mystery": {"foo": [1, 2, 3]}}, 30)
        self.assertEqual(store.raw["mystery"], {"foo": [1, 2, 3]})
        self.assertEqual(store.reports, 3)
        self.assertEqual(store.bytes, 1000 + 128 + 20)
        self.assertGreater(store.meta()["fields"], 100)
        meta = store.meta()
        self.assertEqual(meta["sections"][0], "print")
        self.assertGreater(meta["fields"], 100)
        store.register_command("7", "set_fan", "腔体循环风扇设为 60%")
        store.apply({"print": {"command": "set_fan", "sequence_id": "7", "result": "success", "reason": ""}}, 90)
        # An ACK must never overwrite the push_status command or telemetry.
        self.assertEqual(store.raw["print"]["command"], "push_status")
        self.assertEqual(store.raw["print"]["gcode_state"], "PAUSED")
        receipt = store.receipts[-1]
        self.assertEqual(receipt["state"], "acked")
        self.assertEqual(store.acks[-1]["command"], "set_fan")


if __name__ == "__main__":
    unittest.main()
