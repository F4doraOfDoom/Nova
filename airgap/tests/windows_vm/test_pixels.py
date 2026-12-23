"""Synthetic RGB screenshots and PNG filter checks, with no access to a real display."""

import hashlib
import struct
import tempfile
import unittest
import zlib
from functools import lru_cache
from pathlib import Path

import pixels
from test_evidence import practice


def chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def encode(width, height, data, channels=3):
    head = struct.pack(">IIBBBBB", width, height, 8, 2 if channels == 3 else 6, 0, 0, 0)
    compressed = zlib.compress(data, 1)
    split = len(compressed) // 2
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", head)
        + chunk(b"IDAT", compressed[:split])
        + chunk(b"IDAT", compressed[split:])
        + chunk(b"IEND", b"")
    )


def paint(label, state, screen=None):
    """Small deterministic test marks in the expected fixture regions, never real evidence."""
    state = state or practice()
    stage = label if label in ("before", "desktop", "hands") else "practice"
    if label in ("microphone-off", "after-en_stop", "after-he_stop"):
        stage = "stop"
    keys = ("first", "second", "scroll", "save", "new_chat")
    values = tuple((k, tuple(state["rects"][k]), state[k]) for k in keys)
    return render(*(screen or (1280, 800)), stage, values)


@lru_cache(maxsize=32)
def render(width, height, stage, values):
    stride = 3 * width + 1
    data = bytearray((b"\0" + b"\x09\x11\x23" * width) * height)

    def mark(x, y, w, h):
        for line in range(y, y + h):
            offset = line * stride + 1 + 3 * x
            data[offset : offset + 3 * w] = b"\xf3\xf8\xff" * w

    x = ("before", "desktop", "hands", "practice", "stop").index(stage) * 50
    mark(x, 5, 35, 20)
    if stage == "practice":
        for key, (x, y, right, bottom), value in values:
            if key == "scroll":
                for i in range(8):
                    mark(x + 12, y + 8 + i * 24 + (value % 5) * 4, 120, 6)
            elif key in ("save", "new_chat"):
                mark((x + right) // 2 + value * 20, bottom + (bottom - y) // 3, 12, 10)
            elif value:
                for i in range(len(value)):
                    mark(x + 10 + i * 8, y + 6, 4, 14)
    return encode(width, height, data)


def capture(folder, i, label, data):
    name = f"{i:05d}-{label}.png"
    (folder / name).write_bytes(data)
    return dict(kind="frame", name=name, sha256=hashlib.sha256(data).hexdigest())


class Pixels(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.events = []
        self.state = practice()
        self.index = 0
        self.frame("before")
        self.events.append(dict(kind="observation", guest=dict(kind="system", screen=[1280, 800])))
        self.events.append(dict(kind="observation", guest=dict(kind="fixture", state=self.state)))
        self.frame("desktop")
        self.frame("hands")
        self.frame("listening")

    def frame(self, name, data=None, **fields):
        self.index += 1
        self.state = dict(self.state, **fields)
        event = capture(self.folder, self.index, name, data if data is not None else paint(name, self.state))
        self.events.append(event)
        return event

    def finish(self):
        self.frame("microphone-off")
        self.frame("after-en_stop")

    def test_settled_targets_and_transient_movies(self):
        self.frame("movie", scroll=1)
        self.frame("after-en_scroll_down", scroll=3)
        self.frame("after-en_no_wake")
        self.frame("after-he_scroll_up", scroll=0)
        self.frame("proposal-en_type_hello")
        self.frame("after-approve-en_type_hello", first="hello")
        self.frame("after-approve-mixed_tab")
        self.frame("after-approve-he_type_hello", second="שלום")
        self.frame("after-approve-he_click_save", save=1)
        self.frame("after-approve-en_click_new_chat", new_chat=1)
        self.finish()
        result = pixels.verify(self.folder, self.events)
        self.assertEqual(result["frames"], self.index - 1)
        self.assertEqual(len(result["changed_pixels"]), 6)

    def test_changed_wrong_region(self):
        for case, fields in (
            ("en_scroll_down", dict(first="hello")),
            ("approve-en_type_hello", dict(second="שלום")),
            ("approve-he_type_hello", dict(first="hello")),
            ("approve-he_click_save", dict(new_chat=1)),
            ("approve-en_click_new_chat", dict(save=1)),
            ("en_no_wake", dict(scroll=3)),
        ):
            with self.subTest(case=case):
                before = len(self.events)
                self.state = practice()
                self.frame("after-" + case, **fields)
                self.finish()
                with self.assertRaises(RuntimeError):
                    pixels.verify(self.folder, self.events)
                del self.events[before:]

    def test_movie_does_not_rescue_stale_capture(self):
        self.frame("movie", scroll=3)
        self.frame("after-en_scroll_down", scroll=0)
        self.finish()
        with self.assertRaises(RuntimeError):
            pixels.verify(self.folder, self.events)

    def test_black_reused_and_invalid_captures(self):
        self.frame("after-en_scroll_down", scroll=3)
        self.finish()
        for data in (
            encode(1280, 800, bytes((1 + 1280 * 3) * 800)),
            paint("before", self.state),
            b"not a PNG",
            paint("desktop", self.state)[:-1],
        ):
            self.events[3] = capture(self.folder, 2, "desktop", data)
            with self.subTest(size=len(data)), self.assertRaises(RuntimeError):
                pixels.verify(self.folder, self.events)

    def test_caret_may_blink_but_cannot_substitute_for_text(self):
        key = "first"
        width = 80
        quiet = bytes(width * 30)
        blink = (bytes(5) + b"\1" * 2 + bytes(width - 7)) * 30
        boxes = {key: (0, 0, width, 30)}
        pixels.compare("en_no_wake", {key: quiet}, {key: blink}, boxes)
        with self.assertRaises(RuntimeError):
            pixels.compare("approve-en_type_hello", {key: quiet}, {key: blink}, boxes)
        with self.assertRaises(RuntimeError):
            pixels.compare("approve-en_type_hello", {key: b"\1" * len(quiet)}, {key: quiet}, boxes)

    def test_counter_scale_and_scrollbar_exclusion(self):
        for width, height in ((1024, 720), (1280, 800), (1920, 1080), (2560, 1600)):
            scale = min(width / 1120, (height - 145) / 616)
            state = practice()
            top = 145 + (height - 145 - round(592 * scale)) // 2
            for name, x in (("save", 28), ("new_chat", 287)):
                state["rects"][name] = [
                    round(x * scale),
                    top + round(446 * scale),
                    round((x + 235) * scale),
                    top + round(504 * scale),
                ]
            state["rects"]["scroll"] = [550, 255, 950, 555]
            boxes = pixels.regions(state["rects"], [width, height])
            self.assertLess(boxes["scroll"][2], 950 - 20)
            for name in ("save", "new_chat"):
                a, b, c, d = boxes[name]
                self.assertGreater(b, state["rects"][name][3])
                self.assertTrue(b < top + round(531 * scale) < d and a < c)

    def test_png_filters_and_alpha(self):
        # Encode using PNG's reference predictor on the original rows. Samples
        # wrap in both directions and the final two identical rows exercise
        # the zero-residual Up and Paeth paths.
        width = 43
        for channels in (3, 4):
            decoded = bytearray()
            encoded = bytearray()
            prior = bytes(width * channels)
            for n, mode in enumerate((4, 0, 1, 2, 3, 4, 2, 4)):
                row = bytes((119 * i + n * i * i + 41 * n) % 256 for i in range(len(prior))) if n < 6 else prior
                if channels == 4:
                    row = bytes(255 if i % 4 == 3 else v for i, v in enumerate(row))
                decoded.extend(row[1::channels])
                encoded.append(mode)
                for i, value in enumerate(row):
                    a = row[i - channels] if i >= channels else 0
                    b = prior[i]
                    c = prior[i - channels] if i >= channels else 0
                    estimate = a + b - c
                    paeth = min((a, b, c), key=lambda v, guess=estimate: abs(guess - v))
                    predictor = (0, a, b, (a + b) // 2, paeth)[mode]
                    encoded.append((value - predictor) % 256)
                prior = row
            image = encode(width, 8, encoded, channels)
            event = capture(self.folder, 77, "filter", image)
            self.assertEqual(pixels.image(self.folder, event, [width, 8]), decoded)
        transparent = encode(2, 1, b"\0\x00\xff\x00\0\x00\x00\x00\0", 4)
        event = capture(self.folder, 78, "empty", transparent)
        with self.assertRaises(RuntimeError):
            pixels.image(self.folder, event, [2, 1])

    def test_recheck_hash_and_safe_filename(self):
        self.finish()
        event = self.events[3]
        event["sha256"] = "0" * 64
        with self.assertRaises(RuntimeError):
            pixels.verify(self.folder, self.events)
        event["name"] = "../00002-desktop.png"
        with self.assertRaisesRegex(RuntimeError, "basename"):
            pixels.verify(self.folder, self.events)


if __name__ == "__main__":
    unittest.main()
