import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from bambu_deck.media import CameraState, jpeg_size, mask_target, pop_jpeg, validate_push_url

ROOT = Path(__file__).resolve().parents[1]


class JpegAndCameraStateTests(unittest.TestCase):
    def test_demo_asset_is_valid_jpeg_and_size_is_parsed(self):
        data = (ROOT / "web" / "demo" / "live-00.jpg").read_bytes()
        self.assertEqual(data[:2], b"\xff\xd8")
        self.assertEqual(data[-2:], b"\xff\xd9")
        self.assertEqual(jpeg_size(data), (1280, 720))

    def test_pop_jpeg_handles_noise_prefix_and_multiple_frames(self):
        frame = (ROOT / "web" / "demo" / "live-01.jpg").read_bytes()
        buf = bytearray(b"boundary-noise\r\n" + frame + b"trailing" + frame)
        first = pop_jpeg(buf)
        self.assertEqual(first, frame)
        second = pop_jpeg(buf)
        self.assertEqual(second, frame)
        self.assertIsNone(pop_jpeg(buf))

    def test_camera_state_meta_and_viewer_count(self):
        cam = CameraState()
        self.assertEqual(cam.meta()["state"], "idle")
        frame = (ROOT / "web" / "demo" / "live-02.jpg").read_bytes()
        cam.add_viewer(); cam.add_viewer()
        cam.set_decoder("TEST")
        cam.set_frame(frame)
        self.assertEqual(cam.remove_viewer(), 1)
        meta = cam.meta()
        self.assertEqual(meta["state"], "streaming")
        self.assertEqual((meta["width"], meta["height"]), (1280, 720))
        self.assertEqual(meta["frames"], 1)
        self.assertEqual(meta["viewers"], 1)
        self.assertEqual(cam.snapshot()[1], frame)


class PushUrlTests(unittest.TestCase):
    def test_accepts_supported_ingest_schemes(self):
        for url in ("rtmp://127.0.0.1/live/abc123", "rtmps://live.example.com:443/app/key", "srt://192.168.31.5:9000?mode=caller&streamid=test"):
            self.assertEqual(validate_push_url("  " + url + " "), url)

    def test_rejects_unsafe_or_unsupported_targets(self):
        for url in ("", "http://example.com/x", "file:///etc/passwd", "concat:a", "rtmp://", "-f lavfi", "rtmp://host/live/key\nX", "rtmp:///live/key"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    validate_push_url(url)

    def test_mask_hides_stream_key(self):
        masked = mask_target("rtmp://live.example.com/live/s3cr3t-stream-key")
        self.assertEqual(masked, "rtmp://live.example.com/live/••••••")
        self.assertNotIn("s3cr3t", masked)
        self.assertNotIn("stream-key", masked)


class RawPassthroughTests(unittest.TestCase):
    def test_original_output_uses_copy_only_fragmented_mp4_and_single_viewer(self):
        import io
        from unittest.mock import patch
        from bambu_deck.media import OriginalCameraOutput
        class FakeProc:
            def __init__(self, cmd, **kw):
                self.cmd = cmd; self.stdout = io.BytesIO(b"\x00\x00\x00\x08ftyp"); self.stderr = io.BytesIO(b""); self.returncode = None
            def poll(self): return self.returncode
            def terminate(self): self.returncode = 0
            def wait(self, timeout=None): return self.returncode
            def kill(self): self.returncode = -9
        class FakeRuntime:
            cfg = {"name": "Test H3C", "serial": "SN"}; base_dir = ROOT
            live = type("L", (), {"enabled": False})()
            def camera_kind(self): return "rtsp"
            def build_rtsp_url(self): return "rtsps://bblp:secret@example:322/streaming/live/1"
            def __init__(self): self.stopped = 0
            def _stop_mjpeg_camera(self): self.stopped += 1
        rt = FakeRuntime(); out = OriginalCameraOutput(rt); opened = []
        def make(cmd, **kw): p = FakeProc(cmd, **kw); opened.append(p); return p
        with patch("bambu_deck.media.find_ffmpeg", return_value="ffmpeg"), patch("bambu_deck.media.subprocess.Popen", side_effect=make):
            proc = out.start(); cmd = opened[0].cmd
            self.assertEqual(rt.stopped, 1)
            self.assertIn("-c:v", cmd); self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")
            self.assertNotIn("libx264", cmd); self.assertNotIn("-vf", cmd); self.assertNotIn("mjpeg", cmd); self.assertNotIn("scale", " ".join(cmd))
            self.assertEqual(cmd[cmd.index("-movflags") + 1], "+frag_keyframe+empty_moov+default_base_moof")
            self.assertEqual(cmd[cmd.index("-f") + 1], "mp4"); self.assertEqual(cmd[-1], "pipe:1")
            self.assertNotIn("secret", " ".join(cmd[4:cmd.index("-i")]))  # URL only appears as -i input, never in logs/argv tail checks here
            with self.assertRaises(RuntimeError): out.start()
            self.assertEqual(len(opened), 1)
            out.stop(proc); self.assertIsNone(out.proc); self.assertEqual(opened[0].returncode, 0)
            self.assertIsNotNone(out.start())  # slot released after viewer closes
            out.stop()


@unittest.skipUnless(os.environ.get("BAMBU_RUN_MEDIA_TESTS") == "1", "set BAMBU_RUN_MEDIA_TESTS=1 to exercise ffmpeg HLS")
class HlsIntegrationTests(unittest.TestCase):
    def test_demo_hls_encoder_reaches_live_and_builds_playlist(self):
        from bambu_deck.app import App
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = App(root / "unused.json", demo=True, base_dir=ROOT, live_dir=root / "live")
            try:
                rt = app.get("DEMO00000000001")
                self.assertTrue(app.state()["app"]["media"]["libx264"])
                meta = rt.live.start()
                self.assertIn(meta["state"], ("starting", "live"))
                deadline = time.time() + 18
                while time.time() < deadline and rt.live.state == "starting":
                    time.sleep(0.25)
                self.assertEqual(rt.live.state, "live", rt.live.message)
                playlist = rt.live.playlist.read_text(encoding="utf-8")
                self.assertIn("#EXTM3U", playlist)
                self.assertIn("seg_", playlist)
                self.assertGreater(rt.live.frames_written, 5)
                self.assertGreater((rt.live.out_dir / "seg_00000.ts").stat().st_size, 50000)
                # GET playlist auto-start path and content type are checked through the HTTP API in test_app.
                stopped = rt.live.stop()
                self.assertEqual(stopped["state"], "idle")
            finally:
                app.shutdown()


if __name__ == "__main__":
    unittest.main()
