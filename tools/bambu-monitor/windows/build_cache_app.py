#!/usr/bin/env python3
"""Build the cached onedir runtime app (BambuMonitorApp.exe + _internal) for the tiny native launcher."""
from __future__ import annotations
import shutil, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_windows import ROOT, WIN, version_tuple, write_version_file
DIST = WIN / "dist-cache"
WORK = WIN / "build-cache"

def main() -> int:
    init = (ROOT / "bambu_deck" / "__init__.py").read_text(encoding="utf-8")
    import re
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)', init)
    version = m.group(1) if m else "0.0.0"
    DIST.mkdir(parents=True, exist_ok=True); WORK.mkdir(parents=True, exist_ok=True)
    version_file = WORK / "version_info.txt"; write_version_file(version, version_file)
    stage = WORK / "web-pack"
    if stage.exists(): shutil.rmtree(stage)
    shutil.copytree(ROOT / "web", stage, ignore=shutil.ignore_patterns("screenshots"))
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir",
        "--name", "BambuMonitorApp", "--distpath", str(DIST), "--workpath", str(WORK),
        "--specpath", str(WORK), "--paths", str(ROOT),
        "--add-data", str(stage) + ";web", "--icon", str(WIN / "bambu.ico"),
        "--add-data", str(WIN / "bambu.ico") + ";.",
        "--version-file", str(version_file),
        "--hidden-import", "bambu_deck.server",
        "--exclude-module", "pystray", "--exclude-module", "PIL", "--exclude-module", "tkinter",
        "--exclude-module", "unittest", "--exclude-module", "pydoc",
        "--exclude-module", "numpy", "--exclude-module", "setuptools",
        "--windowed", str(ROOT / "bambu_monitor.py"),
    ]
    print("Building cached runtime app", version, "->", DIST)
    subprocess.run(cmd, check=True)
    app = DIST / "BambuMonitorApp" / "BambuMonitorApp.exe"
    print("APP", app, app.stat().st_size)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
