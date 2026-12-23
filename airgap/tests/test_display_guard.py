"""Synthetic displays and isolated transport. Never read a live session or send input."""

import ctypes as c
import importlib.util
import unittest
from ctypes import wintypes as w
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import start

start.prepare()
import offline
from offline import UserError
from offline.display_guard import CAPTURE, DISPLAY, MOVED, SESSION, DispatchStop, Guard, Windows

SCREENS = (
    ("primary", (0, 0, 1920, 1080), 1.0),
    ("left", (-2560, -170, 2048, 1152), 1.25),
    ("above", (0, -1080, 960, 540), 2.0),
)
POINT = (-1200, 50)
BAR = 0x123456789
TARGET = 0xABCDEF123


class Probe:
    def __init__(self, remote=False):
        self.remote = remote
        self.register = Mock(return_value=True)
        self.unregister = Mock()
        self.capture = Mock()
        self.rect = (-2560, -170, 2560, 1440)
        self.zoom = 120
        self.monitors = {
            (0, 0): (1, "A", True, (0, 0, 1920, 1080)),
            (-2560, -170): (2, "B", False, self.rect),
            (0, -1080): (3, "C", False, (0, -1080, 1920, 1080)),
        }

    def monitor(self, x, y):
        return self.monitors[x, y]

    def count(self):
        return len(self.monitors)

    def session(self):
        return self.remote

    def window_monitor(self, hwnd):
        return 2

    def bounds(self, hwnd):
        return self.rect

    def dpi(self, hwnd):
        return self.zoom


