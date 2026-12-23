"""Bilingual everyday tasks, compiled package imports, real local models. No real browser/input or desktop capture."""

import ctypes as ct
import os
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import start

start.prepare()
from PIL import Image

from offline import UserError, launch, locator, quick, sight
from offline import voice_win as win
from offline.matching import router
from offline.policy import COUNTS
from offline.session import Task
from offline.voice_commands import CHORDS, QUICK_TABS, Command, parse

COUNTS.install()


class Navigation(unittest.TestCase):
    def setUp(self):
        self.before = (COUNTS.lookups, COUNTS.external_attempts)
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"LOCALAPPDATA": root}))
        self.launch = self.enterContext(patch("offline.launch.start"))
        self.input = self.enterContext(patch.object(win, "send", side_effect=AssertionError))

    def tearDown(self):
        self.assertEqual((COUNTS.lookups, COUNTS.external_attempts), self.before)
        self.input.assert_not_called()

    def test_tab_phrases(self):
        for en, he, target, chord in [
            ("open a new tab", "פתח כרטיסייה חדשה", "new tab", (17, 84)),
            ("go to the next tab", "עבור לטאב הבא", "next tab", (17, 9)),
            ("switch to previous tab", "לשונית קודמת", "previous tab", (17, 16, 9)),
            ("address bar", "שורת הכתובת", "address bar", (17, 76)),
            ("first tab", "לשונית אחת", "tab 1", (17, 49)),
            ("switch to tab three", "טאב שלוש", "tab 3", (17, 51)),
            ("last tab", "טאב אחרון", "tab 9", (17, 57)),
            ("refresh", "רענן", "reload page", (17, 82)),
            ("close this tab", "סגור לשונית", "close tab", (17, 87)),
            ("reopen last tab", "שחזר טאב", "reopen tab", (17, 16, 84)),
            ("copy", "העתק", "copy", (17, 67)),
            ("paste", "הדבק", "paste", (17, 86)),
            ("select all", "בחר הכל", "select all", (17, 65)),
        ]:
            with self.subTest(key=target):
                self.assertEqual(parse("Nova, " + en, True), Command("key", target))
                self.assertEqual(parse("נובה, " + he, True), Command("key", target))
                self.assertEqual(CHORDS[target], chord)
                self.assertIsNone(parse(en, True))
        self.assertTrue({"new tab", "next tab", "tab 9", "previous tab", "address bar"} <= QUICK_TABS)
        self.assertFalse({"paste", "save", "reload page", "close tab", "reopen tab", "enter"} & QUICK_TABS)

    def test_wake_and_label(self):
        self.assertEqual(parse("Nova click Save", True), Command("label", "save"))
        self.assertEqual(parse("נובה לחץ על כפתור אישור", True), Command("label", "אישור", role="button"))
        self.assertEqual(parse("find the button Rename"), Command("locate", "rename", role="button"))
        self.assertEqual(parse("click on five"), Command("click", "5"))
        self.assertEqual(parse("הצע פעולה גלול למטה"), Command("suggest", "גלול למטה"))
        for phrase in (
            "Nova go at five",
            "Nova go on five",
            "Nova confirm cell five",
            "נובה אשר על חמש",
            "click on save",
            "Nova click five then six",
        ):
            self.assertIsNone(parse(phrase, True), phrase)
        self.assertEqual(parse("Nova, confirm five", True), Command("confirm", "5"))

    def test_launch_urls(self):
        for address in (
            "https://example.invalid:8080/page?q=123#ok",
            "http://[fd00::7]:8888/app",
            "https://test-app",
            "https://192.0.2.90/test",
        ):
            self.assertEqual(launch.website(address), address)
            self.assertEqual(quick.request("פתח " + address + " בכרום"), Command("link", address))
        self.assertEqual(
            quick.request("open demo dot invalid on chrome"), Command("link", "https://demo.invalid")
        )
        self.assertEqual(parse("פתח כרום"), Command("chrome"))
        self.assertEqual(parse("open this webpage on Chrome"), Command("current_page"))
        self.assertRaises(UserError, quick.request, "open my website")

    def test_current_page_is_not_a_saved_shortcut(self):
        for phrase in (
            "open this page in Chrome",
            "open the current webpage in Google Chrome",
            "please open this website on Chrome",
            "פתח את הדף הזה בכרום",
            "תפתחי לי את העמוד הנוכחי בכרום",
            "פתחי בכרום את האתר הזה",
            "תפתח את הדף הזה ב-Chrome",
            "פתחו את הטאב הנוכחי בכרום",
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(parse(phrase), Command("current_page"))
                self.assertEqual(parse("Nova " + phrase, True), Command("current_page"))
                self.assertIsNone(parse(phrase, True))
        for phrase in (
            "open this webpage",
            "פתח את הדף הזה",
            "open this page in Edge",
            "don't open this page in Chrome",
            "אל תפתח את הדף הזה בכרום",
            "open this page in Chrome then press enter",
            "פתח את הדף הזה בכרום ושלח",
        ):
            with self.subTest(phrase=phrase):
                self.assertIsNone(parse(phrase))
        for phrase in ("open my website", "open saved page in Chrome", "פתח את האתר שלי בכרום"):
            self.assertEqual(parse(phrase), Command("site"))
        self.launch.assert_not_called()

    def test_current_page_rejects_unsafe_transfer_without_echoing_address(self):
        for address in ("https://example.invalid/Guide-1", "http://[fd00::2]:8080/docs/help.html"):
            self.assertEqual(launch.current_url(address), address)
        for address in (
            "https://a.invalid/access/7",
            "https://a.invalid/reset-password/foo",
            "https://a.invalid/callback?token=test",
            "https://a.invalid/#test",
            "https://a.invalid/abc%3Ftoken",
            "https://guest:key@a.invalid/",
            "https://a.invalid/123456789",
            "https://a.invalid/a/../b",
            "https://a.invalid/longunbrokenprivatecontent",
            "https://a.invalid/Session/123",
            "https://a.invalid/abc;id=xyz",
            "http://a.invalid/\nhttps://other.invalid",
            "https://xn--demo.invalid/page",
            "example.invalid",
            "javascript:alert(1)",
        ):
            with self.subTest(address=address), self.assertRaises(UserError) as error:
                launch.current_url(address)
            self.assertNotIn(address, str(error.exception))
        self.launch.assert_not_called()

    def test_bad_addresses_never_launch(self):
        program = self.enterContext(patch("offline.launch.program", side_effect=AssertionError))
        for value in (
            "file:///C:/x",
            "javascript:1",
            "https://example.invalid:",
            "https://example.invalid:90000",
            "--new-window",
            "http://user:key@host",
            "https://bad host",
            "https://x\\\\x",
            "https://invalid/%0d%0a",
            "https://",
            "https://name/\\n",
            "http://[::1]x",
            "https://test@intranet/",
            "https://lnk/%Z",
            "https://host/|dir",
            "chrome://newtab",
            "https://-bad.invalid",
        ):
            with self.subTest(value=value):
                self.assertRaises(UserError, launch.website, value)
                self.assertRaises(UserError, launch.chrome, value)
        program.assert_not_called()
        self.launch.assert_not_called()

    def test_keep_website_separate(self):
        s = "https://sample.invalid/calendar"
        launch.save_site(s)
        self.assertEqual(launch.saved_site(), s)
        self.assertEqual(quick.request("פתח אתר בכרום"), Command("site", s))
        for suffix in ("?s=value", "#secret", "/abc" * 75):
            self.assertRaises(UserError, launch.save_site, s + suffix)
            self.assertEqual(launch.saved_site(), s)
        launch.save_site("")
        self.assertFalse(launch.saved_site())
        self.launch.assert_not_called()

    def test_chrome_uses_only_local_installation_and_a_literal_argument(self):
        root = Path(os.environ["LOCALAPPDATA"])
        program = root / "Google/Chrome/Application/chrome.exe"
        program.parent.mkdir(parents=True)
        program.touch()
        with patch.object(launch, "known_folder", return_value=root):
            launch.chrome("https://app.invalid/this?a=b&c=d")
            self.launch.assert_called_once_with(program, "https://app.invalid/this?a=b&c=d", None)
            launch.blank()
            self.launch.assert_called_with(program, "about:blank", None)

    def test_typed_preview_rejection_and_binding(self):
        window = Mock()
        window.approve_request.return_value = False
        url = "https://intranet.invalid/projects"
        task = Task("open " + url + " in chrome", "")
        self.assertTrue(quick.handle(window, task))
        self.assertIn(url, window.results.setPlainText.call_args.args[0])
        window.approve_request.assert_not_called()
        self.assertTrue(quick.handle(window, Task(task.text, "", "background")))
        self.assertIn(url, window.approve_request.call_args.args[2])
        self.assertRaises(UserError, quick.handle, window, Task(task.text, "other.exe", "drive"))
        self.assertRaises(UserError, quick.handle, window, Task("new tab", "notepad.exe", "background"))
        self.assertRaises(UserError, quick.handle, window, Task("click button Ok", "", "background"))
        window.begin.assert_not_called()
        self.launch.assert_not_called()

    def test_fast_tab_cannot_retarget(self):
        cmd = Command("key", "new tab")
        origin = (1, 1, (7, 8))
        p = win.Plan(cmd, origin, win.Identity(1, 2, 3), None, "Browser")
        with patch.object(win, "guard"), patch.object(win, "browser", return_value=False):
            self.assertRaises(UserError, win.execute, p, threading.Event())

    def test_changed_site_and_missing_or_stale_visual_evidence(self):
        origin = (1, 1, (1, 2))

        def p(cmd, ev=None):
            return win.Plan(cmd, origin, win.Identity(1, 2, 3), (11, 31), "Browser", evidence=ev)

        with patch.object(win, "guard"):
            self.assertRaises(
                UserError, win.execute, p(Command("site", "https://example.invalid")), threading.Event()
            )
            for label in ("label", "locate"):
                cmd = Command(label, "open")
                self.assertRaises(UserError, win.execute, p(cmd), threading.Event())
                evidence = SimpleNamespace(
                    text="open", box=sight.Region(1, 11, 21, 51), verify=Mock(side_effect=UserError("moved"))
                )
                self.assertRaisesRegex(UserError, "moved", win.execute, p(cmd, evidence), threading.Event())
        self.launch.assert_not_called()

    def test_unique_recognized_text(self):
        self.assertEqual(sight.labels("ביטול"), ("ביטול", "cancel"))
        net = sight.Reader.__new__(sight.Reader)
        net.detect = Mock(return_value=[])
        a = sight.Region(100, 90, 200, 110)
        b = sight.Region(201, 90, 301, 110)
        net.read = Mock(return_value=[("Cancel", 0.99, a)])
        self.assertEqual(net.find(None, "ביטול"), a)
        for options in (
            [],
            [("Cancel", 0.77, a)],
            [("Cancel", 0.99, a), ("cancel", 0.75, b)],
            [("Cancel all", 1, a)],
            [("Cancel", float("nan"), a)],
        ):
            net.read.return_value = options
            self.assertRaises(UserError, net.find, None, "cancel")

    def test_fresh_frame_or_exact_pixel_match(self):
        net = sight.Reader.__new__(sight.Reader)
        net.find = Mock(return_value=sight.Region(1, 2, 3, 4))
        net.cache_lock = threading.Lock()
        net.cached = None
        tile = Image.new("RGB", (64, 48))
        for _ in range(2):
            net.find_unchanged(tile.copy(), "ok")
        self.assertEqual(net.find.call_count, 1)
        tile.putpixel((63, 47), (0, 1, 0))
        net.find_unchanged(tile, "ok")
        net.find_unchanged(tile, "other")
        self.assertEqual(net.find.call_count, 3)

    def test_duplicate_or_failed_uia_probe_does_not_fall_back_to_ocr(self):
        owner = win.Identity(111, 222, 333)
        with (
            patch.object(locator, "area_for", return_value=sight.Region(0, 0, 300, 300)),
            patch.object(locator, "capture") as grab,
            patch("subprocess.run") as probe,
        ):
            for code in (6, 2, 3, 1):
                probe.return_value = SimpleNamespace(returncode=code, stdout=b"")
                self.assertRaises(UserError, locator.view, owner, "ok")
            grab.assert_not_called()

    def test_unsupported_speech(self):
        model = router()
        for s in (
            "yes",
            "לא לפתוח",
            "אסור לפתוח את האתר",
            "I changed my mind about opening the website",
            "scroll down then press enter",
            "which shortcut shows the desktop",
            "הסבר לי איך לפתוח כרטיסייה",
            "please refrain from scrolling up",
            "open a private window",
            "show the desktop and mute the speakers",
            "מאשר שבע",
            "don't open my website",
            "open this page in Chrome",
            "show this website",
            "open Chrome",
            "open another website for me",
            "take me to the current link",
            "open my website for someone else",
            "פתחי את הדף הזה בכרום",
            "פתחו את הקישור הנוכחי בדפדפן",
            "תפתח את הכרום",
            "restore the app from the taskbar",
            "restore my previous app from the taskbar",
            "please tell me how to open my website",
            "show my desktop settings",
            "open my website in Edge",
            "תחזיר את החלון הקודם משורת המשימות",
            "שחזרו את החלון הקודם",
            "bring this window back from the taskbar",
            "pin the current application to the taskbar",
            "move the taskbar",
            "החזירי את החלון משורת המשימות",
            "שחזרו את האפליקציה משורת המשימות",
            "הצמידו את החלון לשורת המשימות",
            "maximize the taskbar",
            "shouldn't we scroll down",
            "do not open my saved website",
            "don't minimize this window",
            "go down and then up",
            "scroll up or scroll down",
            "cancel the switch to my other app",
            "open my website then close the current tab",
            "open a new tab next to this one",
            "show my desktop background",
            "תחליפו חלון ותלחצו על אישור",
            "תפתחי את האתר שלי ותשלחי הודעה",
            "הגדילי את החלון ומחקי את הטקסט",
            "גלול למטה ופתחו את האתר השמור",
            "אל תגללו למטה",
            "תסבירי לי למה לפתוח לשונית חדשה",
            "במקום לפתוח לשונית חדשה",
            "שנו את הרקע של שולחן העבודה",
            "תבטלי מעבר לחלון הבא",
            "הפסיקו לגלול למטה",
            "בטלי את הגלילה למעלה",
            "סגור את החלון הקודם",
            "סגרי את החלון הקודם",
            "סגרו את החלון הקודם",
            "תסגרי את החלון הקודם",
            "תסגרו את החלון הקודם",
            "מחקי את הלשונית הקודמת",
            "מחקו את הלשונית הקודמת",
            "אשרי פתיחת לשונית חדשה",
            "אשרו פתיחת לשונית חדשה",
        ):
            with self.subTest(phrase=s):
                self.assertRaises(UserError, model.propose, s)
        for s, expected in (
            ("scroll down", Command("scroll", "down")),
            ("פתח לשונית חדשה", Command("key", "new tab")),
            ("גלול למעלה", Command("scroll", "up")),
        ):
            self.assertEqual(model.propose(s), expected)

    def test_local_paraphrases(self):
        from offline.matching import SAMPLES, clean

        model = router()
        indexed = {clean(s) for _, s in SAMPLES}
        examples = (
            ("Could you scroll a little further down for me", Command("scroll", "down")),
            ("Move this document higher up", Command("scroll", "up")),
            ("Take me back to the other application", Command("key", "switch windows")),
            ("Please hide all the windows for me", Command("key", "show desktop")),
            ("Let me browse my folders", Command("key", "file explorer")),
            ("Switch to the browser tab on the right", Command("key", "next tab")),
            ("Go back to the previous browser tab", Command("key", "previous tab")),
            ("Make my current window bigger", Command("key", "maximize")),
            ("Put this application on the taskbar for me", Command("key", "minimize")),
            ("I need to find a word on this page", Command("key", "find")),
            ("Could you open my website for me", Command("site")),
            ("Launch the website I saved", Command("site")),
            ("Give me a fresh browser tab", Command("key", "new tab")),
            ("Select the web address for me", Command("key", "address bar")),
            ("Refresh the page for me please", Command("key", "reload page")),
            ("Restore the browser tab I just closed", Command("key", "reopen tab")),
            ("תורידי את החלון לשורת המשימות", Command("key", "minimize")),
            ("תגדילו לי את החלון", Command("key", "maximize")),
            ("תציגי לי את שולחן העבודה", Command("key", "show desktop")),
            ("תחזירי את הלשונית שסגרתי", Command("key", "reopen tab")),
            ("תעברו ללשונית הבאה בבקשה", Command("key", "next tab")),
            ("תחפשי מילה בעמוד", Command("key", "find")),
            ("תרעננו את הדף הזה", Command("key", "reload page")),
            ("תפתחי לי את סייר הקבצים", Command("key", "file explorer")),
        )
        with patch.object(model, "encode", wraps=model.encode) as encode:
            for phrase, expected in examples:
                with self.subTest(phrase=phrase):
                    self.assertNotIn(clean(phrase), indexed)
                    before = encode.call_count
                    self.assertEqual(model.propose(phrase), expected)
                    self.assertEqual(encode.call_count, before + 1)

    def test_local_hebrew_forms(self):
        model = router()
        for verbs, target, expected in (
            ("פתח פתחי פתחו תפתח תפתחי תפתחו", "את האתר שלי", Command("site")),
            ("גלול גללי גללו תגלול תגללי תגללו", "למעלה בדף", Command("scroll", "up")),
            ("מזער מזערי מזערו תמזער תמזערי תמזערו", "את החלון הזה", Command("key", "minimize")),
            ("החלף החליפי החליפו תחליף תחליפי תחליפו", "בין היישומים", Command("key", "switch windows")),
        ):
            for verb in verbs.split():
                with self.subTest(verb=verb):
                    self.assertEqual(model.propose(verb + " " + target), expected)

    def test_local_semantic_veto(self):
        import numpy as np

        model = router()
        opposite = model.encode("minimize window")
        for vector in (np.zeros_like(opposite), np.full_like(opposite, np.nan), opposite):
            with patch.object(model, "encode", return_value=vector):
                self.assertRaises(UserError, model.propose, "maximize the window")


class Locator(unittest.TestCase):
    """Run the real capture, locator and confirmation code against an in-memory GDI surface."""

    def setUp(self):
        self.owner = win.Identity(71, 801, 910)
        self.child = win.Identity(72, 801, 910)
        self.cursor = (-210, 8)
        self.area = sight.Region(-260, -84, 40, 116)
        self.box = sight.Region(-241, -63, -60, -44)
        self.canvas = Image.new("RGB", (300, 200), (32, 64, 96))
        self.canvas.putpixel((0, 0), (222, 111, 11))
        self.canvas.putpixel((299, 199), (120, 31, 250))
        self.output = b"-241 -63 -60 -44 0000002a00000007" + b"00000000" * 16
        self.probe = self.enterContext(patch("subprocess.run"))
        self.probe.return_value = SimpleNamespace(returncode=0, stdout=self.output)
        self.ocr = self.enterContext(patch.object(locator, "reader")).return_value
        self.ocr.find_unchanged.return_value = sight.Region(19, 21, 200, 40)

        def window_rect(hwnd, out):
            self.assertEqual(hwnd, self.owner.hwnd)
            r = ct.cast(out, ct.POINTER(locator.w.RECT)).contents
            r.left, r.top, r.right, r.bottom = -300, -90, 40, 116
            return True

        def dib(dc, info, usage, ptr, section, offset):
            size, width, height, planes, depth = struct.unpack_from("<IiiHH", info)
            self.assertEqual((size, planes, depth), (40, 1, 32))
            self.assertLess(height, 0)
            self.buffer = ct.create_string_buffer(width * -height * 4)
            ct.cast(ptr, ct.POINTER(ct.c_void_p)).contents.value = ct.addressof(self.buffer)
            return 88

        def blit(dest, dx, dy, width, height, src, x, y, rop):
            self.assertEqual((dest, dx, dy, src, rop), (66, 0, 0, 55, 0x40CC0020))
            left, top = x - self.area.left, y - self.area.top
            self.assertTrue(0 <= left < left + width <= self.canvas.width)
            self.assertTrue(0 <= top < top + height <= self.canvas.height)
            data = self.canvas.crop((left, top, left + width, top + height)).tobytes("raw", "BGRX")
            self.assertEqual(len(data), len(self.buffer))
            ct.memmove(self.buffer, data, len(data))
            return True

        def move(x, y):
            self.cursor = x, y
            return True

        for module, methods in (
            (
                locator,
                dict(
                    rectangle=window_rect,
                    get_dc=55,
                    make_dc=66,
                    dib=dib,
                    select=77,
                    blit=blit,
                    flush=True,
                    free=True,
                    delete_dc=True,
                    release_dc=True,
                ),
            ),
            (
                win,
                dict(
                    identify={71: self.owner, 72: self.child}.get,
                    front=71,
                    visible=True,
                    is_minimized=False,
                    window_at=72,
                    get_parent=71,
                    password=False,
                    title="Test",
                    executable="demo.exe",
                    held=False,
                    pointer=lambda: self.cursor,
                    metrics={76: -260, 77: -84, 78: 1024, 79: 768, 23: 0}.__getitem__,
                    stamp=lambda: (71, 72, self.cursor),
                    move_mouse=move,
                    send=lambda n, *_: n,
                ),
            ),
        ):
            for name, value in methods.items():
                mock = self.enterContext(patch.object(module, name))
                if callable(value):
                    mock.side_effect = value
                else:
                    mock.return_value = value
        self.origin = win.stamp()

    def test_capture_physical_region_and_release_handles_on_failure(self):
        self.assertEqual(locator.area_for(self.owner), self.area)
        image = locator.capture(self.area)
        self.assertEqual(image.tobytes(), self.canvas.tobytes())
        for name in ("flush", "blit"):
            with self.subTest(failure=name), patch.object(locator, name, return_value=False):
                with self.assertRaises(UserError):
                    locator.capture(self.area)
        self.assertEqual(locator.select.call_count, 6)
        self.assertEqual(locator.select.call_args.args, (66, 77))
        self.assertEqual(locator.free.call_count, 3)
        self.assertEqual(locator.delete_dc.call_count, 3)
        self.assertEqual(locator.release_dc.call_count, 3)
        with self.assertRaises(UserError):
            locator.capture(sight.Region(0, 0, 9000, 1))
        self.assertEqual(locator.get_dc.call_count, 3)

    def test_exact_labels_use_stdin_including_quotes_and_hebrew(self):
        for label, expected in (
            ("Don’t Save", "don't save"),
            ("Open “File”", 'open "file"'),
            ("Browse…", "browse"),
            ("Browse...", "browse"),
            ("בטל", "בטל"),
            ("ביטול", "ביטול\ncancel"),
        ):
            with self.subTest(label=label):
                cmd = parse("click button " + label)
                self.assertEqual(cmd.kind, "label")
                plan = locator.plan(cmd, self.origin)
                self.assertEqual(plan.point, (-151, -54))
                self.assertEqual(plan.target, self.child)
                self.assertEqual(self.probe.call_args.args[0][1:], ["--nova-find-label", "71", "801"])
                self.assertEqual(self.probe.call_args.kwargs["input"].decode(), "@role:button\n" + expected)
        self.ocr.find_unchanged.assert_not_called()
        locator.get_dc.assert_not_called()
        win.move_mouse.assert_not_called()
        win.send.assert_not_called()

    def test_speak_the_role_when_a_control_name_is_ambiguous(self):
        for text, role in (
            ("click the Save button", "button"),
            ("click the Save tab", "tab"),
            ("click the field named Save", "field"),
            ("click the link called Save", "link"),
            ("לחצי על הכפתור בשם save", "button"),
            ("תלחצי על הלשונית save", "tab"),
        ):
            with self.subTest(text=text):
                cmd = parse(text)
                self.assertEqual(cmd, Command("label", "save", role=role))
                plan = locator.plan(cmd, self.origin)
                self.assertEqual(plan.evidence.role, role)
                plan.evidence.verify()
                self.assertEqual(self.probe.call_args.kwargs["input"], f"@role:{role}\nsave\nשמור".encode())
        self.probe.return_value = SimpleNamespace(returncode=7, stdout=b"button tab")
        with self.assertRaisesRegex(UserError, "button.*tab"):
            locator.plan(parse("click save"), self.origin)
        for code, payload in ((6, b""), (5, b""), (7, b"button tab"), (0, b"1 2 3 4 00000000")):
            self.probe.return_value = SimpleNamespace(returncode=code, stdout=payload)
            self.assertRaises(UserError, locator.plan, parse("click the Save button"), self.origin)
        self.ocr.find_unchanged.assert_not_called()
        win.send.assert_not_called()

    def test_confirmation_binds_control_identity_and_root(self):
        plan = locator.plan(Command("label", "save"), self.origin)
        for status, output in (
            (0, self.output[:-1] + b"8"),  # Another control at exactly the same coordinates.
            (0, self.output.replace(b"-241", b"-242")),
            (0, b"-241 -63 -60 -44"),
            (0, self.output.replace(b"-241", b"-300")),
            (5, b""),
            (5, b"unexpected"),
            (6, b""),
        ):
            with self.subTest(output=output, status=status):
                self.probe.return_value = SimpleNamespace(returncode=status, stdout=output)
                with self.assertRaises(UserError):
                    win.execute(plan, threading.Event())
        self.probe.return_value = SimpleNamespace(returncode=0, stdout=self.output)
        for root in (0, 91):
            with patch.object(win, "get_parent", return_value=root), self.assertRaises(UserError):
                win.execute(plan, threading.Event())
        locator.get_dc.assert_not_called()
        win.move_mouse.assert_not_called()
        win.send.assert_not_called()
        accepted = Mock()
        win.execute(plan, threading.Event(), accepted)
        accepted.assert_called_once_with()
        win.move_mouse.assert_called_once_with(-151, -54)
        win.send.assert_called_once()
        self.assertEqual([i.value.m.flags for i in win.send.call_args.args[1]], [2, 4])

    def test_boxed_text_confirmation_rechecks_full_label_and_coordinates(self):
        self.probe.return_value = SimpleNamespace(returncode=5, stdout=b"")
        plan = locator.plan(Command("locate", "open"), self.origin)
        self.assertEqual(plan.point, (-151, -54))
        self.assertEqual(plan.evidence.box, self.box)
        self.assertIn("boxed text", plan.evidence.source)
        self.assertEqual(self.ocr.find_unchanged.call_args.args[0].size, (300, 200))
        self.canvas.putpixel((198, 32), (1, 2, 3))  # Suffix outside the old center patch.
        with self.assertRaises(UserError):
            win.execute(plan, threading.Event())
        win.move_mouse.assert_not_called()
        self.canvas.putpixel((198, 32), (32, 64, 96))
        win.execute(plan, threading.Event())
        win.move_mouse.assert_called_once_with(-151, -54)
        win.send.assert_not_called()

    def test_ocr_duplicate_translation_and_unrelated_caption(self):
        reader = sight.Reader.__new__(sight.Reader)
        reader.detect = Mock(return_value=[])
        reader.hebrew = object()
        reader.letters_he = ()
        reader.read = Mock(return_value=[("Cancel", 0.99, self.box)])
        reader._read = Mock(return_value=[("ביטול", 0.99, sight.Region(1, 40, 50, 60))])
        with self.assertRaises(UserError):
            reader.find(self.canvas, "ביטול")
        reader._read.return_value = []
        with self.assertRaises(UserError):
            reader.find(self.canvas, "בטל")


if __name__ == "__main__":
    unittest.main(verbosity=2)
