"""Allow bilingual dictation for review. Normalized text is never parsed again as an action."""

from __future__ import annotations

import re

from .phrasing import extra_step
from .vocabulary import render
from .voice_commands import WAKES, WITHDRAW, Command, dictation, incomplete, parse, withdrawal

# Veto a proposed action if the second recognizer heard a refusal. Keep
# explicit dictation literal. A request to type "do not send" is still text.
NEGATIVE = re.compile(
    r"\b(?:[שו]?ל[\u0591-\u05bd\u05bf-\u05c7]*א|ו?אל|אין|בלי|לבטל|לעצור|ביטול|ביטלתי|מבוטל(?:ת|ים|ות)?|עצור"
    r"|[שו]?(?:ת?בטל[יו]?|ת?עצר[יו]|תעצור|תפסיק[יו]?|הפסק[יו]?)|ת?שכח[יו]? מזה"
    r"|no|nope|nah|never|not|do ?n['’ ]?t|won['’ ]?t|cancel|stop|abort|instead|never ?mind"
    r"|i (?:reject|disapprove|revoke|withdraw|am declining)|hold it|forget (?:it|that)"
    r"|disregard (?:it|this|that)|that['’]s a negative)\b",
    re.I,
)


# A first-person question in one decoder cannot authorize an action or
# supply evidence for an implicit draft from the other decoder.
QUESTION = re.compile(
    r"^(?:(?:(?:how|when|why|where) )?(?:should|could|can|would|may|do|did|shall) (?:i|we)"
    r"|האם|אפשר ל(?:לחוץ|אשר|התחיל להקליט|הקליט|מחוק|שלוח|סגור)|כדאי (?:לי|לנו)|(?:איך|מתי|למה|איפה) (?:אני|אנחנו|אפשר))\b",
    re.I,
)


AMBIGUOUS = re.compile(
    r"\b(?:or|and|then|unless|instead|only if|if|but|before|after|when|wait|hold on|או|ואז|אחר כך|לפני|אחרי|רגע|חכה|חכי|אם|אבל|אלא|במקום|בתנאי)\b",
    re.I,
)


REVIEW_WORDS = re.compile(
    r"\b(?:confirm(?:ed|s|ing)?|approve[ds]?|authorize[ds]?|approval|מאשר(?:ת)?|ל?אשר[יו]?|תאשר[יו]?|קוד אישור|אישור|בצע)\b",
    re.I,
)
HESITATION = re.compile(r"^(?:wait|hold on|don['’]?t|רגע|חכה|חכי|המתן|שנייה|שניה)\b", re.I)


# The bilingual decoders can transliterate "stop listening" or leave
# fragments around it. A broken phrase must never authorize an operation
# or become a draft. Only the complete interrupt grammar can switch off.
POSSIBLE_STOP = re.compile(
    r"^(?:(?:please|בבקשה|נא|bivakasha|bevakasha)[, ]+)?"
    r"(?:סט[או]פ|stop(?:ped)?)\s+(?:ליסנינג|ליסטנינג|listening)\b",
    re.I,
)


def declines(texts, hands, word, *, competing=False, approval=""):
    for transcript in texts:
        wake = WAKES[word].match(transcript)
        line = transcript[wake.end() :] if wake else transcript
        if POSSIBLE_STOP.match(line.strip()):
            return True
        if approval and not parse(transcript, hands, word):
            if withdrawal((transcript,), word, approval=approval) or "?" in transcript:
                return True
        if hands and not wake:
            # The second recognizer may hear a refusal but miss the wake.
            # It cannot authorize an action, only veto the other decoder.
            if (
                NEGATIVE.search(transcript)
                or (approval and AMBIGUOUS.search(transcript))
                or (competing and QUESTION.match(transcript.strip()))
                or (competing and WITHDRAW.fullmatch(transcript.strip(" .!?,:;׳״")))
                or (competing and (HESITATION.match(transcript.strip()) or REVIEW_WORDS.search(transcript)))
            ):
                return True
            continue
        if (
            NEGATIVE.search(line)
            or QUESTION.match(line.strip())
            or (competing and (AMBIGUOUS.search(line) or REVIEW_WORDS.search(line)))
        ) and not parse(transcript, hands, word):
            return True
    return False


