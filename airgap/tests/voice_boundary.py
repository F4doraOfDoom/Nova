"""Deterministic listener regression tests. Synthetic PCM and transcripts, no ASR or device timings."""

import json
import threading
import unittest
from concurrent.futures import Future
from contextlib import nullcontext
from itertools import product
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()

from offline import listener, timings
from offline.voice_commands import Command

VOICE = b"\x00\x20" * 320
FAN = b"\x00\x02" * 320
QUIET = bytes(640)
stats = dict(suite="voice-boundary", synthetic=True, turns=0, callbacks=0)


class Inline:
    """Resolve speculative jobs before the next frame, without scheduling threads."""

    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future


class Pending(Future):
    def result(self, timeout=None):
        if self.done():
            return super().result()
        if timeout is None:
            raise AssertionError("Blocked on a stale hypothesis")
        raise TimeoutError


class Delayed(Inline):
    """First prediction finishes only after a new syllable and a new prediction."""

    def __init__(self):
        self.running = Pending()
        self.running.set_running_or_notify_cancel()
        self.pending = None

    def submit(self, fn, *args):
        if self.pending is None:
            self.pending = fn(*args)
            return self.running
        if not self.running.done():
            self.running.set_result(self.pending)
        return super().submit(fn, *args)


class Model:
    length = 10**6

    def __init__(self, lang, text):
        self.lang, self.text = lang, text

    def stream(self):
        return SimpleNamespace(
            model=self,
            ids=[],
            pcm=[],
            busy=0,
            advance=lambda x: None,
            finish=lambda pad: self.text() if callable(self.text) else self.text,
        )


