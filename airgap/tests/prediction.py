"""Offline fault injection for overlap, discard, accounting and scroll authority."""

import dataclasses
import threading
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

import start

start.prepare()

from offline import UserError, listener, matching
from offline.action_test import verified_prediction, verified_scroll
from offline.policy import COUNTS
from offline.timings import Timeline
from offline.voice_commands import Command

DOWN = Command("scroll", "down")
UP = Command("scroll", "up")
COUNTS.install()


def finished(value):
    future = Future()
    future.set_result(value)
    return future


class LocalOnly(unittest.TestCase):
    def setUp(self):
        self.before = COUNTS.lookups, COUNTS.external_attempts
        self.model = Mock()
        self.model.propose.side_effect = lambda q: DOWN if q in ("scroll down", "גלול למטה") else UP
        self.stop = threading.Event()
        self.pad = Mock()

    def tearDown(self):
        self.assertEqual(self.before, (COUNTS.lookups, COUNTS.external_attempts))

    def call(self, texts, *, benchmark=True):
        return listener._predict_local(finished(texts), self.model, "nova", benchmark)

    def test_every_utterance_gets_its_own_prediction_in_both_directions(self):
        for text, query, command in (
            ("Nova scroll down", "scroll down", DOWN),
            ("Nova scroll up", "scroll up", UP),
            ("נובה גלול למטה", "גלול למטה", DOWN),
            ("נובה גלול למעלה", "גלול למעלה", UP),
        ):
            for _ in range(2):
                before = self.model.propose.call_count
                meter = Timeline("hands", "route")
                meter.prediction = finished(self.call([text]))
                meter.enter("local_ai")
                self.assertEqual(matching.resolve(meter, self.model, command, query), command)
                self.assertIsNone(meter.prediction)
                self.assertEqual(self.model.propose.call_count, before + 1)
                self.model.propose.assert_called_with(query)
        self.assertEqual(self.model.propose.call_count, 8)

    def test_unwoken_refused_ambiguous_or_unrelated_never_go_to_model(self):
        for texts in (
            ["scroll down"],
            ["Nova don't scroll down"],
            ["Nova, confirm five"],
            ["Nova scroll down", "נובה גלול למעלה"],
            ["Nova scroll down", "בטל"],
            ["Nova scroll down", "נובה אל תגלול"],
            ["Nova, type this text"],
            ["Nova start recording"],
            ["Nova ask open a new tab"],
        ):
            for benchmark in (False, True):
                self.assertIsNone(self.call(texts, benchmark=benchmark))
        self.model.propose.assert_not_called()

    def test_normal_direct_path_only_uses_local_model_for_explicit_suggestions(self):
        self.assertIsNone(self.call(["nova scroll down"], benchmark=False))
        self.assertIsNone(self.call(["nova suggest scroll down"]))
        self.model.propose.assert_not_called()
        self.assertEqual(self.call(["nova suggest scroll down"], benchmark=False)[3], DOWN)
        self.model.propose.assert_called_once_with("scroll down")

    def test_result_cannot_cross_model_query_or_direction(self):
        for different in ("model", "query", "direction"):
            meter = Timeline("hands", "route")
            meter.prediction = finished(self.call(["nova scroll up"]))
            other = Mock() if different == "model" else self.model
            other.propose.side_effect = None
            other.propose.return_value = DOWN
            meter.enter("local_ai")
            query = "גלול למעלה" if different == "query" else "scroll up"
            command = DOWN if different == "direction" else UP
            before = other.propose.call_count
            self.assertEqual(matching.resolve(meter, other, command, query), DOWN)
            self.assertEqual(other.propose.call_count, before + 1)
            self.assertIsNone(meter.prediction)

    def test_cancel_or_decode_restart_discards_even_an_in_flight_answer(self):
        for discard in ("reset", "drop_guess"):
            started, release = threading.Event(), threading.Event()

            def held(query, started=started, release=release):
                started.set()
                if not release.wait(3):
                    raise RuntimeError("test thread did not drain")
                return UP

            self.model.propose.side_effect = held
            fork = SimpleNamespace(finish=lambda pad: ["Nova scroll down"])
            with ThreadPoolExecutor(1) as ahead:
                segment = listener.Segmenter([], 16000, None, None, lookahead=ahead, local_model=self.model)
                segment.decoder = SimpleNamespace(fork=lambda fork=fork: fork)
                segment.begin_guess()
                try:
                    self.assertTrue(started.wait(2))
                    pending = segment.prediction
                    getattr(segment, discard)()
                    self.assertIsNone(segment.prediction)
                finally:
                    release.set()
                self.assertEqual(pending.result()[3], UP)
                self.assertIsNone(segment.prediction)

    def test_model_errors_are_never_replaced_by_the_expected_action(self):
        for issue in (None, UserError("No local match")):
            self.model.propose.side_effect = issue
            self.model.propose.return_value = UP
            meter = Timeline("e5_scroll", "route")
            meter.prediction = finished(self.call(["Nova scroll down"]))
            with self.assertRaises(UserError):
                verified_scroll(self.pad, 0, self.stop, meter, (None, self.model, None))
            self.assertEqual(meter.outcome, "failed")
        self.pad.scroll.assert_not_called()

    def test_stop_during_inference_blocks_dispatch(self):
        self.model.propose.side_effect = lambda _: (self.stop.set(), DOWN)[1]
        meter = Timeline("e5_scroll", "route")
        with self.assertRaises(UserError):
            verified_scroll(self.pad, 0, self.stop, meter, (None, self.model, None))
        self.pad.scroll.assert_not_called()
        self.assertEqual(meter.outcome, "stopped")

    def test_elapsed_cpu_work_not_charged_twice_and_not_hidden(self):
        for start_at, end_at, elapsed, overlapped in (
            (1.015, 1.045, 30, 30),
            (1.060, 1.090, 30, 20),
            (1.085, 1.090, 5, 0),
        ):
            meter = Timeline("e5_scroll", "end", at=1)
            meter.enter("local_ai", at=1.080)
            meter.prediction = finished((self.model, DOWN, "scroll down", DOWN, None, start_at, end_at))
            matching.resolve(meter, self.model, DOWN, "scroll down")
            meter.finish("painted", at=1.095)
            result = meter.result()
            self.assertEqual(result.full, 95)
            self.assertEqual(dict(result.extra)["inference_total"], elapsed)
            self.assertEqual(dict(result.extra)["inference_overlap"], overlapped)
            self.assertTrue(verified_prediction(result))
            self.assertNotIn("scroll down", str(dataclasses.asdict(result)))
            for bad in (
                (),
                (("inference_total", 7), ("inference_overlap", 8)),
                (("inference_total", 25), ("inference_overlap", 0)),
                (("inference_total", float("nan")), ("inference_overlap", 0)),
            ):
                self.assertFalse(verified_prediction(dataclasses.replace(result, extra=bad)))

    def test_cold_or_unrequested_model_is_not_loaded_by_the_listener(self):
        fork = SimpleNamespace(finish=lambda pad: ["nova suggest scroll down"])
        with (
            ThreadPoolExecutor(1) as ahead,
            patch.object(matching, "router", side_effect=AssertionError),
            patch.object(matching, "_MATCHER", None),
        ):
            segment = listener.Segmenter([], 16000, None, None, lookahead=ahead, suggest=True)
            segment.decoder = SimpleNamespace(fork=lambda fork=fork: fork)
            segment.begin_guess()
            self.assertIsNone(segment.prediction)
            self.assertEqual(segment.future.result(), ["nova suggest scroll down"])
            self.model.propose.assert_not_called()

    def test_reused_meter_cannot_return_a_cached_action(self):
        meter = Timeline("hands", "route")
        meter.prediction = finished(self.call(["Nova scroll down"]))
        meter.enter("local_ai")
        self.assertEqual(matching.resolve(meter, self.model, DOWN, "scroll down"), DOWN)
        self.model.propose.side_effect = lambda _: UP
        self.assertEqual(matching.resolve(meter, self.model, DOWN, "scroll down"), UP)
        self.assertEqual(self.model.propose.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
