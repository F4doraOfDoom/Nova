"""Wrap the original Freefall icon PNGs for Windows and cross-compile a GUI launcher."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from stage import BASE, ROOT, RT, SRC, TARGET


def icons():
    src = (ROOT / "app/Resources/AppIcon.icns").read_bytes()
    if src[:4] != b"icns":
        raise ValueError("unexpected upstream icon")
    pos = 8
    images = {}
    while pos < len(src):
        size = struct.unpack_from(">I", src, pos + 4)[0]
        if size < 8 or pos + size > len(src):
            raise ValueError("invalid icon size")
        chunk = src[pos + 8 : pos + size]
        pos += size
        if chunk.startswith(b"\x89PNG\r\n\x1a\n"):
            w, h = struct.unpack_from(">II", chunk, 16)
            if w == h and 0 < w <= 256:
                images[w] = chunk
    (RT / "Freefall.png").write_bytes(images[128])
    table = struct.pack("<HHH", 0, 1, len(images))
    pngs = b""
    for n, data in sorted(images.items()):
        table += struct.pack(
            "<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(data), 6 + 16 * len(images) + len(pngs)
        )
        pngs += data
    return table + pngs


def build():
    tmp = BASE / "build/launcher"
    tmp.mkdir(parents=True, exist_ok=True)
    for name in ("app.rc", "launcher.c", "app.manifest", "pad.c"):
        shutil.copyfile(SRC / "launcher" / name, tmp / name)
    (tmp / "app.ico").write_bytes(icons())
    compiler = os.environ.get("LLVM_RC") or shutil.which("llvm-rc")
    if not compiler and Path("/opt/homebrew/opt/llvm/bin/llvm-rc").exists():
        compiler = "/opt/homebrew/opt/llvm/bin/llvm-rc"
    if not compiler:
        raise RuntimeError("Set LLVM_RC to the path of llvm-rc on the build machine.")
    subprocess.run([compiler, "/no-preprocess", "/FO", "app.res", "app.rc"], check=True, cwd=tmp)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "ziglang",
            "cc",
            "-target",
            "x86_64-windows-gnu",
            "-Os",
            "-s",
            "-municode",
            "-Wl,--subsystem,windows",
            "launcher.c",
            "app.res",
            "-o",
            "Freefall.exe",
        ],
        check=True,
        cwd=tmp,
    )
    shutil.copyfile(tmp / "Freefall.exe", TARGET / "Freefall.exe")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "ziglang",
            "cc",
            "-target",
            "x86_64-windows-gnu",
            "-Os",
            "-s",
            "-municode",
            "-Wl,--subsystem,windows",
            "pad.c",
            "-lgdi32",
            "-o",
            "FreefallTestPad.exe",
        ],
        check=True,
        cwd=tmp,
    )
    shutil.copyfile(tmp / "FreefallTestPad.exe", RT / "FreefallTestPad.exe")


if __name__ == "__main__":
    build()
