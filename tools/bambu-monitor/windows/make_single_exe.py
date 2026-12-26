#!/usr/bin/env python3
r"""Build a single-file Windows executable (BambuMonitor.exe with appended embedded payload).

The base exe is windows/dist/BambuMonitor.exe (PyInstaller onefile + windowless tray built by
build_windows.py). This script appends a ZIP payload to the exe together with a 64-byte
footer (magic, offset, length, sha256). At first start the app validates and unpacks only
browser/, runtime/ and optional config.json into %LOCALAPPDATA%\BambuDeckMonitor\runtime\
<digest>\; later starts reuse that cache. Existing users see only one .exe file.

Usage:
  # all dependencies (bundled Chromium + FFmpeg + optional config) -> ~272 MB exe
  python windows/make_single_exe.py --package-zip windows/out/BambuMonitor-v3.14.2-Windows-全依赖-本机已配置.zip --output windows/out/BambuMonitor-single-full.exe

  # slim variant: embedded FFmpeg only, uses the system Edge/Chrome for the window -> ~45 MB exe
  python windows/make_single_exe.py --slim --package-zip <full-zip-with-config> --output windows/out/BambuMonitor-single-slim.exe
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
import struct
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN = Path(__file__).resolve().parent
MAGIC = b"BAMBU_EMB1" + b"\x00" * 6
FOOTER = struct.Struct("<16sQQ32s")
PREFIX = "BambuMonitor-Windows/"
# Optional Chrome helpers that an --app window never needs (installer/updater/services/PWA launchers).
SKIP_HELPERS = {"setup.exe", "elevated_tracing_service.exe", "elevation_service.exe", "chrome_pwa_launcher.exe", "notification_helper.exe", "chrome_proxy.exe"}
KEEP_LOCALES = {"zh-CN.pak", "zh-TW.pak", "en-US.pak", "en-GB.pak"}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--package-zip", type=Path, default=None)
    ap.add_argument("--exe", type=Path, default=None)
    ap.add_argument("--output", required=True, type=Path)
    ap.add_argument("--slim", action="store_true", help="embed only runtime/ffmpeg.exe (+config), not Chromium")
    ap.add_argument("--keep-all-browser-files", action="store_true", help="do not trim optional helper exes/locales")
    ap.add_argument("--lean", action="store_true", help="tiny edition: no bundled browser/FFmpeg; source browser and decoder from Windows")
    ap.add_argument("--cached", action="store_true", help="tiny 8KB native launcher + cached onedir runtime (fastest startup, no repeated self-extraction)")
    ap.add_argument("--config", type=Path, default=None)
    args = ap.parse_args()
    if args.exe is None:
        args.exe = WIN / "launcher" / "BambuMonitor.exe" if args.cached else WIN / "dist" / "BambuMonitor.exe"
    if not args.exe.is_file():
        raise SystemExit("base exe missing: " + str(args.exe))
    if args.cached:
        if args.exe is None: args.exe = WIN / "launcher" / "BambuMonitor.exe"
        app_dir = WIN / "dist-cache" / "BambuMonitorApp"
        if not app_dir.is_dir(): raise SystemExit("cached runtime missing: " + str(app_dir))
    else:
        if args.exe is None: args.exe = WIN / "dist" / "BambuMonitor.exe"
    if not args.lean and not args.cached and (args.package_zip is None or not args.package_zip.is_file()):
        raise SystemExit("package zip missing: " + str(args.package_zip))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="bambu-single-") as tmp:
        payload = Path(tmp) / "payload.zip"
        n_entries = 0
        bytes_plain = 0
        if args.cached:
            app_dir = WIN / "dist-cache" / "BambuMonitorApp"
            with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as dst:
                dst.writestr("lean.flag", "bambu-deck-cached-v1\n")
                if args.config is not None:
                    if not args.config.is_file(): raise SystemExit("missing config: " + str(args.config))
                    dst.write(args.config, "config.json")
                for f in sorted(app_dir.rglob("*")):
                    if f.is_file():
                        dst.write(f, f.relative_to(app_dir).as_posix())
                        n_entries += 1
                        bytes_plain += f.stat().st_size
        elif args.lean:
            with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as dst:
                dst.writestr("lean.flag", "bambu-deck-lean-v1\n")
                if args.config is not None:
                    if not args.config.is_file():
                        raise SystemExit("missing config: " + str(args.config))
                    dst.write(args.config, "config.json")
            with zipfile.ZipFile(payload) as z:
                n_entries = len(z.infolist())
                bytes_plain = sum(i.file_size for i in z.infolist())
        else:
            with zipfile.ZipFile(args.package_zip) as src, zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as dst:
                names = set(src.namelist())
                required = [PREFIX + "runtime/ffmpeg.exe"]
                if not args.slim:
                    required.append(PREFIX + "browser/chrome.exe")
                for req in required:
                    if req not in names:
                        raise SystemExit("package zip missing " + req)
                for info in src.infolist():
                    if info.is_dir() or not info.filename.startswith(PREFIX):
                        continue
                    rel = info.filename[len(PREFIX):]
                    if rel == "config.json" or rel.startswith("runtime/") or (not args.slim and rel.startswith("browser/")):
                        if rel.startswith("browser/") and not args.keep_all_browser_files:
                            sub = rel[len("browser/"):]
                            if "/" not in sub and sub.lower() in SKIP_HELPERS:
                                continue
                            if sub.startswith("locales/") and sub.split("/")[-1] not in KEEP_LOCALES:
                                continue
                        with src.open(info) as s, dst.open(rel, "w") as d:
                            shutil.copyfileobj(s, d, 1024 * 1024)
                        n_entries += 1
                        bytes_plain += info.file_size
        payload_hash = hashlib.sha256()
        payload_len = payload.stat().st_size
        out = args.output
        if out.exists():
            out.unlink()
        shutil.copyfile(args.exe, out)
        offset = out.stat().st_size
        with payload.open("rb") as s, out.open("ab") as d:
            for block in iter(lambda: s.read(1024 * 1024), b""):
                payload_hash.update(block)
                d.write(block)
            d.write(FOOTER.pack(MAGIC, offset, payload_len, payload_hash.digest()))
        print("entries", n_entries, "plain_MB", round(bytes_plain / 1048576, 1), "payload_MB", round(payload_len / 1048576, 1))
        print("SINGLE EXE", out.resolve(), out.stat().st_size)
        print("SHA256", sha256(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
