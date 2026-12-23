"""Strict local speech grammar and grid. No network, shell, or model-generated actions."""

import re
import unicodedata
from dataclasses import dataclass

from . import destinations, everyday, media
from .phrasing import courtesy, extra_step, is_label, shortcut
from .workplace import APP_KEYS, NAMES, SHORTCUTS, application_command


@dataclass(frozen=True)
class Command:
    kind: str
    value: str = ""
    show_grid: bool = False
    role: str = ""


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int

    def contains(self, point):
        x, y = point
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height

    def part(self, path):
        b = self
        for number in path:
            if number not in "123456789" or min(b.width, b.height) < 3:
                raise ValueError("Grid limit reached. Say show grid to start again.")
            row, col = divmod(int(number) - 1, 3)
            left = b.width * col // 3
            top = b.height * row // 3
            b = Box(b.x + left, b.y + top, b.width * (col + 1) // 3 - left, b.height * (row + 1) // 3 - top)
        return b

    def center(self):
        return self.x + self.width // 2, self.y + self.height // 2


DIGITS = {}
for i, names in enumerate(
    (
        "zero אפס",
        "one אחת אחד",
        "two שתיים שתים שניים שנים שתיי",
        "three שלוש שלושה",
        "four ארבע ארבעה",
        "five חמש חמישה",
        "six שש שישה",
        "seven שבע שבעה",
        "eight שמונה",
        "nine תשע תשעה",
    )
):
    for s in names.split():
        DIGITS[s] = str(i)
for i, name in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split(), 10
):
    DIGITS[name] = str(i)
DIGITS.update({"עשר": "10", "עשרה": "10", "ראשון": "1", "שני": "2", "שלישי": "3", "רביעי": "4"})


# A list takes a single number. A grid path takes successive cells.
LIST_NUMBERS = {key: num for key, num in DIGITS.items() if num != "0"}
LIST_NUMBERS.update({str(i): str(i) for i in range(1, 21)})
LIST_NUMBERS["עשרים"] = "20"
for ending, units in (
    ("עשר", "אחד שנים שלושה ארבעה חמישה שישה שבעה שמונה תשעה"),
    ("עשרה", "אחת שתים שלוש ארבע חמש שש שבע שמונה תשע"),
):
    for i, unit in enumerate(units.split(), 11):
        LIST_NUMBERS[f"{unit} {ending}"] = str(i)
LIST_NUMBERS.update({"שניים עשר": "12", "שתיים עשרה": "12"})


def digits(s):
    parts = re.split(r"[\s,.\-]+", s.strip())
    if not parts or len(parts) > 4:
        return ""
    nums = [p if re.fullmatch("[0-9]+", p) else DIGITS.get(p) for p in parts]
    return "".join(nums) if all(nums) else ""


