"""Seeded Meetings UI flows. Offscreen Qt, synthetic capture callbacks and intercepted model requests.

Run from the packaged Windows runtime like the other standalone UI tests. No microphone,
recordings, file dialogs, user profile, desktop input, subprocesses or live model required.
"""

import argparse
import asyncio
import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from ctypes import addressof, wintypes
from dataclasses import replace
from itertools import product
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent

from offline import UserError, meeting_audio, meeting_notes, meetings
from offline.gateway import Gateway, _failure
from offline.policy import COUNTS, Settings, parse
from offline.ui import Review, Window, application

SEED = 0x4D454554
ROUNDS = 1
TOTALS = Counter()
TITLE = "TITLE_ONLY_301 סיכום שבועי"
TEXT = "[00:00:03] TEST_DRAFT_473 פגישה עם צוות QA\n[00:01:24] Thursday 10:30, API v3. No decision."
OUTPUT = "SUMMARY_ONLY_284 הוחלט להמתין ל-QA"
TOKEN = "TEST_KEY_930"
PATH = Path(r"C:\Generated\LOCAL_ONLY_825 פגישה.wav")
MODES = ("en", "he", "whisper")


def setUpModule():
    global app, sandbox
    COUNTS.install()
    sandbox = tempfile.TemporaryDirectory()
    os.environ.update(QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=sandbox.name)
    app = application()
    if app.platformName() != "offscreen":
        raise RuntimeError("Meeting stress requires offscreen Qt")
    app.setQuitOnLastWindowClosed(False)


def tearDownModule():
    sandbox.cleanup()


def pump():
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


class Audio:
    """The worker blocks at known boundaries so UI races do not depend on sleeps."""

    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.error = None
        self.lines = [TEXT]
        self.unverified = False

    def capture(self, path, controls, cancel, publish, mode, terms):
        TOTALS["recordings"] += 1
        self.controls, self.cancel, self.publish, self.mode = controls, cancel, publish, mode
        self.started.set()
        if self.error:
            raise UserError(self.error)
        until = time.monotonic() + 7
        while not controls.stopped.wait(0.003) and not cancel.is_set():
            if time.monotonic() > until:
                raise AssertionError("Recorder never received stop")
        controls.stop()
        publish("draining", None)
        if not self.release.wait(7):
            raise AssertionError("Transcript drain never finished")
        if self.error:
            raise UserError(self.error)
        return meeting_audio.Result(84, 1, 0, path)

    def load(self, path, cancel, publish, mode, terms):
        TOTALS["imports"] += 1
        self.cancel, self.publish, self.mode = cancel, publish, mode
        self.started.set()
        if self.error:
            raise UserError(self.error)
        publish("tick", (84, None))
        for line in self.lines:
            publish("line", line)
        if not self.release.wait(7):
            raise AssertionError("Import never finished")
        return meeting_audio.Result(84, len(self.lines), 0, path, unverified=self.unverified)


