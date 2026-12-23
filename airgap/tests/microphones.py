"""Meeting input selection, fake driver faults, and level-only preview. No real devices."""

import json
import tempfile
import threading
import time
import unittest
import wave
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()

from offline import UserError
from offline import meeting_audio as audio
from offline import microphones as mics

stats = dict(suite="microphones", opens=0, reads=0, checks=0)


def endpoint(index, name, api=1, rate=48000, channels=1):
    return dict(index=index, name=name, hostapi=api, default_samplerate=rate, max_input_channels=channels)


class Device:
    def __init__(self):
        self.rows = [
            endpoint(0, "Microsoft Sound Mapper - Input", 0),
            endpoint(1, "USB microphone", 0),
            endpoint(2, "USB microphone"),
            endpoint(3, "מיקרופון חיצוני", rate=44100),
            endpoint(4, "Speakers", channels=0),
            endpoint(5, "Broken rate", rate=0),
            endpoint(6, "Primary Sound Capture Driver", 2),
        ]
        self.options = []
        self.closes = self.steps = self.default = 0
        self.hook = lambda: None
        self.closed = threading.Event()

    def query_hostapis(self):
        return [
            dict(name="MME"),
            dict(name="Windows WASAPI", default_input_device=2),
            dict(name="Windows DirectSound"),
        ]

    def query_devices(self, device=None, kind=None):
        if kind is None:
            return self.rows
        return self.rows[self.default if device is None else device]

    def RawInputStream(self, **options):
        self.options.append(options)
        stats["opens"] += 1
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closes += 1
        self.closed.set()

    def read(self, size):
        self.steps += 1
        stats["reads"] += 1
        self.hook()
        return (b"\x00\x40" * (size // 2) + b"\x00\xc0" * (size // 2)), False


class Inputs(unittest.TestCase):
    def setUp(self):
        self.device = Device()
        self.cancel = threading.Event()
        self.ctrl = audio.Controls()
        self.events = []
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve() / "test.wav"

    def publish(self, kind, value):
        self.events.append((kind, value))

    def capture(self, publish=None):
        return audio.capture(
            self.path,
            self.ctrl,
            self.cancel,
            publish or self.publish,
            device=self.device,
            decode=lambda *_: "ok",
        )

    def partial(self, n):
        with wave.open(str(self.path), "rb") as wav:
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.getnframes(), n * 1600)
            self.assertEqual(wav.readframes(16000), (b"\x00\x40" * 800 + b"\x00\xc0" * 800) * n)

    def test_cache_refresh_and_concurrent_desktop(self):
        calls = []

        def pause():
            calls.append(("terminate", threading.get_ident()))
            self.device._initialized -= 1

        def restart():
            calls.append(("initialize", threading.get_ident()))
            self.device._initialized += 1
            self.device.rows[3]["name"] = "Hot plug"

        self.device._initialized = 1
        self.device._terminate = pause
        self.device._initialize = restart

        def desktop():
            with self.assertRaises(UserError):
                mics.enumerate_inputs(device=self.device)
            with self.assertRaises(UserError):
                self.capture()
            self.assertFalse(self.path.exists())

        mics.audio_session(mics.audio_session(desktop))()
        self.assertFalse(calls)
        for _ in range(2):
            self.assertEqual(mics.enumerate_inputs(device=self.device)[1].name, "Hot plug")
        self.assertEqual([a for a, _ in calls], ["terminate", "initialize"] * 2)
        self.assertEqual(len({i for _, i in calls}), 1)
        self.assertEqual(self.device._initialized, 1)
        self.assertFalse(self.device.options)

    def test_stalled_refresh_keeps_exclusivity_after_timeout(self):
        entered = threading.Event()
        release = threading.Event()

        def stalled():
            entered.set()
            release.wait(3)
            self.device._initialized = 0

        self.device._initialized = 1
        self.device._terminate = stalled
        self.device._initialize = lambda: setattr(self.device, "_initialized", 1)
        try:
            with patch.object(mics, "OPEN_TIMEOUT", 0.2), self.assertRaisesRegex(UserError, "responding"):
                mics.enumerate_inputs(device=self.device)
            self.assertTrue(entered.is_set())
            with self.assertRaises(UserError):
                mics.audio_session(lambda: self.fail("unsafe overlap"))()
            with self.assertRaises(UserError):
                self.capture()
            self.assertFalse(self.device.options or self.path.exists())
        finally:
            release.set()
        self.assertTrue(mics.enumerate_inputs(device=self.device))

    def test_failed_restart_recovers_without_duplicate_teardown(self):
        calls = []
        self.device._initialized = 1

        def terminate():
            calls.append("terminate")
            self.device._initialized -= 1

        def initialize():
            calls.append("initialize")
            if len(calls) == 2:
                raise RuntimeError("no device yet")
            self.device._initialized += 1

        self.device._terminate = terminate
        self.device._initialize = initialize
        with self.assertRaises(UserError):
            mics.enumerate_inputs(device=self.device)
        self.assertTrue(mics.enumerate_inputs(device=self.device))
        self.assertEqual(calls, ["terminate", "initialize", "initialize"])
        self.assertEqual(self.device._initialized, 1)

    def test_hidden_backends_and_unique_truncation(self):
        self.device.query_hostapis = lambda: [
            dict(name="MME"),
            dict(name="Windows WASAPI", default_input_device=2),
            dict(name="Windows DirectSound"),
            dict(name="Windows WDM-KS"),
        ]
        long = "Wireless conference microphone base station"
        self.device.rows.extend([endpoint(7, "Kernel only", 3), endpoint(8, long[:31], 0), endpoint(9, long)])
        self.assertEqual({m.index for m in mics.enumerate_inputs(device=self.device)}, {2, 3, 9})
        self.device.rows.append(endpoint(10, long + " 2"))
        self.assertEqual({m.index for m in mics.enumerate_inputs(device=self.device)}, {2, 3, 8, 9, 10})

    def test_rematch_unique_only(self):
        before = mics.enumerate_inputs(device=self.device)[1]
        self.device.rows[3]["name"] = "New device"
        self.device.rows.append(endpoint(7, before.name, rate=before.rate))
        after = mics.enumerate_inputs(device=self.device)
        self.assertEqual(mics.rematch(before, after).index, 7)
        self.device.rows.append(endpoint(8, before.name, rate=before.rate))
        twins = mics.enumerate_inputs(device=self.device)
        self.assertIsNone(mics.rematch(before, twins))
        self.assertIsNone(mics.rematch(twins[-1], after))

    def test_wasapi_shared_conversion(self):
        self.device.WasapiSettings = lambda **kwargs: kwargs
        self.device.hook = self.cancel.set
        mics.preview(None, self.cancel, self.publish, device=self.device)
        self.assertEqual(self.device.options[0]["extra_settings"], dict(auto_convert=True))

    def test_clean_level_and_peak(self):
        silence = mics.level(b"\x00\x40" * 1600)
        self.assertLess(silence, -60)
        self.assertFalse(silence.clipped)
        peak = mics.level(b"\xff\x7f" + bytes(3198))
        self.assertTrue(peak.clipped)
        self.assertLess(peak, -30)
        self.assertTrue(mics.level(b"\x00\x80" + bytes(3198)).clipped)

    def test_overflow_and_repeated_dropouts(self):
        original = self.device.read

        def read(size):
            data, _ = original(size)
            if self.device.steps == 8:
                self.ctrl.stop()
            return data, self.device.steps in dropped

        self.device.read = read
        dropped = {4}
        result = self.capture()
        self.assertEqual((result.segments, result.gaps, result.dropouts), (2, 0, 1))
        self.assertIn(("dropout", 1), self.events)
        self.partial(7)
        for dropped in ({2, 3, 4}, {2, 4, 6}):
            self.path.unlink()
            self.ctrl = audio.Controls()
            self.device.steps = 0
            self.events.clear()
            with self.assertRaisesRegex(UserError, "dropp"):
                self.capture()
            self.partial(max(dropped))
            self.assertIn(("dropout", 3), self.events)

    def test_open_failure_removes_only_new_empty_file(self):
        self.device.RawInputStream = lambda **_: (_ for _ in ()).throw(OSError("driver"))
        with self.assertRaisesRegex(UserError, "privacy"):
            self.capture()
        self.assertFalse(self.path.exists())
        self.ctrl = audio.Controls()
        self.path.touch()
        with self.assertRaises(UserError):
            self.capture()
        self.assertTrue(self.path.exists())

    def test_slow_release_succeeds(self):
        def action():
            if self.device.steps == 3:
                self.ctrl.stop()
                time.sleep(0.55)

        self.device.hook = action
        self.capture()
        self.assertTrue(self.device.closed.is_set())
        self.partial(2)

    def test_windows_aliases_and_duplicate_names(self):
        inputs = mics.enumerate_inputs(device=self.device)
        self.assertEqual([m.index for m in inputs], [2, 3])
        self.assertTrue(inputs[0].default)
        self.assertIn("מיקרופון", inputs[1].label)
        with self.assertRaises(FrozenInstanceError):
            inputs[0].index = 1
        self.device.rows.append(endpoint(7, "USB microphone"))
        ambiguous = mics.enumerate_inputs(device=self.device)
        self.assertEqual({m.index for m in ambiguous}, {1, 2, 3, 7})
        self.assertEqual(len({m.label for m in ambiguous}), 4)
        self.device.rows.clear()
        self.assertEqual(mics.enumerate_inputs(device=self.device), [])
        self.assertFalse(self.device.options)

    def test_no_default_still_allows_selection(self):
        self.device.default = 999
        self.device.query_hostapis = lambda: [
            dict(name="MME"),
            dict(name="Windows WASAPI"),
            dict(name="Windows DirectSound"),
        ]
        selected = next(m for m in mics.enumerate_inputs(device=self.device) if m.index == 3)
        self.assertFalse(selected.default)
        mics.preview(selected, self.cancel, self.publish, device=self.device)
        self.assertEqual(len(self.events), 100)
        self.assertEqual(
            self.device.options, [dict(device=3, channels=1, samplerate=44100, blocksize=4410, dtype="int16")]
        )
        for kind, level in self.events:
            self.assertEqual(kind, "level")
            self.assertAlmostEqual(level, -6.0206, places=4)
        self.assertEqual(self.device.closes, 1)
        self.assertFalse(list(self.path.parent.iterdir()))

    def test_cancel_before_and_during_preview(self):
        self.cancel.set()
        mics.preview(None, self.cancel, self.publish, device=self.device)
        self.assertFalse(self.device.options)
        self.cancel.clear()
        self.device.hook = self.cancel.set
        mics.preview(None, self.cancel, self.publish, device=self.device)
        self.assertFalse(self.events)
        self.assertEqual(self.device.closes, 1)

    def test_reject_reused_index_before_creating_file(self):
        self.ctrl.microphone = mics.enumerate_inputs(device=self.device)[1]
        for key, value in (
            ("name", "Other"),
            ("hostapi", 0),
            ("default_samplerate", 8000),
            ("max_input_channels", 0),
            ("index", 5),
        ):
            with self.subTest(key=key), patch.dict(self.device.rows[3], {key: value}):
                with self.assertRaises(UserError):
                    self.capture()
                self.assertFalse(self.path.exists())
                self.assertFalse(self.device.options)

    def test_default_is_pinned_across_resume(self):
        def hook():
            if self.device.steps == 4:
                self.ctrl.change()
                self.device.default = 3
            if self.device.steps == 6:
                self.ctrl.stop()

        self.device.hook = hook
        self.capture(lambda k, v: self.ctrl.change() if k == "paused" else None)
        self.assertEqual([o["device"] for o in self.device.options], [2, 2])
        self.assertEqual(self.device.closes, 2)
        self.partial(4)

    def test_removed_device_on_resume_keeps_wav(self):
        self.ctrl.microphone = mics.enumerate_inputs(device=self.device)[1]

        def publish(kind, _):
            if kind == "tick" and self.device.steps == 3:
                self.ctrl.change()
            if kind == "paused":
                self.device.rows[3]["name"] = "Another input"
                self.ctrl.change()
            if self.device.steps > 6:
                self.ctrl.stop()

        with self.assertRaises(UserError):
            self.capture(publish)
        self.assertEqual(len(self.device.options), 1)
        self.partial(3)

    def test_hung_native_read_cannot_hold_wav_open(self):
        release = threading.Event()

        def hook():
            if self.device.steps == 4:
                self.ctrl.stop()
                release.wait(4)

        self.device.hook = hook
        start_time = time.monotonic()
        try:
            with patch.object(mics, "CLOSE_TIMEOUT", 0.12), self.assertRaisesRegex(UserError, "still closing"):
                self.capture()
            with self.assertRaisesRegex(UserError, "still closing"):
                mics.preview(None, self.cancel, self.publish, device=self.device)
            with self.assertRaises(UserError):
                mics.enumerate_inputs(device=self.device)
            with self.assertRaises(UserError):
                mics.audio_session(lambda: self.fail("unsafe overlap"))()
            self.assertLess(time.monotonic() - start_time, 1.5)
            self.partial(3)
        finally:
            release.set()
            self.assertTrue(self.device.closed.wait(1))

    def test_disconnected_or_stalled_device(self):
        self.device.read_available = 0
        for active in (False, True):
            self.device.active = active
            with self.subTest(active=active), patch.object(mics, "READ_TIMEOUT", 0.08):
                with self.assertRaises(UserError):
                    mics.preview(None, self.cancel, self.publish, device=self.device)
                self.assertFalse(self.events)
        self.assertEqual(self.device.closes, 2)
        self.assertEqual(self.device.steps, 0)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    stats.update(checks=result.testsRun, failures=len(result.errors) + len(result.failures))
    print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)
    raise SystemExit(int(not result.wasSuccessful()))
