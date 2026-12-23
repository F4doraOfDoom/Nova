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

from evidence import Record, effect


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
    module.os = Mock()
    module.os._exit.side_effect = SystemExit
    module.user.GetSystemMetrics.side_effect = (1280, 800)
    practice = module.Practice()
    practice.root = 10
    practice.handles = {key: i for i, key in enumerate(module.IDS, 11)}
    practice.rects = {key: [i * 20, 20, i * 20 + 10, 30] for key, i in practice.handles.items()}
    practice.active = True
    practice.create = Mock()
    return module, practice


def queue(module, messages):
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


class Fixture(unittest.TestCase):
    def test_only_own_queue_and_button_notifications(self):
        module, practice = simulated_fixture()
        practice.record = Mock()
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

        queue(module, messages)
        out = io.StringIO()
        with patch.object(sys, "path", sys.path.copy()), contextlib.redirect_stdout(out):
            practice.run()
            practice.window_proc(10, 0x111, 103 | (5 << 16), 13)  # BN_DOUBLECLICKED
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertTrue(
            all(
                set(row) == {"event", "raw", "observed"} and row["observed"] > 0 and row["event"] == "input"
                for row in rows
            )
        )
        raw = [row["raw"] for row in rows]
        self.assertEqual([row["n"] for row in raw], list(range(1, 7)))
        self.assertTrue(validate(raw[:3], "first", "x", final=True))
        self.assertTrue(validate(raw[3:5], "tab", final=True))
        self.assertEqual(raw[-1], dict(n=6, kind="double", target="save"))
        module.user.SetFocus.assert_called_once_with(12)

    def test_reactivate_previous_child(self):
        module, practice = simulated_fixture()
        practice.record = Mock()
        practice.last_focus = "second"
        practice.window_proc(10, 6, 0, 0)
        module.user.SetFocus.assert_not_called()
        practice.window_proc(10, 6, 1, 0)
        module.user.SetFocus.assert_called_once_with(12)

    def test_supervisor_cannot_supply_actions(self):
        module, practice = simulated_fixture()
        for command in (b"h", b"\t", b"\r", b"1"):
            module.os.read.side_effect = [command]
            with self.subTest(command=command), self.assertRaises(SystemExit):
                module.monitor_parent(practice)
            module.os._exit.assert_called_with(2)
        module.user.PostMessageW.assert_not_called()
        module.os.read.side_effect = [b"R", b"R"]
        with self.assertRaises(SystemExit):
            module.monitor_parent(practice)
        module.os._exit.assert_called_with(2)
        module.user.PostMessageW.assert_called_once_with(practice.root, module.SHIFT_FIELD, 0, 0)
        module.user.SendMessageW.assert_not_called()


class Observations(unittest.TestCase):
    def setUp(self):
        self.module, self.practice = simulated_fixture()
        self.user = self.module.user
        self.user.GetForegroundWindow.return_value = self.practice.root
        self.user.GetFocus.return_value = self.practice.handles["first"]
        self.user.SendMessageW.return_value = 0
        self.text = {self.practice.handles[key]: "" for key in ("first", "second")}
        self.module.read_edit = self.text.__getitem__
        self.out = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.practice.record("ready")

    def notify(self, key, code):
        wp = self.module.IDS[key] | (code << 16)
        self.practice.window_proc(self.practice.root, 0x111, wp, self.practice.handles[key])

    def observations(self):
        record = Record({})
        record.frame = (1280, 800)
        inputs = []
        for line in self.out.getvalue().splitlines():
            row = json.loads(line)
            if row["event"] == "input":
                inputs.append(row["raw"])
            else:
                record.update(row)
        return record.fixture[0], record.fixture[1:], inputs

    def test_repeated_letters_and_duplicate_edit_notifications(self):
        target = self.practice.handles["first"]
        messages = (
            (target, msg, value)
            for c in "hello"
            for msg, value in ((KEY_DOWN, PACKET), (CHAR, ord(c)), (KEY_UP, PACKET))
        )

        def dispatch(pointer):
            msg = pointer._obj
            if msg.message == CHAR:
                self.text[target] += chr(msg.wParam)
                self.notify("first", 0x400)  # EN_UPDATE already sees the new text
                self.notify("first", 0x300)  # EN_CHANGE, then the loop samples again

        queue(self.module, messages)
        self.user.DispatchMessageW.side_effect = dispatch
        with patch.object(sys, "path", sys.path.copy()):
            self.practice.run()
        before, rows, raw = self.observations()
        self.assertEqual([r["first"] for r in rows], ["h", "he", "hel", "hell", "hello"])
        self.assertTrue(effect(before, rows, "first", "hello"))
        self.assertEqual([r["n"] for r in raw], list(range(1, 16)))
        self.assertTrue(validate(raw, "first", "hello", final=True))
        self.user.SetFocus.assert_not_called()
        self.user.PostMessageW.assert_not_called()
        for args, _ in self.user.SendMessageW.call_args_list:
            self.assertEqual(args, (self.practice.handles["scroll"], 0xCE, 0, 0))

    def test_unchanged_editor_cannot_mask_transient_wrong_target(self):
        for value in ("ש", ""):
            self.text[self.practice.handles["second"]] = value
            self.notify("first", 0x300)
        self.text[self.practice.handles["first"]] = "h"
        self.notify("first", 0x300)
        self.notify("first", 0x300)
        before, rows, _ = self.observations()
        self.assertEqual([r["event"] for r in rows], ["second", "second", "first"])
        self.assertTrue(effect(before, rows[-1:], "first", "h"))
        with self.assertRaises(RuntimeError):
            effect(before, rows, "first", "h")

    def test_unchanged_text_cannot_mask_extra_input(self):
        queue(self.module, iter([(11, KEY_DOWN, PACKET), (11, CHAR, ord("h")), (11, KEY_UP, PACKET)] * 2))
        self.user.DispatchMessageW.side_effect = lambda _: self.notify("first", 0x300)
        with patch.object(sys, "path", sys.path.copy()):
            self.practice.run()
        _, rows, raw = self.observations()
        self.assertEqual(rows, [])
        self.assertEqual(len(raw), 6)
        with self.assertRaises(RuntimeError):
            validate(raw, "first", "h", final=True)

    def test_each_native_click_counts_even_without_state_change(self):
        self.user.GetFocus.return_value = self.practice.handles["save"]
        self.practice.record()
        self.notify("save", 0)
        self.notify("save", 0)
        before, rows, _ = self.observations()
        self.assertEqual([r["save"] for r in rows], [0, 1, 2])
        self.assertTrue(effect(before, rows[:-1], "save"))
        with self.assertRaises(RuntimeError):
            effect(before, rows, "save")


if __name__ == "__main__":
    unittest.main()
