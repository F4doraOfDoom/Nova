"""Local screen text. The detector and reader never receive a network address or save a frame."""

from __future__ import annotations

import hashlib
import re
import threading
import time
import unicodedata
from dataclasses import dataclass

from . import UserError
from .matching import BRAIN, checked

DET = "193bab7a04fca699a6c82e6abb5b81bdb28177f0abd4062552b04908dafb19f8"
REC = "9ef676d6ed3c88256a2d92c640c44f25b0c40947e111b14b8be8f594091563e6"
LETTERS = "90d82973d17d9840dfca4b6e3014eb77f6e444d33d8f7ad2fc028658ceac92e0"
HE_REC = "f4018b7f6d1a87cd09ef7184286898186036c06dd9c90edb3971dda0f0aba4f9"
HE_CHARS = "1bdb9e6baaf155ba0661c1a0687bd84ad2bb140a912e0a7c8e5c10eb496b4766"
LOCK = threading.Lock()
_READER = None
MISSING = "No unique match. Which button? Say the full label in the active window, or zoom in and try again."
# Translate only common controls, never infer a different action from a similar spelling.
NAMES = {
    "אישור": "ok",
    "אוקיי": "ok",
    "אוקי": "ok",
    "ביטול": "cancel",
    "פתיחה": "open",
    "פתח": "open",
    "חפש": "search",
    "חיפוש": "search",
    "חיפוש קבצים": "search files",
    "שמור": "save",
    "שמירה": "save",
    "שמירה בשם": "save as",
    "שמור בשם": "save as",
    "הבא": "next",
    "חזרה": "back",
    "הקודם": "previous",
    "הגדרות": "settings",
    "עזרה": "help",
    "העתק": "copy",
    "הדבק": "paste",
    "רענן": "refresh",
    "סגור": "close",
    "צור תיקייה": "new folder",
    "תיקייה חדשה": "new folder",
    "ייצוא": "export",
    "שיחה חדשה": "new chat",
    "צ׳אט חדש": "new chat",
    "צ'אט חדש": "new chat",
    "הודעה חדשה": "new message",
    "צרף": "attach",
    "הצטרף": "join",
    "המשך": "continue",
    "הגשה": "submit",
    "שיתוף": "share",
    "שתף": "share",
    "הורדה": "download",
    "תצוגה": "view",
    "עריכה": "edit",
    "צור": "create",
    "העדפות": "preferences",
}

# One conservative, explicit reverse label per command. Seeing both in
# one window remains ambiguous, irrespective of the spoken language.
NAMES.update(
    {
        "save": "שמור",
        "save as": "שמור בשם",
        "cancel": "ביטול",
        "open": "פתח",
        "ok": "אישור",
        "new chat": "שיחה חדשה",
        "search": "חיפוש",
        "next": "הבא",
        "previous": "הקודם",
        "close": "סגור",
        "settings": "הגדרות",
        "edit": "עריכה",
        "copy": "העתק",
        "paste": "הדבק",
        "help": "עזרה",
        "join": "הצטרף",
    }
)


def normalize(text):
    normalized = (
        unicodedata.normalize("NFKC", text)
        .casefold()
        .translate(str.maketrans({"’": "'", "‘": "'", "׳": "'", "״": '"', "“": '"', "”": '"'}))
    )
    return " ".join(normalized.split()).removesuffix("...").rstrip()


def labels(text):
    s = normalize(text)
    if not re.fullmatch(r"[a-z0-9א-ת][a-z0-9א-ת ._()'\"&-]{0,47}", s):
        raise UserError("Say one visible label, such as “find button open”.")
    return (s, NAMES[s]) if s in NAMES else (s,)


@dataclass(frozen=True)
class Region:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def center(self):
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2


