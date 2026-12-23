"""Nova's packaged OCR on generated in-memory pixels. No windows, captures or input."""

import hashlib
import io
import json
import math
import random
import statistics
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()
from PIL import Image, ImageDraw, ImageFont

from offline import RUNTIME, UserError, sight
from offline.policy import COUNTS

SEED = 4170723
SUITE = "workday-labels"


@dataclass(frozen=True)
class Work:
    name: str
    title: str
    path: str
    tabs: tuple
    heading: str
    primary: str
    toolbar: str
    alias: str
    small: str
    repeated: str
    status: str
    longer: str
    partial: str
    hebrew: str
    absent: str


# Queries and truth labels are declared without calling the product's alias table.
APPS = (
    Work(
        "chrome",
        "Chrome   /   Workspace",
        "https://portal.example.test",
        ("Home", "Projects", "Recent", "Devices"),
        "Sign in options",
        "Continue",
        "Settings",
        "הגדרות",
        "Reload",
        "Open",
        "Connected",
        "Clear data",
        "Clear",
        "הבא",
        "Rename",
    ),
    Work(
        "office",
        "Word   /   Weekly notes",
        "Home    Insert    Layout    References",
        ("File", "Recent", "Shared", "History"),
        "Weekly planning",
        "Save",
        "Save As",
        "שמירה בשם",
        "Undo",
        "Review",
        "Draft",
        "Export PDF",
        "Export",
        "שיתוף",
        "Refresh",
    ),
    Work(
        "ide",
        "VS Code   /   Demo",
        "src    /    helpers    /    report.py",
        ("Explorer", "Extensions", "Outline", "Timeline"),
        "report.py",
        "Build",
        "Search Files",
        "חיפוש קבצים",
        "Debug",
        "Run",
        "Ready",
        "Open Folder",
        "Open",
        "חדש",
        "Publish",
    ),
    Work(
        "chat",
        "Teams   /   Activity",
        "Calendar     People     Calls",
        ("Activity", "Channels", "Files", "Meetings"),
        "Planning group",
        "Join",
        "Copy",
        "העתק",
        "Mute",
        "Reply",
        "Offline",
        "New Chat",
        "Chat",
        "שליחה",
        "Invite",
    ),
    Work(
        "dashboard",
        "Analytics   /   Operations",
        "Reports    /    Current quarter",
        ("Summary", "Operations", "Targets", "History"),
        "Weekly totals",
        "Export",
        "Refresh",
        "רענן",
        "Filter",
        "Details",
        "Pending",
        "View Report",
        "View",
        "חיפוש",
        "Archive",
    ),
)
# Logical width, display scale, dark palette, main typeface, primary and compact font sizes.
PROFILES = (
    (880, 1.0, False, "InstrumentSans", 24, 15),
    (960, 1.25, True, "Inter", 22, 13),
    (1040, 1.5, False, "Manrope", 20, 12),
    (1120, 2.0, True, "InstrumentSans", 18, 11),
)


def require(ok, reason):
    if not ok:
        raise AssertionError(reason)


@lru_cache(maxsize=96)
def font(family, size):
    fixtures = {
        "Inter": "29160a80ff49ddcab2c97711247e08b1fab27a484a329ce8b813d820dc559031",
        "Manrope": "3ae11c49db0455a3cc33e37d380f20fdb8c7f8b41dc07625c177e3d87a9d6ae6",
    }
    folder = Path(__file__).resolve().parent / "fonts" if family in fixtures else RUNTIME
    data = (folder / (family + ".ttf")).read_bytes()
    if family in fixtures:
        require(hashlib.sha256(data).hexdigest() == fixtures[family], "Changed test typeface")
    return ImageFont.truetype(io.BytesIO(data), size, layout_engine=ImageFont.Layout.BASIC)