# Only explicitly named keys and short chords are available. No raw sequence or shell command.
CHORDS = {
    **everyday.SYSTEM,
    **everyday.BROWSER,
    **everyday.EXPLORER,
    # Empty tuples require contextual dispatch instead of a generic chord.
    **{name: () for name in everyday.EDITOR},
    **{k: data[0] for k, data in SHORTCUTS.items()},
    "enter": (13,),
    "tab": (9,),
    "back tab": (16, 9),
    "space": (32,),
    "escape": (27,),
    "backspace": (8,),
    "delete": (46,),
    "new line": (13,),
    "end of text": (17, 35),
    "start of text": (17, 36),
    "next word": (17, 39),
    "previous word": (17, 37),
    "select to end of line": (16, 35),
    "up": (38,),
    "down": (40,),
    "left": (37,),
    "right": (39,),
    "home": (36,),
    "end": (35,),
    "page up": (33,),
    "page down": (34,),
    "select all": (17, 65),
    "copy": (17, 67),
    "paste": (17, 86),
    "undo": (17, 90),
    "redo": (17, 89),
    "save": (17, 83),
    "find": (17, 70),
    "new tab": (17, 84),
    "close tab": (17, 87),
    "reopen tab": (17, 16, 84),
    "address bar": (17, 76),
    "reload page": (17, 82),
    "zoom page in": (17, 187),
    "zoom page out": (17, 189),
    "reset zoom": (17, 48),
    **{"tab " + str(n): (17, 48 + n) for n in range(1, 10)},
    "next tab": (17, 9),
    "previous tab": (17, 16, 9),
    "back": (18, 37),
    "forward": (18, 39),
    "switch windows": (18, 9),
    "show desktop": (91, 68),
    "start menu": (91,),
    "file explorer": (91, 69),
    "maximize": (),
    "minimize": (),
}
ALIASES = {
    **APP_KEYS,
    "תפתח tab חדש": "new tab",
    "פתח tab חדש": "new tab",
    "תפתח לשונית": "new tab",
    "רענן את הדף": "reload page",
    "הטאב הבא": "next tab",
    "הטאב הקודם": "previous tab",
    "תעבור לטאב הבא": "next tab",
    "תעבור לטאב הקודם": "previous tab",
    "עבור לתאב הבא": "next tab",
    "תעבור ל tab הבא": "next tab",
    "תעבור ל tab הקודם": "previous tab",
    "עבור ל tab הבא": "next tab",
    "עבור ל tab הקודם": "previous tab",
    "העתק טקסט": "copy",
    "הדבק טקסט": "paste",
    "שמור קובץ": "save",
    "בטל את הפעולה": "undo",
    "ביטול פעולה": "undo",
    "לחץ אסקייפ": "escape",
    "הקש אסקייפ": "escape",
    "מעבר לשדה הבא": "tab",
    "שדה הבא": "tab",
    "שדה קודם": "back tab",
    "חיפוש בדף": "find",
    "סמן הכל": "select all",
    "return": "enter",
    "open new tab": "new tab",
    "open a new tab": "new tab",
    "open another tab": "new tab",
    "create a new tab": "new tab",
    "new browser tab": "new tab",
    "open a tab": "new tab",
    "open tab": "new tab",
    "next browser tab": "next tab",
    "switch to next tab": "next tab",
    "go to the next tab": "next tab",
    "switch to the next tab": "next tab",
    "previous browser tab": "previous tab",
    "go to the previous tab": "previous tab",
    "switch to previous tab": "previous tab",
    "go back a tab": "previous tab",
    "switch to the previous tab": "previous tab",
    "close this tab": "close tab",
    "close the tab": "close tab",
    "close current tab": "close tab",
    "reopen closed tab": "reopen tab",
    "reopen last tab": "reopen tab",
    "restore tab": "reopen tab",
    "select address bar": "address bar",
    "select the address bar": "address bar",
    "go to address bar": "address bar",
    "reload": "reload page",
    "refresh page": "reload page",
    "refresh": "reload page",
    "go back": "back",
    "go forward": "forward",
    "find on page": "find",
    "find on this page": "find",
    "last tab": "tab 9",
    "go to the last tab": "tab 9",
    "switch to the last tab": "tab 9",
    "first tab": "tab 1",
    "second tab": "tab 2",
    "third tab": "tab 3",
    "פייג' זום אין": "zoom page in",
    "פייג' זום אאוט": "zoom page out",
    "פייג'אפ": "page up",
    "פייג' אפ": "page up",
    "פייג' דאון": "page down",
    "page zoom in": "zoom page in",
    "page zoom out": "zoom page out",
    "פתח לשונית": "new tab",
    "פתח לשונית חדשה": "new tab",
    "תפתח לשונית חדשה": "new tab",
    "פתח כרטיסייה חדשה": "new tab",
    "פתח כרטיסיה חדשה": "new tab",
    "כרטיסיה חדשה": "new tab",
    "כרטיסייה חדשה": "new tab",
    "פתח טאב חדש": "new tab",
    "תפתח טאב חדש": "new tab",
    "טאב חדש": "new tab",
    "לשונית הבאה": "next tab",
    "הלשונית הבאה": "next tab",
    "כרטיסייה הבאה": "next tab",
    "טאב הבא": "next tab",
    "עבור ללשונית הבאה": "next tab",
    "עבור לטאב הבא": "next tab",
    "עבור ללשונית הקודמת": "previous tab",
    "לשונית קודמת": "previous tab",
    "הלשונית הקודמת": "previous tab",
    "טאב קודם": "previous tab",
    "טאב הקודם": "previous tab",
    "כרטיסייה קודמת": "previous tab",
    "סגור לשונית": "close tab",
    "סגור כרטיסייה": "close tab",
    "סגור טאב": "close tab",
    "שחזר לשונית": "reopen tab",
    "שחזר טאב": "reopen tab",
    "שורת כתובת": "address bar",
    "שורת הכתובת": "address bar",
    "עבור לשורת הכתובת": "address bar",
    "רענן": "reload page",
    "רענן דף": "reload page",
    "חפש בדף": "find",
    "קדימה": "forward",
    "שורה חדשה": "new line",
    "מחק": "delete",
    "מחק תו": "backspace",
    "מילה הבאה": "next word",
    "מילה קודמת": "previous word",
    "סוף הטקסט": "end of text",
    "תחילת הטקסט": "start of text",
    "בצע שוב": "redo",
    "טאב אחרון": "tab 9",
    "לשונית אחרונה": "tab 9",
    "אינטר": "enter",
    "אנתר": "enter",
    "אנטר": "enter",
    "טאב": "tab",
    "רווח": "space",
    "אסקייפ": "escape",
    "חזור": "back",
    "העתק": "copy",
    "הדבק": "paste",
    "שמור": "save",
    "חפש": "find",
    "בחר הכל": "select all",
    "בטל פעולה": "undo",
    "shift tab": "back tab",
    "switch apps": "switch windows",
    "next window": "switch windows",
    "alt tab": "switch windows",
    "החלף חלון": "switch windows",
    "אחלף חלון": "switch windows",
    "החלף חלונות": "switch windows",
    "החלף יישום": "switch windows",
    "הצג שולחן עבודה": "show desktop",
    "שולחן עבודה": "show desktop",
    "show the desktop": "show desktop",
    "open start": "start menu",
    "open start menu": "start menu",
    "תפריט התחלה": "start menu",
    "התחל": "start menu",
    "open file explorer": "file explorer",
    "open explorer": "file explorer",
    "סייר הקבצים": "file explorer",
    "לשונית חדשה": "new tab",
    "הגדל חלון": "maximize",
    "מזער חלון": "minimize",
    "למעלה": "up",
    "למטה": "down",
    "שמאלה": "left",
    "ימינה": "right",
}
LOCAL = {
    "grid": (
        "תראה לי את הרשת",
        "תראה לי את ה-grid",
        "show the numbers",
        "תציג רשת",
        "תראה לי רשת",
        "grid",
        "show grid",
        "shalgrid",
        "shogrid",
        "shelgrid",
        "show the grid",
        "showed the grid",
        "reset grid",
        "רשת",
        "הצג רשת",
        "ייצג רשת",
        "תראה רשת",
        "הצג את הרשת",
    ),
    "back": ("zoom out", "back up", "הקטן", "חזור אחורה"),
    "hide": (
        "hyde",
        "היסטר",
        "hide grid",
        "hide numbers",
        "hide",
        "הסתר",
        "הסתר רשת",
        "תוריד את הרשת",
        "תוריד רגע את הרשת",
        "תסתיר את הרשת",
    ),
    "help": ("commands", "help", "show commands", "עזרה", "הצג פקודות"),
    "screens": (
        "screens",
        "show screens",
        "show monitors",
        "identify screens",
        "which screen",
        "which screen is which",
        "which monitor is which",
        "which display is which",
        "איזה מסך זה איזה מספר",
        "מה המספרים של המסכים",
        "מסכים",
        "היצג מסכים",
        "ייצג מסכים",
        "הצג מסכים",
        "הראה מסכים",
        "זיהוי מסכים",
        "תראה מסכים",
        "תציג מסכים",
        "תראה לי את המסכים",
        "מה המספר של כל מסך",
    ),
    "next_screen": (
        "תתקדם ל-monitor הבא",
        "עבור למסך הבא",
        "next monitor",
        "next screen",
        "המסך הבא",
        "מסך הבא",
    ),
    "previous_screen": ("previous screen", "previous monitor", "המסך הקודם", "מסך קודם"),
    "windows": (
        "show windows",
        "windows",
        "list windows",
        "תראה איזה חלונות פתוחים לי",
        "תראה לי את החלונות",
        "תציג חלונות",
        "show apps",
        "חלונות",
        "הצג חלונות",
        "ייצג חלונות",
        "היצג חלונות",
        "הצג יישומים",
    ),
    "dock": ("move bar", "move panel", "הזז סרגל"),
    "cancel": (
        "cancel",
        "cancel that",
        "בטל את הבקשה",
        "אפשר לבטל את זה",
        "בטל את זה",
        "cancel request",
        "cancel this",
        "בטל את הבקשה הנוכחית",
        "בטלי",
        "תבטל",
        "תבטלי",
        "בטל",
        "ביטול",
        "לבטל",
    ),
    "stop": (
        "stop",
        "stopp",
        "stop listening",
        "stop now",
        "עצור",
        "הפסק",
        "תעצור",
        "הפסק להקשיב",
        "תפסיק להקשיב",
        "תפסיק להקשיב לי",
        "תפסיקי להקשיב",
        "תעצרי",
        "עצרי",
        "הפסיקי",
        "stop nova",
        "stop voice",
    ),
}
LOCAL_NAMES = {a: k for k, values in LOCAL.items() for a in values}
# Only an explicit button request can translate these whole spoken labels.
# Leave bare clicks, dictation, URLs and words that sound similar alone.
SPOKEN_BUTTONS = {
    "אופן פולדר": "open folder",
    "אופנפולדר": "open folder",
    "ניו סשן": "new session",
    "ניו צ'אט": "new chat",
    "ניו צ׳אט": "new chat",
    "סלייד שואו": "slide show",
    "סורס קונטרול": "source control",
    "סורס קנטרוול": "source control",
    "פרטיסיפנטס": "participants",
    "פרטיספנטס": "participants",
    "קמרה": "camera",
    "שייר": "share",
}

