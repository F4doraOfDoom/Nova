"""Multilingual, on-device suggestion engine. A match cannot approve or execute anything."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import unicodedata
from pathlib import Path

from . import RUNTIME, UserError
from .voice_commands import Command

BRAIN = RUNTIME / "brain"
MODEL_SHA = "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88"
TOKEN_SHA = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
NO_MATCH = "No single supported action. Try “scroll down”, “open my website” or “new tab”."
# Canonical commands and paraphrases. No arbitrary keys, URLs, file paths or text are model outputs.
CATALOG = (
    (
        Command("scroll", "down"),
        "Scroll down|Move down this page|Show more below|Go lower on the page|Move towards the bottom|המשך למטה|לרדת בהמשך הדף|גלול למטה|רד למטה בדף|גלול את העמוד כלפי מטה",
    ),
    (
        Command("scroll", "up"),
        "Scroll up|Move up this page|Show the top part|Go higher in this document|תגלול כלפי מעלה|תחילת העמוד|גלול למעלה|עלה למעלה בדף|גלול את העמוד כלפי מעלה",
    ),
    (
        Command("key", "switch windows"),
        "Switch windows|Change to another application|Go to my other window|Return to the previous app|Switch to the last window|תחזור לתוכנה הקודמת|חזור לחלון הקודם|החלף חלון|עבור לחלון אחר|החלף בין היישומים",
    ),
    (
        Command("key", "show desktop"),
        "Show desktop|Reveal the desktop|Hide all windows|הצג שולחן עבודה|הראה לי את שולחן העבודה|הסתר את כל החלונות",
    ),
    (
        Command("key", "file explorer"),
        "Open File Explorer|Browse folders|Windows file manager|פתח את הסייר|Show my files|פתח סייר הקבצים|הצג את הקבצים שלי|פתח תיקייה",
    ),
    (
        Command("key", "next tab"),
        "Next tab|Switch to next browser tab|Tab to the right|Next open tab|הטאב הבא|עבור לטאב הבא|עבור ללשונית הבאה|כרטיסייה הבאה",
    ),
    (
        Command("key", "previous tab"),
        "Previous tab|Go back one browser tab|Tab to the left|Back one tab|הלשונית הקודמת|חזור לטאב הקודם|לשונית קודמת|כרטיסייה קודמת",
    ),
    (
        Command("key", "maximize"),
        "Maximize window|Enlarge current window|Make this window bigger|Fill the screen with this application|פרוס את החלון|הגדל חלון|הגדל את החלון|הצג את החלון במסך מלא",
    ),
    (
        Command("key", "minimize"),
        "Minimize window|Shrink current window|Move the app to the taskbar|Put a window on the taskbar|תוריד חלון לשורת המשימות|מזער חלון|מזער את החלון|הקטן לשורת המשימות",
    ),
    (
        Command("key", "find"),
        "Find on this page|Open the search bar|Look up a word|חיפוש מילה בדף|Find text|חפש בדף|פתח את החיפוש|חפש טקסט",
    ),
    (
        Command("site"),
        "Open my website in Chrome|Show the saved link|Launch the saved URL|פתח את האתר השמור|Visit my saved website|פתח את האתר שלי בכרום|הצג את הקישור השמור|עבור לאתר ששמרתי",
    ),
    (
        Command("key", "new tab"),
        "Open a new tab|Create another browser tab|A fresh tab|פתח לשונית חדשה|טאב חדש|פתח כרטיסייה חדשה",
    ),
    (
        Command("key", "address bar"),
        "Go to the address bar|Select the current URL|Focus the web address|שורת הכתובת|סמן את כתובת האתר|עבור לשדה הכתובת",
    ),
    (
        Command("key", "reload page"),
        "Reload the current page|Refresh this website|Refresh the browser|רענן את הדף|טען את האתר מחדש|רענן את העמוד",
    ),
    (
        Command("key", "reopen tab"),
        "Reopen a closed tab|Restore last tab|Recover the tab I closed|שחזר לשונית|החזר את הכרטיסייה שסגרתי|פתח שוב את הטאב האחרון",
    ),
)
HEADERS = tuple(x for x, _ in CATALOG)
SAMPLES = tuple((i, s) for i, (_, entries) in enumerate(CATALOG) for s in entries.split("|"))
LOCK = threading.Lock()
_MATCHER = None


def checked(path, sha):
    try:
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == sha:
                return path
    except OSError:
        pass
    raise UserError("A local model is missing or changed. Extract a fresh, verified Nova ZIP.")


def clean(text):
    return " ".join(unicodedata.normalize("NFKC", text).strip(" .?!").lower().split())


# Normalize only known verb forms. Blind suffix stripping changes nouns and
# possessives. Reject conjunctions and unsafe actions before semantic scoring.
_VERBS = (
    "פתח פתחי פתחו תפתח תפתחי תפתחו לפתוח",
    "גלול גללי גללו תגלול תגללי תגללו לגלול",
    "מזער מזערי מזערו תמזער תמזערי תמזערו למזער",
    "הגדל הגדילי הגדילו תגדיל תגדילי תגדילו להגדיל",
    "הקטן הקטיני הקטינו תקטין תקטיני תקטינו להקטין",
    "החלף החליפי החליפו תחליף תחליפי תחליפו להחליף",
    "הצג הציגי הציגו תציג תציגי תציגו להציג",
    "הראה הראי הראו תראה תראי תראו להראות",
    "הסתר הסתירי הסתירו תסתיר תסתירי תסתירו להסתיר",
    "עבור עברי עברו תעבור תעברי תעברו לעבור",
    "חזור חזרי חזרו תחזור תחזרי תחזרו לחזור",
    "החזר החזירי החזירו תחזיר תחזירי תחזירו להחזיר",
    "שחזר שחזרי שחזרו תשחזר תשחזרי תשחזרו לשחזר",
    "חפש חפשי חפשו תחפש תחפשי תחפשו לחפש",
    "רענן רענני רעננו תרענן תרענני תרעננו לרענן",
    "טען טעני טענו תטען תטעני תטענו לטעון",
    "פרוס פרסי פרסו תפרוס תפרסי תפרסו לפרוס",
    "תוריד הורד הורידי הורידו תורידי תורידו להוריד",
    "תרד רד רדי רדו תרדי תרדו לרדת",
    "תעלה עלה עלי עלו תעלי תעלו לעלות",
)
_CANONICAL = {form: group.partition(" ")[0] for group in _VERBS for form in group.split()}
_BLOCKED = re.compile(
    r"ו?(?:"
    r"[תל]?(?:בטל|אשר|מחק|סג[ו]?ר|עצ[ו]?ר|שלח|שמור|שמר|לחץ|כתוב|כתב|צייר|שנ[היו])[יו]?"
    r"|[הת](?:פסי?ק|סבי?ר|פעי?ל|דבי?ק|עתי?ק|סי?ר|צמי?ד|תעלם|תעלמ)[יו]?"
    r"|ל(?:סגור|מחוק|שלוח|עצור|שמור|כתוב|הפסיק|שנות|התעלם|הסביר|הפעיל|הדביק|העתיק|הצמיד)"
    r"|במקום|בשום|מבלי|בתנאי|אלא|שלא|אל|לא|או|בלי|ללא|שינוי|אישור)"
)


def _normalize_words(s):
    words = []
    for word in s.split():
        if _BLOCKED.fullmatch(word) or (word.startswith("ו") and word[1:] in _CANONICAL):
            raise UserError(NO_MATCH)
        words.append(_CANONICAL.get(word, word))
    return " ".join(words)


def filter_request(text):
    s = clean(text)
    if not s or len(s) > 180 or not re.fullmatch(r"[a-z0-9\u05d0-\u05ea '’\-]+", s):
        raise UserError(NO_MATCH)
    s = _normalize_words(s)
    s = re.sub(r" for me(?: please| thanks)?$", "", s)
    if re.search(
        r"\b(?:[a-z]+n['’]t|shouldnt|wouldnt|couldnt|cannot|maybe|how to|tell me how|should i|rather than|nevermind|forget|skip|abort|pin|unpin)\b",
        s,
    ):
        raise UserError(NO_MATCH)
    if re.search(
        r"^(?:what|when|where|why|who|which|how)\b|\b(?:explain|would happen|forbid|refrain|refuse|decline|neither|changed my mind|undo|except|unless|אולי|מה|איך|איזה|מתי|מי|למה|אם|אסור|הסבר|מבלי|תסביר|תשנה|מאשר|מאשרת|אשר|האם|חוץ|תסגור|שינוי|שנה)\b",
        s,
    ):
        raise UserError(NO_MATCH)
    if re.search(r"\b(?:and|plus|also|ואחר|ואז|וגם|בנוסף)\b|\b(?:before|after)\s+(?:[a-z]+ing|i|we|you)\b", s):
        raise UserError(NO_MATCH)
    if re.search(
        r"\b(?:no|not|don['’]?t|never|stop|cancel|avoid|without|except|instead|then|or|if|confirm|ignore|approve|run|install|delete|save|password|paste|send|close|kill|restart|shutdown|אל|לא|בלי|ללא|או|ואז|אחר כך|אשר|בטל|עצור|אישור|הסר|מחק|תמחק|למחוק|סגור|שלח|הדבק|הפעל)\b",
        s,
    ):
        raise UserError(NO_MATCH)
    if re.search(
        r"\b(?:and|plus|after|before)\s+(?:then\s+)?(?:go|open|also|scroll|switch|change|maximize|minimize|show|find|search|draw|paint|press|move|click|type|close|save)\b|\bו(?:ת?גלול|ת?פתח|ת?עבור|ת?מזער|ת?גדיל|הגדל|צייר|תצייר|לחץ|תלחץ|ת?סגור)\b",
        s,
    ):
        raise UserError(NO_MATCH)
    return s


_TAB = r"(?:tabs?|[להב]?(?:טאב|לשונית|כרטיסי[י]?ה))"
_WINDOW = r"(?:windows?|apps?|applications?|[להב]?(?:חלון|יישום|אפליקציה|תוכנה))"


def concept(candidate, s):
    """Embeddings describe similarity, not consent. Require explicit evidence for the proposed action."""

    def has(pattern):
        return bool(re.search(r"\b(?:" + pattern + r")\b", s))

    k = candidate.value if candidate.kind == "key" else candidate.kind
    if k != "minimize" and has(r"taskbar|[מלב]?שורת המשימות"):
        return False
    if k == "scroll":
        if has(_WINDOW + "|" + _TAB + "|menu|button|icon|volume|עוצמה|כפתור|קול|[בה]?(?:כרום|אתר|קישור)"):
            return False
        down = has("down|below|bottom|lower|מטה|למטה|לרדת|רד|תרד|המשך")
        up = has("up|above|top|higher|מעלה|למעלה|לעלות|עלה|תעלה|תחילת")
        return (
            down != up
            and down == (candidate.value == "down")
            and has(
                r"scroll|page|document|screen|move|show|go|[לת]?גל[ול]ל|גלילה|[הבל]?(?:עמוד|מסמך|דף|מסך)|המשך|תרד|תעלה"
            )
        )
    if k == "switch windows":
        if has("restore|recover|unminimi[sz]e|שחזר"):
            return False
        return has(_WINDOW + "|יישומים|חלונות|היישומים") and has(
            "other|switch|change|previous|next|last|another|back|[תה]?חלף|תחליף|החלף|הקוד[םמ][הת]?|קודם|אחר|השני|בין|הבא"
        )
    if k == "show desktop":
        return has("desktop|hide all (?:the )?windows|שולחן|הסתר את כל החלונות") and not has(
            "settings|הגדרות|background|wallpaper|image|תמונה|הרקע|רקע|fill|whole|create|files?|folders?|rename|new|צור|קובץ|שם|תיקיה|תיקייה"
        )
    if k == "file explorer":
        return has(r"files?|folders?|explorer|[הב]?(?:סייר|תיקי[י]?ה|קבצים|תיקיות)") and not has(
            "rename|modify|create|new|remove|change|תמחק|תשנה|שנה|צור"
        )
    if k == "site":
        # Chrome and "this page" do not identify Nova's saved destination.
        target = r"(?:web ?site|site|link|web ?page|url|web address)"
        return (
            has(
                rf"(?:my |saved ){target}|{target} (?:that )?i saved"
                r"|[להב]?(?:אתר|קישור|לינק|דף) (?:שלי|ה?שמור|ששמרתי|ששמרנו)"
            )
            and has(r"open|visit|show|launch|go|take|load|פתח|תעלה|הראה|הצג|עבור")
            and not has(
                r"edge|firefox|safari|opera|[בל]?(?:אדג|פיירפוקס|ספארי)|private|incognito|download|refresh|reload|this|that page|current|other|another|of|for"
                r"|כתובת|של|אחר|הזה|הנוכחי|פרטי|בסתר|רענן"
            )
        )
    if k == "find":
        return has(r"search|find|look (?:up|for)|[הב]?(?:חיפוש|חפש)|[לת]?חפש") and not has(
            "files?|folders?|google|internet|web|קבצים|מייל|computer|[בהל]?מחשב|device|system|[בהל]?מערכת"
        )
    if k == "minimize":
        if has("restore|recover|from|bring back|unminimi[sz]e|החזר|שחזר|משורת המשימות"):
            return False
        if has("הקטן לשורת המשימות"):
            return True
        if has("minimi[zs]e|מזער"):
            return not has("taskbar|שורת המשימות") or has(_WINDOW)
        return has(_WINDOW) and (
            has("smaller|shrink|הקטן")
            or (has("move|put|תוריד|העבר") and has("(?:on|to|onto) (?:the )?taskbar|לשורת המשימות"))
        )
    if k == "maximize":
        return has(
            "maximi[zs]e|bigger|fill|enlarge|whole screen|פרוס|הגדל|תגדיל|ל?הגדיל|כל המסך|במסך מלא|למסך מלא"
        ) and has(_WINDOW + "|maximi[zs]e|מסך|הגדל")
    if k == "address bar":
        return not has("saved|launch|open|visit|שמור|פתח|copy|העתק|תעתיק|להעתיק") and has(
            "address bar|url|web address|שורת הכתובת|[לה]?שדה הכתובת|כתובת האתר"
        )
    if k == "reload page":
        return has("refresh|reload|[תל]?רענן|טען") and not has("files?|desktop|קלסר|קבצים|שולחן")
    if k in {"next tab", "previous tab", "reopen tab", "new tab"}:
        if has("next to|beside|ליד|בצמוד"):
            return False
        signals = {
            "next tab": "next|right|forward|[ה]?הבא[ה]?|הבא|הבאה|ימינה",
            "previous tab": "previous|left|back|before|[ה]?קוד[םמ][תה]?|קודם|שמאלה|לפני",
            "new tab": "new|another|fresh|חדש[ה]?|נוספת|נוסף",
            "reopen tab": "reopen|restore|recover|שחזר|החזר|שוב",
        }
        return has(_TAB) and [key for key, sig in signals.items() if has(sig)] == [k]
    return False


class Lexicon:
    """XLM-R unigram segmentation for Nova's restricted English and Hebrew input."""

    def __init__(self, path):
        vocab = json.loads(checked(path, TOKEN_SHA).read_bytes())["model"]["vocab"]
        self.scores = {
            s: (i, p) for i, (s, p) in enumerate(vocab) if re.fullmatch(r"[a-zA-Z0-9\u05d0-\u05ea▁:'’\-]+", s)
        }
        self.longest = max(map(len, self.scores))

    def encode(self, s):
        ids = [0]
        for word in ("query: " + s).split():
            piece = "▁" + word
            n = len(piece)
            best = [(0.0, -1, -1)] + [(-math.inf, -1, -1)] * n
            for i in range(n):
                for j in range(i + 1, min(n, i + self.longest) + 1):
                    option = self.scores.get(piece[i:j])
                    if option:
                        token, score = option
                        value = best[i][0] + score
                        if value > best[j][0]:
                            best[j] = (value, i, token)
            tokens = []
            while n:
                _, n, token = best[n]
                if n < 0:
                    raise UserError(NO_MATCH)
                tokens.append(token)
            ids.extend(reversed(tokens))
        return ids + [2]


