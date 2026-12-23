"""Everyday Windows controls. Only complete, explicit utterances map to fixed keys.

These destinations are independent of the user's text. The Windows executor
checks foreground, target and approval again before using a mapped shortcut.
"""

from __future__ import annotations

import re

SYSTEM = {
    "settings": (91, 73),
    "accessibility settings": (91, 85),
    "search": (91, 83),
    "task view": (91, 9),
    "snap left": (91, 37),
    "snap right": (91, 39),
    "move window left": (91, 16, 37),
    "move window right": (91, 16, 39),
    "volume down": (174,),
    "volume up": (175,),
    "mute": (173,),
    "play pause": (179,),
    "next track": (176,),
    "previous track": (177,),
    "cut": (17, 88),
    "print": (17, 80),
    "context menu": (16, 121),
}
BROWSER = {
    "open downloads": (17, 74),
    "history": (17, 72),
    "bookmarks": (17, 16, 79),
    "bookmark page": (17, 68),
    "full screen": (122,),
    "new browser window": (17, 78),
    "find next": (114,),
    "find previous": (16, 114),
}
# Preserve an explicitly named browser in the proposal until both the
# preview and dispatch have checked the actual foreground process.
CHROME_ONLY = {
    "open chrome downloads": "open downloads",
    "new chrome window": "new browser window",
    "new chrome tab": "new tab",
}
# Page history and PDF paging have different default bindings. Keep the
# original intent until the foreground executable is known.
READING = {"top of page": "start of text", "bottom of page": "end of text"}
PAGE_STEP = {
    "page forward": ("forward", "page down"),
    "page back": ("back", "page up"),
}


def key_for(key, image):
    """Return the underlying binding after the caller validates the application."""
    if key in PAGE_STEP:
        return PAGE_STEP[key][int(image in WINDOWS["pdf"][1])]
    return CHROME_ONLY.get(key, READING.get(key, key))


EXPLORER = {
    "go up": (18, 38),
    "rename": (113,),
    "file properties": (18, 13),
    "new folder": (17, 16, 78),
    "preview pane": (18, 80),
    "select path": (18, 68),
    "search files": (17, 69),
    "refresh folder": (116,),
    "open folder window": (17, 78),
}
# Per-editor default bindings. Ctrl+Shift+S is Save All in Notepad++.
# A missing executable must never fall back to another editor's shortcut.
EDITOR = {
    "save as": {
        "notepad++.exe": (17, 18, 83),
        "notepad.exe": (17, 16, 83),
        "code.exe": (17, 16, 83),
        "code - insiders.exe": (17, 16, 83),
    },
    "replace": {
        "notepad++.exe": (17, 72),
        "notepad.exe": (17, 72),
        "code.exe": (17, 72),
        "code - insiders.exe": (17, 72),
        "winword.exe": (17, 72),
    },
}
TOGGLES = {"mute", "play pause"}
WINDOWS = {
    "file explorer": ("File Explorer", {"explorer.exe"}, "file explorer|explorer|סייר הקבצים|סייר קבצים"),
    "notepad": ("Notepad", {"notepad.exe"}, "notepad|פנקס רשימות|פנקס הרשימות|נוטפד|נוטפאד"),
    "calculator": (
        "Calculator",
        {"calculatorapp.exe", "calculator.exe", "calc.exe"},
        "calculator|מחשבון|המחשבון",
    ),
    "edge": ("Edge", {"msedge.exe"}, "microsoft edge|edge|אדג|אדג׳|אדג'"),
    "photos": ("Photos", {"photos.exe", "microsoft.photos.exe"}, "photos|תמונות|אפליקציית התמונות"),
    "spotify": ("Spotify", {"spotify.exe"}, "spotify|ספוטיפיי|ספוטיפי"),
    "pdf": ("Acrobat", {"acrord32.exe", "acrobat.exe"}, "adobe acrobat|acrobat|אקרובט"),
    "paint": ("Paint", {"mspaint.exe"}, "paint|צייר|הצייר"),
    "vlc": ("VLC", {"vlc.exe"}, "vlc|נגן וי אל סי"),
}