POINTS = {
    "דאבל קליק": "double",
    "תעשה דאבל קליק": "double",
    "תעשי דאבל קליק": "double",
    "double click": "double",
    "תעשה double click": "double",
    "קליק כפול": "double",
    "קליק ימני": "right",
    "תקרב את משבצת": "zoom",
    "תעביר את העכבר לתא": "move",
    "הזז את העכבר לתא": "move",
    "תעביר את הרשת למסך": "screen",
    "double-click": "double",
    "לחיצה כפולה": "double",
    "לחץ פעמיים": "double",
    "right click": "right",
    "right-click": "right",
    "לחיצה ימנית": "right",
    "לחץ ימני": "right",
    "click": "click",
    "left click": "click",
    "לחץ": "click",
    "קליק": "click",
    "תלחץ": "click",
    "לחצי": "click",
    "תלחצי": "click",
    "תעבור למסך": "screen",
    "תעברי למסך": "screen",
    "עבור למסך": "screen",
    "עברי למסך": "screen",
    "switch to monitor": "screen",
    "switch to screen": "screen",
    "zoom in": "zoom",
    "zoom": "zoom",
    "הגדל": "zoom",
    "גדל": "zoom",
    "זום": "zoom",
    "move to": "move",
    "move": "move",
    "עבור": "move",
    "הזז": "move",
    "window": "window",
    "switch to window": "window",
    "חלון": "window",
    "עבור לחלון": "window",
    "screen": "screen",
    "monitor": "screen",
    "מסך": "screen",
    "confirm": "confirm",
    "בצע": "confirm",
    "אישור": "confirm",
    "אשר": "confirm",
    "מאשר": "confirm",
    "מאשרת": "confirm",
    "מאשר את": "confirm",
    "מאשרת את": "confirm",
    "אני מאשר את הקוד": "confirm",
    "אני מאשרת את הקוד": "confirm",
    "אשרי": "confirm",
}
SCROLL = {
    "scroll down": "down",
    "scroll up": "up",
    "גלול למטה": "down",
    "גלול למעלה": "up",
    "גילו למטה": "down",
    "גלו למטה": "down",
    "גלו למעלה": "up",
    "גילו למעלה": "up",
    "תרד למטה": "down",
    "תעלה למעלה": "up",
    "גלילה למטה": "down",
    "גלילה למעלה": "up",
    "תגלול למעלה": "up",
    "תגלול למטה": "down",
    "גללי למטה": "down",
    "גללי למעלה": "up",
}
WAKE_NAMES = {"nova": ("Nova", "נובה"), "computer": ("Computer", "מחשב")}
WAKES = {
    key: re.compile(r"^(?:(?:hey|היי)[, ]+)?(?:" + a + "|" + b + r")(?:[\s,.:!?\-]+|$)", re.I)
    for key, (a, b) in WAKE_NAMES.items()
}
WAKE = WAKES["nova"]