class Displays(unittest.TestCase):
    def test_local_and_live_remote(self):
        for remote in False, True:
            api = Probe(remote)
            guard = Guard(BAR, SCREENS, api=api)
            api.register.assert_called_once_with(BAR, 0)
            guard.check()
            api.capture.assert_not_called()
            guard.marker(TARGET, POINT)
            DispatchStop(guard, (TARGET, api.rect)).verify()
            self.assertEqual(api.capture.call_count, int(remote))
            guard.close()
            guard.close()
            api.unregister.assert_called_once_with(BAR)
            with self.assertRaises(UserError):
                guard.check()

    def test_registration_required_for_remote_and_cleaned_on_bad_layout(self):
        api = Probe()
        api.register.return_value = False
        Guard(BAR, SCREENS, api=api).close()
        api.unregister.assert_not_called()
        api.remote = True
        with self.assertRaisesRegex(UserError, SESSION):
            Guard(BAR, SCREENS, api=api)
        api.register.return_value = True
        with self.assertRaisesRegex(UserError, DISPLAY):
            Guard(BAR, SCREENS[:2], api=api)
        api.unregister.assert_called_once_with(BAR)

    def test_inconsistent_physical_monitor_or_display_change_is_sticky(self):
        for changed in (
            (2, "B", True, (-2560, -170, 2560, 1440)),
            (2, "B", False, (-2560, -170, 2048, 1152)),
            (2, "B", False, (-2560, -169, 2560, 1440)),
            (2, "New", False, (-2560, -170, 2560, 1440)),
            (1, "B", False, (-2560, -170, 2560, 1440)),
        ):
            with self.subTest(changed=changed):
                api = Probe()
                guard = Guard(BAR, SCREENS, api=api)
                with (
                    patch.dict(api.monitors, {(-2560, -170): changed}),
                    self.assertRaisesRegex(UserError, DISPLAY),
                ):
                    guard.check()
                with self.assertRaisesRegex(UserError, DISPLAY):
                    guard.check(dispatch=True)

    def test_gap_scale_and_displaced_overlay_rejected(self):
        for point, offset, dpi in (((-1, -171), 0, 120), (POINT, 0, 96), (POINT, 1, 120)):
            api = Probe()
            guard = Guard(BAR, SCREENS, api=api)
            api.rect = (-2560 + offset, -170, 2560, 1440)
            api.zoom = dpi
            with self.assertRaisesRegex(UserError, DISPLAY):
                guard.marker(TARGET, point)

    def test_scale_changes_before_qt_updates_screen_geometry(self):
        api = Probe()
        guard = Guard(BAR, SCREENS, api=api)
        cancel = DispatchStop(guard, None)
        cancel.verify()
        api.zoom = 144
        with self.assertRaisesRegex(UserError, DISPLAY):
            cancel.verify()
        api.zoom = 120
        self.assertTrue(cancel.is_set())
        with self.assertRaisesRegex(UserError, DISPLAY):
            guard.check()

    def test_rounded_logical_resolution(self):
        api = Probe()
        screens = (("A", (0, 0, 1365, 768), 1.5),)
        api.monitors = {(0, 0): (1, "A", True, (0, 0, 2048, 1152))}
        api.rect = (0, 0, 2047, 1152)
        api.zoom = 144
        guard = Guard(BAR, screens, api=api)
        guard.marker(TARGET, (100, 200))

    def test_same_geometry_reconnection_and_capture_loss(self):
        for message in (0x02B1, 0x007E):
            guard = Guard(BAR, SCREENS, api=Probe(True))
            guard.changed(0x312)
            guard.check()
            guard.changed(message)
            with self.assertRaises(UserError):
                guard.check(dispatch=True)
        api = Probe(True)
        guard = Guard(BAR, SCREENS, api=api)
        api.capture.side_effect = UserError(CAPTURE)
        with self.assertRaisesRegex(UserError, CAPTURE):
            guard.check(dispatch=True)
        api.capture.side_effect = None
        with self.assertRaisesRegex(UserError, CAPTURE):
            guard.check()

    def test_active_input_desktop_and_console_session(self):
        api = self.session_api()
        self.assertFalse(api.session())
        for name, value in (("console", 2), ("info", False), ("desktop", 0), ("awareness", 1)):
            with patch.object(api, name, return_value=value), self.assertRaises(UserError):
                api.session()
        api.info = lambda *_: True  # UOI_IO succeeded but the desktop is inactive.
        with self.assertRaisesRegex(UserError, SESSION):
            api.session()

    def session_api(self):
        api = Windows.__new__(Windows)
        api.win = SimpleNamespace(metrics=lambda _: 0)
        api.thread = lambda: 30
        api.desktop = lambda _: BAR
        api.context = lambda: BAR
        api.awareness = lambda _: 2
        api.console = lambda: 1
        api.number = 1

        def input_desktop(handle, code, ptr, size, _):
            self.assertEqual((handle, code), (BAR, 6))
            c.cast(ptr, c.POINTER(w.BOOL))[0] = 1
            return True

        api.info = input_desktop
        return api

    def test_connected_rdp_only_and_wts_storage_released(self):
        api = self.session_api()
        api.win.metrics = lambda _: 1
        state = c.c_int()
        api.free = Mock()

        def query(server, number, kind, ptr, size):
            self.assertEqual((server, number, kind), (None, 1, 8))
            c.cast(ptr, c.POINTER(c.c_void_p))[0] = c.addressof(state)
            c.cast(size, c.POINTER(w.DWORD))[0] = c.sizeof(state)
            return True

        api.query = query
        self.assertTrue(api.session())
        state.value = 4  # WTSDisconnected
        with self.assertRaisesRegex(UserError, SESSION):
            api.session()
        self.assertEqual(api.free.call_count, 2)
        api.query = lambda *_: False
        with self.assertRaisesRegex(UserError, SESSION):
            api.session()

    def test_remote_probe_refuses_covered_bar_blank_frame_and_capture_error(self):
        api = self.session_api()
        api.bounds = lambda _: (-1200, 15, 400, 110)
        api.win.window_at = lambda _: BAR
        api.win.get_parent = Mock(return_value=BAR)
        frame = Mock()
        frame.return_value.getbbox.return_value = (0, 0, 4, 4)
        with patch.dict(
            "sys.modules",
            {
                "offline.locator": SimpleNamespace(capture=frame),
                "offline.sight": SimpleNamespace(Region=lambda *rect: rect),
            },
        ):
            api.capture(BAR)
            frame.assert_called_once_with((-1002, 68, -998, 72))
            api.win.get_parent.return_value = TARGET
            with self.assertRaisesRegex(UserError, CAPTURE):
                api.capture(BAR)
            self.assertEqual(frame.call_count, 1)
            api.win.get_parent.return_value = BAR
            frame.return_value.getbbox.return_value = None
            with self.assertRaisesRegex(UserError, CAPTURE):
                api.capture(BAR)
            frame.side_effect = UserError("No frame")
            with self.assertRaises(UserError):
                api.capture(BAR)

    def test_dispatch_stops_after_hover_before_mouse_down(self):
        # Load an isolated copy with inert DLLs even on native Windows.
        spec = importlib.util.spec_from_file_location(
            "offline._display_test", Path(offline.__file__).with_name("voice_win.py")
        )
        win = importlib.util.module_from_spec(spec)
        with (
            patch.object(c, "WinDLL", create=True, side_effect=lambda *a, **kw: Mock()),
            patch.object(c, "WINFUNCTYPE", c.CFUNCTYPE, create=True),
            patch.object(w, "LONG", c.c_int32),
            patch.object(w, "DWORD", c.c_uint32),
        ):
            spec.loader.exec_module(win)
        target = win.Identity(TARGET, 3, 4)
        origin = (TARGET, TARGET, POINT)
        plan = win.Plan(win.Command("click"), origin, target, POINT, "Draft")
        probe = Probe(True)
        immediate = Guard(BAR, SCREENS, api=probe)
        for intent in (win.Command("move"), win.Command("scroll", "down")):
            approved = immediate.bind(win.Plan(intent, origin, target, POINT, "Draft"))
            previous = probe.rect
            probe.rect = (-2500, -170, 2560, 1440)
            self.assertIs(immediate.bind(approved), approved)
            with self.assertRaisesRegex(UserError, MOVED):
                DispatchStop(immediate, approved.point_bounds).verify()
            probe.rect = previous
        win.stamp = lambda: origin
        win.held = lambda _: False
        win.window_at = lambda _: TARGET
        win.visible = lambda _: True
        win.identify = lambda _: target
        win.title = lambda _: "Draft"
        win.metrics = lambda _: 0
        win.send = Mock(side_effect=lambda count, *_: count)
        for change, cause in (("session", "Stopped"), ("move", MOVED), ("capture", CAPTURE), ("none", "")):
            api = Probe(True)
            guard = Guard(BAR, SCREENS, api=api)
            cancel = DispatchStop(guard, (TARGET, api.rect))

            def hover(x, y, change=change, api=api, guard=guard):
                if change == "session":
                    guard.changed(0x02B1)
                elif change == "move":
                    api.rect = (-2559, -170, 2560, 1440)
                elif change == "capture":
                    api.capture.side_effect = UserError(CAPTURE)
                return True

            win.move_mouse = hover
            if cause:
                with self.assertRaisesRegex(UserError, cause):
                    win.execute(plan, cancel)
                win.send.assert_not_called()
            else:
                win.execute(plan, cancel)
                win.send.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
