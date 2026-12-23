"""Fail-closed Windows input checks using synthetic identities and intercepted OS calls."""

import ctypes as c
import os
import threading
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import start

start.prepare()
from offline import UserError, launch, windows
from offline import voice_win as v
from offline.policy import COUNTS
from offline.voice_commands import Box, Command

COUNTS.install()
TARGET = v.Identity(101, 102, 103)
ORIGIN = (100, 101, (-344, 750))
POINT = (-142, 522)


class FakeWindows(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.calls = (COUNTS.lookups, COUNTS.external_attempts)
        self.stop = threading.Event()
        for name, value in (
            ("front", 100),
            ("held", False),
            ("window_at", 101),
            ("stamp", ORIGIN),
            ("identify", TARGET),
            ("title", "Draft"),
            ("visible", True),
            ("pointer", POINT),
            ("metrics", 0),
            ("move_mouse", True),
            ("is_minimized", False),
            ("password", False),
            ("field_id", b"fixture"),
            ("executable", "notepad.exe"),
            ("activate", True),
            ("restore", True),
            ("send", 0),
        ):
            setattr(self, name, self.stack.enter_context(patch.object(v, name, return_value=value)))
        self.posted = []

        def intercept(count, items, size):
            self.assertEqual(size, c.sizeof(v.Input))
            self.posted.extend(items)
            return count

        self.send.side_effect = intercept

    def tearDown(self):
        self.assertEqual(self.calls, (COUNTS.lookups, COUNTS.external_attempts))

    def test_click_uses_logical_button_and_correct_negative_point(self):
        for key, swapped, want in (
            ("click", 0, [2, 4]),
            ("click", 1, [8, 16]),
            ("right", 1, [2, 4]),
            ("double", 0, [2, 4, 2, 4]),
        ):
            p = v.Plan(Command(key), ORIGIN, TARGET, POINT, "Draft")
            self.move_mouse.reset_mock()
            self.metrics.return_value = swapped
            self.stamp.side_effect = lambda: (*ORIGIN[:2], POINT) if self.move_mouse.called else ORIGIN
            self.posted.clear()
            v.execute(p, self.stop)
            self.move_mouse.assert_called_with(*POINT)
            self.metrics.assert_called_with(23)
            self.assertEqual([x.value.m.flags for x in self.posted], want)

    def test_firefox_adjacent_tabs_ignore_recently_used_order(self):
        self.identify.side_effect = lambda hwnd: v.Identity(hwnd, TARGET.pid, TARGET.created)
        for image, next_keys, previous_keys in (
            ("firefox.exe", (17, 34), (17, 33)),
            ("chrome.exe", (17, 9), (17, 16, 9)),
        ):
            self.executable.return_value = image
            for name, keys in (("next tab", next_keys), ("previous tab", previous_keys)):
                self.posted.clear()
                v.execute(v.plan(Command("key", name), ORIGIN), self.stop)
                self.assertEqual([packet.value.k.vk for packet in self.posted], [*keys, *reversed(keys)])
                self.assertEqual(
                    [bool(packet.value.k.flags & 2) for packet in self.posted],
                    [False] * len(keys) + [True] * len(keys),
                )

    def test_target_changes_between_move_and_down(self):
        p = v.Plan(Command("click"), ORIGIN, TARGET, POINT, "Draft")
        self.stamp.side_effect = lambda: (*ORIGIN[:2], POINT) if self.move_mouse.called else ORIGIN
        self.window_at.side_effect = [101, 202]
        with self.assertRaisesRegex(UserError, "window under"):
            v.execute(p, self.stop)
        self.send.assert_not_called()

    def test_focus_changes_during_last_password_query(self):
        p = v.Plan(Command("type", "abc"), ORIGIN, TARGET, None, "Draft", b"fixture")

        def inspect(hwnd):
            if self.field_id.called:
                self.stamp.return_value = (777, 778, ORIGIN[2])
            return False

        self.password.side_effect = inspect
        with self.assertRaisesRegex(UserError, "target changed"):
            v.execute(p, self.stop)
        self.send.assert_not_called()

    def test_focus_changes_during_mouse_mapping_query(self):
        p = v.Plan(Command("click", "5"), ORIGIN, TARGET, POINT, "Draft")

        def mapping(index):
            self.stamp.return_value = (777, 778, POINT)
            return 0

        def move(*args):
            self.stamp.return_value = (*ORIGIN[:2], POINT)
            return True

        self.move_mouse.side_effect = move
        self.metrics.side_effect = mapping
        with self.assertRaisesRegex(UserError, "target changed"):
            v.execute(p, self.stop)
        self.send.assert_not_called()

    def test_typing_pins_the_full_title_including_dirty_transitions(self):
        common = "Shared prefix " * 30
        clean = common + "A"
        for app, marker in (("notepad.exe", "*"), ("notepad++.exe", "*"), ("code.exe", "● ")):
            dirty = marker + clean
            for second, third, count in (
                (clean, clean, 3),
                (dirty, dirty, 3),
                (dirty, clean, 2),
                (dirty, marker + dirty, 2),
                (common + "B", clean, 1),
                (marker + common + "B", clean, 1),
            ):
                with self.subTest(app=app, count=count, second=second, third=third):
                    self.posted.clear()
                    titles = clean, second, third
                    self.title.side_effect = lambda _, seq=titles: seq[len(self.posted) // 2]
                    p = v.Plan(Command("type", "abc"), ORIGIN, TARGET, None, clean, b"fixture", application=app)
                    if count == 3:
                        v.execute(p, self.stop)
                    else:
                        with self.assertRaisesRegex(UserError, "target changed"):
                            v.execute(p, self.stop)
                    self.assertEqual(len(self.posted), 2 * count)
        self.posted.clear()
        self.title.side_effect = lambda _: "*" + clean if self.posted else clean
        p = v.Plan(Command("type", "abc"), ORIGIN, TARGET, None, clean, b"fixture", application="chrome.exe")
        with self.assertRaisesRegex(UserError, "target changed"):
            v.execute(p, self.stop)
        self.assertEqual(len(self.posted), 2)

    def test_window_scan_never_treats_partial_results_as_complete(self):
        def scan(visit, flags):
            return all(visit(h, flags) for h in range(1, 22))

        self.identify.side_effect = lambda h: v.Identity(h, 22, 33)
        self.title.side_effect = lambda item: "Editor" if item.hwnd in (2, 21) else "Other"
        with (
            patch.object(v, "enum_proc", lambda visit: visit),
            patch.object(v, "enum", side_effect=scan) as enum,
            patch.object(v, "get_style", return_value=0),
            patch.object(v, "label", return_value="visible"),
        ):
            self.assertEqual([i.hwnd for i, name in v.list_windows() if name == "Editor"], [2, 21])
            self.title.side_effect = UserError("Window vanished")
            with self.assertRaisesRegex(UserError, "finish checking"):
                v.list_windows()
            enum.side_effect = None
            enum.return_value = False
            with self.assertRaises(UserError):
                v.list_windows()

    def test_typing_stops_in_flight(self):
        p = v.Plan(Command("type", "abcdefgh"), ORIGIN, TARGET, None, "Draft", b"fixture")

        def write(ch):
            if ch == "b":
                self.stop.set()

        with patch.object(v, "character", side_effect=write) as fn:
            with self.assertRaisesRegex(UserError, "Stopped"):
                v.execute(p, self.stop)
            self.assertEqual([call.args[0] for call in fn.call_args_list], ["a", "b"])

    def test_typing_stops_after_focus_changes_in_flight(self):
        p = v.Plan(Command("type", "abcdefgh"), ORIGIN, TARGET, None, "Draft", b"fixture")
        written = []

        def write(ch):
            written.append(ch)
            if ch == "b":
                self.stamp.return_value = (ORIGIN[0], 777, ORIGIN[2])

        with (
            patch.object(v, "character", side_effect=write),
            self.assertRaisesRegex(UserError, "target changed"),
        ):
            v.execute(p, self.stop)
        self.assertEqual(written, ["a", "b"])
        self.assertFalse(self.stop.is_set())
        self.send.assert_not_called()

    def test_refuse_missing_or_changed_field_and_password(self):
        for command in (Command("type", "abc"), Command("key", "paste")):
            for saved, current in ((b"", b"fixture"), (b"fixture", b""), (b"fixture", b"other")):
                with self.subTest(command=command, saved=saved, current=current):
                    p = v.Plan(command, ORIGIN, TARGET, None, "Draft", saved)
                    self.field_id.return_value = current
                    with self.assertRaisesRegex(UserError, "field changed"):
                        v.execute(p, self.stop)
            with self.subTest(command=command, password=True):
                # Type checks password directly, paste goes through the field verifier.
                self.password.return_value = True
                self.field_id.side_effect = UserError("Password field. Typing refused.")
                self.field_id.reset_mock()
                with self.assertRaisesRegex(UserError, "Password"):
                    v.execute(p, self.stop)
                if command.kind == "key":
                    self.field_id.assert_called_once_with(TARGET)
                else:
                    self.field_id.assert_not_called()
                self.password.return_value = False
                self.field_id.side_effect = None
        self.send.assert_not_called()

    def test_field_watchdog_progress_and_hard_limit(self):
        # No worker is started. Advance the same monotonic clock used by the
        # blocking-read watchdog and by the synchronous late-response check.
        clock = SimpleNamespace(now=0.0)
        clock.perf_counter = lambda: clock.now
        child = MagicMock()
        with patch.object(v, "time", clock):
            watch = v.FieldWatchdog(child)
            for number in range(1, 161):
                clock.now = number / 10
                watch.check(progress=True)
            self.assertEqual(clock.now, 16)
            watch.cancel()
            clock.now = 100
            watch.watch()
            child.kill.assert_not_called()

            watch = v.FieldWatchdog(child)
            for number in range(1, 150):
                clock.now = 100 + number / 5
                watch.check(progress=True)
            clock.now = 130
            with self.assertRaisesRegex(UserError, "partial text"):
                watch.check(progress=True)
            watch.watch()
            child.kill.assert_called_once_with()
            watch.cancel()

    def test_field_watchdog_idle_deadline(self):
        child = MagicMock()
        clock = SimpleNamespace(now=0.0)
        clock.perf_counter = lambda: clock.now
        with patch.object(v, "time", clock):
            watch = v.FieldWatchdog(child)
            clock.now = 2.0
            watch.check(progress=True)
            clock.now = 2.5

            def advance(seconds):
                self.assertEqual(seconds, 2.0)
                clock.now += seconds

            with patch.object(watch.closed, "wait", side_effect=advance):
                watch.watch()
            self.assertEqual(clock.now, 4.5)
            child.kill.assert_called_once_with()
            with self.assertRaisesRegex(UserError, "partial text"):
                watch.check(progress=True)
            watch.cancel()

    def test_windows_incomplete_batch_releases_keys(self):
        release = [(90, 2), (17, 2)]
        full = [(17, 0), (90, 0), *release]
        for accepted in range(5):
            with self.subTest(accepted=accepted):
                self.send.reset_mock()
                self.send.side_effect = [accepted, 1, 1]
                if accepted == 4:
                    v.chord("undo")
                else:
                    with self.assertRaisesRegex(UserError, "blocked"):
                        v.chord("undo")
                expected = [full]
                if accepted == 2:
                    expected.append([(90, 2)])
                if accepted in (1, 2, 3):
                    expected.append([(17, 2)])
                self.assertEqual(len(self.send.call_args_list), len(expected))
                for call, keys in zip(self.send.call_args_list, expected, strict=True):
                    count, items, size = call.args
                    self.assertEqual((count, size), (len(keys), c.sizeof(v.Input)))
                    self.assertTrue(all(item.type == 1 for item in items))
                    self.assertEqual([(i.value.k.vk, i.value.k.flags) for i in items], keys)

    def test_stale_target_modifiers_and_renamed_window(self):
        p = v.Plan(Command("key", "enter"), ORIGIN, TARGET, None, "Draft", b"fixture")
        v.execute(p, self.stop)
        self.field_id.assert_called_once_with(TARGET, control=True)
        self.assertEqual([(i.value.k.vk, i.value.k.flags) for i in self.posted], [(13, 0), (13, 2)])
        self.send.reset_mock()
        for fn, value, reason in (
            (self.held, True, "Release"),
            (self.identify, v.Identity(101, 102, 209), "target changed"),
            (self.title, "Other", "target changed"),
            (self.stamp, (44, 45, POINT), "target changed"),
            (self.field_id, b"elsewhere", "field changed"),
        ):
            with self.subTest(value=value):
                prev = fn.return_value
                fn.return_value = value
                with self.assertRaisesRegex(UserError, reason):
                    v.execute(p, self.stop)
                fn.return_value = prev
        self.send.assert_not_called()

    def test_shell_windows_never_replace_an_explorer_folder(self):
        # Intercept both DLLs including EnumWindows itself. The fake shell
        # and the two visible folders all belong to one process.
        user, kernel = MagicMock(), MagicMock()
        classes = {1: "Progman", 2: "WorkerW", 3: "Shell_TrayWnd", 4: "CabinetWClass", 5: "ExploreWClass"}

        def enumerate_windows(add, unused):
            return all(add(hwnd, 0) for hwnd in classes)

        def read_class(hwnd, buf, size):
            buf.value = classes[hwnd]
            return len(buf.value)

        def read_pid(hwnd, out):
            c.cast(out, c.POINTER(v.w.DWORD)).contents.value = TARGET.pid
            return 1

        def image_name(process, flags, buf, size):
            buf.value = r"C:\Windows\explorer.exe"
            return True

        user.EnumWindows.side_effect = enumerate_windows
        user.IsIconic.return_value = False
        user.GetClassNameW.side_effect = read_class
        user.GetWindowThreadProcessId.side_effect = read_pid
        kernel.QueryFullProcessImageNameW.side_effect = image_name
        with (
            patch.object(windows, "os", SimpleNamespace(name="nt", getpid=lambda: 999)),
            patch.object(c, "WinDLL", side_effect={"user32": user, "kernel32": kernel}.__getitem__),
        ):
            self.assertEqual(windows.windows_by_name(), [("explorer.exe", i, TARGET.pid) for i in (4, 5)])

    def test_duplicate_windows_are_ambiguous_even_inside_one_process(self):
        first = ("Notepad.exe", TARGET.hwnd, TARGET.pid)
        with patch.object(windows, "windows_by_name", return_value=[first]) as listing:
            self.assertEqual(windows.select_window("notepad"), TARGET)
            for pid in (TARGET.pid, TARGET.pid + 1):
                listing.return_value = [first, ("NOTEPAD.EXE", 900, pid)]
                self.assertEqual(windows.visible_apps(), ["Notepad.exe"])
                with self.assertRaisesRegex(UserError, "More than one"):
                    windows.select_window("notepad.exe")
            listing.return_value = [("Notepad.exe", TARGET.hwnd, TARGET.pid + 1)]
            with self.assertRaises(UserError):
                windows.select_window("notepad")

    def page_fixture(self):
        self.browser = v.Identity(100, 102, 103)
        self.identify.return_value = self.browser
        self.executable.return_value = "msedge.exe"
        self.enterContext(patch.object(v.subprocess, "CREATE_NO_WINDOW", 0, create=True))
        self.probe = self.enterContext(patch.object(v.subprocess, "run"))
        self.start = self.enterContext(patch.object(launch, "start"))
        self.enterContext(patch.object(launch, "program", return_value="chrome.exe"))
        self.enterContext(patch.object(launch, "saved_site", side_effect=AssertionError))
        self.url = "https://example.invalid/Guide"
        self.payload = b"0000002f00000009\n" + self.url.encode()
        self.probe.return_value = SimpleNamespace(returncode=0, stdout=self.payload)

    def test_page_plan_targets_browser_root_and_rechecks_before_launch(self):
        self.page_fixture()
        plan = v.plan(Command("current_page"), ORIGIN)
        self.assertEqual(plan.target, self.browser)
        self.assertEqual(plan.command, Command("current_page", self.url))
        self.assertEqual(plan.field, b"0000002f00000009")
        self.assertEqual(plan.application, "msedge.exe")
        self.start.assert_not_called()
        accepted = MagicMock()
        v.execute(plan, self.stop, accepted)
        accepted.assert_called_once_with()
        self.assertEqual(self.probe.call_count, 2)
        for call in self.probe.call_args_list:
            self.assertEqual(call.args[0][1:], ["--nova-check-focus", "102", "page", "100"])
            self.assertNotIn(self.url, str(call.args))
        self.start.assert_called_once_with("chrome.exe", self.url, self.stop)
        self.send.assert_not_called()

    def test_page_change_or_document_replacement_never_launches(self):
        self.page_fixture()
        plan = v.plan(Command("current_page"), ORIGIN)
        for output in (
            self.payload.lower(),
            self.payload.replace(b"2f", b"3a"),
            self.payload + b"?q=abcd",
            b"address",
            b"00000000\nhttps://example.invalid/\xff",
            b"",
        ):
            with self.subTest(output=output), self.assertRaises(UserError):
                self.probe.return_value = SimpleNamespace(returncode=0, stdout=output)
                v.execute(plan, self.stop)
        self.probe.return_value = SimpleNamespace(returncode=6, stdout=self.payload)
        with self.assertRaises(UserError):
            v.execute(plan, self.stop)
        self.probe.side_effect = v.subprocess.TimeoutExpired("helper", 2.5)
        with self.assertRaises(UserError):
            v.execute(plan, self.stop)
        self.start.assert_not_called()
        self.send.assert_not_called()

    def test_page_probe_refuses_nonbrowser_or_preset_destination(self):
        self.page_fixture()
        self.executable.return_value = "notepad.exe"
        for command in (Command("current_page"), Command("current_page", self.url)):
            with self.assertRaises(UserError):
                v.plan(command, ORIGIN)
        self.probe.assert_not_called()
        self.start.assert_not_called()

    def test_page_switch_during_review_or_probe_cancels_launch(self):
        self.page_fixture()
        plan = v.plan(Command("current_page"), ORIGIN)
        self.identify.return_value = v.Identity(100, 102, 104)
        with self.assertRaises(UserError):
            v.execute(plan, self.stop)
        self.identify.return_value = self.browser

        def change(*args, **kwargs):
            self.stamp.return_value = (222, 222, POINT)
            return SimpleNamespace(returncode=0, stdout=self.payload)

        self.probe.side_effect = change
        with self.assertRaises(UserError):
            v.execute(plan, self.stop)
        self.stamp.return_value = ORIGIN
        self.probe.side_effect = None
        self.stop.set()
        with self.assertRaises(UserError):
            v.execute(plan, self.stop)
        self.start.assert_not_called()
        self.send.assert_not_called()

    def test_no_foreground_takeover_from_unrelated_process(self):
        def owner(pid):
            def check(hwnd, out):
                c.cast(out, c.POINTER(v.w.DWORD)).contents.value = pid
                return 2

            return check

        with patch.object(v, "get_thread", side_effect=owner(os.getpid() + 41)):
            with self.assertRaisesRegex(UserError, "not in front"):
                windows.ensure_foreground(TARGET, allow_activation=True)
        self.activate.assert_not_called()
        with patch.object(v, "get_thread", side_effect=owner(os.getpid())):
            self.front.side_effect = [100, 101]
            windows.ensure_foreground(TARGET, allow_activation=True)
        self.activate.assert_called_once_with(101)
        self.is_minimized.return_value = True
        with self.assertRaisesRegex(UserError, "minimized"):
            windows.ensure_foreground(TARGET)

    def test_foreground_owned_dialog_never_inherits_approval(self):
        dialog = v.Identity(811, TARGET.pid, TARGET.created)
        self.front.return_value = dialog.hwnd
        with patch.object(v, "get_parent", return_value=TARGET.hwnd) as root:
            self.identify.side_effect = lambda h: dialog if h == 811 else TARGET
            with self.assertRaisesRegex(UserError, "not in front"):
                windows.ensure_foreground(TARGET)
            root.assert_not_called()
            root.return_value = 999
            with self.assertRaises(UserError):
                windows.ensure_foreground(TARGET)
            root.return_value = TARGET.hwnd
            dialog = v.Identity(811, TARGET.pid, TARGET.created + 9)
            with self.assertRaises(UserError):
                windows.ensure_foreground(TARGET)
        self.activate.assert_not_called()

    def test_negative_display_and_scale(self):
        def info(handle, ptr):
            rect = c.cast(ptr, c.POINTER(v.MonitorInfo)).contents.area
            rect.left, rect.top, rect.right, rect.bottom = -2560, -171, 0, 1269
            return True

        screen = SimpleNamespace(geometry=lambda: SimpleNamespace(x=lambda: -2560, y=lambda: -171))
        with patch.object(v, "monitor_at", return_value=5), patch.object(v, "monitor_info", side_effect=info):
            self.assertEqual(v.screen_rect(screen), Box(-2560, -171, 2560, 1440))
            with self.assertRaises(UserError):
                v.screen_rect(
                    SimpleNamespace(geometry=lambda: SimpleNamespace(x=lambda: -2559, y=lambda: -171))
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