OPEN = r"(?:open|show|bring up|pull up|take me to|go to)(?: me)? (?:the )?"
HE_OPEN = r"(?:ת?פתח[יו]?|תרא[הי]|הצג|תציג[יו]?|תעל[הי]|אפשר לראות|אפשר לפתוח)(?: לי)? (?:רגע )?(?:את )?"
MOVE = r"(?:(?:go|switch|jump|move|take me|skip) to (?:the )?)?"
HE_MOVE = r"(?:(?:ת?עבור|ת?עברי|תחזור|תחזרי|קח אותי|קחי אותי|ת?דלג[יו]?|תעבירי? אותי) ל[- ]?)?"
FILE = r"(?:the |this )?(?:file|item|folder|selection)"
ITEM = r"(?:file|folder|item)"
HE_ITEM = r"(?:קובץ|תיקיי?ה|פריט)"
HE_MARKED = r"(?:שבחרתי|שסימנתי|שנבחרה?|המסומ(?:ן|נת))"
HE_FILE = rf"ה{HE_ITEM}(?: הזה| הזאת| הזו| {HE_MARKED})?"
HE_CHROME = r"ב[- ]?(?:כרום|chrome|google chrome|גוגל כרום)"
SOUND = r"(?:ה[- ]?)?(?:ווליום|עוצמת הקול|קול|volume|סאונד|שמע)"
AMOUNT = r"(?: לי)?(?: קצת| טיפה| מעט)? (?:את )?"
TRACK = r"(?:ה[- ]?)?(?:שיר|קטע|טראק|track|song)"


# Choose a direction only when the whole phrase identifies the object.
# "Show screen 2" changes Nova's grid, "move this window" moves a window.
def placements():
    for side, direction, adjective, toward in (
        ("left", "שמאל", "שמאלי", "שמאלה"),
        ("right", "ימין", "ימני", "ימינה"),
    ):
        yield (
            "snap " + side,
            (
                rf"snap (?:to (?:the )?)?{side}"
                rf"|(?:הצמד|הצמיד[יו]|תצמיד[יו]?) (?:ל{direction}|{toward})"
                rf"|(?:snap|dock) (?:this |the )?(?:current )?window (?:to the )?{side}"
                rf"|(?:put|place|snap) (?:this |the )?window (?:on|in|to) (?:the )?{side} half of (?:the |my )?(?:screen|display)"
                rf"|(?:שים|שימי|תשים|תשימי) (?:את )?ה?חלון(?: הזה)? ב(?:חצי|חלק) ה{adjective} של המסך"
                rf"|(?:הצמד|תצמיד|תצמידי) (?:את )?ה?חלון(?: הזה)? ל(?:צד )?{direction}"
            ),
        )
        yield (
            "move window " + side,
            (
                rf"(?:move|put|send) (?:this |the )?(?:current )?window (?:to|on) (?:the |my )?"
                rf"(?:{side} (?:monitor|screen|display)|(?:monitor|screen|display) on the {side})"
                rf"|(?:העבר|תעבירי?|העברי|תעיף|תעיפי)(?: לי)? (?:את )?ה?חלון(?: הזה)? למסך (?:ה{adjective}|ש?מ{direction})"
            ),
        )


