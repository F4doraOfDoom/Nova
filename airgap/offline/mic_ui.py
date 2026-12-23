"""Meeting microphone picker and RMS meter. Listing never starts audio capture."""

from __future__ import annotations

import math
import threading

from PySide6.QtCore import QObject, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QProgressBar, QSizePolicy

from . import UserError, microphones
from .glass import Combo

CLOSING_STATE = "Microphone still closing…"
CLOSING_TEST = "Microphone still closing   ·   No test audio saved"


class Level(QProgressBar):
    """Read-only, accessible signal strength. Full range from −60 dBFS to 0 dBFS."""

    def __init__(self, *, small=False):
        super().__init__()
        self.setAccessibleName("Microphone input level")
        self.setRange(0, 60)
        self.setTextVisible(False)
        self.setMinimumWidth(48 if small else 86)
        self.setFixedHeight(14)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.level(None)

    def level(self, db):
        active = db is not None and math.isfinite(db)
        self.setValue(min(60, max(0, round(db) + 60)) if active else 0)
        text = f"Microphone level {round(db)} dBFS" if active else "No microphone level"
        self.setAccessibleDescription(text)
        self.setToolTip(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        count = max(6, min(36, self.width() // 9))
        step = self.width() / count
        for i in range(count):
            portion = (i + 0.5) / count
            color = "#ff7a88" if portion > 0.93 else "#ffce73" if portion > 0.78 else "#55dab5"
            painter.setBrush(QColor(color if self.value() / 60 >= portion else "#384454"))
            painter.drawRoundedRect(QRectF(i * step, 1, step - 2, self.height() - 2), 1.8, 1.8)
        painter.end()


class DesktopMicrophone:
    """One input choice shared with Meetings. Listing alone never opens a microphone."""

    def __init__(self, owner, layout, label, button, row):
        self.owner = owner
        self.panel = None
        self.caption = label("Nova mic", "label")
        self.combo = Combo()
        self.combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(6)
        self.combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.combo.setMinimumWidth(90)
        self.combo.setAccessibleName("Microphone for desktop commands, tests and meetings")
        self.refresh = button("Refresh", self.refresh_list, "quiet", "Check connected microphones")
        self.refresh.setAccessibleName("Refresh desktop microphone list")
        self.test = button("Test mic", self.test_input, "", "Check the level. No audio is saved.")
        self.meter = Level(small=True)
        self.reading = label("Mic off", "small")
        self.meter.hide()
        self.reading.hide()
        layout.addLayout(row(self.caption, (self.combo, 1), self.refresh, self.test))
        layout.addLayout(row((self.meter, 1), self.reading))

    def bind(self, panel):
        self.panel = panel
        self.combo.setModel(panel.mic.model())
        # Rebuilding the shared model may change the current index of both
        # widgets. Only an actual selection on this page may update preference.
        self.combo.activated.connect(self.choose)
        panel.desktop_input = self
        self.sync(False)

    def choose(self, index):
        p = self.panel
        if self.combo.isEnabled() and self.owner.window.job is None and p.scan is None:
            p.mic.setCurrentIndex(index)
        self.sync(self.owner.window.job == "mic_test")

    def refresh_list(self):
        self.panel.refresh_list()

    def test_input(self):
        self.panel.test_input()

    def sync(self, testing):
        panel = self.panel
        self.combo.setCurrentIndex(panel.mic.currentIndex())
        tip = panel.mic.currentText() + "\nUsed for commands, microphone tests and meetings."
        self.combo.setToolTip(tip)
        self.combo.setAccessibleDescription(tip)
        self.combo.setEnabled(panel.mic.isEnabled())
        self.refresh.setEnabled(panel.refresh.isEnabled())
        self.refresh.setVisible(not testing)
        self.test.setEnabled(panel.test.isEnabled())
        self.test.setText(panel.test.text())
        self.test.setAccessibleName(panel.test.accessibleName())
        self.meter.setVisible(testing)
        self.reading.setVisible(testing)
        if not testing:
            self.meter.level(None)
        if self.owner.window.job is None and panel.attached:
            if panel.closing.isActive():
                self.owner.state.setText(CLOSING_STATE)
            elif panel.scan is not None:
                self.owner.state.setText("Checking microphones…")
            elif not panel.available:
                self.owner.state.setText("Choose a microphone or click Refresh. You can still type.")
            elif self.owner.state.text() in (
                CLOSING_STATE,
                "Checking microphones…",
                "Choose a microphone or click Refresh. You can still type.",
            ):
                self.owner.state.setText("Microphone off")


class MicrophonePanel(QObject):
    scanned = Signal(object, object, str)

    def __init__(self, owner, layout, label, button, row):
        super().__init__(owner.window)
        self.owner = owner
        self.closing = QTimer(self)
        self.closing.setInterval(150)
        self.closing.timeout.connect(self.check_closed)
        self.desktop_input = None
        self.scan = None
        self.unavailable = False
        self.attached = False
        self.preferred = None
        self.default_index = -1
        self.audible = 0
        self.clipped = False
        self.quiet = 0
        self.peak = None
        self.hold = 0
        self.mic = Combo()
        self.mic.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mic.setMinimumContentsLength(6)
        self.mic.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.mic.setMinimumWidth(108)
        self.mic.setAccessibleName("Meeting microphone")
        self.mic.addItem("Check microphone list", None)
        self.mic.currentIndexChanged.connect(self.picked)
        self.refresh = button("Refresh", self.refresh_list, "quiet", "Check for connected microphones")
        self.refresh.setAccessibleName("Refresh microphone list")
        self.test = button("Test mic", self.test_input, "", "Listen for ten seconds. Nothing is saved.")
        self.test.setAccessibleName("Test microphone without recording")
        self.meter = Level()
        self.reading = label("Mic off", "small")
        self.reading.setMinimumWidth(90)
        self.reading.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.caption = label("Microphone", "label")
        self.meter_label = label("Input level", "small")
        layout.addLayout(row(self.caption, (self.mic, 1), self.refresh, self.test))
        layout.addLayout(row(self.meter_label, (self.meter, 1), self.reading))
        self.scanned.connect(self.listed, Qt.ConnectionType.QueuedConnection)

    def attach(self):
        # The desktop launcher wires hardware discovery. Offscreen renderers
        # and automated tests can provide their own device list.
        if self.attached:
            return
        self.attached = True
        self.owner.window.tabs.currentChanged.connect(self.tab)

    def tab(self, index):
        w = self.owner.window
        if index == w.meeting_index and not w.job and not self.owner.handoff:
            self.refresh_list()

    @property
    def selected(self):
        return self.mic.currentData()

    @property
    def name(self):
        return self.selected.label if self.selected else "no selected microphone"

    @property
    def available(self):
        return (
            self.selected is not None
            and self.selected.index >= 0
            and not self.unavailable
            and self.scan is None
            and not self.closing.isActive()
        )

    def wait_for_release(self):
        # The native worker may outlive a completed job after a driver
        # timeout. Leave its audio lease intact and poll only during recovery.
        if microphones.still_closing() and not self.closing.isActive():
            self.closing.start()
            self.reset()

    def show_stopped(self, text="Microphone off"):
        self.wait_for_release()
        self.owner.state.setText(CLOSING_STATE if self.closing.isActive() else text)

    def check_closed(self):
        if microphones.still_closing():
            return
        self.closing.stop()
        self.reset()
        owner = self.owner
        if owner.state.text() == CLOSING_STATE:
            owner.state.setText("Microphone off")
        if owner.window.footer.text() == CLOSING_TEST:
            owner.window.footer.setText("Microphone off   ·   No test audio saved")
        if owner.notice.text() == microphones.CLOSING:
            owner.message("The driver closed. Check any partial recording before retrying.", error=True)
        owner.sync()

    def picked(self):
        if self.selected is not None:
            self.preferred = None if self.mic.currentIndex() == self.default_index else self.selected
        self.unavailable = self.selected is None
        self.mic.setToolTip(self.mic.currentText())
        self.reset()
        if self.owner.window.job is None:
            self.owner.state.setText("Choose a microphone." if self.unavailable else "Ready to record")
        self.owner.sync()

    def refresh_list(self, *, startup=False):
        if self.scan is not None or self.owner.window.job or self.closing.isActive():
            return
        threading.Thread(target=self.prepare_scan(startup=startup), name="meeting-inputs", daemon=True).start()

    def prepare_voice(self):
        """Resolve first use on the startup worker, before desktop audio takes its lease."""
        if (
            self.attached
            and self.selected is None
            and not self.unavailable
            and self.scan is None
            and not self.closing.isActive()
        ):
            return self.prepare_scan()
        return None

    def prepare_scan(self, *, startup=False):
        token = self.scan = object()
        self.reading.setText("Checking…")
        self.owner.sync()

        def worker():
            devices = []
            error = ""
            for attempt in range(2 if startup else 1):
                try:
                    devices = microphones.enumerate_inputs()
                    error = ""
                except UserError as exc:
                    error = str(exc)
                except Exception:
                    error = microphones.UNAVAILABLE
                if not startup or attempt or devices or error in (microphones.BUSY, microphones.CLOSING):
                    break
                # A cold Windows audio service can briefly return an empty
                # endpoint list. Retry discovery once, without opening a mic.
                threading.Event().wait(0.65)
            try:
                self.scanned.emit(token, devices, error)
            except RuntimeError:
                pass

        return worker

    def listed(self, token, devices, error):
        if self.scan is not token:
            return
        self.scan = None
        if self.owner.window.job not in (None, "desktop"):
            if self.reading.text() == "Checking…":
                self.reset()
            return
        original = self.preferred
        old = self.mic.blockSignals(True)
        self.mic.clear()
        default = microphones.rematch(None, devices)
        matched = microphones.rematch(original, devices)
        missing = original is not None and matched is None
        self.unavailable = bool(error or matched is None)
        if self.unavailable:
            self.mic.addItem("Choose a microphone" if devices else "No microphone found", None)
        self.default_index = -1
        if default:
            self.default_index = self.mic.count()
            self.mic.addItem("Windows default · " + default.label.removesuffix(" · Default"), default)
        choices = self.mic.count()
        for choice in devices:
            self.mic.addItem(choice.label, choice)
            self.mic.setItemData(self.mic.count() - 1, choice.label, Qt.ItemDataRole.ToolTipRole)
        if not self.unavailable and original is not None:
            self.mic.setCurrentIndex(choices + devices.index(matched))
            self.preferred = matched
        else:
            self.mic.setCurrentIndex(0)
        self.mic.blockSignals(old)
        self.mic.setToolTip(self.mic.currentText())
        self.reset()
        if self.unavailable:
            issue = (
                microphones.CHANGED
                if missing
                else "Choose a microphone."
                if devices
                else microphones.UNAVAILABLE
            )
            self.owner.state.setText(error or issue)
        else:
            if not self.owner.saved and not self.owner.transcript.toPlainText():
                self.owner.state.setText("Ready to record")
        self.owner.sync()

    def sync(self, idle, recording, testing):
        if idle:
            self.wait_for_release()
        closing = self.closing.isActive()
        if closing:
            self.owner.state.setText(CLOSING_STATE)
        scanning = self.scan is not None or closing
        self.mic.setEnabled(idle and not scanning and (self.mic.count() > 1 or not self.unavailable))
        self.refresh.setEnabled(idle and not scanning)
        self.test.setEnabled((idle and self.available) or testing)
        self.test.setText("Stop test" if testing else "Test mic")
        self.test.setAccessibleName("Stop microphone test" if testing else "Test microphone without recording")
        self.caption.setText("Mic" if self.owner.compact else "Microphone")
        show = (
            closing
            or recording
            or testing
            or self.unavailable
            or not self.owner.saved
            or not self.owner.transcript.toPlainText().strip()
        )
        for item in (self.caption, self.mic, self.meter_label, self.meter, self.reading):
            item.setVisible(show)
        self.refresh.setVisible(show and not recording and not testing)
        self.test.setVisible(show and not recording)
        if not show:
            self.meter.level(None)
        if self.desktop_input:
            self.desktop_input.sync(testing)

    def reset(self, transition=""):
        self.quiet = self.hold = self.audible = 0
        self.clipped = False
        self.peak = None
        self.meter.level(None)
        self.reading.setText("Closing…" if self.closing.isActive() else transition or "Mic off")
        if self.desktop_input:
            self.desktop_input.meter.level(None)
            self.desktop_input.reading.setText(self.reading.text())
        if self.owner.badge:
            self.owner.badge.level.level(None)

    def sample(self, db):
        if not math.isfinite(db):
            return
        self.quiet = self.quiet + 1 if db <= -48 else 0
        self.peak = max(self.peak if self.peak is not None else -120, db)
        clipped = getattr(db, "clipped", False)
        self.clipped |= clipped
        if db > -48:
            self.audible += 1
        self.hold = 7 if clipped or db > -4 else max(0, self.hold - 1)
        self.meter.level(db)
        self.reading.setText("Too loud" if self.hold else "Quiet" if db <= -48 else f"{db:.0f} dB")
        if self.desktop_input and self.owner.window.job == "mic_test":
            self.desktop_input.meter.level(db)
            self.desktop_input.reading.setText(self.reading.text())
        if self.owner.badge:
            self.owner.badge.level.level(db)
        if self.quiet >= 40:
            self.owner.state.setText("No sound yet. Check mute or move closer to the microphone.")
        elif self.owner.window.job == "mic_test":
            self.owner.state.setText("Testing only   ·   Speak now. Nothing is recorded.")

    def test_input(self):
        w = self.owner.window
        if w.job == "mic_test":
            w.cancel()
            return
        if w.job or not self.available:
            return
        self.reset("Starting…")
        self.owner.state.setText("Testing only   ·   Speak now. Nothing is recorded.")
        if self.desktop_input and w.tabs.currentIndex() == w.desktop_index:
            self.desktop_input.owner.state.setText("Speak now. No audio is saved.")
        source = self.owner.controls = object()
        device = self.selected

        def publish(event, value):
            w.events.put(("meeting", (source, event, value)))

        w.begin(
            "mic_test",
            "10-second mic test   ·   No audio saved",
            lambda status, stop: microphones.preview(device, stop, publish),
        )

    def complete(self, result, error, stopped):
        peak, clipped, audible = self.peak, self.clipped, self.audible
        self.reset()
        self.owner.controls = None
        if error:
            text = "Microphone off. Test interrupted." if str(result) == microphones.CLOSING else str(result)
        elif stopped:
            text = "Test stopped. No audio saved."
        elif clipped:
            text = "Very loud. Reduce the Windows microphone volume and test again."
        elif peak is None or peak <= -48:
            text = "No sound detected. Check mute or try a different microphone."
        elif audible < 6:
            text = "Only a brief sound detected. Test again and speak for a few seconds."
        elif peak > -4:
            text = "Very loud. Move back or reduce the Windows microphone volume."
        else:
            text = "Sound detected. You're ready to record."
        self.show_stopped(text)
        if self.desktop_input and self.owner.window.source_index == self.owner.window.desktop_index:
            self.desktop_input.owner.state.setText(text.replace("ready to record", "ready to speak"))
        self.owner.sync()
        self.owner.window.footer.setText(
            CLOSING_TEST if self.closing.isActive() else "Microphone off   ·   No test audio saved"
        )
