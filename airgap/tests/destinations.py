"""Fixed Windows destinations, synthetic review and dispatch. No real app or folder is opened."""

import ctypes
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch
from uuid import UUID

import start

start.prepare()
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from offline import UserError
from offline.acceptance import decide
from offline.listener import choose
from offline.voice_commands import Command, parse

if os.name == "nt":
    from offline import desktop_voice as voice
    from offline import voice_win as win

# Expected destinations come from the supported user tasks. Do not import the
# application's names, page identifiers, grammar patterns or target tables.
TASKS = (
    ("launch", "photos", "Open the Photos app", "תפתח לי את אפליקציית התמונות"),
    ("launch", "calculator", "Open Calculator", "תפתחי את המחשבון"),
    ("launch", "notepad", "Launch Notepad", "תפתח לי את פנקס הרשימות"),
    ("open_folder", "downloads", "Open my Downloads folder", "תפתחי לי את תיקיית ההורדות"),
    ("open_folder", "pictures", "Take me to my Pictures folder", "קח אותי לתיקיית התמונות שלי"),
    ("open_folder", "documents", "Open my Documents folder", "תפתח את תיקיית המסמכים שלי"),
    ("open_folder", "music", "Show my Music folder", "פתח את תיקיית המוזיקה"),
    ("open_folder", "videos", "Open the Videos folder", "תפתחי את תיקיית הסרטונים"),
    ("open_folder", "desktop", "Open my Desktop folder", "פתח את תיקיית שולחן העבודה"),
    ("settings", "sound", "Open sound settings", "תפתחי את הגדרות השמע"),
    ("settings", "display", "Take me to display settings", "קח אותי להגדרות התצוגה"),
    ("settings", "bluetooth", "Show me Bluetooth settings", "תראה לי את הגדרות הבלוטות"),
    ("settings", "keyboard", "Open keyboard settings", "תפתח לי את הגדרות המקלדת"),
    ("settings", "text_size", "Open text size settings", "תפתחי את הגדרות גודל הטקסט"),
)
MODES = ("push", "hands", "computer", "hands_mixed", "computer_mixed")
ORIGIN = (100, 101, (-734, 410))


