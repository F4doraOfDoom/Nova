"""Portable UI smoke tests. Generated in-process events, no desktop input or network."""

import json
import os
import re
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import start

os.environ.update(
    HTTPS_PROXY="http://127.0.0.1:1",
    FREEFALL_PROVIDER="ignored",
    OPENAI_API_KEY="dummy",
    PYTHONPATH="must-be-ignored",
    QT_PLUGIN_PATH="ignored",
    SD_ENABLE_ASIO="1",
)
start.prepare()
os.environ["QT_QPA_PLATFORM"] = "offscreen"
if "--offscreen" in sys.argv:
    sys.argv.remove("--offscreen")

import httpx
from PySide6.QtWidgets import QComboBox, QLineEdit, QPlainTextEdit

from offline import settings, windows
from offline.checks import reply
from offline.policy import COUNTS
from offline.ui import Review, Window, application

COUNTS.install()


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = application()
        if cls.app.platformName() != "offscreen":
            raise RuntimeError("Offscreen test only")
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=temp))
        self.count = (COUNTS.lookups, COUNTS.external_attempts)
        self.errors = []
        self.enterContext(patch.object(sys, "excepthook", lambda t, e, tb: self.errors.append((t, e))))
        self.forbidden = [
            self.enterContext(patch.object(windows, name, side_effect=AssertionError))
            for name in ("visible_apps", "select_window", "ensure_foreground")
        ]
        self.forbidden.append(self.enterContext(patch("offline.voice.record", side_effect=AssertionError)))
        self.forbidden.append(self.enterContext(patch("offline.replies.play", side_effect=AssertionError)))
        self.window = Window()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.wait()
        self.window.deleteLater()
        self.app.processEvents()
        self.assertFalse(self.errors)
        for operation in self.forbidden:
            operation.assert_not_called()
        self.assertEqual(self.count, (COUNTS.lookups, COUNTS.external_attempts))

    def wait(self):
        deadline = time.monotonic() + 10
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIsNone(self.window.job)
        self.app.processEvents()

    def test_launch_and_layout(self):
        for name in (
            "HTTPS_PROXY",
            "FREEFALL_PROVIDER",
            "OPENAI_API_KEY",
            "QT_PLUGIN_PATH",
            "SD_ENABLE_ASIO",
            "PYTHONPATH",
        ):
            self.assertNotIn(name, os.environ)
        self.assertFalse(settings.file_name().exists())
        w = self.window
        d = w.desktop
        self.assertEqual(
            (w.desktop_index, w.meeting_index, w.connection_index, w.bench_index, w.check_index),
            (0, 1, 2, 3, 4),
        )
        self.assertEqual((w.tabs.count(), w.tabs.currentIndex()), (5, w.desktop_index))
        self.assertEqual(w.page_heading.text(), w.tabs.buttons[w.desktop_index].accessibleName())
        self.assertNotIn("Task", [b.accessibleName() for b in w.tabs.buttons])
        self.assertFalse(hasattr(w, "target"))
        self.assertFalse(any(c.isEditable() for c in w.tabs.currentWidget().findChildren(QComboBox)))
        history = w.bench.selector
        budget_labels = [history.itemText(i) for i in range(history.count())]
        self.assertNotRegex(" ".join([w.bench.message.text(), *budget_labels]), r"(?i)\btask\b|selected app")
        self.assertEqual(d.mode, "hands")
        self.assertTrue(d.mode_buttons["hands"].isChecked() and d.wake.isEnabled())
        self.assertIsInstance(d.typed, QLineEdit)
        self.assertEqual(d.replies.mode.currentData(), w.cfg.replies)
        self.assertEqual(d.replies.voice.currentData(), w.cfg.speaker)
        for control in (d.replies.mode, d.replies.voice, d.replies.test):
            self.assertTrue(control.isVisible() and control.isEnabled() and control.accessibleName())
        self.assertTrue(d.typed.isVisible() and d.start_button.isVisible() and d.type_button.isVisible())
        self.assertFalse(d.active or d.model.isEnabled() or w.cancel_button.isVisible())
        for i in range(w.tabs.count()):
            w.tabs.buttons[i].click()
            self.app.processEvents()
            self.assertEqual(w.tabs.currentIndex(), i)
            self.assertTrue(w.tabs.currentWidget().isVisible() and w.footer.isVisible())

    def test_visible_bilingual_name_based_help_examples_reach_the_parser(self):
        from offline.overlay import HELP
        from offline.voice_commands import parse

        d = self.window.desktop
        self.assertFalse(d.examples.isVisible())
        d.examples_button.click()
        self.app.processEvents()
        self.assertTrue(d.examples.isVisible())
        plain = [text for pair in d.example_phrases for text in pair] + HELP
        self.assertTrue(d.sight.isChecked())
        self.assertFalse(d.fast_scroll.isChecked())
        self.assertIn("Click New Chat", plain)
        self.assertNotRegex(" ".join([d.hint(), d.instructions.text(), *plain]), r"(?i)\b(grid|רשת)\b")

        def commands(lines):
            return [s.strip() for line in lines for s in re.split("[|·→←]", line) if s.strip()]

        requests = commands(plain)
        self.assertGreaterEqual(len(requests), 70)
        for word, mode in (("nova", "hands"), ("computer", "hands"), ("computer", "ptt"), ("nova", "ptt")):
            d.wake.setCurrentIndex(d.wake.findData(word))
            d.switch(mode)
            self.app.processEvents()
            lines = [label.text() for pair in d.example_rows for label in pair] + d.help_examples()
            self.assertEqual(len(commands(lines)), len(commands(plain)))
            for example, original in zip(commands(lines), requests, strict=True):
                with self.subTest(word=word, mode=mode, example=example):
                    typed = parse(original)
                    self.assertIsNotNone(typed)
                    if mode == "ptt":
                        self.assertEqual(example, original)
                    else:
                        self.assertTrue(example.startswith((d.words[0] + ", ", d.words[1] + ", ")))
                    # Parse exactly what appears in the UI. Never fix up missing words.
                    self.assertEqual(parse(example, mode == "hands", word), typed)
            for sentence in re.findall(r"[“״]([^”״]+)[”״]", d.instructions.text()):
                with self.subTest(guide=sentence, mode=mode):
                    self.assertIsNotNone(parse(sentence, mode == "hands", word))
        d.examples_button.click()
        self.assertFalse(d.examples.isVisible())

    def test_offline_typed_command_needs_no_app_picker_or_server(self):
        w = self.window
        d = w.desktop
        with patch.object(d, "start") as launch, patch.object(w, "approve_request", return_value=True):
            for command in ("scroll down", "עבור לוורד", "type שלום Nova"):
                with self.subTest(command=command):
                    d.typed.setText(command)
                    self.assertTrue(d.type_button.isEnabled())
                    d.type_button.click()
                    self.app.processEvents()
                    launch.assert_called_once()
                    launch.reset_mock()
                    self.assertIsNone(w.job)
        self.assertFalse(w.cfg.url or w.key)
        self.assertFalse(settings.file_name().exists())

    def test_invalid_endpoint_does_not_persist(self):
        w = self.window
        w.tabs.buttons[w.connection_index].click()
        w.url.setText("http://203.0.113.3")
        with patch("offline.ui.check_connection", side_effect=AssertionError) as probe:
            w.test_button.click()
            self.assertIn("unencrypted", w.connection_note.text().lower())
            self.assertFalse(settings.file_name().exists())
            self.assertIsNone(w.job)
            probe.assert_not_called()
        w.auth.setText("old")
        w.url.textEdited.emit("other")
        self.assertFalse(w.auth.text())

    def test_ui_connection_save_fallback_and_forget(self):
        # Keep the real gateway, headers, response parser, retry and UI worker. No listening socket.
        url = "http://127.0.0.1:8901/v1"
        token = "generated-session-only"
        requests = []
        client = httpx.AsyncClient

        def respond(request):
            body = json.loads(request.content)
            requests.append((request.headers.get("authorization"), body))
            text = body["messages"][-1]["content"]
            if body["stream"] or isinstance(text, list):
                return httpx.Response(400)
            phrase = re.search(r"FF\d{5}", text).group()
            mime, data = reply(phrase, False)
            return httpx.Response(200, headers={"Content-Type": mime}, stream=httpx.ByteStream(data))

        w = self.window
        draft = "type Private draft 58211"
        w.desktop.typed.setText(draft)
        w.tabs.buttons[w.connection_index].click()
        w.more_settings.setChecked(True)
        w.url.setText(url)
        self.assertFalse(w.images.isChecked())
        w.images.setChecked(True)
        w.streaming.setChecked(True)
        w.model.setText("Case-Sensitive")
        w.auth.setText(token)
        with (
            patch("offline.gateway.resolve", return_value=("127.0.0.1",)),
            patch.object(
                httpx, "AsyncClient", lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs)
            ),
        ):
            w.test_button.click()
            self.assertEqual(w.job, "connection", w.connection_note.text())
            self.assertFalse(w.tabs.isTabEnabled(w.desktop_index))
            self.wait()
        self.assertEqual([r["stream"] for _, r in requests], [True, False, False], w.connection_note.text())
        self.assertTrue(all(auth == "Bearer " + token for auth, _ in requests))
        for _, body in requests:
            self.assertEqual(body["model"], "Case-Sensitive")
            self.assertNotIn(token, json.dumps(body))
            self.assertNotIn("Private draft", json.dumps(body))
        self.assertEqual(w.desktop.typed.text(), draft)
        self.assertIsInstance(requests[-1][1]["messages"][-1]["content"], list)
        self.assertFalse(w.images.isChecked() or w.streaming.isChecked())
        self.assertFalse(settings.load().images)
        self.assertNotIn(token, settings.file_name().read_text())
        self.assertEqual((settings.load().model, settings.load().streaming), ("Case-Sensitive", False))
        self.assertEqual(w.key, token)
        other = Window()
        try:
            self.assertEqual(other.url.text(), url)
            self.assertFalse(other.key or other.auth.text())
        finally:
            other.close()
            other.deleteLater()
        w.reset_button.click()
        self.assertFalse(settings.file_name().exists())
        self.assertFalse(w.auth.text() or w.key or w.cfg.url)
        self.assertEqual(w.desktop.typed.text(), draft)

    def test_command_edits_and_invalid_submission_are_inert(self):
        w = self.window
        d = w.desktop
        with (
            patch.object(d, "start") as launch,
            patch.object(w, "approve_request", return_value=True) as review,
        ):
            d.typed.setText("type This stays in the command field")
            w.tabs.buttons[w.meeting_index].click()
            self.assertFalse(w.meetings.transcript.toPlainText())
            w.tabs.buttons[w.desktop_index].click()
            self.assertEqual(d.typed.text(), "type This stays in the command field")
            for text in ("", "   ", "switch to", "open imaginary app", "type " + "x" * 161):
                d.typed.setText(text)
                d.type_button.click()
                self.app.processEvents()
                self.assertIsNone(w.job)
                self.assertTrue(w.isVisible())
            launch.assert_not_called()
            review.assert_not_called()

    def test_confirmation_is_explicit(self):
        w = self.window
        literal = "type <b>sample</b> שלום"
        for accepted in (False, True):

            def interact(dialog, accepted=accepted):
                dialog.open()
                self.app.processEvents()
                self.assertIsInstance(dialog.details, QPlainTextEdit)
                self.assertEqual(literal, dialog.details.toPlainText())
                self.assertTrue(dialog.details.isReadOnly())
                self.assertTrue(dialog.cancel.isDefault())
                (dialog.approve if accepted else dialog.cancel).click()
                self.assertFalse(dialog.isVisible())
                return dialog.result()

            with patch.object(Review, "exec", interact):
                self.assertIs(w.approve_request("Review", "Desktop", literal, "Approve"), accepted)

    def test_cancel_and_reuse(self):
        w = self.window
        d = w.desktop
        d.typed.setText("scroll down")
        w.tabs.buttons[w.check_index].click()
        for _ in range(2):
            w.begin("check", "Busy", lambda status, stop: stop.wait(timeout=3))
            self.assertTrue(w.cancel_button.isVisible())
            self.assertFalse(d.start_button.isEnabled() or d.type_button.isEnabled() or d.typed.isEnabled())
            w.cancel_button.click()
            self.wait()
            self.assertTrue(w.stop.is_set())
            self.assertFalse(w.cancel_button.isVisible())
            self.assertTrue(d.start_button.isEnabled() and d.type_button.isEnabled() and d.typed.isEnabled())
            self.assertEqual(d.typed.text(), "scroll down")


if __name__ == "__main__":
    unittest.main(verbosity=2)
