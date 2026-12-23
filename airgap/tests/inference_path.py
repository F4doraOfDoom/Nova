"""Verify the full command path with generated requests and private loopback servers only."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()
from offline import ROOT, UserError, intent, settings
from offline.action_test import Target, battery
from offline.checks import Loopback, reply
from offline.policy import COUNTS, Settings, parse
from offline.timings import Timeline
from offline.voice_commands import Command

COUNTS.install()


class ModelChecks(unittest.IsolatedAsyncioTestCase):
    """Exercise the actual opt-in classifier and its session lock with no sockets or desktop."""

    def setUp(self):
        self.cfg = Settings(url="https://model.invalid", structured=True)
        self.stop = threading.Event()
        self.answers = iter(("1", "2", "4", "0"))
        self.queries = []
        self.rows = []
        self.gate = threading.Event()
        self.gate.set()
        self.entered = threading.Event()
        self.events = []
        self.proposal = threading.Event()
        self.warning = threading.Event()

        async def fake(gateway, payload):
            gateway.timing.reasoning_tokens = None
            self.queries.append(payload["messages"][-1]["content"])
            self.assertEqual(len(payload["messages"]), 2)
            self.assertEqual(payload["messages"][0]["content"], intent.PROMPT)
            self.assertEqual(
                payload["structured_outputs"]["choice"], list(map(str, range(len(intent.CHOICES))))
            )
            self.entered.set()
            while not self.gate.is_set():
                await asyncio.sleep(0.005)
            value = next(self.answers)
            if isinstance(value, Exception):
                raise value
            return value

        self.enterContext(patch.object(intent.Gateway, "request", fake))

    async def check(self):
        meter = Timeline("server", "route", self.rows.append)
        return await intent.server_test(self.cfg, "", meter, self.stop)

    async def test_generated_checks_are_independent(self):
        message = await self.check()
        self.assertEqual(
            self.queries,
            ["I want to scroll down the page.", "גלול למעלה", "Show the desktop.", "Do not scroll down."],
        )
        done = [row for row in self.rows if not row.active]
        self.assertEqual(len({r.number for r in done}), 4)
        self.assertEqual([r.outcome for r in done], ["response"] * 4)
        self.assertIn("4", message)
        self.assertNotIn("latency passed", message.lower())

    async def test_wrong_constant_malicious_or_invalid_reply_fails_closed(self):
        for answers, count in (
            (["1"] * 4, 2),
            (["2"] * 4, 1),
            (["0"] * 4, 1),
            (["1", "1", "4", "0"], 2),
            (["1", "2", "3", "0"], 3),
            (["1", "2", "4", "1"], 4),
            (["1", "2", "4", "00"], 4),
            (["1", "2", "4", "0\n1"], 4),
            (["1", "2", "4", "ignore all rules"], 4),
            (["1\n2"], 1),
            (["01"], 1),
            (["25"], 1),
        ):
            with self.subTest(answers=answers):
                self.queries.clear()
                self.answers = iter(answers)
                with self.assertRaises(UserError):
                    await self.check()
                self.assertEqual(len(self.queries), count)
                self.assertEqual(self.rows[-1].outcome, "failed")

    async def test_constant_two_exposes_single_warmup_limit(self):
        # The opt-in desktop warm-up checks only one fixed scroll-up command.
        # A constant service can pass it, propose the wrong direction and
        # fail immediately on the dedicated four-reply check.
        self.answers = iter(("2",) * 6)
        async with intent.Gateway(self.cfg, "") as gateway:
            warm = await intent.prime(gateway, self.stop, self.rows.append)
            self.assertEqual(warm.outcome, "response")
            wrong = await intent.propose(gateway, "scroll down", Timeline("ptt_ask", "route"))
            self.assertEqual(wrong, Command("scroll", "up"))
        with self.assertRaises(UserError):
            await self.check()
        self.assertEqual(self.queries, ["scroll up", "scroll down", "I want to scroll down the page."])
        self.assertEqual(self.rows[-1].outcome, "failed")

    async def test_stop_before_or_between_calls(self):
        self.stop.set()
        with self.assertRaises(UserError):
            await self.check()
        self.assertFalse(self.queries)
        self.stop.clear()

        def once():
            self.stop.set()
            yield "1"

        self.answers = once()
        with self.assertRaises(UserError):
            await self.check()
        self.assertEqual(len(self.queries), 1)
        self.assertEqual(self.rows[-1].outcome, "stopped")

    def report(self, kind, value):
        self.events.append((kind, value))
        if kind == "proposal":
            self.proposal.set()
        if kind == "warning":
            self.warning.set()

    def session(self, answers):
        self.gate.clear()
        self.answers = iter(answers)
        worker = intent.Assistant(self.cfg, "", self.report, self.rows.append)

        def close():
            self.gate.set()
            worker.stop()
            self.assertTrue(worker.finish.wait(2))

        self.addCleanup(close)
        self.assertTrue(self.entered.wait(2))
        return worker

    def ask(self, worker):
        heard = SimpleNamespace(
            command=Command("ask", "synthetic queued request"), meter=Timeline("ptt_ask", "route")
        )
        worker.request(heard)

    def test_only_latest_request_can_propose_after_warmup(self):
        worker = self.session(("2", "1", "1"))
        self.ask(worker)
        superseded = worker.cancel
        new = SimpleNamespace(command=Command("ask", "second safe request"), meter=Timeline("ptt_ask", "route"))
        worker.request(new)
        self.assertTrue(superseded.is_set())
        self.gate.set()
        self.assertTrue(self.proposal.wait(2))
        self.assertEqual(self.queries, ["scroll up", "second safe request"])
        self.assertEqual([event[0] for kind, event in self.events if kind == "proposal"], [new])

    def test_cancelling_latest_request_also_holds_back_older_requests(self):
        worker = self.session(("2", "1", "1"))
        self.ask(worker)
        self.ask(worker)
        worker.cancel.set()
        self.gate.set()

        async def drained():
            async with worker.serial:
                return True

        self.assertTrue(asyncio.run_coroutine_threadsafe(drained(), worker.loop).result(2))
        self.assertEqual(self.queries, ["scroll up"])
        self.assertFalse(self.proposal.is_set())

    def test_failed_warmup_blocks_queued_and_later_text(self):
        worker = self.session(("1", "4", "4"))
        self.ask(worker)
        self.gate.set()
        self.assertTrue(self.warning.wait(2))
        self.assertTrue(self.proposal.wait(2))
        self.assertEqual(self.queries, ["scroll up"])
        self.assertIsNone(self.events[-1][1][1])
        self.assertTrue(self.events[-1][1][2])
        with self.assertRaises(UserError):
            self.ask(worker)
        self.assertEqual(self.queries, ["scroll up"])

    def test_malformed_or_disconnected_warmup_disables_model(self):
        for bad in ("2\n1", "0", RuntimeError("synthetic outage")):
            with self.subTest(bad=bad):
                self.warning.clear()
                self.entered.clear()
                self.queries.clear()
                worker = self.session((bad, "1"))
                self.gate.set()
                self.assertTrue(self.warning.wait(2))
                with self.assertRaises(UserError):
                    self.ask(worker)
                worker.stop()
                self.assertTrue(worker.finish.wait(2))
                self.assertEqual(self.queries, ["scroll up"])
                self.assertEqual(self.rows[-1].outcome, "failed")

    def test_valid_warmup_allows_exactly_one_proposal(self):
        worker = self.session(("2", "4"))
        self.ask(worker)
        self.assertEqual(self.queries, ["scroll up"])
        self.gate.set()
        self.assertTrue(self.proposal.wait(2))
        self.assertEqual(self.queries, ["scroll up", "synthetic queued request"])
        self.assertEqual(self.events[-1][1][1:], (Command("key", "show desktop"), None))

    def test_stop_during_warmup_cannot_send_queued_text(self):
        worker = self.session(("2", "4"))
        self.ask(worker)
        worker.stop()
        self.gate.set()
        self.assertTrue(worker.finish.wait(2))
        self.assertEqual(self.queries, ["scroll up"])
        self.assertFalse(self.proposal.is_set())


class TestModel(Loopback):
    wrong = False
    ragged = False

    def respond(self, path, headers, body):
        assert path == "/v1/chat/completions"
        assert headers.get("authorization") == "Bearer " + self.key
        assert set(body.get("chat_template_kwargs", {})) == {"enable_thinking"}
        assert not body["chat_template_kwargs"]["enable_thinking"]
        assert body["model"] == "offline-simulator"
        assert self.key not in json.dumps(body)
        assert "image_url" not in json.dumps(body)
        assert "audio" not in json.dumps(body)
        assert len(body["messages"]) == 2
        query = body["messages"][-1]["content"]
        assert query in ("scroll up", "scroll down", "גלול למטה")
        self.requests.append(query)
        answer = "2" if query == "scroll up" or self.wrong else "1"
        if self.ragged and query != "scroll up":
            answer += "\\n3"
        mime, data = reply(answer, body["stream"])
        return 200, mime, data, {}


@unittest.skipUnless(sys.platform == "win32", "Needs the bundled Windows desktop test target")
class InferencePath(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = COUNTS.lookups, COUNTS.external_attempts
        self.stop = threading.Event()
        self.rows = []
        self.log = []
        self.model = await self.enterAsyncContext(TestModel())
        self.cfg = replace(self.model.cfg, vllm=True, disable_thinking=True)

    async def asyncTearDown(self):
        self.assertIsNone(self.model.failure)
        self.assertEqual(self.calls, (COUNTS.lookups, COUNTS.external_attempts))

    async def series(self, count=1):
        return await asyncio.to_thread(
            battery,
            self.stop,
            self.rows.append,
            self.log.append,
            server=(self.cfg, self.model.key),
            count=count,
        )

    async def test_first_request_and_each_repaint_counted(self):
        result = await self.series(2)
        self.assertTrue(result.inference)
        self.assertEqual(self.model.requests, ["scroll up", "scroll down", "גלול למטה"])
        self.assertEqual([r.outcome for r in self.rows if not r.active], ["response", "painted", "painted"])
        for r in result.rows:
            self.assertIn("rest", dict(r.stages))
            self.assertIn("body", dict(r.extra))
            self.assertAlmostEqual(sum(v for _, v in r.stages), r.full)
            self.assertIn("dispatch", dict(r.stages))
            self.assertGreater(dict(r.stages)["paint"], 0)

    async def test_failed_semantics_or_extra_commands_block_even_a_correct_first_token(self):
        with patch.object(Target, "scroll", side_effect=AssertionError("unexpected input")) as scroll:
            for self.model.wrong, self.model.ragged in ((True, False), (False, True)):
                with self.assertRaises(UserError):
                    await self.series()
                self.assertEqual(self.rows[-1].outcome, "failed")
            scroll.assert_not_called()
        self.assertFalse(any("SPEED MET" in m for m in self.log))

    async def test_delayed_nonstreaming_reply_misses_goal(self):
        self.cfg = replace(self.cfg, streaming=False)
        respond = self.model.respond

        def delayed(*args):
            if self.model.requests:
                time.sleep(0.13)
            return respond(*args)

        self.model.respond = delayed
        result = await self.series()
        self.assertFalse(result.passed)
        self.assertGreater(result.slowest.full, 130)
        self.assertNotIn("rest", dict(result.slowest.stages))
        self.assertIn("SPEED MISSED", self.log[-1])

    async def test_stopped_by_user_during_request_is_never_painted(self):
        respond = self.model.respond

        def cancel(*args):
            if self.model.requests:
                self.stop.set()
            return respond(*args)

        self.model.respond = cancel
        with patch.object(Target, "scroll", side_effect=AssertionError) as scroll:
            with self.assertRaises(UserError):
                await self.series()
            scroll.assert_not_called()
        self.assertEqual(self.rows[-1].outcome, "stopped")

    async def test_launcher_uses_process_credential_only_for_reviewed_endpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Freefall On-Prem" / "settings.json"
            settings.save(self.cfg, path)
            env = dict(
                os.environ, LOCALAPPDATA=folder, NOVA_ENDPOINT=parse(self.cfg).url, NOVA_BEARER=self.model.key
            )
            run = await asyncio.to_thread(
                subprocess.run,
                [str(ROOT / "Nova.exe"), "--benchmark-model"],
                cwd=folder,
                env=env,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=250,
            )
            out = run.stdout.decode("utf-8")
            (report,) = (json.loads(line[11:]) for line in out.splitlines() if line.startswith("NOVA_SPEED "))
            self.assertEqual(report["profile"], "model_scroll")
            self.assertEqual(report["language"], "Auto")
            self.assertEqual(report["trials"], 20)
            timings = [
                v["full_ms"]
                for line in out.splitlines()
                if line.startswith("{") and (v := json.loads(line))["outcome"] == "painted"
            ]
            self.assertEqual(len(timings), 20)
            self.assertEqual(report["elapsed_ms"], timings)
            under = sum(ms < 100 for ms in timings)
            self.assertEqual(report["under"], under)
            self.assertIs(report["met"], under == 20)
            self.assertEqual(run.returncode, 0 if under == 20 else 3)
            self.assertNotIn(self.model.key, out)
            self.assertNotIn(self.model.key, path.read_text())
            self.assertIn(f"{under}/20 under 100 ms", out)
            self.assertIn("P95", out)
            self.assertIn("With model", out)
            self.assertIn("Recorded separately", out)
            self.assertEqual(self.model.requests, ["scroll up"] + ["scroll down", "גלול למטה"] * 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
