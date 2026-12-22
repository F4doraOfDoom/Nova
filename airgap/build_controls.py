"""Build the private-app UI Automation variant from an isolated copy of the locked Rust client."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from stage import BASE, ROOT, RT, SRC

TARGET_TRIPLE = "x86_64-pc-windows-gnu"


def prepare():
    clients = BASE / "build/controls/clients"
    if clients.exists():
        shutil.rmtree(clients)
    shutil.copytree(ROOT / "clients", clients, ignore=shutil.ignore_patterns("target", ".git", "__pycache__"))
    path = clients / "windows/src/win/capture.rs"
    old = path.read_text(encoding="utf-8")
    a = old.index("#[derive(Clone, Copy, PartialEq, Eq)]\nstruct Monitor")
    b = old.index("pub struct WinCapture", a)
    c = old.index("    fn displays(&self)", b)
    d = old.index("    fn grab(&mut self", c)
    text = (SRC / "launcher/controls.rs").read_text(encoding="utf-8")
    text = text.replace("// INSERT ORIGINAL MONITOR ENUMERATION", old[a:b].rstrip())
    text = text.replace("    // INSERT ORIGINAL DISPLAY AND WINDOW GEOMETRY", old[c:d].rstrip())
    if any(s in text for s in ("D3D11", "GraphicsCapture", "BitBlt", "PrintWindow", "INSERT ORIGINAL")):
        raise ValueError("unexpected controls-only implementation")
    path.write_text(text, encoding="utf-8")
    mod = clients / "windows/src/win/mod.rs"
    original = mod.read_text(encoding="utf-8")
    anchor = "ax: Box::new(ax::WinAx::new(background)?),"
    if original.count(anchor) != 1:
        raise ValueError("review the Windows backend before updating")
    mod.write_text(
        original.replace(
            anchor,
            """ax: if std::env::var_os("FREEFALL_DIRECT_INPUT_ONLY").is_some() {
            Box::new(capture::Direct)
        } else {
            Box::new(ax::WinAx::new(background)?)
        },""",
        ),
        encoding="utf-8",
    )
    lib = clients / "windows/src/lib.rs"
    lib.write_text(
        lib.read_text(encoding="utf-8").replace(
            "Windows draws a yellow border around what is shared.", "No screenshots are taken."
        ),
        encoding="utf-8",
    )
    return clients


def build():
    clients = prepare()
    target = BASE / "build/rust"
    env = os.environ.copy()
    env["CARGO_TARGET_DIR"] = str(target)
    flags = []
    for prefix, replacement in [
        (Path.home(), "/home"),
        (BASE, "/build"),
        (clients, "/freefall/clients"),
        (os.environ.get("CARGO_HOME", Path.home() / ".cargo"), "/cargo"),
        (os.environ.get("RUSTUP_HOME", Path.home() / ".rustup"), "/rustup"),
    ]:
        flags.append(f"--remap-path-prefix={Path(prefix).resolve()}={replacement}")
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    subprocess.run(
        [
            "cargo",
            "build",
            "--locked",
            "--offline",
            "--release",
            "--target",
            TARGET_TRIPLE,
            "-p",
            "freefall-windows",
            "--bin",
            "freefall-windows",
        ],
        cwd=clients,
        env=env,
        check=True,
    )
    shutil.copyfile(target / TARGET_TRIPLE / "release/freefall-windows.exe", RT / "FreefallControls.exe")


if __name__ == "__main__":
    build()
