"""List visible Windows applications by process image name only. No window titles or screenshots."""

from __future__ import annotations

import ctypes as ct
import ntpath
import os
from ctypes import wintypes as w


def visible_apps():
    if os.name != "nt":
        return []
    user = ct.WinDLL("user32")
    kernel = ct.WinDLL("kernel32")
    enum = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [enum, w.LPARAM]
    user.IsWindowVisible.argtypes = [w.HWND]
    user.IsIconic.argtypes = [w.HWND]
    user.GetWindowTextLengthW.argtypes = [w.HWND]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)]
    apps = set()
    seen = {os.getpid()}

    @enum
    def add(hwnd, _):
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd) or not user.GetWindowTextLengthW(hwnd):
            return True
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if not pid.value or pid.value in seen:
            return True
        seen.add(pid.value)
        proc = kernel.OpenProcess(0x1000, False, pid.value)
        if proc:
            try:
                size = w.DWORD(32768)
                buf = ct.create_unicode_buffer(size.value)
                if kernel.QueryFullProcessImageNameW(proc, 0, buf, ct.byref(size)):
                    name = ntpath.basename(buf.value)
                    if name.lower() not in {
                        "freefall.exe",
                        "freefall-windows.exe",
                        "pythonw.exe",
                        "applicationframehost.exe",
                        "windowsterminal.exe",
                        "shellexperiencehost.exe",
                        "searchhost.exe",
                        "startmenuexperiencehost.exe",
                        "textinputhost.exe",
                    }:
                        apps.add(name)
            finally:
                kernel.CloseHandle(proc)
        return True

    user.EnumWindows(add, 0)
    return sorted(apps, key=str.casefold)
