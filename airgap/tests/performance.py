"""Offline timing, command and inference tests, with test-only local transport endpoints."""

import asyncio
import json
import threading
import unittest
from dataclasses import replace
from unittest.mock import patch

import start

start.prepare()
import httpx

from offline import UserError
from offline.action_test import Speed, battery
from offline.checks import Loopback, OfflineReport, reply
from offline.gateway import Gateway
from offline.intent import CHOICES, propose, server_test
from offline.listener import choose
from offline.policy import COUNTS, Settings
from offline.timings import BUDGET_MS, GOAL_MS, PROFILES, STAGES, Timeline, amount, fits, statistics_for
from offline.voice_commands import CHORDS, Box, Command, parse

COUNTS.install()


class Allocation(unittest.TestCase):
    def test_all_budgets_have_headroom(self):
        for title, stages in PROFILES.values():
            self.assertEqual(sum(stages.values()), 95, title)
            self.assertEqual(set(stages) - STAGES.keys(), set())
            self.assertTrue(all(t > 0 for t in stages.values()))
        self.assertEqual(GOAL_MS - BUDGET_MS, 5)

    def test_exact_goal_is_red(self):
        self.assertFalse(fits(100, 100, total=True))
        self.assertTrue(fits(99.99, 100, total=True))
        self.assertTrue(fits(20, 20))
        self.assertFalse(fits(20.01, 20))
        self.assertEqual(amount(99.99, 100, total=True), "<100 ms")
        self.assertEqual(amount(100.01, 100, total=True), ">100 ms")
        self.assertEqual(amount(None), "—")

    def test_active_clock_and_repeated_stages(self):
        records = []
        m = Timeline("app", "start", records.append, at=0)
        m.enter("dns", 0.1)
        m.enter("check", 0.2)
        m.enter("dns", 0.3)
        latest = records[-1].now(0.5)
        self.assertAlmostEqual(latest.total, 500)
        self.assertAlmostEqual(dict(latest.stages)["dns"], 300)
        m.finish("client", 0.55)
        m.finish("failed", 0.75)
        r = records[-1]
        self.assertAlmostEqual(r.total, 550)
        self.assertEqual(r.outcome, "client")
        self.assertAlmostEqual(sum(v for _, v in r.stages), r.total)
        self.assertIsNone(dict((k, n) for k, _, n in r.rows())["rest"])

    def test_approval_is_counted_in_full_latency(self):
        m = Timeline("hands_prompt", "speech", at=1)
        m.finish("proposal", 1.23)
        f = Timeline("hands", "speech", at=2.43)
        f.connect(m.result())
        f.finish("overlay", 2.67)
        r = f.result()
        self.assertAlmostEqual(r.total, 240)
        self.assertAlmostEqual(r.previous, 230)
        self.assertAlmostEqual(r.wait, 1200)
        self.assertAlmostEqual(r.full, 1670)
        self.assertIn("0/1 under", statistics_for([m.result(), r], r))

    def test_group_like_runs_and_include_failures(self):
        rows = []
        for end in [0.2, 0.5, 0.3, 0.8]:
            m = Timeline("hands", "end", at=0)
            m.finish("overlay", end)
            rows.append(m.result())
        m = Timeline("hands", "end", at=0)
        m.finish("failed", 0.1)
        rows.append(m.result())
        m = Timeline("server", "route", at=0)
        m.finish("response", 0.2)
        rows.append(m.result())
        text = statistics_for(rows, rows[0])
        for part in ("0/5 attempts under", "Median 400.0", "1 failed"):
            self.assertIn(part, text)