SITES = {
    "open website",
    "open my website",
    "open the website",
    "open site",
    "open my site",
    "open webpage",
    "open saved website",
    "open saved page",
    "open my page",
    "open the saved link",
    "open link",
    "פתח אתר",
    "פתח את האתר",
    "פתח את האתר שלי",
    "פתח את הדף",
    "פתח את הקישור",
    "פתח קישור",
    "פתח את האתר השמור",
    "פתח דף אינטרנט",
    "כנס לאתר ששמרתי ב-chrome",
    "פתח את האתר ששמרתי",
}
for name, action in (everyday.CHROME_ONLY | everyday.READING).items():
    CHORDS[name] = CHORDS[action]

CHORDS.update({name: () for name in everyday.PAGE_STEP})

BROWSER_KEYS = {
    *everyday.CHROME_ONLY,
    *everyday.READING,
    *everyday.BROWSER,
    "address bar",
    "reload page",
    "new tab",
    "previous tab",
    "next tab",
    "reopen tab",
    "close tab",
    "zoom page in",
    "zoom page out",
    "reset zoom",
    *("tab " + str(n) for n in range(1, 10)),
}
QUICK_TABS = BROWSER_KEYS - {
    *everyday.CHROME_ONLY,
    *everyday.READING,
    *everyday.BROWSER,
    "close tab",
    "reopen tab",
    "reload page",
    "zoom page in",
    "zoom page out",
    "reset zoom",
}


def link_command(text):
    # The browser can use the network. Treat an address as literal user input,
    # never as an instruction produced by a language model.
    m = re.fullmatch(
        r"(?:open|visit|פתח|תפתח) (https?://\S+?)(?: (?:in|on) (?:google )?chrome| בכרום)?", text, re.I
    )
    if m:
        return Command("link", m[1])
    m = re.fullmatch(r"(?:ת?פתח|תפתחי) (?:לי )?ב(?:כרום|[- ]?chrome) (?:את )?(https?://\S+)", text, re.I)
    if m:
        return Command("link", m[1])
    m = re.fullmatch(
        r"(?:open|visit|פתח|תפתח) ([a-zA-Z0-9 .-]+?) (?:in chrome|on chrome|in google chrome|on google chrome|בכרום)",
        text,
        re.I,
    )
    if m:
        host = m[1].lower().replace(" dot ", ".")
        if "." in host and " " not in host:
            return Command("link", "https://" + host)
    return None


CURRENT_PAGE = re.compile(
    r"open (?:this|the current|the active) (?:web ?page|page|website|tab) (?:in|on) (?:google )?chrome"
    r"|(?:ת?פתח[יו]?|לפתוח) (?:לי )?"
    r"(?:(?:את )?ה(?:דף|עמוד|אתר|טאב) (?:הזה|הנוכחי) ב(?:גוגל )?כרום"
    r"|ב(?:גוגל )?כרום (?:את )?ה(?:דף|עמוד|אתר|טאב) (?:הזה|הנוכחי)"
    r"|(?:את )?ה(?:דף|עמוד|אתר|טאב) (?:הזה|הנוכחי) ב[- ]?chrome)"
)


def local_tool(line):
    if CURRENT_PAGE.fullmatch(courtesy(line)):
        return Command("current_page")
    stem = re.sub(r" (?:in (?:google )?chrome|on (?:google )?chrome|בכרום|בגוגל כרום)$", "", line)
    if line in {
        "open chrome",
        "launch chrome",
        "open google chrome",
        "פתח כרום",
        "פתח את כרום",
        "תפתח כרום",
        "פתח chrome",
        "תפתח chrome",
        "פתח גוגל כרום",
        "תפתח את כרום",
        "תפתחי את כרום",
        "תעלה לי חלון ריק של כרום",
        "פתח חלון חדש בכרום",
        "תפתח לי כרום",
    }:
        return Command("chrome")
    if stem in SITES:
        return Command("site")
    return None


# A short rejection may dismiss a prompt. It cannot authorize any action.
# Unlike an explicit Stop or Cancel, a bare “no” outside a request is not
# a wake word. While an approval is open the listener can still relay a veto.
WITHDRAW = re.compile(
    r"(?:nope|wrong (?:number|code|digit|one)|(?:i made a )?mistake|טעות|טעיתי|קוד שגוי|ביטול הבקשה"
    r"|no(?:[ ,]+(?:thanks|wait|please))?|absolutely not|never ?mind|forget (?:it|that)|not now"
    r"|(?:(?:please )?(?:cancel|stop) (?:it|that|this)(?: please)?)"
    r"|(?:בעצם )?לא(?:[ ,]+(?:תודה|משנה|עכשיו))?|בשום אופן|ביטול(?: פעולה)?"
    r"|(?:בעצם )?עז(?:וב|בי|בו)(?: את זה)?|(?:ת?בטל[יו]?|אל תעש[היו])(?: את (?:זה|הבקשה))?)",
    re.I,
)


# These phrases can only invalidate a review. They cannot stop an unrelated
# task or turn a correction into a replacement authorization.
CORRECTION = re.compile(
    r"\b(?:scratch (?:that|it)|ignore (?:that|it)|undo that|changed my mind|actually|sorry|i meant"
    r"|wrong|incorrect|mistake|wait|hold (?:up|on|off)|pause|not that|never ?mind|abort|i (?:refuse|object|decline)|שלילי|מתנגדת?"
    r"|התכוונתי|בעצם|התחרטתי|טעיתי|טעות|שגויה?|סליחה|לא ז[הו]|שניי?ה|רגע|חכ[הי]|המת(?:ן|ני)|תמתי(?:ן|ני)|עזוב|עזבי)\b",
    re.I,
)


