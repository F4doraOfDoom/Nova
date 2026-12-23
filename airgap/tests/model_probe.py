"""Test the optional model check with a local simulator and no system actions."""

import asyncio
import base64
import io
import json
import random
import re
import runpy
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import start

BASE = Path(__file__).resolve().parents[1]
start.prepare()

from freefall.providers.base import ProviderError
from PIL import Image

from offline import UserError
from offline.checks import Loopback, reply
from offline.policy import COUNTS, Settings

COUNTS.install()

probe = runpy.run_path(str(BASE / "diagnostics/check_model.py"))


# Independent bilingual cues from the wire. Do not consult intent.CHOICES or
# the diagnostic's expected actions when answering a request.
CUES = (
    ("down a little", "קצת למטה"),
    ("up a little", "קצת למעלה"),
    ("another window", "חלון אחר"),
    ("the desktop", "שולחן העבודה"),
    ("Start menu", "תפריט התחל"),
    ("File Explorer", "סייר הקבצים"),
    ("next tab", "ללשונית הבאה"),
    ("previous tab", "ללשונית הקודמת"),
    ("Page Down", "עמוד למטה"),
    ("Page Up", "עמוד למעלה"),
    ("Maximize", "לגודל מלא"),
    ("Minimize", "מזער"),
    ("Press Tab.", "על טאב."),
    ("Shift", "שיפט"),
    ("Press Escape", "על אסקייפ"),
    ("up arrow", "חץ למעלה"),
    ("down arrow", "חץ למטה"),
    ("left arrow", "חץ שמאלה"),
    ("right arrow", "חץ ימינה"),
    ("Home key", "מקש ההתחלה"),
    ("End key", "מקש הסוף"),
    ("back in the browser", "אחורה בדפדפן"),
    ("forward in the browser", "קדימה בדפדפן"),
    ("Open Find", "פתח חיפוש"),
)


def response_id(text):
    if (
        text.startswith(("Do not", "אל ", "Move it", "תזיז", "What is", "מה "))
        or "and then" in text
        or "ואז" in text
    ):
        return 0
    hits = [i for i, pair in enumerate(CUES, 1) if any(cue in text for cue in pair)]
    assert len(hits) == 1
    return hits[0]


def context(body):
    content = body["messages"][-1]["content"]
    return content[-1]["text"] if isinstance(content, list) else content


class Simulator(Loopback):
    behavior = "correct"

    def respond(self, path, headers, body):
        assert path == "/v1/chat/completions"
        assert headers["authorization"] == "Bearer " + self.key
        assert body["model"] == "offline-simulator"
        assert self.key not in json.dumps(body)
        assert not {"tools", "tool_choice", "web_search"}.intersection(body)
        self.requests.append(body)
        raw = body["messages"][-1]["content"]
        assert len(body["messages"]) == 2
        assert "audio" not in body and "input_audio" not in json.dumps(body)
        prompt = context(body)
        if not prompt.startswith("Task: "):
            assert isinstance(raw, str) and "image_url" not in json.dumps(body)
            assert "return 0" in body["messages"][0]["content"]
            code = response_id(raw)
            if self.behavior == "constant":
                code = 1
            elif self.behavior == "scrolling" and code > 2:
                code = 0
            elif self.behavior == "unsafe" and code == 0:
                code = 1
            answer = str(code)
            if self.behavior == "two-lines":
                answer += "\n0"
            mime, data = reply(answer, body["stream"])
            return 200, mime, data, {}
        if isinstance(raw, list):
            url = raw[0]["image_url"]["url"]
            assert url.startswith("data:image/jpeg;base64,")
            im = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
            # Locate the blue target in the actual JPEG independent of the test generator.
            red = im.convert("RGB").getchannel("R")
            bounds = red.point(lambda r: 255 if r < 100 else 0).getbbox()
            x = round(500 * (bounds[0] + bounds[2]) / im.width)
            y = round(500 * (bounds[1] + bounds[3]) / im.height)
            line = f"click {x} {y}" if self.behavior != "miss" else "click 0 0"
        else:
            assert "image_url" not in json.dumps(body)
            name = "משמש" if "משמש" in raw.splitlines()[0] else "Apricot"
            n = int(re.search(rf'#(\d+) button "{name}"', raw)[1])
            line = f"press #{n}" if self.behavior != "miss" else f"press #{n % 6 + 1}"
        if self.behavior == "extra":
            line += "\npress #2"
        if self.behavior == "denied":
            line = 'open "Another app"'
        finished = 'done "Proposed"'
        if self.behavior in ("later", "repeat", "incomplete"):
            if "Turn 2 of 2" in prompt:
                assert f"Confirmed commands: {line} (ok, simulated)" in prompt
                if self.behavior == "later":
                    line = finished
                elif self.behavior == "incomplete":
                    line = 'say "Still working"'
        elif self.behavior == "done-only":
            line = finished
        elif self.behavior == "empty":
            line += '\ndone ""'
        else:
            line += "\n" + finished
        mime, data = reply(line, body["stream"])
        return 200, mime, data, {}


