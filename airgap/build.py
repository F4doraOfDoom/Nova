"""Offline release assembly. Read the connected fetch step in README.md first."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pefile

import build_controls
import build_launcher
import build_models
import inventory
from inputs import ARTIFACTS, MSI, MSI_MEMBER, MSI_SHA, PYSIDE, QT, artifacts
from offline import VERSION
from stage import (
    BASE,
    CACHE,
    EXE_SHA,
    ROOT,
    RT,
    SRC,
    TARGET,
    digest,
    stage_code,
    stage_packages,
    verified,
    write,
)

OUT = BASE / "out"
MANIFEST = TARGET / "Info/files.sha256"
WINDOWS = set(
    """advapi32 authz bcrypt bcryptprimitives combase comdlg32 crypt32 d3d11 d3d12 d3d9
    dbghelp dwmapi dwrite dxgi gdi32 icuuc imm32 iphlpapi kernel32 mpr mscms msvcrt netapi32
    ntdll ole32 oleaut32 propsys psapi rpcrt4 setupapi shell32 shlwapi uiautomationcore
    user32 userenv uxtheme version winmm ws2_32 wtsapi32""".split()
)
FORBIDDEN = {
    "pip",
    "setuptools",
    "huggingface_hub",
    "requests",
    "openai",
    "boto3",
    "transformers",
    "__pycache__",
    ".git",
}


def verify_inputs():
    for rel, (_, h) in artifacts():
        verified(CACHE / rel, h)
    for item in json.loads((SRC / "win-lock.json").read_text(encoding="utf-8")):
        verified(CACHE / "wheels" / item["filename"], item["sha256"])
    if subprocess.check_output(["rustc", "--version"], text=True).split()[1] != "1.98.1":
        raise ValueError("Use the pinned Rust 1.98.1 toolchain.")
    if subprocess.check_output([sys.executable, "-m", "ziglang", "version"], text=True).strip() != "0.15.2":
        raise ValueError("Use ziglang 0.15.2.")
    seven = os.environ.get("SEVENZIP") or shutil.which("7zz") or shutil.which("7z")
    if not seven:
        raise RuntimeError("Set SEVENZIP to the 7-Zip command-line executable.")
    extracted = subprocess.check_output([seven, "e", "-so", str(verified(CACHE / MSI, MSI_SHA)), MSI_MEMBER])
    if hashlib.sha256(extracted).hexdigest() != EXE_SHA:
        raise ValueError("The Windows client has changed. Review the upstream MSI.")
    (CACHE / "freefall-windows.exe").write_bytes(extracted)
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/ci/check_msi.py"), "imports", str(CACHE / "freefall-windows.exe")],
        check=True,
    )


def files():
    return [p for p in sorted(TARGET.rglob("*")) if p.is_file() and p != MANIFEST]


def inspect_runtime():
    paths = files()
    names = set()
    for p in paths:
        rel = p.relative_to(TARGET)
        if (
            p.is_symlink()
            or p.name.startswith("._")
            or p.name == ".DS_Store"
            or len(str(rel)) > 109
            or FORBIDDEN.intersection(rel.parts)
            or p.suffix.lower() in {".key", ".pyc", ".pfx", ".dylib", ".log", ".pdb"}
        ):
            raise ValueError(f"Unexpected file {rel}")
        lower = rel.as_posix().lower()
        if lower in names:
            raise ValueError("Windows filename collision " + lower)
        names.add(lower)
    native = [p for p in paths if p.suffix.lower() in {".exe", ".pyd", ".dll"}]
    supplied = {p.name.lower() for p in native}
    for p in native:
        with pefile.PE(str(p), fast_load=True) as obj:
            if obj.FILE_HEADER.Machine != 0x8664:
                raise ValueError("Not x64 " + p.name)
            obj.parse_data_directories([1, 13])
            dependencies = getattr(obj, "DIRECTORY_ENTRY_IMPORT", []) + getattr(
                obj, "DIRECTORY_ENTRY_DELAY_IMPORT", []
            )
            for entry in dependencies:
                name = entry.dll.decode("ascii").lower()
                if (
                    name.startswith(("api-ms-", "ext-ms-"))
                    or name in supplied
                    or name.removesuffix(".dll") in WINDOWS
                ):
                    continue
                raise ValueError(f"{p.name} needs a non-system library {name}")
    for p in [
        TARGET / "Nova.exe",
        RT / "FreefallTestPad.exe",
        RT / "FreefallControls.exe",
        RT / "freefall-windows.exe",
    ]:
        raw = p.read_bytes()
        for home in (Path.home(), BASE, ROOT):
            if len(str(home)) > 4 and any(str(home).encode(enc) in raw for enc in ("utf-8", "utf-16-le")):
                raise ValueError("Remove build paths from " + p.name)
    if set(p.name for p in native if p.suffix.lower() == ".exe") != {
        "Nova.exe",
        "FreefallTestPad.exe",
        "FreefallControls.exe",
        "freefall-windows.exe",
        "python.exe",
        "pythonw.exe",
    }:
        raise ValueError("Unexpected executable set")
    for path in (
        "freefall/update.py",
        "freefall/accounts.py",
        "freefall/cli.py",
        "freefall/mcp",
        "freefall/providers/openai_responses.py",
        "freefall/providers/chatgpt.py",
    ):
        if (RT / "app" / path).exists():
            raise ValueError("Unexpected provider or command line " + path)
    for path in ("app/freefall/audio/local_speech.py", "packages/onnx_asr/resolver.py"):
        body = (RT / path).read_text(encoding="utf-8")
        if any(t in body for t in ("snapshot_download", "def install(", "huggingface.co/")):
            raise ValueError("Unexpected speech downloader")
    print(f"Checked {len(native)} x64 PE files and {len(paths)} packaged files.", flush=True)
    write(MANIFEST, "".join(f"{digest(p)}  {p.relative_to(TARGET).as_posix()}\n" for p in paths))


def archive(out, items, method):
    with zipfile.ZipFile(out, "w", compression=method, allowZip64=False) as bundle:
        for source, name in items:
            info = zipfile.ZipInfo(name, (2026, 12, 18, 0, 0, 0))
            info.create_system = 0
            info.external_attr = 0x20
            info.compress_type = method
            with source.open("rb") as f, bundle.open(info, "w") as target:
                shutil.copyfileobj(f, target, 1 << 20)
    with zipfile.ZipFile(out) as bundle:
        if bundle.testzip() is not None:
            raise RuntimeError("Archive failed CRC checks")


def release():
    OUT.mkdir(exist_ok=True, parents=True)
    program = OUT / f"Nova-{VERSION}-Windows-x64.zip"
    sources = OUT / f"Nova-{VERSION}-Qt-Sources.zip"
    inventory.prepare()
    inspect_runtime()
    archive(
        program,
        [(p, "Nova/" + p.relative_to(TARGET).as_posix()) for p in files() + [MANIFEST]],
        zipfile.ZIP_DEFLATED,
    )
    archive(
        sources,
        [(verified(CACHE / name, ARTIFACTS[name][1]), name) for name in (QT, PYSIDE)],
        zipfile.ZIP_STORED,
    )
    inventory_copy = OUT / f"Nova-{VERSION}-SBOM.cdx.json"
    shutil.copyfile(TARGET / "Info/components.cdx.json", inventory_copy)
    checksums = "".join(f"{digest(p)}  {p.name}\n" for p in (program, sources, inventory_copy))
    write(OUT / "SHA256SUMS.txt", checksums)
    print(checksums)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-inputs", action="store_true", help="verify prefetched inputs and extract the upstream client"
    )
    args = parser.parse_args()
    verify_inputs()
    if not args.check_inputs:
        stage_packages()
        stage_code()
        build_launcher.build()
        build_models.build()
        build_controls.build()
        release()
