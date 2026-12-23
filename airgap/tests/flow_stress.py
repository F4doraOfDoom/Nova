"""Adversarial desktop voice and timing checks. Offscreen Qt, generated audio, no OS input."""

import json
import os
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()
from PySide6.QtCore import QCoreApplication, QEvent

from offline import RUNTIME, UserError
from offline.desktop_voice import Session, displays
from offline.listener import Frame, Heard, PressWindow, Segmenter, choose, listen
from offline.policy import COUNTS
from offline.timings import Timeline, statistics_for
from offline.ui import Window, application
from offline.voice_commands import Box, Command

COUNTS.install()


def setUpModule():
    global temp, app
    temp = tempfile.TemporaryDirectory()
    os.chdir(temp.name)
    try:
        panels = [
            ("A", 0, 0, 1280, 800, 1),
            ("B", -1600, -200, 1280, 720, 1.25),
            ("C", 0, -1080, 960, 540, 2),
        ]
        Path("displays.json").write_text(
            json.dumps(
                {
                    "windowFrameMargins": False,
                    "synchronousWindowSystemEvents": True,
                    "screens": [
                        dict(name=n, x=x, y=y, width=w, height=h, logicalDpi=96, logicalBaseDpi=96, dpr=d)
                        for n, x, y, w, h, d in panels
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
            raise AssertionError("The voice session did not advance")
        time.sleep(0.004)
    pump()


class SyntheticModel:
    """Provide just the transcripts. Real VAD, turn boundaries, wake handling, parser and timing."""

    length = 10**6
    lang = "en"

    def __init__(self, *texts):
        self.texts = iter(texts)

    def stream(self):
        return SimpleNamespace(
            model=self, busy=0, ids=[], pcm=[], advance=lambda x: None, finish=lambda pad: next(self.texts)
        )


VOICE = b"\x00\x20" * 320
QUIET = bytes(len(VOICE))
FOCUS = (21, 22, (75, 105))
OTHER = (23, 24, (75, 105))


def phrase(segment, at, *, tail=20):
    result = None
    for i, pcm in enumerate([VOICE] * 6 + [QUIET] * tail):
        end = at + (i + 1) / 50
        candidate = segment.feed(Frame(pcm, end, end))
        if candidate:
            assert not result
            result = candidate
    return result


class Speech(unittest.TestCase):
    def test_join_retains_initial_onset(self):
        model = SyntheticModel("Nova confirm", "Nova confirm seven")
        segment = Segmenter([model], 16000, None, None)
        t = time.perf_counter() - 1
        self.assertIsNone(phrase(segment, t))
        for i in range(4):
            end = t + 0.54 + i * 0.02
            self.assertIsNone(segment.feed(Frame(QUIET, end, end)))
        heard = phrase(segment, t + 0.6, tail=39)
        self.assertEqual(heard.command, Command("confirm", "7"))
        self.assertLess(heard.began, t + 0.1)

    def test_join_cannot_retarget_after_focus_change(self):
        model = SyntheticModel("Nova scroll", "Nova scroll down")
        focus = FOCUS
        segment = Segmenter([model], 16000, None, None, stamp=lambda: focus)
        t = time.perf_counter() - 1
        self.assertIsNone(phrase(segment, t))
        focus = OTHER
        heard = phrase(segment, t + 0.6)
        if heard and heard.command:
            self.assertEqual(heard.origin, FOCUS, "A paused command took the new window as its target")

    def test_ptt_delayed_callback_clips_audio_on_both_sides(self):
        gate = PressWindow()
        gate.sample(1, False, 0.9)
        gate.sample(1, True, 1.005)
        gate.sample(1, False, 1.015)
        clipped, pressed = gate.slice(VOICE, 320, 16000, 1.020, 1)
        self.assertTrue(pressed)
        self.assertEqual(clipped, QUIET[:160] + VOICE[160:480] + QUIET[480:])
        gate.sample(3, False, 1.2)
        for generation in (1, 2, 3):
            self.assertEqual(gate.slice(VOICE, 320, 16000, 1.020, generation), (b"", False))

    def test_ptt_rapid_release_repress_never_splices_turns(self):
        gate = PressWindow()
        gate.sample(0, False, 0.8)
        gate.sample(0, True, 0.9)
        gate.sample(0, False, 1.005)
        gate.sample(0, True, 1.014)
        pcm, pressed = gate.slice(VOICE, 320, 16000, 1.020, 0)
        self.assertFalse(
            pressed and any(pcm[:160]) and any(pcm[448:]),
            "A release and re-press in one callback merged distinct F8 holds",
        )

    def test_ptt_narrow_gap_across_adjacent_frames(self):
        for rate in (8000, 16000, 44100, 48000, 96000, 192000):
            with self.subTest(rate=rate):
                n = rate // 50
                pcm = bytes([1, 2]) * n
                gate = PressWindow()
                for edge, down in ((0.8, False), (0.9, True), (1.019, False), (1.023, True)):
                    gate.sample(0, down, edge)
                first, pressed = gate.slice(pcm, n, rate, 1.020, 0)
                self.assertTrue(pressed and any(first))
                self.assertEqual(gate.slice(pcm, n, rate, 1.040, 0), (b"", False))
                self.assertEqual(gate.slice(pcm, n, rate, 1.060, 0), (pcm, True))

    def test_ptt_start_does_not_skip_first_audio_frame(self):
        model = SyntheticModel("confirm seven")
        seg = Segmenter([model], 16000, None, None, mode="ptt")
        t = time.perf_counter() - 0.3
        for i in range(6):
            end = t + (i + 1) / 50
            self.assertIsNone(seg.feed(Frame(VOICE, end, end)))
        heard = seg.feed(Frame(b"", t + 0.14, t + 0.14, False))
        self.assertEqual(heard.command, Command("confirm", "7"))
        self.assertLess(heard.began, t + 0.001, "An approval first heard before the prompt may be accepted")

    def test_late_adc_audio_does_not_cross_ptt_to_hands_switch(self):
        session = Session(("ptt", 0))
        events = []

        class Device:
            def query_devices(self, *, kind):
                assert kind == "input"
                return {"default_samplerate": 16000, "max_input_channels": 1}

            def RawInputStream(self, *, callback, **kwargs):
                self.read = callback
                return self

            def __enter__(self):
                return self

            def __exit__(self, *args):
                pass

            @property
            def active(self):
                # The listener probes stream health once the synthetic queue is drained.
                session.stop.set()
                return True

        device = Device()

        def notify(kind, value):
            if kind == "ready":
                # The driver buffered a command while F8 was up, delivering
                # the bytes only after the switch to hands-free.
                device.read(QUIET, 320, SimpleNamespace(currentTime=100.0, inputBufferAdcTime=99.0), False)
                session.setting = ("hands", 1)
                for i, chunk in enumerate([VOICE] * 6 + [QUIET] * 8):
                    clock = SimpleNamespace(currentTime=100.0, inputBufferAdcTime=99.02 + i / 50)
                    device.read(chunk, 320, clock, False)
            if kind == "heard":
                events.append(value.command)
                session.stop.set()

        target = SimpleNamespace(stamp=lambda: FOCUS, held=lambda _: False)
        with patch("offline.listener.models", return_value=[SyntheticModel("Nova scroll down")]):
            listen(session, "en", notify, lambda row: None, target, device=device)
        self.assertFalse(events)

    def test_stop_has_priority_over_cancel_in_either_language(self):
        for a, b in (("cancel", "עצור"), ("stop", "בטל")):
            for texts in ([a, b], [b, a]):
                self.assertEqual(choose(texts, True)[0], Command("stop"), texts)


class Target:
    def __init__(self):
        self.focus = FOCUS
        self.sent = []
        self.hotkeys = set()
        self.conflicts = set()
        self.pressed = set()
        self.locked = False
        self.titles = {5: "First", 6: "Second"}
        self.checking = threading.Event()
        self.checked = threading.Event()
        self.allow_field = threading.Event()
        self.allow_field.set()

    def lock(self):
        assert not self.locked
        self.locked = True
        return 1

    def close(self, key):
        assert self.locked and key == 1
        self.locked = False

    def register(self, ref, key, mod, vk):
        if key in self.conflicts:
            return False
        assert key not in self.hotkeys
        self.hotkeys.add(key)
        return True

    def unregister(self, ref, key):
        self.hotkeys.remove(key)

    def held(self, vk):
        return vk in self.pressed

    def stamp(self):
        return self.focus

    def title(self, hwnd):
        return self.titles[hwnd]

    def list_windows(self):
        return list(self.titles.items())

    def screen_rect(self, screen):
        g = screen.geometry()
        scale = screen.devicePixelRatio()
        return Box(g.x(), g.y(), round(g.width() * scale), round(g.height() * scale))

    def plan(self, cmd, origin, point=None, chosen=None):
        if self.stamp() != origin:
            raise UserError("Focus changed")
        if cmd.kind == "type" or cmd.value == "paste":
            self.checking.set()
            assert self.allow_field.wait(5)
            self.checked.set()
        return SimpleNamespace(command=cmd, origin=origin, point=point, display=self.titles[chosen or 5])

    def execute(self, plan, cancel, accept):
        if cancel.is_set() or self.stamp() != plan.origin:
            raise UserError("Stopped")
        self.sent.append(plan)
        accept()


def fake_listener(session, language, notify, post, win):
    win.language = language
    notify("ready", 1.0)
    session.stop.wait(120)


class Flows(unittest.TestCase):
    def setUp(self):
        self.counts = COUNTS.lookups, COUNTS.external_attempts
        self.target = Target()
        self.w = Window()
        self.w.tabs.setCurrentIndex(self.w.desktop_index)
        self.w.show()
        self.d = self.w.desktop
        self.d.switch("hands")
        pump()

    def start(self, index=0):
        self.d.monitor_box.setCurrentIndex(index)
        self.d.start(self.target, fake_listener)
        wait(lambda: self.d.ready)
        self.assertFalse(self.d.language.isEnabled())
        self.assertFalse(self.d.wake.isEnabled())

    def tearDown(self):
        self.target.allow_field.set()
        if self.d.active:
            self.d.stop()
            wait(lambda: not self.d.active)
        self.assertFalse(self.target.locked or self.target.hotkeys)
        self.w.close()
        self.w.deleteLater()
        pump()
        self.assertEqual(self.counts, (COUNTS.lookups, COUNTS.external_attempts))

    def deliver(self, name, value="", *, wait_for_result=True, generation=None, began=None):
        d = self.d
        m = Timeline(d.mode, "route", self.w.bench.feed)
        gen = d.active.setting[1] if generation is None else generation
        heard = Heard(Command(name, value), self.target.stamp(), m, True, gen, began=began)
        d.receive(d.active, "heard", heard)
        if wait_for_result:
            wait(lambda: not m.active)
        return heard

    def test_moving_bar_between_request_and_first_paint(self):
        self.start()
        self.d.bar.status.setUpdatesEnabled(False)
        h = self.deliver("key", "enter", wait_for_result=False)
        # Focus verification completes on a worker. Wait for this proposal
        # to reach the bar while its paint acknowledgement remains blocked.
        wait(lambda: self.d.pending and self.d.pending.meter is h.meter)
        self.assertTrue(h.meter.active)
        self.assertEqual(self.d.bar.mic.text(), "Mic paused · resuming…")
        self.d.dock()
        self.d.bar.status.setUpdatesEnabled(True)
        wait(lambda: not h.meter.active)
        self.assertEqual(h.meter.outcome, "proposal")
        wait(lambda: self.d.bar.mic.text() == "Waiting for approval")

    def test_audio_warning_does_not_strand_measurement(self):
        self.start()
        self.d.bar.status.setUpdatesEnabled(False)
        h = self.deliver("hide", wait_for_result=False)
        self.d.receive(self.d.active, "warning", "Audio dropped")
        self.d.bar.status.setUpdatesEnabled(True)
        pump()
        self.assertFalse(h.meter.active, "An overwritten banner is still marked Measuring")

    def test_reset_mode_failure_never_leaves_unseen_approval(self):
        self.start()
        self.deliver("key", "enter")
        self.target.conflicts.add(702)
        self.d.bar.mode_buttons["ptt"].click()
        pump()
        self.assertEqual(self.d.mode, "hands")
        if self.d.pending:
            self.assertIn("confirm " + self.d.pending.digit, self.d.bar.status.text())

    def test_approval_waits_for_current_capture_without_freezing_expiry(self):
        self.start()
        d = self.d
        self.deliver("key", "enter")
        s = d.active
        # A custom listener does not publish microphone readiness.
        d.indicator()
        self.assertEqual(d.bar.mic.text(), "Waiting for approval")
        s.ready_generation = s.setting[1]
        d.invalidate_audio()
        s.listen_after = time.perf_counter() - 0.01
        d.pending.expires = time.perf_counter() + 1.9
        d.watch()
        self.assertEqual(d.bar.mic.text(), "Mic paused · resuming…")
        self.assertEqual(d.pending.remaining, 2)
        s.ready_generation = s.setting[1]
        d.watch()
        self.assertEqual(d.bar.mic.text(), "Waiting for approval")
        s.ready_generation = None
        d.pending.expires = time.perf_counter() - 0.01
        d.watch()
        self.assertIsNone(d.pending)
        self.assertIn("Approval expired", d.bar.status.text())
        self.assertEqual(d.bar.mic.text(), "Mic paused · resuming…")
        self.assertFalse(self.target.sent)

    def test_expiry_refreshes_indicator_in_same_message(self):
        self.start()
        d = self.d
        self.deliver("key", "enter")
        d.indicator()
        self.assertEqual(d.bar.mic.text(), "Waiting for approval")
        d.pending.expires = time.perf_counter() - 0.01
        d.watch()
        # No pump or second timer tick between the expiry and these reads.
        self.assertIn("Approval expired", d.bar.status.text())
        self.assertEqual(d.bar.mic.text(), "● Listening")
        self.assertFalse(d.pending or self.target.sent)

    def test_confirmation_started_before_prompt_after_pause(self):
        self.start()
        self.deliver("key", "enter")
        pending = self.d.pending
        model = SyntheticModel("Nova confirm", "Nova confirm " + pending.digit)
        segment = Segmenter([model], 16000, None, self.w.bench.feed, stamp=self.target.stamp)
        self.assertIsNone(phrase(segment, pending.meter.at - 0.5))
        h = phrase(segment, pending.meter.at + 0.02, tail=39)
        self.assertEqual(h.command, Command("confirm", pending.digit))
        self.d.receive(self.d.active, "heard", h)
        wait(lambda: not h.meter.active)
        self.assertFalse(self.target.sent, "Approval began before the prompt was visible")

    def test_rapid_mode_changes_drop_queued_commands(self):
        self.start()
        d = self.d
        for i in range(16):
            m = Timeline(d.mode, "route", self.w.bench.feed)
            queued = Heard(Command("scroll", "down"), FOCUS, m, True, d.active.setting[1])
            d.report("heard", queued)
            d.bar.mode_buttons["ptt" if i % 2 == 0 else "hands"].click()
            pump()
            self.assertEqual(m.outcome, "stopped")
            self.assertEqual(self.target.hotkeys, {701, 702} if i % 2 == 0 else {701})
        self.assertFalse(self.target.sent)

    def test_late_field_verification_does_not_restore_cancelled_command(self):
        self.start()
        self.target.allow_field.clear()
        old = self.deliver("type", "hello", wait_for_result=False)
        wait(self.target.checking.is_set)
        self.d.bar.reject.click()
        self.deliver("key", "enter")
        current = self.d.pending
        self.target.allow_field.set()
        wait(self.target.checked.is_set)
        self.assertIs(self.d.pending, current)
        self.assertEqual(old.meter.outcome, "stopped")
        self.assertFalse(self.target.sent)

    def test_focus_change_between_field_probe_and_result(self):
        self.start()
        self.target.allow_field.clear()
        old = self.deliver("key", "paste", wait_for_result=False)
        wait(self.target.checking.is_set)
        self.target.focus = OTHER
        self.target.allow_field.set()
        wait(lambda: not old.meter.active)
        self.assertEqual(old.meter.outcome, "failed")
        self.assertFalse(self.d.pending or self.target.sent)

    def test_restart_changes_language_and_isolates_stale_session(self):
        previous = None
        for index, language in enumerate(["", "en", "he", ""]):
            self.d.language.setCurrentIndex(self.d.language.findData(language))
            self.start(index % 3)
            if index:
                self.d.receive(previous, "closed", "stale")
                self.d.receive(previous, "warning", "stale")
                self.assertTrue(self.d.ready)
                self.assertNotIn("stale", self.d.bar.status.text())
            self.assertEqual(self.target.language, language)
            previous = self.d.active
            self.w.cancel()
            wait(lambda: not self.d.active)
            self.assertTrue(self.d.language.isEnabled())
            self.assertFalse(self.target.hotkeys or self.target.locked)

    def test_display_boundary_and_layout_change_before_approval(self):
        self.start(2)
        for index, point in [(1, (-1, -200)), (0, (0, 0)), (2, (0, -1)), (1, (-1600, 699))]:
            self.target.focus = (*FOCUS[:2], point)
            self.deliver("click")
            self.assertEqual(self.d.monitor_box.currentIndex(), index)
            self.assertEqual(self.d.pending.plan.point, point)
            self.assertEqual(self.d.overlay.geometry(), displays()[index].geometry())
            self.d.bar.reject.click()
        self.target.focus = (*FOCUS[:2], (-1601, 0))
        self.assertEqual(self.deliver("right").meter.outcome, "failed")
        self.target.focus = FOCUS
        self.deliver("double")
        with patch("offline.desktop_voice.layout_stamp", return_value=()):
            self.deliver("confirm", self.d.pending.digit)
            wait(lambda: not self.d.active)
        self.assertFalse(self.target.sent)

    def test_window_list_changes_before_immediate_switch(self):
        self.d.instant.setChecked(True)
        self.start()
        self.deliver("windows")
        self.target.titles[6] = "A different document"
        self.assertEqual(self.deliver("window", "2").meter.outcome, "failed")
        self.assertFalse(self.target.sent)

    def test_benchmark_dispatch_cannot_claim_verified_action(self):
        board = self.w.bench
        self.w.tabs.setCurrentIndex(self.w.bench_index)
        for outcome in ("sent", "proposal", "feedback", "response", "client", "preview", "replay"):
            m = Timeline("hands", "dispatch", board.feed, at=0)
            m.finish(outcome, 0.12)
            pump()
            self.assertEqual(board.current()[0].outcome, outcome)
            self.assertFalse(m.result().action)
            self.assertNotIn("Under 500", board.headline.text())
            self.assertNotIn("under 500", board.stats.text())
            self.assertNotIn("Under 500", board.table.item(board.table.rowCount() - 1, 3).text())

    def test_approval_long_unbroken_dictation_and_target_are_readable(self):
        self.start(2)
        self.target.titles[5] = "W" * 64
        self.deliver("type", "W" * 160)
        bar = self.d.bar
        self.assertEqual(self.d.pending.plan.command.value, "W" * 160)
        self.assertEqual(bar.status.text().count("W"), 224)
        self.assertGreaterEqual(bar.status.height(), bar.status.heightForWidth(bar.status.width()))
        self.assertTrue(displays()[2].geometry().contains(bar.geometry()))
        self.assertTrue(bar.rect().contains(bar.status.geometry()))
        self.assertGreaterEqual(bar.status.width(), bar.status.minimumSizeHint().width())

    def test_emergency_chord_during_warmup_releases_session(self):
        def delayed(session, lang, notify, post, target):
            session.stop.wait(5)
            notify("ready", 10.0)

        self.d.start(self.target, delayed)
        self.assertFalse(self.d.ready)
        self.assertTrue(self.target.locked)
        self.target.pressed = {17, 18, 121}
        self.d.watch()
        wait(lambda: not self.d.active)
        self.assertFalse(self.target.locked or self.target.hotkeys)
        self.assertTrue(self.w.isVisible())

    def stalled_dispatch(self):
        self.start()
        entered = threading.Event()

        def slow(plan, cancel, accept):
            entered.set()
            if cancel.wait(5):
                raise UserError("Stopped")
            raise AssertionError("Stop did not cancel execution")

        self.target.execute = slow
        self.deliver("key", "enter")
        confirm = self.deliver("confirm", self.d.pending.digit, wait_for_result=False)
        wait(entered.is_set)
        return confirm

    def test_user_closes_panel_in_middle_of_dispatch(self):
        confirm = self.stalled_dispatch()
        self.d.panel()
        self.w.close()
        wait(lambda: not self.d.active)
        self.assertEqual(confirm.meter.outcome, "stopped")
        self.assertFalse(self.w.isVisible() or self.target.hotkeys or self.target.locked)
        self.assertFalse(self.target.sent)

    def test_dispatch_return_before_cancel_first_paint(self):
        confirm = self.stalled_dispatch()
        self.d.bar.status.setUpdatesEnabled(False)
        h = self.deliver("cancel", wait_for_result=False)
        wait(lambda: self.d.executing is None)
        self.d.bar.status.setUpdatesEnabled(True)
        pump()
        self.assertFalse(self.target.sent)
        self.assertEqual(confirm.meter.outcome, "stopped")
        self.assertFalse(h.meter.active, "Cancel feedback overwritten by dispatch cancellation")
        self.assertIn("already sent", self.d.bar.status.text())
        self.assertNotIn("Cancelled.", self.d.bar.status.text())
        self.assertIsNone(self.d.last_action)

    def test_gui_backlog_does_not_send_late_commands(self):
        self.start()
        m = Timeline("hands", "route", self.w.bench.feed, at=time.perf_counter() - 3.1)
        h = Heard(Command("scroll", "down"), self.target.stamp(), m, True, 0)
        self.d.report("heard", h)
        wait(lambda: not m.active)
        self.assertFalse(self.target.sent, "A stale command ran after a GUI backlog")
        self.assertFalse(m.result().ok)
        fresh = self.deliver("scroll", "down")
        wait(lambda: self.d.executing is None)
        self.assertEqual(fresh.meter.outcome, "sent")
        self.assertEqual(len(self.target.sent), 1)

    def test_cancellation_invalidates_pending_audio_but_next_command_works(self):
        self.start()
        for source in ("bar", "speech"):
            self.deliver("key", "enter")
            m = Timeline("hands", "route", self.w.bench.feed)
            h = Heard(Command("scroll", "down"), self.target.stamp(), m, True, self.d.active.setting[1])
            self.d.report("heard", h)
            if source == "bar":
                self.d.bar.reject.click()
            else:
                self.deliver("cancel")
            wait(lambda m=m: not m.active)
            self.assertFalse(self.target.sent, "Old queued audio ran after cancellation via " + source)
            self.assertFalse(self.d.pending)
        self.deliver("scroll", "up")
        self.assertEqual([plan.command for plan in self.target.sent], [Command("scroll", "up")])

    def test_stop_survives_generation_change_during_current_session(self):
        self.start()
        self.d.switch("ptt")
        self.deliver("stop", generation=0)
        wait(lambda: not self.d.active)
        self.assertFalse(self.target.hotkeys or self.target.locked)

    def test_late_model_replies_do_not_restore_cancelled_requests(self):
        self.d.instant.setChecked(True)
        self.start()
        requests = []

        class Assistant:
            finish = threading.Event()

            def request(self, heard):
                self.cancel = threading.Event()
                requests.append(heard)

            def stop(self):
                self.finish.set()

        assistant = self.d.assistant = Assistant()
        first = self.deliver("ask", "scroll up", wait_for_result=False)
        self.d.bar.reject.click()
        self.assertTrue(assistant.cancel.is_set())
        self.assertEqual(first.meter.outcome, "stopped")
        second = self.deliver("ask", "switch windows", wait_for_result=False)
        self.assertEqual(requests, [first, second])
        self.d.report("proposal", (first, Command("scroll", "up"), None))
        pump()
        self.assertIs(self.d.asking, second)
        self.assertFalse(self.d.pending or self.target.sent)
        self.d.report("proposal", (second, Command("key", "switch windows"), None))
        wait(lambda: not second.meter.active)
        self.assertTrue(self.d.pending.from_model)
        self.assertIn("Model suggestion", self.d.bar.status.text())
        self.d.switch("ptt")
        self.assertFalse(self.d.pending or self.target.sent)

    def test_seeded_command_bursts_preserve_approval_and_display_state(self):
        # Mix five deliveries per event-loop turn so operations can supersede one
        # another while paints and verification replies are still queued.
        rng = random.Random(918273)
        options = (
            "key enter",
            "key paste",
            "type ערב טוב",
            "click",
            "click 4",
            "right 7",
            "move 2",
            "window 2",
            "windows",
            "help",
            "screen 3",
            "screen 4",
            "screen 1",
            "screen 2",
            "zoom 1",
            "zoom 9999",
            "back",
            "grid",
            "hide",
            "dock",
            "ask local?",
            "scroll up",
            "scroll down",
            "double",
            "next_screen",
            "previous_screen",
            "cancel",
            "confirm 1",
            "confirm 7",
            "approve",
            "focus",
            "reject",
            "movebar",
            "mode",
            "warning",
            "screens",
        )
        self.start()
        d = self.d
        permitted = []
        history = []
        for _ in range(100):
            meters = []
            for _ in range(5):
                action = rng.choice(options)
                if d.pending and rng.random() < 0.25:
                    action = "approve"
                history.append(action)
                if action == "focus":
                    self.target.focus = rng.choice((FOCUS, OTHER, (23, 24, (-1100, 10)), (21, 22, (50, -70))))
                elif action == "reject":
                    if d.bar.reject.isVisible():
                        d.bar.reject.click()
                elif action == "mode":
                    d.switch("ptt" if d.mode == "hands" else "hands")
                elif action == "movebar":
                    d.dock()
                elif action == "warning":
                    d.receive(d.active, "warning", "Audio warning")
                else:
                    name, _, value = action.partition(" ")
                    if name == "approve":
                        name, value = "confirm", d.pending.digit if d.pending else "3"
                    if name == "confirm" and d.pending and d.pending.digit == value:
                        permitted.append(d.pending.plan)
                    meters.append(self.deliver(name, value, wait_for_result=False).meter)
            wait(lambda: d.executing is None and d.checking is None)
            self.assertFalse(any(m.active for m in meters), history[-15:])
            self.assertEqual(self.target.hotkeys, {701, 702} if d.mode == "ptt" else {701})
            self.assertTrue(d.bar.isVisible() and d.bar.mode_buttons[d.mode].isChecked())
            self.assertEqual(bool(d.pending), d.bar.reject.isVisible(), history[-15:])
            self.assertEqual(d.area, self.target.screen_rect(d.screen))
            self.assertTrue(d.screen.geometry().contains(d.bar.geometry().center()))
            if d.grid:
                self.assertTrue(d.area.contains(d.grid.center()))
                self.assertEqual(d.grid, d.overlay.grid)
            if d.pending:
                self.assertEqual(d.pending.meter.outcome, "proposal")
                self.assertIn(d.pending.digit, d.bar.status.text())
            if d.overlay.isVisible():
                self.assertEqual(d.screen.geometry(), d.overlay.geometry())
        self.assertTrue(self.target.sent and permitted)
        for plan in self.target.sent:
            if plan.command.kind not in ("scroll", "move"):
                self.assertTrue(any(plan is p for p in permitted), plan)
        board = self.w.bench
        self.assertEqual(len(board.runs), 100)
        self.assertEqual(board.selector.count(), board.templates + len(board.runs))
        self.assertFalse(any(row.active for row in board.runs.values()))

    def test_benchmark_full_approval_and_nearest_rank(self):
        runs = []
        for i in range(1, 21):
            p = Timeline("hands_prompt", "paint", at=0)
            p.finish("proposal", 0.01)
            m = Timeline("hands", "check", at=0.49)
            m.connect(p.result())
            m.finish("switch", 0.49 + i / 1000)
            runs.append(m.result())
        text = statistics_for(runs, runs[-1])
        self.assertIn("9/20 under 500 ms", text)
        self.assertIn("P95 509.0 ms", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
