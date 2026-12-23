"""Check display evidence after audit has verified the trace, frame hashes and fixture geometry.

Use settled named captures, never a sampled movie frame as a substitute for an
action. Compare the fixture's bright text against its dark background, outside
the voice bar, button hover paint and edit borders. This detects missing
repaints and stale captures. It cannot read text or establish the scroll
direction without the independent guest telemetry.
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


def compare(name, before, after, boxes):
    target = TARGETS.get(name)
    if target is None:
        if name == "en_no_wake":
            for key, (x, _, right, _) in boxes.items():
                _, columns, _ = difference(before[key], after[key], right - x)
                tolerance = CARET_COLUMNS if key in ("first", "second") else 0
                require(columns <= tolerance, f"Unexpected visible change in {key} without a wake word.")
        return
    x, _, right, _ = boxes[target]
    area, columns, rows = difference(before[target], after[target], right - x)
    if target == "scroll":
        ok = area >= MIN_SCROLL and columns >= 32 and rows >= 16
    else:
        ok = area >= MIN_TEXT and columns >= MIN_COLUMNS and rows >= 4
        if target in ("first", "second"):
            ok = ok and after[target].count(1) - before[target].count(1) >= MIN_TEXT
    require(ok, f"No convincing repaint for {name} in {target}.")
    return area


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
    screen = boxes = prior = None
    seen = {}
    changes = {}
    total = 0
    for event in events:
        if event["kind"] == "observation":
            msg = event["guest"]
            if msg["kind"] == "system":
                screen = msg["screen"]
            if msg["kind"] == "fixture" and boxes is None:
                boxes = regions(msg["state"]["rects"], screen)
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
        if label in ("before", "desktop", "listening", "microphone-off"):
            seen[label] = stamp
        if label == "listening" or label.startswith("after-"):
            case = label.removeprefix("after-")
            if case in ("en_stop", "he_stop"):
                require(
                    stamp != seen["listening"] and stamp != seen["last"], "Desktop never returned after Stop."
                )
                seen["stop"] = stamp
                continue
            now = {key: sample(plane, screen[0], box) for key, box in boxes.items()}
            if label != "listening":
                require(prior is not None, "No listening baseline.")
                area = compare(case, prior, now, boxes)
                if area is not None:
                    changes[case] = area
            prior = now
            seen["last"] = stamp
    require(
        "stop" in seen
        and "microphone-off" in seen
        and len({seen[k] for k in ("before", "desktop", "listening", "stop")}) == 4,
        "Missing or identical desktop milestones.",
    )
    return dict(
        frames=total,
        changed_pixels=changes,
        green_threshold=INK,
        min_text=MIN_TEXT,
        min_scroll=MIN_SCROLL,
        min_columns=MIN_COLUMNS,
        caret_columns=CARET_COLUMNS,
    )
