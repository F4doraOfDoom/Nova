"""Deterministic latency accounting probes. Synthetic clocks, PCM, transcripts and paint acknowledgements."""

import importlib
import json
import sys
import threading
import unittest
from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import start

start.prepare()

from offline import UserError, action_test, listener, timings
from offline.voice_commands import Command

stats = dict(suite="latency-clocks", synthetic=True, callbacks=0, trials=0)
ESTIMATE = r"(?i)estimated|unscored|unavailable|unknown|not scored"


class Immediate:
    def submit(self, fn, *args):
        job = Future()
        job.set_result(fn(*args))
        return job


class Model:
    lang = "en"
    length = 10**6

    def stream(self):
        return SimpleNamespace(
            busy=0, model=self, ids=[], pcm=[], advance=lambda _: None, finish=lambda _: "nova scroll down"
        )


def benchmark_module():
    # Use actual Board.show_run formatting without creating a window. On
    # builders without Qt, replace only the imported widget types and colors.
    try:
        return importlib.import_module("offline.benchmark")
    except ModuleNotFoundError as exc:
        if exc.name != "PySide6":
            raise
    widgets = MagicMock()
    widgets.QWidget = object
    with patch.dict(
        sys.modules,
        {
            "PySide6.QtCore": MagicMock(),
            "PySide6.QtGui": MagicMock(),
            "PySide6.QtWidgets": widgets,
            "offline.glass": MagicMock(),
        },
    ):
        return importlib.import_module("offline.benchmark")