class Grammar(unittest.TestCase):
    def test_bilingual_destinations(self):
        for kind, value, en, he in TASKS:
            for text in (en, he):
                with self.subTest(text=text):
                    self.assertEqual(parse(text), Command(kind, value))
                    for mode in MODES:
                        for image in ("chrome.exe", "explorer.exe", "notepad.exe"):
                            self.assertEqual(decide(text, image, mode), (kind, value))
            with self.subTest(en=en, he=he):
                self.assertEqual(choose(("Nova " + en, "נובה " + he), True)[0], Command(kind, value))

    def test_conversational_and_mixed(self):
        for text, expected in (
            ("Could you please open the calculator?", ("launch", "calculator")),
            ("תפתחי לי את Notepad", ("launch", "notepad")),
            ("תפתח את תיקיית Downloads", ("open_folder", "downloads")),
            ("Please open the desktop folder", ("open_folder", "desktop")),
            ("תפתחי את הגדרות ה-Bluetooth", ("settings", "bluetooth")),
            ("Show me where to make text larger in Windows", ("settings", "text_size")),
            ("תראי לי איפה מגדילים את הטקסט בווינדוס", ("settings", "text_size")),
        ):
            with self.subTest(text=text):
                for mode in MODES:
                    self.assertEqual(decide(text, "msedge.exe", mode), expected)

    def test_existing_shortcuts_are_distinct(self):
        for text, expected in (
            ("Open my desktop", ("key", "show desktop")),
            ("תראי לי את שולחן העבודה", ("key", "show desktop")),
            ("Open settings", ("key", "settings")),
            ("Switch to Calculator", ("app", "calculator")),
            ("תעברי לפנקס הרשימות", ("app", "notepad")),
            ("Show my downloads", ("key", "open downloads")),
            ("תפתחי את ההורדות בכרום", ("key", "open downloads")),
        ):
            with self.subTest(text=text):
                self.assertEqual(decide(text, "chrome.exe", "hands"), expected)
        self.assertEqual(decide("Show my downloads", "explorer.exe", "push"), ("reject", ""))

    def test_wake_and_literal_text(self):
        for _, _, en, he in TASKS:
            for text in (en, he):
                with self.subTest(text=text):
                    for mode in ("asleep", "asleep_computer"):
                        self.assertEqual(decide(text, "notepad.exe", mode), ("reject", ""))
                    for verb in ("type", "הקלידי"):
                        self.assertEqual(parse(f'{verb} "{text}"'), Command("type", text))

    def test_corrections_and_multiple_requests(self):
        for text in (
            "Don't launch Notepad",
            "Never open Calculator",
            "Open calculator and then Notepad",
            "Open my Downloads folder or my Documents folder",
            "Open sound settings, actually display",
            "Should I open my Pictures folder?",
            "Turn Bluetooth off",
            "Open bluetooth settings and pair",
            "פתח את תיקיית המסמכים או את ההורדות",
            "אל תפתחי לי את המחשבון",
            "לא לפתוח את הגדרות השמע",
            "תפתח את הגדרות ה-Bluetooth ותכבה אותו",
            "תפתחי תיקיית תמונות בעצם מוזיקה",
            "תפתחי את Notepad ואז תדביקי",
        ):
            with self.subTest(text=text):
                for mode in MODES:
                    self.assertEqual(decide(text, "chrome.exe", mode), ("reject", ""))

    def test_no_paths_or_passthrough(self):
        for text in (
            r"Open C:\Downloads",
            r"Open my Downloads folder\Invoices",
            r"Open \\server\Documents",
            "open %USERPROFILE%/Pictures",
            "Open ../../Music",
            "open shell:Downloads",
            "open calculator.exe",
            "launch notepad report.txt",
            "Open Notepad++",
            "open calculator /?",
            "open ms-settings:bluetooth",
            "open sound settings?device=2",
            "תפתחי את תיקיית ההורדות/טיול",
            r"פתח פנקס רשימות C:\example.txt",
            "תפתחי מחשבון.exe",
            "תפתח תיקיית סרטונים של מישהו אחר",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse(text))
                self.assertEqual(decide(text, "explorer.exe", "hands"), ("reject", ""))

    def test_competing_transcripts(self):
        for en, he in (
            ("Open Calculator", "תפתח לי את פנקס הרשימות"),
            ("Open my Documents folder", "תפתחי לי את תיקיית ההורדות"),
            ("Open sound settings", "קח אותי להגדרות התצוגה"),
            ("Open my Desktop folder", "תראי לי את שולחן העבודה"),
            ("Launch Notepad", "אל תפתחי את פנקס הרשימות"),
        ):
            with self.subTest(en=en, he=he):
                self.assertIsNone(choose(("Nova " + en, "נובה " + he), True)[0])

    def test_distinct_review_labels(self):
        from offline import destinations

        labels = set()
        for kind, value, *_ in TASKS:
            label = destinations.describe(Command(kind, value))
            self.assertTrue(label.strip())
            self.assertIn(value.replace("_", " "), label.casefold().replace("_", " "))
            labels.add(label)
        self.assertEqual(len(labels), len(TASKS))

    def test_invalid_internal_destination(self):
        from offline import destinations

        deny = Mock(side_effect=AssertionError("Unexpected operating system call"))
        self.enterContext(patch.object(subprocess, "Popen", deny))
        self.enterContext(patch.object(os, "startfile", deny, create=True))
        self.enterContext(patch.object(ctypes, "WinDLL", deny, create=True))
        self.enterContext(patch.multiple(destinations, system_program=deny, folder=deny))
        self.enterContext(patch("offline.launch.start", deny))
        for kind, value in (
            ("launch", "cmd"),
            ("launch", "notepad.exe"),
            ("launch", "calculator "),
            ("launch", "downloads"),
            ("open_folder", "../music"),
            ("open_folder", "calculator"),
            ("open_folder", r"\\server\documents"),
            ("settings", "ms-settings:sound"),
            ("settings", "bluetooth?x"),
            ("settings", "display\0"),
            ("settings", ""),
            ("key", "settings"),
            ("app", "calculator"),
        ):
            with self.subTest(kind=kind, value=value):
                cmd = Command(kind, value)
                with self.assertRaises(UserError):
                    destinations.describe(cmd)
                with self.assertRaises(UserError):
                    destinations.launch(cmd, threading.Event())
        deny.assert_not_called()