class MeetingUI(unittest.TestCase):
    def setUp(self):
        self.errors = []
        self.prompts = []
        self.requests = []
        self.activity = (COUNTS.lookups, COUNTS.external_attempts)
        self.audio = Audio()
        self.response = OUTPUT
        self.approve = False
        self.dialog_hook = None
        self.enterContext(patch.object(sys, "excepthook", lambda t, e, tb: self.errors.append(e)))
        self.enterContext(
            patch.object(threading, "excepthook", lambda event: self.errors.append(event.exc_value))
        )
        self.enterContext(patch("offline.settings.load", return_value=Settings()))
        self.enterContext(patch("offline.windows.visible_apps", return_value=[]))
        self.enterContext(patch("offline.meetings.read_terms", return_value=()))
        self.forbidden = [
            self.enterContext(patch(name, side_effect=AssertionError(name)))
            for name in (
                "offline.voice.record",
                "offline.windows.select_window",
                "offline.session.run",
                "offline.desktop_voice.Desktop.start",
                "offline.gateway.resolve",
                "httpx.AsyncClient",
                "offline.locator.capture",
                "offline.ui.check_connection",
                "subprocess.Popen",
                "offline.settings.save",
                "offline.settings.reset",
                "offline.meeting_audio.speech",
            )
        ]
        self.filename = meetings.Meetings.filename
        self.enterContext(patch.object(meetings.Meetings, "filename", return_value=PATH))
        self.files = self.enterContext(patch.object(meeting_audio, "local_file", return_value=PATH))
        self.capture = self.enterContext(
            patch.object(meeting_audio, "capture", side_effect=lambda *a: self.audio.capture(*a))
        )
        self.load = self.enterContext(
            patch.object(meeting_audio, "from_wav", side_effect=lambda *a: self.audio.load(*a))
        )
        self.export = self.enterContext(
            patch.object(meeting_notes, "save", return_value=Path("Generated.docx"))
        )
        self.enterContext(patch.object(Gateway, "request_text", self.request))
        self.enterContext(patch.object(Review, "exec", lambda box: self.review(box)))
        self.w = Window()
        self.m = self.w.meetings
        from offline.microphones import Microphone

        self.device = Microphone(3, "Room", 0, 16000, True, "Room 3")
        self.m.mic.mic.setItemData(0, self.device)
        self.m.sync()
        self.w.show()
        self.index = self.w.meeting_index
        self.page(self.index)

    def tearDown(self):
        self.dialog_hook = None
        self.approve = True
        self.audio.release.set()
        if self.w.job:
            self.w.cancel()
            self.wait(lambda: not self.w.job)
        self.w.close()
        self.w.deleteLater()
        pump()
        self.assertFalse(self.errors)
        for operation in self.forbidden:
            operation.assert_not_called()
        self.assertEqual(self.activity, (COUNTS.lookups, COUNTS.external_attempts))

    def review(self, box):
        box.open()
        pump()
        self.assertTrue(box.cancel.isDefault())
        self.assertTrue(box.details.isReadOnly())
        self.prompts.append(box.details.toPlainText())
        self.assertNotIn(TOKEN, self.prompts[-1])
        if self.dialog_hook:
            self.dialog_hook()
        if self.approve:
            box.approve.click()
        else:
            for event in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                app.sendEvent(box, QKeyEvent(event, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
            self.assertFalse(box.isVisible())
        return box.result()

    async def request(self, body):
        TOTALS["model_requests"] += 1
        self.requests.append(body)
        if self.response == "wait":
            await asyncio.sleep(7)
            raise AssertionError("Pending generation did not stop")
        if isinstance(self.response, int):
            raise _failure(self.response, True)
        if self.response == "empty":
            return json.dumps(dict.fromkeys(meeting_notes.FIELDS, []))
        if self.response == "invalid":
            return '{"summary": "incomplete"}'
        return json.dumps(
            dict(summary=[self.response], minutes=["בדיקות API"], decisions=[], actions=[], open_questions=[])
        )

    def wait(self, condition):
        until = time.monotonic() + 6
        while not condition():
            self.assertFalse(self.errors)
            self.w.process_events()
            pump()
            if time.monotonic() > until:
                self.fail(f"Stalled job {self.w.job}: {self.m.state.text()} / {self.m.notice.text()}")
            time.sleep(0.001)
        pump()
        self.assertFalse(self.errors)

    def page(self, index):
        self.w.tabs.buttons[index].click()
        pump()
        self.assertEqual(self.w.tabs.currentIndex(), index)

    def connected(self):
        self.w.cfg = Settings(
            url="https://model.invalid/v1", model="DeepSeek-Generated", images=True, structured=True
        )
        self.w.key = TOKEN
        self.w.sync()

    def idle(self):
        self.wait(lambda: self.w.job is None)
        self.assertIsNone(self.m.badge)
        self.assertIsNone(self.m.controls)
        self.assertFalse(self.w.timer.isActive())
        self.assertFalse(self.m.transcript.isReadOnly())
        self.assertTrue(self.m.record.isEnabled())
        self.assertTrue(self.w.tabs.isTabEnabled(self.w.desktop_index))
        self.private()

    def private(self):
        w = self.w
        activity = " ".join(
            [
                w.desktop.typed.text(),
                w.checks.toPlainText(),
                w.footer.text(),
                str(w.bench.runs),
            ]
        )
        for secret in ("TEST_DRAFT_473", "LOCAL_ONLY_825", "SUMMARY_ONLY_284", "TITLE_ONLY_301", TOKEN):
            self.assertNotIn(secret, activity)

    def choose(self, widget, value):
        index = widget.findData(value)
        self.assertGreaterEqual(index, 0)
        widget.setCurrentIndex(index)
        self.assertEqual(widget.currentData(), value)

    def generate(self):
        self.approve = True
        self.assertTrue(self.m.generate.isEnabled())
        count = len(self.requests)
        self.m.generate.click()
        self.idle()
        self.assertGreater(len(self.requests), count)

    def record(self, mode="he", active=True):
        self.audio = Audio()
        self.approve = True
        self.choose(self.m.mode, mode)
        self.m.record.click()
        self.wait(self.audio.started.is_set)
        self.assertEqual(self.audio.mode, mode)
        self.assertEqual(self.w.job, "meeting_record")
        m = self.m
        self.assertTrue(m.badge.isVisible())
        self.assertFalse(m.pause.isEnabled())
        self.assertFalse(m.open.isEnabled())
        self.assertFalse(m.generate.isEnabled())
        self.assertTrue(m.transcript.isReadOnly())
        self.assertFalse(self.w.tabs.isTabEnabled(self.w.desktop_index))
        self.assertFalse(self.w.tabs.isTabEnabled(self.w.connection_index))
        if active:
            self.audio.publish("active", None)
            self.audio.publish("line", TEXT)
            self.audio.publish("tick", (84, -20))
            self.wait(lambda: m.talking and m.duration == 84)
            self.assertEqual(m.clock.text(), "00:01:24")
            self.assertEqual(m.transcript.toPlainText(), TEXT)
            self.assertEqual(m.pause.text(), m.badge.pause.text())
        return self.audio

    def stop(self, source):
        m, w = self.m, self.w
        if source == "shortcut":
            # Local MSG only. No key state or hotkey registered with the operating system.
            msg = wintypes.MSG()
            msg.message, msg.wParam = 0x312, 703
            w.stop_handle = 1
            try:
                self.assertTrue(w.nativeEvent(b"windows_generic_MSG", addressof(msg))[0])
            finally:
                w.stop_handle = None
        elif source == "window":
            w.close()
        elif source == "badge-close":
            m.badge.close()
        else:
            {"main": m.record, "badge": m.badge.stop, "footer": w.cancel_button}[source].click()
        self.assertTrue(self.audio.controls.stopped.is_set() or self.audio.cancel.is_set())
        self.wait(lambda: m.badge is None)
        self.assertFalse(m.talking)
        self.audio.release.set()
        self.idle()
        if source == "window":
            self.assertFalse(w.isVisible())
            w.show()
            pump()
        self.assertFalse(w.pending_close)

    def test_resized_primary_actions(self):
        m, w = self.m, self.w
        for width, height in ((1016, 740), (745, 531), (545, 430), (1016, 740)):
            with self.subTest(width=width, height=height):
                w.resize(width, height)
                pump()
                self.assertLessEqual(w.width(), width)
                m.transcript.clear()
                pump()
                self.assertFalse(m.export.isVisible() or m.generate.isVisible())
                for control in (m.record, m.recipient, m.mic.mic, m.mic.test, m.mic.meter):
                    self.assertTrue(control.isVisible())
                    self.assertFalse(control.visibleRegion().isEmpty(), control.accessibleName())
                    self.assertLessEqual(control.mapTo(w, control.rect().bottomRight()).x(), width)
                self.assertTrue(m.record.isEnabled())
                self.assertFalse(m.generate.isEnabled())
                self.assertIn("server", m.recipient.text())
                m.transcript.setPlainText(TEXT)
                pump()
                for control in (m.export, m.language, m.generate):
                    self.assertTrue(control.isVisible() and not control.visibleRegion().isEmpty())
                    self.assertLessEqual(control.mapTo(w, control.rect().bottomRight()).x(), width)
                self.assertTrue(m.export.isEnabled())
                self.assertFalse(m.generate.isEnabled())

    def test_handoff_after_spoken_consent(self):
        w, m = self.w, self.m
        self.page(w.desktop_index)
        self.assertEqual(m.voice_blocker(), "")
        self.assertEqual(m.voice_language(), "Hebrew + English terms")
        self.choose(m.mode, "en")
        self.assertEqual(m.voice_language(), "English")
        with patch.object(w.desktop, "active", object()):
            self.assertFalse(m.start_from_voice(microphone=self.device))
        self.assertEqual(w.tabs.currentIndex(), w.desktop_index)
        m.next_folder = Path(sandbox.name)
        self.assertIn("folder", m.voice_blocker())
        self.assertFalse(m.start_from_voice(microphone=self.device))
        m.next_folder = None
        m.previous = (OUTPUT, "he", False)
        self.assertIn("New meeting", m.voice_blocker())
        m.previous = None
        m.transcript.setPlainText(TEXT)
        self.assertIn("New meeting", m.voice_blocker())
        self.assertFalse(m.start_from_voice(microphone=self.device))
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        m.clear()
        self.files.side_effect = UserError("Invalid microphone folder")
        self.assertFalse(m.start_from_voice(microphone=self.device))
        self.files.side_effect = None
        self.capture.assert_not_called()
        self.page(w.desktop_index)
        self.assertFalse(m.start_from_voice())
        self.assertFalse(m.start_recording(voice_wake="nova"))
        self.assertFalse(m.start_from_voice("unknown", microphone=self.device))
        self.assertTrue(m.start_from_voice("computer", microphone=self.device))
        self.assertEqual(m.controls.wake, "computer")
        self.assertEqual(m.controls.microphone, self.device)
        self.assertEqual(w.tabs.currentIndex(), self.index)
        self.wait(self.audio.started.is_set)
        self.assertEqual(self.audio.mode, "en")
        self.assertFalse(m.start_from_voice(microphone=self.device))
        self.audio.publish("active", None)
        self.wait(lambda: m.talking)
        self.assertTrue(m.badge.hint.isVisible())
        self.assertIn("Computer, stop recording", m.badge.hint.text())
        self.assertIn("מחשב, עצור הקלטה", m.badge.hint.text())
        self.assertIn("מחשב, השהה הקלטה", m.notice.text())
        self.audio.publish("spoken_pause", None)
        self.audio.publish("spoken_pause", None)
        self.wait(lambda: self.audio.controls.snapshot()[1])
        self.assertEqual(self.audio.controls.snapshot(), (1, True))
        self.audio.publish("paused", None)
        self.wait(lambda: "Resume" in m.badge.hint.text())
        self.assertNotIn("stop recording", m.badge.hint.text())
        self.audio.publish("spoken_stop", None)
        self.wait(self.audio.controls.stopped.is_set)
        self.audio.release.set()
        self.idle()
        self.capture.assert_called_once()
        self.assertFalse(self.prompts)
        self.assertFalse(self.requests)

    def test_spoken_controls_discard_late_and_paused_events(self):
        m, w = self.m, self.w
        self.assertTrue(m.start_from_voice(microphone=self.device))
        self.wait(self.audio.started.is_set)
        self.audio.publish("active", None)
        self.wait(lambda: m.talking)
        hint = m.badge.hint.text()
        self.audio.publish("spoken_noise", (0, True))
        self.wait(lambda: "Continuous sound" in m.badge.hint.text())
        self.audio.publish("spoken_noise", (0, False))
        self.wait(lambda: m.badge.hint.text() == hint)
        with patch("offline.meetings.perf_counter", return_value=10.0):
            for event in ("spoken_pause", "spoken_stop"):
                self.audio.publish(event, (0, 7.99))
                self.audio.publish(event, (2, 9.99))
                self.audio.publish(event, (0, 10.5))
            w.process_events()
            self.assertEqual(m.controls.snapshot(), (0, False))
            self.assertFalse(m.controls.stopped.is_set())
            self.audio.publish("spoken_pause", (0, 8.0))
            self.audio.publish("spoken_stop", (1, 9.99))
            self.audio.publish("spoken_pause", (1, 9.99))
            w.process_events()
            self.assertEqual(m.controls.snapshot(), (1, True))
            self.assertFalse(m.controls.stopped.is_set())
            m.pause.click()
            self.audio.publish("spoken_stop", (0, 9.99))
            w.process_events()
            self.assertEqual(m.controls.snapshot(), (2, False))
            self.assertFalse(m.controls.stopped.is_set())
            self.audio.publish("spoken_stop", (2, 9.99))
            self.wait(self.audio.controls.stopped.is_set)
        self.audio.release.set()
        self.idle()

    def test_failed_voice_stays_off_after_noise(self):
        m = self.m
        self.assertTrue(m.start_from_voice(microphone=self.device))
        self.wait(self.audio.started.is_set)
        self.audio.publish("active", None)
        self.wait(lambda: m.talking)
        self.audio.publish("spoken_unavailable", None)
        self.wait(lambda: "Voice off" in m.badge.hint.text())
        self.audio.publish("spoken_noise", (0, False))
        self.audio.publish("spoken_stop", (0, time.perf_counter()))
        self.w.process_events()
        self.assertIn("Voice off", m.badge.hint.text())
        self.assertFalse(m.controls.stopped.is_set())
        self.stop("badge")

    def test_quick_record_and_reset_title(self):
        m = self.m
        with patch.object(meetings.QFileDialog, "getSaveFileName", side_effect=AssertionError):
            first = self.filename(m, "record")
            second = self.filename(m, "record")
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, Path(sandbox.name).resolve() / "Freefall On-Prem" / "Meetings")
        self.assertEqual(first.suffix, ".wav")
        with patch.object(meetings.QFileDialog, "getExistingDirectory", return_value=sandbox.name):
            m.choose.click()
        self.assertEqual(self.filename(m, "record").parent, Path(sandbox.name).resolve())
        m.title.setText(TITLE)
        self.record()
        self.assertEqual(len(self.prompts), 1)
        self.assertIn(m.voice_language(), self.prompts[0])
        self.assertFalse(m.badge.hint.isVisible())
        self.assertEqual(m.title.text(), TITLE)
        self.assertIsNone(m.next_folder)
        self.assertFalse(getattr(m.controls, "wake", None))
        self.stop("main")
        m.export.click()
        self.record()
        self.assertFalse(m.title.text())
        self.stop("main")

    def test_complete_wav_language_retry_keeps_edits_until_reviewed(self):
        m = self.m
        audio = self.record("he")
        self.stop("main")
        self.assertFalse(m.partial)
        self.assertTrue(m.retry.isVisible())
        m.transcript.appendPlainText("Corrected name")
        original = m.transcript.toPlainText()
        self.choose(m.mode, "en")
        self.choose(m.language, "en")
        audio.lines = ["[00:00:00] Replacement transcript"]
        m.retry.click()
        self.assertIn("English", self.prompts[-1])
        self.approve = False
        self.idle()
        self.assertIn(audio.lines[0], self.prompts[-1])
        self.assertEqual(m.transcript.toPlainText(), original)
        self.assertTrue(m.unsaved)
        self.assertFalse(m.partial or m.unverified)
        m.export.click()
        self.assertEqual(self.export.call_args.args[-1], "he")
        self.approve = True
        m.retry.click()
        self.idle()
        self.assertEqual(audio.mode, "en")
        self.assertEqual(m.transcript.toPlainText(), audio.lines[0])
        self.assertTrue(m.unsaved)
        self.choose(m.mode, "he")
        self.choose(m.language, "he")
        m.export.click()
        self.assertEqual(self.export.call_args.args[-1], "en")
        self.assertFalse(self.requests)

    def test_retry_keeps_complete_transcript_on_empty_cancel_and_late_edit(self):
        m = self.m
        audio = self.record("en")
        self.stop("main")
        self.choose(m.mode, "whisper")
        audio.lines = []
        m.retry.click()
        self.idle()
        self.assertIn("unchanged", m.notice.text())
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        self.audio = Audio()
        self.audio.lines = ["New recognition"]
        m.retry.click()
        self.wait(self.audio.started.is_set)
        self.w.cancel()
        self.audio.release.set()
        self.idle()
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        m.retry.click()
        self.dialog_hook = lambda: m.transcript.appendPlainText("Late edit")
        self.idle()
        self.dialog_hook = None
        self.assertEqual(m.transcript.toPlainText(), TEXT + "\nLate edit")
        self.assertEqual(m.transcript_mode, "en")
        self.assertFalse(m.partial or m.unverified)
        self.assertFalse(self.requests)

    def test_partial_retry_and_draft_recovery(self):
        self.connected()
        m = self.m
        m.open.click()
        self.wait(lambda: m.transcript.toPlainText() == TEXT)
        self.w.cancel_button.click()
        self.audio.release.set()
        self.idle()
        m.transcript.appendPlainText("Manual correction")
        edited = m.transcript.toPlainText()
        self.assertTrue(m.warning.isVisible())
        m.generate.click()
        self.assertIn("Partial transcript", self.prompts[-1])
        self.assertFalse(self.requests)
        self.approve = True
        self.audio.error = "Simulated import failure"
        m.retry.click()
        self.idle()
        self.assertEqual(m.transcript.toPlainText(), edited)
        self.assertTrue(m.partial)
        self.audio.error = None
        m.retry.click()
        self.idle()
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        self.assertFalse(m.partial)
        self.assertFalse(self.requests)
        self.generate()
        m.notes.appendPlainText("Handwritten correction")
        old = m.notes.toPlainText()
        m.transcript.appendPlainText("Correction")
        self.assertTrue(m.draft.isVisible())
        m.draft.click()
        self.assertIn(old, self.export.call_args.args[2])
        self.assertNotEqual(old, self.export.call_args.args[2])
        self.generate()
        new = m.notes.toPlainText()
        m.restore.click()
        self.assertEqual(old, m.notes.toPlainText())
        self.assertTrue(m.stale)
        m.restore.click()
        self.assertEqual(new, m.notes.toPlainText())
        self.assertFalse(m.stale)

    def test_audio_loss_survives_retry_summary_and_both_exports(self):
        self.connected()
        m = self.m
        audio = self.record()
        audio.publish("dropout", 1)
        audio.publish("dropout", 2)
        audio.publish("tick", (85, -29))
        self.wait(lambda: m.duration == 85)
        self.assertEqual(m.dropouts, 2)
        self.assertTrue(m.warning.isVisible())
        self.assertIn("gap", m.badge.clock.text().lower())
        self.stop("main")
        self.assertTrue(m.partial and m.retry.isVisible())
        m.title.setText(TITLE)
        # Local retries can improve the words but cannot restore lost samples.
        audio.lines = ["Recovered text from saved audio"]
        m.retry.click()
        self.idle()
        self.assertEqual(m.transcript.toPlainText(), audio.lines[0])
        self.assertEqual(m.dropouts, 2)
        self.assertTrue(m.partial and m.warning.isVisible())
        m.export.click()
        self.assertIn("Partial transcript", self.export.call_args.args[1])
        self.assertIn(TITLE, self.export.call_args.args[1])
        self.assertEqual(self.export.call_args.args[2:4], ("", audio.lines[0]))
        self.approve = False
        m.generate.click()
        self.assertIn("Partial transcript", self.prompts[-1])
        self.assertFalse(self.requests)
        self.generate()
        system, user = self.requests[-1]["messages"]
        self.assertIn("incomplete", system["content"].lower())
        self.assertIn("missing decisions", system["content"].lower())
        self.assertEqual(json.loads(user["content"])["content"], audio.lines[0])
        self.assertTrue(m.warning.isVisible() and m.partial)
        self.assertIn("2", m.warning.text())
        self.assertIn(OUTPUT, m.notes.toPlainText())
        m.export.click()
        self.assertIn("Partial transcript", self.export.call_args.args[1])
        self.assertEqual(self.export.call_args.args[2:4], (m.notes.toPlainText(), ""))
        m.new.click()
        self.assertFalse(m.partial or m.dropouts or m.warning.isVisible())
        m.transcript.setPlainText("Fresh complete transcript")
        self.generate()
        self.assertNotIn("This recording is incomplete", self.requests[-1]["messages"][0]["content"])

    def test_import_without_recording_history(self):
        self.connected()
        m = self.m
        self.audio.unverified = True
        self.audio.release.set()
        m.open.click()
        self.idle()
        self.assertTrue(m.unverified and m.warning.isVisible())
        self.assertIn("completeness unknown", m.warning.text())
        m.export.click()
        self.assertIn("completeness unknown", self.export.call_args.args[1])
        self.generate()
        self.assertIn("cannot verify", self.prompts[-1])
        self.assertIn("completeness is unknown", self.requests[-1]["messages"][0]["content"])
        m.export.click()
        self.assertIn("completeness unknown", self.export.call_args.args[1])
        m.new.click()
        self.assertFalse(m.unverified or m.warning.isVisible())

    def test_partial_status_cannot_change_inside_send_review(self):
        self.connected()
        m = self.m
        m.transcript.setPlainText(TEXT)
        self.approve = True
        self.dialog_hook = lambda: setattr(m, "partial", True)
        m.generate.click()
        self.assertFalse(self.requests or self.w.job)
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        self.assertFalse(m.notes.toPlainText())
        self.assertIn("review", m.notice.text().lower())

    def test_idle_and_denied_consent(self):
        m, w = self.m, self.w
        self.connected()
        for i in range(w.tabs.count()):
            self.page(i)
        self.page(self.index)
        self.assertFalse(self.prompts)
        self.assertIsNone(m.badge)
        self.capture.assert_not_called()
        self.load.assert_not_called()
        self.assertFalse(self.requests)
        m.record.click()
        self.assertEqual(len(self.prompts), 1)
        self.assertIn(str(PATH), self.prompts[0])
        self.assertIn("microphone", self.prompts[0].lower())
        m.transcript.setPlainText(TEXT)
        for button in (m.new, m.open, m.record, m.generate):
            button.click()
            pump()
            self.assertEqual(m.transcript.toPlainText(), TEXT)
            self.assertIsNone(w.job)
        self.assertIn(parse(w.cfg).url, self.prompts[-1])
        self.assertIn(w.cfg.model, self.prompts[-1])
        self.assertTrue(w.isVisible())
        w.close()
        self.assertTrue(w.isVisible())
        self.capture.assert_not_called()
        self.load.assert_not_called()
        self.assertFalse(self.requests)
        self.export.assert_not_called()
        self.idle()

    def test_recording_matrix(self):
        rng = random.Random(SEED)
        sources = ("main", "badge", "badge-close", "footer", "shortcut", "window")
        phases = ("starting", "recording", "paused")
        runs = list(product(sources, phases, MODES)) * ROUNDS
        rng.shuffle(runs)
        m, w = self.m, self.w
        self.connected()
        for i, (source, phase, mode) in enumerate(runs):
            with self.subTest(index=i, source=source, phase=phase, mode=mode):
                audio = self.record(mode, phase != "starting")
                self.page(w.bench_index)
                self.assertTrue(m.badge.isVisible())
                self.assertFalse(w.desktop.active)
                self.page(self.index)
                if phase != "starting":
                    for j in range(2 * rng.randint(1, 3) + (phase == "paused")):
                        rng.choice([m.badge.pause, m.pause]).click()
                        paused = not j % 2
                        self.assertEqual(audio.controls.snapshot(), (j + 1, paused))
                        self.assertEqual(m.badge.pause.text(), m.pause.text())
                        audio.publish("paused" if paused else "active", None)
                        w.process_events()
                        self.assertEqual("REC" in m.badge.clock.text(), not paused)
                self.stop(source)
                self.assertFalse(self.requests)
                m.new.click()
                self.assertFalse(m.unsaved)
                self.assertFalse(m.transcript.document().isUndoAvailable())
                self.assertFalse(m.notes.toPlainText())
                self.assertFalse(m.transcript.toPlainText())
                self.assertEqual(m.clock.text(), "00:00:00")

    def test_normal_stop_keeps_final_recognition(self):
        m = self.m
        audio = self.record()
        m.badge.stop.click()
        self.wait(lambda: m.badge is None)
        self.assertFalse(audio.cancel.is_set())
        audio.publish("line", "[00:01:25] Final action")
        audio.release.set()
        self.idle()
        self.assertEqual(m.transcript.toPlainText(), TEXT + "\n[00:01:25] Final action")
        self.assertFalse(self.requests)

    def test_stale_callbacks_and_cancel_drain(self):
        w, m = self.w, self.m
        previous = self.record()
        self.stop("main")
        current = self.record()
        for event, value in (
            ("line", "OLD_SESSION"),
            ("tick", (921, -23)),
            ("paused", None),
            ("draining", None),
        ):
            previous.publish(event, value)
        w.process_events()
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        self.assertEqual(m.duration, 84)
        self.assertTrue(m.badge.isVisible())
        m.badge.stop.click()
        self.wait(lambda: m.badge is None)
        self.assertFalse(m.record.isEnabled())
        self.assertFalse(current.cancel.is_set())
        w.cancel_button.click()
        self.assertTrue(current.cancel.is_set())
        current.release.set()
        self.idle()
        m.new.click()
        current.publish("line", "OLD_SESSION")
        w.process_events()
        self.assertFalse(m.transcript.toPlainText())
        self.assertFalse(m.unsaved)

    def test_cancel_drain_preserves_recording_failure(self):
        audio = self.record()
        self.m.badge.stop.click()
        self.wait(lambda: self.m.badge is None)
        self.w.cancel_button.click()
        self.assertTrue(audio.cancel.is_set())
        audio.error = "The WAV could not be finalized. Check the disk and keep any partial file."
        audio.release.set()
        self.idle()
        self.assertEqual(self.m.notice.text(), audio.error)
        self.assertEqual(self.w.footer.text(), "Meeting action incomplete")
        self.assertTrue(self.m.partial and self.m.interrupted)
        self.assertEqual(self.m.saved, PATH)
        self.assertEqual(self.m.transcript.toPlainText(), TEXT)

    def test_file_selection_errors_then_retry(self):
        m = self.m
        self.approve = True
        m.transcript.setPlainText(TEXT)
        for button in (m.record, m.open, m.export):
            with self.subTest(button=button.text()):
                with patch.object(m, "filename", return_value=None):
                    button.click()
                self.assertFalse(self.prompts)
                self.assertEqual(m.transcript.toPlainText(), TEXT)
                self.idle()
        self.files.side_effect = UserError("No generated folder")
        for button in (m.record, m.open):
            with self.subTest(button=button.text()):
                button.click()
                self.assertIn("generated folder", m.notice.text())
                self.assertEqual(m.transcript.toPlainText(), TEXT)
                self.idle()
        self.capture.assert_not_called()
        self.load.assert_not_called()
        self.export.assert_not_called()
        self.files.side_effect = None
        for button in (m.record, m.open):
            with self.subTest(worker=button.text()):
                self.audio.error = "Generated device error"
                button.click()
                self.idle()
                self.assertIn(self.audio.error, m.notice.text())
        self.record()
        self.stop("badge")
        self.assertFalse(self.requests)

    def test_closed_recorder_decline_discard(self):
        self.record()
        self.approve = False
        self.w.close()
        self.assertTrue(self.audio.controls.stopped.is_set())
        self.audio.release.set()
        self.idle()
        self.assertFalse(self.w.pending_close)
        self.assertTrue(self.w.isVisible())
        self.assertEqual(self.m.transcript.toPlainText(), TEXT)
        self.assertTrue(self.m.unsaved)
        self.assertFalse(self.requests)

    def test_import_edit_bidi_and_export(self):
        m, w = self.m, self.w
        self.connected()
        self.approve = True
        for mode, lang in product(MODES, ("he", "en")):
            with self.subTest(mode=mode, lang=lang):
                m.new.click()
                self.audio = Audio()
                self.choose(m.mode, mode)
                self.choose(m.language, lang)
                m.title.setText(TITLE)
                before = len(self.requests)
                m.open.click()
                self.wait(lambda: m.transcript.toPlainText() == TEXT)
                self.assertEqual(w.job, "meeting_import")
                self.assertIsNone(m.badge)
                self.assertEqual(mode, self.audio.mode)
                self.assertFalse(m.record.isEnabled())
                self.audio.release.set()
                self.idle()
                self.capture.assert_not_called()
                self.assertEqual(len(self.requests), before)
                m.transcript.appendPlainText("תיקון • UTC+2, QA 10:45 • טיוטה\u202e")
                reviewed = m.transcript.toPlainText()
                self.generate()
                self.assertEqual(m.notes_lang, lang)
                self.assertEqual(m.views.currentIndex(), 1)
                self.assertEqual(m.transcript.toPlainText(), reviewed)
                notes = m.notes.toPlainText()
                self.assertIn(OUTPUT, notes)
                for heading in meeting_notes.LABELS[lang]:
                    self.assertIn(heading, notes)
                self.assertFalse(m.stale)
                body = self.requests[-1]
                self.assertNotIn("structured_outputs", body)
                self.assertNotIn("tools", body)
                self.assertEqual(body["model"], w.cfg.model)
                system, user = body["messages"]
                self.assertIn("Hebrew" if lang == "he" else "English", system["content"])
                self.assertEqual(user["role"], "user")
                self.assertEqual(
                    json.loads(user["content"]),
                    {"source": "transcript", "content": reviewed.replace("\u202e", "")},
                )
                raw = json.dumps(body, ensure_ascii=False)
                for secret in (TOKEN, TITLE, "LOCAL_ONLY_825", "image_url", "data:audio"):
                    self.assertNotIn(secret, raw)
                m.notes.appendPlainText("עריכה ידנית v2")
                self.choose(m.language, "he" if lang == "en" else "en")
                m.export.click()
                self.assertEqual(self.export.call_args.args[1:], (TITLE, m.notes.toPlainText(), "", lang))
                self.assertTrue(m.unsaved)
                m.tabs[0].click()
                m.export.click()
                self.assertEqual(self.export.call_args.args[1:4], (TITLE, "", reviewed))
                self.assertEqual(self.export.call_args.args[-1], "en" if mode == "en" else "he")
                self.assertFalse(m.unsaved)

    def test_cancel_import_is_local(self):
        self.connected()
        m = self.m
        m.open.click()
        self.wait(lambda: m.transcript.toPlainText() == TEXT)
        self.w.cancel_button.click()
        self.assertTrue(self.audio.cancel.is_set())
        self.audio.release.set()
        self.idle()
        self.assertTrue(m.unsaved)
        self.assertEqual(m.transcript.toPlainText(), TEXT)
        self.capture.assert_not_called()
        self.assertFalse(self.requests)

    def test_late_import_line_after_user_cancel(self):
        m, w = self.m, self.w
        m.open.click()
        self.wait(lambda: m.transcript.toPlainText() == TEXT)
        w.cancel_button.click()
        self.assertTrue(self.audio.cancel.is_set())
        self.audio.publish("line", "Late decoded words")
        self.audio.release.set()
        self.idle()
        self.assertEqual(m.transcript.toPlainText(), TEXT)

    def test_quick_repause_with_queued_resume_ack(self):
        m, w = self.m, self.w
        audio = self.record()
        m.pause.click()
        audio.publish("paused", None)
        w.process_events()
        m.badge.pause.click()
        audio.publish("active", None)
        m.pause.click()
        self.assertTrue(audio.controls.snapshot()[1])
        w.process_events()
        self.assertNotIn("REC", m.badge.clock.text())
        audio.publish("paused", None)
        w.process_events()
        self.stop("main")

    def test_local_callback_bursts(self):
        rng = random.Random(SEED)
        self.connected()
        self.approve = True
        for count in (0, 1, 31, 256, 1024):
            with self.subTest(lines=count):
                self.audio = Audio()
                self.audio.lines = [
                    f"[{meeting_audio.timestamp(i * 10)}] {rng.choice(('בדיקת QA', 'API report', 'תאריך 23/12'))} #{i}"
                    for i in range(count)
                ]
                self.audio.release.set()
                self.m.open.click()
                self.idle()
                self.assertEqual(self.m.transcript.toPlainText(), "\n".join(self.audio.lines))
                self.assertEqual(self.m.generate.isEnabled(), bool(count))
                self.assertEqual(self.m.unsaved, bool(count))
                self.assertFalse(self.requests)

    def test_recheck_destination_at_approval(self):
        w, m = self.w, self.m
        m.transcript.setPlainText(TEXT)
        self.assertFalse(m.generate.isEnabled())
        self.connected()
        self.approve = True
        for change in ("key", "url", "model", "transcript", "language"):
            with self.subTest(change=change):
                self.connected()
                m.transcript.setPlainText(TEXT)
                self.choose(m.language, "he")

                def mutate(change=change):
                    if change == "key":
                        w.key = ""
                    elif change == "url":
                        w.cfg = replace(w.cfg, url="https://other.invalid/")
                    elif change == "model":
                        w.cfg = replace(w.cfg, model="updated")
                    elif change == "transcript":
                        m.transcript.appendPlainText("הערה")
                    else:
                        self.choose(m.language, "en")

                self.dialog_hook = mutate
                m.generate.click()
                self.dialog_hook = None
                self.idle()
                self.assertFalse(self.requests)
                self.assertFalse(m.notes.toPlainText())

    def test_repeated_export_stale_and_dirty_state(self):
        m = self.m
        self.connected()
        m.transcript.setPlainText(TEXT)
        self.generate()
        m.tabs[0].click()
        for _ in range(2):
            m.export.click()
            self.assertTrue(m.unsaved)
        m.tabs[1].click()
        self.export.side_effect = UserError("Export failed")
        m.export.click()
        self.assertTrue(m.unsaved)
        self.export.side_effect = None
        m.export.click()
        self.assertFalse(m.unsaved)
        m.tabs[0].click()
        m.transcript.appendPlainText("Correction")
        m.tabs[1].click()
        self.assertTrue(m.stale)
        self.assertTrue(m.notes.isReadOnly())
        self.assertFalse(m.export.isEnabled())
        count = self.export.call_count
        m.export.click()
        self.assertEqual(count, self.export.call_count)
        self.generate()
        self.assertFalse(m.stale)
        self.assertTrue(m.export.isEnabled())
        m.tabs[0].click()
        m.export.click()
        self.assertTrue(m.unsaved)
        self.approve = False
        m.new.click()
        self.assertTrue(m.notes.toPlainText())
        self.assertTrue(m.unsaved)

    def test_summary_errors_preserve_previous_edit_then_retry(self):
        m = self.m
        self.connected()
        m.transcript.setPlainText(TEXT)
        self.generate()
        m.notes.appendPlainText("Manual correction")
        notes = m.notes.toPlainText()
        for error in (401, 403, 404, 413, 422, 429, 500, "invalid"):
            with self.subTest(response=error):
                self.response = error
                self.generate()
                self.assertEqual(m.notes.toPlainText(), notes)
                self.assertEqual(m.transcript.toPlainText(), TEXT)
                self.assertTrue(m.unsaved)
                self.assertTrue(m.generate.isEnabled())
                self.assertNotIn(TOKEN, m.notice.text())
                self.assertNotIn(TEXT, m.notice.text())
                if isinstance(error, int):
                    self.assertIn(str(error), m.notice.text())
        self.response = "Retry succeeded"
        self.generate()
        self.assertIn("Retry succeeded", m.notes.toPlainText())

    def test_stop_pending_notes_and_late_success(self):
        m, w = self.m, self.w
        self.connected()
        m.transcript.setPlainText(TEXT)
        self.generate()
        notes = m.notes.toPlainText()
        self.response = "wait"
        m.generate.click()
        self.wait(lambda: len(self.requests) == 2)
        self.assertTrue(m.notes.isReadOnly())
        self.assertFalse(m.generate.isEnabled())
        self.assertFalse(m.record.isEnabled())
        w.cancel_button.click()
        self.idle()
        self.assertEqual(m.notes.toPlainText(), notes)
        started = threading.Event()

        def returns_after_stop(cfg, key, text, lang, stop, status, *, partial=False, unverified=False):
            started.set()
            if not stop.wait(6):
                raise AssertionError("Stop was not delivered")
            return "LATE_RESULT"

        with patch.object(meeting_notes, "generate", returns_after_stop):
            m.generate.click()
            self.wait(started.is_set)
            w.cancel_button.click()
            self.idle()
        self.assertEqual(m.notes.toPlainText(), notes)
        self.assertEqual(m.transcript.toPlainText(), TEXT)

    def test_programmatic_revision_during_generation(self):
        # Read-only blocks keyboard edits. An application callback can still
        # change the document while the server is preparing the prior revision.
        m = self.m
        self.connected()
        m.transcript.setPlainText(TEXT)
        self.generate()
        previous = m.notes.toPlainText()
        started, release = threading.Event(), threading.Event()

        async def delayed(server, payload):
            started.set()
            if not release.wait(6):
                raise AssertionError("Delayed request never released")
            return await self.request(payload)

        self.response = "OBSOLETE_RESULT"
        with patch.object(Gateway, "request_text", delayed):
            m.generate.click()
            try:
                self.wait(started.is_set)
                self.assertTrue(m.transcript.isReadOnly())
                m.transcript.appendPlainText("Correction received")
            finally:
                release.set()
            self.idle()
        self.assertEqual(m.transcript.toPlainText(), TEXT + "\nCorrection received")
        self.assertEqual(m.notes.toPlainText(), previous)
        self.assertTrue(m.stale)
        self.assertFalse(m.export.isEnabled())

    def test_long_meeting_only_after_consent(self):
        m = self.m
        self.connected()
        text = "\n".join(f"{i:04} {TEXT}" for i in range(850))
        m.transcript.setPlainText(text)
        m.generate.click()
        self.assertFalse(self.requests)
        self.generate()
        self.assertEqual(len(self.prompts), 2)
        self.assertIn("multiple", self.prompts[-1].lower())
        messages = [json.loads(r["messages"][-1]["content"]) for r in self.requests]
        self.assertGreater(len(messages), 4)
        self.assertEqual("".join(x["content"] for x in messages if x["source"] == "part"), text)
        self.assertEqual(messages[-1]["source"], "notes")
        self.assertEqual(m.transcript.toPlainText(), text)
        self.assertIn(OUTPUT, m.notes.toPlainText())
        m.notes.appendPlainText("Reviewed by the team")
        original = m.notes.toPlainText()
        self.response = "empty"
        before = len(self.requests)
        self.generate()
        self.assertEqual(len(self.requests), before + 1)
        self.assertEqual((m.transcript.toPlainText(), m.notes.toPlainText()), (text, original))
        self.assertIn("section", m.notice.text())
        self.assertTrue(m.generate.isEnabled())


class Scenarios(unittest.TextTestResult):
    """Count named flows or each matrix case, never individual assertions."""

    checks = 0

    def startTest(self, test):
        self.matrix = False
        super().startTest(test)

    def addSubTest(self, test, subtest, err):
        self.matrix = True
        self.checks += 1
        super().addSubTest(test, subtest, err)

    def stopTest(self, test):
        if not self.matrix:
            self.checks += 1
        super().stopTest(test)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--seed", type=lambda x: int(x, 0), default=SEED)
    parser.add_argument("--record-rounds", type=int, default=ROUNDS)
    options, remaining = parser.parse_known_args()
    if options.record_rounds < 1:
        parser.error("--record-rounds must be positive")
    SEED, ROUNDS = options.seed, options.record_rounds
    runner = unittest.TextTestRunner(verbosity=2, resultclass=Scenarios)
    result = unittest.main(testRunner=runner, argv=[sys.argv[0], *remaining], exit=False).result
    report = dict(
        suite="meeting-ui",
        checks=result.checks,
        failures=len(result.errors) + len(result.failures),
        seed=SEED,
        record_rounds=ROUNDS,
        **TOTALS,
    )
    print("NOVA_BENCHMARK " + json.dumps(report, separators=(",", ":")), flush=True)
    sys.exit(0 if result.wasSuccessful() and result.checks else 1)