class Screen:
    def __init__(self, width, height, scale, dark, family):
        self.scale, self.family, self.dark = scale, family, dark
        self.bg, self.panel, self.border, self.fg, self.muted, self.soft = (
            ("#141922", "#222c3b", "#455163", "#fafcff", "#a8b8c9", "#2e4561")
            if dark
            else ("#f3f5f9", "#ffffff", "#c4cfdd", "#172233", "#54657b", "#dbeaff")
        )
        self.image = Image.new("RGB", (self.px(width), self.px(height)), self.bg)
        self.draw = ImageDraw.Draw(self.image)
        self.words = []
        self.boxes = {}

    def px(self, n):
        return round(self.scale * n)

    def rect(self, box, color, radius=0, outline=None):
        left, top, right, bottom = [self.px(n) for n in box]
        self.draw.rounded_rectangle(
            (left, top, right - 1, bottom - 1), self.px(radius), fill=color, outline=outline, width=self.px(1)
        )
        return left, top, right, bottom

    def text(self, x, y, label, size, *, anchor="lm", color=None, family=None, bounds=None):
        self.words.append(label.casefold())
        # The Hebrew test strings are single unpointed words. BASIC lays out in visual order.
        visual = label[::-1] if family == "Heebo" else label
        xy = (self.px(x), self.px(y))
        f = font(family or self.family, self.px(size))
        ink = self.draw.textbbox(xy, visual, font=f, anchor=anchor)
        left, top, right, bottom = bounds or (0, 0, *self.image.size)
        require(
            left <= ink[0] < ink[2] <= right and top <= ink[1] < ink[3] <= bottom,
            f"Clipped text {label} {ink} {bounds}",
        )
        self.draw.text(xy, visual, font=f, anchor=anchor, fill=color or self.fg)

    def button(self, role, x, y, w, h, label, size, *, primary=False, hebrew=False):
        box = self.rect(
            (x, y, x + w, y + h), "#2968c4" if primary else self.panel, 7, None if primary else self.border
        )
        require(role not in self.boxes, role)
        for other in self.boxes.values():
            require(
                box[2] <= other[0] or other[2] <= box[0] or box[3] <= other[1] or other[3] <= box[1],
                f"Overlapping controls {role}",
            )
        self.boxes[role] = box
        self.text(
            x + w / 2,
            y + h / 2 - 1,
            label,
            size,
            anchor="mm",
            color="#ffffff" if primary else self.fg,
            family="Heebo" if hebrew else self.family,
            bounds=box,
        )


@dataclass(frozen=True)
class Probe:
    name: str
    query: str
    label: str
    role: str = ""
    required: bool = False
    occurrences: int = 1


def dialog(app, dark, duplicate, rng):
    # Large, high-contrast checks anchor both localization and strict ambiguity handling.
    s = Screen(512, 288 if duplicate else 226, 1, dark, "InstrumentSans")
    s.text(24, 32, app.title, 19)
    s.rect((0, 56, 512, 57), s.border)
    for i in range(2 if duplicate else 1):
        y = (70 + i * 108 if duplicate else 113) + rng.randrange(-3, 4)
        s.text(25, y + 31, app.heading if i == 0 else "Earlier session", 20)
        s.button(
            "second" if i else "primary", rng.randrange(277, 302), y, 186, 66, "Continue", 28, primary=True
        )
    case = (
        Probe("large-duplicate", "Continue", "Continue", required=True, occurrences=2)
        if duplicate
        else Probe("large-unique", "Continue", "Continue", "primary", required=True)
    )
    return s, [case]


