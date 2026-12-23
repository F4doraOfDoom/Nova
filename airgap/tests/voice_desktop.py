"""Exercise the actual voice bar and grid on three virtual monitors. No microphone or system input."""

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()
from PySide6.QtCore import QCoreApplication, QEvent, QPoint
from PySide6.QtGui import QFontDatabase

from offline import RUNTIME, UserError
from offline.desktop_voice import displays
from offline.listener import Heard
from offline.timings import Timeline
from offline.ui import Window, application
from offline.voice_commands import Box, Command
from offline.voice_win import Plan

# Qt offscreen places screens by name. The primary is first. Origins stay
# physical on Windows, even where Qt rounds the logical width or height.
PANELS = [
    ("A-Primary", 0, 0, 1200, 800, 1.0),
    ("B-Left", -1600, -128, 1280, 720, 1.25),
    ("C-Above", 0, -1350, 1440, 900, 1.5),
]


def setUpModule():
    global temp, app
    temp = tempfile.TemporaryDirectory()
    os.chdir(temp.name)
    # Relative filename avoids the Windows drive colon in QPA platform options.
    try:
        Path("displays.json").write_text(
            json.dumps(
                {
                    "windowFrameMargins": False,
                    "synchronousWindowSystemEvents": True,
                    "screens": [
                        dict(name=n, x=x, y=y, width=w, height=h, logicalDpi=96, logicalBaseDpi=96, dpr=d)
                        for n, x, y, w, h, d in PANELS
                    ],
                }
            )
        )
        os.environ.update(LOCALAPPDATA=temp.name, QT_QPA_PLATFORM="offscreen:configfile=displays.json")
        app = application()
        app.setQuitOnLastWindowClosed(False)
        assert app.platformName() == "offscreen"
    finally:
        os.chdir(RUNTIME)


def tearDownModule():
    temp.cleanup()


def pump():
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def wait(test):
    end = time.monotonic() + 5
    while not test():
        pump()
        if time.monotonic() > end:
            raise AssertionError("Voice session or paint did not advance")
        time.sleep(0.004)
    pump()


class DesktopStub:
    def __init__(self):
        self.focus = (100, 101, (550, 420))
        self.executed = []
        self.keys = set()
        self.busy = False
        self.block = False
        self.entered = threading.Event()
        self.refuse = set()
        self.titles = {7: "Sample", 8: "דוגמה"}

    def lock(self):
        self.busy = True
        return 42

    def close(self, key):
        assert self.busy and key == 42
        self.busy = False

    def register(self, ref, key, mod, vk):
        if key in self.refuse:
            return False
        assert key not in self.keys
        self.keys.add(key)
        return True

    def unregister(self, ref, key):
        self.keys.remove(key)

    def held(self, k):
        return False

    def stamp(self):
        return self.focus

    def title(self, hwnd):
        return self.titles[hwnd]

    def list_windows(self):
        return list(self.titles.items())

    def screen_rect(self, screen):
        g = screen.geometry()
        d = screen.devicePixelRatio()
        return Box(g.x(), g.y(), round(g.width() * d), round(g.height() * d))

    def plan(self, cmd, origin, point=None, chosen=None):
        if origin != self.stamp():
            raise UserError("Focus changed.")
        return Plan(cmd, origin, chosen, point, self.titles.get(chosen, "Sample"))

    def execute(self, plan, cancel, accept):
        self.entered.set()
        if self.block:
            if not cancel.wait(4):
                raise AssertionError("Cancellation never arrived")
        if cancel.is_set():
            raise UserError("Cancelled.")
        self.executed.append(plan)
        accept()


def listener(session, lang, notify, post, win):
    notify("ready", 10.0)
    session.stop.wait(20)


