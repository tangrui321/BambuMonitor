#!/usr/bin/env python3
"""Assemble the fully self-contained Windows zip.

Prerequisites (Windows x64):
  * windows/dist/BambuMonitor.exe built by windows/build_windows.py
  * A Chrome for Testing win64 zip (chrome-win64.zip), e.g. from
    https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions-with-downloads.json
  * A standalone ffmpeg.exe with libx264 (e.g. gyan.dev essentials build, which is what
    Bambu Studio ships under %APPDATA%\\BambuStudio\\cameratools).

Usage:
  python windows/package_windows.py --browser-zip path\\chrome-win64.zip --ffmpeg path\\ffmpeg.exe --config config.json

Output:
  windows/out/BambuMonitor-v<ver>-Windows-全依赖-本机已配置.zip (with --config)
  windows/out/BambuMonitor-v<ver>-Windows-全依赖-无凭据.zip (without --config)
Both contain everything needed to run: BambuMonitor.exe (windowless tray) + Chromium + FFmpeg.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN = Path(__file__).resolve().parent

NOTICES = """Bambu Deck third-party runtime notices
======================================

This package bundles independent executables so it needs no Python, Docker, Edge,
Bambu Studio or other installed application:

1. BambuMonitor.exe - Bambu Deck application (Python runtime bundled via PyInstaller).
   Local LAN only; no cloud account/token.
2. browser/ - Google Chrome for Testing 159.x (win64), downloaded unmodified from
   https://googlechromelabs.github.io/chrome-for-testing/
   Chrome is distributed under its own licence terms; see the licence files in browser/.
3. runtime/ffmpeg.exe - FFmpeg 5.1.1 essentials build by www.gyan.dev (GPLv3 build with libx264).
   Source/licence: https://ffmpeg.org/ , https://www.gyan.dev/ffmpeg/builds/
   This file is used only locally for reading the printer RTSPS stream and HLS encoding.

Config/log files are written next to BambuMonitor.exe. The optional config.json contains
private LAN printer credentials - do not share the configured package.
"""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def version() -> str:
    text = (ROOT / "bambu_deck" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)', text)
    if not m:
        raise SystemExit("cannot read version")
    return m.group(1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser-zip", required=True, type=Path)
    parser.add_argument("--ffmpeg", required=True, type=Path)
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--exe", type=Path, default=WIN / "dist" / "BambuMonitor.exe")
    parser.add_argument("--out-dir", type=Path, default=WIN / "out")
    args = parser.parse_args()
    exe = args.exe.resolve()
    if not exe.is_file():
        raise SystemExit("missing exe: " + str(exe))
    if not args.browser_zip.is_file():
        raise SystemExit("missing browser zip: " + str(args.browser_zip))
    if not args.ffmpeg.is_file():
        raise SystemExit("missing ffmpeg: " + str(args.ffmpeg))
    ver = version()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stage_root = args.out_dir / "stage"
    if stage_root.exists():
        shutil.rmtree(stage_root)
    pkg = stage_root / "BambuMonitor-Windows"
    pkg.mkdir(parents=True)

    # Application files
    shutil.copy2(exe, pkg / "BambuMonitor.exe")
    shutil.copy2(ROOT / "README-WINDOWS.md", pkg / "README-WINDOWS.md")
    shutil.copy2(ROOT / "config.example.json", pkg / "config.example.json")
    if args.config is not None:
        if not args.config.is_file():
            raise SystemExit("missing config: " + str(args.config))
        shutil.copy2(args.config, pkg / "config.json")
    (pkg / "THIRD-PARTY-NOTICES.txt").write_text(NOTICES, encoding="utf-8")

    # Embedded FFmpeg (do not use any installed ffmpeg at runtime)
    runtime = pkg / "runtime"
    runtime.mkdir()
    shutil.copy2(args.ffmpeg, runtime / "ffmpeg.exe")

    # Extract Chrome for Testing zip, accepting either chrome-win64/ or chrome/ as top folder
    browser = pkg / "browser"
    browser.mkdir()
    with zipfile.ZipFile(args.browser_zip) as z:
        names = z.namelist()
        tops = {n.split("/", 1)[0] for n in names if "/" in n}
        if len(tops) != 1:
            raise SystemExit("unexpected chrome zip layout: " + str(sorted(tops)[:5]))
        top = next(iter(tops))
        for info in z.infolist():
            if info.is_dir() or not info.filename.startswith(top + "/"):
                continue
            rel = info.filename[len(top) + 1:]
            if not rel or rel.startswith("/") or ".." in rel.split("/"):
                continue
            target = browser / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
    if not (browser / "chrome.exe").is_file():
        raise SystemExit("chrome.exe not found after extracting zip")

    label = "本机已配置" if args.config is not None else "无凭据"
    out_zip = args.out_dir / f"BambuMonitor-v{ver}-Windows-全依赖-{label}.zip"
    if out_zip.exists():
        out_zip.unlink()
    print("Packing", out_zip, "…", flush=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for path in sorted(pkg.rglob("*")):
            if path.is_file():
                z.write(path, "BambuMonitor-Windows/" + path.relative_to(pkg).as_posix())
    print("ZIP", out_zip, out_zip.stat().st_size, sha256(out_zip))
    print("files:", sum(1 for _ in (pkg).rglob("*") if _.is_file()))
    print("exe sha256:", sha256(exe))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
