"""List visible Windows applications by process image name only. No window titles or screenshots."""

from __future__ import annotations

import ctypes as ct
import ntpath
import os
from ctypes import wintypes as w

EXCLUDED = {
    "nova",
    "freefall",
    "freefall-windows",
    "freefallcontrols",
    "pythonw",
    "applicationframehost",
    "windowsterminal",
    "shellexperiencehost",
    "searchhost",
    "startmenuexperiencehost",
    "textinputhost",
}
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "#32769"}


def app_name(target):
    return target.casefold().removesuffix(".exe")


def windows_by_name():
    if os.name != "nt":
        return []
    user = ct.WinDLL("user32")
    kernel = ct.WinDLL("kernel32")
    enum = ct.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = [enum, w.LPARAM]
    user.IsWindowVisible.argtypes = [w.HWND]
    user.IsIconic.argtypes = [w.HWND]
    user.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ct.c_int]
    user.GetWindowTextLengthW.argtypes = [w.HWND]
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
    kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ct.POINTER(w.DWORD)]
    apps = []
    own = os.getpid()

    @enum
    def add(hwnd, _):
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd) or not user.GetWindowTextLengthW(hwnd):
            return True
        kind = ct.create_unicode_buffer(256)
        if not user.GetClassNameW(hwnd, kind, len(kind)) or kind.value in SHELL_CLASSES:
            return True
        pid = w.DWORD()
        user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        if not pid.value or pid.value == own:
            return True
        proc = kernel.OpenProcess(0x1000, False, pid.value)
        if proc:
            try:
                size = w.DWORD(32768)
                buf = ct.create_unicode_buffer(size.value)
                if kernel.QueryFullProcessImageNameW(proc, 0, buf, ct.byref(size)):
                    name = ntpath.basename(buf.value)
                    if app_name(name) not in EXCLUDED:
                        apps.append((name, hwnd, pid.value))
            finally:
                kernel.CloseHandle(proc)
        return True

    user.EnumWindows(add, 0)
    return apps


def visible_apps():
    names = {}
    for name, _, _ in windows_by_name():
        names.setdefault(app_name(name), name)
    return sorted(names.values(), key=str.casefold)


def select_window(target):
    from . import UserError
    from . import voice_win as win

    matches = [(h, pid) for name, h, pid in windows_by_name() if app_name(name) == app_name(target)]
    if len(matches) > 1:
        raise UserError("More than one window matches. Leave only the intended window visible and refresh.")
    if matches:
        hwnd, pid = matches[0]
        identity = win.identify(hwnd)
        if (
            identity
            and identity.hwnd == hwnd
            and identity.pid == pid
            and app_name(win.executable(identity)) == app_name(target)
        ):
            return identity
    raise UserError("Choose a visible, standard-user window. Restore the selected app and refresh.")


def ensure_foreground(bound, *, allow_activation=False):
    """Activate only from Nova's own dialog. A third application taking focus stops the run."""
    from . import UserError
    from . import voice_win as win

    if (
        not bound
        or win.identify(bound.hwnd) != bound
        or not win.visible(bound.hwnd)
        or win.is_minimized(bound.hwnd)
    ):
        raise UserError("The approved window closed, changed or was minimized. Check the app and repeat.")
    active = win.front()
    if active != bound.hwnd and allow_activation:
        pid = w.DWORD()
        if active and win.get_thread(active, ct.byref(pid)) and pid.value == os.getpid():
            win.activate(bound.hwnd)
    active = win.front()
    # A newly opened prompt may be owned by the approved app but have a
    # destructive default button. It has no permission to inherit input.
    if active != bound.hwnd or win.identify(bound.hwnd) != bound:
        raise UserError(
            "The approved window is not in front. No further input was sent. Check focus before retrying."
        )