class Battery(unittest.TestCase):
    def row(self, milliseconds):
        m = Timeline("scroll_test", "end", at=10, language="Auto")
        for code in ("queue", "speech", "route", "check", "dispatch", "paint"):
            m.enter(code, 10.04)
        m.finish("painted", 10 + milliseconds / 1000)
        return m.result()

    def test_target_and_percentiles_are_distinct_from_integrity(self):
        rows = tuple(self.row(n) for n in [60] * 18 + [84, 100])
        speed = Speed(rows)
        self.assertFalse(speed.passed)
        self.assertEqual(speed.slowest, rows[-1])
        self.assertIn("19/20 under 100 ms", speed.summary)
        self.assertIn("P95 84.0 ms", speed.summary)
        self.assertIn("Slowest 100.0 ms", speed.summary)
        log = []
        speed.print_report(log.append)
        self.assertIn("SPEED MISSED", log[-1])
        self.assertTrue(any("Paint feedback" in x for x in log))
        self.assertIn("Speed target missed", str(OfflineReport(30, speed)))
        quick = Speed(rows[:-1] + (self.row(99.999),))
        self.assertTrue(quick.passed)
        self.assertIn("20/20 under 100 ms", quick.summary)

    def test_no_speed_verdict_for_missing_duplicate_or_incomplete_measurements(self):
        r = self.row(135)
        for rows in [
            (),
            (r, r),
            (replace(r, stages=r.stages[:-1]),),
            (replace(r, outcome="sent"),),
            (replace(r, profile="live_test"),),
            (replace(r, active="paint"),),
            (replace(r, at=r.at + 1),),
            (replace(r, language="HE", sample="EN"),),
            (replace(r, language="XX"),),
        ]:
            with self.assertRaises(UserError):
                Speed(rows)

    def test_hebrew_only_and_bilingual_results(self):
        hebrew = replace(self.row(149), language="HE", sample="HE")
        self.assertFalse(Speed((hebrew,)).passed)
        mixed = Speed((replace(self.row(41), sample="EN"), replace(hebrew, language="Auto")))
        self.assertEqual(mixed.by_language, {"EN": [41.0], "HE": [149.0]})
        self.assertFalse(mixed.passed)
        messages = []
        mixed.print_report(messages.append)
        self.assertTrue(any(m.startswith("HE") and "0/1 under" in m for m in messages))

    def test_hebrew_only_rotates_both_samples(self):
        with patch("offline.action_test.Target") as target, patch("offline.action_test.replay") as replay:
            replay.side_effect = [Timeline("scroll_test", "end") for _ in range(2)]
            target.return_value.__enter__.return_value.scroll.side_effect = [
                replace(self.row(77), language="HE", sample="HE"),
                replace(self.row(89), language="HE", sample="HE"),
            ]
            speed = battery(
                threading.Event(), lambda _: None, lambda _: None, count=2, engine="direct", language="he"
            )
            self.assertEqual(speed.by_language, {"HE": [77.0, 89.0]})
            self.assertEqual(
                [c.kwargs["source"].stem for c in replay.call_args_list], ["scroll-he", "scroll-he-2"]
            )
            self.assertTrue(all(c.kwargs["language"] == "he" for c in replay.call_args_list))

    def test_cancel_fails_before_opening_a_window(self):
        stop = threading.Event()
        stop.set()
        with patch("offline.action_test.Target") as pad, self.assertRaises(UserError):
            battery(stop, lambda _: None, lambda _: None)
        pad.assert_not_called()

    def test_interrupted_replay_closes_target_and_never_reports_speed(self):
        stop = threading.Event()
        log = []
        with patch("offline.action_test.Target") as pad, patch("offline.action_test.replay") as replay:
            replay.side_effect = UserError("Stopped")
            with self.assertRaises(UserError):
                battery(stop, lambda _: None, log.append, engine="direct")
            pad.return_value.__exit__.assert_called_once()
            self.assertNotIn("SPEED", " ".join(log))


