"""Offscreen meeting picker, level preview and recording with synthetic PortAudio endpoints."""

# ruff: noqa: E402
import json
import os
import sys
import tempfile
import threading
import time
import wave
from collections import deque
from contextlib import ExitStack
from itertools import combinations
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()
from PySide6.QtCore import QEvent, Qt, QTimer

from offline import meeting_audio as audio
from offline import microphones
from offline.policy import Settings
from offline.ui import Review, Window, application

stats = dict(suite="meeting-devices", checks=0, failures=0, scans=0, opens=0, reads=0)
errors = []
NAME = "מיקרופון חדר ישיבות · USB " + "Conference " * 8


def check(ok, name):
    stats["checks"] += 1
    if not ok:
        stats["failures"] += 1
        print("FAIL", name, flush=True)


def endpoint(index, name, channels=1):
    return dict(index=index, name=name, hostapi=0, default_samplerate=16000, max_input_channels=channels)


def waveform(value, count):
    return (value.to_bytes(2, "little", signed=True) + (-value).to_bytes(2, "little", signed=True)) * (
        count // 2
    )


class Driver:
    """Silence between bursts is simulated by no available data, not a blocked native read."""

    def __init__(self):
        self.rows = [endpoint(0, "Built in"), endpoint(1, NAME), endpoint(2, NAME), endpoint(3, "Out", 0)]
        self.default = 0
        self.broken = False
        self.scan_allowed = threading.Event()
        self.frames = deque()
        self.opens = []
        self.closes = 0
        self.active = False
        self.close_gate = threading.Event()
        self.close_gate.set()
        self.decode_gate = threading.Event()
        self.decode_gate.set()
        self.decoding = threading.Event()

    def decode(self, *_):
        if not self.decode_gate.is_set():
            self.decoding.set()
            if not self.decode_gate.wait(10):
                errors.append(AssertionError("decoder gate timed out"))
        return "demo"

    def query_hostapis(self):
        return [dict(name="Windows WASAPI", default_input_device=self.default)]

    def query_devices(self, device=None, kind=None):
        if kind is None:
            stats["scans"] += 1
            if not self.scan_allowed.wait(6) or self.broken:
                raise OSError("synthetic failure")
            return self.rows
        index = self.default if device is None else device
        return next(row for row in self.rows if row["index"] == index)

    def RawInputStream(self, **options):
        stats["opens"] += 1
        if self.active:
            errors.append(AssertionError("second simultaneous microphone"))
        self.opens.append(options["device"])
        return self

    def __enter__(self):
        self.active = True
        return self

    def __exit__(self, *_):
        if not self.close_gate.wait(6):
            errors.append(AssertionError("test did not release simulated native driver"))
        self.active = False
        self.closes += 1

    @property
    def read_available(self):
        return audio.BLOCK if self.frames else 0

    def read(self, count):
        stats["reads"] += 1
        value = self.frames.popleft()
        if isinstance(value, tuple):
            return value
        if isinstance(value, bytes):
            return value, False
        return waveform(value, count), False

    def feed(self, sample, count):
        self.frames.extend([sample] * count)


