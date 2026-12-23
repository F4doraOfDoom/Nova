"""Historical 48-request study only. This frozen classifier is excluded from the application."""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import unicodedata
from pathlib import Path

from paths import cache as BRAIN

from offline import UserError
from offline.voice_commands import Command

MODEL_SHA = "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88"
TOKEN_SHA = "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"
NO_MATCH = "No single supported action. Try “scroll down”, “open my website” or “draw a city”."
# Canonical commands and paraphrases. No arbitrary keys, URLs, file paths or text are model outputs.
CATALOG = (
    (
        Command("scroll", "down"),
        "Scroll down|Move down this page|Show more below|גלול למטה|רד למטה בדף|גלול את העמוד כלפי מטה",
    ),
    (
        Command("scroll", "up"),
        "Scroll up|Move up this page|Show the top part|גלול למעלה|עלה למעלה בדף|גלול את העמוד כלפי מעלה",
    ),
    (
        Command("key", "switch windows"),
        "Switch windows|Change to another application|Go to my other window|החלף חלון|עבור לחלון אחר|החלף בין היישומים",
    ),
    (
        Command("key", "show desktop"),
        "Show desktop|Reveal the desktop|Hide all windows|הצג שולחן עבודה|הראה לי את שולחן העבודה|הסתר את כל החלונות",
    ),
    (
        Command("key", "file explorer"),
        "Open File Explorer|Browse files and folders|Show my files|פתח סייר הקבצים|הצג את הקבצים שלי|פתח תיקייה",
    ),
    (
        Command("key", "next tab"),
        "Next tab|Switch to next browser tab|Tab to the right|עבור לטאב הבא|עבור ללשונית הבאה|כרטיסייה הבאה",
    ),
    (
        Command("key", "previous tab"),
        "Previous tab|Go back one browser tab|Tab to the left|חזור לטאב הקודם|לשונית קודמת|כרטיסייה קודמת",
    ),
    (
        Command("key", "maximize"),
        "Maximize window|Enlarge current window|Make this window bigger|הגדל חלון|הגדל את החלון|הצג את החלון במסך מלא",
    ),
    (
        Command("key", "minimize"),
        "Minimize window|Shrink current window|Send the app to the taskbar|מזער חלון|מזער את החלון|הקטן לשורת המשימות",
    ),
    (Command("key", "find"), "Find on this page|Open the search bar|Find text|חפש בדף|פתח את החיפוש|חפש טקסט"),
    (
        Command("site"),
        "Open my website in Chrome|Show the saved link|Open this page in Google Chrome|פתח את האתר בכרום|פתח דף אינטרנט|פתח את הקישור בדפדפן",
    ),
    (
        Command("art", "alpine"),
        "Draw mountains|Paint a forest by a mountain lake|Snowy alpine scenery|צייר הרים|נוף הררי עם אגם|יער מושלג",
    ),
    (
        Command("art", "orbit"),
        "Draw outer space|Paint stars and planets|Spacescape with a galaxy|צייר חלל|ציור כוכבים וכוכבי לכת|צייר גלקסיה",
    ),
    (
        Command("art", "coast"),
        "Draw the ocean|Paint a lighthouse by the sea|Seaside cliffs|צייר ים|ציור של מגדלור ליד הים|חוף ים",
    ),
    (
        Command("art", "city"),
        "Draw a city|Paint the skyline|Buildings and skyscrapers|צייר עיר|ציור של גורדי שחקים|נוף עירוני",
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


def filter_request(text):
    s = clean(text)
    if not s or len(s) > 180 or not re.fullmatch(r"[a-z0-9\u05d0-\u05ea '’\-]+", s):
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
    def __init__(self, root=BRAIN, *, threads=3, build=False):
        import numpy as np
        import onnxruntime as ort

        ort.disable_telemetry_events()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        for lane in ("intra", "inter"):
            opts.add_session_config_entry(f"session.{lane}_op.allow_spinning", "0")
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
        cmd, score, margin = self.nearest(s)
        if score < 0.84 or margin < 0.008 or not math.isfinite(score + margin):
            raise UserError(NO_MATCH)
        return cmd


def signature():
    return hashlib.sha256((MODEL_SHA + TOKEN_SHA + repr(CATALOG)).encode()).digest()


def router():
    global _MATCHER
    with LOCK:
        if _MATCHER is None:
            _MATCHER = Matcher()
        return _MATCHER