class Boundary(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        clock = SimpleNamespace(perf_counter=lambda: self.now)
        for module in listener, timings:
            self.enterContext(patch.object(module, "time", clock))

    def hear(self, texts, *, pcm=None, drafts=False, word="nova", delay=0.013, ahead=None, fast_scroll=True):
        stats["turns"] += 1
        models = [Model(lang, text) for lang, text in zip(("en", "he"), texts, strict=False)]
        seg = listener.Segmenter(
            models,
            16000,
            Inline(),
            lambda _: None,
            drafts=drafts,
            word=word,
            lookahead=ahead or Inline(),
            fast_scroll=fast_scroll,
        )
        start_time = self.now
        for i, data in enumerate(pcm or [VOICE] * 8 + [QUIET] * 40, 1):
            end = start_time + i / 50
            self.now = end + delay
            heard = seg.feed(listener.Frame(data, end, self.now))
            if heard:
                return heard
        self.fail("No endpoint")

    def test_confirmations_require_a_single_digit_and_withdrawals_expire_review(self):
        for word, wake in (("nova", "נובה"), ("computer", "מחשב")):
            for verb in ("מאשרת", "מאשר את", "מאשרת את", "אשר"):
                with self.subTest(verb=verb, word=word):
                    heard = self.hear(["", f"{wake} {verb} שבע"], word=word)
                    self.assertEqual(heard.command, Command("confirm", "7"))
                    self.assertFalse(heard.rejected)
            for refusal in (
                "אל תאשרי שבע",
                "לא לאשר חמש",
                "אשר שש בעצם לא",
                "אשר שלוש או תשע",
                "never confirm seven",
                "confirm three or five",
                "do not confirm seven",
            ):
                for prefix in ("", wake + " "):
                    with self.subTest(text=prefix + refusal, word=word):
                        heard = self.hear([prefix + refusal, ""], word=word, drafts=True)
                        self.assertIsNone(heard.command)
                        self.assertTrue(heard.rejected)
            for tail in ("את שבע ושלוש", "7 7", "את הקוד", "את זה", "שבע חלונות"):
                heard = self.hear([f"{wake} מאשר {tail}"], word=word)
                self.assertIsNone(heard.command)
                self.assertTrue(heard.rejected)

    def test_conflict_cannot_be_decided_by_wake_script(self):
        for word, wakes in (("nova", ("nova", "נובה")), ("computer", ("computer", "מחשב"))):
            for wake, drafts, pair in product(
                wakes,
                (False, True),
                (("confirm four", "אשר שבע"), ("scroll down", "תגלול למעלה")),
            ):
                with self.subTest(wake=wake, drafts=drafts, pair=pair):
                    heard = self.hear([wake + " " + s for s in pair], drafts=drafts, word=word)
                    self.assertIsNone(heard.command)

    def test_refused_action_vetoes_another_decoder_and_implicit_drafts(self):
        for first, second in (
            ("Nova scroll down", "נובה אל תגלול"),
            ("Nova don't click", "נובה לחץ חמש"),
            ("נובה לא לאשר", "Nova confirm seven"),
            ("נובה אני לא רוצה שתפתח את זה", "נובה אני רוצה לראות את זה"),
            ("נובה תפתח report example בכרום", ""),
            ("נובה בבקשה לבטל את זה", ""),
            ("נובה תכין דוח ותשלח לי אותו", ""),
        ):
            with self.subTest(first=first):
                heard = self.hear([first, second], drafts=True)
                self.assertIsNone(heard.command)
        self.assertEqual(
            self.hear(["נובה תפתח report.example.test בכרום"], drafts=True).command,
            Command("link", "https://report.example.test"),
        )
        self.assertEqual(self.hear(["nova type stop"], drafts=True).command, Command("type", "stop"))
        self.assertEqual(
            self.hear(["נובה כתוב אני לא רוצה"], drafts=True).command, Command("type", "אני לא רוצה")
        )

    def test_pause_before_stop_and_multiple_incomplete_pauses(self):
        for turns, expected in (
            (["nova type", "nova type stop"], Command("stop")),
            (["נובה לחץ", "נובה לחץ בטל"], Command("cancel")),
            (["nova", "nova click", "nova click five"], Command("click", "5")),
        ):
            stats["turns"] += 1
            it = iter(turns)
            stamps = iter(["first", "changed", "changed-again"])
            seg = listener.Segmenter(
                [Model("en", it.__next__)], 16000, Inline(), lambda _: None, stamp=stamps.__next__
            )
            outcomes = []
            for _ in turns:
                for frame in [VOICE] * 8 + [QUIET] * 21:
                    self.now += 0.020
                    if h := seg.feed(listener.Frame(frame, self.now, self.now)):
                        outcomes.append(h)
            self.assertEqual([h.command for h in outcomes], [expected])
            self.assertEqual(outcomes[0].origin, "first")

    def test_quiet_syllable_after_speculation_is_included_in_approval(self):
        utterances = iter(["nova confirm five", "nova confirm nine"])
        weak = b"\x14\x00" * 320
        result = self.hear([utterances.__next__], pcm=[VOICE] * 8 + [QUIET] * 2 + [weak] * 3 + [QUIET] * 40)
        self.assertEqual(result.command, Command("confirm", "9"))

    def test_switched_language_and_wake(self):
        for texts, expected in [
            (("nova", "nova תפתח tab חדש"), Command("key", "new tab")),
            (("נובה click three שתיים", "נובה"), Command("click", "32")),
            (("nova scroll down", "נובה גלול למטה"), Command("scroll", "down")),
            (("computer click five", "מחשב לחץ חמש"), None),
            (("novak click five", "לחץ חמש"), None),
            (("nova confirm seven", "בטל"), Command("cancel")),
            (("stop", "נובה אשר שבע"), Command("stop")),
        ]:
            with self.subTest(texts=texts):
                self.assertEqual(self.hear(texts).command, expected)

    def test_interrupted_guess_never_wins(self):
        for gap, previous, final, expected in [
            (1, "nova scroll down", "בטל", Command("cancel")),
            (1, "nova stop", "נובה תפתח tab חדש", Command("key", "new tab")),
            (5, "nova confirm three", "עצור", Command("stop")),
            (13, "nova confirm three", "בטל", Command("cancel")),
            (15, "nova start recording", "stop", Command("stop")),
            (13, "נובה תתחיל להקליט", "cancel", Command("cancel")),
            (5, "nova click four", "נובה click four שתיים", Command("click", "42")),
        ]:
            # New speech arrives before the candidate's eligible endpoint.
            for completed in (False, True):
                with self.subTest(previous=previous, completed=completed):
                    texts = iter([previous, final])
                    pcm = [VOICE] * 9 + [QUIET] * gap + [VOICE] * 4 + [QUIET] * 21
                    first = self.now
                    ahead = Inline() if completed else Delayed()
                    heard = self.hear([texts.__next__], pcm=pcm, ahead=ahead)
                    self.assertEqual(heard.command, expected)
                    self.assertAlmostEqual(heard.meter.start, first + (13 + gap) / 50)

    def test_resumed_commands_discard_numeric_and_action_prefixes(self):
        for gap, completed, (previous, final, expected) in product(
            (100, 140, 200, 300),
            (True, False),
            (
                ("nova click four", "nova click four two", Command("click", "42")),
                ("nova window one", "nova window one two", None),
                ("נובה חלון אחד", "נובה חלון אחד עשר", Command("window", "11")),
                ("נובה מסך אחת", "נובה מסך אחת עשרה", Command("screen", "11")),
                ("nova right", "nova right click five", Command("right", "5")),
                ("nova tab", "nova tab three", Command("key", "tab 3")),
                ("nova show grid", "nova show grid on screen two", Command("screen", "2", show_grid=True)),
                ("nova confirm seven", "nova confirm seven no", None),
                ("nova scroll down", "stop", Command("stop")),
                ("נובה גלול למטה", "בטל", Command("cancel")),
            ),
        ):
            with self.subTest(gap=gap, previous=previous, completed=completed):
                first = self.now
                # Unrecognized guesses can be decoded once more with the complete tail.
                texts = iter([previous, final, final])
                pcm = [VOICE] * 9 + [QUIET] * (gap // 20) + [VOICE] * 4 + [QUIET] * 21
                heard = self.hear(
                    [texts.__next__], pcm=pcm, ahead=Inline() if completed else Delayed(), fast_scroll=False
                )
                self.assertEqual(heard.command, expected)
                self.assertAlmostEqual(heard.meter.start, first + 0.26 + gap / 1000)
                self.assertAlmostEqual(heard.meter.stages["end"], 80 if final in ("stop", "בטל") else 380)
                if "confirm" in previous:
                    self.assertTrue(heard.rejected)

    def test_fading_confirmation_needs_entire_tail(self):
        # A descending vowel spawns a guess before speech ends. Its remaining
        # samples can still change a digit. Require the full decoder result.
        tail = [level.to_bytes(2, "little") * 320 for level in (6500, 5100, 3800, 2900, 1900)]
        pcm = [VOICE] * 18 + tail + [QUIET] * 40
        texts = iter(["nova confirm six", "נובה אשר שבע"])
        first = self.now
        heard = self.hear([texts.__next__], pcm=pcm)
        self.assertEqual(heard.command, Command("confirm", "7"))
        self.assertAlmostEqual(heard.meter.start, first + 0.46)
        self.assertAlmostEqual(heard.meter.stages["end"], 760)

    def block(self, segment, pcm=QUIET, *, step=0.020, generation=3, **kwargs):
        self.now += step
        return segment.feed(listener.Frame(pcm, self.now, self.now, generation=generation, **kwargs))

    def spoken(self, lang, text, *, mode="hands", fast_scroll=False, speculate=True):
        stats["turns"] += 1
        model = Model(lang, text)
        segment = listener.Segmenter(
            [model],
            16000,
            Inline(),
            lambda _: None,
            stamp=lambda: "original",
            mode=mode,
            drafts=True,
            fast_scroll=fast_scroll,
            lookahead=Inline() if speculate else None,
        )
        for _ in range(8):
            self.assertIsNone(self.block(segment, VOICE))
        return segment, model

    def test_approval_waits_for_full_quiet_window_once(self):
        for (lang, text), fast, speculate in product(
            (("en", "Nova confirm seven"), ("he", "נובה אשר שבע")), (False, True), (False, True)
        ):
            with self.subTest(lang=lang, fast=fast, speculate=speculate):
                segment, _ = self.spoken(lang, text, fast_scroll=fast, speculate=speculate)
                last = self.now
                # Accept ordinary callback jitter without shortening either
                # the 380 ms endpoint or the 380 ms approval-only guard.
                for i in range(37):
                    step = 0.020 if not fast else (0.019, 0.021)[i % 2]
                    self.assertIsNone(self.block(segment, step=step))
                heard = self.block(segment, step=0.021 if fast else 0.020)
                self.assertEqual(heard.command, Command("confirm", "7"))
                self.assertEqual((heard.generation, heard.origin, heard.rejected), (3, "original", False))
                self.assertAlmostEqual(heard.meter.start, last)
                self.assertAlmostEqual(heard.meter.stages["end"], 760)
                for _ in range(40):
                    self.assertIsNone(self.block(segment))

    def test_resumed_voice_vetoes_approval_through_last_guard_block(self):
        for (lang, text, withdrawal), gap in product(
            (("en", "Nova confirm seven", "wait, I changed my mind"), ("he", "נובה אשר שבע", "רגע, התחרטתי")),
            (380, 400, 520, 600, 720, 740),
        ):
            with self.subTest(lang=lang, gap=gap):
                segment, model = self.spoken(lang, text)
                for _ in range(gap // 20):
                    self.assertIsNone(self.block(segment))
                # The first block of new speech must veto the pending approval,
                # even before a second utterance has enough audio for the VAD.
                model.text = withdrawal
                veto = self.block(segment, VOICE)
                self.assertEqual((veto.command, veto.text, veto.rejected), (None, "", True))
                for frame in [VOICE] * 7 + [QUIET] * 40:
                    heard = self.block(segment, frame)
                    if heard:
                        self.assertIsNone(heard.command)

    def test_confirmation_cannot_survive_interruption_or_gap(self):
        for change in (
            {"generation": 4},
            {"interrupt_only": True},
            {"pcm": QUIET[:-2]},
            {"pcm": QUIET + bytes(2)},
            {"step": 0},
            {"step": -0.020},
            {"step": 0.040},
            {"step": 0.20},
            {"step": float("nan")},
        ):
            with self.subTest(change=tuple(change), step=change.get("step")):
                # At this clock origin subtracting the two timestamps rounds
                # a missing frame just below 40 ms. It must still fail closed.
                self.now = 12.0
                segment, _ = self.spoken("en", "Nova confirm seven")
                for _ in range(37):
                    self.assertIsNone(self.block(segment))
                veto = self.block(segment, **change)
                self.assertEqual((veto.command, veto.text, veto.rejected), (None, "", True))
                self.now = 14.0
                for _ in range(40):
                    self.assertIsNone(self.block(segment))

        segment, _ = self.spoken("he", "נובה אשר שבע")
        for _ in range(37):
            self.assertIsNone(self.block(segment))
        segment.reset()
        for _ in range(40):
            self.assertIsNone(self.block(segment))

    def test_capture_loss_at_every_quiet_block_vetoes_approval(self):
        for gap in range(38):
            with self.subTest(gap=gap):
                segment, _ = self.spoken("en", "Nova confirm seven")
                out = [self.block(segment, step=0.410 if n == gap else 0.020) for n in range(38)]
                self.assertFalse([x for x in out if x and x.command])
                self.assertEqual(len([x for x in out if x and x.rejected]), 1)

    def test_compressed_adc_clock_cannot_shorten_approval(self):
        for step in (0.001, 0.015):
            segment, _ = self.spoken("he", "נובה אשר שבע")
            for n in range(37):
                self.assertIsNone(self.block(segment, step=step if n >= 19 else 0.020))
            result = self.block(segment, step=step)
            self.assertIsNone(result.command)
            self.assertTrue(result.rejected)

    def test_steady_noise_endpoint_requires_full_measured_guard(self):
        # The VAD terminates after 380 ms of steady fan noise, without one
        # unvoiced frame. Preserve the true speech end for the latency meter
        # but start counting uninterrupted quiet only at that endpoint.
        for ending in (
            "quiet",
            "continued fan",
            "withdraw",
            "soft correction",
            "lost block",
            "clock compression",
        ):
            with self.subTest(ending=ending):
                segment, _ = self.spoken("he", "נובה אשר שבע")
                speech_end = self.now
                for _ in range(19):
                    self.assertIsNone(self.block(segment, FAN))
                step = 0.015 if ending == "clock compression" else 0.020
                tail = FAN if ending == "continued fan" else QUIET
                for _ in range(37):
                    self.assertIsNone(self.block(segment, tail, step=step))
                # The same energy as the learned fan is speech evidence after
                # the background has fallen back to silence.
                last = {"withdraw": VOICE, "soft correction": FAN}.get(ending, tail)
                result = self.block(
                    segment,
                    last,
                    step=0.040 if ending == "lost block" else step,
                )
                if ending in ("quiet", "continued fan"):
                    self.assertEqual(result.command, Command("confirm", "7"))
                    self.assertFalse(result.rejected)
                    self.assertAlmostEqual(result.meter.start, speech_end)
                    self.assertAlmostEqual(result.meter.stages["end"], 1140)
                else:
                    self.assertIsNone(result.command)
                    self.assertTrue(result.rejected)
                for _ in range(40):
                    self.assertIsNone(self.block(segment))

    def test_confirmation_guard_excludes_ptt_and_scroll(self):
        for lang, text in (("en", "confirm five"), ("he", "אשר חמש")):
            segment, _ = self.spoken(lang, text, mode="ptt")
            heard = self.block(segment, pressed=False)
            self.assertEqual(heard.command, Command("confirm", "5"))
            self.assertAlmostEqual(heard.meter.stages["end"], 20)
        for fast, expected in ((True, 80), (False, 380)):
            segment, _ = self.spoken("en", "Nova scroll down", fast_scroll=fast)
            for _ in range(expected // 20 - 1):
                self.assertIsNone(self.block(segment))
            heard = self.block(segment)
            self.assertEqual(heard.command, Command("scroll", "down"))
            self.assertAlmostEqual(heard.meter.stages["end"], expected)

    def test_wake_scrolled_homophone_is_bounded_to_the_recognizer(self):
        from offline.voice_commands import parse

        for direction in ("up", "down"):
            for word in ("nova", "computer"):
                sentence = f"{word}, scrolled {direction}"
                self.assertIsNone(parse(sentence, True, word))
                self.assertIsNone(listener.choose([f"scrolled {direction}"], False, word)[0])
                self.assertEqual(self.hear([sentence], word=word).command, Command("scroll", direction))
                for extra in (" please wait", " and cancel", " to see the button"):
                    self.assertNotEqual(
                        listener.choose([sentence + extra], True, word)[0], Command("scroll", direction)
                    )

    def test_short_correction_wins_over_terminal_guess(self):
        # A softer voiced block avoids the extra abrupt-cutoff guard.
        soft = (470).to_bytes(2, "little") * 320
        for previous, final, command in (
            ("Nova scroll down", "stop", "stop"),
            ("נובה גלול למטה", "בטל", "cancel"),
        ):
            for tail in (soft, VOICE):
                for gap in (1, 2, 3):
                    texts = iter((previous, final))
                    pcm = [VOICE] * 7 + [tail] + [QUIET] * gap + [VOICE] * 6 + [QUIET] * 9
                    heard = self.hear([texts.__next__], pcm=pcm)
                    self.assertEqual(heard.command, Command(command))

    def test_quiet_last_sound_charged_before_fast_action(self):
        soft = (470).to_bytes(2, "little") * 320
        near = (115).to_bytes(2, "little") * 320
        burst = bytes(608) + (500).to_bytes(2, "little") * 16

        def end(tail):
            start = self.now
            heard = self.hear(["Nova scroll down"], pcm=[VOICE] * 7 + [soft] + tail + [QUIET] * 8)
            self.assertEqual(heard.command, Command("scroll", "down"))
            if burst in tail:
                # The new microphone origin is the final 1 ms burst itself.
                # The action must still wait 120 ms from the last full frame.
                self.assertAlmostEqual(heard.meter.start, start + 0.20)
                self.assertAlmostEqual(self.now - start, 0.28 + 0.013)
            return heard.meter.stages["end"]

        self.assertEqual(end([]), 80)
        self.assertEqual(end([QUIET, burst]), 80)
        self.assertGreaterEqual(end([near] * 4), 100)
        for rate in (8000, 16000, 44100, 48000):
            block = bytes(2 * (rate // 50 - rate // 1000)) + (350).to_bytes(2, "little") * (rate // 1000)
            self.assertTrue(listener.audible_bin(block, rate, -45))
            self.assertFalse(listener.audible_bin(bytes(len(block)), rate, -45))

    def test_fan_escape_keeps_speech_clock(self):
        first = self.now
        heard = self.hear(["nova scroll down"], pcm=[VOICE] * 10 + [FAN] * 22)
        self.assertEqual(heard.command, Command("scroll", "down"))
        self.assertAlmostEqual(heard.meter.start, first + 0.20)
        self.assertGreaterEqual(round(heard.meter.stages["end"]), 380)

    def test_terminal_and_review_latency(self):
        for lag, (text, expected) in product(
            (0, 0.008, 0.071, 0.31),
            (("נובה scroll down", 80), ("nova אשר שבע", 760), ("נובה type build מחר", 380)),
        ):
            with self.subTest(lag=lag, text=text):
                heard = self.hear([text], drafts=True, delay=lag)
                self.assertIsNotNone(heard.command)
                self.assertAlmostEqual(heard.meter.stages["buffer"], lag * 1000)
                self.assertAlmostEqual(heard.meter.stages["end"], expected)
                self.assertAlmostEqual((self.now - heard.meter.start) * 1000, lag * 1000 + expected)

    def test_callback_rearm_and_backlog(self):
        for mode, lag in product(("hands", "ptt"), (0.007, 0.13, 0.72)):
            with self.subTest(mode=mode, lag=lag):
                self.capture(mode, lag)
                self.capture(mode, lag, fast_scroll=False)

    def test_backlog_rejects_actions_but_allows_interrupts(self):
        for text, expected in (("נובה אשר שבע", None), ("stop", "stop"), ("בטל", "cancel")):
            with self.subTest(text=text):
                self.capture("hands", 0.08, stall=True, text=text, expected=expected)

    def capture(self, mode, lag, *, stall=False, text="נובה scroll down", expected="scroll", fast_scroll=True):
        stats["turns"] += 1
        gate = listener.PressWindow()
        gate.watch = lambda *_: nullcontext()
        control = SimpleNamespace(
            setting=(mode, 0),
            capture=(mode, 0, self.now),
            word="nova",
            fast_scroll=fast_scroll,
            stop=threading.Event(),
        )
        device = SimpleNamespace(query_devices=lambda **_: dict(default_samplerate=16000, max_input_channels=1))
        received = []
        warnings = []

        def stream(*, callback, **kwargs):
            device.read = callback
            return nullcontext(SimpleNamespace(active=False))

        device.RawInputStream = stream

        def send(at, pcm):
            stats["callbacks"] += 1
            self.now = at + lag
            clock = SimpleNamespace(currentTime=10, inputBufferAdcTime=10 - lag - 0.02)
            device.read(pcm, 320, clock, False)

        def notify(kind, value):
            if kind == "heard":
                received.append(value)
                control.stop.set()
                return
            if kind == "warning":
                warnings.append(value)
                control.stop.set()
                return
            if kind != "ready":
                self.fail(str(value))
            t = self.now
            gate.sample(0, False, t - 0.04)
            gate.sample(0, True, t)
            for i in range(1, 9):
                send(t + i / 50, VOICE)
            # A queued attempt, playback echo and an ADC frame crossing the guard
            # must all be absent from the new command's onset and VAD delay.
            control.listen_after = float("inf")
            control.setting = (mode, 1)
            control.capture = (mode, 1, self.now)
            send(self.now + 0.10, VOICE)
            opened = self.now + 0.25
            control.listen_after = opened
            control.setting = (mode, 2)
            control.capture = (mode, 2, self.now)
            gate.sample(2, True, self.now)
            send(opened - 0.01, VOICE)
            send(opened + 0.01, VOICE)
            gate.sample(2, False, opened)
            gate.sample(2, True, opened + 0.01)
            for i in range(1, 9):
                send(opened + 0.01 + i / 50, VOICE)
            gate.sample(2, False, opened + 0.17)
            for i in range(9, 30 if text == "נובה אשר שבע" or not fast_scroll else 17):
                send(opened + 0.01 + i / 50, QUIET)

            if stall and text != "נובה אשר שבע":
                self.now += 2.01

        def stamp():
            if text == "נובה אשר שבע":
                # Queue the rest after the VAD opens, keeping the real 45-frame
                # queue below capacity so this still exercises late delivery.
                for i in range(30, 47):
                    send(control.listen_after + 0.01 + i / 50, QUIET)
                if stall:
                    self.now += 2.01
            return 42

        with (
            patch.object(listener, "ThreadPoolExecutor", side_effect=lambda **_: nullcontext(Inline())),
            patch.object(listener, "PressWindow", return_value=gate),
            patch.object(listener, "models", return_value=[Model("he", text)]),
        ):
            listener.listen(control, "", notify, lambda _: None, SimpleNamespace(stamp=stamp), device=device)
        if stall:
            self.assertEqual([r.command.kind for r in received], [expected] if expected else [])
            self.assertEqual(bool(warnings), expected is None)
            if expected is None:
                self.assertIn("Audio too far behind", warnings[0])
            return
        self.assertEqual(len(received), 1)
        result = received[0]
        self.assertEqual(result.command, Command("scroll", "down"))
        self.assertEqual(result.generation, 2)
        self.assertAlmostEqual(result.began, control.listen_after + 0.01)
        self.assertAlmostEqual(result.meter.start, control.listen_after + 0.17)
        end = (80 if fast_scroll else 380) if mode == "hands" else 20
        queued = 160 if fast_scroll else 420
        for stage, expected in (("buffer", lag * 1000), ("end", end), ("queue", queued - end)):
            self.assertAlmostEqual(result.meter.stages[stage], expected)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    stats.update(
        checks=stats["turns"], tests=result.testsRun, failures=len(result.failures) + len(result.errors)
    )
    print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)
    raise SystemExit(int(not result.wasSuccessful()))
