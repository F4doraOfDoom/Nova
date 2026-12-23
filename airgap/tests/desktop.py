"""Opt-in integration test. Interacts only with the packaged FreefallTestPad child process."""

import asyncio
import ctypes as ct
import os
import subprocess
import sys
import threading
import time
import unittest
from ctypes import wintypes as w
from unittest.mock import patch

from offline import RUNTIME, UserError
from offline.checks import desktop_check
from offline.policy import COUNTS, Settings
from offline.session import Task, run

COUNTS.install()
NAME = "FreefallTestPad.exe"


NATIVE = "--windows" in sys.argv


def pad_identity(child, hwnd, native):
    """Verify this still-live Popen child, using its original process handle."""
    from offline import voice_win as win

    proc = int(child._handle)  # CPython Windows process handle, never reopened by PID
    pid = w.DWORD()
    size = w.DWORD(32768)
    image = ct.create_unicode_buffer(size.value)
    born = w.FILETIME()
    if not (
        child.poll() is None
        and win.get_thread(hwnd, ct.byref(pid))
        and pid.value == child.pid
        and win.process_image(proc, 0, image, ct.byref(size))
        and os.path.normcase(image.value) == os.path.normcase(str(RUNTIME / NAME))
        and win.proc_times(proc, ct.byref(born), *[ct.byref(w.FILETIME()) for _ in range(3)])
        and child.poll() is None
    ):
        raise AssertionError("Cannot verify the disposable test pad")
    identity = win.Identity(hwnd, child.pid, born.dwHighDateTime << 32 | born.dwLowDateTime)
    level = win.integrity(proc)
    if not identity.created or level is None:
        raise AssertionError("Missing creation time or integrity level")
    if level >= 0x3000:
        if native or not hasattr(ct.WinDLL("ntdll"), "wine_get_version"):
            raise AssertionError("Use a standard-user desktop for native Windows tests")
        return identity, True
    return identity, False


def verify_pad(child, hwnd, native):
    from offline import voice_win as win
    from offline import windows

    identity, high = pad_identity(child, hwnd, native)
    if high:
        if win.identify(hwnd) is not None:
            raise AssertionError("Production policy accepted an elevated process")
        try:
            windows.select_window(NAME)
        except UserError as error:
            if "standard-user" not in str(error):
                raise
        else:
            raise AssertionError("Elevated test pad was selectable")
        print("Wine high-integrity refusal verified. Using a test-only child binding.")
    elif win.identify(hwnd) != identity:
        raise AssertionError("Test pad identity mismatch")
    return identity, high


def find_window():
    user = ct.WinDLL("user32")
    user.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    user.FindWindowW.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]
    user.GetDlgItem.argtypes = [w.HWND, ct.c_int]
    user.GetDlgItem.restype = w.HWND
    user.SendMessageTimeoutW.argtypes = [
        w.HWND,
        w.UINT,
        w.WPARAM,
        w.LPARAM,
        w.UINT,
        w.UINT,
        ct.POINTER(ct.c_size_t),
    ]
    hwnd = user.FindWindowW("FreefallTestWindow", "Freefall desktop check")
    pid = w.DWORD()
    if hwnd:
        user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    return user, hwnd, pid.value


