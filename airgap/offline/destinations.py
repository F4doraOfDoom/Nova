"""Fixed Windows destinations. No request text becomes a path, URI or argument."""

from __future__ import annotations

import ctypes as c
import re
from pathlib import Path

from . import UserError, everyday

APPS = {"calculator": "calc.exe", "notepad": "notepad.exe"}
FOLDERS = {
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
}
PAGES = {
    "sound": "ms-settings:sound",
    "display": "ms-settings:display",
    "bluetooth": "ms-settings:bluetooth",
    "keyboard": "ms-settings:easeofaccess-keyboard",
    "text_size": "ms-settings:easeofaccess-display",
}
DESTINATIONS = {"launch": {**APPS, "photos": "ms-photos:"}, "open_folder": FOLDERS, "settings": PAGES}

EN = rf"(?:{everyday.OPEN}|launch (?:the )?|start (?:the )?)"
HE = rf"(?:{everyday.HE_OPEN}|(?:קח אותי|קחי אותי|תעבירי? אותי|ת?יכנסי?|כנסי?) ל[- ]?)"
FOLDER_WORDS = {
    "downloads": "הורדות",
    "pictures": "תמונות",
    "documents": "מסמכים",
    "music": "מו[זס]יקה",
    "videos": "סרטונים|וידאו|סרטי וידאו",
    "desktop": "שולחן העבודה",
}
PAGE_WORDS = {
    "sound": "שמע|סאונד|קול",
    "display": "תצוגה|מסך",
    "bluetooth": "בלוטו[תט]['׳]?",
    "keyboard": "מקלדת",
    "text_size": "גודל (?:ה)?טקסט|גודל (?:ה)?כתב",
}


def patterns():
    for key in APPS:
        aliases = everyday.WINDOWS[key][2]
        yield "launch", key, rf"{EN}{key}(?: app)?|{HE}(?:ה[- ]?)?(?:{aliases})"
    yield "launch", "photos", rf"{EN}photos app|{HE}(?:אפליקציית|יישום) (?:ה?תמונות|photos)"
    # Folder is mandatory. "Open downloads" means the browser's downloads page.
    for key, he in FOLDER_WORDS.items():
        yield (
            "open_folder",
            key,
            rf"{EN}(?:my )?{key} folder|{HE}(?:תיקיי?ת |תיקיי?ה של )(?:ה[- ]?)?(?:{he}|{key})(?: שלי)?",
        )
    for key, he in PAGE_WORDS.items():
        name = key.replace("_", " ")
        yield (
            "settings",
            key,
            rf"{EN}(?:windows )?{name} settings|{HE}הגדרות (?:ה[- ]?)?(?:{he}|{name})(?: ב(?:ווינדוס|windows))?",
        )
    yield (
        "settings",
        "text_size",
        r"show me where to (?:increase text size|make (?:the )?text (?:larger|bigger)) in windows"
        r"|תרא[הי] לי איפה (?:מגדילים|משנים את הגודל של) (?:את )?(?:ה)?(?:טקסט|כתב) ב(?:ווינדוס|windows)",
    )


RULES = [(re.compile(pattern), (kind, key)) for kind, key, pattern in patterns()]


def request(line):
    if len(line) <= 100:
        return next((entry for regex, entry in RULES if regex.fullmatch(line)), None)
    return None


def describe(cmd):
    if cmd.value not in DESTINATIONS.get(cmd.kind, {}):
        raise UserError("Choose a supported app, personal folder or Windows settings page.")
    title = cmd.value.replace("_", " ").title()
    if cmd.kind == "settings":
        return f"Open Windows settings for {title}"
    if cmd.kind == "open_folder":
        return f"Open your {title} folder in File Explorer"
    return f"Open {title}"


def system_program(name):
    """Resolve trusted Windows roots via Win32, never PATH or a user-supplied command."""
    if name not in (*APPS.values(), "explorer.exe"):
        raise UserError("Unknown Windows program.")
    kernel = c.WinDLL("kernel32")
    get = kernel.GetSystemWindowsDirectoryW if name == "explorer.exe" else kernel.GetSystemDirectoryW
    get.argtypes = (c.c_wchar_p, c.c_uint32)
    get.restype = c.c_uint32
    buf = c.create_unicode_buffer(32768)
    if 0 < get(buf, len(buf)) < len(buf):
        exe = Path(buf.value) / name
        if exe.is_absolute() and exe.is_file():
            return exe
    raise UserError("Windows could not find this app. Check it is installed and allowed.")


def folder(value):
    from uuid import UUID

    from .settings import local_drive

    if value not in FOLDERS:
        raise UserError("Unknown personal folder.")
    guid = (c.c_ubyte * 16).from_buffer_copy(UUID(FOLDERS[value]).bytes_le)
    get = c.WinDLL("shell32").SHGetKnownFolderPath
    get.argtypes = (c.c_void_p, c.c_uint32, c.c_void_p, c.POINTER(c.c_void_p))
    get.restype = c.c_long
    free = c.WinDLL("ole32").CoTaskMemFree
    free.argtypes = (c.c_void_p,)
    free.restype = None
    address = c.c_void_p()
    try:
        # KF_FLAG_DONT_VERIFY avoids contacting a redirected share while
        # asking Windows where this user's named folder normally lives.
        if get(c.byref(guid), 0x4000, None, c.byref(address)) == 0 and address.value:
            path = local_drive(c.wstring_at(address))
            resolved = local_drive(path.resolve(strict=True))
            if resolved.is_dir() and re.fullmatch(r'[a-zA-Z]:\\[^:"%]+', str(resolved)):
                return resolved
    except (OSError, ValueError, RuntimeError, UserError):
        pass
    finally:
        if address.value:
            free(address)
    raise UserError("This personal folder is missing or redirected. Open it in File Explorer first.")


def launch(cmd, cancel):
    from .launch import start

    describe(cmd)
    if cancel.is_set():
        raise UserError("Stopped before opening the app.")
    if cmd.kind == "launch" and cmd.value == "photos":
        exe, arg = system_program("explorer.exe"), "ms-photos:"
    elif cmd.kind == "launch":
        exe, arg = system_program(APPS[cmd.value]), None
    else:
        exe = system_program("explorer.exe")
        arg = str(folder(cmd.value)) if cmd.kind == "open_folder" else PAGES[cmd.value]
    if cancel.is_set():
        raise UserError("Stopped before opening the app.")
    start(exe, arg, cancel)
