"""Low-input hands-free regression tests with deterministic PCM and simulated ASR."""

import unittest
from concurrent.futures import Future
from types import SimpleNamespace

import start

start.prepare()

from offline import UserError, listener
from offline.voice_commands import Command


def block(amplitude):
    return amplitude.to_bytes(2, "little", signed=True) * 320


SILENCE = block(0)
SOFT = block(128)  # −48.2 dBFS
ROOM = block(32)  # −60.2 dBFS


class Inline:
    def submit(self, function, *args):
        result = Future()
        result.set_result(function(*args))
        return result


class Model:
    length = 10**6

    def __init__(self, language, text):
        self.lang = language
        self.text = text
        self.samples = []

    def stream(self):
        return SimpleNamespace(
            model=self, busy=0, ids=[], pcm=[], advance=self.samples.append, finish=lambda _: self.text
        )


class QuietMic(unittest.TestCase):
    def segment(self, english="nova confirm six", hebrew="", **options):
        self.models = [Model("en", english), Model("he", hebrew)]
        self.now = 0
        self.seg = listener.Segmenter(
            self.models, 16000, Inline(), lambda _: None, drafts=True, lookahead=Inline(), **options
        )

    def feed(self, pcm, count):
        for _ in range(count):
            self.now += 1
            heard = self.seg.feed(listener.Frame(pcm, self.now / 50, self.now / 50))
            if heard:
                return heard
        return None

    def test_off_by_default_and_never_affects_ptt_or_timed_samples(self):
        for settings in (
            {},
            dict(mode="ptt", quiet_mic=True),
            dict(mode="sample", sample_wake=True, quiet_mic=True),
            dict(mode="sample", sample_wake=False, quiet_mic=True),
        ):
            with self.subTest(settings=settings):
                self.segment(**settings)
                self.feed(SILENCE, 15)
                self.feed(SOFT, 8)
                self.assertIsNone(self.seg.decoder)
                self.assertEqual(self.seg.vad.min_db, -45)
                self.feed(block(8192), 3)
                self.assertEqual(self.seg.decoder.gain, 1)

    def test_recent_quiet_is_required(self):
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 7)
        self.feed(SOFT, 4)
        self.assertIsNone(self.seg.decoder)
        self.feed(SILENCE, 8)
        self.feed(ROOM, 26)
        self.assertEqual(self.seg.vad.min_db, -45)
        self.feed(SOFT, 4)
        self.assertIsNone(self.seg.decoder)
        self.feed(SILENCE, 8)
        self.feed(SOFT, 2)
        self.assertIsNone(self.seg.decoder)
        self.feed(SOFT, 1)
        self.assertEqual(self.seg.decoder.gain, 8)
        self.seg.reset()
        self.feed(SOFT, 4)
        self.assertIsNone(self.seg.decoder)

    def test_gain_only_moves_down_and_never_introduces_clipping(self):
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 8)
        self.feed(SOFT, 3)
        for model in self.models:
            self.assertAlmostEqual(float(model.samples[0][-1]), 128 * 8 / 32768)
        self.feed(block(-8192), 1)
        for model in self.models:
            self.assertAlmostEqual(float(model.samples[-1][0]), -0.9, places=6)
        gain = self.seg.decoder.gain
        self.feed(SOFT, 2)
        self.assertEqual(self.seg.decoder.gain, gain)
        self.feed(block(-32768), 1)
        self.assertEqual(self.seg.decoder.gain, 1)
        for model in self.models:
            self.assertEqual(float(model.samples[-1][0]), -1)

    def test_loud_start_and_steady_noise(self):
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 8)
        self.feed(block(8192), 3)
        self.assertEqual(self.seg.decoder.gain, 1)
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 8)
        self.assertIsNone(self.feed(SOFT, 32))
        self.assertIsNone(self.seg.decoder)
        self.assertIsNone(self.feed(SILENCE, 24))

    def test_weak_endpoint_does_not_redefine_the_replay_clock(self):
        with self.assertRaises(UserError):
            listener.replay_reference(SOFT, 16000)
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 8)
        for _ in range(15):
            self.feed(block(100), 1)
            self.feed(block(170), 1)
        self.assertEqual(self.seg.vad.min_db, -54)
        self.assertIsNone(self.feed(SILENCE, 37))
        result = self.feed(SILENCE, 1)
        self.assertEqual(result.command, Command("confirm", "6"))
        self.assertAlmostEqual(result.meter.start, 38 / 50)
        self.assertFalse(result.rejected)

    def test_quiet_correction_at_600ms_still_vetoes_spoken_approval(self):
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 8)
        self.feed(SOFT, 6)
        self.assertIsNone(self.feed(SILENCE, 30))
        result = self.feed(SOFT, 1)
        self.assertTrue(result.rejected)
        self.assertIsNone(result.command)

    def test_no_approval_from_noise_incomplete_or_vetoed_transcripts(self):
        for english, hebrew in (
            ("", ""),
            ("confirm six", ""),
            ("Nora confirm six", ""),
            ("Nova confirm six or three", ""),
            ("Nova confirm six", "אל תאשר"),
            ("Nova confirm six", "נובה אשר שלוש"),
            ("Nova confirm six", "רגע"),
        ):
            with self.subTest(english=english, hebrew=hebrew):
                self.segment(english, hebrew, quiet_mic=True)
                self.feed(SILENCE, 8)
                self.feed(SOFT, 6)
                result = self.feed(SILENCE, 19)
                self.assertIsNone(result.command)
                if english:
                    self.assertTrue(result.rejected)

    def test_quiet_correction_invalidates_speculation(self):
        self.segment(quiet_mic=True)
        self.feed(SILENCE, 8)
        self.feed(SOFT, 5)
        self.assertIsNone(self.feed(SILENCE, 10))
        self.models[1].text = "לא"
        self.feed(SOFT, 4)
        result = self.feed(SILENCE, 19)
        self.assertIsNone(result.command)
        self.assertTrue(result.rejected)

    def test_partial_probe_honors_a_quiet_millisecond_of_resumed_speech(self):
        self.segment("nova stop", quiet_mic=True)
        self.feed(SILENCE, 8)
        self.feed(SOFT, 6)
        self.assertIsNone(self.feed(block(55), 1))
        self.assertIsNone(self.feed(SILENCE, 2))
        edge = self.now / 50 + 0.015
        burst = block(96)[:32] + bytes(448)
        # Same timestamp and duration. Only the first millisecond differs.
        self.assertIsNone(self.seg.probe(listener.Frame(burst, edge, edge, partial=True)))
        result = self.seg.probe(listener.Frame(bytes(480), edge, edge, partial=True))
        self.assertEqual(result.command, Command("stop"))

    def test_interrupt_does_not_fire_before_quiet_margin(self):
        self.segment("nova stop", quiet_mic=True)
        self.feed(SILENCE, 8)
        self.feed(SOFT, 6)
        self.assertIsNone(self.feed(SILENCE, 3))
        result = self.feed(SILENCE, 1)
        self.assertEqual(result.command, Command("stop"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
