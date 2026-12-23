"""Replay synthetic Win32 messages with no real desktop, device or socket."""

import contextlib
import ctypes
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from physical import (
    CHAR,
    KEY_DOWN,
    KEY_UP,
    LEFT_DOUBLE,
    LEFT_DOWN,
    LEFT_UP,
    PACKET,
    TAB,
    WHEEL,
    classify,
    validate,
)


def stream(target, *kinds):
    return [dict(n=n, target=target, kind=kind) for n, kind in enumerate(kinds, 8)]


class Inputs(unittest.TestCase):
    def test_no_input(self):
        self.assertTrue(validate([], "none", final=True))
        self.assertIsNone(classify(0x200, 0, 0, False))  # mouse move
        for msg in (KEY_DOWN, KEY_UP, CHAR, 0x104, 0x109, LEFT_DOWN, 0x204, WHEEL, 0x302):
            with self.subTest(msg=msg), self.assertRaises(RuntimeError):
                validate(stream("first", classify(msg, 13, 1, False)), "none")

    def test_one_wheel_event(self):
        for direction, delta in (("up", 360), ("down", -360)):
            wp = (delta & 0xFFFF) << 16
            valid = classify(WHEEL, wp, 0, False)
            self.assertTrue(validate(stream("scroll", valid), "scroll", direction, final=True))
            for bad in (
                stream("first", valid),
                stream("scroll", valid, valid),
                stream("scroll", classify(WHEEL, -wp, 0, False)),
                stream("scroll", classify(WHEEL, wp | 8, 0, False)),  # Ctrl+wheel
                stream("scroll", classify(WHEEL, 120 << 16, 0, False)),
                stream("scroll", classify(0x20E, wp, 0, False)),  # horizontal
            ):
                with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                    validate(bad, "scroll", direction)

    def test_buttons(self):
        down = classify(LEFT_DOWN, 1, 0, False)
        up = classify(LEFT_UP, 0, 0, False)
        double = classify(LEFT_DOUBLE, 1, 0, False)
        self.assertEqual(double, "double")
        for target in ("save", "new_chat"):
            self.assertFalse(validate(stream(target, down), target))
            self.assertTrue(validate(stream(target, down, up), target, final=True))
            for bad in (
                stream(target, down, up, double, up),
                stream(target, down, up, down, up),
                stream(target, down, up, "double"),
                stream(target, classify(LEFT_DOWN, 5, 0, False), up),
                stream("first", down, up),
                stream(target, up),
            ):
                with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                    validate(bad, target)

    def test_plain_tab_only(self):
        down = classify(KEY_DOWN, TAB, 1, False)
        up = classify(KEY_UP, TAB, 0xC0000001, False)
        for target in ("first", "second"):
            rows = stream("first", down, up)
            rows[1]["target"] = target
            self.assertTrue(validate(rows, "tab", final=True))
        for bad in (
            stream("first", classify(KEY_DOWN, TAB, 1, True), up),
            stream("first", classify(KEY_DOWN, 16, 1, False), down, up),
            stream("first", classify(KEY_DOWN, TAB, 2, False), up),
            stream("first", classify(KEY_DOWN, TAB, 0x40000001, False), up),
            stream("second", down, up),
            stream("first", down, up, down, up),
        ):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                validate(bad, "tab")

    def test_two_languages_and_posted_characters(self):
        for target, text in (("first", "hello"), ("second", "שלום")):
            down = classify(KEY_DOWN, PACKET | (ord(text[0]) << 16), 1, False)
            up = classify(KEY_UP, PACKET, 0xC0000001, False)
            char = classify(CHAR, ord(text[0]), 1, False)
            self.assertEqual((down, up, char), ("packet_down", "packet_up", "char"))
            for cycle in ((down, char, up), (down, up, char)):
                rows = stream(target, *(cycle * len(text)))
                for end in range(len(rows)):
                    self.assertFalse(validate(rows[:end], target, text))
                    with self.assertRaises(RuntimeError):
                        validate(rows[:end], target, text, final=True)
                self.assertTrue(validate(rows, target, text, final=True))

    def test_hidden_enter_or_extra_input(self):
        packet = ("packet_down", "char", "packet_up")
        for bad in (
            stream("first", *packet, classify(KEY_DOWN, 13, 1, False)),
            stream("first", *packet, classify(CHAR, 13, 1, False)),
            stream("first", "packet_down", classify(CHAR, 13, 1, False), "packet_up"),
            stream("first", *packet, *packet),
            stream("first", "packet_up", "char", "packet_down"),
            stream("second", *packet),
        ):
            with self.subTest(bad=bad), self.assertRaises(RuntimeError):
                validate(bad, "first", "h")

    def test_sequence_or_schema_fault(self):
        for patch_row in (dict(n=8), dict(n=10), dict(n=True), dict(text="x")):
            rows = stream("first", "tab_down", "tab_up")
            rows[-1].update(patch_row)
            with self.subTest(patch_row=patch_row), self.assertRaises(RuntimeError):
                validate(rows, "tab")


