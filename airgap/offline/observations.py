"""Per-task evidence for the private Windows client, never saved or copied to diagnostics.

An acknowledgement says that the client submitted input. A later frame can
establish a visible change, but cannot independently prove a user's whole goal.
"""

from __future__ import annotations

import asyncio
import io
import math
import re
import struct
from collections import Counter, deque
from dataclasses import dataclass

from freefall.providers.base import ProviderError
from PIL import Image, ImageChops

from . import UserError

MAX_STROKES = 6
MAX_TURNS = 10
HEADER = struct.Struct(">BdI")
PAINT = {"mspaint", "paint"}
DRAW = re.compile(
    r"\b(?:draw|צייר|ציירי|לצייר|שרטט|תצייר)\b|\b(?:sketch|doodle|paint)\s+(?:an?|the|some|it|over|me)\b"
    r"|\b(?:make|create) (?:a )?(?:drawing|sketch|doodle|stroke)\b",
    re.I,
)


@dataclass(frozen=True)
class View:
    seq: int
    captured: float
    layout: tuple
    table: str
    jpeg: bytes
    controls: Counter | None = None

    def controls_changed(self, newer):
        return self.controls is not None and newer.controls is not None and self.controls != newer.controls

    @property
    def size(self):
        return self.layout[:2]

    def image(self):
        with Image.open(io.BytesIO(self.jpeg)) as photo:
            if photo.size != self.size or photo.width * photo.height > 10_000_000:
                raise UserError("Image size changed. Check the application before continuing.")
            return photo.convert("RGB")


@dataclass
class Pending:
    cmd_id: str
    line: str
    before: View
    stroke: tuple = ()
    posted: float | None = None


def material_change(a, b):
    """Ignore single-pixel flicker and JPEG noise. A bigger change is still just evidence."""
    if a.size != b.size:
        return True
    r, g, b = ImageChops.difference(a, b).split()
    changes = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v >= 32 else 0)
    box = changes.getbbox()
    if not box:
        return False
    w, h = box[2] - box[0], box[3] - box[1]
    if w <= 6 and h >= 3 * w:
        return False  # Typical blinking insertion caret
    return changes.histogram()[255] >= 12


def check_current_target(view, now, verb, line, images):
    if not now or now.layout != view.layout:
        raise UserError("App geometry changed. Check the app before continuing.")
    if view.seq == now.seq:
        return
    if verb in ("click", "double", "drag", "move") and images:
        # A scrolling list may shift a new row under a blank area of the target.
        # Compare across the full width of the band, including both drag ends.
        parts = line.split()
        y1 = int(parts[2])
        y2 = int(parts[4]) if verb == "drag" else y1
        old, new = view.image(), now.image()
        band = (0, max(0, min(y1, y2) - 28), old.width, min(old.height, max(y1, y2) + 29))
        if material_change(old.crop(band), new.crop(band)):
            raise UserError("The app changed at the target while Nova was waiting. No input sent.")
    elif view.table != now.table and verb in {
        "focus",
        "type",
        "press",
        "select",
        "set",
        "toggle",
        "expand",
        "collapse",
    }:
        raise UserError("The app controls changed while Nova was waiting. No input sent.")


def same_path(a, b):
    def near(a, b):
        return max(abs(x - y) for x, y in zip(a, b, strict=True)) <= 3

    return near(a, b) or near(a, b[2:] + b[:2])


