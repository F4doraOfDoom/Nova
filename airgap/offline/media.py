"""Explicit media commands with a fixed intent and foreground scope.

A state request must never turn into a toggle when a device, provider or
player is unavailable. A player may legitimately ignore the request.
"""

import re

from . import UserError
from .everyday import WINDOWS

PLAYERS = (
    WINDOWS["spotify"][1] | WINDOWS["vlc"][1] | {"music.ui.exe", "microsoft.media.player.exe", "wmplayer.exe"}
)
PHOTOS = WINDOWS["photos"][1]
LABELS = {
    ("media", "pause"): "Ask Windows to pause playback",
    ("media", "resume"): "Ask Windows to resume playback",
    ("sound", "mute"): "Mute the default audio output, including voice replies",
    ("sound", "unmute"): "Unmute the default audio output",
    ("photo", "next"): "Next picture in Photos",
    ("photo", "previous"): "Previous picture in Photos",
}
KINDS = frozenset(k for k, _ in LABELS)
OUTPUT = r"(?:(?:my|the|this) )?(?:computer |system |pc )?(?:speakers|audio output)"
HE_OUTPUT = r"(?:את )?ה?רמקולים(?: של ה?מחשב)?"
MUSIC = r"(?:(?:my|the) )?(?:music|playback)"
HE_MUSIC = r"(?:את )?(?:ה)?(?:מו[סז]יקה|נגינה)"
PHOTO = r"(?:photo|picture|image)"
RULES = {
    ("media", "pause"): rf"pause {MUSIC}|(?:תעש[הי] פאוז ל|(?:תשהה|תשהי|תעצור|תעצרי) ){HE_MUSIC}",
    ("media", "resume"): rf"resume {MUSIC}|(?:תמשיך|תמשיכי|המשך|המשיכי) ל(?:נגן|השמיע) (?:את )?ה?מו[זס]יקה",
    ("sound", "mute"): rf"mute {OUTPUT}|(?:תשתיק[יו]?|השתק|השתיק[יו]) {HE_OUTPUT}",
    (
        "sound",
        "unmute",
    ): rf"unmute {OUTPUT}|turn {OUTPUT} (?:back )?on|(?:תחזירי?|החזר)(?: לי)? (?:את )?הקול (?:ב|ל)(?:ה)?רמקולים",
    (
        "photo",
        "next",
    ): rf"(?:(?:show(?: me)?|go to|move to) (?:the )?)?next {PHOTO}|(?:תרא[הי] לי את |ת?עבור ל|ת?עברי ל)?ה?תמונה הבאה",
    (
        "photo",
        "previous",
    ): rf"(?:(?:show(?: me)?|go (?:back )?to|move to) (?:the )?)?previous {PHOTO}|(?:תחזירי? אותי ל|תחזור ל|תחזרי ל|ת?עבור ל|ת?עברי ל)?ה?תמונה הקודמת",
}
_COMPILED = [(re.compile(pattern), op) for op, pattern in RULES.items()]


def request(line):
    if len(line) <= 90:
        return next((op for regex, op in _COMPILED if regex.fullmatch(line)), None)
    return None


def describe(kind, value):
    try:
        return LABELS[kind, value]
    except KeyError:
        raise UserError("Unknown playback or photo request.") from None


def allows(kind, value, image):
    if (kind, value) not in LABELS:
        return False
    return kind == "sound" or image in (PLAYERS if kind == "media" else PHOTOS)