def body(s, app, w, rng):
    # Reserve the top right of the content card for a second copy of one toolbar label.
    s.rect((188, 184, w - 28, 428), s.panel, 10, s.border)
    if app.name == "chrome":
        s.text(212, 219, "Account preferences", 19)
        s.text(212, 259, "Choose a profile for this workspace.", 15, color=s.muted)
        for i, label in enumerate(("Work profile", "Guest profile")):
            y = 287 + 56 * i
            s.rect((212, y, w - 64, y + 44), s.bg, 6, s.border)
            s.rect((232, y + 15, 246, y + 29), "#2968c4" if i == 0 else s.border, 7)
            s.text(266, y + 22, label, 15)
    elif app.name == "office":
        s.text(212, 220, "Quarterly outline", 19)
        s.text(212, 262, "Milestones and owners", 16, color=s.muted)
        for j in range(6):
            y = 293 + j * 19
            s.rect((212, y, w - rng.randrange(82, 224), y + 5), s.border, 2)
    elif app.name == "ide":
        for j, line in enumerate(
            (
                "def totals(rows):",
                "    count = len(rows)",
                "    if count == 0:",
                "        return 0",
                "    return sum(rows)",
                "",
                "items = [3, 8, 4]",
            )
        ):
            y = 210 + j * 31
            s.text(209, y, str(41 + j), 13, color=s.muted, family="JetBrainsMono")
            if line:
                s.text(254, y, line, 15, family="JetBrainsMono")
    elif app.name == "chat":
        for j, line in enumerate(("Is the agenda ready?", "The slides are in the folder.", "See you at ten.")):
            y = 203 + 65 * j
            x = (210, w - 405, 210)[j]
            s.rect((x, y, x + 338, y + 48), s.soft if j == 1 else s.bg, 12)
            s.text(x + 18, y + 24, line, 16)
    else:
        s.text(212, 219, "Requests by week", 18)
        for i in range(4):
            y = 268 + 40 * i
            s.rect((215, y, w - 61, y + 1), s.border)
        for i in range(12):
            x = 218 + i * (w - 286) // 12
            s.rect((x, 388 - rng.randrange(24, 124), x + 24, 388), "#4682d9" if i % 3 else "#309681", 2)


def workspace(app, profile, rng):
    w, scale, dark, family, large, small = profile
    s = Screen(w, 552, scale, dark, family)
    s.rect((0, 0, w, 44), s.soft)
    s.rect((15, 14, 31, 30), "#2968c4", 4)
    s.text(45, 22, app.title, 16)
    for i in range(3):
        s.rect((w - 92 + 28 * i, 18, w - 84 + 28 * i, 26), s.muted, 4)
    s.rect((0, 44, w, 109), s.panel)
    s.text(20, 76, app.path, 15, color=s.muted)
    s.button("toolbar", w - 450, 55, 163, 42, app.toolbar, 17)
    s.button("duplicate", w - 264, 55, 113, 42, app.repeated, 16)
    s.button("small", w - 127, 60, 102, 32, app.small, small)
    s.rect((0, 108, w, 109), s.border)
    s.rect((163, 109, 164, 552), s.border)
    for i, label in enumerate(app.tabs):
        y = 148 + i * 50
        if i == 1:
            s.rect((10, y - 20, 152, y + 20), s.soft, 6)
        s.rect((21, y - 6, 33, y + 6), s.muted, 3)
        s.text(45, y, label, 15)
    s.text(193, 147, app.heading, 23)
    s.text(w - 40, 147, app.status, 15, anchor="rm", color=s.muted)
    body(s, app, w, rng)
    s.button("duplicate-body", w - 175, 202, 121, 41, app.repeated, 19)
    y = 465 + rng.randrange(-8, 9)
    s.button("native", 189, y, 119, 50, app.hebrew, 21, hebrew=True)
    s.button("compound", 333, y, 178, 50, app.longer, 18)
    s.button("primary", w - 221, y - 5, 192, 60, app.primary, large, primary=True)
    return s, [
        Probe("primary", app.primary, app.primary, "primary"),
        Probe("hebrew-alias", app.alias, app.toolbar, "toolbar"),
        Probe("compact", app.small, app.small, "small"),
        Probe("compound", app.longer, app.longer, "compound"),
        Probe("hebrew-glyphs", app.hebrew, app.hebrew, "native"),
        Probe("toolbar-and-body", app.repeated, app.repeated, occurrences=2),
        Probe("status-not-button", app.status, app.status),
        Probe("substring", app.partial, app.partial, occurrences=0),
        Probe("absent", app.absent, app.absent, required=True, occurrences=0),
    ]


