"""Fixed, local application names and shortcuts. No command lines, title guessing or application scripting."""

from __future__ import annotations

import re

from . import everyday

# The visible top-level owner determines the target, never the page/window title.
# Terminal sessions hosted by Windows Terminal can be assigned a session-only name.
APPLICATIONS = {
    **everyday.WINDOWS,
    "chrome": ("Chrome", {"chrome.exe", "chromium.exe"}, "chrome|google chrome|כרום|גוגל כרום"),
    "word": ("Word", {"winword.exe"}, "word|microsoft word|וורד|וורד של מיקרוסופט|מסמך וורד"),
    "excel": ("Excel", {"excel.exe"}, "excel|microsoft excel|אקסל|אקסל של מיקרוסופט"),
    "outlook": ("Outlook", {"outlook.exe", "olk.exe"}, "outlook|אאוטלוק|אאוט לוק|אוטלוק|דואר"),
    "powerpoint": (
        "PowerPoint",
        {"powerpnt.exe"},
        "powerpoint|power point|פאוור פוינט|פאואר פוינט|פאוורפוינט|מצגת",
    ),
    "claude": ("Claude", {"claude.exe"}, "claude|קלוד|קלאוד של אנתרופיק"),
    "claude code": ("Claude Code", {"claude-code.exe"}, "claude code|קלוד קוד"),
    "opencode": (
        "OpenCode",
        {"opencode.exe", "opencode-desktop.exe"},
        "opencode|open code|אופן קוד|אופנקוד|אופן קוד דסקטופ",
    ),
    "code": (
        "VS Code",
        {"code.exe", "code - insiders.exe"},
        "vs code|visual studio code|וי אס קוד|ויזואל סטודיו קוד|עורך הקוד",
    ),
    "terminal": (
        "Terminal",
        {
            "windowsterminal.exe",
            "windowsterminalpreview.exe",
            "conhost.exe",
            "wezterm-gui.exe",
            "alacritty.exe",
        },
        "terminal|windows terminal|טרמינל|מסוף",
    ),
    "teams": ("Teams", {"teams.exe", "ms-teams.exe"}, "teams|microsoft teams|טימס|טימז"),
}
NAMES = {s: key for key, (_, _, names) in APPLICATIONS.items() for s in names.split("|")}
# A keyboard shortcut is meaningful only in the matching application. No send or run keys.
SHORTCUTS = {
    "bold": ((17, 66), ("word", "excel", "powerpoint"), "bold text|make bold|הדגש|הדגש טקסט|הדגשה|טקסט מודגש"),
    "italic": ((17, 73), ("word", "excel", "powerpoint"), "italic text|italics|טקסט נטוי|כתב נטוי"),
    "new document": ((17, 78), ("word",), "create document|מסמך חדש|פתח מסמך חדש"),
    "new workbook": ((17, 78), ("excel",), "create workbook|חוברת עבודה חדשה|קובץ אקסל חדש"),
    "next sheet": ((17, 34), ("excel",), "next worksheet|גיליון הבא|הגיליון הבא|גיליון אחר|גליון הבא"),
    "previous sheet": ((17, 33), ("excel",), "previous worksheet|גיליון קודם|הגיליון הקודם|גליון קודם"),
    "start slides": (
        (116,),
        ("powerpoint",),
        "start presentation|start slideshow|התחל מצגת|התחל את המצגת|הצג מצגת",
    ),
    "present from here": ((16, 116), ("powerpoint",), "present from this slide|הצג מהשקף הנוכחי|הצג מכאן"),
    "next slide": ((34,), ("powerpoint",), "advance slide|שקף הבא|השקף הבא|עבור לשקף הבא"),
    "previous slide": ((33,), ("powerpoint",), "go back one slide|שקף קודם|השקף הקודם|שקף הקודם"),
    "new email": (
        (17, 16, 77),
        ("outlook",),
        "new mail|compose email|מייל חדש|הודעה חדשה|כתוב מייל חדש|תכתוב מייל חדש|תכתבי מייל חדש",
    ),
    "search mail": ((17, 69), ("outlook",), "search mail|search outlook|חפש בדואר|חפש באאוטלוק"),
    "reply": ((17, 82), ("outlook",), "reply to email|reply to message|השב למייל|השב להודעה|פתח תשובה"),
    "file picker": ((17, 80), ("code",), "quick open|find file|open file picker|חפש קובץ|חיפוש קובץ"),
    "palette": (
        (17, 16, 80),
        ("code",),
        "command palette|open command palette|פתח פקודות|הצג פקודות עורך|לוח פקודות",
    ),
    "project search": ((17, 16, 70), ("code",), "search project|search in files|חפש בפרויקט|חיפוש בפרויקט"),
    "go to line": ((17, 71), ("code",), "jump to line|מעבר לשורה|עבור לשורה"),
}
APP_KEYS = {s: key for key, (_, _, names) in SHORTCUTS.items() for s in names.split("|")}
BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vivaldi.exe", "opera.exe", "chromium.exe"}
BINDABLE = frozenset({"claude code", "opencode", "claude", "terminal"})