# Independent Windows targets. Substitute paths containing spaces and Hebrew.
# These are synthetic return values only. No file is created or inspected.
SYSTEM = Path("X:/Fixture Windows")
LIBRARY = Path("X:/Test profile/קבצים")
PAGES = {
    "sound": "ms-settings:sound",
    "display": "ms-settings:display",
    "bluetooth": "ms-settings:bluetooth",
    "keyboard": "ms-settings:easeofaccess-keyboard",
    "text_size": "ms-settings:easeofaccess-display",
}


class Resolution(unittest.TestCase):
    def test_windows_roots_and_missing_program(self):
        from offline import destinations

        def directory(path):
            def get(buffer, count):
                self.assertGreater(count, len(path))
                buffer.value = path
                return len(path)

            return Mock(side_effect=get)

        root = "X:/Fixture Windows" if os.name == "nt" else "/synthetic/Fixture Windows"
        kernel = SimpleNamespace(
            GetSystemWindowsDirectoryW=directory(root), GetSystemDirectoryW=directory(root + "/System32")
        )
        self.enterContext(patch.object(ctypes, "WinDLL", return_value=kernel, create=True))
        exists = self.enterContext(patch.object(Path, "is_file", return_value=True))
        for name in ("calc.exe", "notepad.exe", "explorer.exe"):
            location = Path(root) if name == "explorer.exe" else Path(root) / "System32"
            self.assertEqual(destinations.system_program(name), location / name)
        exists.return_value = False
        with self.assertRaises(UserError):
            destinations.system_program("notepad.exe")
        exists.reset_mock()
        for name in ("cmd.exe", r"..\calc.exe", "explorer.exe /select,"):
            with self.assertRaises(UserError):
                destinations.system_program(name)
        exists.assert_not_called()

    def test_known_folders_no_share_probe_and_free_buffer(self):
        from offline import destinations

        ids = {
            "downloads": "374de290-123f-4565-9164-39c4925e467b",
            "pictures": "33e28130-4e1e-4676-835a-98395c3bc3bb",
            "documents": "fdd39ad0-238f-46af-adb4-6c85480369c7",
            "music": "4bd8d571-6d19-48d3-be97-422220080e43",
            "videos": "18989b1d-99b5-455b-841c-ab7c74e4ddfc",
            "desktop": "b4bfcc3a-db2c-424c-b029-7fe99a87c641",
        }
        observed = []
        result = ctypes.create_unicode_buffer(256)

        def get(guid, flags, user, output):
            self.assertTrue(flags & 0x4000)  # KF_FLAG_DONT_VERIFY
            self.assertIsNone(user)
            observed.append(str(UUID(bytes_le=ctypes.string_at(guid, 16))))
            ctypes.cast(output, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(result)
            return 0

        def local(path):
            if str(path).startswith("\\\\"):
                raise UserError("Not local")
            return Path(path)

        dll = SimpleNamespace(SHGetKnownFolderPath=Mock(side_effect=get), CoTaskMemFree=Mock())
        self.enterContext(patch.object(ctypes, "WinDLL", return_value=dll, create=True))
        self.enterContext(patch("offline.settings.local_drive", side_effect=local))
        resolve = self.enterContext(
            patch.object(Path, "resolve", autospec=True, side_effect=lambda path, **kw: path)
        )
        check = self.enterContext(patch.object(Path, "is_dir", return_value=True))
        for value, expected in ids.items():
            result.value = "X:\\Synthetic profile\\שלי\\" + value
            self.assertEqual(destinations.folder(value), Path(result.value))
            self.assertEqual(observed[-1], expected)
        resolve.reset_mock()
        check.reset_mock()
        result.value = r"\\server\share\documents"
        with self.assertRaises(UserError):
            destinations.folder("documents")
        resolve.assert_not_called()
        check.assert_not_called()
        self.assertEqual(dll.CoTaskMemFree.call_count, len(ids) + 1)
        for released in dll.CoTaskMemFree.call_args_list:
            self.assertEqual(released.args[0].value, ctypes.addressof(result))


class Targets(unittest.TestCase):
    def setUp(self):
        from offline import destinations

        self.launch = destinations.launch
        self.program = self.enterContext(
            patch.object(destinations, "system_program", side_effect=lambda name: SYSTEM / name)
        )
        self.folder = self.enterContext(
            patch.object(destinations, "folder", side_effect=lambda value: LIBRARY / value)
        )
        self.enterContext(patch("offline.launch._browser_environment", {"PATH": "X:/Wrong Directory"}))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen"))
        deny = Mock(side_effect=AssertionError("Unexpected direct Windows call"))
        self.enterContext(patch.object(os, "startfile", deny, create=True))
        self.enterContext(patch.object(ctypes, "WinDLL", deny, create=True))
        self.addCleanup(deny.assert_not_called)
        self.stop = threading.Event()

    def test_exact_target_and_argument(self):
        start_app = self.enterContext(patch("offline.launch.start"))
        for kind, value, *_ in TASKS:
            with self.subTest(kind=kind, value=value):
                self.program.reset_mock()
                self.folder.reset_mock()
                start_app.reset_mock()
                program = {"calculator": "calc.exe", "notepad": "notepad.exe"}.get(value, "explorer.exe")
                argument = (
                    str(LIBRARY / value)
                    if kind == "open_folder"
                    else {"photos": "ms-photos:", **PAGES}.get(value)
                )
                self.launch(Command(kind, value), self.stop)
                self.program.assert_called_once_with(program)
                if kind == "open_folder":
                    self.folder.assert_called_once_with(value)
                else:
                    self.folder.assert_not_called()
                start_app.assert_called_once_with(SYSTEM / program, argument, self.stop)
        self.spawn.assert_not_called()

    def test_argument_boundaries(self):
        for kind, value, executable, arguments in (
            ("launch", "notepad", "notepad.exe", []),
            ("launch", "calculator", "calc.exe", []),
            ("launch", "photos", "explorer.exe", ["ms-photos:"]),
            ("open_folder", "desktop", "explorer.exe", [str(LIBRARY / "desktop")]),
            ("settings", "sound", "explorer.exe", ["ms-settings:sound"]),
        ):
            with self.subTest(value=value):
                self.spawn.reset_mock()
                self.launch(Command(kind, value), self.stop)
                self.spawn.assert_called_once()
                invocation = self.spawn.call_args
                self.assertEqual(invocation.args, ([str(SYSTEM / executable), *arguments],))
                self.assertIs(invocation.kwargs["shell"], False)
                self.assertEqual(invocation.kwargs["cwd"], SYSTEM)

    def test_stop_precedes_resolution(self):
        start_app = self.enterContext(patch("offline.launch.start"))
        self.stop.set()
        for kind, value, *_ in TASKS:
            with self.subTest(kind=kind, value=value), self.assertRaises(UserError):
                self.launch(Command(kind, value), self.stop)
        self.folder.assert_not_called()
        self.program.assert_not_called()
        self.stop.clear()

        def cancelled_lookup(value):
            self.stop.set()
            return LIBRARY / value

        self.folder.side_effect = cancelled_lookup
        with self.assertRaises(UserError):
            self.launch(Command("open_folder", "downloads"), self.stop)
        self.folder.assert_called_once_with("downloads")
        start_app.assert_not_called()
        self.spawn.assert_not_called()

    def test_unavailable_destination_never_falls_back(self):
        start_app = self.enterContext(patch("offline.launch.start"))
        self.folder.side_effect = UserError("Folder unavailable")
        with self.assertRaises(UserError):
            self.launch(Command("open_folder", "documents"), self.stop)
        self.folder.assert_called_once_with("documents")
        self.program.side_effect = UserError("Application unavailable")
        with self.assertRaises(UserError):
            self.launch(Command("launch", "calculator"), self.stop)
        start_app.assert_not_called()
        self.spawn.assert_not_called()


@unittest.skipUnless(os.name == "nt", "Requires Windows ctypes and the packaged Desktop module")
class Dispatch(unittest.TestCase):
    def setUp(self):
        deny = Mock(side_effect=AssertionError("Unexpected native call"))
        self.enterContext(
            patch.multiple(win, **{k: deny for k, f in vars(win).items() if isinstance(f, ctypes._CFuncPtr)})
        )
        self.enterContext(patch.object(subprocess, "Popen", deny))
        self.enterContext(patch.object(os, "startfile", deny))
        self.addCleanup(deny.assert_not_called)
        self.launch = self.enterContext(patch("offline.destinations.launch"))
        self.enterContext(patch.object(voice, "layout_stamp", return_value=("main",)))
        self.enterContext(
            patch.multiple(
                win,
                stamp=lambda: ORIGIN,
                held=lambda _: False,
                visible=lambda _: True,
                identify=lambda hwnd: win.Identity(hwnd, 14, 800),
                title=lambda _: "Synthetic window",
                executable=lambda _: "chrome.exe",
                screen_rect=lambda screen: screen,
            )
        )

    def propose(self, cmd):
        desktop = SimpleNamespace(
            win=win,
            area="main",
            screen="main",
            topology=("main",),
            quick=True,
            quick_tabs=True,
            typed_only=False,
            executing=None,
            pending=None,
            execute=Mock(),
            feedback=Mock(),
            mode="ptt",
            replies=SimpleNamespace(say=Mock()),
            words=("Nova", "נובה"),
        )
        desktop.approval_text = voice.Desktop.approval_text.__get__(desktop)
        desktop.request_approval = voice.Desktop.request_approval.__get__(desktop)
        heard = SimpleNamespace(
            command=cmd, origin=ORIGIN, meter=Mock(active=False, outcome="proposal", at=1), text=""
        )
        with self.assertRaises(UserError):
            voice.Desktop.prepare(desktop, heard, cmd, from_model=True)
        self.assertIsNone(desktop.pending)
        desktop.feedback.assert_not_called()
        voice.Desktop.prepare(desktop, heard, cmd)
        desktop.execute.assert_not_called()
        self.launch.assert_not_called()
        self.assertEqual(desktop.pending.plan.command, cmd)
        prompt = desktop.feedback.call_args.args[1]
        self.assertIn("Confirm " + desktop.pending.digit, prompt)
        self.assertIn(cmd.value.replace("_", " "), prompt.casefold().replace("_", " "))
        return desktop

    def test_one_review_one_launch(self):
        for kind, value, *_ in TASKS:
            with self.subTest(kind=kind, value=value):
                cmd = Command(kind, value)
                d = self.propose(cmd)
                pending = d.pending
                reply = SimpleNamespace(
                    command=Command("confirm", pending.digit), meter=Mock(), began=2, origin=ORIGIN
                )
                voice.Desktop.route(d, reply)
                d.execute.assert_called_once_with(reply, pending.plan)
                self.assertIsNone(d.pending)
                with self.assertRaises(UserError):
                    voice.Desktop.route(d, reply)
                d.execute.assert_called_once()
                recorded = Mock()
                recorded.attach_mock(self.launch, "launch")
                cancel = threading.Event()
                win.execute(pending.plan, cancel, recorded.ack)
                self.assertEqual(recorded.mock_calls, [call.launch(cmd, cancel), call.ack()])
                self.launch.reset_mock()

    def test_stale_or_mismatched_permission(self):
        for reason in ("digit", "expired", "early", "focus", "screen", "unpainted"):
            with self.subTest(reason=reason):
                d = self.propose(Command("launch", "calculator"))
                p = d.pending
                reply = SimpleNamespace(
                    command=Command("confirm", p.digit), meter=Mock(), began=2, origin=ORIGIN
                )
                if reason == "digit":
                    reply.command = Command("confirm", "0")
                elif reason == "expired":
                    p.expires = 0
                elif reason == "early":
                    reply.began = 0
                elif reason == "focus":
                    reply.origin = (100, 102, ORIGIN[2])
                elif reason == "screen":
                    p.screen = "other"
                else:
                    p.meter.active = True
                with self.assertRaises(UserError):
                    voice.Desktop.route(d, reply)
                self.assertIsNone(d.pending)
                d.execute.assert_not_called()
                self.launch.assert_not_called()

    def test_target_change_after_review(self):
        for fn, replacement in (
            ("visible", lambda _: False),
            ("title", lambda _: "Another window"),
            ("identify", lambda hwnd: win.Identity(hwnd, 14, 801)),
            ("held", lambda vk: vk == 17),
            ("stamp", lambda: (103, 101, ORIGIN[2])),
            ("stamp", lambda: (100, 104, ORIGIN[2])),
        ):
            with self.subTest(fn=fn):
                plan = win.plan(Command("open_folder", "pictures"), ORIGIN)
                ack = Mock()
                with patch.object(win, fn, replacement), self.assertRaises(UserError):
                    win.execute(plan, threading.Event(), ack)
                self.launch.assert_not_called()
                ack.assert_not_called()

        cmd = Command("settings", "display")
        for override in ({"point": ORIGIN[2]}, {"chosen": win.Identity(102, 14, 800)}):
            with self.assertRaises(UserError):
                win.plan(cmd, ORIGIN, **override)

        # Simulate focus moving during the final destination validation.
        # The first guard sees the reviewed target. Only a recheck can catch this.
        plan = win.plan(cmd, ORIGIN)
        current = ORIGIN

        def drift(command):
            nonlocal current
            current = (100, 102, ORIGIN[2])
            return "Display settings"

        ack = Mock()
        with (
            patch.object(win, "stamp", lambda: current),
            patch("offline.destinations.describe", side_effect=drift),
            self.assertRaises(UserError),
        ):
            win.execute(plan, threading.Event(), ack)
        self.launch.assert_not_called()
        ack.assert_not_called()

    def test_stop_before_dispatch(self):
        for kind, value, *_ in TASKS:
            with self.subTest(kind=kind, value=value):
                plan = win.plan(Command(kind, value), ORIGIN)
                ack = Mock()
                cancel = threading.Event()
                cancel.set()
                with self.assertRaises(UserError):
                    win.execute(plan, cancel, ack)
                self.launch.assert_not_called()
                ack.assert_not_called()

    def test_launch_failure_has_no_ack_or_retry(self):
        cmd = Command("settings", "bluetooth")
        plan = win.plan(cmd, ORIGIN)
        cancel = threading.Event()
        self.launch.side_effect = UserError("Unavailable")
        ack = Mock()
        with self.assertRaises(UserError):
            win.execute(plan, cancel, ack)
        self.launch.assert_called_once_with(cmd, cancel)
        ack.assert_not_called()


if __name__ == "__main__":
    outcome = unittest.TextTestRunner().run(
        unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    )
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            dict(
                suite="destinations",
                checks=outcome.testsRun - len(outcome.skipped),
                skipped=len(outcome.skipped),
                failures=len(outcome.errors) + len(outcome.failures),
            )
        )
    )
    sys.exit(int(not outcome.wasSuccessful()))