def components(prob):
    """Group connected horizontal runs. Bound work on patterned or noisy inputs."""
    import numpy as np

    y, x = np.nonzero(np.diff(np.pad((prob > 0.2).astype(np.int8), ((0, 0), (1, 1))), axis=1))
    if len(x) > 18000:
        raise UserError(MISSING)
    groups = {}
    previous = []
    last = -1
    current = []
    for row, a, b in zip(y[::2].tolist(), x[::2].tolist(), x[1::2].tolist(), strict=True):
        if row != last:
            previous, current = (current if row == last + 1 else []), []
            last = row
        connected = [r for i, j, r in previous if b >= i and a <= j]
        if not connected:
            group = [a, row, b, row + 1]
            groups[id(group)] = group
        else:
            group = connected[0]
            group[0] = min(a, group[0])
            group[2] = max(b, group[2])
            group[3] = row + 1
            for other in connected[1:]:
                if other is group or id(other) not in groups:
                    continue
                groups.pop(id(other))
                group[0] = min(group[0], other[0])
                group[1] = min(group[1], other[1])
                group[2] = max(group[2], other[2])
                for items in (previous, current):
                    for run in items:
                        if run[2] is other:
                            run[2] = group
        current.append([a, b, group])
    return [b for b in groups.values() if b[2] - b[0] >= 4 and b[3] - b[1] >= 3]


def enclosed(pixels, box):
    """Require four coherent edges around the text. Pixels cannot establish a control role."""
    import numpy as np

    h = max(5, box.bottom - box.top)
    x, y = box.center
    width = max(5, box.right - box.left)

    # Inspect a thin plus around this label, independently of screen size and theme.
    def pairs(vertical):
        cx, cy = (y, x) if vertical else (x, y)
        half = max(2, int((h if vertical else width) * 0.35))
        extent = int((width / 2 + 7 * h) if vertical else 2.6 * h)
        a = max(0, cy - extent)
        b = cy + extent + 1
        left = max(0, cx - half)
        right = cx + half
        area = pixels[left:right, a:b].transpose(1, 0, 2) if vertical else pixels[a:b, left:right]
        if area.shape[0] < 5 or area.shape[1] < 3:
            return []
        # A filled rectangle or an outline gives a consistent step across most of the row.
        diff = np.diff(area.astype(np.int16), axis=0)
        parts = np.flatnonzero(np.max(np.abs(diff), axis=2).astype(bool).mean(axis=1) > 0.72)
        best = np.max(np.abs(diff[parts].mean(axis=1)), axis=1) if len(parts) else np.empty(0)
        distances = parts[best >= 14] + a + 0.5 - cy
        low = width * 0.42 if vertical else h * 0.43
        first = distances[distances <= -low]
        last = distances[distances >= low]
        return [
            (int(before + cy), int(after + cy))
            for before in reversed(first[-4:])
            for after in last[:4]
            if abs(before + after) < max(h * 0.61, (after - before) * 0.17)
        ]

    def edge(a, b):
        # Small cross sections can land on letter stems, dividers or neighboring
        # widgets. Verify a consistent signed step along the actual side too.
        trim = len(a) // 8
        diff = (a.astype(np.int16) - b)[trim : len(a) - trim]
        return max((diff >= 12).mean(axis=0).max(), (diff <= -12).mean(axis=0).max()) >= 0.72

    horizontal, vertical = pairs(False), pairs(True)
    for top, bottom in horizontal:
        for left, right in vertical:
            if all(
                edge(pixels[row, left + 1 : right + 1], pixels[row + 1, left + 1 : right + 1])
                for row in (top, bottom)
            ) and all(
                edge(pixels[top + 1 : bottom + 1, col], pixels[top + 1 : bottom + 1, col + 1])
                for col in (left, right)
            ):
                return True
    return False