# Editing and submission-related keys must still be addressed to the
# same accessible control when the user speaks their confirmation.
FIELD_KEYS = frozenset(
    {
        *everyday.READING,
        "enter",
        "space",
        "delete",
        "backspace",
        "new line",
        "copy",
        "cut",
        "paste",
        "undo",
        "redo",
    }
)


def check_field(cmd):
    return cmd.kind == "type" or (cmd.kind == "key" and cmd.value in FIELD_KEYS)


RESTRICTED = frozenset(
    {
        *SHORTCUTS,
        *everyday.EXPLORER,
        *everyday.CHROME_ONLY,
        *everyday.PAGE_STEP,
        *everyday.READING,
        *everyday.EDITOR,
        "new line",
        "copy",
        "cut",
        "paste",
        "undo",
        "redo",
        "find",
        "print",
        "save",
        "bookmarks",
    }
)
TERMINALS = APPLICATIONS["terminal"][1] | {
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "mintty.exe",
    "openconsole.exe",
    "putty.exe",
    "conemu.exe",
    "conemu64.exe",
    "kitty.exe",
    "tabby.exe",
}


def allows(key, image):
    if key in RESTRICTED and not image:
        return False
    if key in everyday.PAGE_STEP:
        return image in BROWSERS or image in everyday.WINDOWS["pdf"][1]
    if key in everyday.READING:
        return image in BROWSERS
    if key in everyday.CHROME_ONLY:
        return image == "chrome.exe"
    if key in everyday.EXPLORER:
        return image == "explorer.exe"
    if key in everyday.EDITOR:
        return image in everyday.EDITOR[key]
    if key in {"copy", "cut", "paste", "undo", "redo", "find", "print", "save"} and image in TERMINALS:
        # Ctrl+C and Ctrl+Z can interrupt a program. A pasted newline can
        # execute a command without a separate Enter key or further review.
        return False
    if key == "find" and image in {"outlook.exe", "olk.exe"}:
        return False  # Ctrl+F may forward a message.
    if key == "bookmarks" and image not in {"chrome.exe", "chromium.exe", "msedge.exe", "brave.exe"}:
        return False
    if key == "new line":
        return image in {"winword.exe", "notepad.exe", "wordpad.exe"}
    if key not in SHORTCUTS:
        return True
    if key == "new email" and image != "outlook.exe":
        return False  # Compose binding is for classic Outlook.
    return any(image in APPLICATIONS[target][1] for target in SHORTCUTS[key][1])


def application_command(line):
    match = re.fullmatch(
        r"(?:(?:תביאי?|תעבירי?|העבר) (?:את )?|bring )(.+) (?:לקדמת המסך|קדימה|to the front|forward)", line
    )
    if match and (target := NAMES.get(match[1])):
        return "app", target
    match = re.fullmatch(
        r"(?:(?:ת(?:עביר|חזיר)י?|קח|קחי) אותי (?:רגע )?ל(?:חלון של |דפדפן )?|(?:אפשר )?לעבור ל|קפוץ לחלון ה[- ]?|(?:can you |could you )?switch (?:me )?(?:back )?to |go to |focus |bring up |take me to |(?:ת?עבור|ת?עברי|ת?חזר[יו]|תחזור|חזור|קפוץ|קפצי) (?:רגע )?(?:ל[- ]?|אל )?|מעבר ל[- ]?)(.+)",
        line,
    )
    if match:
        target = NAMES.get(match[1].removesuffix(" רגע").removeprefix("-"))
        if target:
            return "app", target
    match = re.fullmatch(r"pull up (.+?)(?: for me)?", line)
    if match and (target := NAMES.get(match[1])):
        return "app", target
    match = re.fullmatch(
        r"(?:תזכור את הטרמינל הזה בתור |remember (?:this )?window as |pin window as |זכור חלון |שמור חלון בשם |זכור את החלון בתור )(.+)",
        line,
    )
    if match and (target := NAMES.get(match[1])) in BINDABLE:
        return "bind", target
    return None


def same_target(command, current, original, *, moved=False):
    """Ignore slight pointer jitter for non-pointer commands. Never relax HWND checks."""
    if current == original:
        return True
    if not current or not original or current[:2] != original[:2] or moved:
        return False
    if command.kind == "scroll" or (command.kind in {"click", "right", "double"} and not command.value):
        return False
    if not current[2] or not original[2]:
        return False
    return all(abs(a - b) <= 3 for a, b in zip(current[2], original[2], strict=True))