class Commands(unittest.TestCase):
    def test_bilingual_default(self):
        for en, he, expected in [
            ("grid", "רשת", Command("grid")),
            ("show grid", "הצג רשת", Command("grid")),
            ("open file explorer", "סייר הקבצים", Command("key", "file explorer")),
            ("click five", "לחץ חמש", Command("click", "5")),
            ("zoom four one", "הגדל ארבע אחת", Command("zoom", "41")),
            ("right click here", "לחיצה ימנית כאן", Command("right")),
            ("double click here", "לחיצה כפולה כאן", Command("double")),
            ("move to three", "עבור שלוש", Command("move", "3")),
            ("confirm six", "אשר שש", Command("confirm", "6")),
            ("switch windows", "החלף חלון", Command("key", "switch windows")),
            ("show desktop", "שולחן עבודה", Command("key", "show desktop")),
            ("show windows", "הצג חלונות", Command("windows")),
            ("window two", "חלון שתיים", Command("window", "2")),
            ("screen one", "מסך אחת", Command("screen", "1")),
            ("scroll down", "גלול למטה", Command("scroll", "down")),
            ("scroll up", "גלול למעלה", Command("scroll", "up")),
            ("press enter", "הקש אנטר", Command("key", "enter")),
            ("press tab", "הקש טאב", Command("key", "tab")),
            ("help", "עזרה", Command("help")),
            ("cancel", "בטל", Command("cancel")),
            ("stop", "עצור", Command("stop")),
        ]:
            for lead, line in (("Nova, ", en), ("נובה, ", he)):
                self.assertEqual(parse(lead + line, True), expected, line)
                self.assertEqual(parse(line), expected, line)
                if expected.kind not in ("stop", "cancel"):
                    self.assertIsNone(parse(line, True))
        self.assertEqual(parse("נובה, כתוב שלום עולם", True), Command("type", "שלום עולם"))
        self.assertEqual(parse("Nova dictate Two words", True), Command("type", "Two words"))
        self.assertEqual(parse("נובה שאל איך לגלול למטה", True).kind, "ask")

    def test_wake_selection(self):
        for line in ["Computer, show grid", "מחשב, רשת"]:
            self.assertIsNone(parse(line, True))
            self.assertEqual(parse(line, True, "computer"), Command("grid"))
        self.assertIsNone(parse("Nova click five", True, "computer"))
        self.assertEqual(parse("Hey Nova, grid", True), Command("grid"))

    def test_mismatched_or_malformed_commands(self):
        for text in [
            "Go five",
            "I think Nova, click one",
            "Novak scroll up",
            "Nova go to",
            "Nova go for",
            "Nova click",
            "Nova double click",
            "נובה לחץ",
            "Nova go 0",
            "Nova go five",
            "Nova go six",
            "נובה מאשרת רביעי",
            "Nova go 10",
            "Nova click five then six",
            "Nova click 0",
            "Nova click 12345",
            "Nova confirm three then click",
            "Nova press ctrl alt delete",
            "Nova type okay\npress enter",
            "Nova type " + "a" * 161,
            "Nova shell open",
            "Nova press z",
            "Nova confirm",
            "Nova click 13 then go 5",
            "נובה אשר אפס",
        ]:
            self.assertIsNone(parse(text, True), text)
        self.assertIsNone(choose(["Nova click five", "נובה לחץ שש"], True)[0])
        self.assertEqual(choose(["Nova press tab", "עצור"], True)[0], Command("stop"))

    def test_grid_all_points_and_monitors(self):
        for b in [Box(0, 0, 1920, 1080), Box(-1703, -911, 1703, 911), Box(0, 0, 3840, 2160)]:
            cells = [b.part(n) for n in "123456789"]
            self.assertEqual(sum(r.width * r.height for r in cells), b.width * b.height)
            for r in cells:
                x, y = r.center()
                self.assertTrue(b.x <= x < b.x + b.width and b.y <= y < b.y + b.height)
            self.assertEqual(b.part("51"), b.part("5").part("1"))
        with self.assertRaises(ValueError):
            Box(0, 0, 50, 30).part("9999999")


# Independent expected responses. Avoid a mock that accepts every query or
# reproduces the classifier's own choice lookup.
REPLIES = {
    "I want to scroll down the page.": "1",
    "גלול למעלה": "2",
    "Show the desktop.": "4",
    "Do not scroll down.": "0",
}


class Tiny(Loopback):
    answer = "1"

    def respond(self, path, headers, body):
        self.requests.append((path, headers, body))
        answer = self.answer if self.answer is not None else REPLIES[body["messages"][-1]["content"]]
        mime, data = reply(answer, body["stream"])
        return 200, mime, data, {}