def simulated_fixture():
    # Load the actual loop with all Windows DLL calls replaced before import.
    spec = importlib.util.spec_from_file_location("practice_test", Path(__file__).with_name("fixture.py"))
    module = importlib.util.module_from_spec(spec)
    with (
        patch.object(ctypes, "WinDLL", create=True),
        patch.object(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE, create=True),
    ):
        spec.loader.exec_module(module)
    practice = module.Practice.__new__(module.Practice)
    practice.root = 10
    practice.handles = {"first": 11, "second": 12, "save": 13}
    practice.active = True
    practice.input_number = 0
    practice.create = Mock()
    practice.record = Mock()
    return module, practice


class Fixture(unittest.TestCase):
    def test_only_own_queue_and_button_notifications(self):
        module, practice = simulated_fixture()
        messages = iter(
            [
                (99, KEY_DOWN, 13),  # unknown destination
                (11, KEY_DOWN, PACKET | (ord("x") << 16)),
                (11, CHAR, ord("x")),
                (11, KEY_UP, PACKET),
                (11, KEY_DOWN, TAB),
                (12, KEY_UP, TAB),
            ]
        )

        def get_message(pointer, *_):
            row = next(messages, None)
            if row is None:
                return 0
            message = pointer._obj
            # ctypes accepts arbitrary Python attributes. Write the real SDK
            # field by offset, so a misspelled attribute cannot forge test data.
            ctypes.c_void_p.from_address(ctypes.addressof(message)).value = row[0]
            message.message, message.wParam = row[1:]
            message.lParam = 1
            return 1

        module.user.GetMessageW.side_effect = get_message
        module.user.GetFocus.return_value = 11
        module.user.GetKeyState.return_value = 0
        out = io.StringIO()
        with patch.object(sys, "path", sys.path.copy()), contextlib.redirect_stdout(out):
            practice.run()
            practice.window_proc(10, 0x111, 103 | (5 << 16), 13)  # BN_DOUBLECLICKED
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertTrue(all(set(row) == {"event", "raw", "observed"} and row["observed"] > 0 and row["event"] == "input" for row in rows))
        raw = [row["raw"] for row in rows]
        self.assertEqual([row["n"] for row in raw], list(range(1, 7)))
        self.assertTrue(validate(raw[:3], "first", "x", final=True))
        self.assertTrue(validate(raw[3:5], "tab", final=True))
        self.assertEqual(raw[-1], dict(n=6, kind="double", target="save"))
        module.user.SetFocus.assert_called_once_with(12)

    def test_reactivate_previous_child(self):
        module, practice = simulated_fixture()
        practice.last_focus = "second"
        practice.window_proc(10, 6, 0, 0)
        module.user.SetFocus.assert_not_called()
        practice.window_proc(10, 6, 1, 0)
        module.user.SetFocus.assert_called_once_with(12)


if __name__ == "__main__":
    unittest.main()
