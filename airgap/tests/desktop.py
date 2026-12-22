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

from offline import RUNTIME, UserError
from offline.checks import desktop_check
from offline.policy import POLICY, Settings
from offline.session import Task, run

POLICY.install()
NAME = "FreefallTestPad.exe"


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
        self.counters = (POLICY.lookups, POLICY.external_attempts, POLICY.denied)

    def tearDown(self):
        self.assertEqual(self.counters, (POLICY.lookups, POLICY.external_attempts, POLICY.denied))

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
