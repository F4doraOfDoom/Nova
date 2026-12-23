"""Closed language for local navigation. Only full phrases can produce a shortcut.
Do not rewrite URLs, dictated text, the contents of an ask request, or an approval number.
"""

from __future__ import annotations

import re

# Small compositional patterns cover common Hebrew and mixed-script forms.
# There is intentionally no nearest-word match or free-form model fallback.
TAB = r"(?:טאב|tab|לשונית|כרטיסי[י]?ה)"
SLIDE = r"(?:שקף|שקופית|slide)"
SHEET = r"(?:גי?ליון|sheet|worksheet)"
NEXT = r"(?:ה?בא[ה]?|הבאה|next)"
PREV = r"(?:ה?קוד(?:ם|מת)|previous)"
GOTO = (
    r"(?:(?:ת?עבור|ת?עבר[יו]|ת?דלג[יו]?|קפוץ|קפצ[יו]|עבור שוב|קח[יו]? אותי|תעביר[יו]? אותי) (?:רגע )?ל[- ]?)?"
)
BACK = r"(?:ת?חזור|ת?חזר[יו]|אחורה)"
AHEAD = r"(?:[תה]תקד(?:ם|מ[יו])|נתקדם|קדימה)"
OPEN = r"(?:ת?פתח[יו]?|צור|תיצור|תיצר[יו])"
DO = r"תעש[היו]"
FIND = r"(?:ת?חפש[יו]?|חיפוש)"
SELECTED = r"(?:בחירה|(?:טקסט|תא|תאים|פסקה) (?:שבחרתי|המסומ(?:ן|נת|נים)))"
SELECTION = rf"(?:ה{SELECTED}|מה שבחרתי|מה שמסומן)"
RETURN_TO = rf"(?:{GOTO}|{BACK} (?:רגע )?ל[- ]?)"
EN_REQUEST = r"(?:(?:can|could|would) you (?:please )?)?"


def relative(item, forward):
    # A directional prefix must agree with the destination. Never strip
    # arbitrary leading words, corrections, or a second instruction.
    verb, target, direction = (AHEAD, NEXT, "קדימה") if forward else (BACK, PREV, "אחורה")
    return (
        rf"(?:{GOTO}|{verb} (?:רגע )?ל[- ]?)ה?{item} {target}"
        rf"|(?:(?:{verb}|קח[יו]? אותי) )?{item} אח(?:ד|ת) {direction}"
    )


def formatting(style):
    return (
        rf"(?:שים|שימי|שימו|תעביר[יו]?|העבר|הפוך|{DO}) (?:את )?(?:הטקסט |הבחירה |זה )?[בל][- ]?{style}"
        rf"|{DO} (?:את )?(?:הטקסט|הבחירה|זה) {style}"
        rf"|(?:תן|תני|תנו) {style} ל(?:תא הזה|בחירה|טקסט המסומן|פסקה המסומנת)"
    )