def conflicting_digit(line, approval):
    """A second decoder may echo the right digit in an otherwise phonetic transcript."""
    line = re.sub(r"^(?:code|number|digit|קוד|מספר)[ ,]+", "", courtesy(line.casefold().strip(" .!?,:;׳״")))
    if digits(line):
        return True
    if not approval:
        return False
    numbers = [n for token in re.findall(r"\w+", line) if (n := digits(token))]
    return bool(numbers and numbers != [approval])


def withdrawal(texts, word, *, approval=""):
    from .mixed import HESITATION, NEGATIVE, QUESTION, REVIEW_WORDS

    for text in texts:
        wake = WAKES[word].match(text)
        line = (text[wake.end() :] if wake else text).strip(" .!?,:;׳״")
        # Called only for unresolved turns or a competing, unparsed decoder.
        # A malformed approval must invalidate the old challenge even when
        # there was no explicit refusal or the decoder missed the wake word.
        if (
            REVIEW_WORDS.search(line)
            or CORRECTION.search(line)
            or HESITATION.match(line)
            or NEGATIVE.search(line)
            or QUESTION.match(line)
            or WITHDRAW.fullmatch(line)
            or conflicting_digit(line, approval)
        ):
            return True
    return False


def interrupt(line, word):
    # “No, stop” interrupts. “Don't stop”, “אל תעצור” remain inert.
    line = re.sub(
        r"^(?:no|לא|רגע)[, ]+((?:stop|cancel|עצור|עצרי|תעצור|תעצרי|בטל|תבטל|תבטלי)(?:[ ,]+(?:stop|cancel|עצור|בטל))*)$",
        r"\1",
        line,
    )
    if re.fullmatch(
        r"(?:stop listening(?: to me)?|(?:הפסק|הפסיקי|תפסיק[יו]?) (?:להקשיב|להאזין)(?: לי)?)"
        r"(?:[, ]+(?:now|right now|עכשיו|מיד))?",
        line,
    ):
        return "stop"
    if line in LOCAL_NAMES and LOCAL_NAMES[line] in ("cancel", "stop"):
        return LOCAL_NAMES[line]
    names = {w.casefold() for w in WAKE_NAMES[word]}
    tokens = [t for t in re.split(r"[\s,.!?]+", line) if t and t not in names]
    kinds = {LOCAL_NAMES.get(t) for t in tokens}
    if tokens and kinds <= {"stop", "cancel"}:
        return "stop" if "stop" in kinds else "cancel"
    return None


DICTATE = (
    "type",
    "dictate",
    "כתוב",
    "כתבי",
    "כתבו",
    "הקלד",
    "הקלידי",
    "הקלידו",
    "תכתוב",
    "תכתבי",
    "תכתבו",
    "תקליד",
    "תקלידי",
    "תקלידו",
    "הכתב",
    "הכתבה",
    "טיוטה",
)
DICTATION = re.compile(r"(?:" + "|".join(DICTATE) + r")[,:]?\s+(.+)", re.I)


def polite_start(text):
    """Trim a request prefix only. Never edit the payload or broaden an approval."""
    return re.sub(
        r"^(?:(?:please|בבקשה)[ ,]+|(?:could|would|can) you (?:please[ ,]+)?(?=(?:go|open|switch|scroll|bring|show|take|move|find|type|dictate|zoom|turn|help|close|reopen|focus|select|locate|click) ))",
        "",
        text,
        count=1,
        flags=re.I,
    )


NAV_KEYS = {
    "enter",
    "space",
    "tab",
    "escape",
    "backspace",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "delete",
}
QUOTES = {'"': '"', "“": "”", "״": "״", "«": "»"}
EXACT = re.compile(r"(?:exactly|literally|literal|verbatim|בדיוק|מילולית|מילה במילה)(?:[,:]?\s+|$)", re.I)
AMBIGUOUS_PAYLOAD = re.compile(
    r"\b(?:(?:and|then) (?:confirm|approve|authorize)|(?:ו|ואז )(?:ת?אשר[יו]?|ת?בצע[יו]?)"
    r"|או אולי|לא בטוח[ה]?|לא משנה|בעצם לא|התחרטתי|never mind|scratch that)\b|(?:\.{2,}|…)\s*(?:רגע|wait)\b",
    re.I,
)


def dictation(text, word="nova"):
    """Keep literal text intact, including Hebrew maqaf, niqqud, spacing and punctuation.

    Return (value, literal). Only the wrapper is spoken syntax. No output
    from here or the optional bilingual glossary can enter the action parser.
    """
    text = text.strip()
    if wake := WAKES[word].match(text):
        text = text[wake.end() :].strip()
    match = DICTATION.fullmatch(polite_start(text))
    if not match:
        return None
    value = match[1].strip()
    marker = EXACT.match(value)
    if marker:
        value = value[marker.end() :]
    closer = QUOTES.get(value[:1])
    if closer:
        if not value.endswith(closer) and value.endswith((closer + ".", closer + "!", closer + "?")):
            value = value[:-1]
        if len(value) < 2 or not value.endswith(closer):
            return None
        value = value[1:-1]
    if not value.strip() or len(value) > 160 or not value.isprintable():
        return None
    literal = bool(marker or closer)
    if not literal and (extra_step(value) or AMBIGUOUS_PAYLOAD.search(value)):
        return None
    return value, literal


