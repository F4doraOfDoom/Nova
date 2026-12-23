"""Opt-in Win32 messages to a child Qt workbook on a private desktop.

Use --desktop in an isolated test environment. Never switches the interactive
desktop. The harness adapts input transport, pointer coordinates, test tab
classification and (on high-integrity Wine only) the disposable identity.
The child reports actual widget state, independent of Nova's acceptance.
"""

import argparse
import ctypes as c
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes as w
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()
from offline import UserError
from offline import voice_win as win
from offline.voice_commands import parse


def desktop(name, child):
    make = win.func(
        win.u, "CreateDesktopW", w.HANDLE, w.LPCWSTR, w.LPCWSTR, c.c_void_p, w.DWORD, w.DWORD, c.c_void_p
    )
    join = win.func(win.u, "OpenDesktopW", w.HANDLE, w.LPCWSTR, w.DWORD, w.BOOL, w.DWORD)
    switch = win.func(win.u, "SetThreadDesktop", w.BOOL, w.HANDLE)
    handle = join(name, 0, False, 0x1FF) if child else make(name, None, None, 0, 0x1FF, None)
    if not handle or not switch(handle):
        raise RuntimeError(f"Cannot enter test desktop {c.get_last_error()}")
    info = win.func(
        win.u, "GetUserObjectInformationW", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)
    )
    get = win.func(win.u, "GetThreadDesktop", w.HANDLE, w.DWORD)
    current = c.create_unicode_buffer(128)
    if not info(get(win.k.GetCurrentThreadId()), 2, current, c.sizeof(current), None) or current.value != name:
        raise RuntimeError("Unverified desktop")
    return handle


