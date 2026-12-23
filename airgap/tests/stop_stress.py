"""Seeded stop races. Synthetic frames, decoder results and OS adapters under offscreen Qt only."""

import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from ctypes import addressof, wintypes
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QPushButton

from offline import RUNTIME, UserError
from offline.listener import Frame, Heard, Segmenter, choose, replay_pool
from offline.policy import COUNTS
from offline.timings import Timeline
from offline.ui import Window, application
from offline.voice_commands import Box, Command

SEED = 0x570F2026
DECODES = 4096
SCREENS = (("Primary", 0, 0, 1200, 820, 1.0),)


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
        time.sleep(0.001)
    pump()


class DesktopStub:
    """Plans record only the target, display and command. No Windows calls."""

    def __init__(self):
        self.focus = (11, 22, (360, 240))
        self.pressed = set()
        self.dispatches = []
        self.block_plan = threading.Event()
        self.started = threading.Event()
        self.planned = threading.Event()
        self.errors = []
        self.keys = set()

    def lock(self):
        return 1

    def close(self, handle):
        assert handle == 1

    def register(self, ref, code, mod, vk):
        expected = {701: (0x4003, 121), 702: (0x4000, 119)}
        if code in self.keys or expected.get(code) != (mod, vk):
            self.errors.append("Wrong or duplicate emergency/hold hotkey")
        self.keys.add(code)
        return True

    def unregister(self, ref, code):
        self.keys.remove(code)

    def held(self, vk):
        return vk in self.pressed

    def stamp(self):
        return self.focus

    def screen_rect(self, screen):
        r = screen.geometry()
        d = screen.devicePixelRatio()
        return Box(r.x(), r.y(), round(r.width() * d), round(r.height() * d))

    def plan(self, command, origin, point=None, chosen=None):
        if command.kind == "type" and not self.block_plan.wait(8):
            self.errors.append("field check timed out")
        self.planned.set()
        return SimpleNamespace(command=command, origin=origin, point=point, display="Generated")

    def execute(self, plan, cancel, accept):
        self.dispatches.append(plan.command.kind)
        self.started.set()
        if not cancel.wait(8):
            self.errors.append("dispatch was not cancelled")
        raise UserError("Stopped")


class Transcript:
    """Stream shape only. No access to a model, recording or microphone."""

    length = 10**6

    def __init__(self, lang, text):
        self.lang, self.text = lang, text

    def stream(self):
        return SimpleNamespace(
            model=self, busy=0, ids=[], pcm=[], advance=lambda x: None, finish=lambda pad: self.text
        )


def decode_stop(rng, pools, mode, word, generation=0, post=lambda row: None):
    """Decode one turn with two conflicting synthetic hypotheses and the real endpointer."""
    en, he = ("Nova", "נובה") if word == "nova" else ("Computer", "מחשב")
    if rng.getrandbits(1):
        first = rng.choice(["", en + " ", "Hey " + en + ", "]) + rng.choice(
            ["STOP", "stop now", "stop listening"]
        )
        second = rng.choice(["", "בטל", he + " כתוב עצור", he + " אשר שלוש"])
    else:
        first = rng.choice(["", "cancel", en + " type stop", en + " scroll down"])
        second = rng.choice(["", he + " ", "היי " + he + ", "]) + rng.choice(
            ["עצור", "הפסק", "תעצור", "הפסק להקשיב"]
        )
    models = [
        Transcript("en", first + rng.choice(["", ".", "!"])),
        Transcript("he", second + rng.choice(["", "?", "!"])),
    ]
    drafts = bool(rng.getrandbits(1))
    pool, ahead = pools
    segment = Segmenter(
        models,
        16000,
        pool,
        post,
        mode=mode,
        word=word,
        drafts=drafts,
        lookahead=ahead if rng.getrandbits(1) else None,
    )
    start = time.perf_counter() - rng.choice([1, 4])
    voiced = rng.randint(5, 10)
    for i in range(voiced + 22):
        end = start + (i + 1) * 0.02
        pcm = b"\x00\x20" * 320 if i < voiced else bytes(640)
        out = segment.feed(Frame(pcm, end, end, mode == "hands" or i < voiced, generation))
        if out:
            return out
    raise AssertionError((first, second, word, mode, drafts))