class Desktop(unittest.TestCase):
    def setUp(self):
        self.assertEqual(find_window()[2], 0, "Close the existing test window before this check.")
        self.counters = (COUNTS.lookups, COUNTS.external_attempts)

        # desktop_check creates its own Popen. Capture just this launch so
        # the Wine adapter cannot adopt an unrelated window with the same name.
        if not NATIVE and hasattr(ct.WinDLL("ntdll"), "wine_get_version"):
            launch = subprocess.Popen

            def start_pad(args, *rest, **kwargs):
                if args != [str(RUNTIME / NAME), "--check-window"]:
                    return launch(args, *rest, **kwargs)
                child = launch(args, *rest, **kwargs)
                try:
                    self.bind_wine_pad(child)
                except BaseException:
                    if child.poll() is None:
                        child.terminate()
                    child.wait(timeout=5)
                    raise
                return child

            self.enterContext(patch.object(subprocess, "Popen", start_pad))

    def bind_wine_pad(self, child):
        from offline import voice_win as win

        deadline = time.monotonic() + 8
        while find_window()[2] != child.pid and child.poll() is None and time.monotonic() < deadline:
            time.sleep(0.04)
        _, hwnd, pid = find_window()
        self.assertEqual(pid, child.pid)
        identity, high = verify_pad(child, hwnd, NATIVE)
        if not high:
            return

        def identify(candidate):
            if candidate != hwnd or child.poll() is not None or find_window()[1:] != (hwnd, child.pid):
                return None
            if pad_identity(child, hwnd, NATIVE) != (identity, True):
                return None
            return identity

        self.enterContext(patch.object(win, "identify", identify))
        self.assertIsNone(win.identify(None))
        self.assertEqual(win.identify(hwnd), identity)

    def tearDown(self):
        self.assertEqual(self.counters, (COUNTS.lookups, COUNTS.external_attempts))

    def fixture(self):
        child = subprocess.Popen([str(RUNTIME / NAME), "--check-window"], cwd=str(RUNTIME))

        def close():
            if child.poll() is None:
                child.terminate()
            child.wait(timeout=5)

        self.addCleanup(close)
        deadline = time.monotonic() + 8
        while not find_window()[2] and time.monotonic() < deadline:
            time.sleep(0.04)
        time.sleep(0.55)
        self.pid = child.pid
        self.assertEqual(find_window()[2], self.pid)
        self.assertIsNone(child.poll())
        return child

    def text(self):
        user, hwnd, pid = find_window()
        self.assertEqual(pid, self.pid)
        edit = user.GetDlgItem(hwnd, 2)
        self.assertTrue(edit)
        buf = ct.create_unicode_buffer(128)
        output = ct.c_size_t()
        self.assertTrue(
            user.SendMessageTimeoutW(edit, 0x000D, 128, ct.addressof(buf), 2, 1000, ct.byref(output))
        )
        return buf.value

    def invoke(self, mode, review=None, *, phrase="Hello from test"):
        self.assertEqual(self.pid, find_window()[2])
        task = Task('type "' + phrase + '"', NAME, mode, accepted=True)
        return asyncio.run(run(Settings(), "", task, review=review))

    def test_exact_builtin_text(self):
        self.assertIn("passed", desktop_check(print, threading.Event()))

    def test_exact_prefix_cannot_mask_later_typing_or_early_close(self):
        for later in (("OfflineOK!",), ("",), ("OfflineOK!", "OfflineOK"), ()):
            with self.subTest(later=later):
                child = self.fixture()
                user, hwnd, pid = find_window()
                self.assertEqual(child.pid, pid)
                pad_identity(child, hwnd, NATIVE)
                edit = user.GetDlgItem(hwnd, 2)
                self.assertTrue(edit)
                result = ct.c_size_t()
                for text in ("OfflineOK", *later):
                    self.assertIsNone(child.poll())
                    self.assertEqual(find_window()[1:], (hwnd, pid))
                    buf = ct.create_unicode_buffer(text)
                    # WM_SETTEXT to the verified disposable child only.
                    self.assertTrue(
                        user.SendMessageTimeoutW(edit, 12, 0, ct.addressof(buf), 2, 1000, ct.byref(result))
                    )
                    self.assertNotEqual(result.value, 0)
                    self.assertEqual(self.text(), text)
                if not later:
                    self.assertEqual(find_window()[1:], (hwnd, pid))
                    self.assertTrue(user.SendMessageTimeoutW(hwnd, 16, 0, 0, 2, 1000, ct.byref(result)))
                self.assertEqual(child.wait(timeout=6), 7)
                self.assertFalse(find_window()[2])

    def test_preview_leaves_edit_empty(self):
        self.fixture()
        report = self.invoke("dry-run", phrase="Untouched")
        self.assertIn('type "Untouched"', report.commands)
        self.assertEqual(self.text(), "")

    def test_step_confirmation_without_ui_declines(self):
        self.fixture()
        with self.assertRaises(UserError):
            self.invoke("background")
        self.assertEqual(self.text(), "")

    def test_step_decline_leaves_edit_empty(self):
        self.fixture()
        requests = []

        async def decline(app, summary, reason):
            requests.append((app, summary))
            return False

        with self.assertRaises(UserError):
            self.invoke("background", decline)
        self.assertEqual(len(requests), 1)
        self.assertEqual(self.text(), "")

    def test_explicit_review_only_one_fixture_step(self):
        self.fixture()
        requests = []

        async def review(app, summary, reason):
            requests.append((app, summary, reason))
            return (
                len(requests) == 1
                and app == NAME
                and find_window()[2] == self.pid
                and summary == 'type "Hello from test" (the focused element is unknown)'
                and reason == "the focused element is unknown"
            )

        report = self.invoke("background", review)
        self.assertTrue(report.verified and report.finished)
        self.assertEqual(len(requests), 1)
        self.assertEqual(report.calls, 0)
        self.assertEqual(self.text(), "Hello from test")


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit("Run this script with the bundled Windows interpreter.")
    # A signed-in Windows desktop must support UI Automation and Windows Graphics Capture.
    if "--windows" in sys.argv:
        sys.argv.remove("--windows")
        for what in ("controls", "images"):
            print(what, desktop_check(print, threading.Event(), what))
    unittest.main(verbosity=2)
