import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bambu_deck.app import App
from bambu_deck.media import find_ffmpeg
from bambu_deck.server import make_server

ROOT = Path(__file__).resolve().parents[1]


class DemoServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.app = App(Path(cls.tmp.name) / "unused.json", demo=True, base_dir=ROOT, live_dir=Path(cls.tmp.name) / "live")
        cls.server, cls.port = make_server("127.0.0.1", 0, cls.app)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.app.shutdown(); cls.tmp.cleanup()

    def get(self, path):
        with urlopen(self.base + path, timeout=8) as r:
            return r.status, dict(r.headers), r.read()

    def post(self, path, obj, headers=None):
        req = Request(self.base + path, data=json.dumps(obj).encode(), headers={"Content-Type": "application/json", **(headers or {})}, method="POST")
        try:
            with urlopen(req, timeout=8) as r:
                return r.status, json.loads(r.read())
        except HTTPError as e:
            return e.code, json.loads(e.read())

    def state(self):
        return json.loads(self.get("/api/state")[2])

    def test_01_state_contract_is_local_only_and_never_returns_access_codes(self):
        status, headers, body = self.get("/api/state")
        self.assertEqual(status, 200)
        self.assertIn("no-store", headers.get("Cache-Control", ""))
        self.assertIn("application/json", headers.get("Content-Type", ""))
        text = body.decode("utf-8")
        self.assertNotIn("access_code", text)
        self.assertNotIn("DEMO-ONLY", text)
        data = json.loads(text)
        self.assertEqual(data["app"]["version"], "3.18.0")
        self.assertTrue(data["app"]["lan_only"]); self.assertFalse(data["app"]["cloud"])
        self.assertEqual(data["app"]["features"], {"camera": True, "control": True})
        self.assertEqual(len(data["printers"]), 2)
        p = data["printers"][0]
        self.assertEqual(p["model"], "H3C")
        self.assertEqual(p["status"]["state"], "RUNNING")
        self.assertEqual(p["status"]["chamber"], {"now": 35.0, "target": 0.0})
        self.assertEqual(p["status"]["cameras"]["current_key"], "birdseye")
        self.assertEqual([(c["id"], c["key"], c["label"]) for c in p["status"]["cameras"]["options"]], [(4, "chamber", "舱内摄像头"), (5, "birdseye", "俯视摄像头")])
        self.assertTrue(p["status"]["capabilities"]["liveview_switch"])
        self.assertEqual(len(p["status"]["fans"]), 6)
        self.assertTrue(p["status"]["capabilities"]["thermal_unlocked"] is False)
        self.assertTrue(p["urls"]["hls"].startswith("/api/live/hls/"))
        self.assertEqual(p["status"]["ams"]["slot_count"], 9)

    def test_02_retired_raw_telemetry_endpoint_is_gone(self):
        # v3.5 cleanup: full raw JSON collection stays internal; the unused public dump endpoint was deleted.
        st = self.state(); serial = st["printers"][0]["serial"]
        self.assertNotIn("telemetry", st["printers"][0]["urls"])
        for endpoint in ("/api/telemetry?serial=" + serial, "/api/telemetry?serial=NOPE", "/api/telemetry"):
            with self.assertRaises(HTTPError) as ctx:
                self.get(endpoint)
            self.assertEqual(ctx.exception.code, 404); ctx.exception.close()
        # Raw passthrough is intentionally unavailable for synthetic demo frames; browser falls back to MJPEG.
        with self.assertRaises(HTTPError) as ctx:
            self.get('/api/camera/original?serial=' + serial)
        self.assertEqual(ctx.exception.code, 409); ctx.exception.close()
        # Normalized state is still fully available to the live console.
        p = st["printers"][0]
        self.assertGreater(p["telemetry"]["fields"], 200)
        self.assertIn("progress", p["status"])
        self.assertTrue(st["app"]["lan_only"]); self.assertFalse(st["app"]["cloud"])

    def test_03_static_app_and_security_headers(self):
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        # v3.4: modern is the only console. It is served at both / and /modern.
        self.assertIn("Bambu Deck", html); self.assertIn("/app.js", html); self.assertIn("/app.css", html)
        self.assertNotIn("/panel.js", html); self.assertNotIn("/classic.js", html)
        self.assertNotIn('data-view="telemetry"', html); self.assertNotIn('id="view-telemetry"', html)
        self.assertNotIn("全量遥测", html)
        # v3.5: speed quick control and single chamber-light button live on the home job card.
        self.assertIn('id="homeSpeedControl"', html); self.assertEqual(html.count('id="homeLightBtn"'), 1)
        self.assertIn('id="cameraSwitch"', html); self.assertIn('aria-label="选择实况摄像头"', html)
        self.assertIn('id="cameraOriginal"', html); self.assertIn('id="btnCameraEngine"', html)
        self.assertIn('id="btnCameraPlay"', html); self.assertIn('id="cameraHud"', html)
        self.assertNotIn('id="bootSplash"', html)
        script = self.get("/app.js")[2].decode("utf-8")
        self.assertNotIn('hideBootSplash', script); self.assertIn('id="heroHudNozzle"', html); self.assertIn('id="btnCamSnap"', html)
        video_tag = html[html.index('<video id="cameraOriginal"'):html.index('></video>', html.index('<video id="cameraOriginal"'))]
        self.assertNotIn('autoplay', video_tag)  # user must explicitly press Play before the camera is pulled
        self.assertEqual(html.count('id="btnCameraPlay"'), 1); self.assertNotIn('id="cameraPlayHint"', html)
        css = self.get("/app.css")[2].decode("utf-8")
        self.assertIn('.camera-play-btn .icon-pause { display: none; }', css)
        self.assertIn('.camera-play-btn.is-mini .icon-play { display: none;', css)  # exclusive icons on the one fixed toggle
        self.assertNotIn('.ico-play', css)
        # v3.9 memory: static grain PNG instead of full-screen SVG turbulence; no live blur filters over the video.
        self.assertNotIn('feTurbulence', css)
        self.assertIn('data:image/png;base64,', css)
        self.assertIn('.camera-stage .camera-switch, .camera-stage .camera-play-btn, .camera-stage .hud-chip { backdrop-filter: none !important;', css)
        self.assertIn('.camera-stage .hud-chip { background: rgba(9, 13, 15, .64); }', css)
        script = self.get("/app.js")[2].decode("utf-8")
        self.assertIn('if (!document.hidden) refreshState(true)', script)
        self.assertIn('renderCamera(p);', script)
        self.assertIn('if (S.view === \'overview\') renderOverview(p);', script)
        self.assertIn('r.queue.length > 18', script)
        self.assertIn('if (end - cur > 1.25)', script)
        self.assertIn('clearCameraPoster(); S.cameraPlayRequested = true', script)
        self.assertIn('.camera-stage:fullscreen .camera-bottom { padding: 34px 30px 26px 98px; }', css)
        self.assertIn('.camera-stage:fullscreen .camera-play-btn { left: 30px; bottom: 24px; width: 46px; height: 46px; }', css)
        for lvl in range(1, 5): self.assertIn('data-speed="' + str(lvl) + '"', html)
        # Control Center: old Print Job/Speed block removed; full AMS material management present.
        self.assertIn('id="mgmtSlots"', html); self.assertIn('id="mgmtZones"', html); self.assertIn('class="surface material-hub"', html)
        for removed in ('class="surface job-control"', 'id="ctrlPause"', 'id="ctrlResume"', 'id="ctrlStop"', 'id="speedSegmented"', 'id="ctrlJobState"'):
            self.assertNotIn(removed, html)
        # No cloud login controls. Masked inputs are only the LAN access code and optional stream-key URL.
        self.assertNotIn("cloudAccount", html); self.assertNotIn("cloudPassword", html); self.assertNotIn("verifyCode", html); self.assertNotIn("/api/cloud", html)
        import re
        self.assertEqual(re.findall(r'<input[^>]*type="password"[^>]*>', html).__len__(), 2)
        self.assertIn('id="fieldCode" type="password"', html); self.assertIn('id="pushUrlInput" type="password"', html)
        self.assertIn("script-src 'self'", headers.get("Content-Security-Policy", ""))
        self.assertNotIn("unsafe-eval", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        status, mh, mb = self.get("/modern")
        self.assertEqual(status, 200); self.assertEqual(mb.decode("utf-8"), html)
        self.assertIn("javascript", self.get("/app.js")[1].get("Content-Type", ""))
        self.assertIn("text/css", self.get("/app.css")[1].get("Content-Type", ""))
        # Retired UI assets/routes are actually gone, not merely hidden behind CSS.
        for removed in ("/classic", "/classic.html", "/classic.js", "/panel", "/panel.html", "/panel.js", "/panel.css"):
            with self.assertRaises(HTTPError) as ctx:
                self.get(removed)
            self.assertEqual(ctx.exception.code, 404); ctx.exception.close()
        self.assertIn("image/svg+xml", self.get("/favicon.svg")[1].get("Content-Type", ""))
        self.assertEqual(self.get("/api/health")[0], 200)
        for missing in ("/does-not-exist", "/../config.json", "/api/nope"):
            with self.assertRaises(HTTPError) as ctx:
                self.get(missing)
            self.assertEqual(ctx.exception.code, 404); ctx.exception.close()

    def test_04_docs_routes_are_available(self):
        for path, needle in (("/tutorial", "直播"), ("/api/docs", "API")):
            status, headers, body = self.get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("text/html", headers.get("Content-Type", ""))
            self.assertIn(needle, body.decode("utf-8"))

    def test_05_control_endpoint_csrf_allowlist_and_receipt(self):
        st = self.state(); idle = st["printers"][1]["serial"]; running = st["printers"][0]["serial"]
        code, data = self.post("/api/control", {"serial": idle, "action": "light", "on": True}, {"Origin": "http://evil.example"})
        self.assertEqual(code, 403); self.assertIn("跨站", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "gcode", "lines": "M104 S300"})
        self.assertEqual(code, 400); self.assertIn("停用", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "home"})
        self.assertEqual(code, 400); self.assertIn("停用", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "set_temp", "channel": "bed", "value": 61})
        self.assertEqual(code, 200); self.assertTrue(data["ok"]); self.assertEqual(data["receipt_status"], "acked"); self.assertIn("61", data["summary"])
        after = self.state()
        self.assertEqual(after["printers"][1]["status"]["bed"]["target"], 61.0)
        self.assertEqual(after["printers"][1]["receipts"][-1]["state"], "acked")
        code, data = self.post("/api/control", {"serial": idle, "action": "set_temp", "channel": "chamber", "value": 33})
        self.assertEqual(code, 400); self.assertIn("40", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "fan", "fan": "part", "speed": 50})
        self.assertEqual(code, 400); self.assertIn("不支持", data["error"])
        code, data = self.post("/api/control", {"serial": running, "action": "set_temp", "channel": "nozzle", "value": 220})
        self.assertEqual(code, 400); self.assertIn("锁定", data["error"])
        code, data = self.post("/api/control", {"serial": running, "action": "fan", "fan": "chamber", "speed": 60})
        self.assertEqual(code, 400); self.assertIn("锁定", data["error"])
        code, data = self.post("/api/control", {"serial": running, "action": "fan", "fan": "chamber", "speed": 55}, {"Origin": self.base})
        self.assertEqual(code, 400)
        self.assertEqual(self.state()["printers"][0]["status"]["fans"]["chamber"]["percent"], 30)
        # AMS 3H feed / retract: native rack protocol and interlocks through HTTP.
        code, data = self.post("/api/control", {"serial": running, "action": "ams_load", "slot": 0})
        self.assertEqual(code, 400); self.assertIn("禁止进料", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "ams_load", "slot": 8})
        self.assertEqual(code, 400); self.assertIn("没有耗材", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "ams_unload", "slot": 0})
        self.assertEqual(code, 400); self.assertIn("当前供料", data["error"])
        code, data = self.post("/api/control", {"serial": idle, "action": "ams_unload", "slot": 3})
        self.assertEqual(code, 200); self.assertEqual(data["action"], "ams_unload"); self.assertEqual(data["receipt_status"], "acked")
        self.assertIsNone(self.state()["printers"][1]["status"]["ams"]["active"])
        code, data = self.post("/api/control", {"serial": idle, "action": "ams_load", "slot": 1})
        self.assertEqual(code, 200); self.assertEqual(data["action"], "ams_load"); self.assertEqual(data["receipt_status"], "acked")
        self.assertEqual(self.state()["printers"][1]["status"]["ams"]["active"], {"unit": 32, "slot": 1})
        self.assertEqual(self.state()["printers"][1]["receipts"][-1]["state"], "acked")

    def test_06_feature_switches_enforce_read_only_mode(self):
        code, data = self.post("/api/features", {"control": False})
        self.assertEqual(code, 200); self.assertFalse(data["features"]["control"]); self.assertTrue(data["features"]["camera"])
        st = self.state(); self.assertFalse(st["app"]["features"]["control"])
        code, data = self.post("/api/control", {"serial": st["printers"][1]["serial"], "action": "light", "on": True})
        self.assertEqual(code, 403); self.assertIn("停用", data["error"])
        code, data = self.post("/api/control", {"serial": st["printers"][1]["serial"], "action": "ams_load", "slot": 0})
        self.assertEqual(code, 403); self.assertIn("停用", data["error"])
        code, data = self.post("/api/features", {"control": True}); self.assertEqual(code, 200); self.assertTrue(data["features"]["control"])
        code, data = self.post("/api/features", {"camera": False})
        self.assertTrue(data["features"]["camera"] is False and data["features"]["control"] is True)
        code, data = self.post("/api/live/start", {"serial": self.state()["printers"][0]["serial"]})
        self.assertEqual(code, 409)
        with self.assertRaises(HTTPError) as ctx:
            self.get("/api/camera/stream?serial=" + self.state()["printers"][0]["serial"])
        self.assertEqual(ctx.exception.code, 409); ctx.exception.close()
        code, data = self.post("/api/features", {"camera": True}); self.assertTrue(data["features"]["camera"])
        serial = self.state()["printers"][0]["serial"]
        code, data = self.post("/api/live/push", {"serial": serial, "url": "file:///etc/passwd"})
        self.assertEqual(code, 400); self.assertIn("RTMP", data["error"])

    @unittest.skipUnless(os.environ.get("BAMBU_RUN_MEDIA_TESTS") == "1", "set BAMBU_RUN_MEDIA_TESTS=1 to exercise HLS over HTTP")
    def test_07_on_demand_hls_http_playlist_and_segments(self):
        serial = "DEMO00000000001"
        code, data = self.post("/api/live/start", {"serial": serial}); self.assertEqual(code, 200)
        deadline = time.time() + 20; live = {}
        while time.time() < deadline:
            live = self.state()["printers"][0]["live"]
            if live["state"] in ("live", "error"): break
            time.sleep(0.3)
        self.assertEqual(live["state"], "live", live.get("message"))
        status, headers, playlist = self.get("/api/live/hls/%s/index.m3u8" % serial)
        self.assertEqual(status, 200); self.assertIn("mpegurl", headers["Content-Type"])
        text = playlist.decode(); self.assertIn("#EXTM3U", text); self.assertIn("seg_", text)
        segname = next(line.strip() for line in text.splitlines() if line.strip().endswith(".ts"))
        sstatus, sheaders, seg = self.get("/api/live/hls/%s/%s" % (serial, segname))
        self.assertEqual(sstatus, 200); self.assertEqual(sheaders["Content-Type"], "video/mp2t"); self.assertGreater(len(seg), 10000)
        code, data = self.post("/api/live/stop", {"serial": serial}); self.assertEqual(code, 200); self.assertEqual(data["live"]["state"], "idle")
        with self.assertRaises(HTTPError) as ctx:
            self.get("/api/live/hls/%s/..%%2fconfig.json" % serial)
        self.assertIn(ctx.exception.code, (404, 503)); ctx.exception.close()


