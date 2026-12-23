"""Check display evidence after audit has verified the trace, frame hashes and fixture geometry.

For response timing, report the first qualifying named capture in host ms.
Require each settled action independently. Movie samples cannot supply a
timestamp. Changes in text, outlines and counters can establish a repaint.
The guest observations supply the words, target identities and scroll direction.
"""

import hashlib
import re
import struct
import zlib
from itertools import accumulate
from pathlib import Path

# Green separates the fixture's text (#F3F8FF, #B1C3DF, #6DE3FA) from
# the editor and notes backgrounds (#09162B and #121F37).
INK = 120
MASK = bytes(int(v >= INK) for v in range(256))
MIN_TEXT = 24
MIN_SCROLL = 160
MIN_COLUMNS = 8
CARET_COLUMNS = 4
TAB = "approve-mixed_tab"
TARGETS = {
    "en_scroll_down": "scroll",
    "he_scroll_up": "scroll",
    "approve-en_type_hello": "first",
    "approve-he_type_hello": "second",
    "approve-he_click_save": "save",
    "approve-en_click_new_chat": "new_chat",
}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def channel(raw, width, channels, index=1):
    """Undo PNG filters on one channel. Predictors never cross color channels."""
    stride = 1 + width * channels
    blank = bytes(width)
    above = blank
    result = bytearray()
    for start in range(0, len(raw), stride):
        mode = raw[start]
        row = raw[start + 1 + index : start + stride : channels]
        if mode == 0:
            pass
        elif mode == 1 or (mode == 4 and above == blank):
            if row != blank:
                row = bytes(n & 255 for n in accumulate(row))
        elif mode in (2, 4) and row == blank:
            # Zero Paeth residuals reconstruct the row above by induction.
            row = above
        elif mode == 2:
            if above != blank:
                row = bytes((x + y) & 255 for x, y in zip(row, above, strict=True))
        elif mode in (3, 4):
            out = bytearray(width)
            left = corner = 0
            for i, up in enumerate(above):
                if mode == 3:
                    prediction = (left + up) >> 1
                elif left == corner:
                    prediction = up
                elif up == corner or up == left:
                    prediction = left
                else:
                    a, b = up - corner, left - corner
                    da, db, dc = abs(a), abs(b), abs(a + b)
                    prediction = left if da <= db and da <= dc else up if db <= dc else corner
                left = out[i] = (row[i] + prediction) & 255
                corner = up
            row = bytes(out)
        else:
            raise RuntimeError("Bad PNG filter.")
        result.extend(row)
        above = row
    return bytes(result)


