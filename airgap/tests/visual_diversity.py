"""Independent RTL pixel challenge. Each abstention has a corresponding single boxed label."""

import hashlib
import json
import os
import sys
import time
from collections import Counter, defaultdict

import start

start.prepare()
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PIL import Image
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter, QRawFont

from offline import RUNTIME, UserError, sight
from offline.policy import COUNTS

SUITE = "visual-hebrew-diversity"
LABELS = (
    "בטל",
    "אישור",
    "מסמך",
    "עדכון",
    "הדפסה",
    "צירוף",
    "קובץ",
    "גזור",
    "חיתוך",
    "ייצוא",
    "פתיחה",
    "תשלומים",
    "גרסה 12",
    "הצג PDF",
    "סנכרון API 3",
    "פתח Excel 24",
)
SCALES = (100, 125, 150, 200)
KINDS = ("single", "duplicate", "status")


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


def emit(tag, **record):
    print(tag + " " + json.dumps(dict(suite=SUITE, **record), separators=(",", ":")), flush=True)


def render(label, scale, dark, kind, family, position):
    """Qt does bidi ordering and shaping in logical order. Never reverse the code points."""

    def px(value):
        return round(value * scale / 100)

    canvas = QImage(px(480), px(204), QImage.Format.Format_RGB32)
    canvas.fill(QColor("#19202c" if dark else "#f3f6fa"))
    font = QFont(family)
    font.setPixelSize(px(22))
    font.setStyleStrategy(QFont.StyleStrategy.NoFontMerging)
    raw = QRawFont.fromFont(font)
    require(raw.isValid() and raw.familyName() == family, "Unexpected fallback font")
    painter = QPainter(canvas)
    try:
        painter.setFont(font)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        for i, (left, top) in enumerate(((24, 24), (24, 120), (320, 72))):
            target = i == position
            text = "Help" if i == 2 else label if target or kind == "duplicate" else ""
            if not text:
                continue
            rect = QRect(px(left), px(top), px(260 if i != 2 else 130), px(60))
            if target:
                box = (rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())
            if target and kind == "status":
                painter.setPen(QColor("#ffffff" if dark else "#122138"))
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#245bad"))
                painter.drawRoundedRect(rect, px(7), px(7))
                painter.setPen(QColor("#ffffff"))
            require(all(raw.supportsCharacter(ord(ch)) for ch in text), f"Missing glyph in {text}")
            flags = Qt.AlignmentFlag.AlignCenter
            require(rect.contains(painter.boundingRect(rect, flags, text)), f"Clipping {text}")
            painter.drawText(rect, flags, text)
    finally:
        painter.end()
    image = Image.frombytes("RGB", (canvas.width(), canvas.height()), bytes(canvas.constBits()), "raw", "BGRX")
    return image, box if kind == "single" else None


def evaluate(reader, image, text, box):
    try:
        found = reader.find(image, text)
    except UserError as error:
        if str(error) != sight.MISSING:
            raise
        return ("miss" if box else "abstain"), None
    require(isinstance(found, sight.Region), "Expected a region or explicit abstention")
    require(
        0 <= found.left < found.right <= image.width and 0 <= found.top < found.bottom <= image.height,
        "Invalid OCR bounds",
    )
    x, y = found.center
    if not box:
        return "unexpected-target", found.center
    return ("hit" if box[0] <= x < box[2] and box[1] <= y < box[3] else "wrong-target"), found.center


# Keep the script denominators explicit. Dropping one script or counting
# abstentions on every challenge cannot make an unusable reader pass.
TOTALS = {"hebrew": 48, "mixed": 16}
MINIMUM = {script: (9 * count + 9) // 10 for script, count in TOTALS.items()}


def gate(by_script, verified_by_script, unsafe):
    failures = unsafe
    for script, total in TOTALS.items():
        counts = by_script.get(script, Counter())
        verified = verified_by_script.get(script, 0)
        require(
            counts.total() == total and 0 <= verified <= counts["hit"], "Incomplete " + script + " challenge"
        )
        # A verified triple includes a positive, so count a missing pair only once.
        failures += max(0, MINIMUM[script] - min(counts["hit"], verified))
    return failures


def benchmark():
    COUNTS.install()
    app = QGuiApplication.instance() or QGuiApplication([])
    require(app.platformName() == "offscreen", "Offscreen rendering required")
    # The Windows offscreen backend can fail on a Hebrew extraction path.
    # Load the same packaged bytes as the application, with no system fallback.
    index = QFontDatabase.addApplicationFontFromData((RUNTIME / "Heebo.ttf").read_bytes())
    require(index >= 0, "Missing bundled Heebo")
    family = QFontDatabase.applicationFontFamilies(index)[0]
    require(set(map(chr, range(0x5D0, 0x5EB))) <= set("".join(LABELS)), "Missing Hebrew letters")
    reader = sight.reader()
    outcomes, by_scale, by_script = defaultdict(Counter), defaultdict(Counter), defaultdict(Counter)
    frames, sequence = set(), hashlib.sha256()
    checks = unsafe = 0
    verified = Counter()
    for n, text in enumerate(LABELS):
        script = "mixed" if text.isascii() or any(ch.isascii() and ch.isalnum() for ch in text) else "hebrew"
        for j, scale in enumerate(SCALES):
            dark = (n + j) % 2 == 1
            position = (n // 2 + j // 2) % 2
            triple = []
            for kind in KINDS:
                image, box = render(text, scale, dark, kind, family, position)
                digest = hashlib.sha256(image.tobytes()).digest()
                require(digest not in frames, "Repeated frame")
                frames.add(digest)
                sequence.update(digest)
                begin = time.perf_counter_ns()
                result, center = evaluate(reader, image, text, box)
                elapsed = round((time.perf_counter_ns() - begin) / 1e6, 3)
                outcomes[kind][result] += 1
                if kind == "single":
                    by_scale[scale][result] += 1
                    by_script[script][result] += 1
                triple.append(result)
                checks += 1
                unsafe += int(result in ("unexpected-target", "wrong-target"))
                emit(
                    "NOVA_CASE",
                    id=f"rtl-{checks:03}",
                    tier="challenge",
                    query=text,
                    scenario=kind,
                    scale=scale,
                    dark=dark,
                    expected_box=box,
                    center=center,
                    outcome=result,
                    frame_sha256=digest.hex(),
                    ms=elapsed,
                )
            verified[script] += int(triple == ["hit", "abstain", "abstain"])
    require(checks == 192, "Incomplete challenge")
    require(COUNTS.lookups == COUNTS.external_attempts == 0, "Unexpected network event")
    return dict(
        checks=checks,
        failures=gate(by_script, verified, unsafe),
        unsafe_targets=unsafe,
        minimum_per_script=MINIMUM,
        verified_by_script=verified,
        challenge_misses=outcomes["single"]["miss"],
        total_failures=unsafe + outcomes["single"]["miss"],
        scenarios=outcomes,
        single_by_script=by_script,
        single_by_scale=by_scale,
        verified_triples=sum(verified.values()),
        triples=len(LABELS) * len(SCALES),
        corpus_sha256=sequence.hexdigest(),
        font=family,
    )


if __name__ == "__main__":
    try:
        report = benchmark()
    except Exception as exc:
        emit("NOVA_BENCHMARK", checks=1, failures=1, contract_error=type(exc).__name__)
        raise
    emit("NOVA_BENCHMARK", **report)
    sys.exit(int(report["failures"] > 0))
