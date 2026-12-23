"""Adversarial tests for the portable Qt UI using virtual displays and generated input only."""

import asyncio
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from collections import Counter
from contextlib import contextmanager
from ctypes import addressof, wintypes
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QFontMetrics, QImage, QKeyEvent, QWheelEvent
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QLineEdit, QScrollArea

from offline import RUNTIME, UserError, settings, windows
from offline.policy import COUNTS, Settings, parse
from offline.timings import Timeline
from offline.ui import Review, Window, application
from offline.voice_commands import Box, Command

URL = "https://generated.invalid/v1"
TOKEN = "synthetic-session-only"


def setUpModule():
    global app
    COUNTS.install()
    # Colons in Windows drive letters conflict with QPA's configuration syntax.
    with tempfile.TemporaryDirectory() as directory:
        try:
            os.chdir(directory)
            screens = [
                dict(name=name, x=x, y=0, width=w, height=h, logicalDpi=96, logicalBaseDpi=96, dpr=dpr)
                for name, x, w, h, dpr in (
                    ("A", 0, 1024, 768, 1.0),
                    ("B", -1125, 900, 580, 1.25),
                    ("C", 1024, 640, 480, 2.0),
                )
            ]
            Path("screens.json").write_text(
                json.dumps(
                    dict(
                        windowFrameMargins=False,
                        synchronousWindowSystemEvents=True,
                        screens=screens,
                    )
                )
            )
            os.environ.update(QT_QPA_PLATFORM="offscreen:configfile=screens.json", LOCALAPPDATA=directory)
            app = application()
            if app.platformName() != "offscreen":
                raise RuntimeError("Offscreen platform required")
            app.setQuitOnLastWindowClosed(False)
        finally:
            os.chdir(RUNTIME)


def pump():
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def wait_for(predicate):
    deadline = time.monotonic() + 5
    while not predicate():
        pump()
        if time.monotonic() >= deadline:
            raise AssertionError("Timed out waiting for synthetic work or Qt")
        time.sleep(0.004)
    pump()


def key(widget, code, modifiers=Qt.KeyboardModifier.NoModifier, text=""):
    # Send only in-process Qt events, without the QtTest runtime or any system keys.
    for event in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        app.sendEvent(widget, QKeyEvent(event, code, modifiers, text))
    pump()


