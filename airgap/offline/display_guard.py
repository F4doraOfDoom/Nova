"""Bind one desktop-control session to its interactive Windows desktop and displays."""

import ctypes as c
import math
import os
import threading
from ctypes import wintypes as w
from dataclasses import replace

from . import UserError

SESSION = "Windows session changed or locked. Unlock the desktop and restart control."
DISPLAY = "Display layout or scale changed. Check Windows display settings and restart control."
CAPTURE = "Remote display unavailable. Keep Remote Desktop visible and unlocked, then restart control."
MOVED = "The target window moved or changed size. Review it and repeat the request."


class Windows:
    """Win32 calls used from both the Qt thread and the dispatch worker."""

    def __init__(self):
        from . import voice_win as win

        self.win = win
        f, u, k = win.func, win.u, win.k
        wts = c.WinDLL("wtsapi32", use_last_error=True)
        self.register = f(wts, "WTSRegisterSessionNotification", w.BOOL, w.HWND, w.DWORD)
        self.unregister = f(wts, "WTSUnRegisterSessionNotification", w.BOOL, w.HWND)
        self.query = f(
            wts,
            "WTSQuerySessionInformationW",
            w.BOOL,
            w.HANDLE,
            w.DWORD,
            c.c_int,
            c.POINTER(c.c_void_p),
            c.POINTER(w.DWORD),
        )
        self.free = f(wts, "WTSFreeMemory", None, c.c_void_p)
        self.console = f(k, "WTSGetActiveConsoleSessionId", w.DWORD)
        session_id = f(k, "ProcessIdToSessionId", w.BOOL, w.DWORD, c.POINTER(w.DWORD))
        number = w.DWORD()
        if not session_id(os.getpid(), c.byref(number)):
            raise UserError(SESSION)
        self.number = number.value
        self.thread = f(k, "GetCurrentThreadId", w.DWORD)
        self.desktop = f(u, "GetThreadDesktop", w.HANDLE, w.DWORD)
        self.info = f(
            u, "GetUserObjectInformationW", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)
        )
        self.context = f(u, "GetThreadDpiAwarenessContext", w.HANDLE)
        self.awareness = f(u, "GetAwarenessFromDpiAwarenessContext", c.c_int, w.HANDLE)
        self.dpi = f(u, "GetDpiForWindow", w.UINT, w.HWND)
        self.rect = f(u, "GetWindowRect", w.BOOL, w.HWND, c.POINTER(w.RECT))

    def session(self):
        # UOI_IO identifies the actual input desktop. GetThreadDesktop returns
        # a borrowed handle. Never close it or switch desktops to regain access.
        current = self.desktop(self.thread())
        receiving = w.BOOL()
        if (
            not current
            or not self.info(current, 6, c.byref(receiving), c.sizeof(receiving), None)
            or not receiving.value
        ):
            raise UserError(SESSION)
        if self.awareness(self.context()) != 2:  # DPI_AWARENESS_PER_MONITOR_AWARE
            raise UserError(DISPLAY)
        remote = bool(self.win.metrics(0x1000))  # SM_REMOTESESSION
        if not remote:
            if self.console() != self.number:
                raise UserError(SESSION)
            return False
        # A disconnected RDP session can retain its desktop and window handles.
        # Query WTSConnectState on our own machine and require WTSActive (0).
        data, size = c.c_void_p(), w.DWORD()
        if not self.query(None, self.number, 8, c.byref(data), c.byref(size)):
            raise UserError(SESSION)
        try:
            if not data.value or size.value != c.sizeof(c.c_int) or c.c_int.from_address(data.value).value != 0:
                raise UserError(SESSION)
        finally:
            if data.value:
                self.free(data)
        return True

    def monitor(self, x, y):
        handle = self.win.monitor_at(w.POINT(x, y), 0)
        info = self.win.MonitorInfo()
        info.size = c.sizeof(info)
        if not handle or not self.win.monitor_info(handle, c.byref(info)) or not info.name:
            raise UserError(DISPLAY)
        r = info.area
        return handle, info.name, bool(info.flags & 1), (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def count(self):
        return self.win.metrics(80)  # SM_CMONITORS

    def window_monitor(self, hwnd):
        return self.win.window_monitor(hwnd, 0)

    def bounds(self, hwnd):
        rect = w.RECT()
        if not self.win.visible(hwnd) or self.win.is_minimized(hwnd) or not self.rect(hwnd, c.byref(rect)):
            raise UserError(MOVED)
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top

    def capture(self, bar):
        # Check one small patch of Nova's own painted bar. No screen scan,
        # screenshot retention, comparison with private content or network I/O.
        from .locator import capture
        from .sight import Region

        x, y, width, height = self.bounds(bar)
        point = x + width // 2, y + height // 2
        if min(width, height) < 8 or self.win.get_parent(self.win.window_at(point), 2) != bar:
            raise UserError(CAPTURE)
        x, y = point
        if not capture(Region(x - 2, y - 2, x + 2, y + 2)).getbbox():
            raise UserError(CAPTURE)


def topology(api, screens):
    """Qt scales sizes, not the physical origins of Windows monitors."""
    if not screens or api.count() != len(screens):
        raise UserError(DISPLAY)
    result = []
    for i, (_, (x, y, width, height), scale) in enumerate(screens):
        monitor = api.monitor(x, y)
        handle, _, primary, (left, top, dx, dy) = monitor
        if (
            primary != (i == 0)
            or (left, top) != (x, y)
            or not math.isfinite(scale)
            or scale <= 0
            or min(dx, dy, width, height) <= 0
            or abs(dx / scale - width) > 0.51
            or abs(dy / scale - height) > 0.51
            or any(handle == previous[0] for previous in result)
        ):
            raise UserError(DISPLAY)
        result.append(monitor)
    return tuple(result)


class Guard:
    """Sticky invalidation also handles a disconnect followed by identical geometry."""

    def __init__(self, bar, screens, *, api=None):
        self.api = Windows() if api is None else api
        self.bar, self.screens = bar, screens
        self.failure = ""
        self.registered = self.api.register(bar, 0)  # NOTIFY_FOR_THIS_SESSION
        try:
            self.remote = self.api.session()
            # Local PCs can have the Remote Desktop service disabled.
            if self.remote and not self.registered:
                raise UserError(SESSION)
            self.layout = topology(self.api, screens)
        except Exception:
            self.close()
            raise

    def close(self):
        self.failure = self.failure or SESSION
        if self.registered:
            self.api.unregister(self.bar)
            self.registered = False

    def changed(self, message):
        if message in (0x02B1, 0x007E):  # WM_WTSSESSION_CHANGE, WM_DISPLAYCHANGE
            self.failure = SESSION if message == 0x02B1 else DISPLAY

    def check(self, *, dispatch=False):
        if self.failure:
            raise UserError(self.failure)
        try:
            if self.api.session() != self.remote:
                raise UserError(SESSION)
            if topology(self.api, self.screens) != self.layout:
                raise UserError(DISPLAY)
            if dispatch:
                # A scale-only change can precede the next Qt display update.
                # Compare the bar's actual native DPI on its current monitor.
                handle = self.api.window_monitor(self.bar)
                dpi = self.api.dpi(self.bar)
                if not any(
                    handle == monitor[0] and dpi == round(96 * screen[2])
                    for screen, monitor in zip(self.screens, self.layout, strict=True)
                ):
                    raise UserError(DISPLAY)
                if self.remote:
                    self.api.capture(self.bar)
        except Exception as exc:
            self.failure = str(exc) if isinstance(exc, UserError) else SESSION
        if self.failure:
            raise UserError(self.failure)

    def bind(self, plan):
        """Snapshot the window at planning time. Never refresh approved geometry."""
        if plan.point is None or plan.point_bounds is not None:
            return plan
        hwnd = plan.target.hwnd
        return replace(plan, point_bounds=(hwnd, self.api.bounds(hwnd)))

    def marker(self, hwnd, point):
        # A point in a hole between monitors is inside the virtual bounding
        # rectangle but cannot be represented by a visible overlay.
        for screen, (_, _, _, area) in zip(self.screens, self.layout, strict=True):
            x, y, width, height = area
            if x <= point[0] < x + width and y <= point[1] < y + height:
                rect = self.api.bounds(hwnd)
                # One logical pixel can round to different physical extents.
                if (
                    rect[:2] == area[:2]
                    and point[0] < x + rect[2]
                    and point[1] < y + rect[3]
                    and abs(rect[2] - width) <= math.ceil(screen[2] / 2)
                    and abs(rect[3] - height) <= math.ceil(screen[2] / 2)
                    and self.api.dpi(hwnd) == round(96 * screen[2])
                ):
                    return
                break
        self.failure = DISPLAY
        raise UserError(DISPLAY)


class DispatchStop(threading.Event):
    """An action may outlive Qt's last timer tick. Recheck on its own thread."""

    def __init__(self, guard, target):
        super().__init__()
        self.guard = guard
        self.target = target

    def is_set(self):
        return super().is_set() or bool(self.guard.failure)

    def verify(self):
        self.guard.check(dispatch=True)
        if self.target:
            hwnd, bounds = self.target
            if self.guard.api.bounds(hwnd) != bounds:
                raise UserError(MOVED)
