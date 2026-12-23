"""Replay synthetic transcript pairs at the listener boundary. No audio or desktop actions."""

import json
import unittest

import start

start.prepare()

from offline.acceptance import decide
from offline.listener import choose
from offline.mixed import draft_command
from offline.voice_commands import Command, withdrawal


def resolve(texts, hands=True, word="nova"):
    command, awake, _ = choose(texts, hands, word)
    return draft_command(command, texts, hands, word) if awake else None


class UtteranceSafety(unittest.TestCase):
    def test_approval_corrections_expire_review(self):
        for hands, word, wake in ((True, "nova", "Nova "), (True, "computer", "מחשב "), (False, "nova", "")):
            approval = wake + "confirm seven"
            for response in (
                "scratch that",
                "should I say seven",
                "האם ללחוץ",
                "abort",
                "I refuse",
                "hold off",
                "שלילי",
                "לא מאשר",
                "ממש לא",
                "ממש לֹא",
                "לא, אל תאשר",
                "אני רוצה שתבטלי את זה",
                "בבקשה תבטלו",
                "זה מבוטל",
                "עדיף שתעצרי בבקשה",
                "חבל, ביטול",
                "please forget that",
                "I reject this",
                "I withdraw my consent",
                "please disregard this",
                "do n’t do that",
                "hold it",
                "stop for a second",
                "no way",
                "I object",
                "I changed my mind",
                "sorry wrong number",
                "I meant five",
                "six please",
                "actually 6",
                "wait a second",
                "confirm seven?",
                "confirm seven seven",
                "התכוונתי שש",
                "בעצם שש",
                "שש בבקשה",
                "טעות בקוד",
                "שנייה",
                "התחרטתי",
                "לא זה",
                "תעצור רגע",
                "אשר שבע?",
                "מאשר 7 7",
            ):
                for other in {response, wake + response}:
                    with self.subTest(word=word, hands=hands, other=other):
                        self.assertTrue(withdrawal((other,), word))
                        self.assertIsNone(resolve((other,), hands, word))
                        self.assertIsNone(resolve((approval, other), hands, word))
                        self.assertIsNone(resolve((other, approval), hands, word))
            for alternate in ("", wake + "אשר שבע", wake + "קונפורם שבע"):
                self.assertEqual(resolve((approval, alternate), hands, word), Command("confirm", "7"))
            self.assertEqual(
                resolve((wake + 'type "scratch that"',), hands, word), Command("type", "scratch that")
            )

    def test_numbered_lists_require_one_cardinal(self):
        for n, names in enumerate(
            (
                "one|אחד|אחת",
                "two|שניים|שתיים",
                "three|שלושה|שלוש",
                "four|ארבעה|ארבע",
                "five|חמישה|חמש",
                "six|שישה|שש",
                "seven|שבעה|שבע",
                "eight|שמונה",
                "nine|תשעה|תשע",
                "ten|עשרה|עשר",
                "eleven|אחד עשר|אחת עשרה",
                "twelve|שנים עשר|שתים עשרה|שניים עשר|שתיים עשרה",
                "thirteen|שלושה עשר|שלוש עשרה",
                "fourteen|ארבעה עשר|ארבע עשרה",
                "fifteen|חמישה עשר|חמש עשרה",
                "sixteen|שישה עשר|שש עשרה",
                "seventeen|שבעה עשר|שבע עשרה",
                "eighteen|שמונה עשר|שמונה עשרה",
                "nineteen|תשעה עשר|תשע עשרה",
                "twenty|עשרים",
            ),
            1,
        ):
            for number in [str(n), *names.split("|")]:
                for prefix, kind in (
                    ("switch to window", "window"),
                    ("חלון", "window"),
                    ("monitor", "screen"),
                    ("מסך מספר", "screen"),
                    ("תראי את הרשת על מסך", "screen"),
                ):
                    with self.subTest(prefix=prefix, number=number):
                        self.assertEqual(
                            resolve((f"Nova {prefix} {number}",)),
                            Command(kind, str(n), show_grid="רשת" in prefix),
                        )
        for number in ("one two", "1 2", "אחת שתיים", "1.2", "0", "21", "twenty one", "עשרים ואחת"):
            for prefix in ("window", "screen", "show grid on screen"):
                with self.subTest(prefix=prefix, number=number):
                    self.assertIsNone(resolve((f"Nova {prefix} {number}",)))
        for path in ("one two", "1 2", "אחת שתיים", "12"):
            self.assertEqual(resolve(("Nova click " + path,)), Command("click", "12"))
        for cardinal in ("twelve", "אחת עשרה", "שנים עשר", "עשרים"):
            self.assertIsNone(resolve(("Nova click " + cardinal,)))
            self.assertIsNone(resolve(("Nova confirm " + cardinal,)))

    def test_questions_veto_alternate_actions_and_prose(self):
        for question, other in (
            ("should i leave the meeting", "אני חייב את המילה"),
            ("May we continue?", "לחץ על הכפתור ניו סשן"),
            ("איך אני יוצא מהשיחה", "close tab"),
            ("האם לבטל את המנוי", "click button renew"),
            ("Can I share this?", "אני מצטרף בעוד חמש דקות"),
        ):
            for hands, word, wake in (
                (True, "nova", "נובה, "),
                (True, "computer", "Computer "),
                (False, "nova", ""),
            ):
                texts = (wake + question, wake + other)
                with self.subTest(texts=texts):
                    self.assertIsNone(resolve(texts, hands, word))
                    self.assertIsNone(resolve(texts[::-1], hands, word))
        self.assertEqual(resolve(("nova should i go", "נובה עצור")), Command("stop"))
        self.assertEqual(resolve(('nova type "Should I go?"',)), Command("type", "Should I go?"))

    def test_unresolved_destinations_are_not_drafts(self):
        for pair in (
            ("nova de fater reports example test barome", "נובה תפתח ריפורט סיגזמפל טסט בחרום"),
            ("nova if charliv rolkovitz lapya shemshalo", "נובה, אפשר לבחור קובץ כלפי השם שלו"),
            ("נובה תפתחי לי את הדוח",),
            ("נובה בבקשה לפתוח את המייל",),
            ("נובה אפשר לפתוח את ה-dashboard",),
            ("נובה אפשר, לפתוח את התוכנה",),
            ("נובה אני צריכה לפתוח קובץ",),
            ("נובה אפשר לבחר קובץ לפי השם",),
            ("נובה אפשר להקליק על המסך",),
            ("nova please open my account", "נובה אני מצטרף בעוד חמש דקות"),
        ):
            with self.subTest(texts=pair):
                self.assertIsNone(resolve(pair))
        for text, kind, value in (
            ("תבדוק את הדוח", "draft", "תבדוק את הדוח"),
            ("תפתח שני subagents לבדיקה", "draft", "תפתח שני subagents לבדיקה"),
            ('כתוב "תפתח את הדוח"', "type", "תפתח את הדוח"),
            ("תפתח reports.example.test בכרום", "link", "https://reports.example.test"),
            ("אפשר לבחור קובץ לפי השם שלו", "key", "file picker"),
        ):
            with self.subTest(text=text):
                self.assertEqual(decide(text, "code.exe", "hands"), (kind, value))

    def test_explicit_button_names(self):
        for text, kind, label in (
            ("מצא כפתור שייר", "locate", "share"),
            ("איפה הכפתור קמרה", "locate", "camera"),
            ("חפש כפתור אופנפולדר", "locate", "open folder"),
            ("לחץ על כפתור ניו סשן", "label", "new session"),
            ("מצא כפתור סלייד שואו", "locate", "slide show"),
            ("תלחץ על הכפתור סורס קנטרוול", "label", "source control"),
            ("תלחצי על הכפתור סורס קונטרול", "label", "source control"),
            ("תראה לי איפה פרטיספנטס", "locate", "participants"),
            ("לחץ על הכפתור מיעוט", "label", "מיעוט"),
            ("לחץ על הכפתור השטק", "label", "השטק"),
            ("תלחצי על סורס קונטרול", "label", "סורס קונטרול"),
            ("תלחצי על הכפתור ניו סשן נוסף", "label", "ניו סשן נוסף"),
            ("click button שייר", "label", "שייר"),
            ("כתוב ניו סשן", "type", "ניו סשן"),
        ):
            with self.subTest(text=text):
                role = "button" if "כפתור" in text or "button" in text else ""
                self.assertEqual(resolve(("נובה " + text,)), Command(kind, label, role=role))
        self.assertIsNone(resolve(("nova click button share", "נובה לחץ על כפתור ניו סשן")))
        self.assertIsNone(resolve(("nova do not click", "נובה לחץ על כפתור ניו סשן")))

    def test_shortcuts_keep_context(self):
        for text, app, key in (
            ("עבור לתאב 2", "chrome.exe", "tab 2"),
            ("כרטיסיה ארבע", "chrome.exe", "tab 4"),
            ("פייג' זום אאוט", "chrome.exe", "zoom page out"),
            ("תעשה רפרש לעמוד הזה", "msedge.exe", "reload page"),
            ("תתחיל להציג מסלייד הזה", "powerpnt.exe", "present from here"),
            ("פתח לי ריפליי להודעה הנוכחית", "outlook.exe", "reply"),
        ):
            with self.subTest(text=text):
                self.assertEqual(decide(text, app, "hands"), ("key", key))
                self.assertEqual(decide(text, "notepad.exe", "hands"), ("reject", ""))
                self.assertEqual(decide("אל " + text, app, "hands"), ("reject", ""))
        self.assertEqual(resolve(("נובה הקש פייג'אפ",)), Command("key", "page up"))
        self.assertEqual(resolve(("נובה תעשי דאבל קליק על שלוש",)), Command("double", "3"))
        for tail in (
            "דאבל קליק",
            "אל תעשה דאבל קליק על שלוש",
            "תעשה דאבל קליק על אפס",
            "לחץ על הכפתור ניו סשן ואז אשר",
        ):
            with self.subTest(tail=tail):
                self.assertIsNone(resolve(("נובה " + tail,)))


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            {
                "suite": "utterance-safety",
                "checks": result.testsRun,
                "failures": len(result.failures) + len(result.errors),
            }
        )
    )
    raise SystemExit(0 if result.wasSuccessful() else 1)