# Guard short unrecognized noises, negation, confirmations, commands and questions.
# Explicit “type” always accepts literal text, including the words “delete” and “cancel”.
NOT_A_DRAFT = re.compile(
    r"^(?:לא|אל|אין|בלי|עצור|בטל|אשר|מאשר|מאשרת|בצע|אישור|אולי|אם|למה|איך|האם|מחק|שלח|סגור|הקש|גלול|לחץ|תלחץ|עבור|תעבור|שאל|תשאל|תציע|הצע|הפעל|תריץ|הצג|הסתר|תעצור|הפסק|מסך|חלון|זום|שמור|הדבק|העתק|אסקייפ|אנטר|תמחק|תשלח|תסגור|תלחצי)\b"
    r"|\b(?:ואז|אחר כך|או|תאשר|ואשר|ותשלח|ותלחץ|ותפתח|אישור|בטל|עצור|תפעיל|תסגור|תמחק|תשלח|confirm|send|press|delete|then|stop|cancel|סטופ|תפסיק[יו]?|הפסיקי|להאזין)\b",
    re.I,
)


# Unrecognized desktop commands and negotiation must stay inert. Offer a
# natural draft only for a writing prompt, a greeting or part of a message.
PROMPT = re.compile(
    r"^(?:ת(?:בדוק|בדקי|סביר|סבירי|מצא|מצאי|שווה|שווי|כין|כיני|נתח|נתחי|כנן|כנני|סכם|סכמי|וסיף|וסיפי|ציעו|אר|ארי|רגם|רגמי|פרט|פרטי|נסח|נסחי|חקור|חקרי|שפר|שפרי|כתוב|כתבי|צור|יצרי)"
    r"|בואו?|יש|צריך|אנחנו|אני|נא|אפשר|בבקשה|אשמח|בוקר|ערב|שלום|נתראה|נראה|הגרסה|הצוות|לדעתי|לידיעתכם|לקראת|כרגע|מחר|היום|היי|תודה)\b"
    r"|^[בל]-[A-Za-z]{2,}\b"
)
# “Open …” is more likely a missed destination than prose, even when
# vocabulary rendering recovers a technical noun such as report or logs.
OPEN_REQUEST = re.compile(
    r"^(?:(?:אפשר|בבקשה|נא|please|אני (?:רוצה|צריך|צריכה))[,: ]+)*(?:ת?פתח[יו]?|לפתוח|open)\b",
    re.I,
)
OPEN_WORK = re.compile(r"\b(?:subagents?|agents?|pull request|pr|branches?|branch)\b", re.I)
# One decoder can hear a specific window operation while the other offers
# unrelated prose. Missing a shortcut or its context must not create a draft.
WINDOW_REQUEST = re.compile(
    r"^(?:(?:please|בבקשה)[ ,]+|(?:could|can|would) you (?:please )?)?"
    r"(?:re-?open|restore|bring back|close|(?:switch|move|go|jump|take me) to|"
    r"ת?שחזר[יו]?|ת?סגור|ת?סגר[יו]|תחזיר[יו]?|ת?עבור|ת?עבר[יו]|ת?דלג[יו]?|תעבירי? אותי) "
    r".{0,48}?\b(?:ל[-־ ]?)?(?:ה[-־ ]?)?(?:tabs?|windows?|טאב|לשונית|חלון|כרטיסיי?ה)\b",
    re.I,
)
TECH_REQUEST = re.compile(
    r"^(?:נפתח|תפתחי?|תעשה|תעשי|תראה|תראי|תעדכ(?:ן|ני)|תבנה|תבני|תצור)\b.{0,48}?\b(?:"
    r"subagents?|agents?|pull request|pr|branches?|branch|unit tests?|test suite|commit|grilling|review|code review|refactor|"
    r"dashboard|roadmap|status|logs|api|diff|report|feedback|summary|prompt|deployment|ticket|issue|mock|prototype|"
    r"סיכום|טיוטה|דוח|דו״ח|בדיקות|ניתוח|סקירה|השוואה|תכנון|טסטים|תיעוד|תקציר)\b",
    re.I,
)
UNSAFE_PREFIX = re.compile(
    r"\b(?:[וש]?(?:ת(?:סגור|סגר|לחץ|לחצ|בחר|שלח|מחק|דביק|אתחל|עביר|שמור|שתף|תחיל|קליט|אשר|עבור|עבר|כבה|כב|דלג|סמן|סמנ)[יו]?|מאשר(?:ת)?|קוד אישור)|(?:ש?תעש[היו] )?(?:קליק|לחיצה) (?:ימני|שמאלי|כפול)[הת]?|למחוק|להדביק|לאשר|לשלוח|לסגור|ה?סיסמ(?:ה|אות)|אישור|אופציות|ההוא|ההיא|במקום|להקליט|להפעיל|לחיצה|ללחוץ|לבחו?ר|להקליק|תיקיי?ה|תיקיות|rename|לשנות שם|לטאב|לשונית|שלח|מחק|להעביר)\b",
    re.I,
)