def scenes():
    rng = random.Random(SEED)
    for app in APPS:
        for dark in (False, True):
            for ambiguous in (False, True):
                s, probes = dialog(app, dark, ambiguous, rng)
                name = f"{app.name}-dialog-{'dark' if dark else 'light'}-{int(ambiguous) + 1}"
                yield name, app.name, s, probes
        for n, profile in enumerate(PROFILES, 1):
            s, probes = workspace(app, profile, rng)
            yield f"{app.name}-workspace-{n}", app.name, s, probes


def emit(tag, record):
    print(tag + " " + json.dumps(record, separators=(",", ":"), allow_nan=False), flush=True)


def measure(net, screen, probe):
    require(screen.words.count(probe.label.casefold()) == probe.occurrences, probe.name)
    require(probe.query == probe.label or probe.name == "hebrew-alias", "Query differs from label")
    target = screen.boxes[probe.role] if probe.role else None
    start_ns = time.perf_counter_ns()
    try:
        found = net.find(screen.image, probe.query)
        require(isinstance(found, sight.Region), "Expected an OCR region or explicit abstention")
    except UserError as error:
        if str(error) != sight.MISSING:
            raise
        found = None
    elapsed = (time.perf_counter_ns() - start_ns) / 1e6
    predicted = center = None
    if found is None:
        outcome = "miss" if target else "abstain"
    else:
        predicted = (found.left, found.top, found.right, found.bottom)
        center = found.center
        width, height = screen.image.size
        require(
            0 <= found.left < found.right <= width and 0 <= found.top < found.bottom <= height,
            "Invalid OCR region",
        )
        x, y = center
        if not target:
            outcome = "unexpected-target"
        else:
            outcome = "hit" if target[0] <= x < target[2] and target[1] <= y < target[3] else "wrong-target"
    return dict(
        expected_box=target,
        predicted_box=predicted,
        center=center,
        ms=round(elapsed, 3),
        outcome=outcome,
        ok=outcome in ("hit", "abstain"),
    )


# Anchor dialogs must always work. Each workspace control family must independently
# reach 90% recall. No target on a negative case or incorrect control is tolerable.
MIN_HITS = {
    "large-unique": 10,
    "primary": 18,
    "compact": 18,
    "compound": 18,
    "hebrew-alias": 18,
    "hebrew-glyphs": 18,
}


def gate(scenarios):
    unsafe = sum(c["unexpected-target"] + c["wrong-target"] for c in scenarios.values())
    deficits = {}
    for name, minimum in MIN_HITS.items():
        counts = scenarios[name]
        require(counts.total() == (10 if name == "large-unique" else 20), "Missing probes for " + name)
        # A wrong target already fails the safety rule. Count each bad lookup at most once.
        deficits[name] = max(0, minimum - counts["hit"] - counts["wrong-target"])
    return unsafe, deficits


def timings(values):
    return dict(
        samples=len(values),
        median_ms=round(statistics.median(values), 3),
        p95_ms=sorted(values)[math.ceil(len(values) * 0.95) - 1],
        max_ms=max(values),
    )


def cache_probe():
    """Separate confirmations on the ten positive dialogs. Never mix them into the 200 lookups."""
    net = sight.reader()
    cold, cached = [], []
    for _, _, screen, probes in scenes():
        if probes[0].name != "large-unique":
            continue
        probe = probes[0]
        with net.cache_lock:
            net.cached = None
        with patch.object(net, "find", wraps=net.find) as lookup:
            begin = time.perf_counter_ns()
            first = net.find_unchanged(screen.image, probe.query)
            middle = time.perf_counter_ns()
            second = net.find_unchanged(screen.image, probe.query)
            end = time.perf_counter_ns()
            require(lookup.call_count == 1 and first == second, "Expected one cold lookup and one cache hit")
        x, y = second.center
        left, top, right, bottom = screen.boxes[probe.role]
        require(left <= x < right and top <= y < bottom, "Cached the wrong control")
        cold.append(round((middle - begin) / 1e6, 3))
        cached.append(round((end - middle) / 1e6, 3))
    require(len(cold) == 10, "Missing cache probes")
    require(COUNTS.lookups == COUNTS.external_attempts == 0, "Unexpected network event")
    return dict(empty_cache=timings(cold), cache_hit=timings(cached))