class Clocks(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        clock = SimpleNamespace(perf_counter=lambda: self.now)
        for module in (listener, timings, action_test):
            self.enterContext(patch.object(module, "time", clock))

    def capture(self, *, lag=8, final=8, queue=0, fault=None, latency=0.0, bad_frame=None, trailing=0):
        """Clock the final voiced sample independently of callback and queue latency."""
        stats["trials"] += 1
        device = SimpleNamespace(query_devices=lambda **_: dict(default_samplerate=16000, max_input_channels=1))
        state = SimpleNamespace(setting=("hands", 0), stop=threading.Event(), word="nova", fast_scroll=True)
        gate = listener.PressWindow()
        gate.watch = lambda *_: nullcontext()
        received = []
        base = self.now + 0.25

        def stream(*, callback, **_):
            device.read = callback
            stream = nullcontext()
            stream.latency = latency
            stream.active = False
            return stream

        device.RawInputStream = stream

        def notify(kind, value):
            if kind == "ready":
                for n in range(1, 15):
                    # Four silent blocks follow a loud cut. Vary the last audible millisecond.
                    pcm = b"\x00\x20" * 320 if n <= 10 else bytes(640)
                    if n == 10 and trailing:
                        pcm = pcm[: -32 * trailing] + bytes(32 * trailing)
                    delay = lag if n <= 10 else lag + (final - lag) * (n - 10) / 4
                    self.now = base + n / 50 + delay / 1000
                    adc = 7 + (n - 1) / 50
                    clock = SimpleNamespace(inputBufferAdcTime=adc, currentTime=adc + 0.020 + delay / 1000)
                    if fault and (bad_frame is None or bad_frame == n):
                        clock = fault(clock)
                    device.read(pcm, 320, clock, False)
                    stats["callbacks"] += 1
                self.now += queue / 1000
            elif kind == "heard":
                received.append(value.meter)
                state.stop.set()
            else:
                self.fail(kind)

        with (
            patch.object(listener, "ThreadPoolExecutor", side_effect=lambda **_: nullcontext(Immediate())),
            patch.object(listener, "models", return_value=[Model()]),
            patch.object(listener, "PressWindow", return_value=gate),
        ):
            listener.listen(
                state, "", notify, lambda _: None, SimpleNamespace(stamp=lambda: None), device=device
            )
        self.assertEqual(len(received), 1)
        meter = received[0]
        meter.enter("paint")
        self.now += 0.007
        meter.finish("painted")
        return meter.result(), base + 0.2 - trailing / 1000

    def test_mic_cannot_omit_the_remainder_of_the_last_device_block(self):
        for trailing in range(20):
            row, independent = self.capture(trailing=trailing)
            self.assertEqual(row.profile, "hands_fast")
            self.assertAlmostEqual(row.start, independent, places=6)
            self.assertAlmostEqual(row.full, (self.now - independent) * 1000, places=4)
            self.assertAlmostEqual(sum(dict(row.stages).values()), row.full, places=5)
            self.assertFalse(row.estimated)
        stats["mic_phases"] = 20

    def test_reference_uses_last_audible_millisecond_including_partial_bins(self):
        # 180 and 190 straddle −45 dBFS. A single quiet ms disappears
        # when mixed into a 20 ms frame of silence.
        for rate in (8000, 16000, 44100, 48000):
            with self.subTest(rate=rate):
                start = rate * 101 // 1000
                end = rate * 102 // 1000
                clip = bytes(start * 2) + bytes((190, 0)) * (end - start)
                below = bytes((180, 0)) * (rate // 5)
                self.assertAlmostEqual(listener.replay_reference(clip + below, rate), end / rate)
                self.assertAlmostEqual(listener.replay_reference(clip[:-2], rate), (end - 1) / rate)
                with self.assertRaises(UserError):
                    listener.replay_reference(below, rate)

    def test_replay_all_phases_charge_backlog_through_first_dispatch_and_paint(self):
        workers = listener.ReplayWorkers(Immediate(), Immediate())
        # A sharp cut from a loud vowel to digital silence needs 80 ms.
        # Exactly 201 ms of sound. The last block includes 0–19 ms of
        # silence depending on alignment. Every callback is 17 ms late.
        pcm = bytes((0, 32)) * (16 * 201)
        endpoints = set()

        def wait(delay):
            self.now += delay + 0.017
            return False

        with (
            patch.object(listener, "models", return_value=[Model()]),
            patch.object(listener, "read_wav", return_value=(pcm, 16000)),
        ):
            for trial in range(20):
                events = []
                start = self.now
                meter = listener.replay(
                    SimpleNamespace(wait=wait),
                    events.append,
                    lambda _: None,
                    workers=workers,
                    action=True,
                )
                phase = trial * 7 % 20
                reference = start + (240 + phase + 201) / 1000
                endpoint = 80 + (-(201 + phase) % 20)
                self.assertAlmostEqual(meter.start, reference)
                self.assertAlmostEqual(meter.stages["end"], endpoint)
                self.assertAlmostEqual(meter.stages["queue"], 17)
                endpoints.add(meter.stages["end"])
                self.now += 0.005
                meter.enter("dispatch")
                self.now += 0.003
                meter.enter("paint")
                self.now += 0.006
                meter.finish("painted")
                dispatch = next(r for r in events if r.active == "dispatch")
                self.assertAlmostEqual(dispatch.full, endpoint + 17 + 5)
                self.assertTrue(all(abs(r.start - reference) < 1e-8 for r in events))
                row = meter.result()
                self.assertAlmostEqual(row.full, endpoint + 17 + 5 + 3 + 6)
                self.assertAlmostEqual(sum(dict(row.stages).values()), row.full)

            # The same sample with a wake word must follow the requested desktop endpoint.
            def short_wait(delay):
                self.now += delay + 0.003
                return False

            for fast, profile, delay in ((False, "standard_scroll", 380), (True, "scroll_test", 80)):
                meter = listener.replay(
                    SimpleNamespace(wait=short_wait),
                    lambda _: None,
                    lambda _: None,
                    workers=workers,
                    action=True,
                    wake=True,
                    fast_scroll=fast,
                )
                self.assertEqual(meter.profile, profile)
                self.assertTrue(delay <= meter.stages["end"] < delay + 20)
                self.assertAlmostEqual(meter.stages["queue"], 3)
        self.assertEqual(endpoints, set(range(80, 100)))
        stats["replay_phases"] = len(endpoints)

    def test_premature_replay_cannot_score_before_a_quiet_final_sound(self):
        pcm = bytes((0, 32)) * 3200 + bytes(3200) + bytes((190, 0)) * 16
        events = []

        def wait(delay):
            self.now += delay

        with (
            patch.object(listener, "models", return_value=[Model()]),
            patch.object(listener, "read_wav", return_value=(pcm, 16000)),
            self.assertRaisesRegex(UserError, "No score"),
        ):
            listener.replay(
                SimpleNamespace(wait=wait),
                events.append,
                lambda _: None,
                workers=(Immediate(), Immediate()),
            )
        self.assertEqual([r.outcome for r in events], ["failed"])

    def test_variable_delivery_and_queued_audio(self):
        for lag, final, queue in ((8, 8, 0), (8, 8, 785), (5, 48, 29), (32, 8, 90), (90, 100, 1500)):
            with self.subTest(lag=lag, final=final, queue=queue):
                row, end = self.capture(lag=lag, final=final, queue=queue)
                self.assertAlmostEqual(row.start, end)
                self.assertAlmostEqual(row.full, final + 80 + queue + 7)
                self.assertAlmostEqual(sum(dict(row.stages).values()), row.full)
                values = dict(row.stages)
                self.assertAlmostEqual(values["end"], 80)
                self.assertAlmostEqual(values["buffer"], final)
                self.assertAlmostEqual(values["queue"], queue)
                self.assertAlmostEqual(values["paint"], 7)
                self.assertFalse(getattr(row, "estimated", False))

    def test_lookahead_wait_is_not_queue_time(self):
        # The recognizer completes nine milliseconds into the final callback.
        # Its work is on the critical path even though the earlier job ran
        # concurrently. No additional microphone frames have been delivered.
        test = self

        class Pending(Future):
            def result(self, timeout=None):
                if not self.done():
                    test.assertIsNotNone(timeout)
                    test.assertGreaterEqual(timeout, 0.009)
                    test.now += 0.009
                    self.set_result(["nova scroll down"])
                return super().result()

        seg = listener.Segmenter(
            [Model()],
            16000,
            Immediate(),
            lambda _: None,
            lookahead=SimpleNamespace(submit=lambda *_: Pending()),
        )
        start = self.now
        for i in range(1, 15):
            end = start + i / 50
            arrived = end + 0.008
            self.now = arrived + 0.003
            data = b"\x00\x20" * 320 if i <= 10 else bytes(640)
            result = seg.feed(listener.Frame(data, end, arrived))
        self.assertIsNotNone(result)
        meter = result.meter
        self.assertAlmostEqual(meter.stages["queue"], 3)
        self.assertAlmostEqual(meter.stages["speech"], 9)
        self.assertAlmostEqual(meter.result().full, 100)

    def test_censored_trials_never_supply_a_percentile(self):
        rows = []
        for n in range(19):
            meter = timings.Timeline("mic_e5_scroll", "buffer", at=1, language="EN")
            meter.finish("painted", 1 + (50 + n) / 1000)
            rows.append(meter.result())
        for outcome in ("late", "failed", "stopped", "miss", "painted"):
            meter = timings.Timeline("mic_e5_scroll", "buffer", at=1, language="EN")
            if outcome == "painted":
                meter.note("clock_unknown", 0)
            meter.finish(outcome, 1.01)
            rows.append(meter.result())
        summary = timings.statistics_for(rows, rows[0])
        self.assertIn("19/24", summary)
        for part in (
            "1 failed",
            "1 missed",
            "1 expired before dispatch",
            "1 stopped",
            "1 estimated",
            "Median 59.0",
        ):
            self.assertIn(part, summary)
        self.assertIn("P95 unverified", summary)
        meter = timings.Timeline("mic_e5_scroll", "buffer", at=1, language="EN")
        meter.finish("painted", 1.5)
        rows.append(meter.result())
        summary = timings.statistics_for(rows, rows[0])
        self.assertIn("19/25", summary)
        self.assertIn("P95 unverified", summary)
        self.assertNotIn("P95 68.0", summary)

    def test_invalid_driver_clock_uses_estimate(self):
        for key, value in (
            ("inputBufferAdcTime", 0),
            ("inputBufferAdcTime", -1),
            ("inputBufferAdcTime", float("nan")),
            ("inputBufferAdcTime", float("inf")),
            ("currentTime", 0),
            ("currentTime", float("nan")),
            ("currentTime", None),
            ("missing", None),
            ("negative_lag", None),
        ):
            with self.subTest(key=key, value=value):

                def fault(clock, key=key, value=value):
                    if key == "missing":
                        return SimpleNamespace()
                    if key == "negative_lag":
                        clock.currentTime = clock.inputBufferAdcTime + 0.015
                    else:
                        setattr(clock, key, value)
                    return clock

                row, end = self.capture(lag=17, final=17, fault=fault, latency=0.017)
                self.assertTrue(getattr(row, "estimated", False))
                self.assertAlmostEqual(row.start, end)
                self.assertAlmostEqual(dict(row.extra)["clock_unknown"], 17)
                self.assertTrue(row.ok)
                report = timings.statistics_for([row], row)
                self.assertRegex(report, ESTIMATE)
                self.assertNotIn("1/1 under", report)

    def test_invalid_stream_latency_never_manufactures_a_score(self):
        for latency in (None, -0.01, float("inf"), float("nan"), 0.0):
            with self.subTest(latency=latency):
                row, end = self.capture(
                    fault=lambda _: SimpleNamespace(inputBufferAdcTime=0, currentTime=7), latency=latency
                )
                self.assertAlmostEqual(row.start, end + 0.008)
                self.assertEqual(dict(row.extra).get("clock_unknown"), 0)
                self.assertTrue(row.estimated)

    def test_bad_endpoint_or_speech_anchor_taints_confirmation(self):
        for n in (10, 14):
            with self.subTest(frame=n):
                proposal, _ = self.capture(
                    fault=lambda _: SimpleNamespace(inputBufferAdcTime=0, currentTime=7),
                    latency=0.008,
                    bad_frame=n,
                )
                followup = timings.Timeline("hands", "speech", at=proposal.at + 0.002)
                followup.connect(proposal)
                followup.finish("overlay", proposal.at + 0.004)
                row = followup.result()
                self.assertLess(row.full, 100)
                self.assertTrue(getattr(row, "estimated", False))
                self.assertNotIn("1/1 under", timings.statistics_for([row], row))

    def test_headline_and_total_are_never_green_for_unknown_clocks(self):
        view = benchmark_module()
        for unknown in (False, True):
            with self.subTest(unknown=unknown):
                fault = (lambda _: SimpleNamespace(inputBufferAdcTime=0, currentTime=7)) if unknown else None
                row, _ = self.capture(fault=fault)
                board = MagicMock()
                board.current.return_value = (row, row.profile)
                board.runs = {row.number: row}
                view.Board.show_run(board)
                title = board.headline.setText.call_args.args[0]
                style = board.headline.setStyleSheet.call_args.args[0]
                if unknown:
                    self.assertRegex(title, ESTIMATE)
                    self.assertNotIn(view.GREEN, style)
                    self.assertNotIn("Under 500", title)
                    total = board.line.call_args
                    self.assertTrue(total.kwargs["total"])
                    with patch.multiple(view, QApplication=MagicMock(), QBrush=str, QColor=str):
                        view.Board.line(board, *total.args, **total.kwargs)
                    cell = board.table.item.return_value
                    self.assertRegex(cell.setText.call_args.args[0], ESTIMATE)
                    self.assertNotEqual(cell.setForeground.call_args.args[0], view.GREEN)
                else:
                    self.assertIn(view.GREEN, style)

    def test_board_exposes_guard_and_distinguishes_dispatch(self):
        view = benchmark_module()
        prompt = timings.Timeline("hands_prompt", "paint", at=1)
        prompt.finish("proposal", 1.42)
        confirmation = timings.Timeline("hands", "end", at=2)
        confirmation.connect(prompt.result())
        confirmation.enter("dispatch", 2.76)
        confirmation.finish("sent", 2.8)
        board = MagicMock()
        board.current.return_value = (confirmation.result(), "hands")
        board.runs = {row.number: row for row in (prompt.result(), confirmation.result())}
        view.Board.show_run(board)
        title = board.headline.setText.call_args.args[0]
        self.assertIn("Dispatch only", title)
        self.assertNotIn("Under 500", title)
        self.assertNotIn(view.GREEN, board.headline.setStyleSheet.call_args.args[0])
        notes = board.notes.setText.call_args.args[0]
        for item in ("420.0 ms", "580.0 ms", "After confirmation 800.0 ms", "760 ms quiet"):
            self.assertIn(item, notes)
        self.assertIn("1,800.0 ms", title)
        self.assertTrue(board.line.call_args.kwargs["provisional"])

    def live(self, sequence, count, engine="e5"):
        self.messages = []
        self.records = []

        def listen(control, language, notify, sample, local, **_):
            notify("ready", 0)
            for outcome in sequence:
                meter = timings.Timeline("hands", "buffer", sample, at=self.now, language="EN")
                if outcome == "estimated":
                    meter.note("clock_unknown", 0)
                self.now += 0.04
                meter.enter("check")
                command = Command("scroll", "up" if outcome == "miss" else "down")
                notify("heard", SimpleNamespace(command=command, meter=meter, text=""))
                if control.stop.is_set():
                    break

        def paint(pad, index, stop, meter, session, **_):
            self.now += 0.01
            meter.finish("painted")
            return meter.result()

        with (
            patch.object(action_test, "model_session", return_value=nullcontext()),
            patch.object(action_test, "Target", return_value=nullcontext()),
            patch.object(action_test, "verified_scroll", paint),
            patch.object(listener, "listen", listen),
        ):
            return action_test.live(
                threading.Event(),
                self.records.append,
                self.messages.append,
                "en",
                "nova",
                count=count,
                engine=engine,
            )

    def test_live_stats_keep_missed_attempts_visible(self):
        report = self.live(("miss", "ok", "ok"), 2)
        self.assertIn("1 missed", report)
        self.assertIn("Worst 50.0 ms", report)
        self.assertRegex(report, r"2/3|3 attempts|3 trials")
        self.assertEqual([r.outcome for r in self.records if not r.active], ["miss", "painted", "painted"])
        report = self.live(("miss", "ok"), 1, "direct")
        self.assertTrue(report.startswith(timings.PROFILES["live_test"][0]))
        self.assertEqual({r.profile for r in self.records}, {"live_test"})
        self.assertIn("1/2 attempts", report)

    def test_wheel_acknowledgement_requires_an_active_trial(self):
        def trial(fault, outcome, sends):
            posted = []
            stop = threading.Event()
            meter = timings.Timeline("scroll_test", "check")

            def frame():
                if fault == "preflight" or (fault == "acknowledgement" and posted):
                    stop.set()
                if fault == "late" and posted:
                    self.now += 1.501
                return 2 + len(posted)

            pad = SimpleNamespace(
                frame=frame,
                hwnd=71,
                owns=lambda hwnd: hwnd == 71,
                post=lambda *args: posted.append(args) is None,
            )
            if fault:
                with self.assertRaises(UserError):
                    action_test.Target.scroll(pad, meter, 2, stop)
            else:
                action_test.Target.scroll(pad, meter, 2, stop)
            self.assertEqual(meter.outcome, outcome)
            self.assertEqual(posted, [(71, 0x20A, 0xFF880000, 0x4E560003)] * sends)

        trial(None, "painted", 1)
        trial("preflight", "stopped", 0)
        trial("acknowledgement", "stopped", 1)
        trial("late", "failed", 1)

    def test_live_timeout_cannot_claim_complete_series(self):
        with self.assertRaises(UserError):
            self.live(("ok",), 2)
        self.assertNotIn("under 500", " ".join(self.messages).lower())

    def test_live_single_unknown_is_explicitly_unscored(self):
        self.assertRegex(self.live(("estimated",), 1), ESTIMATE)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    stats.update(checks=result.testsRun, failures=len(result.failures) + len(result.errors))
    print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)
    raise SystemExit(int(not result.wasSuccessful()))
