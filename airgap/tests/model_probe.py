"""Test the optional model check with a local simulator and no system actions."""

import base64
import io
import json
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

from offline.checks import Loopback, reply
from offline.policy import POLICY

probe = runpy.run_path(str(BASE / "diagnostics/check_model.py"))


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
            n = int(re.search(r'#(\d+) button "Apricot"', raw)[1])
            line = f"press #{n}" if self.behavior != "miss" else f"press #{n % 6 + 1}"
        if self.behavior == "extra":
            line += "\npress #2"
        if self.behavior == "denied":
            line = 'open "Another app"'
        mime, data = reply(line + '\ndone "Proposed"', body["stream"])
        return 200, mime, data, {}


class ModelProbe(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.counts = (POLICY.lookups, POLICY.external_attempts, POLICY.denied)

    def tearDown(self):
        self.assertEqual(self.counts, (POLICY.lookups, POLICY.external_attempts, POLICY.denied))

    async def test_streaming_and_images(self):
        async with Simulator() as server:
            self.assertTrue(await probe["evaluate"](server.cfg, server.key, 3))
            self.assertEqual(len(server.requests), 6)
            self.assertTrue(all(r["stream"] for r in server.requests))

    async def test_json_controls_only(self):
        async with Simulator() as server:
            cfg = replace(server.cfg, images=False, streaming=False)
            self.assertTrue(await probe["evaluate"](cfg, server.key, 2))
            self.assertEqual(len(server.requests), 2)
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
