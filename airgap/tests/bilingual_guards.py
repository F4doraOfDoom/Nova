"""Exercise the bilingual runner with generated buffers and synthetic clock events only."""

import importlib.util
import io
import json
import sys
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()

spec = importlib.util.spec_from_file_location(
    "bilingual_latency", Path(__file__).with_name("bilingual_latency.py")
)
b = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = b
spec.loader.exec_module(b)


def pcm(n):
    return bytes((n, 20)) * (16000 + n * 16)


def make_trials(count):
    with patch.object(b, "prepare", side_effect=pcm):
        return list(b.schedule([1, 2], [3, 4, 5], count))


def batch():
    trials = make_trials(20)
    source = b.Source(trials, 0.008)
    source.ends = [(trial, 10 + i * 3) for i, trial in enumerate(trials)]
    return b.Measurements(source)


def finish(report, index, *, text=None, elapsed=0.09, offset=0, estimated=False, dispatch=0.04, evidence=True):
    trial, end = report.source.ends[index]
    r = SimpleNamespace(
        profile="mic_e5_scroll",
        number=index + 1,
        start=end + offset,
        scorable=not estimated,
        stages=(("local_ai", 3.0),),
        extra=(("inference_total", 6.5), ("inference_overlap", 4.0)) if evidence else (),
        full=elapsed * 1000,
        outcome="pending",
    )
    sample = SimpleNamespace(
        meter=r,
        text=text if text is not None else ("Nova scroll down" if trial.language == "en" else "נובה גלול למטה"),
        command=b.Command("scroll", "down"),
    )
    report.observe(lambda control, lang, notify: notify("heard", sample))(None, "", lambda *_: None)
    for stage, delta in [("dispatch", dispatch), ("paint", 0.06), ("", elapsed)]:
        r.active = stage
        r.at = end + delta
        if not stage:
            r.outcome = "painted"
        report.record(r)


def summary(report, **kwargs):
    return b.summarize(report.rows, "all", 8, None, unmatched=report.unmatched, **kwargs)