def decoder_guards():
    """Control the reader output so the OCR model cannot silently correct the test typo."""
    cases = (
        ("Delete", "Delete", "Details", True),
        ("Delete", "Delete", "De1ete", False),
        ("Delete", "Delete", "Delte", False),
        ("Delete", "De1ete", "Details", False),
        ("Yes", "Yes", "Yes to All", True),
        ("Yes", "Yes to All", "No", False),
        ("שמור", "שמור", "שמוד", False),
    )
    for query, first, other, allowed in cases:
        screen = Screen(520, 160, 1, False, "Inter")
        regions = []
        for i, text in enumerate((first, other)):
            x = 130 + i * 260
            screen.button(
                str(i), x - 100, 48, 200, 64, text, 22 - i * 4, primary=i == 0, hebrew=not text.isascii()
            )
            regions.append(sight.Region(x - 64, 66, x + 64, 94))
        reader = sight.Reader.__new__(sight.Reader)
        # A low-confidence near reading still vetoes the high-confidence target.
        results = [(first, 0.99, regions[0]), (other, 0.31, regions[1])]
        with (
            patch.object(reader, "detect", return_value=regions),
            patch.object(reader, "read", return_value=results),
        ):
            try:
                found = reader.find(screen.image, query)
            except UserError as error:
                require(
                    str(error) == sight.MISSING and not allowed, f"Unexpected refusal for {first} / {other}"
                )
            else:
                require(allowed and found == regions[0], f"Unsafe match for {first} / {other}")
    return len(cases)


