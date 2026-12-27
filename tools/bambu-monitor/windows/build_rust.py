#!/usr/bin/env python3
"""Build the Rust native-UI single-file executables (configured + clean) for v3.16.0+.

Produces two standalone Windows GUI executables (~3–4 MB):
- configured (embeds local config.json at build time)
- clean (no credentials; user adds printers in the native window)

Neither binary bundles Chromium, Edge or FFmpeg. H.264 decoding uses Cisco's open-source
OpenH264 library (downloaded from Cisco at runtime on first Play, verified by SHA-256).
"""
from __future__ import annotations
import hashlib, os, re, shutil, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUST = ROOT / "rust"
ANSYS_MINGW = Path(r"C:\Program Files\ANSYS Inc\v251\AnsysEM\common\MinGW\bin")


def cargo_exe() -> str:
    found = shutil.which("cargo")
    if found:
        return found
    default = Path.home() / ".cargo" / "bin" / "cargo.exe"
    if default.is_file():
        return str(default)
    raise SystemExit("cargo not found; install Rust from https://rustup.rs")


def version() -> str:
    text = (RUST / "Cargo.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "0.0.0"


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def main() -> int:
    ver = version()
    arch = ROOT.parents[1] / "归档" / f"BambuMonitor-v{ver}"
    arch.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PATH"] = str(Path.home() / ".cargo" / "bin") + os.pathsep + str(ANSYS_MINGW) + os.pathsep + env.get("PATH", "")
    stage = RUST / "web"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    for f in (ROOT / "web").iterdir():
        if f.is_file() and f.suffix.lower() in (".html", ".css", ".js", ".svg", ".webmanifest", ".json"):
            shutil.copy2(f, stage / f.name)
    shutil.copy2(ROOT / "windows" / "bambu.ico", RUST / "bambu.ico")

    cargo = cargo_exe()
    for configured, name in (
        (True, f"BambuMonitor-v{ver}-Windows-秒开-Edge界面-本机已配置.exe"),
        (False, f"BambuMonitor-v{ver}-Windows-秒开-Edge界面-无凭据.exe"),
    ):
        cmd = [cargo, "build", "--release"]
        if configured:
            cmd += ["--features", "configured"]
        subprocess.run(cmd, cwd=str(RUST), env=env, check=True)
        out = arch / name
        shutil.copy2(RUST / "target" / "release" / "bambu_monitor_rust.exe", out)
        print("EXE", name, out.stat().st_size, sha256(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