def fixture(folder):
    from PySide6.QtCore import QAbstractNativeEventFilter, QTimer
    from PySide6.QtGui import QShortcut
    from PySide6.QtWidgets import (
        QApplication,
        QLineEdit,
        QListWidget,
        QPushButton,
        QTabWidget,
        QVBoxLayout,
        QWidget,
    )

    app = QApplication(["Nova test", "-platform", "windows"])
    primary = QWidget()
    primary.setWindowTitle("Synthetic workbook")
    primary.setGeometry(70, 80, 420, 400)
    layout = QVBoxLayout(primary)
    tabs = QTabWidget()
    for title in ("Today", "Agenda"):
        tabs.addTab(QWidget(), title)
    tabs.setFixedHeight(65)
    layout.addWidget(tabs)
    first = QLineEdit("Example")
    second = QLineEdit("Change")
    items = QListWidget()
    items.addItems([str(i) for i in range(120)])
    items.setCurrentRow(0)
    action = QPushButton("Mark as read")
    action.setCheckable(True)
    for obj in (first, second, items, action):
        layout.addWidget(obj)
    QWidget.setTabOrder(first, second)
    QWidget.setTabOrder(second, items)
    shortcut = QShortcut("Ctrl+T", primary)
    shortcut.activated.connect(lambda: tabs.setCurrentIndex(tabs.addTab(QWidget(), "Local")))
    # This local view models a downloads tab without touching a browser or disk.
    downloads = QShortcut("Ctrl+J", primary)
    downloads.activated.connect(lambda: tabs.setCurrentIndex(tabs.addTab(QWidget(), "Downloads")))
    for chord, delta in (("Ctrl+Tab", 1), ("Ctrl+Shift+Tab", -1)):
        step = QShortcut(chord, primary)
        step.activated.connect(
            lambda delta=delta: tabs.setCurrentIndex((tabs.currentIndex() + delta) % tabs.count())
        )
    secondary = QLineEdit("Other")
    secondary.setWindowTitle("Synthetic notes")
    secondary.setGeometry(520, 100, 180, 90)

    # PostMessage targets only our window queue. Reflect posted modifier state
    # into this thread's keyboard array; no global desktop input is involved.
    getkeys = win.func(win.u, "GetKeyboardState", w.BOOL, c.c_void_p)
    setkeys = win.func(win.u, "SetKeyboardState", w.BOOL, c.c_void_p)

    packets = []
    stream = None
    barrier = 0

    class Events(QAbstractNativeEventFilter):
        def nativeEventFilter(self, kind, message):
            nonlocal barrier, stream
            msg = w.MSG.from_address(int(message))
            if msg.message == 0x8021 and msg.hWnd == a:
                barrier = msg.wParam
                return True, 0
            if msg.message in (0x100, 0x101) and msg.hWnd == a:
                # Qt can surface a posted key in both its dispatcher and
                # window procedure. Count one consistent stream only.
                if stream is None:
                    stream = bytes(kind)
                if bytes(kind) == stream:
                    packets.append([msg.wParam, msg.message == 0x101])
            if msg.message == 0x8020 and msg.hWnd == a and win.front() == a:
                secondary.activateWindow()
                return True, 0
            if msg.message in (0x100, 0x101) and msg.wParam in (16, 17):
                keys = (c.c_ubyte * 256)()
                getkeys(keys)
                keys[msg.wParam] = keys[160 if msg.wParam == 16 else 162] = 128 if msg.message == 0x100 else 0
                setkeys(keys)
            return False, 0

    a, b = int(primary.winId()), int(secondary.winId())
    events = Events()
    app.installNativeEventFilter(events)
    secondary.show()
    primary.show()
    primary.activateWindow()
    first.setFocus()
    first.setCursorPosition(0)
    allow = win.func(win.u, "AllowSetForegroundWindow", w.BOOL, w.DWORD)
    # A foreground GUI can authorize its own test parent to request a switch.
    QTimer.singleShot(80, lambda: allow(os.getppid()) if win.front() == a else None)
    path = folder / "state.json"

    def state():
        def center(widget):
            return widget.mapToGlobal(widget.rect().center()).toTuple()

        keys = (c.c_ubyte * 256)()
        released = bool(getkeys(keys)) and not any(keys[k] & 128 for k in (16, 17, 160, 162))
        snap = dict(
            modifiers_released=released,
            a=a,
            b=b,
            front=win.front(),
            focus=win.focus(),
            active=int(app.activeWindow().winId()) if app.activeWindow() else 0,
            first=first.hasFocus(),
            second=second.hasFocus(),
            cursor=first.cursorPosition(),
            content=[first.text(), second.text()],
            list_focus=items.hasFocus(),
            selected=items.currentRow(),
            tab_title=tabs.tabText(tabs.currentIndex()),
            packets=packets,
            barrier=barrier,
            tab=tabs.currentIndex(),
            count=tabs.count(),
            top=items.verticalScrollBar().value(),
            clicked=action.isChecked(),
            button=center(action),
            list=center(items),
        )
        tmp = folder / "next"
        tmp.write_text(json.dumps(snap))
        try:
            tmp.replace(path)
        except PermissionError:
            pass

    timer = QTimer()
    timer.timeout.connect(state)
    timer.start(30)
    QTimer.singleShot(55000, app.quit)
    return app.exec()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--desktop", action="store_true", required=True)
    parser.add_argument("--fixture")
    opts = parser.parse_args()
    name = opts.fixture or "NovaTest" + secrets.token_hex(8)
    if opts.fixture and (
        not re.fullmatch(r"NovaTest[0-9a-f]{16}", name) or os.environ.get("NOVA_TEST_DESKTOP") != name
    ):
        parser.error("only a new private fixture desktop is supported")
    version = sys.getwindowsversion()
    stats["windows_version"] = list(version.platform_version)
    stats["wine"] = hasattr(c.WinDLL("ntdll"), "wine_get_version")
    desktop(name, bool(opts.fixture))
    if opts.fixture:
        return fixture(Path(tempfile.gettempdir()) / name)
    with tempfile.TemporaryDirectory() as root:
        folder = Path(root) / name
        folder.mkdir()
        env = dict(os.environ, NOVA_TEST_DESKTOP=name, TEMP=root, TMP=root, LOCALAPPDATA=root)
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-X", "utf8", __file__, "--desktop", "--fixture", name],
            env=env,
            cwd=root,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            until = time.monotonic() + 55
            path = folder / "state.json"
            while time.monotonic() < until and not path.exists() and child.poll() is None:
                time.sleep(0.05)
            time.sleep(0.3)
            journeys(child, path)
        finally:
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=5)


stats = dict(suite="everyday-desktop", checks=0, failures=0, transport="PostMessage", global_input=False)


def need(ok, why):
    if not ok:
        raise AssertionError(why)