PATTERNS = {
    **dict(placements()),
    "settings": rf"{OPEN}(?:my )?(?:windows |system )?settings|(?:{HE_OPEN}|(?:ת?יכנסי?|כנסי?|קח אותי|קחי אותי)(?: רגע)? ל[- ]?)(?:ה[- ]?)?(?:הגדרות|settings)(?: (?:של )?(?:מערכת|המערכת|ווינדוס|windows|המחשב))?",
    "accessibility settings": rf"{OPEN}(?:windows )?(?:accessibility|ease of access)(?: settings)?|(?:{HE_OPEN}|תרא[הי] לי איפה משנים )(?:(?:הגדרות|אפשרויות) )?ה?נגישות",
    "search": rf"(?:הפעל|תפעיל[יו]?) (?:את )?windows search|{OPEN}(?:windows|system) search|{HE_OPEN}(?:את )?(?:ה)?חיפוש ב(?:ווינדוס|מחשב|windows)",
    "file explorer": rf"{OPEN}(?:windows |file )?explorer|{HE_OPEN}(?:ה?סייר (?:ה)?קבצים|file explorer|explorer|אקספלורר|סייר)",
    "show desktop": rf"{OPEN}(?:my )?desktop|{HE_OPEN}(?:את )?שולחן (?:ה)?עבודה|{HE_MOVE}שולחן העבודה",
    "task view": rf"{OPEN}task view|{HE_OPEN}(?:תצוגת המשימות|תצוגת משימות)",
    "volume up": rf"(?:raise|increase|turn up) (?:the )?(?:sound|volume)|turn (?:the )?(?:sound|volume) up(?: a (?:little|bit|notch))?|(?:make (?:the )?(?:sound|volume) )?(?:a little |slightly )?louder|(?:ת?גבירי?|הגבר|תעל[הי]|תרים|תרימי){AMOUNT}{SOUND}(?: קצת)?",
    "volume down": rf"(?:lower|decrease|reduce|turn down) (?:the )?(?:sound|volume)|turn (?:the )?(?:sound|volume) down(?: a (?:little|bit|notch))?|(?:make (?:the )?(?:sound|volume) )?(?:a little |slightly )?quieter|(?:תנמי(?:ך|כי)|הנמך|תורידי?|תקטי(?:ן|ני)){AMOUNT}{SOUND}(?: קצת)?",
    "mute": r"toggle (?:speaker )?mute|(?:החלף|החליפ[יו]|תחליף|תחליפ[יו]) (?:את )?מצב (?:ה)?השתקה",
    "play pause": r"toggle (?:playback|play[ /]pause)|(?:החלף|החליפ[יו]|תחליף|תחליפ[יו]) בין (?:נגינה|ניגון|הפעלה) להשהיה",
    "next track": rf"{MOVE}next (?:song|track)|skip (?:this )?(?:song|track)|{HE_MOVE}{TRACK} הבא",
    "previous track": rf"(?:back to (?:the )?|{MOVE})previous (?:song|track)|{HE_MOVE}{TRACK} הקודם",
    "new folder": r"(?:make|create|add) (?:a )?(?:new )?folder(?: (?:right )?here)?|(?:ת?צור|תיצור|תיצרי|ת?פתח[יו]?|תכין|תכיני|הוסף) (?:לי )?(?:(?:כאן|פה) )?(?:(?:תיקיי?ה|folder) חדש[ה]?|new folder)(?: כאן| פה)?|תיקיי?ה חדשה",
    "rename": rf"(?:i['’]d like to |let me )?(?:rename (?:the )?selected {ITEM}|change (?:the )?selected {ITEM}['’]s name)|rename {FILE}|(?:שנה|שני|תשנה|תשני|(?:תן לי |תני לי |אפשר )?לשנות) (?:את )?(?:ה)?שם (?:של |ל)?{HE_FILE}|(?:תעשה|תעשי|(?:אפשר )?לעשות) rename(?: ל{HE_ITEM}(?: {HE_MARKED})?)?",
    "file properties": rf"{OPEN}(?:file |folder |item )?properties(?: (?:of|for) (?:this|the selected) {ITEM})?|{HE_OPEN}(?:ה[- ]?)?(?:מאפיינים|properties)(?: של {HE_FILE})?",
    "go up": r"(?:go |move )?up (?:one |a )?(?:folder(?: level)?|level)|(?:open|go to) (?:the )?parent folder|(?:take me|go|move) (?:one |a )?(?:folder|level) higher|חזרה לתיקיי?ה שמעל(?: זאת| זו)?|(?:עלה|תעלה|תעלי|עבור|תעבור|תעברי) (?:לתיקי[י]?ת האב|תיקיי?ה אחת למעלה|רמה אחת למעלה)",
    "preview pane": rf"(?:{OPEN}|toggle )preview pane|{HE_OPEN}(?:חלונית )?תצוגה מקדימה",
    "select path": r"(?:select|focus) (?:the )?(?:folder path|path bar)|(?:בחר|תבחרי?|סמן|תסמני?) (?:את )?(?:ה)?נתיב(?: של התיקייה)?",
    "search files": r"(?:find|search)(?: for)? files|search (?:in )?this folder|(?:חפש|תחפשי?|חיפוש) (?:בתיקיי?ה(?: הזאת)?|קבצים בתיקיי?ה)",
    "refresh folder": r"refresh (?:the |this )?folder|(?:רענן|תרענן|תרענני) (?:את )?התיקיי?ה",
    "open folder window": r"open (?:a )?new (?:file )?explorer window|פתח חלון סייר חדש",
    "print": rf"(?:{OPEN}print (?:dialog|preview)|print (?:this |the )?(?:document|page|file))|(?:הדפס|תדפיסי?)(?: (?:את )?(?:ה)?(?:מסמך|עמוד|קובץ)(?: הזה)?)?|{HE_OPEN}(?:את )?(?:חלון|תיבת) ה?הדפסה(?: של ה?[- ]?(?:pdf|קובץ|מסמך))?",
    "cut": r"cut (?:the )?(?:selected text|selection|selected files)|(?:גזור|תגזור|תגזרי)(?: (?:את )?(?:הטקסט המסומן|הבחירה|מה שבחרתי))?",
    "context menu": rf"{OPEN}(?:context|right click) menu|{HE_OPEN}(?:תפריט (?:ה)?הקשר|תפריט קליק ימני)",
    "save as": r"save (?:this|the current (?:file|document)) (?:under|with) (?:another|a new|a different) name|(?:תעש[היו]|בוא[וי]? נעשה) save as(?: ל(?:מסמך|קובץ))?|(?:open )?save as(?: dialog)?|(?:שמור|תשמור|תשמרי) בשם(?: אחר| חדש)?",
    "replace": rf"(?:{OPEN})?(?:find and replace|replace dialog)|(?:{HE_OPEN})?(?:(?:ה?חלון|ה?תיבה) של )?(?:חפש והחלף|חיפוש והחלפה)",
    "open chrome downloads": rf"{OPEN}(?:(?:my )?(?:google )?chrome downloads(?: page)?|(?:my )?downloads(?: page)? (?:in|on) (?:google )?chrome)|{HE_OPEN}(?:ה[- ]?)?(?:הורדות|downloads) {HE_CHROME}",
    "new chrome window": rf"{OPEN}(?:(?:a )?new|another) (?:(?:google )?chrome window|window in (?:google )?chrome)|{HE_OPEN}(?:חלון חדש|window חדש|new window) {HE_CHROME}",
    "new chrome tab": rf"{OPEN}(?:(?:a )?new|another) (?:(?:google )?chrome tab|tab in (?:google )?chrome)|{HE_OPEN}(?:טאב חדש|לשונית חדשה|כרטיסיי?ה חדשה|tab חדש|new tab) {HE_CHROME}",
    "history": rf"{OPEN}(?:(?:my|browser|browsing) )?history|{HE_OPEN}(?:ה)?היסטורי(?:ה|ית הגלישה|ת הגלישה)(?: בדפדפן)?",
    "open downloads": rf"(?:{OPEN}|where are )(?:my )?(?:browser )?downloads(?: page)?|{HE_OPEN}(?:ה[- ]?)?(?:הורדות|downloads)(?: בדפדפן)?",
    "bookmarks": rf"{OPEN}(?:my )?(?:bookmarks|bookmark manager)|{HE_OPEN}(?:ה[- ]?)?(?:סימניות|מנהל הסימניות|bookmarks)(?: שלי)?",
    "bookmark page": r"bookmark (?:the |this )?page|save (?:the |this )?page as a bookmark|(?:שמור|הוסף|תוסיף|תוסיפי) (?:את )?ה?(?:דף|עמוד)(?: הזה)? ל(?:סימניות|מועדפים)",
    "full screen": r"(?:toggle |enter |exit |go )?full ?screen(?: mode)?|(?:עבור ל|תעבור ל|תעברי ל|צא מ|תצא מ|תצאי מ)?מסך מלא",
    "new browser window": rf"{OPEN}(?:a )?new (?:browser )?window|{HE_OPEN}חלון חדש בדפדפן",
    "find next": r"(?:find |go to )?next (?:match|result|occurrence)|(?:עבור ל|תעבור ל)?תוצא(?:ה|ת החיפוש) הבאה",
    "find previous": r"(?:find |go to )?previous (?:match|result|occurrence)|(?:עבור ל|תעבור ל)?תוצא(?:ה|ת החיפוש) הקודמת",
    "page down": r"(?:go |move |scroll )?(?:one )?page down|advance (?:by )?(?:a |one )?page|(?:go to )?(?:the )?next page|(?:רד|תרד|תרדי) (?:עמוד|דף)(?: אחד)?|(?:תמשי(?:ך|כי) )?(?:לעמוד|עמוד|לדף|דף) הבא",
    "page up": r"(?:go |move |scroll )?(?:one )?page up|(?:go to )?(?:the )?previous page|(?:עלה|תעלה|תעלי) (?:עמוד|דף)(?: אחד)?|(?:לעמוד|עמוד|לדף|דף) הקודם",
    "tab": rf"{MOVE}next (?:field|input|control)|{HE_MOVE}ה?שדה הבא(?: בטופס)?",
    "back tab": rf"{MOVE}previous (?:field|input|control)|(?:jump|go|move) back (?:one |a )(?:field|input|control)|{HE_MOVE}ה?שדה הקודם(?: בטופס)?",
    "home": r"(?:go to )?(?:the )?(?:start|beginning) of (?:this |the )?line|(?:(?:ת?עבור|ת?עברי|ת?קפוץ|ת?קפצי) ל)?תחילת השורה(?: הנוכחית)?",
    "end": r"(?:go to )?(?:the )?end of (?:the |this )?line|(?:(?:ת?עבור|ת?עברי|ת?קפוץ|ת?קפצי) ל)?סוף השורה(?: הנוכחית)?",
    "escape": r"(?:press |hit )?esc|(?:dismiss|cancel) (?:the |this |the current )?dialog(?: box)?|(?:בטל|תבטל[יו]?|סגור|תסגרי) (?:את )?תיבת הדו[- ]?שיח(?: הזאת)?|(?:לחצי? על |תלחצי? על )?אסקייפ",
    "maximize": r"maximi[sz]e (?:this |the )?window|(?:תגדיל|תגדילי|תפרוס|תפרסי) (?:את )?ה?חלון(?: הזה| הנוכחי)?(?: לגודל ה(?:מרבי|מקסימלי))?",
    "switch windows": r"switch (?:between (?:the )?open windows|to (?:the )?previous window)|(?:תחליפ[יו]?|תחליף|החלף|ת?עבור|תעברי) בין (?:ה)?חלונות(?: הפתוחים)?",
    "minimize": r"minimi[sz]e (?:this |the )?window|(?:מזער|תמזער|תמזערי) (?:את )?ה?חלון(?: הזה| הנוכחי)?(?: לשורת המשימות)?",
}

