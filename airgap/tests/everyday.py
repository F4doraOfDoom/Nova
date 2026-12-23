"""Portable grammar assertions and isolated Windows plan/dispatch checks for everyday controls."""

import ctypes
import hashlib
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import start

start.prepare()
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from offline import RUNTIME, UserError
from offline.acceptance import decide
from offline.voice_commands import CHORDS, QUICK_TABS, Command

if os.name == "nt":
    from offline import desktop_voice as voice
    from offline import voice_win as win

DIGEST = "0c6b6583e7681d5fd02e7c57c8ec2f3f5307a19f37cfc325369448bdabdc02f9"
# Hand-written Windows virtual keys. Never obtain an expected chord or its scope from Nova.
SYSTEM = {
    "settings": (91, 73),
    "accessibility settings": (91, 85),
    "search": (91, 83),
    "task view": (91, 9),
    "snap left": (91, 37),
    "snap right": (91, 39),
    "move window left": (91, 16, 37),
    "move window right": (91, 16, 39),
    "volume up": (175,),
    "volume down": (174,),
    "mute": (173,),
    "play pause": (179,),
    "previous track": (177,),
    "next track": (176,),
    "context menu": (16, 121),
    "show desktop": (91, 68),
    "file explorer": (91, 69),
    "maximize": (),
    "minimize": (),
    "tab": (9,),
    "back tab": (16, 9),
    "home": (36,),
    "end": (35,),
    "escape": (27,),
}
BROWSER = {
    "open downloads": (17, 74),
    "history": (17, 72),
    "bookmarks": (17, 16, 79),
    "bookmark page": (17, 68),
    "new browser window": (17, 78),
    "full screen": (122,),
    "find next": (114,),
    "find previous": (16, 114),
}
FILES = {
    "rename": (113,),
    "go up": (18, 38),
    "file properties": (18, 13),
    "new folder": (17, 16, 78),
    "preview pane": (18, 80),
    "select path": (18, 68),
    "search files": (17, 69),
    "refresh folder": (116,),
    "open folder window": (17, 78),
}
EDITOR = {"save as": (), "replace": ()}
EDITOR_KEYS = {
    "notepad++.exe": {"save as": (17, 18, 83), "replace": (17, 72)},
    "notepad.exe": {"save as": (17, 16, 83), "replace": (17, 72)},
    "code.exe": {"save as": (17, 16, 83), "replace": (17, 72)},
    "code - insiders.exe": {"save as": (17, 16, 83), "replace": (17, 72)},
    "winword.exe": {"replace": (17, 72)},
}
TOGGLES = {"mute": "toggle mute", "play pause": "toggle playback"}
FIELD = {"paste": (17, 86), "copy": (17, 67), "cut": (17, 88), "undo": (17, 90)}
PDF = {"page down": (34,), "page up": (33,), "print": (17, 80), "find": (17, 70), "save": (17, 83)}
KEYS = SYSTEM | BROWSER | FILES | EDITOR | FIELD | PDF
EXTENDED = {33, 34, 35, 36, 37, 38, 39, 40, 91, 173, 174, 175, 176, 177, 179}
TERMINALS = (
    "cmd.exe",
    "pwsh.exe",
    "powershell.exe",
    "windowsterminal.exe",
    "conhost.exe",
    "mintty.exe",
    "windowsterminalpreview.exe",
    "openconsole.exe",
    "putty.exe",
    "wezterm-gui.exe",
)
ORIGIN = (51, 52, (-650, 842))


def contexts():
    for image, mapping in (
        ("spotify.exe", SYSTEM),
        ("msedge.exe", BROWSER),
        ("explorer.exe", FILES),
        ("notepad.exe", FIELD),
        *EDITOR_KEYS.items(),
        ("acrord32.exe", PDF),
    ):
        for key in mapping:
            yield key, image