class Guards(unittest.TestCase):
    def test_missing_inference_not_accepted(self):
        report = batch()
        for i in range(len(report.rows)):
            finish(report, i, evidence=bool(i))
        self.assertEqual("missing-inference", report.rows[0]["outcome"])
        self.assertEqual(1, b.exit_status(summary(report)))
        self.assertEqual(4.0, report.rows[1]["overlapped_ms"])

    def test_cli_uses_observed_language_and_real_live_path(self):
        from offline import action_test, timings

        command = b.Command("scroll", "down")
        model = SimpleNamespace(propose=lambda _: command)
        argv = ["runner", "--english", "a", "--hebrew", "b", "--each", "1"]

        def listen(control, language, notify, post, win, *, device):
            for i, trial in enumerate(device.samples):
                end = b.time.perf_counter() + 10 + i * 3
                device.ends.append((trial, end))
                meter = timings.Timeline("hands", "speech", post, at=end)
                notify(
                    "heard",
                    SimpleNamespace(command=command, meter=meter, text=hebrew if i else "Nova scroll down"),
                )

        def scroll(meter, index, stop):
            meter.enter("dispatch", meter.start + 0.06)
            meter.enter("paint", meter.start + 0.075)
            meter.finish("painted", meter.start + elapsed)
            return meter.result()

        for hebrew, elapsed, expected in [
            ("נובה גלול למטה", 0.099, 0),
            ("נובה גלול למטה", 0.100, 0),
            ("נובה גלול למטה", 0.499, 0),
            ("נובה גלול למטה", 0.500, 3),
            ("Nova scroll down", 0.099, 1),
            ("נובה scroll למטה", 0.100, 1),
        ]:
            output = io.StringIO()
            with (
                self.subTest(hebrew=hebrew, elapsed=elapsed),
                patch.object(sys, "argv", argv),
                patch.object(
                    b, "COUNTS", SimpleNamespace(install=lambda: None, lookups=0, external_attempts=0)
                ),
                patch.object(b, "prepare", side_effect=[pcm(1), pcm(2)]),
                patch.object(b.listener, "listen", listen),
                patch.object(action_test, "model_session", return_value=nullcontext((None, model, None))),
                patch.object(action_test, "Target", return_value=nullcontext(SimpleNamespace(scroll=scroll))),
                redirect_stdout(output),
            ):
                self.assertEqual(b.main(), expected)
                result = json.loads(output.getvalue().splitlines()[-1])
                self.assertEqual(result["count"], 2)
                self.assertEqual(result["missed"], int(expected == 1))

    def test_observed_body_not_wake_or_filename(self):
        report = batch()
        for i, text in enumerate(
            ("נובה גלול למטה", "Nova scroll down", "Nova scroll למטה", "נובה 123", "scroll down")
        ):
            finish(report, i, text=text)
        self.assertEqual(
            [row["outcome"] for row in report.rows[:5]], ["wrong-language"] * 2 + ["unresolved"] * 3
        )
        self.assertEqual(b.script("Nova, גלול למטה"), "he")
        self.assertEqual(b.script("נובה scroll down"), "en")
        self.assertNotIn("scroll", json.dumps(report.rows))

    def test_no_phase_starvation(self):
        trials = make_trials(60)
        for lang, index in (("en", 1), ("en", 2), ("he", 1), ("he", 2), ("he", 3)):
            self.assertEqual(
                {round(t.reference * 1000) % 20 for t in trials if (t.language, t.recording) == (lang, index)},
                set(range(20)),
            )
        for lang in ("en", "he"):
            self.assertEqual(
                {round(t.reference * 1000) % 20 for t in make_trials(20) if t.language == lang}, set(range(20))
            )

    def test_duplicate_audio_rejected(self):
        with patch.object(b, "prepare", return_value=pcm(1)), self.assertRaisesRegex(ValueError, "Duplicate"):
            list(b.schedule([1], [2], 20))

    def test_fan_is_calibrated_reproducible_and_keeps_reference(self):
        import numpy as np

        with patch.object(b, "prepare", side_effect=pcm):
            clean = next(b.schedule([1], [2], 1))
            for snr in (10, 20, 30):
                noisy = next(b.schedule([1], [2], 1, snr))
                self.assertEqual(clean.reference, noisy.reference)
                self.assertEqual(noisy, next(b.schedule([1], [2], 1, snr)))
                x, y = [np.frombuffer(b"".join(t.chunks), "<i2").astype(float) for t in (clean, noisy)]
                active = x != 0
                measured = 10 * np.log10(np.sum(x**2) / np.sum((x - y)[active] ** 2))
                self.assertAlmostEqual(measured, snr, delta=0.02)
                self.assertGreater(np.std(y[:3200]), 0)

    def test_missing_trial_never_shifts_later_results(self):
        report = batch()
        for i in range(1, 40):
            finish(report, i)
        result = summary(report)
        self.assertEqual(
            (result["count"], result["scored"], result["missed"], result["under_500"]), (40, 39, 1, 39)
        )
        self.assertEqual(report.rows[0]["outcome"], "missing")
        self.assertIsNone(result["p95"])
        self.assertEqual(b.exit_status(result), 1)

    def test_duplicate_early_unscored_and_unmatched(self):
        report = batch()
        finish(report, 0)
        finish(report, 0)
        finish(report, 1, dispatch=-0.001)
        finish(report, 2, estimated=True)
        finish(report, 3, offset=0.062)
        self.assertEqual(
            [r["outcome"] for r in report.rows[:4]], ["duplicate", "invalid-clock", "invalid-clock", "missing"]
        )
        self.assertEqual(report.unmatched, 1)
        self.assertEqual(summary(report)["under_500"], 0)

    def test_speed_threshold_and_nearest_rank(self):
        report = batch()
        for i in range(40):
            finish(report, i, elapsed=0.48 + i * 0.001)
        result = summary(report)
        self.assertEqual(result["under_500"], 20)
        self.assertEqual(result["p95"], 517)
        self.assertEqual(b.exit_status(result), 3)
        self.assertEqual(b.exit_status(summary(report, interrupted=True)), 1)

    def test_complete_fast_and_small_runs(self):
        report = batch()
        for i in range(40):
            finish(report, i)
        self.assertEqual(b.exit_status(summary(report)), 0)
        self.assertIsNone(b.summarize(report.rows[:18], "en", 8, None)["p95"])
        report.unmatched = 1
        self.assertEqual(b.exit_status(summary(report)), 1)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            dict(
                suite="bilingual-guards",
                checks=result.testsRun,
                failures=len(result.errors) + len(result.failures),
            )
        )
    )
    raise SystemExit(int(not result.wasSuccessful()))