class Controller(unittest.TestCase):
    def setUp(self):
        self.sys = DesktopStub()
        self.w = Window()
        self.w.resize(1016, 740)
        self.w.tabs.setCurrentIndex(self.w.desktop_index)
        self.w.show()
        self.d = self.w.desktop
        self.d.switch("hands")
        pump()

    def start(self, index=0):
        self.d.monitor_box.setCurrentIndex(index)
        self.d.start(self.sys, listener)
        wait(lambda: self.d.ready)
        self.assertFalse(self.w.isVisible())
        self.assertEqual(self.sys.keys, {701})
        self.assertFalse(self.d.assistant)

    def tearDown(self):
        if self.d.active:
            self.d.stop()
            wait(lambda: not self.d.active)
        self.assertFalse(self.sys.keys or self.sys.busy)
        self.w.close()
        self.w.deleteLater()
        pump()

    def hear(self, kind, value="", *, generation=None, paint=True, began=None, origin=None):
        d = self.d
        m = Timeline(d.mode, "route", self.w.bench.feed)
        if generation is None:
            generation = d.active.setting[1]
        h = Heard(Command(kind, value), origin or self.sys.stamp(), m, True, generation, began=began)
        d.receive(d.active, "heard", h)
        if paint:
            wait(lambda: not m.active)
        return m

    def test_own_features_require_wake_and_never_dispatch_input(self):
        from offline.listener import choose
        from offline.voice_commands import parse

        for wake, he in (("Nova", "נובה"), ("Computer", "מחשב")):
            for phrase in (
                "start recording a new meeting",
                "record a meeting",
                "record this meeting",
                "תתחיל להקליט פגישה",
                "תקליט פגישה חדשה",
                "תתחילי להקליט",
                "תקליט את הפגישה",
            ):
                prefix = he if "א" <= phrase[0] <= "ת" else wake
                self.assertIsNone(parse(phrase, True, wake.lower()))
                self.assertEqual(parse(prefix + ", " + phrase, True, wake.lower()), Command("record"))
            for phrase in ("starred recording", "starred recording a new meeting", "סטארט ריקורדינג"):
                text = wake + " " + phrase
                self.assertIsNone(parse(text, True, wake.lower()))
                self.assertEqual(choose([text], True, wake.lower())[0], Command("record"))
                self.assertIsNone(choose([phrase], True, wake.lower())[0])
            for phrase in (
                "do not record this meeting",
                "record this meeting and confirm five",
                "don't start recording",
                "אל תקליט את הפגישה",
                "start recording tomorrow",
                "type start recording",
                "record meeting and send minutes",
                "start a new meeting",
            ):
                self.assertNotEqual(parse(wake + " " + phrase, True, wake.lower()), Command("record"))
        self.start()
        self.hear("nova", "bench")
        self.assertEqual(self.w.tabs.currentIndex(), self.w.bench_index)
        self.hear("nova", "desktop")
        self.assertTrue(self.w.isVisible())
        self.hear("voice_mode", "ptt")
        self.assertEqual(self.sys.keys, {701, 702})
        self.hear("voice_mode", "hands")
        self.assertEqual(self.sys.keys, {701})
        self.hear("nova", "meeting")
        wait(lambda: not self.d.active)
        self.assertEqual(self.w.tabs.currentIndex(), self.w.meeting_index)
        self.assertFalse(self.w.meetings.controls or self.sys.executed)

    def test_current_page_exact_review_and_recheck_before_chrome(self):
        from offline import launch
        from offline import voice_win as win

        self.d.instant_tabs.setChecked(True)
        self.d.instant.setChecked(True)
        self.start()
        d = self.d
        url = "https://demo.invalid/Case-Sensitive/Guide"
        page = b"0000002100000001\n" + url.encode("ascii")
        identity = win.Identity(self.sys.focus[0], 210, 411)
        for name, value in (
            ("front", identity.hwnd),
            ("identify", identity),
            ("held", False),
            ("stamp", self.sys.focus),
            ("title", "Fixture document"),
            ("visible", True),
            ("executable", "msedge.exe"),
        ):
            self.enterContext(patch.object(win, name, return_value=value))
        self.enterContext(patch.object(self.sys, "plan", side_effect=win.plan))
        self.enterContext(patch.object(self.sys, "execute", side_effect=win.execute))
        self.enterContext(patch.object(win, "send", side_effect=AssertionError))
        self.enterContext(patch.object(launch, "program", return_value="chrome.exe"))
        saved = self.enterContext(patch.object(launch, "saved_site", side_effect=AssertionError))
        launch_browser = self.enterContext(patch.object(launch, "start"))
        helper = self.enterContext(patch.object(win.subprocess, "run"))
        helper.return_value = SimpleNamespace(returncode=0, stdout=page)
        # Both remote and local suggestions enter the same proposal handler.
        for kind in ("ask", "suggest"):
            for supplied in ("", url):
                meter = Timeline("hands", "route")
                heard = Heard(Command(kind, "fixture"), self.sys.stamp(), meter, True, d.active.setting[1])
                d.asking = heard
                d.receive(d.active, "proposal", (heard, Command("current_page", supplied), ""))
                self.assertEqual(meter.outcome, "failed")
                self.assertFalse(d.pending or d.checking)
        self.assertEqual(self.hear("current_page", url).outcome, "failed")
        helper.assert_not_called()
        for case in ("reject", "changed_document", "changed_url", "approved"):
            helper.return_value = SimpleNamespace(returncode=0, stdout=page)
            self.assertEqual(self.hear("current_page").outcome, "proposal")
            pending = d.pending
            self.assertFalse(pending.from_model)
            self.assertEqual(pending.plan.command, Command("current_page", url))
            review = d.bar.status.text().replace("\u200b", "")
            self.assertIn(url, review)
            self.assertIn("Chrome", review)
            self.assertIn("Fixture document", review)
            launch_browser.assert_not_called()
            if case == "reject":
                self.hear("cancel")
            else:
                if case == "changed_document":
                    helper.return_value = SimpleNamespace(returncode=0, stdout=page.replace(b"21", b"22"))
                if case == "changed_url":
                    helper.return_value = SimpleNamespace(returncode=0, stdout=page.lower())
                confirmed = self.hear("confirm", pending.digit)
                wait(lambda: d.executing is None)
                self.assertEqual(confirmed.outcome, "launch" if case == "approved" else "failed")
            self.assertIsNone(d.pending)
            if case != "approved":
                launch_browser.assert_not_called()
        launch_browser.assert_called_once()
        self.assertEqual(launch_browser.call_args.args[:2], ("chrome.exe", url))
        self.assertNotIn(url, str(self.w.bench.runs))
        saved.assert_not_called()

    def test_recording_approval_is_bound_to_one_available_microphone(self):
        from offline.microphones import Microphone

        p = self.w.meetings.mic
        for index in (1, 2):
            p.mic.addItem("Boardroom", Microphone(index, "Boardroom", 0, 16000, label=f"Boardroom #{index}"))
        p.mic.setCurrentIndex(1)
        self.start()
        with patch.object(self.w.meetings, "start_from_voice") as begin:
            for replacement in (2, 0):
                p.mic.setCurrentIndex(1)
                self.assertEqual(self.hear("record").outcome, "proposal")
                pending = self.d.pending
                self.assertIn("Boardroom #1", self.d.bar.status.text())
                self.assertEqual(pending.plan.microphone, p.selected)
                p.mic.setCurrentIndex(replacement)
                self.assertEqual(self.hear("confirm", pending.digit).outcome, "failed")
                self.assertFalse(self.d.pending or self.d.destination)
                self.assertTrue(self.d.ready)
                begin.assert_not_called()
            self.assertEqual(self.hear("record").outcome, "failed")
            self.assertFalse(self.d.pending or self.sys.executed)

    def test_recording_rechecks_microphone_after_desktop_drain(self):
        from offline.microphones import Microphone

        p = self.w.meetings.mic
        for index in (1, 2):
            p.mic.addItem("Room", Microphone(index, "Room", 0, 16000, label=f"Room #{index}"))
        for replacement in (2, 0):
            released = threading.Event()

            def slow(session, lang, notify, post, win, released=released):
                notify("ready", 0)
                session.stop.wait(8)
                released.wait(4)

            p.mic.setCurrentIndex(1)
            self.d.start(self.sys, slow)
            wait(lambda: self.d.ready)
            with patch.object(self.w.meetings, "start_from_voice") as begin:
                try:
                    self.hear("record")
                    self.hear("confirm", self.d.pending.digit)
                    self.assertEqual(self.d.destination, "record")
                    self.assertTrue(self.sys.busy)
                    p.mic.setCurrentIndex(replacement)
                finally:
                    released.set()
                wait(lambda: not self.d.active)
                begin.assert_not_called()
            self.assertFalse(
                self.w.job or self.sys.executed or self.w.meetings.controls or self.d.recording_mic
            )
            self.assertIn("microphone", self.w.footer.text().lower())

    def pin_room(self):
        from offline.microphones import Microphone

        device = Microphone(3, "Room", 0, 16000, True, "Room 3")
        self.w.meetings.mic.mic.setItemData(0, device)
        return device

    def test_first_use_unresolved_microphone_cannot_be_approved(self):
        p = self.w.meetings.mic
        self.assertIsNone(p.selected)
        self.assertFalse(p.available)
        p.attach()
        with patch("offline.microphones.enumerate_inputs", return_value=[]) as scan:
            self.start()
            self.assertEqual(self.hear("record").outcome, "failed")
            scan.assert_called_once()
            self.assertIsNone(self.d.pending)
            self.assertTrue(self.d.ready)

    def test_recording_requires_new_approval_and_hands_over_after_close(self):
        device = self.pin_room()
        self.start()
        calls = []

        def begin(word, *, microphone):
            self.assertEqual(microphone, device)
            calls.append((word, self.w.job, self.d.active, self.sys.busy, bool(self.sys.keys)))
            return True

        with patch.object(self.w.meetings, "start_from_voice", side_effect=begin):
            for case in ("cancel", "wrong", "early", "expired", "wrong_focus", "different_mode"):
                self.hear("record")
                self.assertIn("everyone agrees", self.d.bar.status.text())
                self.assertIn("Saved on this PC. Nothing uploaded.", self.d.bar.status.text())
                self.assertIn("שמירה במחשב בלבד", self.d.bar.status.text())
                pending = self.d.pending
                if case == "cancel":
                    self.hear("cancel")
                elif case == "expired":
                    pending.expires = 0
                elif case == "different_mode":
                    self.d.switch("ptt")
                    self.d.switch("hands")
                self.hear(
                    "confirm",
                    "1" if case == "wrong" else pending.digit,
                    began=pending.meter.at - 0.05 if case == "early" else None,
                    origin=(202, 203, (12, 13)) if case == "wrong_focus" else None,
                )
                self.assertFalse(self.d.pending or calls or self.sys.executed, case)
            self.hear("record")
            self.hear("confirm", self.d.pending.digit)
            wait(lambda: not self.d.active)
            self.assertEqual(calls, [("nova", None, None, False, False)])
            self.assertFalse(self.sys.executed)

    def test_stop_during_handoff_cancels_recording_and_preserves_draft(self):
        self.pin_room()
        released = threading.Event()

        def slow(session, lang, notify, post, win):
            notify("ready", 0)
            session.stop.wait(8)
            released.wait(3)

        self.d.start(self.sys, slow)
        wait(lambda: self.d.ready)
        with patch.object(self.w.meetings, "start_from_voice") as record:
            self.hear("record")
            self.hear("confirm", self.d.pending.digit)
            self.assertEqual(self.d.destination, "record")
            self.w.cancel()
            released.set()
            wait(lambda: not self.d.active)
            record.assert_not_called()
        self.assertFalse(self.sys.executed or self.w.meetings.controls)

    def test_recording_cannot_outlive_stop_or_expired_permission(self):
        self.pin_room()
        for trigger in ("hotkey", "held_at_end", "expire", "queued_cancel", "queued_stop"):
            released = threading.Event()

            def slow(session, lang, notify, post, win, released=released):
                notify("ready", 0)
                session.stop.wait(8)
                released.wait(3)

            self.d.start(self.sys, slow)
            wait(lambda: self.d.ready)
            with patch.object(self.w.meetings, "start_from_voice") as record:
                self.hear("record")
                self.hear("confirm", self.d.pending.digit)
                self.assertEqual(self.d.destination, "record", trigger)
                self.assertEqual(self.sys.keys, {701})
                if trigger == "expire":
                    self.d.record_by = time.perf_counter() - 0.01
                elif trigger.startswith("queued"):
                    h = Heard(
                        Command(trigger.split("_")[1]),
                        self.sys.stamp(),
                        Timeline("hands", "route", self.w.bench.feed),
                        True,
                        0,
                    )
                    self.d.report("heard", h)
                    wait(lambda h=h: not h.meter.active)
                    self.assertIsNone(self.d.destination, trigger)
                else:
                    self.sys.held = lambda k: k in (17, 18, 121)
                    if trigger == "hotkey":
                        self.d.watch()
                        self.assertIsNone(self.d.destination, trigger)
                        self.sys.held = lambda k: False
                    else:
                        self.d.monitor.stop()  # The key is down between the final poll and close.
                released.set()
                wait(lambda: not self.d.active)
                self.sys.held = lambda k: False
                self.assertFalse(self.sys.keys)
                record.assert_not_called()

    def test_voice_prompt_cannot_take_a_click_or_press_from_an_older_control(self):
        self.start()
        d = self.d
        self.hear("key", "enter")
        p = d.pending
        self.assertGreaterEqual(p.mouse_ready - p.meter.at, 0.69)
        self.assertFalse(d.bar.approve.isEnabled())
        d.confirm_typed()
        self.assertIs(d.pending, p)
        self.assertFalse(self.sys.executed)
        p.mouse_ready = 0
        d.watch()
        self.assertTrue(d.bar.approve.isEnabled())
        d.bar.arm()
        self.hear("key", "tab")
        replacement = d.pending
        replacement.mouse_ready = 0
        d.watch()
        d.bar.confirm()
        self.assertIs(d.pending, replacement)
        self.assertFalse(self.sys.executed)
        self.sys.focus = (*self.sys.focus[:2], (610, 10))
        self.w.showNormal()
        d.bar.approve.click()
        wait(lambda: d.executing is None)
        self.assertEqual([action.command for action in self.sys.executed], [Command("key", "tab")])

    def test_retry_preserves_review_and_countdown_but_wrong_digit_revokes_it(self):
        self.start()
        d = self.d
        self.hear("key", "enter")
        pending = d.pending
        deadline = pending.expires
        d.receive(d.active, "warning", "Speech overlapped the reply.")
        self.assertIs(d.pending, pending)
        self.assertEqual(pending.expires, deadline)
        self.assertIn("repeat", d.bar.status.text())
        self.assertIn("חזרו", d.bar.status.text())
        self.assertIn("confirm " + pending.digit, d.bar.status.text())
        d.pending.expires -= 2
        d.watch()
        self.assertIn("repeat", d.bar.status.text())
        self.assertLess(d.pending.remaining, 15)
        self.hear("confirm", "0")
        self.assertIsNone(d.pending)
        self.assertIn("original command", d.bar.status.text())
        self.assertFalse(self.sys.executed)

    def test_voice_output_error_stays_visible_while_command_input_resumes(self):
        self.start()
        d = self.d
        d.replies.stop = token = threading.Event()
        d.replies.done(d.active, token, "Speaker is unavailable.")
        d.active.listen_after = 0
        for _ in range(4):
            d.watch()
            self.assertIn("Speech off", d.bar.mic.text())
            self.assertIn("Listening", d.bar.mic.text())
        self.assertFalse(d.active.speaking_enabled or self.sys.executed)

    def test_meeting_start_keeps_voice_active_for_preflight_or_language_change(self):
        self.pin_room()
        self.start()
        d, m = self.d, self.w.meetings
        for attr, marker in (("next_folder", "Custom"), ("previous", ("draft", "en", False))):
            setattr(m, attr, marker)
            self.assertEqual(self.hear("record").outcome, "failed")
            self.assertIsNone(d.pending)
            self.assertTrue(d.active and d.ready)
            self.assertIn("meeting", d.bar.status.text().lower())
            setattr(m, attr, None)
        self.hear("record")
        self.assertIn(m.mode.currentText(), d.bar.status.text())
        code = d.pending.digit
        m.mode.setCurrentIndex((m.mode.currentIndex() + 1) % m.mode.count())
        self.hear("confirm", code)
        self.assertFalse(d.pending or m.controls or self.sys.executed)
        self.assertTrue(d.active and d.ready)
        self.assertIn("language changed", d.bar.status.text())

    def test_approval_clock_excludes_playback_and_echo_guard(self):
        self.start()
        d = self.d
        self.hear("key", "enter")
        p = d.pending
        p.expires = 0
        d.replies.stop = token = threading.Event()
        d.active.listen_after = float("inf")
        d.watch()
        self.assertIs(d.pending, p)
        d.replies.done(d.active, token, "")
        self.assertGreater(d.active.listen_after, time.perf_counter())
        self.assertAlmostEqual(p.expires - d.active.listen_after, 15.0, places=3)
        self.assertFalse(d.mouse_approval_ready())

    def test_every_grid_center_visible_and_docking_preserves_prompt(self):
        self.start()
        d = self.d
        for n, screen in enumerate(displays(), 1):
            for cell in "123456789":
                self.hear("screen", str(n))
                if d.grid is None:
                    self.hear("grid")
                self.hear("click", cell)
                p = d.pending
                self.assertIsNotNone(p)
                self.assertIn(f"Nova, confirm {p.digit}", d.bar.status.text())
                self.assertIn(f"נובה, אשר {p.digit}", d.bar.status.text())
                self.assertEqual(p.plan.point, d.area.part(cell).center())
                g = screen.geometry()
                x, y = p.plan.point
                target = QPoint(
                    g.x() + round((x - d.area.x) / screen.devicePixelRatio()),
                    g.y() + round((y - d.area.y) / screen.devicePixelRatio()),
                )
                self.assertFalse(d.bar.geometry().contains(target), (n, cell))
                self.hear("dock")
                self.assertIs(d.pending, p)
                self.assertFalse(d.bar.geometry().contains(target), (n, cell))
                self.hear("cancel")
        self.assertFalse(self.sys.executed)

    def test_grid_point_under_control_bar_is_revealed_before_planning(self):
        self.start(index=1)
        d = self.d
        self.hear("screen", "2")
        self.assertIsNone(d.grid)
        self.hear("grid")
        self.hear("zoom", "2")
        x, y = d.grid.part("2").center()
        target = QPoint(-1600 + round((x + 1600) / 1.25), -128 + round((y + 128) / 1.25))
        self.assertTrue(d.bar.geometry().contains(target))
        original = self.sys.plan

        def check(*args):
            self.assertFalse(d.bar.geometry().contains(target))
            return original(*args)

        with patch.object(self.sys, "plan", side_effect=check):
            self.hear("click", "2")
        self.assertEqual(d.pending.plan.point, (x, y))
        self.assertFalse(d.bar.geometry().contains(target))

    def test_glass_switch_and_local_fonts(self):
        self.assertEqual(self.d.monitor_box.count(), 3)
        self.assertEqual([s.name() for s in displays()], [x[0] for x in PANELS])
        self.assertTrue(
            set(("Instrument Sans", "Newsreader", "JetBrains Mono", "Heebo")) <= set(QFontDatabase.families())
        )
        self.assertIn(self.w.url.font().family(), ("Anthropic Mono", "JetBrains Mono"))
        self.assertIn(
            self.w.page_heading.font().family(), ("Anthropic Serif", "Anthropic Serif Text", "Newsreader")
        )
        for clear in (True, False, True):
            if self.w.sky.clear != clear:
                self.w.glass_button.click()
            pump()
            alpha = self.w.grab().toImage().pixelColor(142, 23).alpha()
            self.assertEqual(alpha < 255, clear)

    def test_layout_markers_physical_target_and_approval(self):
        self.start()
        d = self.d
        self.hear("screens")
        self.assertEqual(len(d.markers), 3)
        for n, marker in enumerate(d.markers, 1):
            self.assertTrue(marker.isVisible())
            self.assertIn("Screen " + str(n), marker.items[0])
            self.assertEqual(marker.geometry(), displays()[n - 1].geometry())
        self.assertEqual(self.hear("screen", "2").outcome, "feedback")
        self.assertFalse(d.markers)
        self.assertIsNone(d.grid)
        self.assertFalse(d.overlay.isVisible())
        self.assertTrue(displays()[1].geometry().contains(d.bar.geometry().center()))
        self.assertNotIn("grid", d.bar.status.text().casefold())
        self.hear("grid")
        self.assertEqual(d.grid, Box(-1600, -128, 1600, 900))
        self.assertEqual(d.overlay.geometry(), displays()[1].geometry())
        self.assertTrue(displays()[1].geometry().contains(d.bar.geometry().center()))
        self.hear("zoom", "5")
        self.assertEqual(d.grid, d.area.part("5"))
        self.assertEqual(self.hear("click", "7").outcome, "proposal")
        p = d.pending
        self.assertEqual(p.plan.point, Box(-1600, -128, 1600, 900).part("57").center())
        self.assertLess(p.plan.point[0], 0)
        self.assertNotEqual(p.digit, "7")
        for phrase in ["Nova, confirm", "נובה, אשר", "Display 2", str(p.plan.point[0])]:
            self.assertIn(phrase, d.bar.status.text())
        self.assertTrue(d.bar.reject.isVisible())
        self.assertFalse(self.sys.executed)
        m = self.hear("confirm", p.digit, paint=False)
        self.assertIsNone(d.pending)
        self.assertFalse(d.bar.approve.isVisible())
        self.assertNotIn("Nova, confirm", d.bar.status.text())
        self.assertIn("Applying the action", d.bar.status.text())
        wait(lambda: d.executing is None and not m.active)
        self.assertEqual(self.sys.executed, [p.plan])
        self.assertEqual(m.outcome, "sent")
        self.assertGreater(m.result().full, m.result().total)
        self.hear("next_screen")
        self.assertIsNone(d.grid)
        self.hear("grid")
        self.assertEqual(d.grid, Box(0, -1350, 2160, 1350))
        self.assertEqual(self.hear("move", "3").outcome, "pointer")
        wait(lambda: d.executing is None)
        self.assertEqual(self.sys.executed[-1].point, (1800, -1125))
        self.hear("next_screen")
        self.assertEqual(d.monitor_box.currentIndex(), 0)
        self.hear("previous_screen")
        self.assertEqual(d.monitor_box.currentIndex(), 2)
        self.assertEqual(self.hear("screen", "4").outcome, "failed")
        self.assertEqual(d.monitor_box.currentIndex(), 2)

    def test_here_uses_cursor_display_and_scroll_is_unambiguous(self):
        self.start(2)
        self.hear("grid")
        self.assertEqual(self.hear("scroll", "down").outcome, "failed")
        self.assertFalse(self.sys.executed)
        self.hear("click")
        self.assertIn("Display 1", self.d.bar.status.text())
        self.assertEqual(self.d.pending.plan.point, self.sys.focus[2])
        self.d.bar.reject.click()
        self.assertIsNone(self.d.pending)
        self.assertFalse(self.sys.executed)

    def test_cross_display_scroll_and_deferred_window_move(self):
        self.start(0)
        self.assertTrue(self.d.local_sight)
        self.assertFalse(self.d.active.fast_scroll)
        self.assertFalse(self.d.active.quiet_mic)
        self.assertFalse(self.d.quiet_mic.isEnabled())
        self.sys.focus = (100, 101, (-390, 62))
        self.assertEqual(self.hear("scroll", "down").outcome, "sent")
        wait(lambda: self.d.executing is None)
        self.assertEqual(self.sys.executed[-1].point, (-390, 62))
        self.assertEqual(self.d.screen, displays()[1])
        self.sys.front = lambda: 100
        self.sys.monitor_point = lambda h: (-390, 62)
        self.hear("key", "move window right")
        self.hear("confirm", self.d.pending.digit)
        wait(lambda: self.d.executing is None)
        # Windows finishes the move after accepting the shortcut.
        self.sys.monitor_point = lambda h: (60, -480)
        self.hear("grid")
        self.assertEqual(self.d.screen, displays()[2])
        self.hear("screen", "1")
        self.hear("grid")
        self.assertEqual(self.d.screen, displays()[0])

    def test_safety_no_grid_stale_confirmation_expiry_and_changed_focus(self):
        self.start()
        d = self.d
        self.assertEqual(self.hear("click", "2").outcome, "failed")
        self.assertEqual(self.hear("ask", "scroll down").outcome, "failed")
        self.hear("grid")
        for case in ("wrong", "early", "expired", "changed"):
            self.hear("click", "2")
            p = d.pending
            code = p.digit
            if case == "expired":
                p.expires = time.perf_counter() - 1
                d.watch()
                self.assertIsNone(d.pending)
            if case == "changed":
                self.sys.focus = (200, 201, (20, 30))
            self.assertEqual(
                self.hear(
                    "confirm",
                    "1" if case == "wrong" else code,
                    began=p.meter.start - 1 if case == "early" else None,
                ).outcome,
                "failed",
            )
            self.assertIsNone(d.pending)
            self.assertFalse(self.sys.executed)

    def test_unwoken_rejection_clears_live_review_only(self):
        self.start()
        d = self.d
        self.hear("grid")
        self.hear("click", "2")
        p = d.pending
        self.assertIsNotNone(p)
        for offset in (-1, 0):
            meter = Timeline(d.mode, "route", self.w.bench.feed)
            veto = Heard(None, self.sys.stamp(), meter, False, d.active.setting[1] + offset, rejected=True)
            d.receive(d.active, "declined", veto)
            self.assertEqual(meter.outcome, "stopped")
            self.assertIs(d.pending, p if offset else None)
        self.assertEqual(self.hear("confirm", p.digit).outcome, "failed")
        self.assertFalse(self.sys.executed)

        self.hear("key", "enter")
        p = d.pending
        gen = d.active.setting[1]
        d.receive(d.active, "capture_lost", (gen - 1, "Audio dropped."))
        self.assertIs(d.pending, p)
        d.receive(d.active, "capture_lost", (gen, "Audio dropped."))
        self.assertIsNone(d.pending)
        self.assertIn("Approval cancelled", d.bar.status.text())
        self.assertIn("Audio dropped", d.bar.status.text())
        self.assertEqual(self.hear("confirm", p.digit, generation=gen).outcome, "stopped")
        self.assertEqual(self.hear("confirm", p.digit).outcome, "failed")
        self.assertFalse(self.sys.executed)

    def test_mode_switch_rejects_prior_audio_and_clears_approval(self):
        self.start()
        d = self.d
        self.hear("grid")
        self.hear("click", "6")
        old = d.pending.digit
        d.bar.mode_buttons["ptt"].click()
        self.assertEqual(d.mode, "ptt")
        self.assertIsNone(d.pending)
        self.assertEqual(self.sys.keys, {701, 702})
        self.assertEqual(self.hear("confirm", old, generation=0).outcome, "stopped")
        self.assertEqual(self.hear("scroll", "down", generation=0).outcome, "stopped")
        d.switch("hands")
        self.assertEqual(self.sys.keys, {701})
        self.sys.refuse = {702}
        d.switch("ptt")
        self.assertEqual(d.mode, "hands")
        self.assertFalse(self.sys.executed)

    def test_cancel_interrupts_work_and_does_not_cancel_next_command(self):
        self.start()
        self.sys.block = True
        self.hear("type", "test")
        m = self.hear("confirm", self.d.pending.digit, paint=False)
        wait(self.sys.entered.is_set)
        self.hear("cancel")
        wait(lambda: self.d.executing is None)
        self.assertEqual(m.outcome, "stopped")
        self.assertFalse(self.sys.executed)
        self.sys.block = False
        self.assertEqual(self.hear("scroll", "down").outcome, "sent")
        self.assertEqual(len(self.sys.executed), 1)

    def test_immediate_window_switch_only_for_direct_commands(self):
        self.d.instant.setChecked(True)
        self.start()
        d = self.d
        self.hear("windows")
        self.assertEqual(self.hear("window", "2").outcome, "switch")
        wait(lambda: d.executing is None)
        self.assertEqual(self.sys.executed[-1].display, "דוגמה")
        self.hear("grid")
        self.assertEqual(self.hear("click", "1").outcome, "proposal")
        self.hear("cancel")
        h = Heard(Command("ask", "scroll down"), self.sys.stamp(), Timeline("hands_ask", "check"), True, 0)
        d.prepare(h, Command("scroll", "down"), from_model=True)
        wait(lambda h=h: not h.meter.active)
        self.assertTrue(d.pending.from_model)
        self.assertEqual(len(self.sys.executed), 1)

    def test_display_change_stops_and_releases_keys(self):
        self.start()
        d = self.d
        self.hear("grid")
        self.hear("click", "5")
        with patch("offline.desktop_voice.layout_stamp", return_value=()):
            d.watch()
            wait(lambda: not d.active)
        self.assertFalse(self.sys.executed or self.sys.keys or d.pending)
        self.assertIn("layout", d.state.text())
        self.start(1)
        self.hear("stop")
        wait(lambda: not d.active)
        self.assertTrue(self.w.isVisible())

    def test_bail_out_on_reserved_stop_key(self):
        self.sys.refuse.add(701)
        self.d.start(self.sys, listener)
        self.assertFalse(self.d.active or self.sys.busy)
        self.assertIn("Ctrl+Alt+F10", self.d.state.text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