PATTERNS = {
    "new tab": rf"{OPEN} (?:לי )?(?:עוד )?{TAB}(?: חדש[ה]?)?|{EN_REQUEST}(?:open|create) (?:me )?(?:a new|another) (?:browser )?tab(?: for me)?",
    "next tab": relative(TAB, True) + r"|(?:go|move|switch) one tab to the right",
    "previous tab": relative(TAB, False)
    + rf"|{RETURN_TO}ה?{TAB} (?:אח[דת] )?אחורה|(?:go|move|switch) one tab to the left",
    "tab 1": rf"{RETURN_TO}ה?{TAB} (?:ה?ראשו(?:ן|נה)|ראשונה)|go to (?:the )?(?:first|leftmost) tab",
    "tab 9": rf"{RETURN_TO}ה?{TAB} ה?אחרו(?:ן|נה)",
    "close tab": rf"(?:סגור|תסגור|תסגרי|סגרי) (?:לי )?(?:רק )?(?:את )?ה?{TAB}(?: ה(?:נוכחי[ת]?|זה|זאת))?",
    "reopen tab": rf"(?:פתח שוב|תחזיר|החזר|שחזר|תשחזר|תשחזרי) (?:את )?ה?{TAB}(?: שסגרתי(?: בטעות)?| האחרו(?:ן|נה) שנסגר[ה]?)?",
    "address bar": r"(?:תבחר|סמן|תסמן|בחר|פתח) (?:את )?(?:ה[- ]?url ב)?שורת (?:ה)?כתובת|focus (?:the )?(?:url|address) bar",
    "reload page": rf"(?:ת?רענ(?:ן|ני|נו)|{DO} (?:את )?(?:ה[- ]?)?(?:refresh|רי?פרש))(?: (?:את )?(?:ה|ל)?(?:עמוד|דף|טאב)(?: הזה)?)?",
    "find": rf"{FIND} (?:טקסט )?(?:רק )?ב(?:תוך )?ה?(?:עמוד|דף|מסמך|קובץ)(?: הזה)?|{EN_REQUEST}(?:search|find) (?:only )?(?:within|inside|in) (?:this|the current) (?:file|document|page|pdf)",
    "reset zoom": r"(?:תאפס|אפס) (?:את )?ה?זום|(?:החזר|תחזיר) (?:את )?ה?זום(?: בדפדפן)? ל(?:מאה אחוז|100)",
    "copy": rf"(?:תעתיק[יו]?|העתק|העתיק[יו]) (?:את )?{SELECTION}|{DO} copy ל{SELECTED}|copy (?:the )?(?:selection|selected (?:text|cells?|paragraphs?))",
    "paste": r"(?:הדבק|הדביק[יו]|תדביק[יו]?)(?: (?:את זה )?(?:פה|כאן))?(?: (?:את )?(?:מה שהעתקתי|(?:מה שיש ב|מה ש|התוכן מ)(?:ה)?[- ]?(?:לוח|clipboard|קליפבורד)))?",
    "select all": r"(?:ת?(?:סמן|סמנ[יו]|בחר[יו]?)) (?:לי )?(?:את )?(?:כל הטקסט|הכו?ל|כל המסמך)",
    "select to end of line": r"(?:תסמן|סמן|בחר) (?:מכאן )?עד (?:סוף|לסוף) השורה",
    "start of text": r"(?:קח אותי|עבור|תעבור|קפוץ) לתחילת ה(?:קובץ|מסמך|טקסט)",
    "end of text": r"(?:קח אותי|עבור|תעבור|קפוץ) לסוף ה(?:קובץ|מסמך|טקסט)",
    "undo": r"(?:תחזיר[יו]?|החזר|ת?בטל[יו]?) (?:את )?(?:הפעולה|השינוי|הצעד) האחרו(?:ן|נה)(?: אחורה)?|בטל פעולה|ביטול פעולה|תעש[היו] (?:undo|אנדו)",
    "redo": r"(?:תעש[היו]|בצע) (?:redo|רידו)|בצע שוב את הפעולה האחרונה",
    "bold": formatting(r"(?:bold|בולד|מודגש[ת]?|כתב מודגש)"),
    "italic": formatting(r"(?:italic|איטליק|נטוי[ה]?|כתב נטוי)"),
    "new document": r"(?:(?:תפתח|פתח|צור|תיצור) (?:לי )?|עוד )?מסמך (?:חדש|ריק)(?: ב[- ]?(?:וורד|word))?",
    "new workbook": r"(?:(?:תפתח|פתח|צור|תיצור) (?:לי )?)?(?:קובץ (?:excel|אקסל) (?:ריק|חדש)|חוברת (?:עבודה )?(?:חדשה|ריקה))",
    "next sheet": relative(SHEET, True),
    "previous sheet": relative(SHEET, False),
    "next slide": relative(SLIDE, True) + rf"|(?:אפשר )?להתקדם ל[- ]?{SLIDE} {NEXT}",
    "previous slide": relative(SLIDE, False) + rf"|{BACK} {SLIDE} אח(?:ד|ת)",
    "start slides": r"(?:התחל|תתחיל[יו]?|הפעל|תפעיל[יו]?|הצג|תציג[יו]?) (?:את )?ה?מצגת(?: מההתחלה| מהשקף הראשון)?",
    "present from here": rf"(?:(?:תתחיל[יו]?|התחל) להציג|הצג|תציג[יו]?) מ(?:ה[- ]?)?(?:{SLIDE}|סלייד) (?:הזה|הנוכחי)",
    "new email": rf"{OPEN} (?:לי )?(?:חלון לכתיבת |טיוטה של )?(?:הודעת דואר|מייל|אימייל|email)(?: חדש[ה]?)?|{EN_REQUEST}(?:start|compose|create) (?:a )?new (?:e-?mail|message)",
    "reply": rf"(?:תשיב[יו]?|השב|ענה|תענ[היו]) ל(?:מייל|הודעה|אימייל)(?: הנוכחי[ת]?)?|(?:ת?פתח[יו]?|{DO}) (?:לי )?(?:reply|ריפליי|תשובה|השב)(?: ל(?:שולח|(?:מייל|הודעה)(?: הנוכחי[ת]?| הזה| הזאת)?))?|(?:let me )?(?:reply to|answer) (?:this|the current) (?:e-?mail|message)",
    "file picker": r"(?:פתח|תפתח) (?:את )?(?:חיפוש הקבצים|בחירת קובץ|quick open)|(?:אפשר )?לבחור קובץ לפי (?:ה)?שם(?: שלו)?",
    "project search": rf"{FIND} ב(?:כל )?(?:קבצי הפרויקט|הקבצים(?: של הפרויקט| בפרויקט)?|ה?פרויקט)",
    "go to line": r"(?:תפתח|פתח) (?:את )?(?:התיבה של )?(?:מעבר לשורה|go to line)",
    "palette": r"(?:ת?פתח[יו]?|הצג|תציג[יו]?) (?:לי )?(?:את )?(?:ה[- ]?)?(?:command palette|לוח הפקודות|רשימת הפקודות)",
    "maximize": r"(?:תגדיל|הגדל|תפרוס|פרוס) (?:את )?ה?חלון(?: (?:על כל המסך|למסך מלא))?",
}
RULES = [(re.compile(pattern), key) for key, pattern in PATTERNS.items()]