def rendered_contrast(image, window, control, scale):
    """Measure rendered glyph cores against their local backdrop, excluding borders.

    The test samples actual pixels, after resolving any transparency over
    black and white. Several high-contrast pixels must survive at both scales.
    This is a regression check on selected text, not an accessibility audit.
    """
    pos = control.mapTo(window, QPoint(0, 0))
    inset = 7
    left, right = int((pos.x() + inset) * scale), int((pos.x() + control.width() - inset) * scale)
    top, bottom = int((pos.y() + inset) * scale), int((pos.y() + control.height() - inset) * scale)
    pixels = Counter(image.pixelColor(x, y).getRgb() for y in range(top, bottom) for x in range(left, right))

    def linear(x):
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4

    def sample(backdrop):
        levels = Counter()
        for (r, g, b, a), count in pixels.items():
            channels = [linear((channel * a / 255 + backdrop * (255 - a)) / 255) for channel in (r, g, b)]
            light = sum(v * f for v, f in zip(channels, (0.2126, 0.7152, 0.0722), strict=True))
            levels[light] += count

        # Ignore bright isolated pixels and compare with the median background.
        def nth(n):
            for value in sorted(levels, reverse=True):
                n -= levels[value]
                if n <= 0:
                    return value
            raise AssertionError("No interior pixels")

        return (nth(4 * scale * scale) + 0.05) / (nth(levels.total() // 2) + 0.05)

    return min(sample(0), sample(1))


class PortableUI(unittest.TestCase):
    def setUp(self):
        self.counts = COUNTS.lookups, COUNTS.external_attempts
        self.errors = []
        self.enterContext(patch.object(sys, "excepthook", lambda t, e, tb: self.errors.append((t, e))))
        profile = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=profile))
        self.forbidden = [
            self.enterContext(patch.object(windows, name, side_effect=AssertionError))
            for name in ("visible_apps", "select_window", "ensure_foreground")
        ]
        self.forbidden += [
            self.enterContext(patch(name, side_effect=AssertionError))
            for name in (
                "offline.voice_win.send",
                "offline.voice_win.move_mouse",
                "offline.voice_win.activate",
                "offline.desktop_voice.Assistant",
                "offline.listener.models",
                "offline.replies.play",
                "offline.locator.capture",
            )
        ]
        self.probe = self.enterContext(patch("offline.ui.check_connection", side_effect=AssertionError))
        self.record = self.enterContext(patch("offline.voice.record", side_effect=AssertionError))
        self.w = self.open_window()

    def open_window(self, credential=None):
        w = Window(credential)
        self.addCleanup(self.dispose, w)
        w.show()
        w.activateWindow()
        pump()
        return w

    def dispose(self, window):
        window.close()
        wait_for(lambda: window.job is None)
        window.deleteLater()
        pump()
        self.assertFalse(self.errors)
        for operation in (*self.forbidden, self.record):
            operation.assert_not_called()
        self.assertEqual(self.counts, (COUNTS.lookups, COUNTS.external_attempts))

    def page(self, index):
        w = self.w
        w.tabs.buttons[index].click()
        pump()
        self.assertEqual(w.tabs.currentIndex(), index)
        self.assertTrue(w.tabs.currentWidget().isVisible())
        self.assertEqual(w.page_heading.text(), w.tabs.buttons[index].accessibleName())
        self.assertEqual([i for i, b in enumerate(w.tabs.buttons) if b.isChecked()], [index])

    def save(self, model="Case-Sensitive"):
        w = self.w
        self.page(w.connection_index)
        w.url.setText(URL)
        w.model.setText(model)
        w.auth.setText(TOKEN)
        self.probe.side_effect = lambda cfg, token: (cfg, "Synthetic check passed.")
        w.test_button.click()
        wait_for(lambda: w.job is None)
        self.probe.assert_awaited_with(w.cfg, TOKEN)
        self.assertEqual(settings.load(), w.cfg)
        self.assertNotIn(TOKEN, settings.file_name().read_text())

    def screen_at(self, scale):
        screen = next(s for s in app.screens() if s.devicePixelRatio() == scale)
        w = self.w
        w.resize(640, 480)
        w.setScreen(screen)
        w.move(screen.geometry().topLeft())
        pump()
        self.assertEqual(w.screen(), screen)
        self.assertEqual(w.screen().devicePixelRatio(), scale)
        self.assertTrue(
            screen.availableGeometry().contains(w.frameGeometry()),
            (screen.availableGeometry(), w.frameGeometry()),
        )
        image = self.render_screen()
        self.assertEqual((image.width(), image.height()), (640 * scale, 480 * scale))

    def render_screen(self):
        # Qt's offscreen backend reports the configured DPR on QScreen,
        # but its backing store can remain 1x after a cross-screen move.
        # Render directly to physical pixels at the selected screen density.
        w = self.w
        scale = w.screen().devicePixelRatio()
        image = QImage(
            round(w.width() * scale), round(w.height() * scale), QImage.Format.Format_ARGB32_Premultiplied
        )
        image.setDevicePixelRatio(scale)
        image.fill(Qt.GlobalColor.transparent)
        w.render(image)
        return image

    def assert_reachable(self, controls):
        w = self.w
        bounds = []
        for control in controls:
            rect = QRect(control.mapTo(w, QPoint(0, 0)), control.size())
            name = control.accessibleName() or control.text()
            self.assertTrue(control.isVisible() and w.rect().contains(rect), (name, rect))
            self.assertGreaterEqual(rect.height(), 24, name)
            self.assertGreaterEqual(rect.width(), 24, name)
            for other in bounds:
                self.assertFalse(other.intersects(rect), (name, rect, other))
            bounds.append(rect)
            inside = rect.adjusted(5, 5, -5, -5)
            for point in (
                inside.center(),
                inside.topLeft(),
                inside.topRight(),
                inside.bottomLeft(),
                inside.bottomRight(),
            ):
                hit = w.childAt(point)
                self.assertTrue(hit is control or (hit and control.isAncestorOf(hit)), (name, point, hit))

    def test_double_density_compact_navigation_and_space(self):
        self.screen_at(2)
        w = self.w
        self.assertTrue(w.tabs.compact)
        self.assertEqual(len({b.accessibleName() for b in w.tabs.buttons}), w.tabs.count())
        for index in [*range(1, w.tabs.count()), 0]:
            button = w.tabs.buttons[index]
            self.assertTrue(button.accessibleName() and not button.icon().isNull())
            button.setFocus()
            pump()
            self.assertIs(app.focusWidget(), button)
            key(button, Qt.Key.Key_Space, text=" ")
            self.assertEqual(w.tabs.currentIndex(), index)
            self.assertEqual(w.page_heading.text(), button.accessibleName())
            self.assertGreaterEqual(
                w.page_heading.width(), w.page_heading.fontMetrics().horizontalAdvance(button.accessibleName())
            )
            visible = [*w.tabs.buttons, w.glass_button]
            if index == w.connection_index:
                visible.extend((w.undo_button, w.reset_button, w.test_button))
            if index == w.desktop_index:
                visible.append(w.desktop.start_button)
            self.assert_reachable(visible)
            self.assertEqual(w.tabs.currentWidget().findChild(QScrollArea).horizontalScrollBar().maximum(), 0)
        self.assertIsNone(w.job)

    def test_rendered_text_contrast_on_dark_and_light_backdrops(self):
        w = self.w
        self.page(w.connection_index)
        w.url.setText("http://generated.invalid")
        w.test_button.click()
        self.assertEqual(w.connection_note.objectName(), "error")
        self.probe.assert_not_called()
        for scale in (1, 2):
            self.screen_at(scale)
            for glass in (True, False):
                if w.glass_button.isChecked() != glass:
                    w.glass_button.click()
                outer = w.tabs.currentWidget().findChild(QScrollArea)
                outer.ensureWidgetVisible(w.connection_note, 0, 0)
                pump()
                image = self.render_screen()
                for widget, minimum in (
                    (w.page_heading, 3.0),
                    (w.test_button, 4.5),
                    (w.undo_button, 4.5),
                    (w.connection_note, 4.5),
                ):
                    with self.subTest(scale=scale, glass=glass, control=widget.text()):
                        self.assertTrue(widget.visibleRegion().contains(widget.rect().center()))
                        self.assertGreaterEqual(rendered_contrast(image, w, widget, scale), minimum)
        # A blank but non-null screenshot is a real failure of the measurement.
        image.fill(Qt.GlobalColor.black)
        self.assertEqual(rendered_contrast(image, w, w.test_button, 2), 1.0)

    def test_modal_enter_uses_focus_default_cancel_and_ignores_key_repeat(self):
        for focus, code, expected in (
            ("cancel", Qt.Key.Key_Return, False),
            ("approve", Qt.Key.Key_Return, True),
            ("approve", Qt.Key.Key_Enter, True),
            ("approve", Qt.Key.Key_Escape, False),
        ):
            with self.subTest(focus=focus, key=code):
                box = Review(self.w, "Review", "Check device", "Synthetic action", "Approve", "Cancel")
                choices = []
                box.accepted.connect(lambda out=choices: out.append(True))
                box.rejected.connect(lambda out=choices: out.append(False))
                try:
                    box.open()
                    box.activateWindow()
                    pump()
                    self.assertTrue(box.cancel.isDefault())
                    self.assertIs(app.focusWidget(), box.cancel)
                    target = getattr(box, focus)
                    target.setFocus()
                    pump()
                    self.assertIs(app.focusWidget(), target)
                    if focus == "approve":
                        for repeat, mods in (
                            (True, Qt.KeyboardModifier.NoModifier),
                            (False, Qt.KeyboardModifier.ControlModifier),
                        ):
                            app.sendEvent(
                                target,
                                QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, mods, "\r", repeat, 1),
                            )
                            pump()
                            self.assertTrue(box.isVisible())
                            self.assertFalse(choices)
                    mods = (
                        Qt.KeyboardModifier.KeypadModifier
                        if code == Qt.Key.Key_Enter
                        else Qt.KeyboardModifier.NoModifier
                    )
                    key(target, code, mods)
                    self.assertFalse(box.isVisible())
                    self.assertEqual(choices, [expected])
                    self.assertEqual(box.result(), int(expected))
                finally:
                    box.close()
                    box.deleteLater()
                    pump()

    def test_closed_combo_wheel_cannot_change_preferences_or_server_options(self):
        w = self.w
        w.resize(545, 430)
        d = w.desktop
        w.more_settings.setChecked(True)
        before = w.cfg
        with patch.object(settings, "save", side_effect=AssertionError("wheel saved a preference")) as save:
            for page, controls in (
                (w.desktop_index, (d.language, d.wake, d.monitor_box, d.replies.mode, d.replies.voice)),
                (w.connection_index, (w.cap, w.thinking)),
                (w.bench_index, (w.bench.selector,)),
            ):
                self.page(page)
                outer = w.tabs.currentWidget().findChild(QScrollArea)
                for combo in controls:
                    with self.subTest(control=combo.accessibleName()):
                        self.assertTrue(combo.isEnabled() and combo.count() > 1)
                        before_index = combo.currentIndex()
                        changes = []
                        combo.currentIndexChanged.connect(changes.append)
                        for focus in (w.glass_button, combo):
                            focus.setFocus()
                            outer.ensureWidgetVisible(combo)
                            pump()
                            self.assertFalse(combo.view().isVisible())
                            self.assertIs(app.focusWidget(), focus)
                            for delta in (-120, 120, -360, 360):
                                center = combo.rect().center()
                                wheel = QWheelEvent(
                                    QPointF(center),
                                    QPointF(combo.mapToGlobal(center)),
                                    QPoint(),
                                    QPoint(0, delta),
                                    Qt.MouseButton.NoButton,
                                    Qt.KeyboardModifier.NoModifier,
                                    Qt.ScrollPhase.NoScrollPhase,
                                    False,
                                )
                                app.sendEvent(combo, wheel)
                                pump()
                                self.assertEqual(combo.currentIndex(), before_index)
                                self.assertFalse(changes)
            save.assert_not_called()
        self.assertEqual(w.cfg, before)
        self.assertFalse(settings.file_name().exists())
        self.assertIsNone(w.job)

    def test_failed_preference_writes_are_explicitly_session_only(self):
        self.save()
        w = self.w
        self.page(w.desktop_index)
        d = w.desktop
        path = settings.file_name()
        original, old = path.read_bytes(), w.cfg
        for combo, field, value, notice in (
            (d.wake, "wake", "computer", d.state),
            (d.replies.mode, "replies", "actions", d.replies.note),
            (d.replies.voice, "speaker", "custom", d.replies.note),
        ):
            with self.subTest(field=field), patch.object(Path, "replace", side_effect=PermissionError) as write:
                self.assertNotEqual(combo.currentData(), value)
                combo.setCurrentIndex(combo.findData(value))
                pump()
                write.assert_called_once()
                self.assertEqual(combo.currentData(), value)
                self.assertEqual(getattr(w.cfg, field), value)
                self.assertEqual(w.key, TOKEN)
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(list(path.parent.iterdir()), [path])
                self.assertEqual(settings.load(), old)
                self.assertRegex(notice.text().lower(), r"session|until (?:you )?(?:close|restart)|this run")
                self.assertNotIn(TOKEN, notice.text())
        reopened = self.open_window()
        self.assertEqual(reopened.cfg, old)
        self.assertFalse(reopened.key)

    def test_forget_failure_clears_secret_even_when_disk_is_read_only(self):
        w = self.w
        self.save()
        for preserve_voice in (False, True):
            if preserve_voice:
                w.desktop.wake.setCurrentIndex(w.desktop.wake.findData("computer"))
                self.save()
            old = w.cfg
            path = settings.file_name()
            original = path.read_bytes()
            self.assertEqual(w.auth.text(), TOKEN)
            self.assertEqual(w.key, TOKEN)
            operation = "replace" if preserve_voice else "unlink"
            with (
                self.subTest(operation=operation),
                patch.object(Path, operation, side_effect=PermissionError) as failed,
            ):
                w.reset_button.click()
                pump()
                failed.assert_called_once()
                self.assertEqual(w.connection_note.objectName(), "error")
                self.assertIn("key", w.connection_note.text().lower())
                self.assertNotIn(TOKEN, w.connection_note.text() + w.footer.text())
                self.assertFalse(w.auth.isUndoAvailable())
                key(w.auth, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
                w.undo_button.click()
                self.assertFalse(w.key or w.auth.text())
                self.assertEqual(w.cfg, old)
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(settings.load(), old)
        w.reset_button.click()
        self.assertFalse(w.key or w.auth.text() or w.cfg.url or settings.load().url)
        self.assertEqual(settings.load().wake, "computer")

    def test_user_can_wait_or_explicitly_end_a_stalled_native_job(self):
        w = self.w
        started, release = threading.Event(), threading.Event()

        def stalled(status, stop):
            started.set()
            release.wait(7)
            return "Stopped"

        try:
            w.begin("check", "Working", stalled)
            wait_for(started.is_set)
            from PySide6.QtWidgets import QDialog

            from offline.ui import Review

            decisions = []

            def choose(dialog):
                self.assertTrue(dialog.cancel.isDefault())
                self.assertIn("recording", dialog.details.toPlainText())
                self.assertIn("unsaved", dialog.details.toPlainText())
                decisions.append(dialog.approve.text())
                return QDialog.DialogCode.Accepted if len(decisions) > 1 else QDialog.DialogCode.Rejected

            with patch.object(Review, "exec", choose), patch("offline.ui.os._exit") as end:
                self.assertFalse(w.close())
                self.assertTrue(w.stop.is_set())
                self.assertFalse(w.close())
                self.assertFalse(decisions)
                w.close_deadline = time.monotonic() - 1
                w.close_hint()
                self.assertIn("Close again", w.footer.text())
                self.assertFalse(w.close())
                self.assertTrue(w.pending_close)
                self.assertEqual(len(decisions), 1)
                end.assert_not_called()
                w.close_deadline = time.monotonic() - 1
                self.assertFalse(w.close())
                self.assertEqual(len(decisions), 2)
                end.assert_called_once_with(0)
        finally:
            release.set()
            wait_for(lambda: w.job is None)

    def test_job_failure_and_close_recover_after_nonstandard_worker_exit(self):
        class WorkerExit(BaseException):
            pass

        w = self.w
        for close, exc in (
            (False, WorkerExit),
            (False, asyncio.CancelledError),
            (True, RuntimeError),
            (True, WorkerExit),
        ):
            with self.subTest(close=close, exception=exc.__name__):
                w.show()
                self.page(w.check_index)
                w.checks.clear()
                ready = threading.Event()

                def fail(status, stop, closing=close, problem=exc, started=ready):
                    status("Synthetic operation started")
                    started.set()
                    if closing:
                        stop.wait(3)
                    raise problem(TOKEN)

                w.begin("check", "Synthetic job", fail)
                wait_for(ready.is_set)
                if close:
                    self.assertFalse(w.close())
                    self.assertTrue(w.stop.is_set())
                wait_for(lambda: w.job is None)
                self.assertFalse(w.pending_close or w.timer.isActive() or w.cancel_button.isVisible())
                self.assertEqual(w.isVisible(), not close)
                self.assertTrue(w.check_button.isEnabled())
                self.assertTrue(all(w.tabs.isTabEnabled(i) for i in range(w.tabs.count())))
                self.assertNotIn(TOKEN, w.footer.text() + w.checks.toPlainText())
                if not close:
                    self.assertIn("FAIL", w.checks.toPlainText())
                self.assertFalse(self.errors)
        w.show()
        w.begin("check", "Retry", lambda status, stop: "Recovered cleanly")
        wait_for(lambda: w.job is None)
        self.assertIn("Recovered cleanly", w.checks.toPlainText())
        self.assertTrue(w.isVisible())

    def test_benchmark_slow_server_actual_and_overrun_are_readable_at_200_percent(self):
        self.screen_at(2)
        w = self.w
        self.page(w.bench_index)
        board = w.bench
        meter = Timeline("server", "first", board.feed, at=1.0)
        meter.enter("rest", at=231.0)
        meter.finish("response", at=231.025)
        pump()
        self.assertEqual(board.current()[0].number, meter.number)
        table = board.table
        row = next(i for i in range(table.rowCount()) if table.item(i, 0).text() == "Wait for first text")
        self.assertEqual(table.item(row, 1).text(), "240 ms")
        self.assertEqual(table.item(row, 2).text(), "230,000.0 ms")
        self.assertEqual(table.item(row, 3).text(), "+229,760.0 ms")
        for width in (545, 640):
            w.resize(width, 480)
            pump()
            outer = w.tabs.currentWidget().findChild(QScrollArea)
            self.assertEqual(outer.horizontalScrollBar().maximum(), 0)
            for i in range(table.rowCount()):
                for col in range(table.columnCount()):
                    item = table.item(i, col)
                    # Account for 5 logical pixels of horizontal padding per side.
                    available = table.columnWidth(col) - 10
                    if QFontMetrics(item.font()).horizontalAdvance(item.text()) > available:
                        self.assertIn(item.text(), item.toolTip(), (i, col, width, item.text()))
            table.scrollToItem(table.item(row, 3))
            outer.ensureWidgetVisible(table)
            pump()
            self.assertTrue(table.viewport().rect().intersects(table.visualItemRect(table.item(row, 3))))
            self.assertFalse(board.refresh.isActive())

    def test_virtual_screens_rail_and_pinned_actions(self):
        w = self.w
        self.page(w.meeting_index)
        m = w.meetings
        self.assertTrue(all(x.isHidden() for x in (m.generate, m.export, m.language)))
        m.transcript.setPlainText("Review • בדיקה")
        m.dirty.clear()
        screens = app.screens()
        self.assertEqual(sorted(screen.devicePixelRatio() for screen in screens), [1.0, 1.25, 2.0])
        for screen in screens:
            w.setScreen(screen)
            w.move(screen.geometry().topLeft())
            for width, height in [
                (545, 430),
                (709, 465),
                (710, 465),
                (710, 464),
                (889, 510),
                (890, 510),
                (1016, 740),
            ]:
                w.resize(width, height)
                w.glass_button.click()
                for index in range(w.tabs.count()):
                    self.page(index)
                    compact = width < 710
                    self.assertEqual(w.tabs.compact, compact)
                    self.assertEqual(w.rail.width(), 66 if compact else 164 if width < 890 else 206)
                    self.assertEqual(w.sky.clear, w.glass_button.isChecked())
                    visible = [w.footer, w.glass_button, w.page_heading, *w.tabs.buttons]
                    if index == w.desktop_index:
                        visible.append(w.desktop.start_button)
                    if index == w.meeting_index:
                        visible.extend([w.meetings.export, w.meetings.language, w.meetings.generate])
                    if index == w.connection_index:
                        visible.extend([w.undo_button, w.reset_button, w.test_button])
                    for control in visible:
                        self.assertTrue(control.visibleRegion().contains(control.rect().center()), control)
                    outer = w.tabs.currentWidget().findChild(QScrollArea)
                    self.assertEqual(outer.horizontalScrollBar().maximum(), 0, (width, height, index))
                    self.assertFalse(w.grab().isNull())

    def test_motion_stops_during_work_and_in_compact_or_reduced_motion_mode(self):
        w = self.w
        sky = w.sky
        with (
            patch("offline.glass.remote", return_value=False) as remote,
            patch("offline.glass.allows_motion", return_value=True) as allowed,
        ):
            w.resize(1016, 740)
            if not w.glass_button.isChecked():
                w.glass_button.click()
            sky.animate()
            before = sky.phase
            wait_for(lambda: sky.phase != before)
            w.begin("check", "Generated job", lambda status, stop: stop.wait(5))
            still = (sky.phase, sky.px, sky.py)
            self.assertFalse(sky.drift.isActive())
            for width in (545, 710, 1016):
                w.resize(width, 510)
                self.page(w.bench_index)
                self.page(w.desktop_index)
                w.glass_button.click()
                w.glass_button.click()
                self.assertFalse(sky.drift.isActive())
            self.assertEqual((sky.phase, sky.px, sky.py), still)
            w.cancel_button.click()
            wait_for(lambda: w.job is None and sky.phase != still[0])
            w.resize(545, 430)
            pump()
            self.assertFalse(sky.drift.isActive())
            w.resize(1016, 740)
            for flag, disabled in ((remote, True), (allowed, False)):
                flag.return_value = disabled
                sky.animate()
                self.assertFalse(sky.drift.isActive())
                flag.return_value = not disabled
                sky.animate()
                self.assertTrue(sky.drift.isActive())
            w.glass_button.click()
            self.assertFalse(sky.drift.isActive())
            w.glass_button.click()
            w.hide()
            self.assertFalse(sky.drift.isActive())

    def test_keyboard_navigation_and_focus(self):
        w = self.w
        w.resize(545, 430)
        ctrl = Qt.KeyboardModifier.ControlModifier
        shift = Qt.KeyboardModifier.ShiftModifier
        for step, code, mods in [(1, Qt.Key.Key_Tab, ctrl), (-1, Qt.Key.Key_Backtab, ctrl | shift)]:
            for _ in range(3 * w.tabs.count()):
                before = w.tabs.currentIndex()
                key(app.focusWidget(), code, mods)
                self.assertEqual(w.tabs.currentIndex(), (before + step) % w.tabs.count())
        d = w.desktop
        d.typed.setText("show grid")
        m = w.meetings
        from offline.microphones import Microphone

        self.assertFalse(m.record.isEnabled() or m.mic.test.isEnabled())
        self.assertTrue(m.mic.refresh.isEnabled())
        with patch(
            "offline.microphones.enumerate_inputs",
            return_value=[
                Microphone(4, "Room", 0, 16000, True, "Room"),
                Microphone(6, "Headset", 0, 16000, False, "Headset"),
            ],
        ):
            m.mic.refresh.click()
            wait_for(lambda: m.mic.available and m.record.isEnabled())
        self.assertEqual(m.mic.selected.index, 4)
        m.transcript.setPlainText("Test transcript · תמליל")
        m.dirty.clear()
        w.more_settings.setChecked(True)
        for index, controls in (
            (
                w.desktop_index,
                [
                    d.typed,
                    d.type_button,
                    d.start_button,
                    d.wake,
                    d.language,
                    d.monitor_box,
                    d.replies.mode,
                    d.replies.voice,
                    d.replies.test,
                ],
            ),
            (
                w.meeting_index,
                [m.title, m.mic.mic, m.mic.test, m.mic.refresh, m.record, m.open, m.transcript, m.language],
            ),
            (w.connection_index, w.connection_controls),
            (w.bench_index, [w.bench.selector, w.bench.table, w.bench.mic_button]),
            (w.check_index, [w.check_button, w.checks, w.live_button]),
        ):
            self.page(index)
            seen = set()
            for _ in range(60):
                focus = app.focusWidget()
                if focus in seen:
                    break
                seen.add(focus)
                self.assertFalse(focus.visibleRegion().isEmpty(), focus)
                key(focus, Qt.Key.Key_Tab)
            self.assertFalse(set(controls) - seen, w.page_heading.text())

    def test_mode_keyboard_and_wake_persistence_with_typed_draft(self):
        w = self.w
        d = w.desktop
        self.assertEqual(d.mode, "hands")
        self.assertIn(d.words[0], d.instructions.text())
        d.typed.setText("type Draft בקשה")
        d.language.setCurrentIndex(d.language.findData("he"))
        d.mode_buttons["hands"].setFocus()
        for i in range(16):
            hands = bool(i % 2)
            key(app.focusWidget(), Qt.Key.Key_Left if hands else Qt.Key.Key_Right)
            self.assertEqual(d.mode, "hands" if hands else "ptt")
            self.assertTrue(d.mode_buttons[d.mode].isChecked())
            self.assertEqual(d.wake.isEnabled(), hands)
            if i == 1:
                d.wake.setCurrentIndex(d.wake.findData("computer"))
            self.assertIn(d.words[0] if hands else "F8", d.instructions.text())
        self.assertEqual(settings.load().wake, "computer")
        self.assertNotIn("Draft", settings.file_name().read_text())
        self.page(w.meeting_index)
        self.page(w.desktop_index)
        self.assertEqual((d.typed.text(), d.language.currentData()), ("type Draft בקשה", "he"))
        other = self.open_window()
        self.assertEqual(other.desktop.wake.currentData(), "computer")
        self.assertFalse(other.desktop.typed.text())
        self.assertIsNone(w.job)
        self.record.assert_not_called()

    def test_offline_benchmark_links_to_slowest_and_never_reuses_a_stale_score(self):
        from offline.action_test import Speed
        from offline.benchmark import GREEN, RED
        from offline.checks import OfflineReport

        w = self.w
        self.page(w.check_index)

        def test_check(status, stop, post, *, server):
            self.assertIsNone(server)
            rows = []
            for i in range(20):
                t = Timeline("scroll_test", "end", post, at=1, language="Auto")
                for code in ("queue", "speech", "route", "check", "dispatch", "paint"):
                    t.enter(code, 1.04)
                t.finish("painted", 1 + ((slow if i == 7 else 56) / 1000))
                rows.append(t.result())
            return OfflineReport(31, Speed(tuple(rows)))

        for slow, color in [(500, RED), (488, GREEN)]:
            with patch("offline.checks.offline_check", test_check):
                w.check_button.click()
                wait_for(lambda: w.job is None)
                pump()
            self.assertIn(color, w.speed_status.styleSheet())
            self.assertTrue(w.speed_button.isVisible())
            self.assertEqual(len(w.check_report.speed.rows), 20)
            self.assertEqual(w.check_report.speed.passed, slow < 500)
            self.assertIn(w.check_report.speed.summary, w.speed_status.text())
            w.speed_button.click()
            pump()
            self.assertEqual(w.tabs.currentIndex(), w.bench_index)
            self.assertEqual(w.bench.current()[0].full, slow)
            self.assertIn(color, w.bench.headline.styleSheet())
            self.page(w.check_index)
        local = w.check_report.speed
        partial = OfflineReport(32, local, server_failed=True)
        with patch("offline.checks.offline_check", return_value=partial):
            w.check_button.click()
            wait_for(lambda: w.job is None)
            pump()
        self.assertIn(local.summary, w.speed_local.text())
        self.assertIn("Server test failed", w.speed_status.text())
        self.assertIn(RED, w.speed_status.styleSheet())
        self.assertEqual(w.speed_number, local.slowest.number)
        self.assertTrue(w.copy_times.isVisible())
        with patch("offline.ui.QApplication") as qt:
            w.copy_check_timings()
            qt.clipboard.return_value.setText.assert_called_once_with(partial.timings())
        with patch("offline.checks.offline_check", side_effect=UserError("Interrupted")):
            w.check_button.click()
            wait_for(lambda: w.job is None)
            self.assertFalse(w.speed_button.isVisible())
            self.assertFalse(w.speed_status.isVisible())
            self.assertIsNone(w.check_report)
            self.assertIn("Interrupted", w.checks.toPlainText())

    def test_model_change_separates_history_and_keeps_copies_specific_to_one_run(self):
        board = self.w.bench
        measurements = []
        for model, elapsed in (("private-A", 0.6), ("private-B", 0.04), ("private-B", 0.08)):
            self.save(model)
            meter = Timeline("server", "route", board.feed, at=0)
            meter.finish("response", elapsed)
            pump()
            measurements.append(board.runs[meter.number])
        old, first, last = measurements
        self.assertNotEqual(old.connection, first.connection)
        self.assertEqual(first.connection, last.connection)
        self.page(self.w.bench_index)
        board.latest()
        self.assertIn("2 measurements", board.stats.text())
        self.assertIn("Median 60.0", board.stats.text())
        board.selector.setCurrentIndex(board.selector.findData(old.number))
        self.assertIn("1 measurement", board.stats.text())
        self.assertIn("Median 600.0 ms", board.stats.text())
        with patch("offline.benchmark.QApplication") as qt:
            qt.instance.return_value = QCoreApplication.instance()
            board.copy()
            text = qt.clipboard.return_value.setText.call_args.args[0]
        # Copy includes the selected run and its connection's statistics.
        self.assertIn(f"#{old.number}   {old.title}", text)
        self.assertIn("Total\t490 ms\t600.0 ms\tTiming only", text)
        self.assertIn(board.stats.text(), text)
        for unwanted in (URL, TOKEN, "private-A", "private-B", first.title, "Median 60.0 ms", "measurements"):
            self.assertNotIn(unwanted, text)

    def test_benchmark_history_under_pressure_and_keyboard_exit(self):
        w = self.w
        board = w.bench
        for i in range(120):
            meter = Timeline("hands_ask", "buffer", board.feed, at=1.0)
            meter.enter("route", at=1.03)
            meter.enter("first", at=1.06)
            meter.enter("paint", at=1.36)
            meter.finish("proposal", at=1.378)
            if i == 100:
                self.page(w.bench_index)
                board.selector.setCurrentIndex(board.templates + 5)
                selected = board.selector.currentData()
        pump()
        self.assertEqual(len(board.runs), 100)
        self.assertEqual(board.selector.count(), board.templates + 100)
        self.assertEqual(board.selector.currentData(), selected)
        self.assertEqual(board.current()[0].number, selected)
        self.assertFalse(board.refresh.isActive())
        board.table.setFocus()
        pump()
        key(board.table, Qt.Key.Key_Tab)
        self.assertIsNot(app.focusWidget(), board.table)
        board.clear_button.click()
        self.assertFalse(board.runs)
        self.assertEqual(board.selector.count(), board.templates)

    def test_typed_dispatch_is_distinct_from_verified_screen_change(self):
        from offline.benchmark import GREEN

        w = self.w
        b = w.bench
        self.page(w.bench_index)
        for outcome in ("sent", "stopped", "failed", "pointer"):
            meter = Timeline("typed", "check", b.feed, at=1.0)
            meter.enter("dispatch", at=1.005)
            pump()
            self.assertFalse(b.clear_button.isEnabled() or b.copy_button.isEnabled())
            self.assertTrue(b.refresh.isActive())
            meter.finish(outcome, at=1.032)
            pump()
            result, profile = b.current()
            self.assertEqual((profile, result.outcome, result.full), ("typed", outcome, 32))
            self.assertEqual(GREEN in b.headline.styleSheet(), outcome == "pointer")
            self.assertTrue(b.clear_button.isEnabled() and b.copy_button.isEnabled())
            self.assertFalse(b.refresh.isActive())
        self.assertEqual(len(b.runs), 4)
        self.assertIsNone(w.job)

    def test_validation_is_visible_on_small_screens(self):
        w = self.w
        for width, height in [(545, 430), (840, 510)]:
            with self.subTest(width=width):
                w.resize(width, height)
                self.page(w.connection_index)
                w.url.setText("http://generated.invalid")
                w.test_button.click()
                pump()
                self.assertIn("unencrypted", w.connection_note.text())
                self.assertFalse(w.connection_note.visibleRegion().isEmpty())
                self.assertEqual(w.connection_note.objectName(), "error")
                self.probe.assert_not_called()
                self.assertFalse(settings.file_name().exists())
        self.page(w.desktop_index)
        w.resize(545, 430)
        d = w.desktop
        d.typed.setText("switch to")
        old = d.state.text()
        with patch.object(d, "start") as launch:
            d.type_button.click()
            pump()
            launch.assert_not_called()
        self.assertNotEqual(old, d.state.text())
        self.assertFalse(d.state.visibleRegion().isEmpty())

    def test_long_model_does_not_push_controls_out_of_view(self):
        self.save(model="A" * 190)
        w = self.w
        self.page(w.desktop_index)
        d = w.desktop
        d.typed.setText("type " + "א" * 160)
        for width in (1016, 840, 545):
            w.resize(width, 510)
            pump()
            outer = w.tabs.currentWidget().findChild(QScrollArea)
            self.assertEqual(outer.horizontalScrollBar().maximum(), 0, f"Desktop width {width}")
            for control in (d.typed, d.type_button, d.replies.mode, d.replies.voice, d.replies.test):
                outer.ensureWidgetVisible(control)
                pump()
                self.assertTrue(control.visibleRegion().contains(control.rect().center()))
        self.assertEqual(d.typed.text(), "type " + "א" * 160)

    def test_desktop_discloses_quick_actions_and_server_use_when_panels_fold(self):
        w = self.w
        w.resize(1016, 740)
        d = w.desktop
        pump()
        self.assertFalse(d.options.isVisible() or d.examples.isVisible())
        self.assert_reachable([d.examples_button, d.options_button, d.start_button])
        self.assertIn("Clicks always ask", d.options_summary.text())
        self.assertNotIn("server", d.options_summary.text())
        d.options_button.click()
        pump()
        self.assertTrue(d.options.isVisible())
        d.instant.setChecked(True)
        d.instant_tabs.setChecked(True)
        d.model.setChecked(True)
        d.examples_button.click()
        pump()
        self.assertFalse(d.options.isVisible() or d.options_button.isChecked())
        self.assertTrue(d.examples.isVisible())
        d.options_button.click()
        pump()
        self.assertFalse(d.examples.isVisible() or d.examples_button.isChecked())
        self.assertTrue(d.options.isVisible())
        d.options_button.click()
        pump()
        self.assertFalse(d.options.isVisible() or d.examples.isVisible())
        self.assert_reachable([d.examples_button, d.options_button, d.start_button])
        for warning in ("No approval", "window switches", "new tabs", "sends text to your server"):
            self.assertIn(warning, d.options_summary.text())
            self.assertIn(warning, d.options_summary.accessibleDescription())
        self.assertTrue(d.options_summary.visibleRegion().contains(d.options_summary.rect().center()))

    def test_voice_options_fit_the_smallest_desktop_page(self):
        w = self.w
        w.resize(545, 430)
        r = w.desktop.replies
        outer = w.tabs.currentWidget().findChild(QScrollArea)
        for combo in (r.voice, r.mode):
            for index in range(combo.count()):
                combo.setCurrentIndex(index)
                pump()
                with self.subTest(option=combo.currentData()):
                    outer.ensureWidgetVisible(combo)
                    pump()
                    self.assertTrue(combo.visibleRegion().contains(combo.rect().center()))
                    self.assertFalse(r.test.visibleRegion().isEmpty())
                    self.assertEqual(outer.horizontalScrollBar().maximum(), 0)
                    self.assertGreaterEqual(
                        combo.width(), combo.fontMetrics().horizontalAdvance(combo.currentText()) + 25
                    )
        self.assertFalse(w.job or r.previewing)

    def test_invalid_input_and_display_refresh_preserve_the_typed_draft(self):
        w = self.w
        d = w.desktop
        d.monitor_box.setCurrentIndex(2)
        chosen = d.monitor_box.currentData()
        with (
            patch.object(d, "start") as launch,
            patch.object(w, "approve_request", return_value=False) as confirm,
        ):
            for text in ("   ", "No such command", "switch to", "zoom 0", "window 21", "type " + "a" * 161):
                d.typed.setText(text)
                d.type_button.click()
                pump()
                self.assertTrue(w.isVisible())
                self.assertIsNone(w.job)
                self.assertEqual(d.typed.text(), text)
            launch.assert_not_called()
            confirm.assert_not_called()
            d.typed.setText("type Draft טיוטה")
            with patch("offline.desktop_voice.displays", return_value=app.screens()[:1]):
                d.select_screens()
                self.assertEqual(d.monitor_box.count(), 1)
            d.select_screens()
            self.assertEqual(d.monitor_box.currentData(), chosen)
            for index in range(w.tabs.count()):
                self.page(index)
            self.page(w.desktop_index)
            self.assertEqual(d.typed.text(), "type Draft טיוטה")
            launch.assert_not_called()
            confirm.assert_not_called()

    def test_key_lifecycle_across_edits_revert_forget_and_reopen(self):
        w = self.w
        self.save()
        self.assertFalse(w.ca.isVisible())
        w.more_settings.click()
        pump()
        self.assertTrue(w.ca.isVisible())
        self.assertEqual(w.auth.echoMode(), QLineEdit.EchoMode.Password)
        for field in (w.url, w.ca):
            key(field, Qt.Key.Key_X, text="x")
            self.assertFalse(w.auth.text())
            key(w.auth, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            self.assertFalse(w.auth.text())
            w.undo_button.click()
            self.assertEqual(w.auth.text(), TOKEN)
        w.exact.click()
        self.assertFalse(w.auth.text())
        w.undo_button.click()
        with patch.object(QFileDialog, "getOpenFileName", return_value=("C:/generated.pem", "")):
            w.browse.click()
        self.assertFalse(w.auth.text())
        w.undo_button.click()
        self.assertEqual(w.auth.text(), TOKEN)
        self.assertFalse(self.open_window().key)
        self.assertFalse(self.open_window(("https://other.invalid", TOKEN)).key)
        self.assertEqual(self.open_window((parse(w.cfg).url, TOKEN)).key, TOKEN)
        w.reset_button.click()
        self.assertFalse(w.auth.text() or w.key or w.cfg.url or settings.file_name().exists())
        self.assertFalse(w.desktop.model.isEnabled() or w.bench.model_button.isEnabled())
        self.assertFalse(w.check_model.isChecked())

    def test_key_warning_survives_typing_without_scrolling_away_the_url(self):
        w = self.w
        w.resize(545, 430)
        self.page(w.connection_index)
        w.url.setText(URL)
        w.auth.setText(TOKEN)
        w.url.setFocus()
        pump()
        for _ in range(4):
            key(w.url, Qt.Key.Key_X, text="x")
            self.assertFalse(w.auth.text())
            self.assertIn("key", w.footer.text().lower())
            self.assertIn("key", w.connection_note.text().lower())
            self.assertIs(app.focusWidget(), w.url)
            self.assertFalse(w.url.visibleRegion().isEmpty())
        warning = w.footer.text()
        w.auth.setFocus()
        key(w.auth, Qt.Key.Key_Y, text="y")
        self.assertNotEqual(w.footer.text(), warning)
        self.assertFalse(settings.file_name().exists())

    def test_corrupt_profile_is_not_overwritten_by_preferences(self):
        path = settings.file_name()
        path.parent.mkdir()
        path.write_bytes(b"{invalid settings")
        w = self.open_window()
        self.assertFalse(w.can_save_preferences)
        w.desktop.language.setCurrentIndex(w.desktop.language.findData("he"))
        w.desktop.mode_buttons["hands"].click()
        w.desktop.wake.setCurrentIndex(w.desktop.wake.findData("computer"))
        w.desktop.replies.mode.setCurrentIndex(w.desktop.replies.mode.findData("actions"))
        w.desktop.replies.voice.setCurrentIndex(w.desktop.replies.voice.findData("custom"))
        self.assertEqual(path.read_bytes(), b"{invalid settings")
        w.reset_button.click()
        self.assertFalse(path.exists())
        self.assertTrue(w.can_save_preferences)
        self.assertEqual(w.desktop.wake.currentData(), "computer")
        w.desktop.wake.setCurrentIndex(w.desktop.wake.findData("nova"))
        self.assertEqual(settings.load().wake, "nova")
        w.desktop.wake.setCurrentIndex(w.desktop.wake.findData("computer"))
        self.assertEqual(settings.load().wake, "computer")

    def test_insecure_url_reveals_opt_in_without_granting_permission(self):
        w = self.w
        self.page(w.connection_index)
        w.resize(545, 430)
        self.assertFalse(w.more_settings.isChecked())
        w.url.setFocus()
        w.url.setText("http://generated.invali")
        key(w.url, Qt.Key.Key_D, text="d")
        self.assertEqual(w.url.text(), "http://generated.invalid")
        self.assertTrue(w.more_settings.isChecked() and w.allow_http.isVisible())
        self.assertFalse(w.allow_http.isChecked())
        self.assertIs(app.focusWidget(), w.url)
        self.assertFalse(w.url.visibleRegion().isEmpty())
        w.test_button.click()
        self.probe.assert_not_called()
        self.assertFalse(settings.file_name().exists())

    def test_failed_replacement_and_failed_disk_write_keep_saved_credentials(self):
        self.save()
        w = self.w
        original = w.cfg
        for failure in ("connection", "save"):
            w.url.setText("https://other.invalid")
            w.auth.setText("replacement")
            problem = UserError("Generated failure.")
            self.probe.side_effect = (
                problem if failure == "connection" else lambda cfg, token: (cfg, "Connected")
            )
            with patch.object(settings, "save", side_effect=problem):
                w.test_button.click()
                wait_for(lambda: w.job is None)
            self.assertIn("Generated failure", w.connection_note.text())
            self.assertEqual((w.cfg, settings.load(), w.key), (original, original, TOKEN))
            w.undo_button.click()
            self.assertEqual((w.url.text(), w.auth.text()), (URL, TOKEN))

    def test_cancel_connection_while_viewing_benchmark(self):
        self.save()
        w = self.w
        started = threading.Event()
        stopped = threading.Event()

        async def block(cfg, token):
            started.set()
            try:
                await asyncio.sleep(3)
            finally:
                stopped.set()

        self.probe.side_effect = block
        w.auth.setText("replacement")
        w.test_button.click()
        wait_for(started.is_set)
        self.assertFalse(any(item.isEnabled() for item in w.connection_controls))
        self.page(w.bench_index)
        self.assertFalse(w.bench.model_button.isEnabled() or w.bench.mic_button.isEnabled())
        self.assertTrue(w.cancel_button.isVisible())
        w.cancel_button.click()
        wait_for(lambda: w.job is None)
        self.assertTrue(stopped.is_set())
        self.page(w.connection_index)
        self.assertTrue(w.stop.is_set())
        self.assertNotIn("replacement", w.connection_note.text())
        self.assertEqual(w.key, TOKEN)
        self.assertEqual(w.cfg, settings.load())
        self.assertTrue(all(item.isEnabled() for item in w.connection_controls))

    def test_typed_and_spoken_controls_cannot_interrupt_a_running_job(self):
        self.save()
        w = self.w
        d = w.desktop
        self.page(w.desktop_index)
        d.typed.setText("type Review שלום")
        self.probe.reset_mock()
        with patch.object(d, "start") as launch, patch.object(w, "approve_request", return_value=True):
            w.begin("check", "Busy", lambda status, stop: stop.wait(3))
            self.assertEqual(w.job, "check")
            self.assertFalse(d.start_button.isEnabled() or d.type_button.isEnabled() or d.typed.isEnabled())
            for item in (d.replies.mode, d.replies.voice, d.replies.test):
                self.assertFalse(item.isEnabled())
            d.replies.test.click()
            d.replies.preview()
            self.assertFalse(d.replies.previewing)
            d.type_button.click()
            d.start_button.click()
            d.start_typed()
            d.begin()
            self.page(w.bench_index)
            self.assertFalse(w.tabs.isTabEnabled(w.connection_index) or w.tabs.isTabEnabled(w.meeting_index))
            self.assertTrue(w.cancel_button.isVisible())
            w.cancel_button.click()
            wait_for(lambda: w.job is None)
            launch.assert_not_called()
            self.page(w.desktop_index)
            self.assertEqual(d.typed.text(), "type Review שלום")
            d.type_button.click()
            launch.assert_called_once()
            self.assertNotIn(TOKEN, repr(launch.call_args))
            self.assertIsNone(launch.call_args.kwargs.get("listener", "missing"))
            self.probe.assert_not_called()
            self.assertFalse(w.job)
            self.assertNotIn("Review שלום", settings.file_name().read_text())

    def test_typed_keyboard_fallback_and_meeting_drafts_are_independent(self):
        w = self.w
        d = w.desktop
        m = w.meetings
        d.typed.setFocus()
        d.typed.setText("switch to")
        with patch.object(d, "start") as launch, patch.object(w, "approve_request", return_value=True):
            key(d.typed, Qt.Key.Key_Return)
            launch.assert_not_called()
            d.typed.setText("switch to Excel")
            self.page(w.meeting_index)
            try:
                m.transcript.setPlainText("Test transcript שלום")
                self.assertTrue(m.unsaved)
                self.page(w.desktop_index)
                self.assertEqual(d.typed.text(), "switch to Excel")
                d.typed.setFocus()
                key(d.typed, Qt.Key.Key_Return)
                launch.assert_called_once()
                self.assertIsNone(launch.call_args.kwargs.get("listener", "missing"))
                self.assertFalse(m.controls or d.active)
                self.assertEqual(m.transcript.toPlainText(), "Test transcript שלום")
            finally:
                m.clear()
        self.record.assert_not_called()

    @contextmanager
    def desktop_preview(self, text="Review בקשה", *, scroll=False):
        # Exercise the real offscreen bar and controller, including Win32 validation
        # and Unicode encoding. Every OS boundary is replaced before session start.
        from offline import voice_win as win

        w = self.w
        d = w.desktop
        fake = SimpleNamespace(
            front=0x150001,
            focus=102,
            hit=102,
            field=b"a1b2c3d4",
            keys=set(),
            events=[],
            pointer=(140, 180),
            covered=False,
        )
        releases = []

        def register(handle, number, mod, vk):
            fake.keys.add(number)
            return True

        def screen_rect(screen):
            r = screen.geometry()
            scale = screen.devicePixelRatio()
            return Box(r.x(), r.y(), round(r.width() * scale), round(r.height() * scale))

        def move(x, y):
            fake.pointer = (x, y)
            fake.events.append(("move", x, y))
            if fake.covered:
                fake.hit = 201
            return True

        def send(count, array, size):
            for event in array:
                if event.type == 0:
                    m = event.value.m
                    fake.events.append(("mouse", fake.hit, fake.pointer, m.flags, m.data))
                else:
                    k = event.value.k
                    fake.events.append((fake.front, fake.focus, event.type, k.vk, k.scan, k.flags))
            return count

        with (
            patch.multiple(
                win,
                lock=lambda: 42,
                desktop_guard=lambda *_: None,
                close=releases.append,
                register=register,
                unregister=lambda handle, number: fake.keys.remove(number),
                screen_rect=screen_rect,
                held=lambda vk: False,
                front=lambda: fake.front,
                focus=lambda: fake.focus,
                pointer=lambda: fake.pointer,
                move_mouse=move,
                window_at=lambda point: fake.hit,
                get_parent=lambda hwnd, kind: fake.front if hwnd == fake.focus else hwnd,
                identify=lambda hwnd: win.Identity(hwnd, 1000, 5),
                visible=lambda hwnd: True,
                title=lambda item: "Sample editor",
                password=lambda hwnd: False,
                field_id=lambda target, **kwargs: fake.field,
                executable=lambda target: "notepad.exe",
                send=send,
            ),
            patch("offline.listener.listen", side_effect=AssertionError) as listen,
        ):
            try:
                command = Command("scroll", "up") if scroll else Command("type", text)
                d.typed.setText("scroll up" if scroll else "type " + text)
                d.type_button.click()
                wait_for(lambda: d.pending and not d.pending.meter.active)
                self.assertEqual(d.pending.plan.command, command)
                self.assertEqual(d.pending.plan.target.hwnd, fake.focus)
                self.assertFalse(w.isVisible())
                self.assertTrue(d.typed_only and d.ready and not d.assistant)
                self.assertFalse(d.typed.isEnabled() or d.type_button.isEnabled())
                self.assertTrue(d.bar.approve.isVisible() and d.bar.approve.isEnabled())
                self.assertTrue(d.bar.reject.isVisible())
                self.assertIn("Sample editor", d.bar.status.text())
                if scroll:
                    self.assertEqual(d.pending.plan.point, fake.pointer)
                else:
                    self.assertIn(text, d.bar.status.text())
                self.assertEqual(fake.keys, {701})
                self.assertFalse(fake.events)
                yield fake
            finally:
                if d.active:
                    d.stop()
                    wait_for(lambda: not d.active)
            self.assertEqual(releases, [42])
            self.assertFalse(fake.keys or d.pending or w.job or d.monitor.isActive())
            self.assertTrue(w.isVisible())
            listen.assert_not_called()

    def test_typed_target_change_and_expiry_cannot_be_approved(self):
        d = self.w.desktop
        for change in ("foreground", "focus", "field", "expiry", "panel", "decline", "panic"):
            with self.subTest(change=change), self.desktop_preview() as fake:
                if change == "foreground":
                    fake.front, fake.focus = 201, 202
                elif change == "focus":
                    fake.focus = 103
                elif change == "field":
                    fake.field = b"deadbeef"
                elif change == "expiry":
                    d.pending.expires = time.perf_counter() - 1
                elif change == "panel":
                    d.panel()
                    self.assertTrue(self.w.isVisible())
                if change == "decline":
                    d.bar.reject.click()
                elif change == "panic":
                    self.w.cancel_button.click()
                else:
                    d.bar.approve.click()
                wait_for(lambda: not d.pending and not d.executing)
                d.confirm_typed()
                pump()
                self.assertFalse(fake.events)
            self.assertFalse(fake.events)

    def test_typed_approval_delivers_only_the_reviewed_text_once(self):
        self.save()
        self.page(self.w.desktop_index)
        d = self.w.desktop
        # Model consent for voice must not route local typed commands to an assistant.
        d.model.setChecked(True)
        text = "Review שלום 7"
        expected = [(0x150001, 102, 1, 0, ord(ch), flags) for ch in text for flags in (4, 6)]
        for via_button in (True, False):
            with self.subTest(via_button=via_button), self.desktop_preview(text) as fake:
                if via_button:
                    d.bar.approve.click()
                else:
                    d.confirm_typed()
                wait_for(lambda: not d.pending and not d.executing)
                d.confirm_typed()
                pump()
                self.assertEqual(fake.events, expected)
            self.assertEqual(fake.events, expected)

    def test_typed_scroll_returns_from_run_button_and_rechecks_the_original_point(self):
        d = self.w.desktop
        for covered in (False, True):
            with self.subTest(covered=covered), self.desktop_preview(scroll=True) as fake:
                point = fake.pointer
                fake.pointer = (700, 28)
                fake.covered = covered
                d.bar.approve.click()
                wait_for(lambda: not d.pending and not d.executing)
                expected = [("move", *point)]
                if not covered:
                    expected.append(("mouse", fake.focus, point, 0x0800, 360))
                self.assertEqual(fake.events, expected)

    def test_typed_model_request_requires_an_opt_in_and_review(self):
        self.save()
        w = self.w
        d = w.desktop
        self.page(w.desktop_index)
        d.typed.setText("ask list the latest headings")
        with patch.object(d, "start") as launch:
            with patch.object(w, "approve_request") as review:
                d.type_button.click()
                review.assert_not_called()
            d.model.setChecked(True)
            with self.consent(required=(parse(w.cfg).url, "list the latest headings")):
                d.type_button.click()
            self.assertFalse(w.job or d.active)
            self.assertTrue(w.isVisible())
            launch.assert_not_called()

    def test_keyboard_cycle_skips_unavailable_pages_while_busy(self):
        w = self.w
        self.page(w.check_index)
        w.begin("check", "Busy", lambda status, stop: stop.wait(5))
        w.cancel_button.setFocus()
        try:
            self.assertEqual(
                [i for i in range(w.tabs.count()) if w.tabs.isTabEnabled(i)],
                [w.bench_index, w.check_index],
            )
            for expected in [w.bench_index, w.check_index] * 3:
                key(app.focusWidget(), Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
                self.assertEqual(w.tabs.currentIndex(), expected)
                self.assertTrue(w.cancel_button.isVisible() and w.cancel_button.isEnabled())
        finally:
            w.cancel_button.click()
            wait_for(lambda: w.job is None)
        self.assertTrue(all(w.tabs.isTabEnabled(i) for i in range(w.tabs.count())))

    def test_hotkey_and_stop_button_share_cancellation_while_viewing_benchmark(self):
        w = self.w
        self.page(w.check_index)
        with patch("offline.voice_win.unregister") as release:
            w.begin("check", "Busy", lambda status, stop: stop.wait(3))
            self.page(w.bench_index)
            # Deliver a synthetic MSG directly. No hotkey is registered with Windows.
            w.stop_handle = 321
            msg = wintypes.MSG()
            msg.message, msg.wParam = 0x312, 703
            self.assertTrue(w.nativeEvent(b"windows_generic_MSG", addressof(msg))[0])
            self.assertTrue(w.stop.is_set())
            self.assertFalse(w.cancel_button.isEnabled())
            w.cancel_button.click()
            wait_for(lambda: w.job is None)
            release.assert_called_once_with(321, 703)
            self.assertIsNone(w.stop_handle)
            self.assertFalse(w.timer.isActive() or w.cancel_button.isVisible())
            self.assertTrue(all(w.tabs.isTabEnabled(i) for i in range(w.tabs.count())))

    def consent(self, approve=False, *, required=(), excluded=(), repeat=None, long=False, route=None):
        def respond(dialog):
            # Open the real modal without blocking a nested event loop.
            dialog.open()
            pump()
            try:
                details = dialog.details
                self.assertTrue(dialog.cancel.isDefault())
                self.assertTrue(details.isReadOnly())
                text = details.toPlainText()
                for phrase in required:
                    self.assertIn(phrase, text)
                for phrase in (*excluded, TOKEN):
                    self.assertNotIn(phrase, text)
                self.assertEqual(details.horizontalScrollBar().maximum(), 0)
                if long:
                    self.assertGreater(details.verticalScrollBar().maximum(), 0)
                if route is not None:
                    routes = dialog.findChild(QComboBox)
                    self.assertTrue(routes.isVisible())
                    self.assertEqual(routes.currentData(), "e5")
                    routes.setCurrentIndex(routes.findData(route))
                    self.assertEqual(routes.currentData(), route)
                if repeat is not None:
                    option = dialog.findChild(QCheckBox)
                    self.assertTrue(option.isVisible())
                    self.assertFalse(option.isChecked())
                    if repeat:
                        option.setFocus()
                        key(option, Qt.Key.Key_Space)
                        self.assertTrue(option.isChecked())
                if approve:
                    dialog.approve.click()
                else:
                    key(dialog, Qt.Key.Key_Return)
                self.assertFalse(dialog.isVisible())
                return dialog.result()
            finally:
                dialog.close()

        return patch.object(Review, "exec", respond)

    def test_meeting_and_desktop_cancellation_never_cross_pages(self):
        w = self.w
        d, m = w.desktop, w.meetings
        d.typed.setText("type independent draft")
        self.page(w.meeting_index)
        try:
            m.transcript.setPlainText("Generated transcript")
            with self.consent(False):
                self.assertFalse(w.close())
            self.assertTrue(w.isVisible() and m.unsaved)
            self.assertEqual(m.transcript.toPlainText(), "Generated transcript")
            with self.consent(True):
                m.new.click()
            self.assertFalse(m.unsaved or m.transcript.toPlainText())
            self.page(w.desktop_index)
            self.assertEqual(d.typed.text(), "type independent draft")
        finally:
            m.clear()

    def test_full_destination_can_be_reviewed_before_consent(self):
        w = self.w
        cfg = Settings(url=URL + "/" + "W" * 1400, model="A" * 190)
        w.cfg, w.key = cfg, TOKEN
        w.populate()
        w.sync()
        self.page(w.bench_index)
        with self.consent(required=(parse(cfg).url, cfg.model), long=True), patch.object(w, "begin") as begin:
            w.bench.model()
            begin.assert_not_called()
        self.assertIsNone(w.job)

    def install_mics(self):
        from offline.microphones import Microphone

        p = self.w.meetings.mic
        p.prepare_scan()
        devices = [
            Microphone(4, "Room", 0, 16000, True, "Conference room"),
            Microphone(6, "Headset", 0, 16000, False, "My USB headset"),
        ]
        p.listed(p.scan, devices, "")
        return devices

    def test_selected_input_is_shared_tested_and_checked_again_after_consent(self):
        w = self.w
        d, p = w.desktop, w.meetings.mic
        self.page(w.desktop_index)
        w.resize(1016, 740)
        room, headset = self.install_mics()
        mic = d.mic
        pump()
        self.assert_reachable([mic.combo, mic.test, mic.refresh, d.start_button])
        self.assertEqual(mic.combo.currentData(), room)
        self.assertIn("meetings", mic.combo.accessibleDescription())
        mic.combo.setFocus()
        key(mic.combo, Qt.Key.Key_End)
        pump()
        self.assertEqual(p.selected, headset)
        self.assertEqual(p.preferred, headset)
        self.assertEqual(mic.combo.currentData(), headset)
        release = threading.Event()

        def preview(device, stop, publish):
            publish("level", -22)
            release.wait(3)
            return ""

        with patch("offline.microphones.preview", side_effect=preview) as sample:
            try:
                mic.test.click()
                wait_for(lambda: mic.meter.value() == 38)
                self.assertEqual(sample.call_args.args[0], headset)
                self.assertEqual(w.job, "mic_test")
                self.assertFalse(d.start_button.isEnabled() or mic.combo.isEnabled())
                self.assertTrue(mic.meter.isVisible() and mic.reading.isVisible())
                self.assertEqual(mic.reading.text(), "-22 dB")
                self.assertEqual(mic.test.text(), "Stop test")
                mic.test.click()
            finally:
                release.set()
            wait_for(lambda: w.job is None)
        self.assertFalse(mic.meter.isVisible())
        self.assertIn("stopped", d.state.text().lower())
        with patch.object(d, "start") as start, patch.object(w, "begin") as begin:

            def swapped(*args):
                self.assertIn(headset.label, args[2])
                p.mic.setCurrentIndex(0)
                return True

            with patch.object(w, "approve_request", side_effect=swapped):
                d.begin()
                self.assertIn("changed", d.state.text())
                self.assertEqual(mic.combo.currentData(), room)
                p.mic.setCurrentIndex(p.mic.count() - 1)
                self.page(w.bench_index)
                w.bench.microphone()
                self.assertIn("changed", w.bench.message.text())
            start.assert_not_called()
            begin.assert_not_called()
        self.page(w.desktop_index)
        p.mic.setCurrentIndex(p.mic.count() - 1)
        p.prepare_scan()
        p.listed(p.scan, [room], "")
        self.assertIsNone(mic.combo.currentData())
        self.assertFalse(mic.test.isEnabled())
        self.assertTrue(mic.refresh.isEnabled())

    def test_desktop_and_model_consent_follow_selected_permissions(self):
        self.save()
        self.install_mics()
        w = self.w
        destination = parse(w.cfg).url
        self.page(w.desktop_index)
        d = w.desktop
        with patch.object(d, "start") as launch, patch.object(w, "begin") as begin:
            d.mode_buttons["ptt"].click()
            with self.consent(required=("F8",), excluded=(destination,)):
                d.begin()
            launch.assert_not_called()
            d.model.setChecked(True)
            d.mode_buttons["hands"].click()
            with self.consent(required=(destination, d.words[0])):
                d.begin()
            launch.assert_not_called()
            with self.consent(True, required=(destination, d.words[0])):
                d.begin()
            launch.assert_called_once()
            self.page(w.bench_index)
            with self.consent(required=(destination, w.cfg.model)):
                w.bench.model()
            begin.assert_not_called()
            with self.consent(True, required=(destination, w.cfg.model)):
                w.bench.model()
            self.assertEqual(begin.call_args.args[0], "server")
            self.assertIsNone(w.job)

    def test_offline_check_defaults_to_saved_server_but_decline_and_local_mode_stay_offline(self):
        self.save()
        w = self.w
        self.page(w.check_index)
        self.assertTrue(w.check_model.isEnabled() and w.check_model.isChecked())
        ep = parse(w.cfg).url
        with patch("offline.checks.offline_check", return_value="Example") as check:
            with self.consent(False, required=(ep, w.cfg.model, "20 fixed text")):
                w.check_button.click()
            check.assert_not_called()
            self.assertIn("cancelled", w.footer.text())
            with self.consent(True, required=(ep, w.cfg.model)):
                w.check_button.click()
            wait_for(lambda: w.job is None)
            self.assertEqual(check.call_args.kwargs["server"], (w.cfg, TOKEN))
            w.check_model.setChecked(False)
            w.check_button.click()
            wait_for(lambda: w.job is None)
            self.assertIsNone(check.call_args.kwargs["server"])
            self.assertNotIn(TOKEN, w.checks.toPlainText())

    def test_twenty_microphone_trials_require_fresh_explicit_opt_in(self):
        w = self.w
        self.page(w.bench_index)
        room, headset = self.install_mics()
        with patch.object(w, "begin") as begin, patch("offline.action_test.live", autospec=True) as fake_live:
            with self.consent(repeat=True):
                w.bench.microphone()
            begin.assert_not_called()
            for count, route in ((1, "e5"), (20, "direct"), (1, "e5")):
                with self.consent(True, repeat=count == 20, route=route):
                    w.bench.microphone()
                name, _, worker = begin.call_args.args
                self.assertEqual(name, "scroll_test")
                worker(lambda _: None, threading.Event())
                self.assertEqual(fake_live.call_args.kwargs["count"], count)
                self.assertEqual(fake_live.call_args.kwargs["engine"], route)
                self.assertEqual(fake_live.call_args.kwargs["microphone"], room)
            self.assertEqual(fake_live.call_count, 3)
            self.assertIsNone(w.job)

    def test_benchmark_listening_prompt_visible_on_small_screen(self):
        self.install_mics()
        w = self.w
        w.resize(545, 430)
        self.page(w.bench_index)

        def block(stop, post, status, *args, **kwargs):
            status("Listening   ·   3 of 20   ·   Say a sample command")
            stop.wait(3)
            return "Stopped"

        with patch("offline.action_test.live", block), self.consent(True, repeat=True):
            w.bench.mic_button.click()
            wait_for(lambda: "3 of 20" in w.bench.message.text() or "3 of 20" in w.footer.text())
            self.assertTrue(
                any(
                    "3 of 20" in item.text() and not item.visibleRegion().isEmpty()
                    for item in (w.bench.message, w.footer)
                )
            )
            self.assertTrue(w.cancel_button.isVisible())
            w.cancel_button.click()
            wait_for(lambda: w.job is None)

    def test_twenty_synthetic_scrolls_and_one_missed_command(self):
        room, _ = self.install_mics()
        w = self.w
        self.page(w.bench_index)

        def generated(session, language, notify, post, win, **kwargs):
            self.assertEqual(session.microphone, room)
            notify("ready", 0)
            for index in range(21):
                command = Command("scroll", "up" if index == 3 else "down")
                meter = Timeline("hands", "route", post, at=time.perf_counter() + 1)
                notify("heard", SimpleNamespace(command=command, meter=meter, text="scroll " + command.value))

        def painted(meter, index, stop):
            # Nine paints below 500 ms, one exactly at the limit, ten above.
            meter.enter("paint")
            meter.finish("painted", at=meter.start + 0.050 * (index + 1))
            return meter.result()

        with (
            patch("offline.action_test.Target") as target,
            patch("offline.listener.listen", generated),
            patch(
                "offline.matching.router",
                return_value=SimpleNamespace(propose=lambda s: Command("scroll", s.split()[-1])),
            ),
            self.consent(True, repeat=True),
        ):
            scroll = target.return_value.__enter__.return_value.scroll
            scroll.side_effect = painted
            w.bench.mic_button.click()
            wait_for(lambda: w.job is None)
            self.assertEqual(scroll.call_count, 20)
            self.assertEqual(len([r for r in w.bench.runs.values() if r.profile == "mic_e5_scroll"]), 21)
            for label in (w.bench.stats, w.bench.message):
                self.assertIn("P95 unverified", label.text())
                self.assertIn("9/21 attempts under 500 ms · 20 timed", label.text())
                self.assertIn("20/21 observed", label.text())
                self.assertIn("Median 525.0 ms", label.text())
                self.assertNotIn("P95 950.0", label.text())
                self.assertIn("1 missed", label.text())

    def test_escape_return_and_close_cannot_grant_reusable_permission(self):
        w = self.w
        summary = "Type <b>sample</b> " + "LongText" * 250
        decisions = []
        for code in (Qt.Key.Key_Escape, Qt.Key.Key_Return, None):

            def decline(dialog, code=code):
                dialog.open()
                pump()
                try:
                    self.assertEqual(summary, dialog.details.toPlainText())
                    self.assertTrue(dialog.details.isReadOnly() and dialog.cancel.isDefault())
                    self.assertGreater(dialog.details.verticalScrollBar().maximum(), 0)
                    if code is None:
                        dialog.close()
                    else:
                        key(dialog, code)
                    self.assertFalse(dialog.isVisible())
                    return dialog.result()
                finally:
                    dialog.close()

            with patch.object(Review, "exec", decline):
                decisions.append(w.approve_request("Review", "Desktop", summary, "Approve"))
        self.assertEqual(decisions, [False, False, False])
        with self.consent(True):
            self.assertTrue(w.approve_request("Review", "Desktop", "One accepted step", "Approve"))
        with self.consent(False, required=("New request",), excluded=("One accepted step",)):
            self.assertFalse(w.approve_request("Review", "Desktop", "New request", "Approve"))

    def test_repeated_cancel_and_close_under_status_pressure(self):
        w = self.w

        def flood(status, stop):
            for i in range(300):
                status(f"Synthetic {i}")
            stop.wait(3)
            return "Finished"

        self.page(w.check_index)
        for i in range(8):
            w.begin("check", "Starting", flood)
            self.page(w.bench_index)
            self.assertFalse(w.check_button.isEnabled())
            if i == 7:
                w.close()
            else:
                w.cancel_button.click()
                w.cancel_button.click()
            wait_for(lambda: w.job is None)
            self.assertFalse(w.timer.isActive())
            self.assertLessEqual(w.checks.blockCount(), 100)
            self.assertTrue(w.stop.is_set())
            self.assertNotIn("Finished", w.checks.toPlainText())
            if i != 7:
                self.page(w.check_index)
        self.assertFalse(w.isVisible())
        w.show()
        w.begin("check", "Starting", lambda status, stop: "Synthetic pass")
        wait_for(lambda: w.job is None)
        self.assertTrue(w.isVisible())
        self.assertFalse(w.pending_close)


if __name__ == "__main__":
    unittest.main(verbosity=2)
