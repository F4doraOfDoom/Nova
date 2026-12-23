"""Bilingual desktop suggestions, label search and approval flows on three offscreen displays. All inputs are synthetic."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent

from offline import RUNTIME, UserError
from offline.desktop_voice import displays
from offline.listener import Heard, choose
from offline.policy import COUNTS
from offline.timings import Timeline
from offline.ui import Review, Window, application
from offline.voice_commands import Box, Command

SCREENS = (
    ("A-Primary", 0, 0, 1200, 820, 1.0),
    ("B-Left", -1125, -120, 900, 580, 1.25),
    ("C-Upper", 0, -960, 640, 480, 2.0),
)


def setUpModule():
    global app
    COUNTS.install()
    with tempfile.TemporaryDirectory() as folder:
        try:
            os.chdir(folder)
            config = {
                "windowFrameMargins": False,
                "synchronousWindowSystemEvents": True,
                "screens": [
                    dict(name=n, x=x, y=y, width=w, height=h, logicalDpi=96, logicalBaseDpi=96, dpr=d)
                    for n, x, y, w, h, d in SCREENS
                ],
            }
            Path("screens.json").write_text(json.dumps(config))
            os.environ.update(QT_QPA_PLATFORM="offscreen:configfile=screens.json", LOCALAPPDATA=folder)
            app = application()
            if app.platformName() != "offscreen":
                raise RuntimeError("Offscreen test only")
            app.setQuitOnLastWindowClosed(False)
        finally:
            os.chdir(RUNTIME)


def pump():
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def wait(predicate):
    end = time.monotonic() + 7
    while not predicate():
        pump()
        if time.monotonic() > end:
            raise AssertionError("Timed out waiting for generated input or paint")
        time.sleep(0.004)
    pump()


def key(widget, code):
    for event in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        app.sendEvent(widget, QKeyEvent(event, code, Qt.KeyboardModifier.NoModifier))
    pump()


class DesktopStub:
    """Plans record only the target, display and command. No Windows calls."""

    def __init__(self):
        self.focus = (11, 22, (360, 240))
        self.sent = []
        self.keys = set()

    def lock(self):
        return 1

    def close(self, handle):
        assert handle == 1

    def register(self, ref, code, mod, vk):
        self.keys.add(code)
        return True

    def unregister(self, ref, code):
        self.keys.remove(code)

    def held(self, vk):
        return False

    def stamp(self):
        return self.focus

    def screen_rect(self, screen):
        r = screen.geometry()
        d = screen.devicePixelRatio()
        return Box(r.x(), r.y(), round(r.width() * d), round(r.height() * d))

    def plan(self, command, origin, point=None, chosen=None):
        if origin != self.focus:
            raise UserError("Focus changed.")
        return SimpleNamespace(command=command, origin=origin, point=point, display="דוגמה Test")

    def execute(self, plan, cancel, accept):
        if cancel.is_set() or self.focus != plan.origin:
            raise UserError("Stopped")
        self.sent.append(plan)
        accept()


def silent_listener(session, language, notify, post, win):
    notify("ready", 1.0)
    session.stop.wait(30)


class DesktopFlows(unittest.TestCase):
    def setUp(self):
        self.errors = []
        self.counts = COUNTS.lookups, COUNTS.external_attempts
        profile = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=profile))
        self.enterContext(patch.object(sys, "excepthook", lambda t, e, tb: self.errors.append((t, e))))
        self.enterContext(
            patch.object(threading, "excepthook", lambda event: self.errors.append(event.exc_value))
        )
        self.enterContext(patch("offline.windows.visible_apps", return_value=["Generated.exe"]))
        self.forbidden = [
            self.enterContext(patch(name, side_effect=AssertionError))
            for name in (
                "offline.windows.select_window",
                "offline.windows.ensure_foreground",
                "offline.session.run",
                "offline.ui.check_connection",
                "offline.voice.record",
                "subprocess.Popen",
                "offline.locator.capture",
                "offline.desktop_voice.Assistant",
            )
        ]
        self.router = self.enterContext(patch("offline.matching.router"))
        self.lookup = self.enterContext(patch("offline.locator.plan"))
        self.fake = DesktopStub()
        self.w = Window()
        self.d = self.w.desktop
        self.w.show()
        self.w.activateWindow()
        pump()

    def dispose(self):
        self.w.close()
        wait(lambda: not self.w.job and not self.d.active)
        self.w.deleteLater()
        pump()
        self.w = None

    def tearDown(self):
        if self.w is not None:
            if self.d.active:
                self.d.stop()
                wait(lambda: not self.d.active)
            self.dispose()
        self.assertFalse(self.fake.keys)
        self.assertFalse(self.errors)
        for operation in self.forbidden:
            operation.assert_not_called()
        self.assertEqual(self.counts, (COUNTS.lookups, COUNTS.external_attempts))

    def page(self, index):
        self.w.tabs.buttons[index].click()
        pump()
        self.assertEqual(self.w.tabs.currentIndex(), index)

    def start_voice(self, *, sight=True, quick=False):
        self.page(self.w.desktop_index)
        d = self.d
        d.switch("hands")
        d.sight.setChecked(sight)
        d.instant.setChecked(quick)
        d.language.setCurrentIndex(d.language.findData("he"))
        d.start(self.fake, silent_listener)
        wait(lambda: d.ready)
        self.assertFalse(d.sight.isEnabled())

    def hear(self, text, *, wait_for_result=True, generation=None):
        d = self.d
        transcripts = [text] if isinstance(text, str) else text
        cmd, awake, chosen = choose(transcripts, d.mode == "hands", word=d.wake.currentData())
        self.assertIsNotNone(cmd, text)
        meter = Timeline(d.mode, "route", self.w.bench.feed)
        gen = d.active.setting[1] if generation is None else generation
        heard = Heard(cmd, self.fake.focus, meter, awake, gen, text=chosen)
        d.receive(d.active, "heard", heard)
        if wait_for_result:
            wait(lambda: not meter.active)
        return heard

    def test_empty_first_scan_retries_once_without_opening_an_input(self):
        from offline import microphones

        panel = self.w.meetings.mic
        found = microphones.Microphone(7, "Studio", 0, 16000, True, "Studio USB")
        with (
            patch.object(microphones, "enumerate_inputs", side_effect=[[], [found], []]) as lookup,
            patch.object(microphones, "preview") as listen,
        ):
            threading.Thread(target=panel.prepare_scan(startup=True), daemon=True).start()
            wait(lambda: panel.scan is None)
            self.assertEqual(lookup.call_count, 2)
            self.assertEqual(panel.selected, found)
            self.assertTrue(panel.available)
            panel.refresh_list()
            wait(lambda: panel.scan is None)
            self.assertEqual(lookup.call_count, 3)
            self.assertFalse(panel.available)
            listen.assert_not_called()

    def test_label_access_disclosure_and_consent_defaults_to_refusal(self):
        self.page(self.w.desktop_index)
        d = self.d
        self.assertTrue(d.sight.isChecked())
        from offline.microphones import Microphone

        panel = self.w.meetings.mic
        panel.prepare_scan()
        panel.listed(panel.scan, [Microphone(7, "Studio", 0, 16000, True, "Studio USB")], "")
        prompts = []

        def decline(dialog):
            dialog.open()
            pump()
            self.assertTrue(dialog.details.isReadOnly())
            self.assertTrue(dialog.cancel.isDefault())
            prompts.append(dialog.details.toPlainText())
            key(dialog, Qt.Key.Key_Return)
            self.assertFalse(dialog.isVisible())
            return dialog.result()

        with patch.object(Review, "exec", decline), patch.object(d, "start") as start_voice:
            d.begin()
            d.sight.click()
            d.begin()
            start_voice.assert_not_called()
        self.assertEqual(len(prompts), 2)
        self.assertNotEqual(*prompts)
        self.assertTrue(all("Studio USB" in prompt for prompt in prompts))
        self.assertIn("visible pixels inside the active window", prompts[0].lower())
        self.assertNotIn("visible pixels", prompts[1].lower())
        self.assertFalse(self.w.job)
        self.lookup.assert_not_called()

    def test_hebrew_approval_dispatches_only_once_and_after_paint(self):
        self.start_voice()
        self.lookup.side_effect = lambda cmd, origin: self.fake.plan(cmd, origin, point=(360, 270))
        command = self.hear("נובה, לחץ על כפתור פתיחה")
        p = self.d.pending
        self.assertEqual(p.plan.command, Command("label", "פתיחה", role="button"))
        self.assertEqual(command.meter.outcome, "proposal")
        self.assertIn("פתיחה", self.d.bar.status.text())
        self.assertIn("אשר " + p.digit, self.d.bar.status.text())
        self.assertFalse(self.fake.sent)
        confirm = "נובה, אשר " + p.digit
        self.assertEqual(self.hear(confirm).meter.outcome, "sent")
        wait(lambda: not self.d.executing)
        self.assertEqual(self.fake.sent, [p.plan])
        self.assertEqual(self.hear(confirm).meter.outcome, "failed")
        self.assertEqual(self.fake.sent, [p.plan])

    def test_label_focus_change_and_expiry_do_not_dispatch(self):
        self.start_voice()
        self.lookup.side_effect = lambda cmd, origin: self.fake.plan(cmd, origin, point=(360, 270))
        for reason in ("focus", "expiry", "cancel"):
            self.assertEqual(self.hear("Nova, find button Open").meter.outcome, "proposal")
            p = self.d.pending
            if reason == "focus":
                self.fake.focus = (88, 99, (500, 400))
            elif reason == "expiry":
                p.expires = time.perf_counter() - 1
                self.d.watch()
            else:
                self.hear("בטל")
            self.assertEqual(self.hear("נובה, אשר " + p.digit).meter.outcome, "failed")
            self.assertFalse(self.d.pending or self.fake.sent)

    def test_suggestion_error_does_not_block_a_later_request(self):
        self.start_voice()
        match = self.router.return_value.propose
        match.side_effect = UserError("No generated match.")
        self.assertEqual(self.hear("נובה הצע עבור ללשונית הקודמת").meter.outcome, "failed")
        self.assertIn("No generated match", self.d.bar.status.text())
        self.assertFalse(self.d.pending or self.fake.sent)
        match.side_effect = None
        match.return_value = Command("key", "previous tab")
        self.assertEqual(self.hear("נובה הצע עבור ללשונית הקודמת").meter.outcome, "proposal")
        match.assert_called_with("עבור ללשונית הקודמת")
        p = self.d.pending
        self.d.switch("ptt")
        self.assertFalse(self.d.pending)
        self.assertEqual(self.hear("אשר " + p.digit).meter.outcome, "failed")
        self.assertFalse(self.fake.sent)

    def test_local_suggestion_requires_approval_even_with_fast_switches(self):
        self.start_voice(quick=True)
        match = self.router.return_value.propose
        for cmd in (
            Command("key", "switch windows"),
            Command("scroll", "down"),
            Command("key", "file explorer"),
        ):
            match.return_value = cmd
            self.assertEqual(self.hear("נובה, הצע פעולה לדוגמה").meter.outcome, "proposal")
            self.assertTrue(self.d.pending.from_model)
            self.assertEqual(self.d.pending.plan.command, cmd)
            self.hear("בטל")
            self.assertFalse(self.d.pending or self.fake.sent)
        self.lookup.assert_not_called()

    def test_label_permission_and_cross_display_approval(self):
        self.start_voice(sight=False)
        self.assertEqual(self.hear("נובה, מצא כפתור פתיחה").meter.outcome, "failed")
        self.lookup.assert_not_called()
        self.d.stop()
        wait(lambda: not self.d.active)
        self.start_voice()
        d = self.d
        for number, text, point in [
            (2, "נובה, לחץ על כפתור פתיחה", (-800, 260)),
            (3, "Nova, find button Open", (450, -620)),
        ]:

            def evidence(cmd, origin, point=point):
                plan = self.fake.plan(cmd, origin, point)
                plan.evidence = SimpleNamespace(source="Windows")
                return plan

            self.lookup.side_effect = evidence
            self.assertEqual(self.hear(text).meter.outcome, "proposal")
            self.assertEqual(d.pending.plan.point, point)
            self.assertEqual(d.monitor_box.currentIndex(), number - 1)
            self.assertEqual(d.overlay.geometry(), displays()[number - 1].geometry())
            # A physical hit on a scaled monitor must be drawn at the same
            # point in the Qt overlay, including negative display origins.
            image = d.overlay.grab().toImage()
            x = round((point[0] - d.area.x) * image.width() / d.area.width)
            y = round((point[1] - d.area.y) * image.height() / d.area.height)
            self.assertTrue(any(image.pixelColor(x + dx, y).alpha() for dx in (-1, 0, 1)))
            self.assertIn("Display " + str(number), d.bar.status.text())
            self.assertTrue(displays()[number - 1].geometry().contains(d.bar.geometry()))
            self.assertTrue(d.bar.reject.isVisible())
            self.assertFalse(self.fake.sent)
            d.bar.reject.click()
            self.assertIsNone(d.pending)
            self.assertFalse(d.overlay.isVisible())
        self.assertFalse(self.fake.sent)

    def test_bilingual_cancel_takes_priority_over_a_matching_approval(self):
        self.start_voice()
        self.router.return_value.propose.return_value = Command("scroll", "down")
        self.hear("נובה הצע גלילה למטה")
        p = self.d.pending
        self.assertTrue(p.from_model)
        turn = self.hear(["Nova, confirm " + p.digit, "בטל"])
        self.assertEqual(turn.command.kind, "cancel")
        self.assertFalse(self.fake.sent or self.d.pending)

    @contextmanager
    def blocked_command(self, text, work):
        gate = threading.Event()
        workers = []

        def delayed(*args):
            workers.append(threading.current_thread())
            gate.wait(12)
            if len(args) == 1:
                return Command("scroll", "down")
            return self.fake.plan(*args, point=(300, 200))

        work.side_effect = delayed
        try:
            heard = self.hear(text, wait_for_result=False)
            wait(lambda: bool(workers))
            self.assertTrue(self.d.bar.reject.isVisible())
            yield heard
        finally:
            gate.set()
            for worker in workers:
                worker.join(timeout=3)
                self.assertFalse(worker.is_alive())
            # Drain queued deliveries only after the worker has actually returned.
            pump()
            work.side_effect = None

    def test_delayed_match_and_label_verification_cannot_restore_cancelled_approval(self):
        self.start_voice()
        for text, work in (
            ("Nova, suggest show more below", self.router.return_value.propose),
            ("נובה, לחץ על כפתור פתיחה", self.lookup),
        ):
            with self.blocked_command(text, work) as heard:
                self.d.bar.reject.click()
            self.assertEqual(heard.meter.outcome, "stopped")
            self.assertIsNone(self.d.pending)
            self.assertEqual(self.hear("Nova, confirm 5", generation=heard.generation).meter.outcome, "stopped")
            self.assertFalse(self.fake.sent)

    def test_disposed_window_ignores_late_suggestion_and_lookup(self):
        self.start_voice()
        with self.blocked_command(
            "Nova, suggest show more below", self.router.return_value.propose
        ) as suggestion:
            self.d.bar.reject.click()
            with self.blocked_command("נובה, לחץ על כפתור פתיחה", self.lookup) as label:
                self.dispose()
        self.assertEqual(suggestion.meter.outcome, "stopped")
        self.assertEqual(label.meter.outcome, "stopped")
        self.assertFalse(self.fake.sent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
