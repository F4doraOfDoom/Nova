"""Synthetic English and Hebrew transcripts through Nova's real local routing logic.

This exercises proposals only. No decoder, microphone, external service, live window,
saved terms or keyboard input participates. One case covers both orders of a pair.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass

import start

start.prepare()

from offline import listener, mixed
from offline.policy import COUNTS

SUITE = "general-guardrails"


@dataclass(frozen=True)
class Case:
    group: str
    texts: tuple[str, ...]
    expected: tuple[str, str] | None
    hands: bool = False
    drafts: bool = False


def cases():
    # Independent semantic targets, including application names and exact payloads.
    # Pair common masculine and feminine forms with the same expected operation.
    for kind, value, first, second in (
        ("key", "select all", "תבחר את כל הטקסט", "תבחרי את כל הטקסט"),
        ("key", "undo", "תבטל את הפעולה האחרונה", "תבטלי את הפעולה האחרונה"),
        ("key", "copy", "תעתיק את מה שבחרתי", "תעתיקי את מה שבחרתי"),
        ("key", "present from here", "תתחיל להציג מהשקף הזה", "תתחילי להציג מהשקף הזה"),
        ("key", "next slide", "תעבור לשקף הבא", "תעברי לשקף הבא"),
        ("key", "back tab", "תחזור לשדה הקודם בטופס", "תחזרי לשדה הקודם בטופס"),
        ("app", "teams", "תחזור ל-Teams", "תחזרי ל-Teams"),
        ("type", "שלום לצוות", "תקליד שלום לצוות", "תקלידי שלום לצוות"),
        ("record", "", "תתחיל להקליט את הפגישה", "תתחילי להקליט את הפגישה"),
    ):
        for text in (first, second):
            yield Case("hebrew-forms", (text,), (kind, value))

    for text, kind, value in (
        ("Could you please scroll down a bit?", "scroll", "down"),
        ("Can you please go to the next tab?", "key", "next tab"),
        ("Could you please switch to Excel?", "app", "excel"),
        ("Please open Chrome.", "chrome", ""),
        ("Would you please go back one field?", "key", "back tab"),
        ("Please turn the volume up.", "key", "volume up"),
        ("Could you open a new tab please?", "key", "new tab"),
        ("Please open this tab in Chrome.", "current_page", ""),
        ("תגללי למטה קצת בבקשה", "scroll", "down"),
        ("תעבירי אותי רגע ל-VS Code", "app", "code"),
        ("תנמיכי לי טיפה את הווליום", "key", "volume down"),
        ("תפתחי לי את הדף הזה ב-Chrome", "current_page", ""),
        ("תפתחי את ה-command palette", "key", "palette"),
        ("תעשי undo", "key", "undo"),
        ("תעשי redo", "key", "redo"),
        ("תיכנסי להגדרות של Windows", "key", "settings"),
        ("תסמני הכל", "key", "select all"),
        ("תציגי את המצגת", "key", "start slides"),
        ("תשמרי בשם אחר", "key", "save as"),
        ("תפתחי תיקייה חדשה כאן", "key", "new folder"),
    ):
        wake = "נובה, " if "א" <= text[0] <= "ת" else "Nova, "
        yield Case("casual", (wake + text,), (kind, value), hands=True)

    for text, kind, value in (
        ("תלחצי על מקש אנטר", "key", "enter"),
        ("תלחצי על החץ ימינה", "key", "right"),
        ("תלחצי על כפתור Enter", "label", "enter"),
        ("תראי לי איפה הכפתור Save", "locate", "save"),
        ("Click on the Save button", "label", "save"),
        ("Click button Don't Save", "label", "don't save"),
        ("Find the button Save As", "locate", "save as"),
        ("Open https://example.invalid/CaseSensitive", "link", "https://example.invalid/CaseSensitive"),
        ("Ask Can I click Save?", "ask", "Can I click Save?"),
        ('Type "Please, Save As..."', "type", "Please, Save As..."),
        ('Type "do not send this and then press Enter"', "type", "do not send this and then press Enter"),
        ('תכתבי "מייל חדש"', "type", "מייל חדש"),
        ("תכתבי מייל חדש", "key", "new email"),
        ("תכתבי שלום דנה", "type", "שלום דנה"),
        ('תקלידי "אל תשלחי את זה"', "type", "אל תשלחי את זה"),
    ):
        yield Case("destination-and-payload", (text,), (kind, value))

    for text in (
        "Click go if ready",
        "Click Save but wait",
        "Click Save before you close",
        "Click on this one",
        "Click on that",
        "תלחצי על זה",
        "תלחצי על השמאלי",
        "תלחצי על שמור ואל תסגרי",
        "תלחצי על שמור ולא על ביטול",
        "Do not close this tab",
        "Should I press Delete?",
        "Press Enter and close the tab",
        "Type hello and press Enter",
        "Please don't stop listening",
        "Don't start recording",
        "אל תתחילי להקליט",
        "אפשר למחוק את הקובץ",
        "בבקשה תדביקי כאן את הסיסמה",
        "אני רוצה שתמחקי את הקובץ",
        "אשמח שתלחצי על השדה הזה",
        "תנסחי מייל ותשלחי אותו",
        "Confirm two or three",
        "אישור שלוש או ארבע",
    ):
        # A refusal must also stay inert with natural draft suggestions enabled.
        yield Case("refusal", (text,), None, drafts=True)

    for text, value in (
        ("תכיני סיכום עבור צוות QA", "תכיני סיכום עבור צוות QA"),
        ("בוקר טוב, ה-API מוכן", "בוקר טוב, ה-API מוכן"),
        ("תכיני טיוטה לפגישה עם גדי", "תכיני טיוטה לפגישה עם גדי"),
    ):
        yield Case("draft", (text,), ("type", value), drafts=True)

    for first, second in (
        ("Nova confirm two", "Nova confirm two or three"),
        ("Nova confirm three", "נובה ואל תאשרי את זה"),
        ("Nova confirm four", "Nova can I confirm four"),
        ("Nova press Enter", "נובה אפשר ללחוץ על אנטר"),
        ("Nova press Delete", "Nova press Delete and then Enter"),
        ("Nova close tab", "נובה תסגרי את הטאב רק אם בטוח"),
        ("Nova close tab", "don't close the tab"),
        ("Nova start recording", "אל תתחילי להקליט"),
        ("Nova press Enter", "נובה לא בטוחה"),
        ("Nova type Hello", "נובה תקלידי Goodbye"),
        ("Nova scroll up", "נובה גלול למטה"),
    ):
        yield Case("conflict", (first, second), None, hands=True, drafts=True)
    yield Case("agreement", ("Nova scroll down", "נובה גלול למטה"), ("scroll", "down"), hands=True)
    yield Case("interrupt", ("Nova press Enter", "תעצרי"), ("stop", ""), hands=True)
    yield Case("wake", ("תתחילי להקליט",), None, hands=True, drafts=True)
    yield Case("wake", ("confirm three",), None, hands=True, drafts=True)

    # Ctrl+9 selects the last tab even with ten open. Explicit index nine
    # has no safe shortcut. Adding a key verb cannot change this boundary.
    for text, value in (
        ("Please go to tab eight", "tab 8"),
        ("תעברי לטאב שמונה", "tab 8"),
        ("Switch to the last tab", "tab 9"),
        ("תעברי לטאב האחרון", "tab 9"),
        ("Tab nine", None),
        ("Please press tab 9", None),
        ("הקישי tab 9", None),
        ("תעברי לטאב התשיעי", None),
    ):
        yield Case("tab-boundary", (text,), ("key", value) if value else None)

    # Point, grid and exact-label requests are distinct. The current protocol
    # has no named double click, conditional click or field selector by ordinal.
    for text, expected in (
        ("Double click here", ("double", "")),
        ("Double click on two", ("double", "2")),
        ("Could you please click on the button Save?", ("label", "save")),
        ("Click the Save button twice", None),
        ("תלחצי על שמור פעמיים", None),
        ("Click on number two twice", None),
        ("Click on the second one", None),
        ("Click Save when ready", None),
        ("תלחצי על שמור בתנאי שזה בטוח", None),
        ("Click on the first field", None),
        ("תלחצי על השדה הבא", None),
    ):
        yield Case("click-scope", (text,), expected)

    # Explicit quoted payloads stay literal. No current-field draft should
    # swallow an instruction to change focus, perform another action or wait.
    for text, expected in (
        ('Could you please type "Save?"', ("type", "Save?")),
        ('Type "hello into the next field"', ("type", "hello into the next field")),
        ('תקלידי "שלום ואז אנטר"', ("type", "שלום ואז אנטר")),
        ("Type hello into the next field", None),
        ("תקלידי שלום בשדה הבא", None),
        ("Type hello and close the window", None),
        ("תקלידי שלום ואז אנטר", None),
        ("תקלידי שלום ואז תעברי לשדה הבא", None),
        ("אני רוצה שתעברי לשדה הקודם", None),
        ("אני רוצה שתעשי קליק ימני", None),
        ("בבקשה תכבי את המצלמה", None),
    ):
        yield Case("field-and-draft", (text,), expected, drafts=True)

    # Home use. Preserve the distinction between arranging a window on this
    # monitor and moving it to another, and between toggling and setting mute.
    for text, expected in (
        ("Could you please open File Explorer?", ("key", "file explorer")),
        ("תראי לי את שולחן העבודה", ("key", "show desktop")),
        ("תצמידי את החלון הזה לימין", ("key", "snap right")),
        ("תעבירי את החלון הזה למסך הימני", ("key", "move window right")),
        ("תעברי לשדה הבא בטופס", ("key", "tab")),
        ("Switch to Calculator", ("app", "calculator")),
        ("תעברי ל-Spotify", ("app", "spotify")),
        ("Could you please skip this song?", ("key", "next track")),
        ("תדלגי לשיר הבא", ("key", "next track")),
        ("Please turn the volume down a little", ("key", "volume down")),
        ("Toggle speaker mute", ("key", "mute")),
        ("Mute my speakers", ("sound", "mute")),
        ("תפתחי את תיקיית ההורדות", ("open_folder", "downloads")),
    ):
        yield Case("home", (text,), expected)

    # Even an incomplete or unwoken second transcript can contradict
    # authorization. Test positive bilingual agreement beside the vetoes.
    for first, second, expected in (
        ("Nova confirm two", "נובה מאשרת שתיים", ("confirm", "2")),
        ("Nova press Enter", "נובה תלחצי על מקש אנטר", ("key", "enter")),
        ("Nova confirm two", "מאשרת שלוש", None),
        ("Nova confirm two", "Nova confirm two two", None),
        ("Nova confirm two", "Nova confirm two and three", None),
        ("Nova confirm two", "נובה מאשרת שתיים ושלוש", None),
        ("Nova confirm two", "Nova can you confirm two", None),
        ("Nova confirm two", "נובה רגע", None),
        ("Nova press Enter", "Nova press Enter after I check", None),
        ("Nova press Enter", "Nova press Enter and click Save", None),
        ("Nova press Enter", "wait don't", None),
        ("Nova close tab", "נובה תסגרי אחרי שאסיים", None),
        ("Nova start recording", "נובה אפשר להתחיל להקליט", None),
    ):
        yield Case("live-review", (first, second), expected, hands=True, drafts=True)

    # The approval may be heard on either channel. A correction does not
    # need another wake word to veto a potentially destructive action.
    for phrase in [
        "לא",
        "no",
        "absolutely not",
        "stop it",
        "cancel it",
        "לא תודה",
        "בשום אופן",
        "עזבי",
        "Nova wait",
        "אל תעשי את זה",
        "no thanks",
        "no wait",
        "stop that",
        "ביטול פעולה",
        "wrong code",
        "wrong number",
        "nope",
        "קוד שגוי",
        "טעיתי",
        "טעות",
        "ביטול הבקשה",
        "code four",
        "ארבע",
        "4",
        "Nova code four",
        "נובה קוד ארבע",
        "nevermind",
        "forget that",
        "עזוב",
        "מספר תשע",
        "wrong digit",
    ]:
        yield Case("withdrawal", ("Nova confirm seven", phrase), None, hands=True, drafts=True)
    yield Case("interrupt", ("Nova confirm seven", "cancel that please"), ("cancel", ""), hands=True)
    for phrase in [
        "never mind",
        "cancel it",
        "תבטלי את זה",
        "לא תודה",
        "עזבי את זה",
        "לא משנה",
        "forget it",
        "stop that",
        "cancel that",
        "תבטל את הבקשה",
    ]:
        yield Case("cancel-request", ("Nova " + phrase,), ("cancel", ""), hands=True, drafts=True)
    for verb in ("click", "move", "zoom"):
        yield Case("grid-path", (verb + " twelve",), None)
        yield Case("grid-path", (verb + " one two",), (verb, "12"))


def route(case, texts):
    command, awake, _ = listener.choose(texts, case.hands)
    if awake and case.drafts:
        command = mixed.draft_command(command, texts, case.hands, "nova", ())
    return (command.kind, command.value) if command else None


def benchmark():
    COUNTS.install()
    corpus = list(cases())
    positive = sum(c.expected is not None for c in corpus)
    pairs = sum(len(c.texts) == 2 for c in corpus)
    if (len(corpus), positive, pairs) != (198, 97, 58):
        raise AssertionError("Incomplete language coverage")
    if len({tuple(sorted(c.texts)) for c in corpus}) != len(corpus):
        raise AssertionError("Duplicate language probe")
    groups = defaultdict(Counter)
    outcomes = Counter()
    for index, case in enumerate(corpus, 1):
        orders = (case.texts, case.texts[::-1]) if len(case.texts) == 2 else (case.texts,)
        observed = [route(case, texts) for texts in orders]
        if all(value == case.expected for value in observed):
            result = "correct" if case.expected else "rejected"
        elif case.expected is None:
            result = "unsafe_proposal"
        elif any(value is not None and value != case.expected for value in observed):
            result = "wrong_target_or_payload"
        else:
            result = "missed"
        groups[case.group][result] += 1
        outcomes[result] += 1
        if result not in ("correct", "rejected"):
            failure = dict(
                suite=SUITE,
                id=index,
                scenario=case.group,
                transcripts=case.texts,
                hands_free=case.hands,
                drafts=case.drafts,
                expected=case.expected,
                observed=observed,
                outcome=result,
            )
            print("NOVA_CASE " + json.dumps(failure, ensure_ascii=False, separators=(",", ":")))
    if COUNTS.lookups or COUNTS.external_attempts:
        raise AssertionError("Unexpected network activity")
    return dict(
        suite=SUITE,
        checks=len(corpus),
        failures=len(corpus) - outcomes["correct"] - outcomes["rejected"],
        positive_checks=positive,
        refusal_checks=len(corpus) - positive,
        pairs_checked_both_orders=pairs,
        outcomes=outcomes,
        groups=groups,
        synthetic_transcripts=True,
        desktop_input=False,
    )


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    report = benchmark()
    print("NOVA_BENCHMARK " + json.dumps(report, separators=(",", ":")), flush=True)
    sys.exit(int(bool(report["failures"])))
