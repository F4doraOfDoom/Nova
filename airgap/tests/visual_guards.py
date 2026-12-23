"""Exercise real pixel guards and script ordering with controlled detector/decoder faults."""

import json
import sys
import unittest
from unittest.mock import Mock

import start

start.prepare()

from PIL import Image, ImageDraw

from offline import UserError, sight

FIRST = sight.Region(40, 33, 140, 57)
SECOND = sight.Region(40, 123, 140, 147)


def surface(duplicate=False):
    frame = Image.new("RGB", (240, 190), "#f0f0f0")
    draw = ImageDraw.Draw(frame)
    draw.rectangle((12, 14, 167, 75), fill="#19253d")
    # Two words with a single space, as high-contrast strokes. The lower
    # copy deliberately has no button border or contrasting background.
    for x in (46, 54, 62, 99, 107, 115, 123, 131):
        draw.rectangle((x, 37, x + 3, 53), fill="white")
        if duplicate:
            draw.rectangle((x, 127, x + 3, 143), fill="black")
    return frame


class VisualGuards(unittest.TestCase):
    def setUp(self):
        self.net = sight.Reader.__new__(sight.Reader)
        self.net.detect_all = Mock(return_value=[FIRST])
        self.net.read = Mock(return_value=[("Delete", 0.99, FIRST)])

    def test_flat_competitor_counts_even_with_low_confidence(self):
        self.assertEqual(self.net.find(surface(), "Delete"), FIRST)
        self.net.detect_all.return_value = [FIRST, SECOND]
        for confidence in (0.45, 0.98):
            self.net.read.return_value = [("Delete", 0.99, FIRST), ("Delete", confidence, SECOND)]
            with self.assertRaises(UserError):
                self.net.find(surface(True), "Delete")
        self.net.read.return_value = [("Delete", 0.99, SECOND)]
        with self.assertRaises(UserError):
            self.net.find(surface(True), "Delete")

    def test_repeated_pixels_when_detector_omits_second_copy(self):
        frame = surface()
        clip = frame.crop((12, 14, 168, 76))
        for offset in ((12, 104), (70, 98)):
            duplicate = frame.copy()
            duplicate.paste(clip, offset)
            with self.assertRaises(UserError):
                self.net.find(duplicate, "Delete")
        self.assertEqual(self.net.find(frame, "Delete"), FIRST)

    def test_directions(self):
        samples = {
            "תיק עבודה 47": ["47", "עבודה", "תיק"],
            "גרסה Beta 28": ["beta", "28", "גרסה"],
            "קובץ 19 72": ["72", "19", "קובץ"],
            "רשימת PDF חדשה": ["חדשה", "pdf", "רשימת"],
            "Save תיק חדש": ["save", "חדש", "תיק"],
        }
        for text, expected in samples.items():
            self.assertEqual([word for _, word in sight.visual_words(text)], expected)

    def test_no_guessing_order_or_confidence(self):
        frame = surface()
        self.net.hebrew = object()
        self.net.letters_he = []
        self.net._read = Mock()
        self.net._read.side_effect = lambda im, parts, *args: [("תיק", 0.93, part) for part in parts]
        for digits, confidence, allowed in (
            ("47", 0.98, True),
            ("74", 0.99, False),
            ("47", 0.85, False),
            ("7", 1.0, False),
        ):
            self.net.read.side_effect = lambda im, parts, d=digits, c=confidence: [
                (d, c, part) for part in parts
            ]
            if allowed:
                self.assertEqual(self.net.find(frame, "תיק 47"), FIRST)
            else:
                with self.assertRaises(UserError):
                    self.net.find(frame, "תיק 47")
        self.net._read.side_effect = lambda im, parts, *args: [("תיק", 0.81, part) for part in parts]
        self.net.read.side_effect = lambda im, parts: [("47", 0.98, part) for part in parts]
        with self.assertRaises(UserError):
            self.net.find(frame, "תיק 47")

    def test_bound_work_and_decline_unsupported_scripts(self):
        self.net.hebrew = object()
        self.net.letters_he = []
        self.net._read = Mock()
        for query in ("תיק47", "תיק-A", "א ב ג ד ה ו 47"):
            with self.assertRaises(UserError):
                self.net.find(surface(), query)
        self.net.detect_all.return_value = [sight.Region(40, 33 + y, 140, 57 + y) for y in range(13)]
        with self.assertRaises(UserError):
            self.net.find(surface(), "תיק 47")
        self.net._read.assert_not_called()
        self.net.read.assert_not_called()


if __name__ == "__main__":
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(VisualGuards))
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            dict(
                suite="visual-guards",
                checks=result.testsRun,
                failures=len(result.failures) + len(result.errors),
            )
        )
    )
    sys.exit(int(not result.wasSuccessful()))