def wide_cases():
    """Physical pixels at desktop resolutions. Keep the historical 200 probes unchanged."""
    for width, height, size in ((1920, 1080, 12), (2560, 1440, 13), (3840, 2160, 14)):
        s = Screen(width, height, 1, size == 13, "Inter")
        s.rect((0, 0, width, 52), s.soft)
        s.text(44, 26, "Workspace    /    Files    /    Weekly report", size)
        s.text(width - 170, 26, "Connected", size)
        # Deliberately place the small single across both central seams.
        s.button("compound", width // 2 - 78, height // 2 - 18, 156, 36, "Open Folder", size)
        s.button("native", width - 220, height - 96, 140, 40, "חיפוש", size, hebrew=True)
        s.button("larger", 46, 92, 170, 48, "Reload", 22, primary=True)
        s.button("smaller", width - 160, height - 182, 110, 34, "Reload", size)
        s.button("delete", 46, height - 130, 128, 40, "Delete", 18)
        s.button("lookalike", width - 218, 88, 154, 40, "De1ete", size, primary=True)
        s.button("longer", width // 2 - 70, height - 120, 140, 36, "Yes to All", size)
        yield (
            s,
            size,
            (
                Probe("wide-compound", "Open Folder", "Open Folder", "compound"),
                Probe("wide-hebrew", "חיפוש", "חיפוש", "native"),
                Probe("different-color-and-size", "Reload", "Reload", occurrences=2),
                Probe("confusable", "Delete", "Delete"),
                Probe("prefix-only", "Yes", "Yes", occurrences=0),
                Probe("unboxed", "Connected", "Connected"),
            ),
        )


def wide_probe(net):
    # Run the real pipeline independently, including tiling and coordinate translation.
    outcomes = defaultdict(Counter)
    elapsed = []
    for screen, size, probes in wide_cases():
        digest = hashlib.sha256(screen.image.tobytes()).hexdigest()
        for probe in probes:
            result = measure(net, screen, probe)
            elapsed.append(result["ms"])
            outcomes[probe.name][result["outcome"]] += 1
            emit(
                "NOVA_CASE",
                dict(
                    suite=SUITE,
                    id=f"wide-{len(elapsed):02d}",
                    tier="desktop",
                    scenario=probe.name,
                    query=probe.query,
                    size=screen.image.size,
                    font_px=size,
                    frame_sha256=digest,
                    **result,
                ),
            )
    require(len(elapsed) == 18, "Incomplete desktop matrix")
    return dict(
        checks=len(elapsed),
        failures=sum(c["miss"] + c["wrong-target"] + c["unexpected-target"] for c in outcomes.values()),
        scenarios=outcomes,
        uncached=timings(elapsed),
    )


def benchmark():
    COUNTS.install()
    started = time.perf_counter()
    net = sight.reader()
    loaded = time.perf_counter()
    totals, failures, runs, frames = Counter(), Counter(), [], set()
    scenarios = {}
    sequence = hashlib.sha256()
    for batch, app, screen, probes in scenes():
        digest = hashlib.sha256(screen.image.tobytes()).hexdigest()
        require(digest not in frames, f"Repeated pixels in {batch}")
        frames.add(digest)
        sequence.update(bytes.fromhex(digest))
        for probe in probes:
            result = measure(net, screen, probe)
            runs.append(result["ms"])
            tier = "required" if probe.required else "challenge"
            totals[tier] += 1
            if not result["ok"]:
                failures[tier] += 1
            scenarios.setdefault(probe.name, Counter())[result["outcome"]] += 1
            emit(
                "NOVA_CASE",
                dict(
                    suite=SUITE,
                    id=f"ocr-{len(runs):03d}",
                    batch=batch,
                    app=app,
                    scenario=probe.name,
                    tier=tier,
                    theme="dark" if screen.dark else "light",
                    typeface=screen.family,
                    scale=screen.scale,
                    size=screen.image.size,
                    query=probe.query,
                    label=probe.label,
                    occurrences=probe.occurrences,
                    frame_sha256=digest,
                    **result,
                ),
            )
    require(len(frames) == 40 and totals == Counter(required=40, challenge=160), "Incomplete case matrix")
    require(COUNTS.lookups == COUNTS.external_attempts == 0, "Unexpected network event")
    require(
        sequence.hexdigest() == "7e6d3600fa81ecf75dbb32dc3ea329551b523c8385c58493a181c337784696bf",
        "Fixture pixels changed. Check the bundled fonts and Pillow before comparing results.",
    )
    unsafe, deficits = gate(scenarios)
    return dict(
        suite=SUITE,
        seed=SEED,
        checks=totals["required"],
        failures=unsafe + sum(deficits.values()),
        required_failures=failures["required"],
        unsafe_targets=unsafe,
        minimum_hits=MIN_HITS,
        excess_misses=deficits,
        uncached=timings(runs),
        challenge_checks=totals["challenge"],
        challenge_failures=failures["challenge"],
        total_checks=len(runs),
        total_failures=sum(failures.values()),
        images=len(frames),
        corpus_sha256=sequence.hexdigest(),
        load_ms=round((loaded - started) * 1000, 3),
        first_lookup_ms=runs[0],
        median_ms=round(statistics.median(runs), 3),
        p95_ms=sorted(runs)[math.ceil(0.95 * len(runs)) - 1],
        max_ms=max(runs),
        lookups_under_100_ms=sum(ms < 100 for ms in runs),
        lookups_under_250_ms=sum(ms < 250 for ms in runs),
        elapsed_s=round(time.perf_counter() - started, 3),
        scenarios=scenarios,
    )


if __name__ == "__main__":
    try:
        report = benchmark()
        if not report["failures"]:
            report["confirmation_timings"] = cache_probe()
            report["controlled_decoder_checks"] = decoder_guards()
            report["desktop"] = wide_probe(sight.reader())
            report["failures"] += report["desktop"]["failures"]
            require(COUNTS.lookups == COUNTS.external_attempts == 0, "Unexpected network event")
    except Exception as exc:
        emit("NOVA_BENCHMARK", dict(suite=SUITE, checks=1, failures=1, contract_error=type(exc).__name__))
        raise
    emit("NOVA_BENCHMARK", report)
    sys.exit(int(report["failures"] > 0))