class Inference(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.counts = COUNTS.lookups, COUNTS.external_attempts

    async def asyncTearDown(self):
        self.assertEqual(self.counts, (COUNTS.lookups, COUNTS.external_attempts))

    async def test_template_and_exact_path(self):
        async with Tiny() as s:
            s.answer = None
            cfg = replace(
                s.cfg, url=s.cfg.url + "/classify/custom/", vllm=True, exact_path=True, disable_thinking=True
            )
            meter = Timeline("server", "route")
            await server_test(cfg, s.key, meter, threading.Event())
            self.assertEqual(meter.outcome, "response")
            self.assertTrue({"dns", "link", "first", "rest", "check"} <= meter.stages.keys(), meter.stages)
            self.assertEqual([data["messages"][-1]["content"] for _, _, data in s.requests], list(REPLIES))
            for path, headers, data in s.requests:
                self.assertEqual(path, "/v1/classify/custom/")
                self.assertEqual(headers["authorization"], "Bearer " + s.key)
                self.assertEqual(data["chat_template_kwargs"], {"enable_thinking": False})
                self.assertNotIn("thinking", data)
                self.assertEqual(data["max_tokens"], 8192)
                for token in ("image_url", "audio_url", "input_audio", "tools", s.key):
                    self.assertNotIn(token, json.dumps(data))
            self.assertTrue(all(name in CHORDS for name in CHOICES[3:]))
            self.assertGreaterEqual(meter.extra["body"], meter.extra["ttft"])

    async def test_structured_voice_is_one_known_choice(self):
        async with Tiny() as s, Gateway(replace(s.cfg, structured=True), s.key) as g:
            await propose(g, "sample", Timeline("hands_ask", "route"))
            self.assertEqual(
                s.requests[-1][-1]["structured_outputs"], {"choice": [str(i) for i in range(len(CHOICES))]}
            )

    async def test_client_port_is_ephemeral(self):
        import socket

        from offline.session import Task, run

        with socket.socket() as busy:
            try:
                busy.bind(("127.0.0.1", 8765))
            except OSError as e:
                if getattr(e, "winerror", None) != 10048:
                    raise
            report = await run(Settings(), "", Task("scroll down", "notepad.exe", simulated=True))
            self.assertTrue(report.verified and report.finished)
            self.assertEqual(report.calls, 0)

    async def test_any_ip_through_mock_transport(self):
        # Exercise outbound request construction, with a transport that cannot open sockets.
        service = "http://203.0.113.10:8765"
        queries = []

        def handler(request):
            self.assertEqual(str(request.url), service + "/v1/chat/completions")
            self.assertEqual(request.headers["Host"], "203.0.113.10:8765")
            query = json.loads(request.content)["messages"][-1]["content"]
            queries.append(query)
            return httpx.Response(
                200,
                headers={"Content-Type": "application/json"},
                stream=httpx.ByteStream(reply(REPLIES[query], False)[1]),
            )

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        with patch("offline.gateway.httpx.AsyncClient", return_value=client):
            m = Timeline("server", "route")
            await server_test(Settings(url=service, allow_http=True, images=False), "", m, threading.Event())
        self.assertEqual(queries, list(REPLIES))
        self.assertTrue(client.is_closed)
        self.assertNotIn("ttft", m.extra)
        self.assertNotIn("rest", m.stages)

    async def test_only_one_whitelisted_proposal(self):
        async with Tiny() as s, Gateway(s.cfg, s.key) as g:
            first = None
            for text in ("0", "1 2", "1\n2", "99", "confirm 3", "go 3", "click five", 'type "X"'):
                s.answer = text
                with self.assertRaises(UserError):
                    await propose(g, "sample", Timeline("hands_ask", "route"))
                first = first or g._client
                self.assertIs(g._client, first)
            s.answer = "3"
            self.assertEqual(
                await propose(g, "sample", Timeline("ptt_ask", "route")), Command("key", "switch windows")
            )
        self.assertTrue(first.is_closed)

    async def test_real_chunk_timing(self):
        # Split JSON and the final sentinel across writes. Never treat an early role/reasoning as text.
        async def respond(reader, writer):
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"
                b'data: {"choices":[{"delta":{"reasoning_content":"ignore"}}]}\n\n'
                b'data: {"choices":[{"delta":{"cont'
            )
            await writer.drain()
            await asyncio.sleep(0.045)
            writer.write(b'ent":"1"}}]}\n\n')
            await writer.drain()
            await asyncio.sleep(0.09)
            writer.write(b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\ndata: [DO')
            await writer.drain()
            await asyncio.sleep(0.01)
            writer.write(b"NE]\n\n")
            await writer.drain()
            await reader.read(16000)
            writer.close()

        async with await asyncio.start_server(respond, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            meter = Timeline("server", "route")
            # One split response isolates first-text and completion time.
            async with Gateway(Settings(url=f"http://127.0.0.1:{port}"), "") as gateway:
                command = await propose(gateway, "scroll down", meter)
                self.assertEqual(command, Command("scroll", "down"))
                meter.finish("response")
            self.assertGreater(meter.stages["first"], 25)
            self.assertGreater(meter.stages["rest"], 55)
            self.assertGreater(meter.extra["ttft"], meter.extra["headers"])
            self.assertAlmostEqual(sum(meter.stages.values()), meter.result().total)


if __name__ == "__main__":
    unittest.main(verbosity=2)
