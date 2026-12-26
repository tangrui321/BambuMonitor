import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from bambu_deck import util, server


class MemoryRegressionTests(unittest.TestCase):
    def test_encoder_probe_is_cached_until_ffmpeg_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "ffmpeg.exe"
            exe.write_bytes(b"v1")
            util._FFMPEG_ENCODER_CACHE.clear()
            try:
                with patch.object(util.subprocess, "run", return_value=SimpleNamespace(stdout=" V..... libx264 x264 ")) as run:
                    self.assertTrue(util.ffmpeg_has_encoder(str(exe), "libx264"))
                    self.assertTrue(util.ffmpeg_has_encoder(str(exe), "libx264"))
                    # /api/state polls repeatedly: one ffmpeg launch, not one per request.
                    self.assertEqual(run.call_count, 1)
                    exe.write_bytes(b"v2")
                    os.utime(exe, ns=(1_800_000_000_000_000_000, 1_800_000_000_000_000_000))
                    self.assertTrue(util.ffmpeg_has_encoder(str(exe), "libx264"))
                    self.assertEqual(run.call_count, 2)
            finally:
                util._FFMPEG_ENCODER_CACHE.clear()

    def test_missing_encoder_probe_is_cached_and_missing_file_is_safe(self):
        util._FFMPEG_ENCODER_CACHE.clear()
        try:
            with patch.object(util.subprocess, "run", return_value=SimpleNamespace(stdout=" V..... h264 ")) as run:
                self.assertFalse(util.ffmpeg_has_encoder("/not/a/real/ffmpeg", "libx264"))
                self.assertFalse(util.ffmpeg_has_encoder("/not/a/real/ffmpeg", "libx264"))
                self.assertEqual(run.call_count, 1)
        finally:
            util._FFMPEG_ENCODER_CACHE.clear()


class BundledRuntimeDiscoveryTests(unittest.TestCase):
    def test_bundled_chrome_is_preferred_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chrome = root / "browser" / "chrome.exe"
            chrome.parent.mkdir()
            chrome.write_bytes(b"fake chrome")
            with patch.object(server, "DEFAULT_BASE_DIR", root), patch.object(server.sys, "frozen", False, create=True):
                self.assertEqual(server._bundled_browser(), chrome)

    def test_frozen_find_ffmpeg_prefers_runtime_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "BambuMonitor.exe"; exe.write_bytes(b"")
            rt = root / "runtime" / "ffmpeg.exe"; rt.parent.mkdir(); rt.write_bytes(b"runtime ffmpeg")
            env = dict(os.environ); env.pop("BAMBU_FFMPEG", None)
            with patch.dict(os.environ, env, clear=True), patch.object(util.sys, "frozen", True, create=True), \
                 patch.object(util.sys, "executable", str(exe)), patch.dict(util._FFMPEG_CACHE, {"path": None, "at": 0.0, "explicit": None}, clear=True):
                self.assertEqual(util.find_ffmpeg(root), str(rt))


class SingleBundleFooterTests(unittest.TestCase):
    def test_single_exe_footer_is_detected_and_other_exes_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "plain.exe"; exe.write_bytes(b"x" * 2000)
            self.assertIsNone(server._read_bundle_footer(exe))
            payload = b"P" * 512
            digest = __import__("hashlib").sha256(payload).digest()
            with exe.open("wb") as f:
                f.write(b"x" * 2000); offset = f.tell(); f.write(payload)
                f.write(server._BUNDLE_FOOTER.pack(server._BUNDLE_MAGIC, offset, len(payload), digest))
            got = server._read_bundle_footer(exe)
            self.assertIsNotNone(got)
            self.assertEqual(got[0], offset); self.assertEqual(got[1], len(payload)); self.assertEqual(got[2], digest)

    def test_bundle_browser_env_directory_is_used_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            chrome = root / "browser" / "chrome.exe"; chrome.parent.mkdir(); chrome.write_bytes(b"x")
            with patch.dict(os.environ, {"BAMBU_BUNDLE_DIR": str(root)}, clear=False), patch.object(server, "DEFAULT_BASE_DIR", root / "none"):
                self.assertEqual(server._bundled_browser(), chrome)


if __name__ == "__main__":
    unittest.main()
