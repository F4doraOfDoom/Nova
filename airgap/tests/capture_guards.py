"""Adversarial microphone callbacks. No physical key, driver, speaker or desktop access."""

import json
import queue
import threading
import unittest
from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()
from offline import UserError, listener, timings
from offline.voice_commands import Command

VOICE = b"\x00\x20" * 320
SILENCE = bytes(640)
counts = dict(suite="capture-guards", synthetic=True, callbacks=0, boundaries=0)


class OneDecoder:
    lang = "en"
    length = 10**7

    def __init__(self, text):
        self.text = text

    def stream(self):
        return SimpleNamespace(
            model=self, busy=0, ids=[], pcm=[], advance=lambda _: None, finish=lambda _: self.text
        )


class Immediate:
    def submit(self, f, *args):
        ready = Future()
        ready.set_result(f(*args))
        return ready


class Receiver(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        for module in listener, timings:
            self.enterContext(patch.object(module, "time", SimpleNamespace(perf_counter=lambda: self.now)))

    def listen(self, mode, produce, text="Nova confirm seven", *, mic=None, device=None):
        self.events = []
        self.heard = []
        self.timings = []
        self.device = device or SimpleNamespace(
            query_devices=lambda **_: dict(default_samplerate=16000, max_input_channels=1)
        )
        self.gate = listener.PressWindow()
        self.gate.watch = lambda *_: nullcontext()
        model = OneDecoder(text)
        self.session = SimpleNamespace(
            setting=(mode, 0),
            capture=(mode, 0, self.now),
            stop=threading.Event(),
            word="nova",
            interrupt_playback=True,
            microphone=mic,
            drafts=True,
        )
        self.began = self.now

        self.options = None

        def stream(*, callback, **options):
            self.options = options
            self.callback = callback
            return nullcontext(SimpleNamespace(active=True))

        def notify(kind, value):
            if kind == "ready":
                produce()
            else:
                self.events.append((kind, value))
                if kind == "heard":
                    self.heard.append(value.command)

        class Drain(queue.Queue):
            def get(q, **_):
                if q.empty():
                    self.session.stop.set()
                    raise queue.Empty()
                return super().get(block=False)

        self.device.RawInputStream = stream
        with (
            patch.object(listener, "PressWindow", return_value=self.gate),
            patch.object(listener, "models", return_value=[model]),
            patch.object(listener.queue, "Queue", Drain),
        ):
            listener.listen(
                self.session,
                "",
                notify,
                self.timings.append,
                SimpleNamespace(stamp=lambda: None),
                device=self.device,
            )

    def emit(self, pcm, *, lag=0, overflow=False):
        self.now += 0.020
        stamp = SimpleNamespace(currentTime=10, inputBufferAdcTime=10 - 0.020 - lag)
        self.callback(pcm, 320, stamp, overflow)
        counts["callbacks"] += 1

    def phrase(self):
        for pcm in [VOICE] * 10 + [SILENCE] * 22:
            self.emit(pcm)

    def test_will_only_open_the_concrete_microphone_the_user_reviewed(self):
        from offline.microphones import CHANGED, Microphone

        selected = Microphone(5, "Room", 2, 16000)
        device = SimpleNamespace()

        def query(index, *, kind):
            self.assertEqual((index, kind), (5, "input"))
            return dict(index=5, name="Room", hostapi=2, default_samplerate=16000, max_input_channels=1)

        device.query_devices = query
        self.listen("hands", self.phrase, mic=selected, device=device)
        self.assertEqual(self.options["device"], 5)
        self.assertEqual(self.heard, [Command("confirm", "7")])
        device.query_devices = lambda *args, **kwargs: dict(query(5, kind="input"), name="Replacement")
        with self.assertRaisesRegex(UserError, CHANGED):
            self.listen("hands", self.phrase, mic=selected, device=device)
        self.assertIsNone(self.options)
        self.assertFalse(self.events or self.heard)

    def test_short_callbacks_do_not_skip_an_onset_or_authorize_a_prediction(self):
        def walk(phrase, release, *, burst=False, unknown=False, change=False):
            seg = listener.Segmenter(
                [OneDecoder(phrase)], 16000, Immediate(), lambda _: None, lookahead=Immediate(), drafts=True
            )
            data = b"\x00\x20" * 16 * 407 + release * 16 * 33 + bytes(32 * 26)
            if burst:
                data += b"\x00\x20" * 16
            data += bytes(640 * 26)
            for start_at in range(0, len(data) - 639, 640):
                for size in (160, 320, 480, 640):
                    edge = (start_at + size) / 32000
                    self.now = edge + 0.008
                    block = listener.Frame(
                        data[start_at : start_at + size],
                        edge,
                        self.now,
                        estimated=unknown,
                        interrupt_only=change,
                        partial=size < 640,
                    )
                    result = seg.probe(block) if block.partial else seg.feed(block)
                    if result:
                        return result, round(edge * 1000) - 407
            self.fail("No verdict at end of synthetic command")

        fade = bytes((117, 0))
        for phrase, low in (
            ("nova scroll down", 72),
            ("nova confirm seven", 380),
            ("nova start recording", 380),
            ("nova type hello", 380),
        ):
            got, delay = walk(phrase, fade)
            self.assertGreaterEqual(delay, low)
            self.assertGreaterEqual(got.meter.result().full, low + 8)
            if "scroll" in phrase:
                self.assertEqual(delay, 73)
                self.assertAlmostEqual(got.meter.start, 0.407)
                self.assertEqual(got.command, Command("scroll", "down"))
        _, delay = walk("nova scroll down", bytes(2))
        self.assertEqual(delay, 93)
        for option in ("burst", "unknown", "change"):
            result, delay = walk("nova scroll down", fade, **{option: True})
            self.assertGreaterEqual(delay, 132 if option == "burst" else 73)
            self.assertEqual(result.meter.result().estimated, option == "unknown")

    def test_partial_delivery_rates_support_common_and_unusual_devices(self):
        for rate, size in [
            (8000, 40),
            (11025, 220),
            (16000, 80),
            (22050, 441),
            (44100, 441),
            (48000, 240),
            (96000, 480),
            (192000, 960),
        ]:
            self.assertEqual(listener.capture_frames(rate), size)
            self.assertEqual((rate // 50) % size, 0)

    def test_held_press_cannot_authorize_clipped_negative(self):
        # Deliberately model the worst recognizer, always emitting the positive
        # suffix of either "don't confirm seven" or "אל תאשר שבע".
        for text in ("confirm seven", "אשר שבע"):
            for offset in range(-200, 201, 20):
                with self.subTest(text=text, offset=offset):

                    def produce(offset=offset):
                        opened = self.now + 0.22
                        self.gate.sample(0, False, self.now)
                        self.gate.sample(0, True, self.now + 0.01)
                        self.session.listen_after = opened
                        self.session.setting = ("ptt", 2)
                        self.session.capture = ("ptt", 2, self.now)
                        self.gate.sample(2, True, self.now, after=opened)
                        self.now = opened + offset / 1000
                        for i in range(30):
                            self.gate.sample(2, i < 20, self.now, after=opened)
                            self.emit(VOICE if i < 20 else SILENCE)

                    self.listen("ptt", produce, text)
                    self.assertEqual(self.heard, [])
                    counts["boundaries"] += 1

    def test_fresh_press_after_reopening_works(self):
        def produce():
            self.gate.sample(0, True, self.now)
            self.gate.sample(0, False, self.now + 0.01)
            self.gate.sample(0, True, self.now + 0.02)
            for _ in range(10):
                self.emit(VOICE)
            self.gate.sample(0, False, self.now)
            self.emit(SILENCE)

        self.listen("ptt", produce, "אשר שבע")
        self.assertEqual(self.heard, [Command("confirm", "7")])

    def test_continuously_invalid_audio_stops_even_with_an_empty_queue(self):
        for lag, overflow in ((2.5, False), (0, True)):

            def broken(lag=lag, overflow=overflow):
                for _ in range(46):
                    self.emit(VOICE, lag=lag, overflow=overflow)

            with self.subTest(lag=lag), self.assertRaisesRegex(UserError, "usable microphone"):
                self.listen("hands", broken)
            self.assertLess(self.now - self.began, 1.0)
            self.assertFalse(self.heard)

    def test_temporary_loss_drops_queued_approval(self):
        def produce():
            self.phrase()
            self.emit(SILENCE, overflow=True)

        self.listen("hands", produce)
        self.assertFalse(self.heard)
        self.assertIn("Audio dropped", str(self.events))

    def test_mic_benchmark_cannot_drop_failed_attempts(self):
        def late():
            self.session.count_all = True
            self.phrase()
            self.now += 2.4

        self.listen("hands", late, "background conversation")
        self.assertFalse(self.heard)
        self.assertEqual([r.outcome for r in self.timings if not r.active], ["late"])

        def dropped():
            self.session.count_all = True
            self.phrase()
            self.emit(SILENCE, overflow=True)

        with self.assertRaisesRegex(UserError, "No complete speed score"):
            self.listen("hands", dropped)

        with (
            patch.object(listener.Segmenter, "feed", side_effect=UserError("bad decoder")),
            self.assertRaisesRegex(UserError, "No complete speed score"),
        ):
            self.listen("hands", late)

    def test_playback_only_allows_interrupts(self):
        for text, expected in (
            ("Nova stop", "stop"),
            ("נובה עצור", "stop"),
            ("cancel", "cancel"),
            ("נובה אשר שבע", None),
            ("Nova confirm seven", None),
            ("Nova click here", None),
            ("Nova start recording", None),
            ("נובה תקלידי סודי", None),
            ("Nova scroll down", None),
        ):
            with self.subTest(text=text):

                def produce():
                    self.session.listen_after = float("inf")
                    self.phrase()

                self.listen("hands", produce, text)
                self.assertEqual([h.kind for h in self.heard], [expected] if expected else [])

    def test_approval_crossing_playback_end_needs_a_fresh_phrase(self):
        def produce():
            self.session.listen_after = self.now + 0.10
            self.phrase()

        self.listen("hands", produce)
        self.assertFalse(self.heard)

    def test_paused_push_to_talk_does_not_read_any_command(self):
        def produce():
            self.session.listen_after = float("inf")
            self.phrase()

        self.listen("ptt", produce, "stop")
        self.assertFalse(self.heard)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    print(
        "NOVA_BENCHMARK "
        + json.dumps(dict(counts, checks=result.testsRun, failures=len(result.failures) + len(result.errors)))
    )
    raise SystemExit(int(not result.wasSuccessful()))