class ConfigAndOnboardingTests(unittest.TestCase):
    def test_legacy_cloud_config_is_migrated_to_v3_and_token_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); path = root / "config.json"
            legacy = {"version": 2, "modules": {"status": True, "camera": True, "files": True, "ams": True, "control": True, "print": True, "cloud": True},
                      "cloud": {"account": "13800000000", "token": "SECRET-CLOUD-TOKEN-MUST-DISAPPEAR", "uid": "123", "region": "cn", "devices": [],
                                "lan": {"TESTSN00000001": {"ip": "127.0.0.1", "access_code": "abcd1234", "name": "Legacy LAN", "model": "H3C"}}}}
            path.write_text(json.dumps(legacy), encoding="utf-8")
            app = App(path, demo=False, base_dir=ROOT, live_dir=root / "live")
            try:
                saved = path.read_text(encoding="utf-8"); parsed = json.loads(saved)
                self.assertEqual(parsed["version"], 3)
                self.assertNotIn("cloud", parsed); self.assertNotIn("SECRET-CLOUD-TOKEN", saved); self.assertNotIn("13800000000", saved)
                self.assertEqual(parsed["features"], {"camera": True, "control": True})
                self.assertEqual(len(parsed["printers"]), 1)
                self.assertEqual(parsed["printers"][0]["serial"], "TESTSN00000001")
                # Credentials stay in the private config file, never in public state.
                public = json.dumps(app.state(), ensure_ascii=False)
                self.assertNotIn("abcd1234", public); self.assertNotIn("access_code", public)
                self.assertEqual(app.state()["app"]["cloud"], False)
            finally:
                app.shutdown()

    def test_real_onboarding_validation_and_no_demo_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); app = App(root / "missing.json", demo=False, base_dir=ROOT, live_dir=root / "live")
            try:
                for bad in ({"ip": "999.1.1.1", "serial": "TESTSN00000001", "access_code": "abcd1234"},
                            {"ip": "192.168.31.50", "serial": "bad!", "access_code": "abcd1234"},
                            {"ip": "192.168.31.50", "serial": "TESTSN00000001", "access_code": "x"},
                            {"ip": "192.168.31.50", "serial": "TESTSN00000001", "access_code": "has space"}):
                    with self.assertRaises(ValueError): app.add_printer(bad)
                self.assertEqual(app.public_printers(), [])
                self.assertFalse((root / "missing.json").exists())
            finally:
                app.shutdown()
        demo = App(Path(tempfile.gettempdir()) / "unused-bambu-deck-test.json", demo=True, base_dir=ROOT)
        try:
            self.assertEqual(len(demo.state()["printers"]), 2)
            with self.assertRaises(ValueError): demo.add_printer({"ip": "127.0.0.1", "serial": "TESTSN00000001", "access_code": "abcd1234"})
        finally:
            demo.shutdown()


if __name__ == "__main__":
    unittest.main()