def forbidden():
    for key in FILES:
        yield key, "chrome.exe"
    for key in BROWSER:
        yield key, "explorer.exe"
    for key in EDITOR:
        yield key, "msedge.exe"
    yield "save as", "winword.exe"
    for image in TERMINALS:
        for key in ("print", "copy", "cut", "paste", "undo", "find", "save"):
            yield key, image
    for key in (*FILES, *EDITOR, *BROWSER, *FIELD, "find", "print", "save"):
        yield key, ""
    yield "find", "outlook.exe"
    yield "find", "olk.exe"
    yield "bookmarks", "firefox.exe"


class Grammar(unittest.TestCase):
    def test_frozen_corpus(self):
        path = Path(__file__).resolve().parents[1] / "benchmarks" / "everyday.jsonl"
        if not path.is_file():
            path = RUNTIME / "benchmark_cases" / "everyday.jsonl"
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(raw).hexdigest(), DIGEST)
        rows = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual([r["id"] for r in rows], [f"daily-{n:04d}" for n in range(1, 243)])
        for row in rows:
            self.assertEqual(row["persona"], "general")
            expected = (row["kind"], row["value"])
            for mode in ("push", "hands", "computer", "hands_mixed", "computer_mixed"):
                self.assertEqual(decide(row["text"], row["context"], mode), expected, (row["id"], mode))
            asleep = expected if row["kind"] in ("stop", "cancel") else ("reject", "")
            for mode in ("asleep", "asleep_computer"):
                self.assertEqual(decide(row["text"], row["context"], mode), asleep, (row["id"], mode))
            if row["kind"] == "reject":
                self.assertEqual(row["tier"], "required")
            if row["kind"] == "key":
                self.assertIn(row["value"], KEYS)

    def test_keys_and_activation(self):
        for key, image in contexts():
            self.assertEqual(CHORDS[key], KEYS[key], key)
            self.assertNotIn(key, QUICK_TABS)
            for mode in ("push", "hands", "computer"):
                self.assertEqual(decide(TOGGLES.get(key, key), image, mode), ("key", key), (key, mode))
            for mode in ("asleep", "asleep_computer"):
                self.assertEqual(decide(TOGGLES.get(key, key), image, mode), ("reject", ""), (key, mode))

    def test_unambiguous_snap_and_media(self):
        for text, key in (
            ("snap left", "snap left"),
            ("snap right", "snap right"),
            ("snap to the left", "snap left"),
            ("snap to the right", "snap right"),
            ("הצמד שמאלה", "snap left"),
            ("תצמידי ימינה", "snap right"),
            ("toggle speaker mute", "mute"),
            ("החלף מצב השתקה", "mute"),
            ("toggle play pause", "play pause"),
            ("תחליפי בין נגינה להשהיה", "play pause"),
        ):
            for mode in ("push", "hands", "computer"):
                self.assertEqual(decide(text, "spotify.exe", mode), ("key", key), text)
        # Explicit states have separate dispatchers. Never map them to the
        # old Play/Pause toggle or to the keyboard's speaker-mute toggle.
        for text, target in (
            ("mute speakers", ("sound", "mute")),
            ("unmute the speakers", ("sound", "unmute")),
            ("השתק את הרמקולים", ("sound", "mute")),
            ("pause music", ("media", "pause")),
        ):
            for mode in ("push", "hands", "computer"):
                self.assertEqual(decide(text, "spotify.exe", mode), target)
        for text in (
            "mute",
            "press mute",
            "unmute",
            "mute the microphone",
            "pause",
            "play",
            "play video",
            "resume the song",
            "play pause",
            "press play pause",
            "toggle mute twice",
            "do not toggle playback",
            "בטל השתקה",
            "השתקה",
            "תעצרי את השיר",
            "תנגן את המוזיקה",
            "אל תחליף מצב השתקה",
            "snap right then left",
            "snap to the left monitor",
            "אל תצמיד שמאלה",
        ):
            for mode in ("push", "hands", "computer"):
                self.assertEqual(decide(text, "spotify.exe", mode), ("reject", ""), text)

    def test_scope(self):
        for key, image in forbidden():
            self.assertEqual(decide(key, image, "push"), ("reject", ""), (key, image))

    def test_natural_navigation_and_selection(self):
        cases = (
            ("תעברי בבקשה ללשונית הקודמת", "msedge.exe", "previous tab"),
            ("תפתחו לי עוד כרטיסייה חדשה", "chrome.exe", "new tab"),
            ("could you open a new browser tab for me", "firefox.exe", "new tab"),
            ("move one tab to the right", "brave.exe", "next tab"),
            ("כרטיסייה אחת אחורה", "chrome.exe", "previous tab"),
            ("תתקדמי לגיליון הבא", "excel.exe", "next sheet"),
            ("אחורה ל-worksheet הקודם", "excel.exe", "previous sheet"),
            ("שקופית אחת קדימה", "powerpnt.exe", "next slide"),
            ("תחזרו לשקופית הקודמת", "powerpnt.exe", "previous slide"),
            ("תעשו ריפרש לדף הזה", "chrome.exe", "reload page"),
            ("find within the current document", "winword.exe", "find"),
            ("תחפשי רק בקובץ הזה", "code.exe", "find"),
            ("חפשו בכל הפרויקט", "code.exe", "project search"),
            ("תעתיקו את התאים המסומנים", "excel.exe", "copy"),
            ("copy the selected paragraph", "winword.exe", "copy"),
            ("תעשי copy לטקסט המסומן", "notepad.exe", "copy"),
            ("הדביקי כאן את מה שהעתקתי", "winword.exe", "paste"),
            ("תעשי את הבחירה נטויה", "winword.exe", "italic"),
            ("שימו את זה בבולד", "powerpnt.exe", "bold"),
            ("compose a new message", "outlook.exe", "new email"),
            ("תפתחי לי תשובה להודעה הזאת", "outlook.exe", "reply"),
            ("reply to the current message", "outlook.exe", "reply"),
        )
        for phrase, image, expected in cases:
            with self.subTest(phrase=phrase):
                for mode in ("push", "hands", "computer", "hands_mixed", "computer_mixed"):
                    self.assertEqual(decide(phrase, image, mode), ("key", expected))
                for mode in ("asleep", "asleep_computer"):
                    self.assertEqual(decide(phrase, image, mode), ("reject", ""))

    def test_complete_spoken_requests(self):
        for phrase, image, expected in (
            ("jump directly to the fourth browser tab", "msedge.exe", "tab 4"),
            ("תקפצי ל-tab השמיני", "firefox.exe", "tab 8"),
            ("switch to the rightmost tab", "chrome.exe", "tab 9"),
            ("אפשר לפתוח לי new tab", "chrome.exe", "new tab"),
            ("תפתחו new window ב-google chrome", "chrome.exe", "new browser window"),
            ("open another tab in Google Chrome", "chrome.exe", "new tab"),
            ("move to the next worksheet", "excel.exe", "next sheet"),
            ("jump back a slide", "powerpnt.exe", "previous slide"),
            ("start the slideshow from this slide", "powerpnt.exe", "present from here"),
            ("תפתחי לי מסמך ריק", "winword.exe", "new document"),
            ("create a blank excel workbook", "excel.exe", "new workbook"),
            ("select the URL bar", "firefox.exe", "address bar"),
            ("תחזירי את ה-zoom ל-100%", "chrome.exe", "reset zoom"),
            ("אפשר לראות את ה-bookmarks שלי", "msedge.exe", "bookmarks"),
            ("show properties of the selected folder", "explorer.exe", "file properties"),
            ("תעשי rename לתיקייה שסימנתי", "explorer.exe", "rename"),
            ("let me change the selected folder’s name", "explorer.exe", "rename"),
            ("move focus back to the previous input on this form", "chrome.exe", "back tab"),
            ("put focus in the next box", "firefox.exe", "tab"),
            ("jump to a file by name", "code.exe", "file picker"),
            ("תעשי חיפוש על כל ה-project", "code.exe", "project search"),
            ("scroll up one page in this document", "acrord32.exe", "page up"),
            ("cancel this dialog box", "notepad.exe", "escape"),
            ("tap the left arrow key once", "notepad.exe", "left"),
            ("תקישי על מקש רווח", "notepad.exe", "space"),
            ("highlight all the text in this document", "winword.exe", "select all"),
            ("קחי אותי לסוף המסמך הזה", "winword.exe", "end of text"),
            ("תשמרו את השינויים", "winword.exe", "save"),
            ("undo my last change", "notepad.exe", "undo"),
            ("save this with a different name", "notepad.exe", "save as"),
        ):
            with self.subTest(phrase=phrase):
                for mode in ("push", "hands", "computer", "hands_mixed", "computer_mixed"):
                    self.assertEqual(decide(phrase, image, mode), ("key", expected))
                for mode in ("asleep", "asleep_computer"):
                    self.assertEqual(decide(phrase, image, mode), ("reject", ""))

    def test_keep_scope_and_refuse_conflicting_speech(self):
        for text, image in (
            ("open another tab in Google Chrome", "msedge.exe"),
            ("תפתחו new window ב-google chrome", "firefox.exe"),
            ("jump to the ninth browser tab", "chrome.exe"),
            ("תקפצי ל-tab התשיעי", "chrome.exe"),
            ("jump to the sixth or seventh tab", "chrome.exe"),
            ("tap left", "chrome.exe"),
            ("tap the left arrow key twice", "notepad.exe"),
            ("tap enter once and send", "outlook.exe"),
            ("תני לחיצה על אנטר ואז על טאב", "winword.exe"),
            ("תחזירי את ה-zoom ל-125%", "chrome.exe"),
            ("תעשי rename לתיקייה אחרת", "explorer.exe"),
            ("move focus back to the next field", "chrome.exe"),
            ("open the previous document", "winword.exe"),
            ("open a document", "winword.exe"),
            ("start the presentation from slide three", "powerpnt.exe"),
            ("תפתחי לי מסמך ריק", "notepad.exe"),
            ("undo my last change", "cmd.exe"),
            ("save this with a different name", "winword.exe"),
            ("back one tab and open my email", "chrome.exe"),
            ("go two tabs to the right", "chrome.exe"),
            ("קדימה ללשונית הקודמת", "chrome.exe"),
            ("אחורה לגיליון הבא", "excel.exe"),
            ("תתקדמי לשקופית הבאה בעצם לקודמת", "powerpnt.exe"),
            ("לא לפתוח עוד כרטיסייה", "chrome.exe"),
            ("אל תפתחו לי עוד כרטיסייה", "chrome.exe"),
            ("do not open a new browser tab for me", "chrome.exe"),
            ("move one tab to the right", "excel.exe"),
            ("שקופית אחת קדימה", "excel.exe"),
            ("תפתחי לי תשובה להודעה הזאת", "msedge.exe"),
            ("compose a new message", "olk.exe"),
            ("reply to everyone", "outlook.exe"),
            ("reply to this email and send it", "outlook.exe"),
            ("תעשי השב לכולם", "outlook.exe"),
            ("תכינו מייל חדש ותשלחו אותו", "outlook.exe"),
            ("חפשו בכל הפרויקט", "explorer.exe"),
            ("תחפשי רק בקובץ הזה", "outlook.exe"),
            ("copy the selected paragraph", "cmd.exe"),
            ("copy the last two paragraphs", "winword.exe"),
            ("הדביקי את זה במייל", "winword.exe"),
            ("תעשה את הטקסט הבא מודגש", "winword.exe"),
            ("click save not send", "chrome.exe"),
            ("click save unless disabled", "chrome.exe"),
            ("לחץ על כפתור אישור ולא ביטול", "chrome.exe"),
            ("תלחצי על שמירה ותשלחי", "chrome.exe"),
            ("תכתוב שלום ותלחצי על אישור", "winword.exe"),
            ("הקלד דוגמה ותשלחו", "winword.exe"),
        ):
            with self.subTest(text=text):
                for mode in ("push", "hands", "computer"):
                    self.assertEqual(decide(text, image, mode), ("reject", ""))
        for text in ("שלום ותלחצי על אישור", "click save not send"):
            self.assertEqual(decide(f'type "{text}"', "winword.exe", "push"), ("type", text))

    def test_quoted_controls(self):
        for text in ("toggle mute", "confirm six", "open downloads", "delete", "stop", "פתח סייר קבצים"):
            self.assertEqual(decide(f'type "{text}"', "notepad.exe", "hands"), ("type", text))
            self.assertEqual(decide(f'type "{text}"', "notepad.exe", "asleep"), ("reject", ""))


