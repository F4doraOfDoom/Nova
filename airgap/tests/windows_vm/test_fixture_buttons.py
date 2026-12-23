"""Check actual practice window creation and notifications with inert Win32 calls."""

import ctypes
import unittest
from unittest.mock import Mock

from physical import LEFT_DOUBLE, classify, validate
from test_physical import simulated_fixture


class Buttons(unittest.TestCase):
    def setUp(self):
        module, self.practice = simulated_fixture()
        self.module = module
        user = module.user
        user.LoadCursorW.return_value = 30
        module.kernel.GetModuleHandleW.return_value = 40
        user.CreateWindowExW.side_effect = range(1000, 1006)
        self.practice.record = Mock()
        self.practice.handles.clear()
        self.practice.rects.clear()
        self.practice.active = False

        def read_rect(hwnd, output):
            call = user.CreateWindowExW.call_args_list[hwnd - 1000].args
            x, y, width, height = call[4:8]
            r = ctypes.cast(output, module.R).contents
            r.left, r.top, r.right, r.bottom = x, y, x + width, y + height
            return 1

        user.GetWindowRect.side_effect = read_rect
        # Exercise the real creation code. simulated_fixture stubs create()
        # for its message-loop tests.
        module.Practice.create(self.practice)

    def test_stock_push_buttons_expose_exact_unique_captions_and_geometry(self):
        calls = self.module.user.CreateWindowExW.call_args_list
        buttons = [call.args for call in calls if call.args[1] == "BUTTON"]
        self.assertEqual([args[2] for args in buttons], ["Save", "New Chat"])
        self.assertEqual([args[9] for args in buttons], [103, 104])
        for args in buttons:
            self.assertEqual(args[8], self.practice.root)
            self.assertEqual(args[3], 0x50014000)  # child, visible, tab stop, notify, push button
        self.assertEqual(self.practice.rects["save"], [117, 632, 367, 694])
        self.assertEqual(self.practice.rects["new_chat"], [392, 632, 642, 694])
        self.practice.record.assert_called_once_with("ready")

    def test_click_requires_both_child_and_id_and_double_input_is_rejected(self):
        root = self.practice.root
        for name, code in (("save", 103), ("new_chat", 104)):
            child = self.practice.handles[name]
            self.practice.record.reset_mock()
            self.practice.window_proc(root, 0x111, 207 - code, child)
            self.practice.window_proc(root, 0x111, code, 0)
            self.practice.record.assert_not_called()
            self.practice.window_proc(root, 0x111, code, child)
            self.practice.record.assert_called_once_with(name)
            events = [
                dict(n=1, target=name, kind="left_down"),
                dict(n=2, target=name, kind="left_up"),
            ]
            self.assertTrue(validate(events, name, final=True))
            events.append(dict(n=3, target=name, kind=classify(LEFT_DOUBLE, 1, 0, False)))
            with self.assertRaises(RuntimeError):
                validate(events, name, final=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