# Readability, files, controls and media. Each expression names one
# complete request. Do not use these as free substitutions inside a draft.
CONTENT = r"(?:the )?(?:font|text|print|letters)"
WEBPAGE = r"(?:(?:this|the|current) )?(?:web ?page|page|site)"
HE_PAGE = r"ה?(?:דף|עמוד|אתר)(?: הזה| הנוכחי)?"
HE_SIZE = r"(?: לי)?(?: קצת| טיפה)? (?:את )?(?:ה)?(?:כתב|טקסט|פונט|גופן|תצוגה|גודל הטקסט|גודל הכתב)"


def key_presses():
    # Explicit key names only. Do not interpret arbitrary button labels as keys.
    for key, name in (
        ("space", "space ?bar|space|רווח"),
        ("enter", "enter|אנטר"),
        ("home", "home"),
        ("end", "end"),
        ("tab", "tab|טאב"),
        ("escape", "escape|esc|אסקייפ"),
        ("backspace", "backspace|back space"),
        ("up", "up|למעלה"),
        ("down", "down|למטה"),
        ("left", "left|שמאלה"),
        ("right", "right|ימינה"),
    ):
        arrow = key in {"up", "down", "left", "right"}
        suffix = r"(?: arrow)?" if arrow else ""
        noun = r"(?:מקש|חץ)" if arrow else "מקש"
        tap = r" arrow(?: key)?| key" if arrow else " key"
        yield (
            key,
            (
                rf"(?:(?:press|hit) (?:the )?(?:{name}){suffix}(?: key)?"
                rf"|tap (?:the )?(?:{name})(?:{tap}))(?: once)?(?: for me)?"
                rf"|(?:הקש[יו]?|תקיש[יו]?|תן לחיצה(?: אחת)?|תני לחיצה(?: אחת)?|ת?לח(?:ץ|צ[יו]) פעם אחת) "
                rf"על (?:ה?{noun} )?(?:{name})(?: במקלדת)?"
            ),
        )


