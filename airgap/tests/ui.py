"""Offline UI regression tests. No desktop control or physical microphone."""

import asyncio
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import Future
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
if "--offscreen" in sys.argv:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.argv.remove("--offscreen")
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from offline import settings
from offline.checks import Loopback, reply
from offline.policy import POLICY
from offline.ui import Window, application


class LocalServer(Loopback):
    def respond(self, path, headers, body):
        self.requests.append((headers.get("authorization"), body))
        text = body["messages"][-1]["content"]
        if isinstance(text, list):
            return 400, "application/json", b'{"error":"no images"}', {}
        phrase = re.search(r"FF\d{5}", text).group()
        mime, data = reply(phrase, body["stream"])
        return 200, mime, data, {}


class ApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = application()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.old = os.environ.get("LOCALAPPDATA")
        os.environ["LOCALAPPDATA"] = temp.name
        self.count = (POLICY.lookups, POLICY.external_attempts, POLICY.denied)
        self.window = Window()
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.app.processEvents()
        if self.old:
            os.environ["LOCALAPPDATA"] = self.old
        else:
            os.environ.pop("LOCALAPPDATA", None)
        self.assertEqual(self.count, (POLICY.lookups, POLICY.external_attempts, POLICY.denied))

    def wait(self):
        deadline = time.monotonic() + 15
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertIsNone(self.window.job)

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
        self.assertEqual(self.window.target.currentText(), "")
        for i in range(3):
            self.window.tabs.setCurrentIndex(i)
            self.app.processEvents()
            self.assertTrue(self.window.tabs.currentWidget().isVisible())
            self.assertTrue(self.window.footer.isVisible())
        self.assertFalse(self.window.cancel_button.isVisible())
        self.assertIn("Built-in", self.window.info.text())

    def test_no_target_or_unconfigured_planner(self):
        w = self.window
        w.editor.setPlainText("Describe this window")
        w.preview.click()
        self.assertIn("Select a running", w.results.toPlainText())
        w.target.setEditText("FreefallTestPad.exe")
        w.act.click()
        self.assertIn("Connect your internal model", w.results.toPlainText())
        self.assertIsNone(w.job)
        w.clear_button.click()
        self.assertFalse(w.results.toPlainText() or w.editor.toPlainText())

    def test_invalid_endpoint_does_not_persist(self):
        w = self.window
        w.tabs.setCurrentIndex(1)
        w.url.setText("https://203.0.113.3")
        w.test_button.click()
        self.assertIn("blocked", w.connection_note.text())
        self.assertFalse(settings.file_name().exists())
        w.auth.setText("old")
        w.url.textEdited.emit("other")
        self.assertFalse(w.auth.text())

    def test_ui_connection_save_fallback_and_forget(self):
        ready = threading.Event()
        stop = threading.Event()
        s = LocalServer()

        async def accept():
            async with s:
                ready.set()
                while not stop.is_set():
                    await asyncio.sleep(0.01)

        server = threading.Thread(target=lambda: asyncio.run(accept()), daemon=True)
        server.start()
        try:
            self.assertTrue(ready.wait(5))
            w = self.window
            w.tabs.setCurrentIndex(1)
            w.url.setText(s.cfg.url)
            w.model.setText("Case-Sensitive")
            w.auth.setText(s.key)
            w.test_button.click()
            self.assertIn("connection", w.job)
            self.assertFalse(w.tabs.isTabEnabled(0))
            self.wait()
            self.assertIn("saved", w.footer.text(), w.connection_note.text())
            self.assertFalse(w.images.isChecked())
            self.assertEqual(len(s.requests), 2)
            self.assertTrue(all(auth == "Bearer " + s.key for auth, _ in s.requests))
            self.assertNotIn(s.key, settings.file_name().read_text())
            self.assertEqual(settings.load().model, "Case-Sensitive")
            w2 = Window()
            self.assertEqual(w2.url.text(), s.cfg.url)
            self.assertFalse(w2.key or w2.auth.text())
            w2.close()
            w.reset_button.click()
            self.assertFalse(settings.file_name().exists())
            self.assertFalse(w.auth.text() or w.key or w.cfg.url)
        finally:
            stop.set()
            server.join(timeout=5)

    def test_voice_only_edits_the_request(self):
        w = self.window
        w.editor.setPlainText("Before")
        with (
            patch("offline.voice.record", return_value="sample dictated"),
            patch("offline.ui.run", side_effect=AssertionError) as run,
        ):
            w.talk.click()
            self.wait()
            self.assertEqual(w.editor.toPlainText(), "Before sample dictated")
            self.assertIn("Review", w.footer.text())
            run.assert_not_called()

    def test_confirmation_is_explicit(self):
        w = self.window
        w.stop = threading.Event()
        for accepted in (False, True):
            f = Future()
            w.review_dialog("FreefallTestPad.exe", "type <b>sample</b>", "Test", f)
            self.app.processEvents()
            b = w.review_box
            self.assertEqual(b.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(b.defaultButton().text(), "Decline")
            self.assertFalse(f.done())
            wanted = QMessageBox.ButtonRole.AcceptRole if accepted else QMessageBox.ButtonRole.RejectRole
            next(bt for bt in b.buttons() if b.buttonRole(bt) == wanted).click()
            self.app.processEvents()
            self.assertIs(f.result(timeout=2), accepted)

    def test_cancel_and_reuse(self):
        w = self.window

        def waiting(status, stop):
            stop.wait(timeout=3)

        w.begin("task", "Busy", waiting)
        self.assertTrue(w.cancel_button.isVisible())
        self.assertFalse(w.act.isEnabled())
        w.cancel_button.click()
        self.wait()
        self.assertTrue(w.act.isEnabled())
        self.assertEqual(w.footer.text(), "Stopped")


if __name__ == "__main__":
    unittest.main(verbosity=2)