# Only full, concrete control names. Never remove disambiguators such as
# "on the left" or "in the other window" and accidentally click a different item.
ROLE = r"(?:button|link|control|option|field|menu item|checkbox|tab)"
HE_ROLE = r"(?:כפתור|לחצן|אפשרות|סעיף|קישור|שדה|פריט|לשונית|כרטיסיי?ה)"
EXACT_ROLE = {
    "button": "button",
    "כפתור": "button",
    "לחצן": "button",
    "field": "field",
    "שדה": "field",
    "link": "link",
    "קישור": "link",
    "tab": "tab",
    "לשונית": "tab",
    "כרטיסיה": "tab",
    "כרטיסייה": "tab",
}
ROLE_END = re.compile(rf"(?:^| | ה)({ROLE}|{HE_ROLE})$")
HE_CLICK = r"(?:ת?לח(?:ץ|צ[יו])|ת?קליק[יו]?|הקלק[יו]?)"
HE_FIND = r"(?:(?:ת?רא[הי]|הרא[הי]) לי )?איפה(?: נמצא[ת]?| כתוב| מסתתר[ת]?)?"
NAMED = (
    (
        "locate",
        re.compile(
            rf"(?:find|locate|point (?:to|out)|where (?:is|are)|where['’]s|show me) (?:the )?(.+?) {ROLE}"
        ),
    ),
    ("label", re.compile(rf"(?:click(?: on)?|press|choose|select) (?:the )?(.+?) {ROLE}")),
    ("locate", re.compile(rf"(?:find|locate|point (?:to|out)|where is|where['’]s|show me) (?:the )?{ROLE}")),
    ("label", re.compile(rf"(?:click(?: on)?|press|select|choose) (?:the )?{ROLE}")),
    (
        "locate",
        re.compile(
            rf"(?:(?:ת?מצא[יו]?|ת?חפש[יו]?)(?: לי)? (?:את )?ה?{HE_ROLE}|{HE_FIND} ה?{HE_ROLE}|תרא[הי] לי איפה(?: כתוב)?)"
        ),
    ),
    ("label", re.compile(rf"(?:{HE_CLICK} (?:על )?ה?{HE_ROLE}|ת?בחר[יו]? (?:את |ב)?ה?{HE_ROLE})")),
)
NAME_PREFIX = re.compile(
    r"^(?:(?:that (?:says|reads)|(?:with (?:the )?)?(?:text|label)|called|named|label(?:l)?ed|שכתוב עלי(?:ו|ה)|בשם|של|עם הכיתוב)[,:]? )"
)
LABEL_TEXT = re.compile(r"""[a-z0-9א-ת][a-z0-9א-ת ._()'’׳״"“”…&-]{0,47}""")
INVALID_LABEL = re.compile(
    rf"(?:(?:on |of )?(?:the|a|on|an|it|any|another|first|last|other|left|right|cell|at|number|grid|כפתור|מקש|שדה|על|זה|הבא|של|לפני|בשם)|(?:the )?{ROLE}|ה?{HE_ROLE}|that (?:says|reads)|named|called)"
)
AMBIGUOUS_NAME = re.compile(
    r"\b(?:wait|hold on|stop and|cancel that|don['’]?t click|wrong one|except|רגע|חכה|חכי|אל תלח[א-ת]*|בעצם|ההוא|בצד|מימין|משמאל|הראשון|השני|אחרון|twice|once|above|below|behind|instead|to the (?:left|right)|on (?:the |my )?(?:left|right|other|second|top|bottom)|in the (?:other|first|last|second)|on (?:screen|display|monitor)|(?:on|in) (?:the )?(?:toolbar|menu|ribbon|title bar)|grid (?:position|location)|בתפריט למעלה)\b"
)


def checked_name(kind, label, *, spoken_button=False, explicit=False, role=""):
    if label[:1] in QUOTES and label.endswith(QUOTES[label[0]]):
        label = label[1:-1]
    if (
        not LABEL_TEXT.fullmatch(label)
        or INVALID_LABEL.fullmatch(label)
        or AMBIGUOUS_NAME.search(label)
        or not is_label(label)
        or (not explicit and digits(label.split()[0]))
    ):
        return None
    return Command(kind, SPOKEN_BUTTONS.get(label, label) if spoken_button else label, role=role)


def named_control(line):
    for kind, pattern in NAMED:
        if pattern.groups:
            if not (match := pattern.fullmatch(line)):
                continue
            label = match[1]
        else:
            if not (match := pattern.match(line)) or not (
                rest := re.fullmatch(r"[,:]? (.+)", line[match.end() :])
            ):
                continue
            label = NAME_PREFIX.sub("", rest[1], count=1)
        role = ROLE_END.search(match[0])
        if role and EXACT_ROLE.get(role[1]) == "tab" and digits(label):
            # Never reinterpret tab indices as named tabs or bypass the Ctrl+9 exception.
            return None
        return checked_name(
            kind,
            label,
            spoken_button="א" <= line[0] <= "ת",
            explicit=True,
            role=EXACT_ROLE.get(role[1], "") if role else "",
        )
    return None


# Borrowed product names may come back in either script. Resolve only
# unambiguous brands to the existing-window picker, never a launch or URI.
FOCUS_BRANDS = frozenset({"edge", "word", "excel", "powerpoint", "outlook", "teams", "spotify", "vlc"})
GENERIC_NAMES = frozenset({"דואר", "מצגת", "מסמך וורד"})
HE_FOCUS = re.compile(
    r"(?:ת?פתח[יו]?|הפעל|הפעיל[יו]|תפעיל[יו]?|תעל[הי]|אפשר (?:לפתוח|להפעיל))"
    r"(?: לי)? (?:את )?(.+?)(?: במחשב)?"
)
SHOW_LIST = (
    r"(?:(?:הצג|תרא[הי]|תציג[יו]?)(?: לי)?|show(?: me)?|list|שואו מי) "
    r"(?:את )?(?:רשימה של )?(?:כל )?"
)
MONITORS = r"(?:screens|monitors|displays)"
SCREEN_ORDINALS = ("first", "second", "third", "fourth")
HE_SCREEN_ORDINALS = ("הראשון", "השני", "השלישי", "הרביעי")


