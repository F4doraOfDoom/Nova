"""Opt-in Windows smoke test. Opens and closes only the GUI started from this install."""

import argparse
import ctypes as ct
import json
import os
import subprocess
import tempfile
import time
from ctypes import wintypes as w
from pathlib import Path

from offline import ROOT, RUNTIME, VERSION, settings
from offline.policy import Settings

user = ct.WinDLL("user32")
kernel = ct.WinDLL("kernel32")
enum = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user.EnumWindows.argtypes = [enum, w.LPARAM]
user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
user.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ct.c_int]
user.IsWindowVisible.argtypes = [w.HWND]
user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel.OpenProcess.restype = w.HANDLE
kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)]
kernel.CloseHandle.argtypes = [w.HANDLE]


def find():
    result = []

    @enum
    def visit(hwnd, _):
        if not user.IsWindowVisible(hwnd):
            return True
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return True
        try:
            buf = ct.create_unicode_buffer(32768)
            size = w.DWORD(len(buf))
            if (
                kernel.QueryFullProcessImageNameW(handle, 0, buf, ct.byref(size))
                and Path(buf.value) == RUNTIME / "pythonw.exe"
            ):
                title = ct.create_unicode_buffer(120)
                user.GetWindowTextW(hwnd, title, len(title))
                if title.value == "Nova — The air-gapped Skyfall":
                    result.append(hwnd)
        finally:
            kernel.CloseHandle(handle)
        return True

    user.EnumWindows(visit, 0)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--saved-idle", action="store_true", help="Check 30 seconds of idle startup with a saved URL"
    )
    args = parser.parse_args()
    flags, checks = [], []

    def checked(ok, label):
        if not ok:
            raise RuntimeError("Launcher failed " + label)
        checks.append(label)

    if find():
        raise SystemExit("Close the existing instance for this launch test.")
    with tempfile.TemporaryDirectory() as folder:
        env = os.environ.copy()
        env.update(
            LOCALAPPDATA=folder,
            FREEFALL_PROVIDER="ignored",
            PYTHONHOME=folder,
            QT_PLUGIN_PATH=folder,
            HTTP_PROXY="http://127.0.0.1:1",
            HTTPS_PROXY="http://127.0.0.1:1",
            OPENAI_API_KEY="dummy",
        )
        for name in ("NOVA_ENDPOINT", "NOVA_BEARER"):
            env.pop(name, None)
        if not args.saved_idle:
            for flag, expected, phrase in (
                ("--help", 0, "--check-model"),
                ("--version", 0, "Nova " + VERSION),
                ("--check-settings", 0, "Settings valid"),
                ("--unknown", 2, ""),
            ):
                check = subprocess.run(
                    [str(ROOT / "Nova.exe"), flag],
                    cwd=folder,
                    env=env,
                    capture_output=True,
                    stdin=subprocess.DEVNULL,
                    timeout=30,
                )
                if check.returncode != expected or phrase not in check.stdout.decode("utf-8"):
                    raise RuntimeError(f"Launcher failed {flag} with status {check.returncode}")
                flags.append(flag)
            print("PASS   Launcher help, version, settings and unknown arguments.")
        if args.saved_idle:
            # Reserved test name. Startup must not try even a DNS lookup.
            settings.save(
                Settings(url="https://saved-server.invalid/v1"),
                Path(folder) / "Freefall On-Prem" / "settings.json",
            )
        (Path(folder) / ".env").write_text("FREEFALL_PROVIDER=ignored\n")
        with subprocess.Popen([str(ROOT / "Nova.exe")], cwd=folder, env=env) as p:
            try:
                deadline = time.monotonic() + 40
                while p.poll() is None and time.monotonic() < deadline:
                    if windows := find():
                        checked(len(windows) == 1, "opened")
                        time.sleep(30.0 if args.saved_idle else 0.5)
                        checked(windows == find(), "stable")
                        checked(user.PostMessageW(windows[0], 0x10, 0, 0), "post-close")
                        checked(p.wait(timeout=10) == 0, "exit")
                        checked(not find(), "gone")
                        print(
                            "NOVA_BENCHMARK "
                            + json.dumps(
                                dict(
                                    suite="launcher",
                                    checks=len(flags) + len(checks),
                                    failures=0,
                                    flags=flags,
                                    window_checks=checks,
                                    idle=args.saved_idle,
                                ),
                                separators=(",", ":"),
                            ),
                            flush=True,
                        )
                        print("PASS   Native launcher opened the bundled Windows GUI and closed cleanly.")
                        return
                    time.sleep(0.1)
                raise RuntimeError("The GUI did not launch")
            finally:
                if p.poll() is None:
                    p.terminate()


if __name__ == "__main__":
    main()
