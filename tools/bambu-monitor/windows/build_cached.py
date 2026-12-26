#!/usr/bin/env python3
"""Build the v3.14+ cached single-file exe: tiny C# launcher + onedir runtime payload."""
from __future__ import annotations
import subprocess, sys
from pathlib import Path
WIN = Path(__file__).resolve().parent
ROOT = WIN.parent
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")

def main() -> int:
    if not CSC.is_file():
        raise SystemExit("missing .NET csc.exe: " + str(CSC))
    src = WIN / "launcher" / "launcher.cs"
    out = WIN / "launcher" / "BambuMonitor.exe"
    subprocess.run([str(CSC), "/nologo", "/target:winexe", "/optimize+", "/out:" + str(out),
                    "/reference:System.IO.Compression.dll", "/reference:System.Core.dll", str(src)], check=True)
    subprocess.run([sys.executable, str(WIN / "build_cache_app.py")], check=True)
    make = WIN / "make_single_exe.py"
    subprocess.run([sys.executable, str(make), "--cached", "--config", str(ROOT / "config.json"),
                    "--output", str(WIN / "out" / "BambuMonitor-cached-configured.exe")], check=True)
    subprocess.run([sys.executable, str(make), "--cached",
                    "--output", str(WIN / "out" / "BambuMonitor-cached-clean.exe")], check=True)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