# Mixed work notes usually start with a noun phrase, a preposition or a
# first-person past tense. Never promote a rejected command to an action.
NOTE = re.compile(
    r"^(?:[בלמ][-־][A-Za-z]|(?:[א-ת]{2,}תי|[א-ת]{2,}נו|ה[א-ת]{2,}|זה|זאת|אלה|אלו|אצלי|אצלנו|חסר[ה]?|אתם|אתן|אנחנו|מבחינתי|לפי|שווה|כדאי|כל|מה דעת[א-ת]+|כשאני|משום מה|מוזר)\b)"
)
# A Hebrew article on a single borrowed word is common in unrelated
# conversation. Require another Latin word in the original utterance
# before treating such a noun phrase as a mixed work note.
ARTICLE_NOUN = re.compile(r"^ה[-־ ][A-Za-z]{2,}\b.+\b[A-Za-z]{2,}\b")
# An implicit offer can expose a credential even if nobody approves it.
# Veto the entire pair, including a competing paraphrase or glossary output.
CREDENTIAL = re.compile(
    r"\b(?:(?:(?:access|refresh|auth|secret|bearer|session)[ _-]?)?tokens?|"
    r"(?:api|private|access|secret)[ _-]?keys?|secrets?|passwords?|passcodes?|credentials?|"
    r"ו?[בכלמ]?ה?(?:טוקן|טוקנים|אסימון גישה|מפתח פרטי|מפתח גישה|סיסמ(?:ה|אות)))\b",
    re.I,
)
NOTE_CONTROL = re.compile(
    r"\b(?:open|launch|run|close|click|save|paste|share|passwords?|submit|buy|pay|"
    r"אשר|בצע|שמור|לחץ|לחצי|פתח|הפעל|הדבק|סגור|רכוש|שלם)\b",
    re.I,
)
UNFINISHED = re.compile(
    r"\b(?:אממ+|תיכף|שניי?ה|רגע|לא בטוח[ה]?|מה רציתי|עזוב|התחרטתי|איבדתי|בעצם|אולי|נו)\b|\.{2,}|…"
)


def draft(texts, hands, word, custom=()):
    """Only opt-in natural Hebrew prompts, never a tie between actionable decoders."""
    if any(parse(t, hands, word) for t in texts) or declines(texts, hands, word):
        return None
    eligible = []
    for text in texts:
        if not text or not text.isprintable() or incomplete(text, word):
            continue
        wake = WAKES[word].match(text)
        text = text[wake.end() :].strip() if wake else text.strip()
        if (
            WINDOW_REQUEST.match(text)
            or CREDENTIAL.search(text)
            or re.search(r"\b(?:רק אם|אך ורק אם|בתנאי ש\w+|only if|provided that)\b", text, re.I)
        ):
            return None
        if hands and not wake:
            continue
        if len(text) > 160:
            continue
        value = None
        if OPEN_REQUEST.match(text):
            value = render(text, custom, spoken=True)
            if not OPEN_WORK.search(value):
                return None
        if (
            len(text.split()) < 2
            or not re.match("[א-ת]", text)
            or not re.search(r"[א-ת]{2,}", text)
            or NOT_A_DRAFT.search(text)
            or re.search(r"[, ]תפתח[יו]?\b", text)
            and not OPEN_REQUEST.match(text)
            or UNFINISHED.search(text)
            or extra_step(text)
            or re.search(r"(?:[a-z0-9-]+\.)+[a-z]{2,}\b|(?:ב[- ]?כרום|ב[- ]?chrome)\s*$", text, re.I)
            or re.search(r"(?:https?://|[\\/@`<>{}])", text, re.I)
        ):
            continue
        if value is None:
            value = render(text, custom, spoken=True)
        if CREDENTIAL.search(value):
            return None
        note = len(text.split()) >= 4 and (
            (re.search("[a-zA-Z]{2}", text) and NOTE.search(text))
            or (ARTICLE_NOUN.match(text) and not NOTE_CONTROL.search(text) and not REVIEW_WORDS.search(text))
        )
        if UNSAFE_PREFIX.search(text) or not (PROMPT.search(value) or TECH_REQUEST.search(value) or note):
            continue
        if value and len(value) <= 160 and value.isprintable():
            eligible.append(value)
    if len(set(eligible)) == 1:
        return Command("type", eligible[0])
    return None


def draft_command(command, texts, hands, word, custom=()):
    if command is None:
        return draft(texts, hands, word, custom)
    if command.kind == "type":
        if any((payload := dictation(t, word)) and payload == (command.value, True) for t in texts):
            return command
        text = render(command.value, custom, spoken=True)
        return Command("type", text) if text and len(text) <= 160 and text.isprintable() else None
    return command