def form_field(previous):
    position = "previous" if previous else "next"
    direction = "(?: back)?" if previous else ""
    return (
        rf"(?:put|move|shift|set) (?:the )?focus{direction} (?:to|in|on) (?:the )?{position} "
        rf"(?:box|field|input|control)(?: (?:on|in) (?:this|the) form)?"
    )


def page_step(up):
    direction, verb = ("up", "תעל[הי]|עלה") if up else ("down", "תרד[יו]?|רד")
    return (
        rf"(?:go|move|scroll) {direction} (?:one|a) page(?: in (?:this|the) document)?"
        rf"|(?:{verb}) (?:עמוד|דף)(?: אחד)? (?:במסמך|בקובץ)"
    )


ADDITIONAL = {
    "page up": page_step(True),
    "page down": page_step(False),
    "zoom page in": (
        rf"(?:make|show) (?:{CONTENT} on )?{WEBPAGE} (?:a little )?(?:larger|bigger)"
        rf"|(?:increase|enlarge) {CONTENT}(?: size)? on {WEBPAGE}|zoom in (?:on )?{WEBPAGE}"
        rf"|(?:תגדילי?|הגדל|הגדילי|תעלה|תעלי){HE_SIZE}(?: ב| של ){HE_PAGE}"
        rf"|(?:תגדילי?|הגדל|הגדילי)(?: לי)? (?:את )?{HE_PAGE}"
    ),
    "zoom page out": (
        rf"make (?:{CONTENT} on )?{WEBPAGE} (?:a little )?smaller"
        rf"|(?:decrease|reduce) {CONTENT}(?: size)? on {WEBPAGE}|zoom out (?:on )?{WEBPAGE}"
        rf"|(?:תקטי(?:ן|ני)|הקטן|הקטיני|תורידי?){HE_SIZE}(?: ב| של ){HE_PAGE}"
        rf"|(?:תקטי(?:ן|ני)|הקטן|הקטיני)(?: לי)? (?:את )?{HE_PAGE}"
    ),
    "top of page": (
        rf"(?:take me|go|scroll|jump)(?: back| up)? to (?:the )?(?:top|start|beginning) of {WEBPAGE}"
        rf"|(?:תחזירי? אותי|קח אותי|קחי אותי|ת?עבור|ת?עברי|תגלול|תגללי) ל(?:ראש|תחילת) {HE_PAGE}"
        rf"|(?:תעלה|תעלי|תגלול|תגללי)(?: למעלה)? עד (?:ראש|תחילת) {HE_PAGE}"
    ),
    "bottom of page": (
        rf"(?:take me|go|scroll|jump)(?: down)? to (?:the )?(?:bottom|end) of {WEBPAGE}"
        rf"|(?:קח אותי|קחי אותי|ת?עבור|ת?עברי|תגלול|תגללי|תרד|תרדי) לסוף {HE_PAGE}"
        rf"|(?:תרד|תרדי|תגלול|תגללי)(?: למטה)? עד סוף {HE_PAGE}"
    ),
    "page forward": r"(?:go|move) forward (?:one|a) page|(?:ת?עבור|ת?עברי|תתקדמי?) ל(?:דף|עמוד) הבא",
    "page back": r"(?:go|move) back (?:one|a) page|(?:ת?חזור|ת?חזר[יו]|תחזיר[יו]?(?: אותי)?) ל(?:דף|עמוד) הקודם",
    "address bar": r"let me (?:type|enter) (?:a |an )?(?:web address|url)|(?:תעבירי? אותי|ת?עבור|ת?עברי) לשורת (?:ה)?כתובת",
    "reopen tab": r"(?:bring back|restore|reopen) (?:the )?(?:tab i (?:just )?closed|(?:last |most recently )?closed tab)|(?:תחזירי?|שחזר[יו]?|תשחזר[יו]?)(?: לי)? (?:את )?ה?(?:טאב|לשונית|כרטיסיי?ה) שסגרתי(?: עכשיו| הרגע| בטעות)?",
    "file explorer": r"(?:show me|open|let me see) my files|(?:תרא[הי] לי|תציג[יו]? לי)(?: איפה)? (?:את )?ה?קבצים שלי",
    "search files": r"(?:let me )?(?:search|look in) (?:only )?this folder|(?:תחפשי?|חפשי?) (?:רק )?בתיקיי?ה (?:הזאת|הזו)",
    "rename": r"change (?:the )?name of (?:the )?selected (?:file|folder|item)|(?:תחליפי?|תשנ[הי]) (?:את )?השם של ה(?:קובץ|פריט|תיקיי?ה) (?:שבחרתי|המסומן|המסומנת)",
    "go up": r"(?:go back|take me back) to (?:the )?parent folder|(?:קח אותי|קחי אותי|תחזירי? אותי) לתיקיי?ת האב",
    "volume up": rf"make (?:the )?(?:sound|volume) (?:a bit|a little bit) louder|(?:תגביהי?|אפשר להגביר|אפשר להגביה){AMOUNT}{SOUND}(?: קצת)?",
    "volume down": rf"turn (?:the )?(?:sound|volume) down a little bit|make (?:the )?(?:sound|volume) (?:a bit|a little bit) quieter|אפשר להנמיך{AMOUNT}{SOUND}(?: קצת)?",
    "next track": rf"(?:תעבירי?|תקפצי?) ל{TRACK} הבא",
    "previous track": rf"(?:תעבירי?|תקפצי?) ל{TRACK} הקודם",
    "tab": form_field(False)
    + r"|(?:take me|go|move) to (?:the )?next (?:box|input|field)(?: (?:on|in) (?:this|the) form)?",
    "back tab": form_field(True)
    + r"|(?:take me|go|move) back to (?:the )?previous (?:box|field|input)|תחזירי? אותי לשדה הקודם(?: בטופס)?",
    "accessibility settings": rf"{OPEN}(?:windows )?accessibility options",
    "print": rf"{HE_OPEN}תצוגה (?:מקדימה )?לפני הדפסה",
}

for variants in (ADDITIONAL, dict(key_presses())):
    for key, pattern in variants.items():
        PATTERNS[key] = PATTERNS[key] + "|" + pattern if key in PATTERNS else pattern
RULES = [(re.compile(pattern), key) for key, pattern in PATTERNS.items()]


def shortcut(line):
    if len(line) > 100:
        return None
    line = re.sub(r"^(?:can|could|would) you (?:please )?", "", line)
    return next((key for pattern, key in RULES if pattern.fullmatch(line)), None)
