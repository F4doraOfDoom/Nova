"""Offline speech-reply checks. No audio hardware, real desktop input, or network."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import wave
from contextlib import nullcontext
from functools import cache
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()
os.environ["QT_QPA_PLATFORM"] = "offscreen"
# Never load PortAudio. Each test supplies a specific in-memory device.
sys.modules["sounddevice"] = None

import numpy as np
from PySide6.QtCore import QCoreApplication, QEvent

from offline import RUNTIME, UserError, listener, microphones, replies, settings
from offline.desktop_voice import CHALLENGE, Session
from offline.listener import Heard
from offline.policy import COUNTS, Settings
from offline.spoken_text import PROMPTS, phrase
from offline.timings import Timeline
from offline.ui import Window, application
from offline.voice_commands import Box, Command, parse

SECRET = "generated-private-token"
DRAFT = "Private draft שלום " + SECRET
LANGS = ("en", "he")
# Independent examples of expected request and completion recordings.
REQUESTS = {
    "click": ("click", "clicked"),
    "right": ("right", "clicked"),
    "double": ("double", "clicked"),
    "move": ("move", "moved"),
    "label": ("label", "clicked"),
    "locate": ("locate", "moved"),
    "app": ("switch", "switched"),
    "window": ("switch", "switched"),
    "bind": ("bind", "saved"),
    "type": ("type", "typed"),
    "chrome": ("chrome", "launched"),
    "link": ("website", "launched"),
    "site": ("website", "launched"),
    "record": ("record", "action"),
    "key": ("shortcut", "key"),
    "cancel": ("request", "cancel"),
    "grid": ("request", "grid"),
    "unrecognized": ("request", "action"),
}
SHORTCUTS = {
    "new tab": "new_tab",
    "close tab": "close_tab",
    "enter": "enter",
    "save": "save",
    "paste": "paste",
    "copy": "copy",
}


def setUpModule():
    global app
    COUNTS.install()
    app = application()
    if app.platformName() != "offscreen":
        raise RuntimeError("Offscreen tests only")
    app.setQuitOnLastWindowClosed(False)


def pump():
    app.processEvents()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def wait(predicate):
    end = time.monotonic() + 6
    while not predicate():
        pump()
        if time.monotonic() > end:
            raise AssertionError("Synthetic voice job did not finish")
        time.sleep(0.003)
    pump()


class Device:
    """Collect precisely the bytes written, including channel order and pauses."""

    def __init__(self, rate=22050, channels=1, *, pause=False, error=False, cancel=None):
        self.rate, self.channels = rate, channels
        self.started, self.resume = threading.Event(), threading.Event()
        if not pause:
            self.resume.set()
        self.error, self.cancel = error, cancel
        self.options = None
        self.blocks = []
        self.closed = self.aborted = False

    def query_devices(self, *, kind):
        assert kind == "output"
        return dict(default_samplerate=self.rate, max_output_channels=self.channels)

    def RawOutputStream(self, **options):
        assert self.options is None
        self.options = options
        return self

    class CallbackStop(Exception):
        pass

    class CallbackAbort(Exception):
        pass

    def start(self):
        frames = self.options["blocksize"]
        while True:
            data = bytearray([255]) * (2 * frames * self.options["channels"])
            try:
                self.options["callback"](data, frames, None, False)
            except self.CallbackAbort:
                assert not any(data)
                self.aborted = True
                break
            except self.CallbackStop:
                self.write(data)
                break
            self.write(data)
        self.options["finished_callback"]()

    def write(self, data):
        assert not self.closed and not self.aborted
        self.blocks.append(bytes(data))
        self.started.set()
        if not self.resume.wait(8):
            raise AssertionError("Synthetic speaker stayed blocked")
        if self.error:
            raise RuntimeError(SECRET)
        if self.cancel and len(self.blocks) == self.cancel[0]:
            self.cancel[1].set()

    def abort(self):
        self.aborted = True

    def close(self, *, ignore_errors=True):
        assert not ignore_errors
        self.closed = True

    def padded(self, data):
        size = self.options["channels"] * 2 * (self.rate // 50)
        return data + bytes(-len(data) % size)

    @property
    def data(self):
        return b"".join(self.blocks)


class Offline(unittest.TestCase):
    def setUp(self):
        profile = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=profile))
        before = COUNTS.lookups, COUNTS.external_attempts
        self.addCleanup(lambda: self.assertEqual(before, (COUNTS.lookups, COUNTS.external_attempts)))


class Recordings(Offline):
    def test_fixed_vocabulary_even_for_private_untrusted_input(self):
        for kind, (request, done) in REQUESTS.items():
            for value in (
                DRAFT,
                "https://private.invalid/" + SECRET,
                "..\\Voices\\Custom",
                "code3",
                "{name} %s",
            ):
                with self.subTest(kind=kind, value=value):
                    cmd = Command(kind, value)
                    self.assertEqual(phrase(cmd, before=True), request)
                    self.assertEqual(phrase(cmd, before=False), done)
                    self.assertIn(request, PROMPTS)
                    self.assertIn(done, PROMPTS)
        for value, key in SHORTCUTS.items():
            with self.subTest(key=key):
                cmd = Command("key", value)
                self.assertEqual(phrase(cmd, before=True), key)
                self.assertEqual(phrase(cmd, before=False), "tab" if "tab" in value else "key")
        for direction in ("up", "down"):
            self.assertEqual(phrase(Command("scroll", direction), before=False), "scroll_" + direction)
        for key, (english, hebrew) in PROMPTS.items():
            with self.subTest(key=key):
                self.assertRegex(english, "[a-zA-Z]")
                self.assertNotRegex(english, "[א-ת]")
                self.assertRegex(hebrew, "[א-ת]")
                for text, wake, enabled in product((english, hebrew), ("nova", "computer"), (True, False)):
                    # Even if an echo leaks past capture, the reply must not approve itself.
                    self.assertNotEqual(getattr(parse(text, enabled, wake), "kind", None), "confirm")

    def test_complete_bundled_audio_and_default_device_formats(self):
        for lang in LANGS:
            folder = RUNTIME / "replies" / lang
            self.assertEqual({p.stem for p in folder.glob("*.wav")}, set(PROMPTS))
            for key in PROMPTS:
                with wave.open(str(folder / (key + ".wav")), "rb") as source:
                    native = source.getframerate()
                    pcm = source.readframes(source.getnframes())
                self.assertEqual(replies.clip(key, lang), (pcm, native))
                samples = np.frombuffer(pcm, "<i2")
                self.assertGreater(np.ptp(samples.astype(np.int32)), 100)
                for rate, available in ((native, 1), (8000, 2), (44100, 1), (48000, 8)):
                    with self.subTest(key=key, lang=lang, rate=rate, available=available):
                        device = Device(rate, available)
                        replies.play((key,), lang, False, threading.Event(), device=device)
                        self.assertTrue(device.closed and not device.aborted)
                        channels = min(available, 2)
                        self.assertEqual(device.options["channels"], channels)
                        self.assertEqual(device.options["samplerate"], rate)
                        self.assertEqual(device.options["dtype"], "int16")
                        size = 2 * channels * (rate // 50)
                        self.assertTrue(all(len(b) == size for b in device.blocks[:-1]))
                        self.assertTrue(0 < len(device.blocks[-1]) <= size)
                        length = len(samples) * rate // native * channels * 2
                        self.assertEqual(device.data, device.padded(device.data[:length]))
                        output = np.frombuffer(device.data[:length], "<i2").reshape(-1, channels)
                        self.assertEqual(len(output), len(samples) * rate // native)
                        if channels == 2:
                            self.assertTrue(np.array_equal(output[:, 0], output[:, 1]))
                        if rate == native:
                            self.assertEqual(device.data, device.padded(pcm))
                        else:
                            # Compare uniformly distributed samples to an independent interpolation.
                            indices = np.linspace(0, len(output) - 1, 101, dtype=int)
                            expected = np.interp(indices * native / rate, np.arange(len(samples)), samples)
                            self.assertTrue(np.all(np.abs(output[indices, 0] - expected) <= 1.01))

    def test_each_permission_and_code_in_both_languages(self):
        requests = {pair[0] for pair in REQUESTS.values()} | set(SHORTCUTS.values())
        # All files are checked from disk above. Reuse their PCM while checking
        # hundreds of two-part streams so this matrix stays fast under Wine.
        get = cache(replies.clip)
        self.enterContext(patch.object(replies, "clip", get))
        for lang, key, digit, channels in product(LANGS, sorted(requests), CHALLENGE, (1, 2)):
            with self.subTest(lang=lang, key=key, digit=digit, channels=channels):
                code = "code" + digit
                first, rate = get(key, lang, False)
                second, other = get(code, lang, False)
                self.assertEqual(rate, other)
                expected = first + bytes((rate // 50) * 8) + second
                if channels == 2:
                    expected = np.frombuffer(expected, "<i2").repeat(2).tobytes()
                device = Device(rate, channels)
                replies.play((key, code), lang, False, threading.Event(), device=device)
                self.assertEqual(device.data, device.padded(expected))

    def test_invalid_devices_stop_and_partial_write(self):
        for rate, channels in ((7999, 1), (192001, 2), (16000, 0)):
            with self.subTest(rate=rate, channels=channels):
                device = Device(rate, channels)
                with self.assertRaises(UserError):
                    replies.play(("preview",), "en", False, threading.Event(), device=device)
                self.assertIsNone(device.options)
        for lang, channels in product(LANGS, (1, 2)):
            keys = ("type", "code7")
            pcm, rate = replies.clip("type", lang)
            total = len(pcm) // (2 * (rate // 50))
            for at in (0, 1, total // 2, total + 2, total + 7):
                with self.subTest(lang=lang, channels=channels, at=at):
                    stop = threading.Event()
                    if at == 0:
                        stop.set()
                    device = Device(rate, channels, cancel=(at, stop))
                    replies.play(keys, lang, False, stop, device=device)
                    self.assertEqual(len(device.blocks), at)
                    self.assertEqual(device.aborted, bool(at))
                    self.assertEqual(device.closed, bool(at))

    def test_custom_voice_is_local_bounded_and_uses_bundled_fallback(self):
        root = settings.file_name().parent / "Voices" / "Custom"
        self.assertEqual(replies.custom_folder(), root)
        for key, lang in (("../preview", "en"), ("preview", "../he"), ("request.wav", "he"), (SECRET, "he")):
            with self.subTest(key=key, lang=lang), self.assertRaises(UserError):
                replies.clip(key, lang, True)
        for lang in LANGS:
            with self.assertRaises(UserError):
                replies.clip("preview", lang, True)
            self.assertEqual(replies.clip("click", lang, True), replies.clip("click", lang))
            path = root / lang / "preview.wav"
            path.parent.mkdir(parents=True)
            for rate, channels, width, frames, valid in (
                (8000, 1, 2, 800, True),
                (48000, 1, 2, 4800, True),
                (16000, 1, 2, 96000, True),
                (7999, 1, 2, 1600, False),
                (48001, 1, 2, 9600, False),
                (8000, 1, 2, 799, False),
                (16000, 1, 2, 96001, False),
                (48000, 1, 2, 270000, False),
                (16000, 2, 2, 3200, False),
                (16000, 1, 1, 3200, False),
                (16000, 1, 3, 3200, False),
            ):
                with self.subTest(lang=lang, rate=rate, channels=channels, width=width, frames=frames):
                    if width == 2:
                        wave_data = np.sin(2 * np.pi * 440 * np.arange(frames * channels) / rate)
                        pcm = (wave_data * 5000).astype("<i2").tobytes()
                    else:
                        pcm = bytes([17]) * (width * channels * frames)
                    with wave.open(str(path), "wb") as out:
                        out.setparams((channels, width, rate, 0, "NONE", ""))
                        out.writeframes(pcm)
                    if valid:
                        device = Device(rate)
                        replies.play(("preview",), lang, True, threading.Event(), device=device)
                        self.assertEqual(device.data, device.padded(pcm))
                        path.write_bytes(path.read_bytes()[:-3])
                    with self.assertRaises(UserError):
                        replies.clip("preview", lang, True)
            # Emulate redirected directories without creating real links or shares.
            for redirected in (root.parent, root, path.parent, path):
                with (
                    self.subTest(redirected=str(redirected)),
                    patch.object(type(path), "is_symlink", lambda item, mark=redirected: item == mark),
                    self.assertRaisesRegex(UserError, "regular local"),
                ):
                    replies.clip("preview", lang, True)
            path.write_bytes(b"bad wav")
            with self.assertRaises(UserError):
                replies.clip("preview", lang, True)

    def test_inaudible_custom_permission_falls_back_without_accepting_bad_preview(self):
        rate = 16000
        sine = np.sin(2 * np.pi * 400 * np.arange(rate // 4) / rate)
        clips = {
            "silence": np.zeros_like(sine),
            "near-silence": sine * 15,
            "DC": np.full_like(sine, 9000),
            "biased speech": sine * 5000 + 8000,
            "tick": np.array([28000] + [0] * (len(sine) - 1)),
        }
        for lang in LANGS:
            folder = replies.custom_folder() / lang
            folder.mkdir(parents=True)
            phrase, native = replies.clip("click", lang)
            code, _ = replies.clip("code3", lang)
            expected = phrase + bytes((native // 50) * 8) + code
            for kind, values in clips.items():
                with self.subTest(lang=lang, kind=kind):
                    for key in ("preview", "click", "code3"):
                        with wave.open(str(folder / (key + ".wav")), "wb") as out:
                            out.setparams((1, 2, rate, 0, "NONE", ""))
                            out.writeframes(values.astype("<i2").tobytes())
                    with self.assertRaises(UserError):
                        replies.play(("preview",), lang, True, threading.Event(), device=Device(rate))
                    device = Device(native)
                    replies.play(("click", "code3"), lang, True, threading.Event(), device=device)
                    self.assertEqual(device.data, device.padded(expected))

    def test_speaker_stalls_and_unplug_abort_without_replay(self):
        class Lost(Device):
            def start(self):
                block = bytearray(self.options["blocksize"] * 2)
                self.options["callback"](block, self.options["blocksize"], None, False)
                self.write(block)
                # Disconnected output never requests another block or signals completion.

        device = Lost()
        before = time.monotonic()
        with (
            patch.object(replies, "STALL_TIMEOUT", 0.06),
            self.assertRaisesRegex(UserError, "stopped responding"),
        ):
            replies.play(("click", "code3"), "en", False, threading.Event(), device=device)
        self.assertTrue(device.aborted and device.closed)
        self.assertLess(time.monotonic() - before, 1.5)
        self.assertEqual(len(device.blocks), 1)
        stale = bytearray([255]) * 128
        with self.assertRaises(device.CallbackAbort):
            device.options["callback"](stale, 64, None, False)
        self.assertFalse(any(stale))

        class Unplugged(Device):
            def start(self):
                data = bytearray([255]) * 128
                try:
                    self.options["callback"](data, 64, None, True)
                except self.CallbackAbort:
                    self.aborted = True
                    self.options["finished_callback"]()
                assert not any(data)

        device = Unplugged()
        with self.assertRaisesRegex(UserError, "stopped responding"):
            replies.play(("preview",), "en", False, threading.Event(), device=device)
        self.assertTrue(device.closed and device.aborted)
        self.assertFalse(device.blocks)

    def test_failed_close_quarantines_all_fresh_capture(self):
        with patch.object(microphones, "_output_guards", ()):
            device = Device()
            device.close = lambda **_: (_ for _ in ()).throw(OSError(SECRET))
            with self.assertRaisesRegex(UserError, "Speaker did not close"):
                replies.play(("preview",), "en", False, threading.Event(), device=device)
            self.assertTrue(microphones.still_closing())
            for lease in (microphones.audio_session, microphones.meeting_session):
                with self.assertRaises(UserError):
                    lease(lambda: self.fail("fresh input opened"))()


class Capture(Offline):
    def test_delayed_device_audio_must_be_wholly_after_rearm(self):
        # This drives the real PortAudio callback and queue. Replace only the
        # device, key polling, speech decoder and clock. No waveform is played.
        for mode, rate, lag in product(("hands", "ptt"), (8000, 16000, 44100, 48000), (0, 0.025, 0.42, 1.5)):
            with self.subTest(mode=mode, rate=rate, lag=lag):
                self.capture(mode, rate, lag)

    def capture(self, mode, rate, lag):
        now = 50.0
        clock = SimpleNamespace(perf_counter=lambda: now)
        device = SimpleNamespace(
            query_devices=lambda **kwargs: dict(default_samplerate=rate, max_input_channels=1)
        )

        def stream(*, callback, **kwargs):
            device.read = callback
            # A lost good frame must fail promptly rather than hang.
            stream = nullcontext()
            stream.active = False
            return stream

        device.RawInputStream = stream
        gate = listener.PressWindow()
        gate.watch = lambda *args: nullcontext()
        segment = SimpleNamespace(held=False, decoder=None)
        reached = []

        def feed(block):
            reached.append((block.generation, block.pcm[:1]))
            if block.pcm.startswith(b"G"):
                session.stop.set()

        segment.feed = feed

        def send(tag, end, *, delay=0):
            nonlocal now
            now = end + delay
            stamp = SimpleNamespace(currentTime=10, inputBufferAdcTime=10 - 0.02 - delay)
            device.read(tag * (2 * (rate // 50)), rate // 50, stamp, False)

        def notify(kind, value):
            nonlocal now
            self.assertEqual(kind, "ready")
            gate.sample(0, True, now)
            send(b"Q", 50.05)  # valid when queued, then the generation changes
            # Release before the next F8 hold. Adjacent presses drop a boundary block.
            gate.sample(0, False, now)
            send(b"R", 50.08)
            session.listen_after = float("inf")
            session.setting = (mode, 1)
            gate.sample(1, True, now)
            send(b"E", 50.3)  # loudspeaker echo
            now = 50.5
            session.setting = (mode, 2)
            gate.sample(2, True, now)
            opened = session.listen_after = now + replies.ECHO_GUARD
            gate.sample(2, False, opened)
            gate.sample(2, True, opened + 0.015)
            send(b"A", opened - 0.01, delay=lag)  # delayed capture before rearming
            send(b"B", opened + 0.01, delay=lag)  # block spans the guard edge
            send(b"G", opened + 0.04, delay=lag)  # all samples now eligible

        with (
            patch("offline.desktop_voice.time", clock),
            patch.object(listener, "time", clock),
            patch.object(listener, "models", return_value=[]),
            patch.object(listener, "Segmenter", return_value=segment),
            patch.object(listener, "PressWindow", return_value=gate),
        ):
            session = Session((mode, 0))
            listener.listen(session, "en", notify, None, SimpleNamespace(stamp=lambda: ()), device=device)
            self.assertEqual(reached, [(2, b"G")])


class Target:
    def __init__(self):
        self.keys = set()
        self.sent = []
        self.locked = False
        self.fail = False

    def lock(self):
        self.locked = True
        return 1

    def close(self, handle):
        self.locked = False

    def register(self, ref, number, mod, vk):
        self.keys.add(number)
        return True

    def unregister(self, ref, number):
        self.keys.remove(number)

    def held(self, vk):
        return False

    def screen_rect(self, screen):
        g = screen.geometry()
        return Box(g.x(), g.y(), g.width(), g.height())

    def stamp(self):
        return (11, 12, (100, 100))

    def plan(self, cmd, origin, point=None, chosen=None):
        return SimpleNamespace(command=cmd, origin=origin, point=point, display="Private title " + SECRET)

    def execute(self, plan, cancel, accept):
        if self.fail:
            raise RuntimeError(SECRET)
        assert not cancel.is_set()
        self.sent.append(plan.command)
        accept()


class Controller(Offline):
    def setUp(self):
        super().setUp()
        self.errors = []
        self.enterContext(patch.object(sys, "excepthook", lambda t, e, tb: self.errors.append((t, e))))
        self.models = self.enterContext(patch.object(listener, "models", return_value=[]))
        self.forbidden = [
            self.enterContext(patch(name, side_effect=AssertionError))
            for name in ("offline.voice.record", "offline.voice_win.send", "offline.desktop_voice.Assistant")
        ]
        self.target = Target()
        self.w = Window()
        self.d = self.w.desktop
        self.r = self.d.replies
        self.enterContext(patch.object(self.w.meetings, "confirm_clear", return_value=True))
        self.w.show()
        self.w.auth.setText(SECRET)
        self.d.typed.setText("type " + DRAFT)
        self.w.meetings.transcript.setPlainText("Private notes " + SECRET)
        self.device = Device()
        self.enterContext(patch.dict(sys.modules, sounddevice=self.device))
        self.addCleanup(self.close)
        pump()

    def close(self):
        self.device.resume.set()
        if self.d.active:
            self.d.stop()
        if self.r.previewing:
            self.r.cancel()
        wait(lambda: self.w.job is None)
        self.w.close()
        self.w.deleteLater()
        pump()
        self.assertFalse(self.errors)
        self.assertFalse(self.target.keys or self.target.locked)
        for call in self.forbidden:
            call.assert_not_called()

    def start(self, mode="permissions", *, ptt=False):
        self.set_option(self.r.mode, mode)
        self.set_option(self.r.voice, "auto")
        if ptt:
            self.d.switch("ptt")
        # Exercise the real listener start/stop, but no physical audio device.
        # Synthetic command events below replace the decoder.
        device = self.device
        query = device.query_devices

        def query_devices(index=None, *, kind):
            if kind == "output":
                return query(kind=kind)
            if index == 7:
                return dict(default_samplerate=16000, max_input_channels=1, name="Room", hostapi=0)
            self.assertIsNone(index)
            return dict(default_samplerate=16000, max_input_channels=1)

        device.query_devices = query_devices

        def stream(*, callback, **kwargs):
            class Silent(nullcontext):
                @property
                def active(self):
                    # Keep the synthetic stream alive across slow Qt repaints.
                    callback(bytes(640), 320, SimpleNamespace(currentTime=0, inputBufferAdcTime=0), False)
                    return True

            return Silent()

        device.RawInputStream = stream
        self.d.start(self.target)
        wait(lambda: self.d.ready or not self.d.active)
        self.assertTrue(self.d.ready, self.d.state.text())
        self.models.assert_called_once()
        self.assertTrue(self.d.active.speaking_enabled)
        self.assertFalse(self.r.test.isEnabled())
        return self.d.active

    def deliver(self, kind, value="", *, text="", generation=None, began=None):
        s = self.d.active
        meter = Timeline(self.d.mode, "route", self.w.bench.feed)
        heard = Heard(
            Command(kind, value),
            self.target.stamp(),
            meter,
            True,
            s.setting[1] if generation is None else generation,
            text,
            began,
        )
        self.d.receive(s, "heard", heard)
        wait(lambda: not meter.active)
        return meter

    def set_option(self, box, key):
        self.assertGreaterEqual(box.findData(key), 0, key)
        box.setCurrentIndex(box.findData(key))

    def test_preferences_survive_reopen_and_forget_without_saving_private_text(self):
        r = self.r
        self.assertEqual((r.mode.currentData(), r.voice.currentData()), ("permissions", "auto"))
        for mode, voice in product(replies.VOICE_MODES, replies.VOICES):
            with self.subTest(mode=mode, voice=voice):
                self.set_option(r.mode, mode)
                self.set_option(r.voice, voice)
                cfg = settings.load()
                self.assertEqual((cfg.replies, cfg.speaker), (mode, voice))
                path = settings.file_name()
                if path.exists():
                    self.assertNotIn(SECRET, path.read_text(encoding="utf-8"))
        self.set_option(r.mode, "actions")
        self.set_option(r.voice, "custom")
        other = Window()
        self.assertEqual(other.desktop.replies.voice.currentData(), "custom")
        self.assertEqual(other.desktop.replies.mode.currentData(), "actions")
        other.close()
        other.deleteLater()
        self.w.forget()
        self.assertEqual((r.mode.currentData(), r.voice.currentData()), ("actions", "custom"))
        self.assertEqual((settings.load().replies, settings.load().speaker), ("actions", "custom"))
        self.assertFalse(settings.load().url)
        self.set_option(r.mode, "permissions")
        self.set_option(r.voice, "auto")
        self.w.forget()
        self.assertFalse(settings.file_name().exists())
        for cfg in (Settings(replies="never-ever"), Settings(speaker="..\\remote")):
            with self.assertRaises(UserError):
                settings.save(cfg)
        with patch.object(settings, "save", side_effect=UserError("Test write failure")):
            self.set_option(r.mode, "actions")
            self.assertIn("Test write failure", r.note.text())
        self.assertFalse(settings.file_name().exists())
        self.models.assert_not_called()

    def test_routing_language_and_privacy(self):
        samples = [
            ("", "", "he"),
            ("123", "en", "en"),
            ("!?", "he", "he"),
            ("Nova type " + SECRET, "he", "en"),
            ("נובה אשר חמש", "en", "he"),
            (DRAFT, "en", "he"),
        ]
        d, r = self.d, self.r
        self.w.can_save_preferences = False
        self.addCleanup(setattr, d, "active", None)
        with patch.object(r, "launch") as launch, patch.object(d, "indicator") as indicator:
            for mode, voice, (text, fallback, expected), action in product(
                ("permissions", "actions", "off"), ("auto", "en", "he", "custom"), samples, (True, False)
            ):
                with self.subTest(mode=mode, voice=voice, text=text, action=action):
                    self.set_option(r.mode, mode)
                    self.set_option(r.voice, voice)
                    r.chosen = "he"
                    s = d.active = Session(("hands", 0))
                    s.speaking_enabled = d.ready = True
                    d.language_code = fallback
                    keys = ("typed",) if action else ("type", "code3")
                    launch.reset_mock()
                    indicator.reset_mock()
                    r.say(keys, text=text, action=action)
                    if mode == "off" or action and mode != "actions":
                        launch.assert_not_called()
                        indicator.assert_not_called()
                        self.assertEqual(s.setting, ("hands", 0))
                    else:
                        launch.assert_called_once_with(s, keys, voice if voice in LANGS else expected)
                        indicator.assert_called_once()
                        self.assertEqual(s.listen_after, float("inf"))
                        self.assertEqual(s.setting, ("hands", 1))
        self.models.assert_not_called()

    def test_silent_gates_and_stale_completion_do_not_advance_capture(self):
        d, r = self.d, self.r
        with patch.object(r, "launch") as launch:
            r.say(("click",))
            for state in ("not-ready", "typed", "speech-disabled", "stopped", "playing"):
                with self.subTest(state=state):
                    session = Session(("hands", 6))
                    session.speaking_enabled = state != "speech-disabled"
                    if state == "stopped":
                        session.stop.set()
                    token = threading.Event() if state == "playing" else None
                    with (
                        patch.object(d, "active", session),
                        patch.object(d, "ready", state != "not-ready"),
                        patch.object(d, "typed_only", state == "typed"),
                        patch.object(r, "stop", token),
                    ):
                        r.say(("click",))
                        r.done(session, threading.Event(), "stale error")
                        launch.assert_not_called()
                        self.assertIs(r.stop, token)
                        self.assertEqual(session.setting, ("hands", 6))
                        self.assertNotIn("stale", r.note.text())

    def test_preview_success_local_error_and_missing_custom_voice(self):
        self.set_option(self.d.language, "en")
        self.r.test.click()
        wait(lambda: self.w.job is None)
        self.assertTrue(self.device.closed)
        pcm, rate = replies.clip("preview", "en")
        self.assertEqual(self.device.rate, rate)
        self.assertEqual(self.device.data, self.device.padded(pcm))
        self.set_option(self.r.voice, "custom")
        self.r.test.click()
        wait(lambda: self.w.job is None)
        self.assertIn("preview.wav", self.r.note.text())
        self.assertTrue(self.r.test.isEnabled())
        self.models.assert_not_called()

    def test_preview_cancel_and_close_wait_for_output(self):
        self.device.resume.clear()
        self.r.test.click()
        wait(self.device.started.is_set)
        self.assertTrue(self.r.previewing and self.r.test.isEnabled())
        self.assertFalse(self.r.mode.isEnabled() or self.r.voice.isEnabled() or self.d.start_button.isEnabled())
        self.assertFalse(self.w.sky.drift.isActive())
        self.w.cancel_button.click()
        self.assertTrue(self.r.stop.is_set())
        self.w.close()
        self.assertTrue(self.w.pending_close and self.w.job)
        self.device.resume.set()
        wait(lambda: self.w.job is None)
        self.assertFalse(self.w.isVisible() or self.r.previewing)
        self.assertTrue(self.device.aborted and self.device.closed)
        self.models.assert_not_called()

    def test_playback_echo_and_queued_approval_cannot_authorize_a_draft(self):
        s = self.start("actions")
        self.device.resume.clear()
        old = s.setting[1]
        self.assertEqual(self.deliver("type", DRAFT, text=DRAFT).outcome, "proposal")
        wait(self.device.started.is_set)
        pending = self.d.pending
        self.assertIn(DRAFT, self.d.bar.status.text().replace("\u200b", ""))
        self.assertEqual(s.listen_after, float("inf"))
        during = s.setting[1]
        self.assertGreater(during, old)
        for generation in (old, during):
            m = self.deliver("confirm", pending.digit, generation=generation)
            self.assertEqual(m.outcome, "stopped")
        self.assertIs(self.d.pending, pending)
        self.assertFalse(self.target.sent)
        end = time.perf_counter()
        self.device.resume.set()
        wait(lambda: self.r.stop is None)
        self.assertGreaterEqual(s.listen_after, end + replies.ECHO_GUARD)
        self.assertGreater(s.setting[1], during)
        self.assertTrue(self.device.closed and not self.device.aborted)
        # The title, token, transcript and draft were present. Compare the actual bytes.
        pcm, rate = replies.clip("type", "he")
        code, _ = replies.clip("code" + pending.digit, "he")
        self.assertEqual(self.device.data, self.device.padded(pcm + bytes(8 * (rate // 50)) + code))
        for when in (end, s.listen_after - 0.000001):
            m = self.deliver("confirm", pending.digit, began=when)
            self.assertEqual(m.outcome, "stopped")
        wait(lambda: time.perf_counter() > s.listen_after)
        for generation in (old, during):
            m = self.deliver("confirm", pending.digit, generation=generation)
            self.assertEqual(m.outcome, "stopped")
        self.assertIs(self.d.pending, pending)
        self.assertFalse(self.target.sent)
        pcm, rate = replies.clip("typed", "en")
        action = Device(rate)
        with patch.dict(sys.modules, sounddevice=action):
            m = self.deliver("confirm", pending.digit, text="Nova confirm " + pending.digit)
            wait(lambda: not self.d.executing and self.r.stop is None)
            self.assertEqual(m.outcome, "sent")
            self.assertEqual(self.target.sent, [Command("type", DRAFT)])
            self.assertEqual(action.data, action.padded(pcm))
            self.assertIsNone(self.d.pending)
            self.deliver("confirm", pending.digit)
            self.assertEqual(len(self.target.sent), 1)

    def test_dispatch_error_speaks_only_the_bundled_warning(self):
        self.start()
        self.target.fail = True
        meter = self.deliver("scroll", "up", text="scroll up " + SECRET)
        wait(lambda: not self.d.executing and self.r.stop is None)
        self.assertEqual(meter.outcome, "failed")
        self.assertIsNone(self.d.pending)
        self.assertFalse(self.target.sent)
        self.assertNotIn(SECRET, self.d.bar.status.text())
        self.assertEqual(self.device.data, self.device.padded(replies.clip("blocked", "en")[0]))

    def test_playback_failure_disables_voice_only_and_never_submits(self):
        self.device.error = True
        s = self.start(ptt=True)
        self.deliver("key", "enter", text="press Enter")
        wait(lambda: self.r.stop is None)
        self.assertFalse(s.speaking_enabled)
        self.assertTrue(self.device.closed and self.d.ready)
        self.assertNotIn(SECRET, self.r.note.text())
        self.assertFalse(self.target.sent)
        pending = self.d.pending
        self.assertEqual(self.deliver("confirm", pending.digit, began=s.listen_after - 0.01).outcome, "stopped")
        self.assertFalse(self.target.sent)
        wait(lambda: time.perf_counter() > s.listen_after)
        self.deliver("confirm", pending.digit)
        wait(lambda: not self.d.executing)
        self.assertEqual(self.target.sent, [Command("key", "enter")])
        self.assertFalse(self.r.stop)

    def test_blocked_abort_stops_voice_and_quarantines_late_driver(self):
        aborting = threading.Event()
        release = threading.Event()

        def blocked_abort():
            aborting.set()
            release.wait(8)

        self.device.start = self.device.started.set
        self.device.abort = blocked_abort
        with patch.object(replies, "STALL_TIMEOUT", 0.10), patch.object(replies, "SHUTDOWN_TIMEOUT", 0.10):
            s = self.start()
            try:
                self.deliver("type", DRAFT)
                wait(aborting.is_set)
                wait(lambda: self.w.job is None)
                self.assertFalse(self.d.active or self.d.pending or self.target.sent)
                self.assertTrue(s.stop.is_set())
                self.assertEqual(s.listen_after, float("inf"))
                self.assertIn("Speaker did not close", self.r.note.text())
                self.assertTrue(microphones.still_closing())
                with self.assertRaises(UserError):
                    microphones.audio_session(lambda: self.fail("driver remains blocked"))()
                stale = bytearray([255]) * 128
                with self.assertRaises(self.device.CallbackAbort):
                    self.device.options["callback"](stale, 64, None, False)
                self.assertFalse(any(stale))
            finally:
                closed_after = time.monotonic()
                release.set()
                wait(lambda: self.device.closed and not microphones.still_closing())
            self.assertGreaterEqual(time.monotonic() - closed_after, replies.ECHO_GUARD)
            self.assertFalse(self.d.active or self.target.sent)

    def test_stop_during_permission_playback_cannot_unlock_the_desktop_early(self):
        self.device.resume.clear()
        s = self.start()
        self.deliver("click", text="click here")
        wait(self.device.started.is_set)
        self.deliver("stop", generation=0)
        self.assertTrue(s.stop.is_set() and self.r.stop.is_set())
        wait(lambda: self.d.done)
        self.assertTrue(self.target.locked and self.w.job)
        self.assertFalse(self.d.pending or self.target.sent)
        self.device.resume.set()
        wait(lambda: self.w.job is None)
        self.assertTrue(self.device.aborted and self.device.closed)
        self.assertFalse(self.d.active or self.target.locked)

    def test_cancel_while_speaking_discards_both_preview_and_code(self):
        from offline.microphones import Microphone

        mic = self.w.meetings.mic.mic
        mic.addItem("Meeting room", Microphone(7, "Room", 0, 16000, label="Meeting room"))
        mic.setCurrentIndex(mic.count() - 1)
        self.assertTrue(self.w.meetings.mic.available)
        # setUp populates a private draft. A new recording can only reach the
        # spoken consent challenge after the user has dealt with that draft.
        self.assertIn("New meeting", self.w.meetings.voice_blocker())
        self.w.meetings.reset()
        self.assertFalse(self.w.meetings.voice_blocker())
        self.device.resume.clear()
        s = self.start()
        self.assertEqual(s.microphone, mic.currentData())
        self.assertEqual(self.deliver("record", text="הקלט את הפגישה").outcome, "proposal")
        wait(self.device.started.is_set)
        digit = self.d.pending.digit
        self.deliver("cancel")
        self.assertTrue(self.r.stop.is_set())
        self.assertFalse(self.d.pending)
        self.device.resume.set()
        wait(lambda: self.r.stop is None and time.perf_counter() > s.listen_after)
        self.assertTrue(self.device.aborted)
        m = self.deliver("confirm", digit)
        self.assertEqual(m.outcome, "failed")
        self.assertTrue(self.d.ready and self.d.active is s)
        self.assertFalse(self.d.destination or self.target.sent)


class Scenarios(unittest.TextTestResult):
    """Count one check per independent parameter case or unparameterized test."""

    checks = 0

    def startTest(self, test):
        self.parameterized = False
        super().startTest(test)

    def addSubTest(self, test, subtest, err):
        self.parameterized = True
        self.checks += 1
        super().addSubTest(test, subtest, err)

    def stopTest(self, test):
        self.checks += int(not self.parameterized)
        super().stopTest(test)


if __name__ == "__main__":
    result = unittest.main(
        testRunner=unittest.TextTestRunner(verbosity=2, resultclass=Scenarios), exit=False
    ).result
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            {
                "suite": "spoken-replies",
                "checks": result.checks,
                "failures": len(result.errors) + len(result.failures),
            }
        )
    )
    sys.exit(not result.wasSuccessful())
