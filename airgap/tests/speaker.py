"""Portable fake Windows COM objects. No device enumeration or real system calls."""

import ctypes as c
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import start

start.prepare()

from offline import UserError, speaker

P, INT, U = c.c_void_p, c.c_int32, c.c_uint32
OUT = c.POINTER(P)
CALL = getattr(c, "WINFUNCTYPE", c.CFUNCTYPE)
ID = "opaque-{A}.בדיקה"


class FakeAudio:
    """Exercise actual pointer indirection, slot numbers, output parameters and cleanup."""

    def __init__(self):
        self.keep = []
        self.calls = []
        self.refs = []
        self.released = []
        self.allocated = []
        self.freed = []
        self.fail = {}
        self.cancel = Event()
        self.cancel_after = None
        self.defaults = [ID] * 6
        self.state = 1
        self.writes = []
        self.muted = False
        self.readback = None
        self.ole = SimpleNamespace(
            CoInitializeEx=CALL(INT, P, U)(self.initialize),
            CoUninitialize=CALL(None)(lambda: self.calls.append("uninit")),
            CoCreateInstance=CALL(INT, P, P, U, P, OUT)(self.create),
            CoTaskMemFree=CALL(None, P)(self.freed.append),
        )
        self.enum = self.interface({4: (self.default, INT, INT, OUT)})
        self.device = self.interface(
            {3: (self.activate, P, U, P, OUT), 5: (self.identity, OUT), 6: (self.status, c.POINTER(U))}
        )
        self.volume = self.interface({14: (self.write, INT, P), 15: (self.read, c.POINTER(INT))})

    def interface(self, slots):
        table = (P * 16)()
        obj = P(c.addressof(table))
        self.keep.extend([table, obj])
        for index, (function, *types) in {2: (self.release,), **slots}.items():
            callback = CALL(INT, P, *types)(function)
            self.keep.append(callback)
            table[index] = c.cast(callback, P)
        return c.addressof(obj)

    def initialize(self, reserved, mode):
        self.calls.append(("init", mode))
        return self.fail.get(f"init{mode}", 0)

    def release(self, obj):
        self.released.append(obj)
        return 0

    def acquire(self, name, address, out):
        if name in self.fail:
            return self.fail[name]
        self.refs.append(address)
        out[0] = address
        return 0

    def create(self, clsid, outer, context, iid, out):
        self.calls.append(("create", c.string_at(clsid, 16), outer, context, c.string_at(iid, 16)))
        return self.acquire("create", self.enum, out)

    def default(self, obj, direction, role, out):
        self.calls.append(("default", obj, direction, role))
        return self.acquire("default", self.device, out)

    def status(self, obj, out):
        out[0] = self.state
        return self.fail.get("status", 0)

    def identity(self, obj, out):
        if "id" in self.fail:
            return self.fail["id"]
        index = len(self.allocated)
        if index >= len(self.defaults):
            return -1
        value = c.create_unicode_buffer(self.defaults[index])
        self.keep.append(value)
        self.allocated.append(c.addressof(value))
        out[0] = c.addressof(value)
        if self.cancel_after == index + 1:
            self.cancel.set()
        return 0

    def activate(self, obj, iid, context, params, out):
        self.calls.append(("activate", obj, c.string_at(iid, 16), context, params))
        return self.acquire("activate", self.volume, out)

    def write(self, obj, state, context):
        self.writes.append((obj, state, context))
        if "write" in self.fail:
            return self.fail["write"]
        same = self.muted == state
        self.muted = state
        return int(same)

    def read(self, obj, out):
        self.calls.append(("read", obj))
        out[0] = self.muted if self.readback is None else self.readback
        return self.fail.get("read", 0)


class SpeakerTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeAudio()
        # Always replace the loader before emulating win32, even on a Windows host.
        for replacement in (
            patch.object(c, "WinDLL", return_value=self.fake.ole, create=True),
            patch.object(c, "WINFUNCTYPE", CALL, create=True),
            patch.object(speaker, "sys", SimpleNamespace(platform="win32")),
        ):
            replacement.start()
            self.addCleanup(replacement.stop)

    def tearDown(self):
        self.assertEqual(self.fake.allocated, self.fake.freed)
        self.assertCountEqual(self.fake.refs, self.fake.released)
        for call in self.fake.calls:
            if call[0] == "default":
                self.assertEqual(call[2], 0)  # render only
                self.assertIn(call[3], (0, 1))  # console and media

    def apply(self, mute=True):
        speaker.set_mute(ID, mute, self.fake.cancel)

    def test_snapshot_only(self):
        fake = self.fake
        self.assertEqual(speaker.endpoint(), ID)
        self.assertEqual(
            fake.calls,
            [
                ("init", 0),
                (
                    "create",
                    UUID("bcde0395-e52f-467c-8e3d-c4579291692e").bytes_le,
                    None,
                    1,
                    UUID("a95664d2-9614-4f35-a746-de8db63617e6").bytes_le,
                ),
                ("default", fake.enum, 0, 0),
                ("default", fake.enum, 0, 1),
                "uninit",
            ],
        )
        self.assertEqual(fake.writes, [])

    def test_idempotent_mute_and_unmute(self):
        fake = self.fake
        fake.defaults *= 4
        for mute in (True, True, False, False):
            self.apply(mute)
            self.assertEqual(fake.muted, mute)
        self.assertEqual(fake.writes, [(fake.volume, value, None) for value in (1, 1, 0, 0)])
        self.assertEqual(fake.calls.count(("read", fake.volume)), 4)
        self.assertEqual(
            fake.calls.count(
                ("activate", fake.device, UUID("5cdf2c82-841e-4546-9722-0cf74078229a").bytes_le, 23, None)
            ),
            4,
        )
        self.assertEqual(fake.calls.count("uninit"), 4)

    def test_sta_and_balanced_nested_init(self):
        self.fake.fail = {"init0": 0x80010106, "init2": 1}
        self.apply()
        self.assertEqual(self.fake.calls[:2], [("init", 0), ("init", 2)])
        self.assertEqual(self.fake.calls.count("uninit"), 1)
        self.assertEqual(self.fake.released, self.fake.refs[::-1])

    def test_reject_bad_inputs(self):
        for target, mute in ((None, True), ("", True), (" ", False), ("a\0b", True), (ID, "false"), (ID, 1)):
            with self.assertRaises(UserError):
                speaker.set_mute(target, mute, self.fake.cancel)
        self.assertEqual(self.fake.calls, [])

    def test_mismatched_target(self):
        with self.assertRaises(UserError):
            speaker.set_mute(ID.lower(), False, self.fake.cancel)
        self.assertFalse(self.fake.writes)

    def test_invalid_and_conflicting_defaults(self):
        self.fake.defaults = ["", ID, "other"]
        for _ in range(2):
            with self.assertRaises(UserError):
                speaker.endpoint()
        self.assertFalse(self.fake.writes)

    def test_inactive_output(self):
        self.fake.state = 8
        with self.assertRaises(UserError):
            self.apply()
        self.assertFalse(self.fake.writes)

    def test_switch_before_commit(self):
        self.fake.defaults[2:4] = ["other"] * 2
        with self.assertRaises(UserError):
            self.apply()
        self.assertFalse(self.fake.writes)

    def test_switch_after_commit_no_retry(self):
        self.fake.defaults[4:6] = ["other"] * 2
        with self.assertRaisesRegex(UserError, "verify"):
            self.apply()
        self.assertEqual(len(self.fake.writes), 1)

    def test_cancel_before_and_during_validation(self):
        self.fake.cancel.set()
        with self.assertRaises(UserError):
            self.apply()
        self.assertEqual(self.fake.calls, [])
        self.fake.cancel.clear()
        self.fake.cancel_after = 4
        with self.assertRaises(UserError):
            self.apply()
        self.assertFalse(self.fake.writes)

    def test_setup_failures_and_null_success(self):
        self.fake.defaults *= 4
        for step in ("init0", "create", "default", "status", "id", "activate"):
            self.fake.fail = {step: -1}
            with self.subTest(step=step), self.assertRaises(UserError):
                self.apply()
        self.assertEqual(self.fake.calls.count("uninit"), 5)
        for step in ("create", "default", "id", "activate"):
            self.fake.fail = {step: 0}
            with self.subTest(step=step), self.assertRaises(UserError):
                self.apply()
        self.assertFalse(self.fake.writes)

    def test_failed_writes_and_unverified_state(self):
        self.fake.defaults *= 4
        for failure, readback in (({"write": -1}, None), ({"read": -1}, None), ({}, 0), ({}, -1)):
            self.fake.fail = failure
            self.fake.readback = readback
            with self.assertRaisesRegex(UserError, "verify"):
                self.apply()
        self.assertEqual(len(self.fake.writes), 4)

    def test_no_platform_or_loader_fallback(self):
        with patch.object(speaker, "sys", SimpleNamespace(platform="other")), self.assertRaises(UserError):
            speaker.endpoint()
        with patch.object(c, "WinDLL", side_effect=OSError("secret")), self.assertRaises(UserError) as failure:
            speaker.endpoint()
        self.assertNotIn("secret", str(failure.exception))
        self.assertEqual(self.fake.calls, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
