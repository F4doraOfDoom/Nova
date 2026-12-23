"""Synthetic code-switching at the proposal boundary. No devices or desktop actions."""

import unittest

import start

start.prepare()

from offline.acceptance import ACTIVE, SLEEP, decide
from offline.listener import choose
from offline.mixed import draft_command
from offline.voice_commands import Command, parse


def proposal(*texts):
    cmd, awake, _ = choose(texts, True)
    return draft_command(cmd, texts, True, "nova") if awake else None


class MixedUsage(unittest.TestCase):
    def check_route(self, text, kind, value=""):
        for mode in (*ACTIVE, *SLEEP):
            with self.subTest(text=text, mode=mode):
                want = ("reject", "") if mode in SLEEP else (kind, value)
                self.assertEqual(decide(text, "notepad.exe", mode), want)

    def test_stop_and_record_boundaries(self):
        for phrase in (
            "stop listening to me now please",
            "תפסיקי להאזין לי עכשיו בבקשה",
            "בבקשה stop listening עכשיו",
            "הפסיקי להקשיב מיד",
        ):
            self.assertEqual(parse(phrase, True), Command("stop"))
            self.assertEqual(parse("Nova " + phrase, True), Command("stop"))
        for phrase in (
            "don't stop listening",
            "אולי תפסיקי להאזין",
            "stop listening then paste",
            "תתחילי להקליט meeting חדש רק אם הוא יבקש",
            "record the meeting tomorrow",
        ):
            self.assertIsNone(parse("Nova " + phrase, True))
        for phrase in ("Begin recording a meeting now", "תתחילי להקליט meeting חדש עכשיו"):
            self.assertIsNone(parse(phrase, True))
            self.assertEqual(parse("Nova " + phrase, True), Command("record"))
        for phrase in (
            "נובה, בבקשה סטאפ ליסנינג עכשיו",
            "בבקשה סטאפ ליסנינג עכשיו",
            "nova bivakasha stop listening achat",
            "נא סטופ ליסטנינג",
        ):
            self.assertIsNone(proposal(phrase))
            self.assertIsNone(draft_command(None, (phrase,), False, "nova"))
            self.assertIsNone(proposal(phrase, "Nova confirm seven"))
        self.assertIsNone(proposal("נובה תיצרי folder חדש רק אם הגיבוי נכשל"))
        self.check_route('Type "stop listening now"', "type", "stop listening now")

    def test_tab_key_is_not_a_tab_label(self):
        for text in ("Press the Tab key", "hit Tab key once", "tap the טאב key", "Please press Tab key"):
            self.check_route(text, "key", "tab")
            self.assertEqual(parse("Nova " + text, True), Command("key", "tab"))
        self.assertNotEqual(parse("click the Settings tab"), Command("key", "tab"))
        self.assertNotEqual(parse("press the Tab key and hit save"), Command("key", "tab"))

    def test_list_and_number_operations_do_not_click(self):
        for text, kind in (
            ("Show me the open windows", "windows"),
            ("List all the windows I have open", "windows"),
            ("List את החלונות", "windows"),
            ("שואו מי את החלונות הפתוחים", "windows"),
            ("תראי לי רשימה של כל המסכים הזמינים", "screens"),
            ("Which displays are connected?", "screens"),
            ("List available monitors", "screens"),
            ("Display the numbered grid on my display", "grid"),
            ("תראי לי את ה-grid הממוספר על המסך", "grid"),
        ):
            self.check_route(text, kind)

    def test_select_exactly_one_monitor(self):
        for text, number in (
            ("Switch to the fourth monitor", "4"),
            ("Use my first screen", "1"),
            ("תעבור ל־display השני", "2"),
            ("עברי ל-monitor מספר שש", "6"),
            ("תעברו למוניטור 12", "12"),
        ):
            self.check_route(text, "screen", number)
        for suffix in ("ה3", "0", "21", "1 2", "שתיים שלוש", "שני או שלישי", "first then second"):
            self.check_route("תעברי ל-monitor " + suffix, "reject")

    def test_only_existing_branded_apps(self):
        for text, brand in (
            ("תפעילי לי את Microsoft Word", "word"),
            ("אפשר לפתוח את אקסל במחשב?", "excel"),
            ("תעלה לי את Teams", "teams"),
            ("פתחי את PowerPoint", "powerpoint"),
            ("הפעילי את אדג׳", "edge"),
            ("תפתח לי את ספוטיפיי", "spotify"),
        ):
            self.check_route(text, "app", brand)
        for name in ("הטרמינל", "Windows Terminal", "PowerShell", "דואר", "מצגת", "מסמך וורד", "WordPad"):
            self.check_route("תפעילי את " + name, "reject")
        # Existing launch and explicit window activation remain distinct.
        self.check_route("פתח את המחשבון", "launch", "calculator")
        self.check_route("Switch to Calculator", "app", "calculator")

    def test_article_with_secondary_english_term_offers_only_a_draft(self):
        for mark in ("-", "־", " "):
            text = "ה" + mark + "ticket נכנס עכשיו ל-Sprint הבא."
            self.assertIsNone(parse("נובה " + text, True))
            self.check_route(text, "draft", text)
        for text in (
            "ה-brief מוכן ליום שני",
            "ה-Sprint מתחיל מחר בבוקר",
            "ה-build לא עובד על Linux",
            "ה-API צריך confirm four",
            "ה-server מוכן ללחוץ על Save",
            "ה-draft מוכן ואז click OK",
            "ה-ticket צריך password חדש",
        ):
            self.check_route(text, "reject")

    def test_no_confirmation_compound_or_quote_escape(self):
        for text in (
            "תפעילי את Teams ואז את Excel",
            "אל תפתחי את Spotify",
            "תעלי את Word אם אפשר",
            "תפתח לי את Word ותשלח",
            "Use my second screen and press Enter",
            "List connected displays then click four",
            "תראי את ה-grid על המסך ותלחצי",
            "תעברי ל-monitor השני ותאשרי ארבע",
            "Go to tab מספר תשע",
            "Confirm second display",
        ):
            self.check_route(text, "reject")
        for text in ("תפעילי את Teams", "Show me את החלונות", "Use the second monitor"):
            self.check_route(f'Type "{text}"', "type", text)

    def test_decoder_refusals_and_disagreement(self):
        first = "נובה תפתחי את Excel"
        self.assertEqual(proposal(first, "נובה תפתחי את אקסל"), Command("app", "excel"))
        for other in (
            "נובה תפתחי את Word",
            "Nova confirm four",
            "Nova use the first screen",
            "don't open Excel",
            "נובה אל תפתחי את Excel",
        ):
            with self.subTest(other=other):
                self.assertIsNone(proposal(first, other))
                self.assertIsNone(proposal(other, first))
        self.assertEqual(proposal(first, "stop"), Command("stop"))

    def test_unresolved_window_request_vetoes_competing_prose(self):
        note = "נובה אנחנו מסיימים את הפרויקט ב-Excel"
        self.assertEqual(proposal(note), Command("type", "אנחנו מסיימים את הפרויקט ב-Excel"))
        for other in (
            "Nova restore a closed tab in this application",
            "Please switch to the other window if possible",
            "נובה תחזירי את הלשונית בצד שמאל",
            "Nova go to the other tab now",
            "תעבור לחלון אחר",
            "תעברי ל־tab אחר",
            "נובה תדלגי ללשונית בצד",
        ):
            self.assertIsNone(proposal(note, other))
            self.assertIsNone(proposal(other, note))
        literal = "reopen the closed window when ready"
        self.assertEqual(proposal(f'Nova type "{literal}"'), Command("type", literal))

    def test_refusal_without_wake_vetoes_any_competing_action(self):
        for other in (
            "לא, חכה",
            "בבקשה לא",
            "no, sorry",
            "No, I said not now",
            "stop right there",
            "Nope! Wait.",
            "Please, cancel this request.",
            "עצרי כאן!",
        ):
            for first in ("Nova scroll down", "נובה תפתחי את Excel", "Nova press Enter", "Nova confirm two"):
                with self.subTest(first=first, other=other):
                    for texts in ((first, other), (other, first)):
                        self.assertIsNone(choose(texts, True)[0])
                        self.assertIsNone(proposal(*texts))
        self.assertEqual(proposal("Nova scroll down", "stop!"), Command("stop"))
        self.assertEqual(proposal("נובה תפתחי את Excel", "cancel."), Command("cancel"))

    def test_credentials_veto_implicit_notes_and_competing_prose(self):
        note = "נובה אנחנו מסיימים את הפרויקט ב-Excel"
        for secret in (
            "ה-access token שלי הוא 1234",
            "ה-secret token הוא BlueSun 42",
            "ה-API key של הבדיקות הוא Demo",
            "ה-access_token מוכן עבור QA",
            "ה-private key נמצא בקובץ Local",
            "ה-Server משתמש בטוקן של QA",
        ):
            with self.subTest(secret=secret):
                self.check_route(secret, "reject")
                self.assertIsNone(proposal(note, secret))
                self.assertIsNone(proposal("נובה " + secret, note))
        self.assertIsNone(
            draft_command(None, ("נובה היום נבדוק מונח מקומי",), True, "nova", (("מונח", "secret token"),))
        )

    def test_explicit_literal_is_not_a_refusal_or_implicit_secret(self):
        for literal in ("No, I said not now", "לא, חכה", "stop right there", "ה-access token שלי הוא 1234"):
            spoken = f'Nova type "{literal}"'
            self.assertEqual(proposal(spoken, spoken), Command("type", literal))
            self.check_route(f'Type "{literal}"', "type", literal)


if __name__ == "__main__":
    unittest.main(verbosity=2)
