"""Opt-in Windows smoke test. Opens and closes only the GUI started from this install."""

import argparse
import ctypes as ct
import os
import subprocess
import tempfile
import time
from ctypes import wintypes as w
from pathlib import Path

from offline import ROOT, RUNTIME, settings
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
                if title.value == "Freefall On-Prem":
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
        if args.saved_idle:
            # Reserved test name. Startup must not try even a DNS lookup.
            settings.save(
                Settings(url="https://saved-server.invalid/v1"),
                Path(folder) / "Freefall On-Prem" / "settings.json",
            )
        (Path(folder) / ".env").write_text("FREEFALL_PROVIDER=ignored\n")
        with subprocess.Popen([str(ROOT / "Freefall.exe")], cwd=folder, env=env) as p:
            try:
                deadline = time.monotonic() + 40
                while p.poll() is None and time.monotonic() < deadline:
                    if windows := find():
                        assert len(windows) == 1
                        time.sleep(30.0 if args.saved_idle else 0.5)
                        assert windows == find()
                        assert user.PostMessageW(windows[0], 0x10, 0, 0)
                        assert p.wait(timeout=10) == 0
                        assert not find()
                        print("PASS   Native launcher opened the bundled Windows GUI and closed cleanly.")
                        return
                    time.sleep(0.1)
                raise RuntimeError("The GUI did not launch")
            finally:
                if p.poll() is None:
                    p.terminate()


if __name__ == "__main__":
    main()