def desktop_overlay(line):
    """List or select a display. Never infer clicks or window transfers."""
    if re.fullmatch(
        rf"{SHOW_LIST}ה?חלונות(?: הפתוחים)?"
        r"|(?:show(?: me)?|list) (?:all )?(?:the )?(?:open windows|windows i have open)"
        r"|(?:what|which) windows (?:do i have|are) open(?: right now)?",
        line,
    ):
        return Command("windows")
    if re.fullmatch(
        rf"{SHOW_LIST}ה?מסכים(?: המחוברים| הזמינים)?"
        rf"|(?:show(?: me)?|list) (?:all )?(?:the )?(?:connected |available )?{MONITORS}"
        rf"|(?:which|what) {MONITORS} (?:can i choose from|are (?:connected|available))",
        line,
    ):
        return Command("screens")
    if re.fullmatch(
        r"(?:הצג|תעל[הי]|תרא[הי]|תציגי?)(?: לי)? (?:את )?(?:ה[- ]?)?(?:רשת|grid|גריד)"
        r"(?: ה?ממוספרת?)?(?: על המסך)?"
        r"|(?:show|put|display) (?:a |the )?(?:numbered )?grid (?:on|over) (?:the |my )?(?:screen|display)",
        line,
    ):
        return Command("grid")
    if match := re.fullmatch(r"(?:use|switch to) (?:my |the )?(\w+) (?:monitor|screen|display)", line):
        if match[1] in SCREEN_ORDINALS:
            return Command("screen", str(SCREEN_ORDINALS.index(match[1]) + 1))
    if match := re.fullmatch(
        r"(?:ת?עבור|ת?עבר[יו]) ל[- ]?(?:monitor|display|screen|מוניטור) (?:מספר |number )?(.+)", line
    ):
        if match[1] in HE_SCREEN_ORDINALS:
            return Command("screen", str(HE_SCREEN_ORDINALS.index(match[1]) + 1))
        number = LIST_NUMBERS.get(match[1])
        return Command("screen", number) if number else None
    return None