class StopRaces(unittest.TestCase):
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
        self.pools = self.enterContext(replay_pool())
        self.page(self.w.desktop_index)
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

    def test_decoded_stops_win_over_alternatives(self):
        rng = random.Random(SEED)
        for i in range(DECODES):
            mode = rng.choice(("hands", "ptt"))
            word = rng.choice(("nova", "computer"))
            out = decode_stop(rng, self.pools, mode, word)
            self.assertTrue(out.command and out.command.kind == "stop", (SEED, i, mode, word, out.text))
            out.meter.finish("stopped")

    def test_stop_during_final_target_query(self):
        # Each callback represents the precise point where another thread sets the
        # cancellation event during a Win32 lookup. No operating system input.
        cases = (
            (Command("type", "A"), "password", 2),
            (Command("scroll", "down"), "window_at", 1),
            (Command("click"), "window_at", 2),
            (Command("click"), "metrics", 1),
            (Command("key", "find"), "title", 1),
            (Command("window", "1"), "is_minimized", 1),
            (Command("window", "1"), "identify", 2),
            (Command("chrome"), "program", 1),
        )
        for command, method, index in cases:
            with self.subTest(command=command, method=method, index=index):
                self.interrupted_dispatch(command, method, index)

    def interrupted_dispatch(self, command, method, index):
        from offline import voice_win

        stop = threading.Event()
        target = SimpleNamespace(hwnd=11)
        point = self.fake.focus[2] if command.kind in ("scroll", "click") else None
        plan = SimpleNamespace(
            command=command,
            target=target,
            field="field",
            display="Generated",
            point=point,
            origin=self.fake.focus,
        )
        calls = []
        after_stop = []

        def query(name, result):
            def lookup(*args, **kwargs):
                calls.append(name)
                if name == method and calls.count(method) == index:
                    stop.set()
                return result

            return lookup

        def effect(name):
            def record(*args, **kwargs):
                if stop.is_set():
                    after_stop.append(name)
                return True

            return record

        queries = dict(
            visible=True,
            held=False,
            stamp=plan.origin,
            identify=target,
            title=plan.display,
            password=False,
            field_id=plan.field,
            window_at=target.hwnd,
            metrics=0,
            check_context=None,
            is_minimized=method == "is_minimized",
            front=target.hwnd,
        )
        effects = ("send", "move_mouse", "chord", "character", "batch", "restore", "activate")
        adapters = {name: query(name, result) for name, result in queries.items()}
        adapters.update({name: effect(name) for name in effects})
        with (
            patch.multiple(voice_win, **adapters),
            patch("offline.launch.program", query("program", Path("generated.exe"))),
        ):
            try:
                voice_win.execute(plan, stop, effect("accepted"))
            except UserError:
                pass
        self.assertTrue(stop.is_set(), calls)
        self.assertFalse(after_stop, (calls, after_stop))

    def heard(self, text):
        d = self.d
        cmd, awake, chosen = choose([text], d.mode == "hands", word=d.wake.currentData())
        self.assertIsNotNone(cmd, text)
        meter = Timeline(d.mode, "route", self.w.bench.feed)
        return Heard(cmd, self.fake.focus, meter, awake, d.active.setting[1], text=chosen)

    def stage(self, phase, typed):
        d = self.d
        if phase == "grid":
            d.receive(d.active, "heard", self.heard("Nova show grid"))
            self.assertIsNotNone(d.grid)
        if phase == "scroll":
            d.receive(d.active, "heard", self.heard("Nova scroll down"))
            wait(self.fake.started.is_set)
        if phase in ("field", "proposal", "approval", "typing"):
            if phase != "field":
                self.fake.block_plan.set()
            proposal = self.heard(typed)
            self.assertEqual(proposal.command.kind, "type")
            d.receive(d.active, "heard", proposal)
            if phase == "field":
                self.assertIs(d.checking, proposal)
                return
            wait(lambda: not proposal.meter.active)
            self.assertIsNotNone(d.pending)
            if phase in ("approval", "typing"):
                confirm = self.heard("Nova confirm " + d.pending.digit)
                if phase == "approval":
                    return confirm
                d.receive(d.active, "heard", confirm)
                wait(self.fake.started.is_set)
        return None

    def stop(self, source, session, rng):
        d, w = self.d, self.w
        if source == "hotkey":
            # Pass a local MSG directly. Never post to Windows or send physical keys.
            msg = wintypes.MSG()
            msg.message, msg.wParam = 0x312, 701
            self.assertTrue(d.bar.nativeEvent(b"windows_generic_MSG", addressof(msg))[0])
        elif source == "chord":
            self.fake.pressed.update((17, 18, 121))
            try:
                if rng.getrandbits(1):
                    d.watch()
                else:
                    wait(session.stop.is_set)
            finally:
                self.fake.pressed.clear()
        elif source == "button":
            d.bar.findChild(QPushButton, "stop").click()
        elif source == "panel":
            if not w.isVisible():
                d.panel()
            self.assertTrue(w.cancel_button.isEnabled())
            w.cancel_button.click()
        elif source == "close":
            w.close()
        elif source == "voice":
            heard = decode_stop(rng, self.pools, d.mode, "nova", session.setting[1], w.bench.feed)
            self.assertEqual(heard.command.kind, "stop")
            d.report("heard", heard)
            # Invalidate already-decoded audio before the queued Qt signal is delivered.
            if rng.getrandbits(1):
                d.invalidate_audio()
            elif d.ready and not d.executing:
                d.switch("hands" if d.mode == "ptt" else "ptt")
            wait(session.stop.is_set)
            self.assertEqual(heard.meter.outcome, "stopped")
        else:
            self.fail(source)

    def test_stop_races(self):
        rng = random.Random(SEED)
        sources = ("hotkey", "chord", "button", "panel", "close", "voice")
        phases = ("warmup", "ready", "grid", "field", "proposal", "approval", "typing", "scroll")
        cases = list(product(sources, phases, ("hands", "ptt"), ("Nova type stop", "נובה כתוב עצור")))
        rng.shuffle(cases)
        d, w = self.d, self.w
        previous = None
        for index, (source, phase, mode, typed) in enumerate(cases):
            with self.subTest(seed=SEED, index=index, source=source, phase=phase, mode=mode, typed=typed):
                self.fake = DesktopStub()
                w.show()
                d.switch(mode)
                d.wake.setCurrentIndex(d.wake.findData("nova"))
                release = threading.Event()

                def listener(session, lang, notify, post, win, phase=phase, release=release):
                    if phase != "warmup":
                        notify("ready", 1.0)
                    session.stop.wait(12)
                    release.wait(12)

                try:
                    d.start(self.fake, listener)
                    session = d.active
                    self.assertIsNotNone(session)
                    self.assertIn(701, self.fake.keys)
                    if phase != "warmup":
                        wait(lambda: d.ready)
                    if previous:
                        d.arrived.emit(previous, "heard", self.heard("stop"))
                        d.arrived.emit(previous, "closed", "")
                        pump()
                    confirm = self.stage(phase, typed)
                    self.assertFalse(session.stop.is_set())
                    expected = {"typing": ["type"], "scroll": ["scroll"]}.get(phase, [])
                    self.assertEqual(self.fake.dispatches, expected)
                    for _ in range(rng.randrange(5)):
                        d.report("warning", "Generated")
                    self.stop(source, session, rng)
                    self.assertTrue(session.stop.is_set())
                    self.assertFalse(d.ready)
                    # A second emergency stop must still cancel a pending handoff
                    # while the blocked listener drains. No other key may appear.
                    self.assertEqual(self.fake.keys, {701, 702} if d.mode == "ptt" else {701})
                    self.assertIsNone(d.pending)
                    self.assertIsNone(d.checking)
                    self.assertFalse(d.bar.isVisible())
                    self.assertFalse(d.overlay.isVisible())
                    if d.action_cancel:
                        self.assertTrue(d.action_cancel.is_set())
                    # Simulate already-queued callbacks arriving after stop during teardown.
                    d.arrived.emit(session, "ready", 1.0)
                    d.arrived.emit(session, "heard", confirm or self.heard("Nova scroll down"))
                    d.arrived.emit(session, "heard", self.heard("עצור"))
                    pump()
                    self.assertFalse(d.ready)
                    self.assertFalse(d.bar.isVisible())
                finally:
                    self.fake.block_plan.set()
                    release.set()
                    if d.active and not d.active.stop.is_set():
                        d.stop()
                    wait(lambda: not d.active)
                if phase == "field":
                    wait(self.fake.planned.is_set)
                self.assertEqual(self.fake.dispatches, expected)
                self.assertFalse(self.fake.keys)
                self.assertFalse(self.fake.errors)
                self.assertFalse(self.errors)
                self.assertIsNone(w.job)
                self.assertIsNone(d.lock)
                self.assertIsNone(d.bar)
                self.assertIsNone(d.overlay)
                self.assertIsNone(d.executing)
                self.assertFalse(d.monitor.isActive())
                self.assertFalse(w.pending_close)
                self.assertEqual(w.isVisible(), source != "close")
                previous = session


if __name__ == "__main__":
    unittest.main(verbosity=2, failfast=True)
