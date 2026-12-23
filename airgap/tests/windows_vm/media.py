"""Create a read-only Nova evaluation CD from a pinned release. No Windows media."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYS = {"nova": "Nova.exe", "interpreter": "runtime/pythonw.exe", "manifest": "Info/files.sha256"}
RESERVED = re.compile(r"(?:com[1-9]|lpt[1-9]|con|prn|aux|nul)(?:\..*)?", re.I)


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inspect_package(package, pin):
    if not re.fullmatch("[0-9a-f]{64}", pin) or sha256(package) != pin:
        raise ValueError("The ZIP does not match the expected release SHA-256.")
    with zipfile.ZipFile(package) as bundle:
        seen, directories = set(), set()
        if len(bundle.filelist) > 20000 or sum(i.file_size for i in bundle.filelist) > 2**32:
            raise ValueError("Unexpected release size.")
        for item in bundle.filelist:
            path = item.filename
            parts = path.split("/")
            parents = {"/".join(parts[:i]).casefold() for i in range(1, len(parts))}
            if (
                not path.startswith("Nova/")
                or not path.isascii()
                or path != item.orig_filename
                or path.casefold() in seen
                or path.casefold() in directories
                or not parents.isdisjoint(seen)
                or any(not p or p.endswith((" ", ".")) or RESERVED.fullmatch(p) for p in parts)
                or re.search(r'[\x00-\x1f\x7f\\:*?"<>|]', path)
                or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)
                or item.flag_bits & 1
            ):
                raise ValueError("Unexpected file in Nova release.")
            seen.add(path.casefold())
            directories.update(parents)
        for name in ("runtime/python.exe", *KEYS.values()):
            bundle.getinfo("Nova/" + name)
        return {k: hashlib.sha256(bundle.read("Nova/" + name)).hexdigest() for k, name in KEYS.items()}


SCRIPTS = ("guest.py", "observer.py", "fixture.py", "physical.py")
MODES = ("smoke", "clean", "full")


def bootstrap(run, pin, mode=None):
    if mode is not None and mode not in MODES:
        raise ValueError("Invalid audio matrix")
    suffix = " " + mode if mode else ""
    if not re.fullmatch(r"[0-9a-f]{16}", run) or not re.fullmatch("[0-9a-f]{64}", pin):
        raise ValueError("Invalid run ID or release digest")
    script = rf"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
if /i not "%COMPUTERNAME%"=="NOVA-LAB" exit /b 10
if /i not "%USERNAME%"=="NovaQA" exit /b 11
set "PATH=%SystemRoot%\System32;%SystemRoot%"
set "LAB=%LOCALAPPDATA%\NvLab\{run}"
if exist "%LAB%" goto fail
md "%LAB%" || goto fail
cd /d "%LAB%" || goto fail
mode COM1: baud=115200 parity=N data=8 stop=1 >NUL || goto fail
echo NOVA_CD {run} checking>COM1
echo Verifying the release...
certutil.exe -hashfile "%~dp0payload.zip" SHA256 | findstr.exe /I /X /L "{pin}" >NUL || goto fail
echo NOVA_CD {run} extracting>COM1
echo Installing a fresh copy in an empty folder...
tar.exe -xf "%~dp0payload.zip" || goto fail
echo NOVA_CD {run} launching>COM1
"Nova\runtime\python.exe" -I -B -u -X utf8 "%~dp0guest.py" --guest {run}{suffix}
if errorlevel 1 goto fail
exit /b 0
:fail
echo NOVA_CD {run} failed>COM1
echo Lab setup or verification failed. Keep this window open to inspect the error.
pause
exit /b 1
"""
    return script.replace("\n", "\r\n").encode("ascii")


def verifier_inputs(run, pin, mode=None):
    yield "nova.cmd", bootstrap(run, pin, mode)
    for name in SCRIPTS:
        yield name, (HERE / name).read_bytes()
    if mode:
        import matrix

        yield "matrix.py", (HERE / "matrix.py").read_bytes()
        for relative in matrix.files():
            yield "bank/" + relative.as_posix(), (matrix.BANK / relative).read_bytes()


def verifiers(run, pin, mode=None):
    return {name: hashlib.sha256(data).hexdigest() for name, data in verifier_inputs(run, pin, mode)}


def build(package, pin, dest, mode=None):
    # Use only newly created, private paths. The CD never includes the checkout.
    dest = dest.absolute()
    if dest.suffix != ".iso" or dest.stem != dest.name[:-4] or not re.fullmatch(r"[a-z0-9_-]{1,48}", dest.stem):
        raise ValueError("Use a simple lower-case name such as kit01.iso.")
    report = dest.with_suffix(".json")
    if os.path.lexists(dest) or os.path.lexists(report):
        raise FileExistsError("Use a fresh output name.")
    run = secrets.token_hex(8)
    with tempfile.TemporaryDirectory(dir=dest.parent) as private:
        folder = Path(private)
        stage = folder / "files"
        stage.mkdir()
        image = folder / "disc.iso"
        payload = stage / "payload.zip"
        shutil.copyfile(package, payload)
        files = inspect_package(payload, pin)
        sources = {}
        for name, data in verifier_inputs(run, pin, mode):
            entry = stage / name
            entry.parent.mkdir(exist_ok=True, parents=True)
            entry.write_bytes(data)
            sources[name] = hashlib.sha256(data).hexdigest()
        if sys.platform == "darwin":
            command = [
                "hdiutil",
                "makehybrid",
                "-iso",
                "-joliet",
                "-default-volume-name",
                "NOVAKIT",
                "-o",
                image,
                stage,
            ]
        else:
            command = ["xorriso", "-as", "mkisofs", "-J", "-r", "-V", "NOVAKIT", "-o", image, stage]
        subprocess.run(command, check=True, timeout=180)
        result = dict(
            run=run,
            iso=sha256(image),
            zip=pin,
            files=files,
            verifiers=sources,
        )
        if mode:
            result["matrix"] = mode
        os.link(image, dest)
        with report.open("x", encoding="ascii") as f:
            json.dump(result, f, sort_keys=True, indent=2)
            f.write("\n")
        return result


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--sha256", required=True, help="Expected release SHA-256")
    parser.add_argument("--output", required=True, type=Path, help="Fresh test CD (e.g. kit01.iso)")
    parser.add_argument("--matrix", choices=MODES, help="Also stage synthetic audio replay in the guest")
    args = parser.parse_args()
    result = build(args.zip, args.sha256.lower(), args.output, args.matrix)
    print(f"Prepared test run {result['run']} for {result['zip']}")


if __name__ == "__main__":
    main()