def parse(s, hands_free=False, word="nova"):
    if not isinstance(s, str) or len(s) > 512 or not s.isprintable():
        return None
    original = s
    s = " ".join(
        "".join(
            c
            for c in unicodedata.normalize("NFC", s)
            if not ("\u0591" <= c <= "\u05c7" and unicodedata.combining(c))
        ).split()
    ).replace("־", "-")
    if not s:
        return None
    questioning = "?" in s or "？" in s
    wake = WAKES[word].match(s)
    if wake:
        s = s[wake.end() :].strip()
    line = s.casefold().strip(" .!?,:;׳״")
    # Repetition should never prolong an active session. Only stop/cancel
    # get this relaxation. Never infer approval from a repeated code.
    if safety := interrupt(courtesy(line), word):
        return Command(safety)
    if hands_free and not wake:
        return None
    if WITHDRAW.fullmatch(line):
        return Command("cancel")
    s = polite_start(s)
    line = s.casefold().strip(" .!?,:;׳״")
    from .features import feature

    if own := feature(courtesy(line)):
        return Command(*own)
    # A named, exact shortcut wins over an unquoted dictation prefix.
    # Quoted text (כתוב "מייל חדש") still means literal dictation.
    if courtesy(line) in APP_KEYS:
        return Command("key", APP_KEYS[courtesy(line)])
    if workplace := application_command(courtesy(line)):
        return Command(*workplace)
    if match := re.fullmatch(r"(?:suggest|הצע פעולה|הצע|תציע)[,:]?\s+(.{1,160})", line):
        return Command("suggest", match[1])
    if playback := media.request(courtesy(line)):
        return Command(*playback)
    if destination := destinations.request(courtesy(line)):
        return Command(*destination)
    if request := HE_FOCUS.fullmatch(courtesy(line)):
        brand = request[1]
        if brand not in GENERIC_NAMES and (target := NAMES.get(brand)) in FOCUS_BRANDS:
            return Command("app", target)
    # A settings destination must be unambiguous before considering a label.
    if line.startswith(("תראה לי איפה", "תראי לי איפה")):
        action = everyday.shortcut(courtesy(line))
        if action in ("accessibility settings", "file explorer"):
            return Command("key", action)
    if screen := re.fullmatch(
        r"(?:(?:show|put|display|move) (?:the )?grid (?:on|to) (?:the )?(?:screen|monitor|display)"
        r"|(?:תרא[הי]|הצג|תציגי?|שים|שימי)(?: לי)? (?:את )?(?:ה[- ]?)?(?:רשת|גריד|grid) על (?:ה)?מסך)"
        r" (?:number |מספר )?(\S+(?: \S+)?)",
        courtesy(line),
    ):
        number = LIST_NUMBERS.get(screen[1])
        return Command("screen", number, show_grid=True) if number else None
    # "Press the Tab key" is a keystroke, not a tab labelled "key".
    # Match the entire key request so that named tabs retain their role.
    spoken = courtesy(line)
    if re.search(r"\b(?:tab|טאב) key\b", spoken) and everyday.shortcut(spoken) == "tab":
        return Command("key", "tab")
    if named := named_control(spoken):
        return named
    if cmd := link_command(s):
        return cmd
    if cmd := local_tool(courtesy(line)):
        return cmd
    if match := re.fullmatch(r"(?:ask|שאל|תשאל)[,:]?\s+(.+)", s, re.I):
        value = match[1].strip()
        if value and len(value) <= 160:
            return Command("ask", value)
        return None
    if DICTATION.fullmatch(s):
        result = dictation(original, word)
        return Command("type", result[0]) if result else None
    line = courtesy(line)
    if line in LOCAL_NAMES:
        return Command(LOCAL_NAMES[line])
    if overlay := desktop_overlay(line):
        return overlay
    if match := re.fullmatch(
        r"(?:אפשר )?(?:לגלול|תגלול|תגללי|גלול|גללי|scroll)(?: עוד)?(?: קצת)?(?: בחזרה)? (למטה|למעלה)(?: קצת| טיפה)?",
        line,
    ):
        return Command("scroll", "down" if match[1] == "למטה" else "up")
    if match := re.fullmatch(r"scroll (?:a (?:bit|little)(?: (?:farther|further))?|slightly) (down|up)", line):
        return Command("scroll", match[1])
    if match := re.fullmatch(r"scroll (down|up) (?:a bit|a little|slightly)", line):
        return Command("scroll", match[1])
    if re.fullmatch(r"(?:ת?פתח[יו]?|ת?צור[יו]?) (?:לי )?(?:a )?new (?:browser )?tab", line):
        return Command("key", "new tab")
    line = line.replace(", ", " ")
    if line in SCROLL:
        return Command("scroll", SCROLL[line])
    for prefix in sorted(POINTS, key=len, reverse=True):
        if line != prefix and not line.startswith(prefix + " "):
            continue
        kind = POINTS[prefix]
        tail = line[len(prefix) :].strip()
        if kind != "confirm":
            tail = re.sub(r"^(?:(?:number|on|cell|at|על|מספר)\s+)+", "", tail)
        if tail in ("here", "כאן", "פה") and kind in ("click", "double", "right"):
            return Command(kind)
        if kind == "screen" and tail in HE_SCREEN_ORDINALS:
            return Command(kind, str(HE_SCREEN_ORDINALS.index(tail) + 1))
        if kind in ("window", "screen"):
            number = LIST_NUMBERS.get(tail)
            return Command(kind, number) if number else None
        if kind in ("zoom", "move", "click", "double", "right") and any(
            len(DIGITS.get(token, "")) > 1 or token == "עשרים" for token in re.split(r"[\s,.\-]+", tail)
        ):
            # Grid paths are sequences of individual cells. “Twelve”
            # belongs to numbered lists, never an implicit one → two.
            return None
        num = digits(tail)
        if (
            kind == "confirm"
            and not questioning
            and len(num) == 1
            and num != "0"
            and tail not in {"ראשון", "שני", "שלישי", "רביעי"}
        ):
            return Command("confirm", num)
        if kind in ("zoom", "move", "click", "double", "right") and re.fullmatch("[1-9]{1,4}", num):
            return Command(kind, num)
    if match := re.fullmatch(
        r"(?:(?:go|switch) to )?(?:(?:ת?עבור|ת?עבר[יו]) ל[- ]?)?(?:tab|לשונית|כרטיסיי?ה|[טת]אב) (.+)", line
    ):
        n = digits(match[1])
        if n == "9":
            # Ctrl+9 is the last tab, not necessarily the ninth.
            return None
        if len(n) == 1 and n != "0":
            return Command("key", "tab " + n)
    if match := re.fullmatch(
        r"(?:ת?לח(?:ץ|צי)(?: פעם אחת)? על|הקש|הקישי|ת?בחר[יו]? ב) ?(?:ה?מקש|ה?חץ) (.+?)(?: פעם אחת| במקלדת)?",
        line,
    ):
        name = ALIASES.get(match[1], match[1])
        if name in ("הבריחה", "בריחה"):
            name = "escape"
        return Command("key", name) if name in NAV_KEYS else None
    if match := re.fullmatch(rf"(?:click(?:(?: on| על))?(?: the)?|{HE_CLICK} (?:על|on)(?: the)?) (.+)", line):
        phrase = match[1]
        if not line.startswith("click") and ALIASES.get(phrase, phrase) in NAV_KEYS:
            return Command("key", ALIASES.get(phrase, phrase))
        if re.match(rf"^(?:ה?{HE_ROLE}|(?:the )?{ROLE})(?: |$)", phrase):
            return None
        return checked_name("label", phrase)
    if match := re.fullmatch(r"(?:where is|where['’]s|locate|point out) (?:the )?(.+)", line):
        return checked_name("locate", match[1])
    name = re.sub(r"^(?:press|hit|ת?לח(?:ץ|צי) על|לחץ|לחצי|הקש|הקישי)\s+", "", line)
    if name == "tab 9":
        return None
    name = ALIASES.get(name, name)
    # Bare "mute", "press mute" or "play pause" must not invert unknown
    # media state. Only explicit toggle phrases reach these commands.
    if name in CHORDS and name not in everyday.TOGGLES:
        return Command("key", name)
    if key := shortcut(line) or everyday.shortcut(line):
        return Command("key", key)
    return None


# Leave partial speech inert. A later phrase may complete this decoder turn.
PREFIXES = set(POINTS) | {
    "find button",
    "click button",
    "מצא כפתור",
    "לחץ על כפתור",
    "open",
    "פתח",
    "suggest",
    "הצע",
    "תציע",
    "press",
    "hit",
    "הקש",
    "ask",
    "שאל",
    "תשאל",
    *DICTATE,
    "scroll",
    "גלול",
    "show",
    "הצג",
    "switch",
    "החלף",
    "right",
    "double",
}


def incomplete(text, word):
    text = text.strip()
    match = WAKES[word].match(text)
    return bool(match and polite_start(text[match.end() :].strip(" .,!?:")).casefold() in PREFIXES | {""})
