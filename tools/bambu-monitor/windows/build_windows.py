#!/usr/bin/env python3
"""Build the portable Windows BambuMonitor.exe on a Windows x64 machine.

Usage (with PyInstaller installed in the active Python):
    python windows/build_windows.py

Output: windows/dist/BambuMonitor.exe
The executable is windowless (no console): it runs in the Windows notification area (tray)
and bundles the Python runtime and the read-only web/ assets. Config and logs
are written next to the exe. FFmpeg is not bundled: the app auto-detects Bambu Studio's
cameratools/ffmpeg.exe, PATH, or an ffmpeg.exe placed in bin/ next to the exe.
"""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WIN = Path(__file__).resolve().parent
DIST = WIN / "dist"
WORK = WIN / "build"


def version_tuple(text: str) -> tuple[int, int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", text)[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2], 0)


def write_version_file(version: str, path: Path) -> None:
    t = version_tuple(version)
    vt = "(" + ", ".join(str(x) for x in t) + ")"
    text = f'''# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={vt}, prodvers={vt}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'Bambu Deck - Local 3D Printer Monitor'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'BambuMonitor'),
      StringStruct('ProductName', 'Bambu Deck'),
      StringStruct('ProductVersion', '{version}'),
      StringStruct('OriginalFilename', 'BambuMonitor.exe')
    ])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
'''
    path.write_text(text, encoding="utf-8")


def main() -> int:
    init = (ROOT / "bambu_deck" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)', init)
    if not m:
        raise SystemExit("cannot read bambu_deck.__version__")
    version = m.group(1)
    if not (ROOT / "web" / "index.html").is_file():
        raise SystemExit("missing web/index.html")
    DIST.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    version_file = WORK / "version_info.txt"
    write_version_file(version, version_file)
    # Keep screenshots (documentation assets, several MB) out of the executable payload.
    stage = WORK / "web-pack"
    if stage.exists():
        shutil.rmtree(stage)
    shutil.copytree(ROOT / "web", stage, ignore=shutil.ignore_patterns("screenshots"))
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
        "--name", "BambuMonitor",
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK),
        "--paths", str(ROOT),
        "--add-data", str(stage) + ";web",
        "--icon", str(WIN / "bambu.ico"),
        "--add-data", str(WIN / "bambu.ico") + ";.",
        "--version-file", str(version_file),
        "--hidden-import", "bambu_deck.server",
        "--collect-submodules", "pystray",
        "--exclude-module", "tkinter", "--exclude-module", "unittest", "--exclude-module", "pydoc",
        "--exclude-module", "numpy", "--exclude-module", "setuptools",
        "--windowed",
        str(ROOT / "bambu_monitor.py"),
    ]
    print("Building BambuMonitor", version, "->", DIST)
    subprocess.run(cmd, check=True, cwd=str(ROOT))
    exe = DIST / "BambuMonitor.exe"
    if not exe.is_file():
        raise SystemExit("PyInstaller did not produce " + str(exe))
    print("EXE:", exe, exe.stat().st_size, "bytes")
    print("SHA256:", hashlib.sha256(exe.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
