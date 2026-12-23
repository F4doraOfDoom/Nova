"""Built-in navigation. These phrases never pass through a model or Windows input."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class RecorderPermission:
    command: object
    origin: tuple
    display: str = "Room microphone · local WAV"
    point: None = None
    microphone: object = None
    language: str = ""
    transcript: str = ""


START = re.compile(
    r"(?:(?:start|begin) (?:recording (?:a |the |this |our )?(?:new )?meeting|(?:a )?(?:new )?meeting recording)"
    r"|record (?:a |the |this |our )?(?:new )?meeting|start recording"
    r"|(?:התחל|תתחיל|התחילי|תתחילי|תתחילו)(?: לי)? (?:להקליט(?: (?:את )?(?:ה?פגישה|ה?ישיבה|מיטינג|meeting)(?: חדשה)?)?|הקלט(?:ה|ת (?:פגישה|ישיבה)(?: חדשה)?))"
    r"|(?:הקלט|תקליט|תקליטי|הקליטי)(?: לי)? (?:את )?(?:ה?פגישה|ה?ישיבה|מיטינג|meeting)(?: חדשה)?)"
)
MENU = {
    "desktop": (
        "desktop controls",
        "nova",
        "nova controls",
        "nova desktop",
        "voice settings",
        "הגדרות קול",
        "נובה",
        "חלון נובה",
        "שליטה קולית",
        "לוח הבקרה של נובה",
    ),
    "meeting": (
        "meetings",
        "meeting recorder",
        "meeting notes",
        "the meeting recorder",
        "פגישות",
        "הקלטות",
        "הקלטת פגישות",
        "מסך פגישות",
        "סיכומי פגישות",
    ),
    "bench": (
        "benchmarks",
        "benchmarking",
        "performance",
        "timings",
        "speed tests",
        "ביצועים",
        "מדדי ביצועים",
        "בדיקת מהירות",
        "בנצמרק",
    ),
    "connection": (
        "connection",
        "connection settings",
        "model settings",
        "server settings",
        "הגדרות חיבור",
        "הגדרות שרת",
        "הגדרות מודל",
        "חיבור",
    ),
    "check": (
        "offline check",
        "offline checks",
        "offline tests",
        "diagnostics",
        "the offline check",
        "בדיקה מקומית",
        "בדיקות מקומיות",
        "בדיקות אופליין",
        "בדיקת אופליין",
        "בדיקת תקינות",
    ),
}
DESTINATIONS = {phrase: key for key, phrases in MENU.items() for phrase in phrases}
OPEN = re.compile(r"(?:open|show(?: me)?|go to|פתח|תפתחי?|תראי?|הצג|תציגי?|עבור ל)(?: לי)? (?:את )?(.+)")


def recorder_homophone(text, word):
    """Handle two observed Zipformer spellings only for a wake-prefixed consent prompt.

    Never applies to typed text, dictation, an approval, or an active recorder.
    """
    from .voice_commands import WAKES

    match = WAKES[word].match(text)
    if not match:
        return False
    tail = text[match.end() :].casefold().strip(" .!?,")
    return bool(re.fullmatch(r"(?:starred|starr) recording(?: a new meet(?:ing)?)?|סטארט ריקורדינג", tail))


def feature(line):
    if line in (
        "what can you do",
        "what can i say",
        "show me your commands",
        "show commands",
        "מה אתה יודע לעשות",
        "מה את יודעת לעשות",
        "מה אפשר להגיד",
        "מה אפשר לומר",
        "מה את יכולה לעשות",
        "תראה לי פקודות",
        "הצג פקודות",
    ):
        return "help", ""
    if line in (
        "stop listening",
        "turn off the microphone",
        "stop voice control",
        "תפסיק להקשיב",
        "תפסיקי להקשיב",
        "כבה מיקרופון",
        "כבה את המיקרופון",
    ):
        return "stop", ""
    if line in (
        "switch to hands free",
        "switch to hands-free",
        "turn on hands free",
        "עבור למצב ידיים חופשיות",
        "תעבור למצב ידיים חופשיות",
        "מצב ידיים חופשיות",
    ):
        return "voice_mode", "hands"
    if line in (
        "switch to push to talk",
        "switch to push-to-talk",
        "push to talk mode",
        "עבור ללחיצה לדיבור",
        "תעבור למצב לחיצה לדיבור",
        "מצב לחיצה לדיבור",
    ):
        return "voice_mode", "ptt"
    if START.fullmatch(re.sub(r" (?:right now|now|עכשיו|מיד)$", "", line)) or re.fullmatch(
        r"(?:התחל|תתחיל|התחילי|תתחילי)(?: לי)? להקליט (?:מיטינג|meeting) חדש(?: עכשיו)?", line
    ):
        return ("record", "")
    if match := OPEN.fullmatch(line):
        if key := DESTINATIONS.get(match[1]):
            return "nova", key
    return None


def _hebrew_recording(verbs):
    return {
        f"{verb} {obj}"
        for verb in verbs.split()
        for obj in ("הקלטה", "את ההקלטה", "את הקלטת הפגישה", "את הקלטת הישיבה")
    }


RECORDING = {
    "spoken_stop": {
        "stop recording",
        "end recording",
        "finish recording",
        "stop the recording",
        "stop recording this meeting",
        "stop recording the meeting",
        "stop the meeting recording",
        "stop meeting recording",
        "תעצור את הקלטה",
    }
    | _hebrew_recording("עצור עצרי תעצור תעצרי סיים סיימי תסיים תסיימי הפסק הפסיקי תפסיק תפסיקי")
    | {
        f"{verb} להקליט{obj}"
        for verb in ("הפסק", "הפסיקי", "תפסיק", "תפסיקי")
        for obj in ("", " את הפגישה", " את הישיבה")
    },
    "spoken_pause": {
        "pause recording",
        "pause the recording",
        "pause meeting recording",
        "pause the meeting recording",
        "pause recording this meeting",
        "pause recording the meeting",
        "תעשה הפסקה בהקלטה",
        "תעשי הפסקה בהקלטה",
    }
    | _hebrew_recording("השהה השהי תשהה תשהי"),
}


def _line(text):
    from .phrasing import courtesy

    return courtesy(" ".join(text.casefold().split()).strip(".?! "))


def bare_recorder_command(transcripts):
    """A possible second half only. Never actionable without a matching wake."""
    return any(_line(text) in allowed for text in transcripts for allowed in RECORDING.values())


def recorder_wake(transcripts, word):
    """Remember only which language decoders heard the configured wake by itself."""
    from .voice_commands import WAKES

    matches = []
    for text in transcripts:
        line = _line(text)
        if any(pattern.fullmatch(line) for name, pattern in WAKES.items() if name != word):
            return ()
        matches.append(bool(WAKES[word].fullmatch(line)))
    return tuple(matches)


def split_recorder_command(matches, tail):
    """Never join across decoders or resolve a disagreement by guessing."""
    if len(matches) != len(tail):
        return None
    found = set()
    same_decoder = False
    for matched, text in zip(matches, tail, strict=True):
        line = _line(text)
        for intent, allowed in RECORDING.items():
            if line in allowed:
                found.add(intent)
                same_decoder |= matched
    return next(iter(found)) if same_decoder and len(found) == 1 else None


def recorder_command(transcripts, word):
    """Only a complete, wake-prefixed recorder request. No Windows commands or approvals."""
    from .voice_commands import WAKES

    found = set()
    for transcript in transcripts:
        line = _line(transcript)
        if match := WAKES[word].match(line):
            tail = line[match.end() :]
            for intent, allowed in RECORDING.items():
                if tail in allowed:
                    found.add(intent)
    return next(iter(found)) if len(found) == 1 else None