def shortcut(line):
    if len(line) > 96:
        return None
    return next((key for pattern, key in RULES if pattern.fullmatch(line)), None)


def courtesy(line):
    line = re.sub(r"^(?:please|בבקשה)[ ,]+", "", line)
    line = re.sub(r"[ ,]+(?:please|בבקשה|תודה)$", "", line)
    return line.replace(" בבקשה ", " ")


def is_label(text):
    if text.casefold() in {"don’t save", "don't save"}:
        return True
    if re.fullmatch(
        r"(?:(?:this|that|the first|the second|the third|the other|the left|the right|the last|the next)(?: one)?|it|them|here|there|זה|זאת|זו|ההוא|ההיא|שם|כאן|ה?ימני[ת]?|ה?שמאלי[ת]?|ה?ראשו[ןנ]ה?|ה?שני(?:יה)?|ה?שדה ה?בא|ה?כפתור ה?בא)",
        text,
        re.I,
    ):
        return False
    if re.fullmatch(
        r"(?:the )?(?:first|second|third|fourth|last|next|previous|other|left|right|upper|lower)(?: (?:one|field|control|button|item|link|checkbox))?",
        text,
        re.I,
    ):
        return False
    # No conjunctions, relative spatial descriptions, review codes or extra instructions.
    return not extra_step(text) and not re.search(
        r"\b(?:and|then|or|after|before|if|when|twice|times|but|instead|don['’]t|except|unless|not|ולא|ואל|אם|אבל|לפני|פעמיים|בתנאי|אחרי|כש[א-ת]*|לא(?= )|אלא|ואז|ואחר|או|אחר כך|בלי|במקום|הימני יותר|השמאלי יותר|הראשון שמופיע)\b",
        text,
        re.I,
    )


def extra_step(value):
    # For a literal sentence containing control instructions the user
    # can quote it. Unquoted changes to a different field need a new turn.
    if re.search(
        r"\b(?:(?:in|into|to) (?:the )?(?:next|first|previous|last|second) (?:field|box|input)|"
        r"[בל]שדה ה(?:בא|קודם|אחרון|ראשון|שני)|(?:ואז|אחר כך) (?:אנטר|enter|טאב|tab|ת?עב(?:ור|ר[וי])|ת?דלג[יו]?))\b",
        value,
        re.I,
    ):
        return True
    return bool(
        re.search(
            r"\b(?:(?:and |then )(?:press|click|send|submit|run|hit|delete|close|open|switch|save|paste)|(?:ו|ואז |אחר כך |and |then )(?:ת?שלח[יו]?|ת?לח(?:ץ|צ[יו])|ת?פתח[יו]?|ת?סג(?:ור|ר[יו])|ת?מחק[יו]?|ת?רי(?:ץ|צ[יו])|הקש[יו]?|תקיש[יו]?))\b",
            value,
            re.I,
        )
    )