def visible_stroke(before, after, stroke, canvas):
    """Count distributed changes along the *requested* line, not the whole image.

    Test interior samples as well as endpoints. A changed status bar, cursor
    or a handful of unrelated selection handles cannot establish a stroke.
    """
    if before.size != after.size:
        return False
    x, y, u, v = stroke
    left, top, right, bottom = canvas
    if not all(left <= a < right and top <= b < bottom for a, b in ((x, y), (u, v))):
        return False
    length = math.hypot(x - u, y - v)
    if length < 5:
        return False
    distinct = min(48, max(5, int(length // 3)))
    delta = ImageChops.difference(before, after)
    r, g, b = delta.crop(canvas).split()
    change = ImageChops.lighter(ImageChops.lighter(r, g), b)
    changed = sum(change.histogram()[40:])
    if changed > min((length + 128) * 128, (right - left) * (bottom - top) * 0.5):
        return False
    # Reject changes spreading far outside the stroke, e.g. a dismissed
    # flyout or a selection marquee surrounding the expected path.
    bounds = change.point(lambda v: 255 if v >= 40 else 0).getbbox()
    if not bounds:
        return False
    max_width = max(6, min(56, round(length * 0.5)))
    leftmost, t, r, b = bounds
    if (
        leftmost + left < min(x, u) - max_width
        or r + left > max(x, u) + max_width + 1
        or t + top < min(y, v) - max_width
        or b + top > max(y, v) + max_width + 1
    ):
        return False
    # Walk raster rows (or columns) and check only across the line.
    # Sampling along it would count the nearby dash of a selection box.
    horizontal = abs(u - x) >= abs(v - y)
    span = max(abs(u - x), abs(v - y))
    probes = min(512, span + 1)
    through = 0
    for n in range(probes):
        f = round(span * n / (probes - 1)) / span
        a, b = round(x + (u - x) * f) - left, round(y + (v - y) * f) - top
        if any(
            0 <= c < right - left and 0 <= d < bottom - top and change.getpixel((c, d)) >= 40
            for c, d in ((a, b + k) if horizontal else (a + k, b) for k in (-1, 0, 1))
        ):
            through += 1
    if through < math.ceil(0.83 * probes):
        return False
    hits = 0
    for n in range(distinct):
        frac = (n + 0.5) / distinct
        a, b = round(x + (u - x) * frac), round(y + (v - y) * frac)
        sample = delta.crop((max(left, a - 2), max(top, b - 2), min(right, a + 3), min(bottom, b + 3)))
        if max(high for _, high in sample.getextrema()) >= 40:
            hits += 1
    return hits >= math.ceil(distinct * 0.65)


class Observations:
    def __init__(self, task, images, status, select_canvas=None):
        self.task = task
        self.images = images
        self.status = status
        self.select_canvas = select_canvas
        self.paint = task.app.casefold().removesuffix(".exe") in PAINT
        self.want_canvas = self.paint and images and bool(DRAW.search(task.text))
        self.canvas = None
        self.canvas_layout = None
        self.paths = []
        self.packet = None
        self.meta = None
        self.recent = deque(maxlen=4)
        self.basis = None
        self.pending = None
        self.changed = asyncio.Event()
        self.observed = 0
        self.tries = 0
        self.problem = ""
        self.checked = []
        self.quiet = ""

    @property
    def latest(self):
        return self.recent[-1] if self.recent else None

    def frame(self, raw):
        if len(raw) < HEADER.size:
            return
        _, _, seq = HEADER.unpack_from(raw)
        self.packet = (seq, raw[HEADER.size :] if self.images else b"")

    def message(self, kind, data):
        if kind == "media.frame.meta":
            self.meta = data
        elif kind == "ax.elements" and self.packet and self.meta:
            seq, jpeg = self.packet
            meta = self.meta
            if seq != meta.get("seq") or seq != data.get("frame_seq"):
                return
            layout = (meta["width"], meta["height"], meta["display"], tuple(meta["region"]))
            # The client can resend a table with new references or omit the
            # rows when unchanged. Neither is evidence of an effect.
            table = data["table"]
            controls = None
            if data.get("unchanged") is True:
                if self.latest and self.latest.table == table:
                    controls = self.latest.controls
            elif isinstance(data.get("elements"), list):
                # Ignore enumeration order and per-table row numbers. Preserve
                # duplicate rows, accessibility state, labels and geometry.
                controls = Counter(
                    tuple(sorted((k, v) for k, v in row.items() if k != "n")) for row in data["elements"]
                )
            self.recent.append(View(seq, meta["captured"], layout, table, jpeg, controls))
            self.meta = self.packet = None
            self.changed.set()
        elif kind == "computer.command.results" and self.pending:
            for item in data.get("results", []):
                if self.pending.posted is None and item.get("cmd_id") == self.pending.cmd_id:
                    if item.get("ok") is True:
                        self.pending.posted = item["at"]
                    else:
                        self.pending = None
                        self.problem = "Windows refused the action. Check the target and focus. No retry sent."
                    self.changed.set()
                    break

    async def before_turn(self):
        if self.problem:
            return
        p = self.pending
        if p is not None:
            deadline = asyncio.get_running_loop().time() + 2.5
            while True:
                self.changed.clear()
                if self.pending is not p or self.problem:
                    break
                view = self.latest
                if (
                    view
                    and p.posted is not None
                    and view.seq > p.before.seq
                    and view.captured >= p.posted + (0.025 if p.stroke else 0.4)
                ):
                    if p.stroke:
                        if p.before.layout != view.layout:
                            self.problem = (
                                "Canvas moved or resized. Check the drawing. The stroke was not retried."
                            )
                            break
                        ok = visible_stroke(p.before.image(), view.image(), p.stroke, self.canvas)
                    else:
                        ok = p.before.controls_changed(view) or (
                            self.images and material_change(p.before.image(), view.image())
                        )
                    if ok:
                        self.observed += 1
                        self.checked.append(p.line.split(" ", 1)[0])
                        self.pending = None
                        self.status(
                            "Observed a change along the stroke."
                            if p.stroke
                            else "Observed a new app state after input."
                        )
                        break
                try:
                    await asyncio.wait_for(
                        self.changed.wait(), max(0.001, deadline - asyncio.get_running_loop().time())
                    )
                except TimeoutError:
                    if self.pending is not p or self.problem:
                        break
                    fresh = self.latest
                    if (
                        not p.stroke
                        and p.posted is not None
                        and fresh
                        and fresh.seq > p.before.seq
                        and fresh.captured >= p.posted + 0.4
                        and fresh.layout == p.before.layout
                        and (
                            p.line.startswith("focus #")
                            or (
                                self.paint
                                and self.images
                                and self.canvas
                                and p.line.startswith(("click ", "press #"))
                            )
                        )
                    ):
                        self.quiet = p.line
                        self.pending = None
                        self.status("No visible change. Checking the selected control before continuing.")
                        break
                    self.problem = (
                        "No visible stroke along the requested path. Check the brush, canvas and selection. Nova stopped without repeating the stroke."
                        if p.stroke
                        else "Windows accepted input, but no change was verified in the app. Check the result before retrying."
                    )
                    break
        self.basis = self.latest

    async def canvas_for(self, view):
        if view and self.canvas and self.canvas_layout == view.layout:
            return
        if not self.select_canvas or not self.images:
            raise UserError("Drawing needs an app image and confirmed canvas bounds.")
        try:
            async with asyncio.timeout(55):
                rect = await self.select_canvas(view.jpeg)
        except TimeoutError:
            raise UserError("Canvas selection expired. Nothing was drawn.") from None
        if not rect:
            raise UserError("Canvas selection cancelled. Nothing was drawn.")
        left, top, right, bottom = rect
        w, h = view.size
        if not (
            0 <= left < right <= w and 0 <= top < bottom <= h and right - left >= 10 and bottom - top >= 10
        ):
            raise UserError("Select a drawing region inside the app image.")
        if not self.latest or self.latest.layout != view.layout:
            raise UserError("App moved during selection. Check the window and retry.")
        self.canvas = tuple(rect)
        self.canvas_layout = view.layout

    async def guidance(self):
        if self.problem:
            raise ProviderError(self.problem)
        self.tries += 1
        view = self.basis or self.latest
        hint = f"Turn {self.tries} of {MAX_TURNS}. Inspect the current result before done. Never repeat an earlier stroke."
        if self.quiet:
            hint += " No change was verified for the last step. Never repeat it or claim success. Check the target before proceeding."
        if self.checked:
            hint += (
                " A change was observed after "
                + ", ".join(self.checked)
                + ". Verify the requested result yourself."
            )
        if self.paint:
            hint += (
                f" At most one drag per turn. {MAX_STROKES - len(self.paths)} of {MAX_STROKES} strokes left."
            )
            if self.want_canvas and view:
                try:
                    await self.canvas_for(view)
                except UserError as e:
                    self.problem = str(e)
                    raise ProviderError(self.problem) from None
            if view and self.canvas and self.canvas_layout == view.layout:
                left, top, right, bottom = self.canvas
                w, h = view.size
                hint += f" Approved canvas in 0..1000 coordinates: ({math.ceil(1000 * left / w)}, {math.ceil(1000 * top / h)}) to ({math.floor(1000 * (right - 1) / w)}, {math.floor(1000 * (bottom - 1) / h)}). Keep strokes inside."
        return hint

    async def dispatch(self, cmd):
        line = cmd["line"]
        verb = line.partition(" ")[0]
        if verb == "release":
            return
        if self.problem or self.pending:
            raise UserError(self.problem or "A previous action still needs a new observation. Stopped.")
        if verb in ("say", "done", "wait"):
            return
        if self.quiet:
            if self.quiet == line:
                raise UserError("No change was verified. Nova stopped before repeating that step.")
            if self.quiet.startswith("focus #"):
                if verb != "type" or line.split(" ", 2)[1] != self.quiet.split()[1]:
                    raise UserError("Focus was not verified. Only the same named text field can receive input.")
            elif verb != "drag":
                raise UserError("No change was verified. Check the selected tool before continuing.")
        seq = cmd.get("frame_seq", cmd.get("seq"))
        view = next((v for v in [self.basis, *self.recent] if v and v.seq == seq), None)
        if not view or not self.latest or self.latest.layout != view.layout:
            raise UserError("App geometry changed. Check the app before continuing.")
        stroke = ()
        if verb == "drag" and self.paint:
            await self.canvas_for(view)
            stroke = tuple(map(int, line.split()[1:]))
            if len(stroke) != 4:
                raise UserError("Invalid stroke.")
            left, top, right, bottom = self.canvas
            x, y, u, v = stroke
            if not (left <= min(x, u) and max(x, u) < right and top <= min(y, v) and max(y, v) < bottom):
                raise UserError("The requested drag leaves the approved canvas. No input was sent.")
            if math.hypot(u - x, v - y) < 5:
                raise UserError("This stroke is too short to verify.")
            if len(self.paths) >= MAX_STROKES or any(same_path(stroke, old) for old in self.paths):
                raise UserError("Repeated stroke or drawing limit reached. Check the canvas before continuing.")
        now = self.latest
        check_current_target(view, now, verb, line, self.images)
        if verb == "move":
            return
        if stroke:
            self.paths.append(stroke)
        self.quiet = ""
        self.pending = Pending(cmd["cmd_id"], line, now, stroke)