def repeated_ink(image, box):
    """Veto an identical glyph run elsewhere, even if the detector lost the other control."""
    import numpy as np

    if (box.right - box.left) * (box.bottom - box.top) > 524288:
        raise UserError(MISSING)
    gray = image.convert("L")
    crop = np.asarray(gray.crop((box.left, box.top, box.right, box.bottom)))
    ink = np.abs(crop.astype(np.int16) - int(np.median(crop))) >= 40
    ys, xs = ink.nonzero()
    if len(xs) < 12:
        return False
    # Search for a high-detail scan line, then verify the entire tight crop.
    left, right = int(xs.min()), int(xs.max()) + 1
    top, bottom = int(ys.min()), int(ys.max()) + 1
    row = int(np.argmax(np.count_nonzero(np.diff(ink, axis=1), axis=1)))
    if right - left < 5 or bottom - top < 5:
        return False
    anchor = crop[row, left:right].tobytes()
    template = crop[top:bottom, left:right].tobytes()
    pixels = gray.tobytes()
    start = 0
    for _ in range(128):
        at = pixels.find(anchor, start)
        if at < 0:
            return False
        start = at + 1
        y, x = divmod(at, gray.width)
        y += top - row
        if abs(x - left - box.left) < right - left and abs(y - top - box.top) < bottom - top:
            continue
        if x + right - left > gray.width or y < 0 or y + bottom - top > gray.height:
            continue
        if gray.crop((x, y, x + right - left, y + bottom - top)).tobytes() == template:
            return True
    # An excessively repetitive scene cannot establish uniqueness.
    return True


def visual_words(text):
    """Map simple, whitespace-separated RTL and LTR words to their visual positions.

    Only handle strong Hebrew or Latin words and European digits. Punctuation
    and mixed-script tokens have ambiguous boundaries, so decline those.
    """
    words = normalize(text).split()
    if not 2 <= len(words) <= 6:
        return []
    if not re.search("[א-ת]", text) or not re.search("[a-zA-Z0-9]", text):
        return []
    # A number has LTR digits. After Hebrew, spaces between separate
    # numbers follow the surrounding RTL order. After Latin, keep one run.
    base = next(unicodedata.bidirectional(c) for c in normalize(text) if c.isalpha())
    runs = []
    strong = base
    for word in words:
        if not re.fullmatch("[א-ת]+|[a-z][a-z0-9]*|[0-9]+", word):
            return []
        direction = unicodedata.bidirectional(word[0])
        if direction != "EN":
            strong = direction
        if not runs or strong != runs[-1][0]:
            runs.append((strong, []))
        runs[-1][1].append((direction == "R", word))
    if base == "R":
        runs.reverse()
    return [item for direction, run in runs for item in (reversed(run) if direction == "R" else run)]