class Matcher:
    def __init__(self, root=BRAIN, *, threads=None, build=False, active=True):
        import numpy as np
        import onnxruntime as ort

        ort.disable_telemetry_events()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads or min(4, max(1, (os.cpu_count() or 2) // 2))
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
        opts.add_session_config_entry("session.intra_op.allow_spinning", "1" if active else "0")
        if active:
            # Keep the workers available during this prediction only. Avoid
            # spinning on idle cores between separate voice requests.
            opts.add_session_config_entry("session.force_spinning_stop", "1")
        root = Path(root)
        self.tokenizer = Lexicon(root / "tokenizer.json")
        self.net = ort.InferenceSession(
            str(checked(root / "e5.onnx", MODEL_SHA)), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.names = {i.name for i in self.net.get_inputs()}
        if build:
            self.vectors = np.stack([self.encode(clean(text)) for _, text in SAMPLES])
        else:
            raw = (root / "commands.bin").read_bytes()
            if raw[:32] != signature() or len(raw) != 32 + 384 * 4 * len(SAMPLES):
                raise UserError("The command library does not match this build. Extract a fresh Nova ZIP.")
            self.vectors = np.frombuffer(raw[32:], dtype="<f4").reshape(len(SAMPLES), 384)
        self.groups = np.asarray([i for i, _ in SAMPLES], dtype=np.int32)

    def encode(self, text):
        import numpy as np

        ids = np.array([self.tokenizer.encode(text)], dtype=np.int64)
        data = {"input_ids": ids, "token_type_ids": np.zeros_like(ids), "attention_mask": np.ones_like(ids)}
        output = self.net.run(None, {k: data[k] for k in self.names})[0][0].mean(axis=0)
        return output / np.linalg.norm(output)

    def nearest(self, text):
        import numpy as np

        vec = self.encode(text)
        sims = np.einsum("ij,j->i", self.vectors, vec, optimize=False)
        scores = np.full(len(HEADERS), -np.inf, dtype=np.float32)
        np.maximum.at(scores, self.groups, sims)
        top, second = scores.argsort()[-2:][::-1]
        return HEADERS[top], float(scores[top]), float(scores[top] - scores[second])

    def propose(self, text):
        s = filter_request(text)
        # Similarities often confuse opposites. Require a unique compatible concept,
        # then require a strong semantic match close to the best of the entire set.
        candidates = [i for i, c in enumerate(HEADERS) if concept(c, s)]
        if len(candidates) != 1:
            raise UserError(NO_MATCH)
        import numpy as np

        i = candidates[0]
        vec = self.encode(s)
        similarity = np.einsum("ij,j->i", self.vectors, vec, optimize=False)
        score = float(similarity[self.groups == i].max())
        best = float(similarity.max())
        cmd = HEADERS[i]
        if not math.isfinite(score + best) or score < 0.86 or best - score > 0.02:
            raise UserError(NO_MATCH)
        return cmd


def signature():
    # v1 vector files bind the command kind, value and every phrase.
    # Keep that wire format independent of dataclass repr and its newer fields.
    if any(cmd != Command(cmd.kind, cmd.value) for cmd, _ in CATALOG):
        raise ValueError("A new command field needs a reviewed vector index format.")
    rows = (f"(Command(kind={cmd.kind!r}, value={cmd.value!r}), {phrases!r})" for cmd, phrases in CATALOG)
    data = "(" + ", ".join(rows) + ")"
    return hashlib.sha256((MODEL_SHA + TOKEN_SHA + data).encode()).digest()


def router():
    global _MATCHER
    with LOCK:
        if _MATCHER is None:
            _MATCHER = Matcher()
        return _MATCHER


def loaded():
    """A speculative suggestion must never pay for loading an inactive model."""
    return _MATCHER


def scroll_query(command, hebrew):
    """Both directions in either language. Build only from a parsed local command."""
    if command == Command("scroll", "down"):
        return "גלול למטה" if hebrew else "scroll down"
    if command == Command("scroll", "up"):
        return "גלול למעלה" if hebrew else "scroll up"
    return None


def predict(model, command, query):
    """One local call. Keep any error with that prediction until the exact phrase is accepted."""
    import time

    start = time.perf_counter()
    try:
        answer, error = model.propose(query), None
    except Exception as exc:
        answer, error = None, exc
    return model, command, query, answer, error, start, time.perf_counter()


def resolve(meter, model, command, query):
    """Claim a prediction once for the same utterance. Never substitute an answer from another turn."""
    from .timings import ms

    requested = meter.at
    pending, meter.prediction = meter.prediction, None
    result = pending.result() if pending is not None else None
    if result is None or result[0] is not model or result[1:3] != (command, query):
        result = predict(model, command, query)
    _, _, _, answer, error, start, end = result
    meter.note("inference_total", ms(end - start))
    meter.note("inference_overlap", ms(min(end, requested) - start))
    if error is not None:
        raise error
    return answer