def image(folder, event, screen):
    name = event["name"]
    path = folder / name
    require(
        not path.is_symlink() and path.is_file() and path.stat().st_size <= 64 << 20,
        "Missing or invalid capture.",
    )
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == event["sha256"], "Capture changed during audit.")
    require(data[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR", "Invalid PNG header.")
    w, h, depth, color, comp, filters, interlace = struct.unpack_from(">IIBBBBB", data, 16)
    require(
        0 < w * h <= 32_000_000
        and (screen is None or [w, h] == screen)
        and depth == 8
        and color in (2, 6)
        and comp == filters == interlace == 0,
        "Unsupported screenshot.",
    )
    pos = 8
    parts = []
    while True:
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + length
        require(
            end + 4 <= len(data) and zlib.crc32(data[pos + 4 : end]) == struct.unpack_from(">I", data, end)[0],
            "Truncated or damaged PNG.",
        )
        if kind == b"IDAT":
            parts.append(data[pos + 8 : end])
        if kind == b"IEND":
            require(not length and end + 4 == len(data), "Unexpected PNG trailer.")
            break
        pos = end + 4
    channels = 3 if color == 2 else 4
    size = (1 + w * channels) * h
    decoder = zlib.decompressobj()
    raw = decoder.decompress(b"".join(parts), size + 1)
    require(len(raw) == size and decoder.eof and not decoder.unused_data, "Bad PNG data.")
    plane = channel(raw, w, channels)
    if channels == 4:
        alpha = channel(raw, w, channels, index=3)
        if alpha.count(255) != len(plane):
            plane = bytes((value * a + 127) // 255 for value, a in zip(plane, alpha, strict=True))
    require(plane.count(plane[0]) != len(plane), f"Blank display in {name}.")
    return plane


def regions(rects, screen):
    boxes = {}
    for target in ("first", "second", "scroll", "save", "new_chat"):
        x, y, right, bottom = rects[target]
        width, height = right - x, bottom - y
        if target in ("save", "new_chat"):
            # Practice.paint places each centered count 8 logical pixels
            # below a 58-high button, in a 38-high strip at the same scale.
            box = (
                x + width // 6,
                bottom + round(height * 8 / 58),
                right - width // 6,
                bottom + round(height * 46 / 58),
            )
        else:
            # Keep the scrollbar and the focus outline out of the signal.
            box = (x + 2, y + 2, right - (width // 10 if target == "scroll" else 2), bottom - 2)
        x, y, right, bottom = box
        require(0 <= x < right <= screen[0] and 0 <= y < bottom <= screen[1], "Invalid sample region.")
        boxes[target] = box
    return boxes


def sample(plane, width, box):
    x, y, right, bottom = box
    return b"".join(plane[n * width + x : n * width + right] for n in range(y, bottom)).translate(MASK)


def difference(old, new, width):
    """Return changed ink area and the count of distinct affected rows and columns."""
    delta = int.from_bytes(old, "little") ^ int.from_bytes(new, "little")
    toggles = delta.to_bytes(len(old), "little")
    columns = rows = 0
    for offset in range(0, len(old), width):
        mask = int.from_bytes(toggles[offset : offset + width], "little")
        columns |= mask
        rows += bool(mask)
    return delta.bit_count(), columns.bit_count(), rows


def prompt_visible(before, plane, screen, panel):
    """Require new, distributed ink in the measured challenge control. No OCR."""
    boxes = [r for text, *r in panel if "Nova, confirm " in text]
    require(len(boxes) == 1, "Missing or ambiguous approval control.")
    x, y, right, bottom = boxes[0]
    require(0 <= x < right <= screen[0] and 0 <= y < bottom <= screen[1], "Offscreen approval control.")
    w, h = right - x, bottom - y
    old = sample(before, screen[0], boxes[0])
    ink = sample(plane, screen[0], boxes[0])
    added = int.from_bytes(ink, "little") & ~int.from_bytes(old, "little")
    if added.bit_count() < max(80, w * h // 150):
        return False
    # A stale listening bar can contain a line of text and a bright border.
    # Require several separated strokes per row reaching into the lower third.
    rows = [i for i in range(h) if ink[i * w : (i + 1) * w].count(b"\0\1") >= 6]
    return len(rows) >= max(6, h // 3) and rows[-1] >= h * 2 // 3


def outline_matches(plane, screen, rect, *, active):
    """Both long edges of the focused editor are cyan, the others dark."""
    x, y, right, bottom = rect
    # Practice.paint draws each 66-unit outline around a 34-unit native EDIT.
    # Allow independent rounding of its edges at the fixture's display scale.
    gap = round((bottom - y) * 16 / 34)
    radius = max(3, round((bottom - y) * 3 / 34))
    for edge in (y - gap, bottom + gap):
        require(0 <= edge - radius and edge + radius <= screen[1], "Offscreen focus outline.")
        band = sample(plane, screen[0], (x, edge - radius, right, edge + radius))
        w = right - x
        counts = [band[i : i + w].count(1) for i in range(0, len(band), w)]
        if active and (max(counts) * 4 < w * 3 or min(counts) * 4 > w):
            return False
        if not active and max(counts) * 4 > w:
            return False
    return True


def desktop_changed(before, after, screen):
    """Reject the practice desktop with only a new voice bar, blink or keystroke."""
    width, height = screen
    # The fixture reserves the top 145 pixels for the overlay. Sample the
    # rest sparsely so checking a high-resolution screen stays inexpensive.
    locations = range(145 * width, width * height, 31)
    changed = sum(abs(before[i] - after[i]) >= 8 for i in locations)
    return changed * 20 >= len(locations)


def negative(name):
    return name == "en_no_wake" or name.startswith(
        ("cancel-", "wrong-", "stale-", "expiry-", "expired-", "retarget-")
    )


def unchanged_regions(name, before, after, boxes, *, target=None):
    """Every sampled region outside the intended effect must remain stable."""
    for key, (x, y, right, bottom) in boxes.items():
        if key == target or before[key] == after[key]:
            continue
        _, columns, rows = difference(before[key], after[key], right - x)
        # A blinking caret crosses most of the native EDIT height. A narrow
        # glyph or a one-pixel counter change is not a caret.
        blink = key in ("first", "second") and columns <= CARET_COLUMNS and 4 * rows >= 3 * (bottom - y)
        require(blink, f"Unexpected visible change in {key} for {name}.")


def compare(name, before, after, boxes, *, settled=True):
    target = TARGETS.get(name)
    unchanged_regions(name, before, after, boxes, target=target)
    if target is None:
        return
    x, _, right, _ = boxes[target]
    area, columns, rows = difference(before[target], after[target], right - x)
    if target == "scroll":
        ok = area >= MIN_SCROLL and columns >= 32 and rows >= 16
    else:
        ok = area >= MIN_TEXT and columns >= MIN_COLUMNS and rows >= 4
        if target in ("first", "second"):
            ok = ok and after[target].count(1) - before[target].count(1) >= MIN_TEXT
    require(ok or not settled, f"No convincing repaint for {name} in {target}.")
    return area if ok else None


def verify(folder: Path, events: list[dict]):
    """Use the ordered, already audited trial events and the original run folder."""
    try:
        return _verify(folder, events)
    except (
        AttributeError,
        IndexError,
        KeyError,
        OSError,
        OverflowError,
        TypeError,
        ValueError,
        zlib.error,
        struct.error,
    ) as exc:
        raise RuntimeError("Malformed or missing pixel evidence.") from exc


def _verify(folder, events):
    screen = boxes = rects = prior = baseline = None
    seen = {}
    changes = {}
    visible_ms = {}
    prompt_ms = []
    panel = []
    shown = None
    total = 0
    for event in events:
        if event["kind"] == "observation":
            msg = event["guest"]
            if msg["kind"] == "system":
                screen = msg["screen"]
            if msg["kind"] == "fixture" and boxes is None:
                rects = msg["state"]["rects"]
                boxes = regions(rects, screen)
            if msg["kind"] == "panel":
                panel = msg["panel"]
        if event["kind"] != "frame":
            continue
        match = re.fullmatch(r"[0-9]{5}-([a-z0-9_-]+)\.png", event["name"])
        require(match, "Invalid capture basename.")
        label = match[1]
        if label == "movie":
            continue
        plane = image(folder, event, screen)
        total += 1
        stamp = hashlib.sha256(plane).digest()
        if label == "microphone-off":
            require(
                baseline is not None
                and stamp not in seen.values()
                and desktop_changed(baseline, plane, screen),
                "No visible desktop transition while the microphone was off.",
            )
        if label in ("before", "desktop", "hands", "listening", "microphone-off"):
            seen[label] = stamp
        stage, _, case = label.partition("-")
        if stage in ("shown", "proposal"):
            require(baseline is not None, "Missing pre-review frame.")
            when = event["host_ms"] if prompt_visible(baseline, plane, screen, panel) else None
            if stage == "shown":
                require(shown is None, "Unpaired review frame.")
                shown = case, when
            else:
                require(shown is not None and shown[0] == case, "Mismatched review frames.")
                # The early image may precede composition. The final review
                # must itself show a prompt before the reply is played.
                require(when is not None, "No visible approval text in proposal.")
                prompt_ms.append(shown[1] if shown[1] is not None else when)
                shown = None
            current = {key: sample(plane, screen[0], box) for key, box in boxes.items()}
            unchanged_regions(label, prior, current, boxes)
        if label == "listening" or stage in ("effect", "repaint", "after"):
            if case in ("en_stop", "he_stop"):
                require(
                    stamp != seen["listening"] and stamp != seen["last"], "Desktop never returned after Stop."
                )
                seen["stop"] = stamp
                continue
            now = {key: sample(plane, screen[0], box) for key, box in boxes.items()}
            if stage != "listening":
                require(prior is not None, "No listening baseline.")
                settled = stage == "after"
                area = compare(case, prior, now, boxes, settled=settled)
                visible = area is not None
                if visible and settled:
                    changes[case] = area
                if case == TAB or case.startswith("retarget-"):
                    first, second = (
                        (rects["first"], rects["second"]) if case == TAB else (rects["second"], rects["first"])
                    )
                    transferred = (
                        outline_matches(baseline, screen, first, active=True)
                        and outline_matches(baseline, screen, second, active=False)
                        and outline_matches(plane, screen, first, active=False)
                        and outline_matches(plane, screen, second, active=True)
                    )
                    require(transferred or not settled, f"No visible focus transfer for {case}.")
                    visible = case == TAB and transferred
                elif negative(case) or TARGETS.get(case) in ("scroll", "first", "second"):
                    for key in ("first", "second"):
                        active = outline_matches(baseline, screen, rects[key], active=True)
                        require(
                            outline_matches(plane, screen, rects[key], active=active),
                            f"Focus changed for {case}.",
                        )
                if visible:
                    visible_ms.setdefault(case, event["host_ms"])
            if stage in ("listening", "after"):
                prior, baseline = now, plane
                seen["last"] = stamp
    require(shown is None, "Missing proposal frame.")
    require(
        "stop" in seen
        and "microphone-off" in seen
        and len({seen[k] for k in ("before", "desktop", "listening", "stop")}) == 4,
        "Missing or identical desktop milestones.",
    )
    return dict(
        frames=total,
        changed_pixels=changes,
        visible_ms=visible_ms,
        prompt_ms=prompt_ms,
        green_threshold=INK,
        min_text=MIN_TEXT,
        min_scroll=MIN_SCROLL,
        min_columns=MIN_COLUMNS,
        caret_columns=CARET_COLUMNS,
    )