def word_boxes(im, box, count):
    """Separate a short line only at visible gaps in the ink, keeping every glyph."""
    import numpy as np

    if (box.right - box.left) * (box.bottom - box.top) > 524288:
        raise UserError(MISSING)
    gray = np.asarray(im.crop((box.left, box.top, box.right, box.bottom)).convert("L"))
    ink = np.abs(gray.astype(np.int16) - int(np.median(gray))) >= 40
    columns = ink.any(axis=0)
    edges = np.flatnonzero(np.diff(np.r_[False, columns, False]))
    gaps = sorted(
        ((int(b - a), int((a + b) // 2)) for a, b in zip(edges[1:-1:2], edges[2::2], strict=True)), reverse=True
    )
    if len(gaps) < count - 1 or gaps[count - 2][0] < max(2, gray.shape[0] * 0.16):
        return []
    cuts = [box.left] + sorted(box.left + x for _, x in gaps[: count - 1]) + [box.right]
    return [Region(a, box.top, b, box.bottom) for a, b in zip(cuts[:-1], cuts[1:], strict=True)]


# A similar spelling can disqualify a candidate. It can never authorize one.
_LOOKALIKE = str.maketrans(
    {"1": "l", "i": "l", "|": "l", "0": "o", "5": "s", "8": "b", "ד": "ר", "ו": "י", "ן": "י", "כ": "ב"}
)


def competitor(word, key):
    a, b = (v.translate(_LOOKALIKE).replace(" ", "") for v in (word, key))
    if a == b:
        return True
    if min(len(a), len(b)) < 3 or abs(len(a) - len(b)) > 1:
        return False
    if len(a) < len(b):
        a, b = b, a
    # Single replacement, dropped glyph or neighboring transposition.
    i = next((i for i, (x, y) in enumerate(zip(a, b, strict=False)) if x != y), len(b))
    if len(a) > len(b):
        return a[i + 1 :] == b[i:]
    return a[i + 1 :] == b[i + 1 :] or (a[i : i + 2] == b[i : i + 2][::-1] and a[i + 2 :] == b[i + 2 :])


def strips(n, maximum, margin):
    """Provide context on both sides of each seam."""
    count = max(1, (n - 2 * margin - 1) // (maximum - 2 * margin) + 1)
    for i in range(count):
        start, stop = i * n // count, (i + 1) * n // count
        yield start, stop, max(0, start - margin), min(n, stop + margin)


def same_detection(a, b):
    # Match only across tiles, never suppress neighboring detections from one tile.
    return abs(a.center[0] - b.center[0]) * 4 <= min(a.right - a.left, b.right - b.left) and abs(
        a.center[1] - b.center[1]
    ) * 4 <= min(a.bottom - a.top, b.bottom - b.top)


def text_in_panel(im, box):
    """Some detectors return a whole bordered rectangle. Trim only after blank gutters."""
    import numpy as np

    h, w = box.bottom - box.top, box.right - box.left
    if h < 24 or w < 2 * h or w * h > 524288:
        return box
    crop = np.asarray(im.crop((box.left, box.top, box.right, box.bottom)).convert("L"))
    # A solid separating band must surround all four sides of the inner crop.
    inset = h // 5
    inner = crop[inset:-inset, inset:-inset]
    bg = int(inner[0, 0])
    if not all(np.all(band == bg) for band in (inner[:2], inner[-2:], inner[:, :2], inner[:, -2:])):
        return box
    y, x = np.nonzero(np.abs(inner.astype(np.int16) - bg) >= 32)
    if len(x) < 12:
        return box
    pad = max(3, (int(y.max() - y.min()) + 1) // 3)
    left, top = box.left + inset, box.top + inset
    return Region(
        max(left, left + int(x.min()) - pad),
        max(top, top + int(y.min()) - pad),
        min(box.right - inset, left + int(x.max()) + pad + 1),
        min(box.bottom - inset, top + int(y.max()) + pad + 1),
    )


class Reader:
    hebrew = None

    def __init__(self, root=BRAIN, *, threads=3, include_hebrew=True):
        import onnxruntime as ort

        ort.disable_telemetry_events()
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = threads
        opt.inter_op_num_threads = 1
        opt.log_severity_level = 3
        for key in ("inter", "intra"):
            opt.add_session_config_entry("session." + key + "_op.allow_spinning", "0")

        def model(name, sha):
            return ort.InferenceSession(
                str(checked(root / name, sha)), sess_options=opt, providers=["CPUExecutionProvider"]
            )

        self.cache_lock = threading.Lock()
        self.cached = None
        self.det = model("detect.onnx", DET)
        self.rec = model("read.onnx", REC)
        self.letters = [""] + list(checked(root / "alphabet.txt", LETTERS).read_text(encoding="utf-8")) + [" "]

        if include_hebrew:
            self.hebrew = model("read-he.onnx", HE_REC)
            self.letters_he = (
                [""]
                + checked(root / "alphabet-he.txt", HE_CHARS).read_text(encoding="utf-8").splitlines()
                + [" "]
            )

    def detect(self, im, limit=640):
        # Keep flat controls and status text as possible competitors.
        w, h = im.size
        if max(w, h) <= 1120:
            return self.detect_all(im, limit)
        if max(w, h) > 8192 or w * h > 16777216:
            raise UserError(MISSING)
        boxes = []
        for x0, x1, left, r in strips(w, 1480, 144):
            for y0, y1, t, b in strips(h, 1220, 56):
                tile = im.crop((left, t, r, b))
                if all(lo == hi for lo, hi in tile.getextrema()):
                    continue
                fresh = []
                for box in self.detect_all(tile, max(limit, round(max(tile.size) * 0.6))):
                    x, y = box.center
                    if (
                        (left and box.left < 2)
                        or (r < w and box.right > tile.width - 2)
                        or (t and box.top < 2)
                        or (b < h and box.bottom > tile.height - 2)
                    ):
                        if x0 <= left + x < x1 and y0 <= t + y < y1:
                            raise UserError(MISSING)
                        continue
                    absolute = Region(left + box.left, t + box.top, left + box.right, t + box.bottom)
                    # A 1px detector shift can place *both* centers across a seam.
                    # Keep every complete region, merging only repeat observations.
                    if not any(same_detection(absolute, other) for other in boxes):
                        fresh.append(absolute)
                boxes.extend(fresh)
                if len(boxes) > 96:
                    raise UserError(MISSING)
        return [text_in_panel(im, box) for box in boxes]

    def detect_all(self, im, limit=640):
        import numpy as np
        from PIL import Image

        w, h = im.size
        scale = min(1.5, limit / max(w, h))
        nw, nh = [max(32, round(n * scale / 32) * 32) for n in (w, h)]
        a = np.asarray(im.resize((nw, nh), Image.Resampling.BILINEAR), np.float32)[:, :, ::-1] / 255.0
        a -= np.array([0.485, 0.456, 0.406], np.float32)
        a /= np.array([0.229, 0.224, 0.225], np.float32)
        prob = self.det.run(None, {"x": np.ascontiguousarray(a.transpose(2, 0, 1)[None])})[0][0, 0]
        ph, pw = prob.shape
        boxes = []
        for x, y, r, b in components(prob):
            if float(prob[y:b, x:r].mean()) < 0.36:
                continue
            dx, dy = (b - y) * 0.53, (b - y) * 0.5
            left = max(0, int(w * (x - dx) / pw))
            t = max(0, int(h * (y - dy) / ph))
            right = min(w, round(w * (r + dx) / pw))
            bottom = min(h, round(h * (b + dy) / ph))
            if right - left >= 5 and bottom - t >= 5:
                boxes.append(Region(left, t, right, bottom))
            if len(boxes) > 96:
                raise UserError("Too many labels. Zoom in on the button or say its full name.")
        return boxes

    def read(self, im, boxes):
        return self._read(im, boxes, self.rec, self.letters)

    def _read(self, im, boxes, model, letters):
        import numpy as np
        from PIL import Image

        todo = []
        for box in boxes:
            new = min(480, round((box.right - box.left) * 48 / (box.bottom - box.top)))
            if new >= 5:
                todo.append((new, box))
        todo.sort(key=lambda entry: entry[0])
        for offset in range(0, len(todo), 8):
            group = todo[offset : offset + 8]
            # Keep enough blank context for short words in the RTL sequence model,
            # independently of the widths of other controls in the same batch.
            minimum = 224 if model is self.hebrew else 48
            width = max(minimum, ((group[-1][0] + 15) // 16) * 16)
            a = np.zeros((len(group), 3, 48, width), dtype=np.float32)
            for k, (new, box) in enumerate(group):
                crop = im.crop((box.left, box.top, box.right, box.bottom)).resize(
                    (new, 48), Image.Resampling.BILINEAR
                )
                a[k, :, :, :new] = (np.asarray(crop, np.float32)[:, :, ::-1].transpose(2, 0, 1) / 127.5) - 1
            result = model.run(None, {"x": a})[0]
            for (_, box), probs in zip(group, result, strict=True):
                ids = probs.argmax(axis=1)
                keep = (ids != 0) & np.r_[True, ids[1:] != ids[:-1]]
                if keep.any():
                    confidence = float(probs[keep, ids[keep]].mean())
                    yield "".join(letters[i] for i in ids[keep]), confidence, box

    def mixed_matches(self, im, boxes, words):
        candidates = {}
        tasks = {True: [], False: []}
        for box in boxes:
            parts = word_boxes(im, box, len(words))
            if parts:
                if len(candidates) >= 12:
                    raise UserError(MISSING)
                candidates[box] = parts
                for part, (rtl, _) in zip(parts, words, strict=True):
                    tasks[rtl].append(part)
        recognized = {}
        for rtl, parts in tasks.items():
            run = self._read(im, parts, self.hebrew, self.letters_he) if rtl else self.read(im, parts)
            for word, confidence, part in run:
                recognized[part] = normalize(word), (0.82 if rtl else 0.86) <= confidence <= 1.001
        for box, parts in candidates.items():
            actual = [recognized.get(part, ("", False)) for part in parts]
            observed = " ".join(word for word, _ in actual)
            target = " ".join(word for _, word in words)
            if observed == target:
                yield box, all(passed for _, passed in actual)
            elif competitor(observed, target):
                yield box, False

    def find_unchanged(self, im, text):
        # One short-lived digest and box. Never retain an image or an OCR transcript.
        # Any pixel change forces fresh detection, including after an approval.
        key = (im.size, hashlib.sha256(im.tobytes()).digest(), hashlib.sha256(text.encode("utf-8")).digest())
        with self.cache_lock:
            if self.cached and self.cached[0] == key and time.monotonic() - self.cached[1] < 16:
                return self.cached[2]
            self.cached = None
            box = self.find(im, text)
            self.cached = (key, time.monotonic(), box)
            return box

    def find(self, im, text, limit=512):
        keys = labels(text)
        boxes = self.detect(im, limit)
        matches = {}

        def collect(results, minimum):
            for word, conf, box in results:
                value = normalize(word)
                if value in keys:
                    matches[box] = matches.get(box, False) or minimum <= conf <= 1.001
                elif any(competitor(value, k) for k in keys):
                    matches.setdefault(box, False)

        if re.search("[א-ת]", text) and re.search("[a-zA-Z0-9]", text):
            words = visual_words(text)
            # The RTL model can reverse a whole numeric suffix. Never use
            # that raw sequence as proof of a mixed-direction label.
            if not words or self.hebrew is None:
                raise UserError(MISSING)
            matches.update(self.mixed_matches(im, boxes, words))
        else:
            if any(re.search("[a-z0-9]", k) for k in keys) or self.hebrew is None:
                collect(self.read(im, boxes), 0.86)
            if self.hebrew is not None and any(re.search("[א-ת]", k) for k in keys):
                collect(self._read(im, boxes, self.hebrew, self.letters_he), 0.82)
        if len(matches) != 1 or not all(matches.values()):
            raise UserError(MISSING)
        hit = next(iter(matches))
        if hit in boxes:
            # Verify the surviving detection against the original pixels,
            # only after low-confidence and unframed competitors have voted.
            import numpy as np

            if not enclosed(np.asarray(im), hit) or repeated_ink(im, hit):
                raise UserError(MISSING)
        return hit


def reader():
    global _READER
    with LOCK:
        if _READER is None:
            _READER = Reader()
        return _READER


def sample_check(status):
    """Exercise real detector and recognizer on generated pixels. Never read the desktop."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    from . import RUNTIME

    image = Image.new("RGB", (512, 240), "#141922")
    d = ImageDraw.Draw(image)
    font = ImageFont.truetype(io.BytesIO((RUNTIME / "InstrumentSans.ttf").read_bytes()), 28)
    d.rounded_rectangle((280, 134, 470, 204), radius=8, fill="#2968c4")
    d.text((375, 166), "Continue", font=font, fill="white", anchor="mm")
    d.text((34, 34), "Choose a file", font=font, fill="white")
    began = time.perf_counter()
    net = reader()
    loaded = time.perf_counter()
    x, y = net.find(image, "Continue").center
    done = time.perf_counter()
    if not (280 < x < 470 and 134 < y < 204):
        raise UserError("The generated label check missed its target. Run Offline check from a fresh copy.")
    try:
        net.find(image, "Remove")
    except UserError as e:
        if str(e) != MISSING:
            raise
    else:
        raise UserError("Screen reading selected a missing label. Run Offline check before using button names.")
    status(
        f"PASS   Local screen reader found Continue and refused a missing label. Load {(loaded - began) * 1000:.1f} ms, first lookup {(done - loaded) * 1000:.1f} ms."
    )