def journeys(child, path):
    post = win.func(win.u, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    convert = win.func(win.u, "ScreenToClient", w.BOOL, w.HWND, c.POINTER(w.POINT))
    scan = win.func(win.u, "MapVirtualKeyW", w.UINT, w.UINT, w.UINT)

    def read():
        for _ in range(100):
            try:
                return json.loads(path.read_text())
            except (PermissionError, FileNotFoundError):
                time.sleep(0.005)
        raise AssertionError("No independent fixture observation")

    snap = read()
    a, b = snap["a"], snap["b"]
    stop = threading.Event()
    point = [tuple(snap["list"])]

    def belongs(hwnd):
        pid = w.DWORD()
        return (
            hwnd in (a, b)
            and child.poll() is None
            and win.get_thread(hwnd, c.byref(pid))
            and pid.value == child.pid
        )

    def active(hwnd):
        need(belongs(hwnd) and win.front() == hwnd and win.focus() == hwnd, "lost foreground, stopped")

    active(a)
    need(belongs(b) and a != b, "second test window")

    def wait(test, label, *, counted=True):
        end = time.monotonic() + 3
        while True:
            state = read()
            if test(state):
                print("PASS" if counted else "FIXTURE", label, flush=True)
                stats["checks"] += int(counted)
                return
            if time.monotonic() > end:
                raise AssertionError(f"{label}: {state}")
            time.sleep(0.025)

    def move(x, y):
        active(a)
        need(
            (x, y) in (tuple(snap["button"]), tuple(snap["list"])) and win.window_at((x, y)) == a,
            "point outside app",
        )
        point[0] = (x, y)
        return True

    def client(x, y):
        xy = w.POINT(x, y)
        need(convert(a, c.byref(xy)), "target point")
        return xy.x, xy.y

    def pair(x, y):
        return (x & 65535) | ((y & 65535) << 16)

    def deliver(n, items, size):
        need(n == len(items) and size == c.sizeof(win.Input), "invalid INPUT buffer")
        # Translate only the tested native INPUT packets into targeted window
        # messages, never SendInput. No shell or global shortcuts allowed.
        active(a)
        for item in items:
            if item.type == 1:
                k = item.value.k
                need(k.vk in (9, 16, 17, 33, 34, 35, 36, 39, 74, 84), "unexpected key")
                up = bool(k.flags & 2)
                msg = 0x101 if up else 0x100
                arg = k.vk
                data = 1 | (scan(k.vk, 0) << 16) | ((k.flags & 1) << 24) | (0xC0000000 if up else 0)
            else:
                m = item.value.m
                need(item.type == 0 and win.window_at(point[0]) == a, "invalid mouse target")
                if m.flags == 0x800:
                    msg, arg, data = 0x20A, m.data << 16 & 0xFFFFFFFF, pair(*point[0])
                else:
                    need(m.flags in (2, 4), "unexpected mouse packet")
                    msg, arg, data = (
                        0x201 if m.flags == 2 else 0x202,
                        int(m.flags == 2),
                        pair(*client(*point[0])),
                    )
            active(a)
            need(post(a, msg, arg, data), "PostMessage failed")
        return n

    # A high-integrity Wine Python must be rejected by the production policy.
    # Substitute only the PID-checked fixture identity, never a general allow rule.
    proc = win.open_proc(0x1000, False, child.pid)
    need(proc, "fixture handle")
    try:
        level = win.integrity(proc)
        born = w.FILETIME()
        need(win.proc_times(proc, c.byref(born), *[c.byref(w.FILETIME()) for _ in range(3)]), "fixture time")
        created = (born.dwHighDateTime << 32) | born.dwLowDateTime
    finally:
        win.close(proc)
    identify = win.identify
    high = level is not None and level >= 0x3000
    stats["wine_high_integrity_fixture"] = high
    if high:
        need(
            stats["wine"] and identify(a) is None and identify(b) is None,
            "expected Wine elevated exclusion",
        )

    need(created and level is not None, "missing process identity")

    def target(hwnd):
        if not belongs(hwnd):
            return None
        return win.Identity(hwnd, child.pid, created) if high else identify(hwnd)

    def plan(text, xy=None, destination=None):
        active(a)
        cmd = parse(text)
        need(cmd and cmd.kind in ("key", "window", "scroll", "click"), "parser")
        if xy:
            need(win.window_at(xy) == a, "outside test surface")
        return win.plan(cmd, win.stamp(), point=xy, chosen=target(destination) if destination else None)

    def action(text, test, xy=None):
        p = plan(text, xy)
        accepted = []
        win.execute(p, stop, lambda: accepted.append(True))
        need(accepted == [True], "action was not accepted exactly once")
        wait(lambda state: state["content"] == ["Example", "Change"] and test(state), text)
        active(a)

    def incomplete(accepted_prefix):
        # Interrupt Ctrl+J before J-down. A short write must post only the
        # release packets afterwards. Confirm what reached the other process.
        active(a)
        baseline = read()
        token = baseline["barrier"] + 1
        calls = []
        accepted = []

        def short_write(n, items, size):
            calls.append([(item.value.k.vk, item.value.k.flags) for item in items])
            if len(calls) == 1:
                need(calls[0] == [(17, 0), (74, 0), (74, 2), (17, 2)], "unexpected downloads shortcut")
                return deliver(1, items[:1], size) if accepted_prefix else 0
            need(accepted_prefix == 1 and len(calls) == 2 and calls[1] == [(17, 2)], "unexpected retry")
            return deliver(n, items, size)

        with patch.object(win, "send", short_write):
            try:
                win.execute(plan("Where are my browser downloads"), stop, lambda: accepted.append(True))
            except UserError as exc:
                need("Windows blocked some input" in str(exc), "wrong refusal cause")
            else:
                raise AssertionError("accepted a blocked or partial shortcut")
        need(len(calls) == 1 + accepted_prefix and not accepted, "missing cleanup or false acceptance")
        active(a)
        need(post(a, 0x8021, token, 0), "queue marker")
        expected = baseline["packets"] + ([[17, False], [17, True]] if accepted_prefix else [])
        wait(
            lambda state: (
                state["barrier"] == token
                and state["packets"] == expected
                and state["modifiers_released"]
                and all(
                    state[key] == baseline[key]
                    for key in ("count", "tab", "tab_title", "first", "cursor", "content")
                )
            ),
            "partial shortcut released" if accepted_prefix else "blocked shortcut sent nothing",
        )
        stats["partial_cleanup" if accepted_prefix else "blocked_send"] = True

    with patch.multiple(win, identify=target, send=deliver, move_mouse=move, pointer=lambda: point[0]):
        need(not win.browser(a), "synthetic app is not a browser")
        try:
            plan("open a new tab")
        except UserError:
            stats["nonbrowser_rejected"] = True
        else:
            raise AssertionError("browser-only shortcut leaked")
        with patch.object(win, "browser", lambda hwnd: hwnd == a and belongs(hwnd)):
            incomplete(0)
            incomplete(1)
            action("open a new tab", lambda s: s["count"] == 3 and s["tab"] == 2)
            action("תעבור לטאב הבא", lambda s: s["tab"] == 0)
            action("switch to previous tab", lambda s: s["tab"] == 2)
            action(
                "תראה לי את ה-downloads בדפדפן",
                lambda s: s["count"] == 4 and s["tab"] == 3 and s["tab_title"] == "Downloads",
            )
        action("Go to end of line", lambda s: s["first"] and s["cursor"] == 7)
        action("תחילת השורה", lambda s: s["first"] and s["cursor"] == 0)
        action("press right", lambda s: s["first"] and s["cursor"] == 1)
        action("press tab", lambda s: s["second"] and not s["first"])
        action("shift tab", lambda s: s["first"] and not s["second"])
        action("next field", lambda s: s["second"])
        action("go to next field", lambda s: s["list_focus"] and s["selected"] == 0)
        # Some Qt styles page to the last visible row before scrolling.
        action("תמשיך לעמוד הבא", lambda s: s["list_focus"] and s["selected"] > 1)
        page = read()["selected"]
        action("next page", lambda s: s["list_focus"] and s["selected"] > page + 1 and s["top"] > 0)
        later = read()["selected"]
        action("go to previous page", lambda s: s["list_focus"] and 0 < s["selected"] < later - 1)
        action("press home", lambda s: s["list_focus"] and s["selected"] == 0 and s["top"] == 0)
        action("jump back one input", lambda s: s["second"] and not s["list_focus"])
        action("scroll down", lambda s: s["top"] > 0, tuple(snap["list"]))
        action("click here", lambda s: s["clicked"], tuple(snap["button"]))
        stale = plan("press tab")
        switch = plan("switch to window 2", destination=b)
        try:
            win.execute(switch, stop)
            switched = True
        except UserError as exc:
            if not high or not stats["wine"] or "Windows refused focus" not in str(exc):
                raise
            # Wine may deny cross-process activation on a hidden desktop. Ask
            # our own child to steal focus so the negative test is still real.
            active(a)
            switched = False
            print("Wine denied cross-process activation; requesting child focus change.")
            need(post(a, 0x8020, 0, 0), "focus change request")
        wait(
            lambda s: s["active"] == s["front"] == b,
            "native focus change" if switched else "child-induced focus change (Wine only)",
            counted=switched,
        )
        active(b)
        stats["native_switch"] = switched
        stats["activation"] = dict(attempted=1, successful=int(switched), wine_fallback=int(not switched))
        try:
            win.execute(stale, stop)
        except UserError:
            active(b)
            stats["checks"] += 1
            print("PASS stale plan blocked before delivery")
        else:
            raise AssertionError("stale window accepted")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        stats["failures"] += 1
        raise
    finally:
        if "--fixture" not in sys.argv:
            print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)
