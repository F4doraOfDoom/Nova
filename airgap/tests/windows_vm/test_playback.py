"""Host tests for Trial.play with real synthetic WAVs, no guest, socket or device."""

import hashlib
import threading
import time
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import UUID

import run


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        # Bypass Trial.__init__, which opens the guest log. Keep play, the
        # digest check, thread pool and both bridge reply parsers intact.
        self.enterContext(patch.object(run.socket, "socket", side_effect=AssertionError("real socket")))
        trial = self.trial = run.Trial.__new__(run.Trial)
        trial.peer = UUID(int=42)
        trial.lab = Mock()
        trial.lab.call.return_value = {"UUID": str(trial.peer)}
        trial.record = Mock()
        trial.pump = Mock()
        trial.unchanged = Mock()
        trial.guard = None
        trial.scale = 1
        trial.emulated = False
        trial.manifest = run.live_manifest()
        self.trace = []
        trial.event = lambda kind, **data: self.trace.append(dict(kind=kind, **data))
        self.commands = []
        self.started = threading.Event()
        self.cancelled = threading.Event()
        self.cancel_received = threading.Event()
        self.block = False
        self.ignore_first_cancel = False
        self.notices = ["queued", "started", "finished"]
        self.mic = 192000
        self.voiced = 30
        self.now_us = 100_000_000
        trial.start = self.now_us / 1e6 - 5
        # Exercise the actual conversion from the bridge's monotonic clock.
        clock = SimpleNamespace(
            CLOCK_MONOTONIC=time.CLOCK_MONOTONIC,
            sleep=time.sleep,
            clock_gettime_ns=lambda clock_id: self.now_us * 1000,
        )
        self.enterContext(patch.object(run, "time", clock))
        self.enterContext(patch.object(run, "control", self.control))
        self.select("en_scroll_down")

    def select(self, name):
        self.name = name
        path = run.BANK / (name + ".wav")
        self.digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(self.digest, self.trial.manifest[name]["sha256"])
        self.request = f"{self.digest} {path.name}"
        with wave.open(str(path)) as f:
            self.assertEqual(f.getparams()[:3], (1, 2, 16000))
            # Each 16 kHz mono sample becomes three stereo PCM16 frames.
            self.consumed = f.getnframes() * 3 * 4
        self.before = dict(sha256=self.digest, edge_us=self.now_us - 2_000_000, voiced=self.voiced)
        self.after = dict(sha256=self.digest, edge_us=self.now_us + 1_250_000, voiced=self.voiced)

    @staticmethod
    def evidence(data):
        return "evidence sha256={sha256} edge_us={edge_us} voiced={voiced}".format(**data)

    def control(self, command, timeout=10):
        self.commands.append(command)
        if command == "!peer":
            return [f"uuid={self.trial.peer}"]
        if command == "!status":
            return [f"idle pos=0 total=0 mic={self.mic} speaker=48000"]
        if command == "!evidence":
            return [self.evidence(self.after if self.started.is_set() else self.before)]
        if command == "!cancel":
            if self.ignore_first_cancel and self.commands.count("!cancel") == 1:
                return ["idle"]
            self.cancelled.set()
            return ["idle"]
        self.assertEqual(command, self.request)
        self.started.set()
        if self.block:
            # A broken cancellation must fail the test, not hang the suite.
            if self.cancelled.wait(3):
                self.cancel_received.set()
            return ["queued", "started", "cancelled"]
        self.mic += self.consumed
        self.now_us += 2_000_000
        return self.notices

    def kinds(self):
        return [event["kind"] for event in self.trace]

    def reject_playback(self):
        with self.assertRaises(RuntimeError):
            self.trial.play(self.name)
        self.assertTrue(self.started.is_set())
        self.assertNotIn("played", self.kinds())

    def test_verified_playback(self):
        self.trial.play(self.name)
        self.assertEqual(self.kinds(), ["voice", "played"])
        self.assertEqual(self.trace[0]["sha256"], self.digest)
        self.assertEqual(self.trace[0]["voiced"], self.before["voiced"])
        for field, value in self.after.items():
            self.assertEqual(self.trace[-1][field], value)
        self.assertEqual(self.trace[-1]["after"][0] - self.trace[0]["before"][0], self.consumed)
        self.assertEqual(
            [c for c in self.commands if c in ("!evidence", self.request)],
            ["!evidence", self.request, "!evidence"],
        )
        self.assertFalse(self.cancelled.is_set())

    def test_guard_failure_cancels_in_progress_confirmation(self):
        self.fail_guard_during_playback()

    def test_cancel_before_accept_is_retried_until_worker_stops(self):
        self.ignore_first_cancel = True
        self.fail_guard_during_playback()
        self.assertGreaterEqual(self.commands.count("!cancel"), 2)

    def fail_guard_during_playback(self):
        self.select("en_confirm_7")
        self.block = True
        failed = threading.Event()

        def guard():
            if "voice" in self.kinds():
                self.assertTrue(self.started.wait(2), "Guard did not run during playback")
                self.assertFalse(self.cancelled.is_set())
                failed.set()
                raise RuntimeError("challenge changed during playback")

        self.trial.guard = guard
        with self.assertRaisesRegex(RuntimeError, "challenge changed during playback"):
            self.trial.play(self.name)
        self.assertTrue(failed.is_set() and self.cancelled.is_set())
        self.assertTrue(self.cancel_received.is_set(), "!cancel arrived too late to stop the worker")
        self.assertLess(self.commands.index(self.request), self.commands.index("!cancel"))
        self.assertEqual(self.kinds(), ["voice"])

    def test_already_invalid_guard_never_submits_confirmation(self):
        self.select("en_confirm_7")
        self.trial.guard = Mock(side_effect=RuntimeError("expired challenge"))
        with self.assertRaisesRegex(RuntimeError, "expired challenge"):
            self.trial.play(self.name)
        self.assertFalse(self.started.is_set())
        self.assertEqual(self.trace, [])

    def test_bad_local_pin_never_sent(self):
        self.trial.manifest[self.name]["sha256"] = "f" * 64
        with self.assertRaises(RuntimeError):
            self.trial.play(self.name)
        self.assertFalse(self.started.is_set())
        self.assertEqual(self.trace, [])

    def test_bridge_reports_wrong_clip(self):
        self.after["sha256"] = "a" * 64
        self.reject_playback()

    def test_one_missing_stereo_frame(self):
        self.consumed -= 4
        self.reject_playback()

    def test_same_clip_prior_edge_reused(self):
        self.after = dict(self.before)
        self.reject_playback()

    def test_newer_but_still_predates_request(self):
        self.after["edge_us"] = self.now_us - 1_000_000
        self.reject_playback()

    def test_edge_after_completion(self):
        self.after["edge_us"] = self.now_us + 3_000_000
        self.reject_playback()

    def test_voiced_counter_regression(self):
        self.after["voiced"] -= 1
        self.reject_playback()

    def test_incomplete_playback_notice(self):
        self.notices = ["queued", "started"]
        self.reject_playback()
        self.assertTrue(self.cancelled.is_set())

    def test_evidence_reply_is_one_complete_record(self):
        line = self.evidence(self.after)
        with patch.object(run, "control", return_value=[line]) as control:
            self.assertEqual(run.audio_evidence(), self.after)
            control.assert_called_once_with("!evidence")
        for replies in (
            [],
            [line, line],
            [line + " extra"],
            [line.replace("edge_us=", "edge_us=-")],
            [line.replace(self.digest, self.digest[:-1])],
            [line.split(" voiced")[0]],
        ):
            with self.subTest(replies=replies), patch.object(run, "control", return_value=replies):
                with self.assertRaises(RuntimeError):
                    run.audio_evidence()


if __name__ == "__main__":
    unittest.main()