def run(app, root, driver):
    w = Window()
    m = w.meetings
    p = m.mic
    combo = p.mic
    w.tabs.setCurrentIndex(w.desktop_index)
    p.attach()
    w.show()

    def pump():
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        if errors:
            raise errors[0]

    def wait(test, label):
        end = time.monotonic() + 8
        while True:
            pump()
            if test():
                return
            if time.monotonic() > end:
                raise AssertionError(f"Timeout {label}, job={w.job}, state={m.state.text()}")
            time.sleep(0.003)

    def refresh():
        count = stats["scans"]
        p.refresh.click()
        wait(lambda: p.scan is None and stats["scans"] == count + 1, "refresh")

    def layout(*widgets):
        pump()
        for widget in widgets:
            check(widget.isVisible() and widget.width() >= widget.minimumWidth(), "visible mic control")
            check(
                widget.visibleRegion().boundingRect().contains(widget.rect().adjusted(1, 1, -1, -1)),
                f"unclipped {widget.accessibleName() or widget.objectName()} at {w.width()}",
            )
            x = widget.mapTo(w, widget.rect().topLeft()).x()
            check(x >= 0 and x + widget.width() <= w.width(), f"control bounds {widget.accessibleName()}")
        for a, b in combinations(widgets, 2):
            check(not a.geometry().intersects(b.geometry()), "no control overlap")

    def off():
        check(not driver.active and driver.closes == len(driver.opens), "stream released")
        check(not m.controls and not w.job and not m.badge, "idle meeting")
        check(p.meter.value() == 0 and not p.peak and not p.hold and not p.quiet, "meter reset")
        check(not list(root.rglob("*.wav")) and not m.transcript.toPlainText(), "test does not record")

    w.tabs.setCurrentIndex(w.meeting_index)
    wait(lambda: stats["scans"] == 1, "tab enumeration")
    token = p.scan
    check(not any(x.isEnabled() for x in (combo, p.refresh, p.test, m.record)), "scan locks controls")
    p.refresh_list()
    p.test_input()
    check(p.scan is token and not w.job, "one scan at a time")
    driver.scan_allowed.set()
    wait(lambda: p.scan is None, "device list")
    check(combo.count() == 4 and p.selected.index == 0, "default first and output excluded")
    check(combo.itemText(2) != combo.itemText(3), "duplicate feeds distinguishable")
    driver.default = 1
    refresh()
    check(p.selected.index == 1 and p.preferred is None, "automatic follows the current Windows default")
    combo.setCurrentIndex(next(i for i in range(1, combo.count()) if combo.itemData(i).index == 0))
    driver.default = 2
    driver.rows[0]["index"] = 9
    refresh()
    check(p.selected.index == 9 and p.preferred == p.selected, "pinned selection follows unique renumbering")
    driver.default = 0
    driver.rows[0]["index"] = 0
    refresh()
    check(p.selected.index == 0 and p.preferred == p.selected, "pinned selection survives becoming default")
    combo.setCurrentIndex(3)
    selected = p.selected
    check(selected.index == 2 and NAME.strip() in combo.toolTip(), "RTL name available in full")
    check(all(x.accessibleName() for x in (combo, p.test, p.refresh, p.meter)), "accessible controls")
    for width, height in ((545, 430), (730, 520), (1016, 740)):
        w.resize(width, height)
        layout(combo, p.refresh, p.test, p.meter, p.reading)
    w.resize(545, 430)
    w.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    layout(combo, p.refresh, p.test, p.meter, p.reading)
    check(
        combo.currentData() == selected
        and combo.itemData(combo.currentIndex(), Qt.ItemDataRole.ToolTipRole) == selected.label,
        "RTL selection and tooltip",
    )
    w.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    driver.default = 1
    driver.rows.reverse()
    refresh()
    check(p.selected == selected and combo.currentText() == selected.label, "stable identity after reorder")
    p.scanned.emit(token, [], "stale")
    pump()
    check(p.selected == selected and p.available, "stale listing ignored")
    rows = driver.rows
    for broken in (True, False):
        driver.broken = broken
        driver.rows = []
        refresh()
        check(not p.available and not p.test.isEnabled() and not m.record.isEnabled(), "no input")
        check(
            m.state.isVisible()
            and m.state.text() == (microphones.UNAVAILABLE if broken else microphones.CHANGED),
            "unavailable feedback",
        )
    driver.rows = rows
    refresh()
    check(p.selected == selected, "restored preference")
    driver.rows = [r for r in rows if r["index"] != 2]
    refresh()
    check(not p.selected and not p.available and not m.record.isEnabled(), "no silent fallback")
    combo.setCurrentIndex(1)
    check(p.available and p.selected is not None and m.record.isEnabled(), "explicit replacement")
    combo.setCurrentIndex(0)
    check(not p.available and not p.test.isEnabled() and not m.record.isEnabled(), "placeholder stays inert")
    driver.rows = rows
    refresh()
    combo.setCurrentIndex(next(i for i in range(combo.count()) if combo.itemData(i) == selected))
    check(not driver.opens and stats["reads"] == 0, "listing never starts audio")
    off()

    p.test.click()
    wait(lambda: driver.active, "preview open")
    source = m.controls
    check(w.job == "mic_test" and p.test.isEnabled() and not m.record.isEnabled(), "preview exclusive")
    check(not combo.isEnabled() and not p.refresh.isEnabled(), "preview locks input")
    check(not m.start_from_voice(microphone=p.selected) and driver.opens == [2], "no dual sessions")
    layout(combo, p.test, p.meter, p.reading)
    driver.feed(0, 40)
    wait(lambda: p.quiet == 40, "quiet warning")
    check(p.reading.text() == "Quiet" and p.meter.value() == 0, "silent preview")
    driver.feed(32760, 1)
    wait(lambda: p.meter.value() == 60, "hot")
    check(p.hold and p.reading.text() == "Too loud" and not p.quiet, "peak hold")
    driver.feed(8192, 7)
    wait(lambda: p.meter.value() == 48 and p.hold == 0, "normal level")
    check("-12" in p.meter.accessibleDescription() and "-12" in p.reading.text(), "accessible dBFS")
    p.test.click()
    wait(lambda: not w.job, "preview cancel")
    off()
    for level, message in ((0, "No sound"), (8192, "Sound detected"), (32760, "Very loud")):
        p.test.click()
        wait(lambda: driver.active, "test start")
        w.events.put(("meeting", (source, "level", -1)))
        w.process_events()
        check(p.meter.value() == 0, "stale preview level ignored")
        driver.feed(level, 100)
        wait(lambda: not w.job, "ten second completion")
        check(m.state.isVisible() and message in m.state.text(), "test result")
        off()

    for frame, count, expected in (
        (b"\x00\x40" * audio.BLOCK, 100, "No sound"),
        (8192, 1, "brief"),
        (8192, 5, "brief"),
        (8192, 6, "Sound detected"),
        (b"\xff\x7f" + bytes(audio.BYTES - 2), 1, "Very loud"),
    ):
        p.test.click()
        wait(lambda: driver.active, "test start")
        driver.feed(frame, count)
        driver.feed(0, 100 - count)
        wait(lambda: not w.job, "preview signal classification")
        check(expected in m.state.text(), "reject DC and clicks, show clipping, require sustained audio")
        off()

    # The job can time out while the driver is still inside __exit__.
    # All visible level, status and accessibility cues must agree through recovery.
    def stalled_close(stop):
        opens = len(driver.opens)
        driver.close_gate.clear()
        try:
            with patch.object(microphones, "CLOSE_TIMEOUT", 0.1):
                stop()
                wait(lambda: not w.job, "stalled close returned to UI")
            check(driver.active and microphones.still_closing(), "driver still owns microphone")
            check("closing" in m.state.text().lower(), "driver stall status")
            for text in (p.reading.text(), p.meter.accessibleDescription(), p.meter.toolTip(), w.footer.text()):
                check("off" not in text.casefold(), "no premature release claim")
            check(not any(x.isEnabled() for x in (m.record, p.test, p.refresh, combo)), "input controls locked")
            p.test_input()
            check(not w.job and len(driver.opens) == opens, "no input while closing")
        finally:
            driver.close_gate.set()
        wait(lambda: not driver.active and p.available and m.record.isEnabled(), "automatic close recovery")
        check("closing" not in (m.state.text() + w.footer.text() + m.notice.text()).lower(), "status cleared")
        check(not microphones.still_closing() and p.test.isEnabled() and p.refresh.isEnabled(), "lease free")

    p.test.click()
    wait(lambda: driver.active, "test before delayed close")
    stalled_close(p.test.click)
    off()

    previews = len(driver.opens)
    dialogs = []

    def accept():
        dialog = app.activeModalWidget()
        if isinstance(dialog, Review):
            dialogs.append(dialog.details.toPlainText())
            dialog.approve.click()

    def record():
        QTimer.singleShot(0, accept)
        m.record.click()
        check(dialogs and selected.label in dialogs[-1], "selected name on approval")

    def change_while_reviewing():
        combo.setCurrentIndex(0)
        accept()

    index = combo.currentIndex()
    QTimer.singleShot(0, change_while_reviewing)
    m.record.click()
    check(not w.job and len(driver.opens) == previews and not m.saved, "approval cannot drift to another mic")
    combo.setCurrentIndex(index)
    off()

    # Even an unchanged selection is not consent to open while a rescan
    # has temporarily made that identity unverifiable.
    def unavailable_while_reviewing():
        p.scan = object()
        accept()

    QTimer.singleShot(0, unavailable_while_reviewing)
    m.record.click()
    check(p.selected == selected and not w.job and not m.saved, "unavailable at review blocks recording")
    p.scan = None
    m.sync()
    off()
    driver.rows = [endpoint(2, "Replacement")]
    record()
    wait(lambda: not w.job, "device swapped before recording")
    check(driver.opens == [2] * previews and not m.saved, "revalidated before open")
    off()
    driver.rows = rows
    record()
    wait(lambda: m.talking and driver.active, "recording")
    check(
        m.controls.microphone == selected and not p.test.isEnabled() and not combo.isEnabled(), "locked source"
    )
    check(m.badge.isVisible() and m.badge.level.isVisible(), "badge level visible")
    driver.frames.append((waveform(8192, audio.BLOCK), True))
    driver.feed(8192, 4)
    wait(lambda: m.duration == 0.5, "recording ticks")
    check(m.dropouts == 1 and m.warning.isVisible() and "gap" in m.badge.clock.text().lower(), "live audio gap")
    check(m.badge.level.value() == p.meter.value() == 48, "matching levels")
    m.badge.pause.click()
    wait(lambda: not driver.active and m.transcript.toPlainText(), "pause and drain")
    check(not m.badge.level.value() and not p.meter.value(), "pause clears both meters")
    driver.default = 0
    m.pause.click()
    wait(lambda: driver.active, "resume")
    driver.feed(16384, 5)
    wait(lambda: m.duration == 1, "resume ticks")
    check(
        p.meter.value() == m.badge.level.value() == 54 and driver.opens == [2] * (previews + 2),
        "same selected mic",
    )
    m.badge.close()
    wait(lambda: not w.job, "badge close")
    check(not driver.active and not m.badge and not p.meter.value(), "recording ended")
    check(m.partial and m.dropouts == 1 and m.warning.isVisible(), "overflow survives finalization")
    with wave.open(str(m.saved), "rb") as wav:
        check(
            wav.readframes(wav.getnframes()) == waveform(8192, 8000) + waveform(16384, 8000),
            "WAV only recording",
        )
    QTimer.singleShot(0, accept)
    m.new.click()
    record()
    wait(lambda: m.talking and driver.active, "second recording")
    driver.feed(8192, 5)
    wait(lambda: m.duration == 0.5, "samples before driver hang")
    stalled_close(m.record.click)
    check(m.saved and m.saved.is_file() and m.partial and m.interrupted, "stalled recorder retains partial WAV")
    check(m.warning.isVisible() and not m.badge, "interruption remains visible after release")
    QTimer.singleShot(0, accept)
    m.new.click()
    # Fail a read while the last speech segment is still awaiting recognition.
    # The alert must arrive before the decoder finishes, even if the user cancels it.
    driver.decode_gate.clear()
    try:
        record()
        wait(lambda: m.talking and driver.active, "recording before interrupted read")
        driver.feed(8192, 5)
        driver.frames.append(b"short")
        wait(lambda: driver.decoding.is_set() and not m.badge, "interrupted read while transcribing")
        check(w.job == "meeting_record" and not driver.active, "only the decoder is still active")
        check(m.partial and m.interrupted and m.warning.isVisible(), "early interruption warning")
        check(m.notice.text() == microphones.INTERRUPTED, "immediate microphone failure detail")
        check("Recording interrupted" in w.footer.text(), "immediate failure in footer")
        w.cancel_button.click()
        check(w.stop.is_set(), "cancel only the pending transcript")
    finally:
        driver.decode_gate.set()
    wait(lambda: not w.job, "finish partial recording")
    check(m.notice.text() == microphones.INTERRUPTED and m.interrupted, "cancel retains read failure")
    with wave.open(str(m.saved), "rb") as wav:
        check(wav.readframes(wav.getnframes()) == waveform(8192, 8000), "partial recording preserved")
    m.new.click()
    p.test.click()
    wait(lambda: driver.active, "preview before close")
    w.close()
    wait(lambda: not w.job and not w.isVisible(), "window shutdown")
    check(not driver.active and driver.closes == len(driver.opens) and not p.meter.value(), "shutdown cleanup")
    check(len(list(root.rglob("*.wav"))) == 3, "three authorized recordings only")
    w.deleteLater()
    pump()


def guard(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        errors.append(AssertionError("unexpected network"))
        raise errors[-1]


def main():
    sys.addaudithook(guard)
    driver = Driver()
    sys.modules["sounddevice"] = driver
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        os.environ.update(QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=tmp)
        stack.enter_context(patch("sys.excepthook", lambda t, e, tb: errors.append(e)))
        stack.enter_context(patch("threading.excepthook", lambda e: errors.append(e.exc_value)))
        stack.enter_context(patch("offline.settings.load", return_value=Settings()))
        stack.enter_context(patch("offline.settings.bearer", return_value=""))
        stack.enter_context(patch("offline.windows.visible_apps", return_value=[]))
        stack.enter_context(patch("offline.meetings.read_terms", return_value=()))
        capture = audio.capture
        stack.enter_context(patch.object(audio, "capture", lambda *a: capture(*a, decode=driver.decode)))
        app = application()
        if app.platformName() != "offscreen":
            raise RuntimeError("Offscreen test required")
        app.setQuitOnLastWindowClosed(False)
        run(app, Path(tmp), driver)


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        stats["failures"] += 1
        raise
    finally:
        print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)
    sys.exit(int(bool(stats["failures"])))