@unittest.skipUnless(os.name == "nt", "Requires embedded Windows ctypes")
class Dispatch(unittest.TestCase):
    def setUp(self):
        # No native function can be called, even after a branch changes unexpectedly.
        deny = Mock(side_effect=AssertionError("Unexpected native call"))
        self.enterContext(
            patch.multiple(
                win, **{name: deny for name, fn in vars(win).items() if isinstance(fn, ctypes._CFuncPtr)}
            )
        )
        self.addCleanup(deny.assert_not_called)
        self.image = "notepad.exe"
        self.origin = ORIGIN
        self.born = 777
        self.field = b"00112233"
        self.held = set()
        self.sent = []
        self.enterContext(
            patch.multiple(
                win,
                identify=lambda hwnd: win.Identity(hwnd, 9001, self.born),
                executable=lambda target: self.image,
                stamp=lambda: self.origin,
                visible=lambda hwnd: True,
                title=lambda item: "Same title",
                held=lambda vk: vk in self.held,
                field_id=lambda target, control=False: self.field,
                send=self.capture,
                screen_rect=lambda screen: screen,
            )
        )

    def capture(self, count, inputs, size):
        self.assertEqual((size, count), (40, len(inputs)))
        self.sent.append([(e.type, e.value.k.vk, e.value.k.flags, e.value.k.scan) for e in inputs])
        return count

    def test_dispatch_and_reverse_release(self):
        for key, image in contexts():
            self.image = image
            plan = win.plan(Command("key", key), ORIGIN)
            ack = Mock()
            if key in ("maximize", "minimize"):
                continue  # tested separately, has no keyboard shortcut
            win.execute(plan, threading.Event(), ack)
            ack.assert_called_once_with()
            keys = EDITOR_KEYS[image][key] if key in EDITOR else KEYS[key]
            expected = [(1, vk, int(vk in EXTENDED), 0) for vk in keys]
            expected += [(1, vk, 2 | int(vk in EXTENDED), 0) for vk in reversed(keys)]
            self.assertEqual(self.sent, [expected], key)
            self.sent.clear()

    def test_explicit_chrome_never_targets_a_different_browser(self):
        from offline.voice_commands import parse

        for phrase, keys in (
            ("Open a new Chrome window", (17, 78)),
            ("תפתחי חלון חדש בכרום", (17, 78)),
            ("Please open a new tab in Chrome", (17, 84)),
            ("תפתחי טאב חדש ב-Chrome", (17, 84)),
            ("Open Chrome downloads", (17, 74)),
            ("תפתחי את ההורדות בכרום", (17, 74)),
        ):
            command = parse(phrase)
            self.assertEqual(command.kind, "key")
            self.assertIn("chrome", command.value)
            self.assertNotIn(command.value, QUICK_TABS)
            self.image = "chrome.exe"
            approved = win.plan(command, ORIGIN)
            for wrong in ("firefox.exe", "msedge.exe", "brave.exe", "chromium.exe", "notepad.exe", ""):
                self.image = wrong
                self.assertEqual(decide(phrase, wrong, "hands"), ("reject", ""))
                with self.assertRaises(UserError):
                    win.plan(command, ORIGIN)
                with self.assertRaises(UserError):
                    win.execute(approved, threading.Event())
            self.assertEqual(self.sent, [])
            self.image = "chrome.exe"
            win.execute(approved, threading.Event())
            self.assertEqual(self.sent, [[(1, v, 0, 0) for v in keys] + [(1, v, 2, 0) for v in keys[::-1]]])
            self.sent.clear()

    def test_page_direction_depends_on_what_was_reviewed(self):
        from offline.voice_commands import parse

        for phrase, browser, pdf in (
            ("Go forward a page", (18, 39), (34,)),
            ("תחזירי לעמוד הקודם", (18, 37), (33,)),
        ):
            command = parse(phrase)
            for image, keys, wrong in (
                ("chrome.exe", browser, "acrobat.exe"),
                ("acrord32.exe", pdf, "msedge.exe"),
            ):
                self.image = image
                approved = win.plan(command, ORIGIN)
                self.image = wrong
                with self.assertRaises(UserError):
                    win.execute(approved, threading.Event())
                self.assertFalse(self.sent)
                self.image = image
                win.execute(approved, threading.Event())
                self.assertEqual(tuple(i[1] for i in self.sent[0][: len(keys)]), keys)
                self.sent.clear()
            self.image = "notepad.exe"
            with self.assertRaises(UserError):
                win.plan(command, ORIGIN)

    def test_page_edges_require_the_same_read_only_document(self):
        from offline.voice_commands import parse

        for phrase, key in [("Go to the top of the page", 36), ("תרד עד סוף העמוד", 35)]:
            self.image = "chrome.exe"
            cmd = parse(phrase)
            with patch.object(win, "field_id", side_effect=UserError("editable")) as field:
                with self.assertRaises(UserError):
                    win.plan(cmd, ORIGIN)
                self.assertEqual(field.call_args.kwargs, {"document": True})
            with patch.object(win, "field_id", side_effect=[b"one", b"two"]):
                plan = win.plan(cmd, ORIGIN)
                with self.assertRaises(UserError):
                    win.execute(plan, threading.Event())
            self.assertFalse(self.sent)
            with patch.object(win, "field_id", return_value=b"same") as field:
                win.execute(win.plan(cmd, ORIGIN), threading.Event())
                self.assertEqual(field.call_count, 2)
            self.assertEqual([i[1] for i in self.sent.pop()], [17, key, key, 17])

    def test_speaker_uses_only_the_original_device_and_never_toggles(self):
        from offline import speaker

        for phrase, value, name in (("mute", True, "output-a"), ("unmute", False, "output-b")):
            cmd = Command("sound", phrase)
            with patch.object(speaker, "endpoint", return_value=name):
                plan = win.plan(cmd, ORIGIN)
            with patch.object(speaker, "set_mute") as commit:
                stop = threading.Event()
                ack = Mock()
                win.execute(plan, stop, ack)
                commit.assert_called_once_with(name, value, stop)
                ack.assert_called_once_with()
                stop.set()
                with self.assertRaises(UserError):
                    win.execute(plan, stop)
                self.assertEqual(commit.call_count, 1)
            with patch.object(speaker, "set_mute", side_effect=UserError("changed")):
                ack = Mock()
                with self.assertRaises(UserError):
                    win.execute(plan, threading.Event(), ack)
                ack.assert_not_called()
            self.assertFalse(self.sent)

    def test_playback_is_one_direct_request_with_no_fallback(self):
        for name, opcode in (("pause", 47), ("resume", 46)):
            self.image = "spotify.exe"
            approved = win.plan(Command("media", name), ORIGIN)
            for changed in ("msword.exe", "vlc.exe"):
                self.image = changed
                with self.assertRaises(UserError):
                    win.execute(approved, threading.Event())
            self.image = "spotify.exe"

            def delivered(hwnd, msg, origin, value, flags, timeout, out, opcode=opcode):
                self.assertEqual((hwnd, msg, origin, value), (ORIGIN[0], 0x319, ORIGIN[0], opcode << 16))
                self.assertTrue(0 < timeout < 1000)
                out._obj.value = 1
                return 1

            with patch.object(win, "timed_message", side_effect=delivered) as send:
                ack = Mock()
                win.execute(approved, threading.Event(), ack)
                send.assert_called_once()
                ack.assert_called_once_with()
            for code in (0, 1):
                with patch.object(win, "timed_message", return_value=code) as send:
                    ack = Mock()
                    with self.assertRaises(UserError):
                        win.execute(approved, threading.Event(), ack)
                    send.assert_called_once()
                    ack.assert_not_called()
            self.assertFalse(self.sent)

    def test_photos_checks_the_application_twice(self):
        for value, expected in (("next", 39), ("previous", 37)):
            cmd = Command("photo", value)
            self.image = "notepad.exe"
            with self.assertRaises(UserError):
                win.plan(cmd, ORIGIN)
            self.image = "photos.exe"
            approved = win.plan(cmd, ORIGIN)
            self.image = "chrome.exe"
            with self.assertRaises(UserError):
                win.execute(approved, threading.Event())
            self.assertFalse(self.sent)
            self.image = "photos.exe"
            win.execute(approved, threading.Event())
            self.assertEqual([e[1] for e in self.sent.pop()], [expected, expected])

    def test_editor_binding_cannot_drift_between_allowed_apps(self):
        for key in EDITOR:
            for source, destination in (("notepad.exe", "notepad++.exe"), ("notepad++.exe", "code.exe")):
                self.image = source
                plan = win.plan(Command("key", key), ORIGIN)
                self.image = destination
                ack = Mock()
                with self.assertRaises(UserError):
                    win.execute(plan, threading.Event(), ack)
                ack.assert_not_called()
            with self.assertRaises(UserError):
                win.chord(key)
        self.image = "notepad++.exe"
        plan = win.plan(Command("key", "save as"), ORIGIN)

        def other(hwnd):
            return win.Identity(hwnd, 9001 if hwnd == ORIGIN[1] else 1234, self.born)

        with patch.object(win, "identify", side_effect=other):
            with self.assertRaises(UserError):
                win.execute(plan, threading.Event())
            with self.assertRaises(UserError):
                win.plan(Command("key", "save as"), ORIGIN)
        self.assertEqual(self.sent, [])

    def test_minimize_has_no_generic_chord(self):
        plan = win.plan(Command("key", "minimize"), ORIGIN)
        with (
            patch.object(win, "restore", return_value=True) as show,
            patch.object(win, "is_minimized", return_value=True) as minimized,
        ):
            ack = Mock()
            win.execute(plan, threading.Event(), ack)
            show.assert_called_once_with(ORIGIN[0], 6)
            minimized.assert_called_with(ORIGIN[0])
            ack.assert_called_once_with()
        with self.assertRaises(UserError):
            win.chord("minimize")
        self.assertEqual(self.sent, [])

    def test_maximize_waits_for_the_reviewed_window_without_input(self):
        plan = win.plan(Command("key", "maximize"), ORIGIN)
        with (
            patch.object(win, "restore", return_value=True) as show,
            patch.object(win, "is_zoomed", side_effect=[False, True]) as zoom,
        ):
            ack = Mock()
            win.execute(plan, threading.Event(), ack)
            show.assert_called_once_with(ORIGIN[0], 3)
            self.assertEqual(zoom.call_count, 2)
            zoom.assert_called_with(ORIGIN[0])
            ack.assert_called_once_with()
        with self.assertRaises(UserError):
            win.chord("maximize")
        self.assertEqual(self.sent, [])

    def test_maximize_never_claims_an_unconfirmed_result(self):
        for reason in ("refused", "timeout", "stopped", "replaced"):
            self.born = 777
            plan = win.plan(Command("key", "maximize"), ORIGIN)
            cancel = threading.Event()
            ack = Mock()

            def change(hwnd, code, reason=reason, cancel=cancel):
                if reason == "stopped":
                    cancel.set()
                if reason == "replaced":
                    self.born += 1
                return reason != "refused"

            with (
                patch.object(win, "restore", side_effect=change),
                patch.object(win, "is_zoomed", return_value=reason != "timeout"),
                self.assertRaises(UserError, msg=reason),
            ):
                win.execute(plan, cancel, ack)
            ack.assert_not_called()
        self.assertEqual(self.sent, [])

    def test_recheck_after_review(self):
        for key, image in contexts():
            self.image = image
            plan = win.plan(Command("key", key), ORIGIN)
            for change in ("focus", "foreground", "identity", "held", "cancelled"):
                self.origin = ORIGIN
                self.born = 777
                self.held.clear()
                stop = threading.Event()
                if change == "focus":
                    self.origin = (51, 53, ORIGIN[2])
                elif change == "foreground":
                    self.origin = (53, 52, ORIGIN[2])
                elif change == "identity":
                    self.born += 1
                elif change == "held":
                    self.held.add(17)
                else:
                    stop.set()
                ack = Mock()
                with self.assertRaises(UserError, msg=(key, change)):
                    win.execute(plan, stop, ack)
                ack.assert_not_called()
                self.assertEqual(self.sent, [])

    def test_recheck_image_and_field(self):
        images = dict(contexts())
        for key, bad in forbidden():
            cmd = Command("key", key)
            self.image = images[key]
            plan = win.plan(cmd, ORIGIN)
            self.image = bad
            with self.assertRaises(UserError, msg=(key, bad)):
                win.execute(plan, threading.Event())
            with self.assertRaises(UserError, msg=(key, bad)):
                win.plan(cmd, ORIGIN)
        # A known terminal can own the focused child of a different process.
        self.image = "notepad.exe"
        plan = win.plan(Command("key", "paste"), ORIGIN)
        with patch.object(
            win, "executable", side_effect=lambda item: "pwsh.exe" if item.hwnd == ORIGIN[1] else self.image
        ):
            with self.assertRaises(UserError):
                win.execute(plan, threading.Event())
            with self.assertRaises(UserError):
                win.plan(Command("key", "paste"), ORIGIN)
        for key in FIELD:
            self.image = "notepad.exe"
            self.field = b"00112233"
            plan = win.plan(Command("key", key), ORIGIN)
            self.field = b"deadbeef"
            with self.assertRaises(UserError, msg=key):
                win.execute(plan, threading.Event())
        self.assertEqual(self.sent, [])

    def test_no_instant_toggle_even_with_shortcuts_enabled(self):
        self.enterContext(patch.object(voice, "layout_stamp", return_value=("screen",)))
        for key in (
            "mute",
            "play pause",
            "preview pane",
            "full screen",
            "show desktop",
            "bookmark page",
            "open downloads",
        ):
            self.image = dict(contexts())[key]
            cmd = Command("key", key)
            desktop = SimpleNamespace(
                topology=("screen",),
                screen="screen",
                area="screen",
                win=win,
                quick_tabs=True,
                quick=True,
                typed_only=False,
                execute=Mock(),
                executing=None,
                pending=None,
                feedback=Mock(),
                mode="ptt",
                words=("Nova", "נובה"),
                replies=SimpleNamespace(say=Mock()),
            )
            desktop.approval_text = voice.Desktop.approval_text.__get__(desktop)
            desktop.request_approval = voice.Desktop.request_approval.__get__(desktop)
            for correct in (False, True):
                proposal = Mock(active=False, outcome="proposal", at=1)
                heard = SimpleNamespace(command=cmd, origin=ORIGIN, meter=proposal, text=key)
                voice.Desktop.prepare(desktop, heard, cmd)
                desktop.execute.assert_not_called()
                pending = desktop.pending
                self.assertEqual(
                    (pending.plan.command, pending.plan.target.hwnd, pending.from_model), (cmd, 52, False)
                )
                self.assertIn("Confirm " + pending.digit, desktop.feedback.call_args.args[1])
                self.assertIn("Same title", desktop.feedback.call_args.args[1])
                digit = pending.digit if correct else ("2" if pending.digit == "3" else "3")
                confirm = SimpleNamespace(
                    command=Command("confirm", digit), meter=Mock(), began=2, origin=ORIGIN
                )
                if correct:
                    voice.Desktop.route(desktop, confirm)
                    desktop.execute.assert_called_once_with(confirm, pending.plan)
                else:
                    with self.assertRaises(UserError):
                        voice.Desktop.route(desktop, confirm)
                    desktop.execute.assert_not_called()
                self.assertIsNone(desktop.pending)
                with self.assertRaises(UserError):
                    voice.Desktop.route(desktop, confirm)
                self.assertEqual(desktop.execute.call_count, int(correct))
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    outcome = unittest.TextTestRunner().run(
        unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    )
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            dict(
                suite="everyday-guards",
                checks=outcome.testsRun - len(outcome.skipped),
                skipped=len(outcome.skipped),
                failures=len(outcome.errors) + len(outcome.failures),
            )
        )
    )
    sys.exit(int(not outcome.wasSuccessful()))