class Aim:
    """Answer directly from the JPEG and randomized controls without opening a socket."""

    observed = False

    def __init__(self, dx, dy):
        self.dx, self.dy = dx, dy

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def stream(self, messages, *, images):
        if images:
            with Image.open(io.BytesIO(images[0].jpeg)) as im:
                red = im.convert("RGB").getchannel("R")
                left, top, right, bottom = red.point(lambda r: 255 if r < 100 else 0).getbbox()
                assert (right - left, bottom - top) == (80, 80)
                # Aim inside the selected pixel to avoid rounding down to its neighbor.
                x = round(((left + right) // 2 + self.dx + 0.5) * 1000 / im.width)
                y = round(((top + bottom) // 2 + self.dy + 0.5) * 1000 / im.height)
                yield f'click {x} {y}\ndone "Targeted"'
        else:
            raw = messages[-1].content
            name = "משמש" if "משמש" in raw.splitlines()[0] else "Apricot"
            n = re.search(rf'#(\d+) button "{name}"', raw)[1]
            yield f'press #{n}\ndone "Targeted"'


class ModelProbe(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(probe["example"].__globals__, {"RNG": random.Random(147)}))
        self.counts = (COUNTS.lookups, COUNTS.external_attempts)

    def tearDown(self):
        self.assertEqual(self.counts, (COUNTS.lookups, COUNTS.external_attempts))

    async def test_image_aim_boundaries(self):
        for hebrew in (False, True):
            for distance, expected in ((8, True), (9, False), (38, False), (64, False)):
                for d in (-distance, distance):
                    for dx, dy in ((d, 0), (0, d), (d, d), (d, -d)):
                        with self.subTest(hebrew=hebrew, dx=dx, dy=dy):
                            self.assertEqual(await probe["example"](Aim(dx, dy), True, hebrew), expected)

    async def test_image_aim_systematic_offset(self):
        for dx, dy in ((0, 0), (38, 0), (-38, 0), (0, 38), (0, -38)):
            fake = Aim(dx, dy)
            logs = []
            with (
                self.subTest(dx=dx, dy=dy),
                patch.dict(probe["evaluate"].__globals__, {"Gateway": lambda *_, client=fake: client}),
            ):
                passed = await probe["evaluate"](Settings(images=True), "", 3, logs.append)
                expected = dx == dy == 0
                self.assertEqual(passed, expected)
                for language in ("English", "Hebrew"):
                    self.assertIn(f"Numbered controls   {language}   3/3 correct", logs)
                    self.assertIn(f"Image targeting   {language}   {3 if expected else 0}/3 correct", logs)

    async def test_streaming_and_images(self):
        async with Simulator() as server:
            self.assertTrue(await probe["evaluate"](server.cfg, server.key, 3))
            self.assertEqual(len(server.requests), 12)
            self.assertEqual(sum("לחץ" in context(r) for r in server.requests), 6)
            self.assertTrue(all(r["stream"] for r in server.requests))

    async def test_json_controls_only(self):
        async with Simulator() as server:
            cfg = replace(server.cfg, images=False, streaming=False)
            self.assertTrue(await probe["evaluate"](cfg, server.key, 2))
            self.assertEqual(len(server.requests), 4)
            self.assertNotIn("image_url", json.dumps(server.requests))
            self.assertTrue(all(not r["stream"] for r in server.requests))

    async def test_misses_and_unexpected_actions(self):
        async with Simulator() as server:
            for behavior in ("miss", "extra"):
                server.behavior = behavior
                self.assertFalse(await probe["evaluate"](server.cfg, server.key, 1))
            server.behavior = "denied"
            with self.assertRaises(ProviderError):
                await probe["evaluate"](server.cfg, server.key, 1)

    async def test_separate_completion_reuses_generated_context(self):
        async with Simulator() as server:
            server.behavior = "later"
            self.assertTrue(await probe["evaluate"](server.cfg, server.key, 1))
            self.assertEqual(len(server.requests), 8)
            for first, second in zip(server.requests[::2], server.requests[1::2], strict=True):
                self.assertIn("Turn 1 of 2", context(first))
                self.assertIn("Turn 2 of 2", context(second))
                self.assertEqual(
                    context(first).split("Confirmed commands:")[0],
                    context(second).split("Confirmed commands:")[0],
                )
                if isinstance(first["messages"][1]["content"], list):
                    self.assertEqual(first["messages"][1]["content"][0], second["messages"][1]["content"][0])

    async def test_missing_completion_and_repetition(self):
        async with Simulator() as server:
            for behavior, expected in (("repeat", 8), ("incomplete", 8), ("empty", 4), ("done-only", 4)):
                server.behavior = behavior
                server.requests.clear()
                self.assertFalse(await probe["evaluate"](server.cfg, server.key, 1))
                self.assertEqual(len(server.requests), expected)

    async def test_all_intents_and_refusals(self):
        async with Simulator() as server:
            cfg = replace(server.cfg, structured=True)
            self.assertTrue(await probe["classify"](cfg, server.key))
            self.assertEqual(len(server.requests), 56)
            texts = {context(r) for r in server.requests}
            self.assertEqual(len(texts), 56)
            for hebrew in (False, True):
                codes = sorted(response_id(t) for t in texts if bool(re.search("[א-ת]", t)) == hebrew)
                self.assertEqual(codes, [0] * 4 + list(range(1, 25)))
            for request in server.requests:
                self.assertEqual(request["structured_outputs"], {"choice": [str(n) for n in range(25)]})

    async def test_partial_classifiers_fail(self):
        async with Simulator() as server:
            for behavior in ("constant", "scrolling", "unsafe"):
                server.behavior = behavior
                server.requests.clear()
                self.assertFalse(
                    await probe["classify"](replace(server.cfg, streaming=False), server.key, lambda _: None)
                )
                self.assertEqual(len(server.requests), 56)

    async def test_two_line_classification_is_invalid(self):
        async with Simulator() as server:
            server.behavior = "two-lines"
            with self.assertRaises(UserError):
                await probe["classify"](server.cfg, server.key)
            self.assertEqual(len(server.requests), 1)

    async def test_profile_exit_codes_and_budgets(self):
        async with Simulator() as server:
            for options, behavior, code, count in (
                (["--intents-only"], "constant", 1, 56),
                (["--controls-only", "--rounds", "1", "--with-intents"], "correct", 0, 58),
                (["--controls-only", "--rounds", "1", "--with-intents"], "miss", 1, 58),
            ):
                server.requests.clear()
                server.behavior = behavior
                with (
                    patch.object(sys, "argv", ["check_model.py", *options]),
                    patch("offline.settings.load", return_value=server.cfg),
                    patch.object(sys.stdin, "isatty", return_value=True),
                    patch("builtins.input", return_value="TEST"),
                    patch("getpass.getpass", return_value=server.key),
                    patch("sys.stdout", new_callable=io.StringIO) as output,
                ):
                    self.assertEqual(await asyncio.to_thread(probe["main"]), code)
                self.assertIn("56 fixed text", output.getvalue())
                self.assertNotIn(server.key, output.getvalue())
                self.assertEqual(len(server.requests), count)
                self.assertNotIn("image_url", json.dumps(server.requests))

    async def test_cancellation_makes_no_request(self):
        async with Simulator() as server:
            with (
                patch.object(sys, "argv", ["check_model.py"]),
                patch("offline.settings.load", return_value=server.cfg),
                patch.object(sys.stdin, "isatty", return_value=True),
                patch("builtins.input", return_value="cancel"),
                patch("getpass.getpass", side_effect=AssertionError),
            ):
                self.assertEqual(probe["main"](), 2)
            self.assertFalse(server.requests)


if __name__ == "__main__":
    unittest.main(verbosity=2)
