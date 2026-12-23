"""Tests of the *staged* app, runnable with the portable interpreter and no test framework install."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from offline import UserError, settings
from offline.policy import COUNTS, Settings, SocketCounts, parse, resolve, tls

COUNTS.install()
from freefall.config import ConfigError
from freefall.providers import get_provider
from freefall.providers.base import ProviderError, StreamTiming
from freefall.types import Frame, Message
from PIL import Image

from offline.checks import Loopback, reply
from offline.gateway import Gateway, check_connection, parse_answer
from offline.session import MARKER, Task, client_env, config_for
from offline.voice import record, transcribe

TLS = None
if "--cert-dir" in sys.argv:
    i = sys.argv.index("--cert-dir")
    TLS = Path(sys.argv[i + 1]).resolve()
    del sys.argv[i : i + 2]


class NetworkPolicy(unittest.TestCase):
    def test_permitted_ranges(self):
        for host in (
            "10.0.0.1",
            "127.0.0.5",
            "172.16.0.4",
            "172.31.254.1",
            "192.168.50.2",
            "100.64.0.1",
            "100.127.255.254",
            "::1",
            "fd23:ab::8",
            "fc00::10",
            "::ffff:10.5.0.1",
        ):
            with self.subTest(host=host):
                label = f"[{host}]" if ":" in host else host
                self.assertEqual(parse(Settings(url=f"https://{label}/v1")).host, host)

    def test_nonprivate_literals(self):
        for host in (
            "192.0.2.1",
            "172.15.255.1",
            "172.32.0.1",
            "169.254.169.254",
            "198.18.0.1",
            "0.0.0.0",
            "203.0.113.22",
            "224.0.0.1",
            "100.128.0.1",
            "::",
            "fe80::1",
            "2001:db8::1",
            "ff02::1",
            "::ffff:192.0.2.2",
            "64:ff9b::c000:201",
            "255.255.255.255",
        ):
            with self.subTest(host=host):
                label = f"[{host}]" if ":" in host else host
                self.assertEqual(parse(Settings(url=f"https://{label}/v1")).host, host)

    def test_exact_path(self):
        for suffix in ("/", "/custom:route/", "/token%20path", "/preview/v1/chat/completions/"):
            url = "https://203.0.113.8:9443" + suffix
            self.assertEqual(parse(Settings(url=url, exact_path=True)).url, url)

    def test_normalization(self):
        for src, expected in (
            ("https://10.0.0.4/", "https://10.0.0.4/v1/chat/completions"),
            ("https://Inference.Lan:9443/ai/v1", "https://inference.lan:9443/ai/v1/chat/completions"),
            ("http://localhost:8011/v1/chat/completions/", "http://localhost:8011/v1/chat/completions"),
            ("http://[::1]/v1", "http://[::1]/v1/chat/completions"),
            ("https://[fd00::5]:8843/v1", "https://[fd00::5]:8843/v1/chat/completions"),
        ):
            self.assertEqual(parse(Settings(url=src)).url, expected)

    def test_invalid_destinations(self):
        urls = (
            "",
            "file:///C:/Windows",
            "ftp://10.0.0.2",
            "https://user:key@localhost",
            "https://[bad",
            "https://localhost/#hello",
            "https://localhost?token=123",
            "https://localhost/%4X",
            "https://localhost/../api",
            "https://localhost:65536",
            "https://localhost:0",
            "https://localhost:",
            "https://localhost\\host",
            "http://10.0.0.1/v1",
            "http://intranet.internal",
            "https://host a",
            "https://malformed..name",
            "https://10.0.0.1/\nX-Key: injected",
            "https://[fd00::3%2]",
        )
        for url in urls:
            with self.subTest(url=url), self.assertRaises(UserError):
                parse(Settings(url=url))

    def test_http_requires_explicit_opt_in(self):
        ep = parse(Settings(url="http://10.0.0.1", allow_http=True))
        self.assertEqual(ep.port, 80)
        self.assertEqual(parse(Settings(url="http://203.0.113.1", allow_http=True)).port, 80)

    def test_no_bad_types_or_unc(self):
        for cfg in (
            Settings(images="yes"),
            Settings(model=""),
            Settings(model="x\r\ny"),
            Settings(language="invalid"),
            Settings(ca_file="relative.pem"),
            Settings(ca_file=r"\\server\ca.crt"),
        ):
            with self.assertRaises(UserError):
                cfg.checked()

    def test_diagnostics_are_passive(self):
        counts = SocketCounts()
        with socket.socket() as sock:
            counts.audit("socket.connect", (sock, ("127.0.0.1", 5432)))
            counts.audit("socket.connect", (sock, ("192.0.2.1", 5432)))
            counts.audit("socket.sendto", (sock, ("10.0.0.1", 53)))
            counts.audit("socket.getaddrinfo", ("internal.test", 443))
        self.assertEqual((counts.lookups, counts.external_attempts), (1, 2))

    def test_diagnostics_do_not_block(self):
        counts = SocketCounts()
        counts.install()
        # A synthetic event only, no DNS packet or connection.
        sys.audit("socket.getaddrinfo", "example.invalid", 80, 0, 0, 0)
        self.assertEqual(counts.lookups, 1)

    def test_reverse_resolver_diagnostics(self):
        counts = SocketCounts()
        counts.audit("socket.getaddrinfo", (b"127.0.0.1", 80))
        counts.audit("socket.getaddrinfo", ("::1", 80))
        self.assertEqual(counts.lookups, 0)
        counts.audit("socket.gethostbyaddr", ("192.0.2.1",))
        counts.audit("socket.getnameinfo", (("2001:db8::1", 80, 0, 0),))
        counts.audit("socket.getaddrinfo", (b"nova-probe.invalid", 80))
        self.assertEqual(counts.lookups, 3)

    def test_proactor_diagnostics(self):
        class Proactor:
            def connect(self, conn, address):
                return conn, address

            def sendto(self, conn, buf, flags=0, addr=None):
                raise PermissionError((conn, buf, flags, addr))

        first, second = SocketCounts(), SocketCounts()
        first._observe_proactor(Proactor)
        first._observe_proactor(Proactor)
        second._observe_proactor(Proactor)
        loop = Proactor()
        with socket.socket() as tcp, socket.socket(type=socket.SOCK_DGRAM) as udp:
            target = ("192.0.2.1", 42424)
            loop.connect(tcp, ("::ffff:127.0.0.1", 80))
            self.assertEqual(loop.connect(tcp, address=target), (tcp, target))
            self.assertEqual(loop.connect(udp, target), (udp, target))
            with self.assertRaises(PermissionError) as error:
                loop.sendto(udp, b"0", 1, addr=target)
            self.assertEqual(error.exception.args[0], (udp, b"0", 1, target))
        self.assertEqual((first.external_attempts, second.external_attempts), (3, 3))

    def test_unreadable_ca(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.pem"
            p.write_text("invalid certificate")
            with self.assertRaises(UserError):
                tls(Settings(ca_file=str(p)))

    def test_hosted_provider_unavailable(self):
        g = Gateway(Settings())
        cfg = config_for(g)
        self.assertIs(get_provider(cfg.provider, cfg), g)
        self.assertEqual((cfg.decider, cfg.stt, cfg.live_provider, cfg.grounder), ("local", "off", "", ""))
        self.assertFalse(cfg.log_sessions or cfg.app_notes or cfg.drive_allowed)
        self.assertTrue(cfg.confirmations)
        for spec in (
            "openai:example",
            "gemini:example",
            "openrouter:example",
            "chatgpt:example",
            "openai-compatible:other",
            "fake:any",
        ):
            with self.assertRaises(ConfigError):
                get_provider(spec, cfg)

    def test_native_env_is_minimal(self):
        with patch.dict(
            os.environ,
            {
                "HTTPS_PROXY": "https://proxy.invalid",
                "OPENAI_API_KEY": "never-share",
                "FREEFALL_OWNER_TOKEN": "stale",
                "FREEFALL_PROVIDER": "hosted",
                "ALL_PROXY": "bad",
            },
        ):
            url = "ws://127.0.0.1:39190/v1/session"
            child = client_env("new", url, Settings())
            self.assertEqual(child["FREEFALL_OWNER_TOKEN"], "new")
            self.assertFalse(set(child) & {"HTTPS_PROXY", "ALL_PROXY", "OPENAI_API_KEY", "FREEFALL_PROVIDER"})
            self.assertNotIn("never-share", child.values())
            self.assertEqual(child["FREEFALL_DIRECT_INPUT_ONLY"], "1")
            self.assertNotIn(
                "FREEFALL_DIRECT_INPUT_ONLY", client_env("new", url, Settings(url="https://10.0.0.3"))
            )

    def test_saved_settings_exclude_key_task_and_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "settings.json"
            cfg = Settings(url="https://10.5.0.1/v1", language="he", model="Model-Name")
            Gateway(cfg, "ephemeral")
            settings.save(cfg, path)
            self.assertNotIn("ephemeral", path.read_text())
            self.assertEqual(
                set(json.loads(path.read_text())),
                {
                    "url",
                    "model",
                    "language",
                    "images",
                    "streaming",
                    "ca_file",
                    "allow_http",
                    "disable_thinking",
                    "max_tokens",
                    "structured",
                    "effort_none",
                    "vllm",
                    "exact_path",
                    "wake",
                    "replies",
                    "speaker",
                },
            )
            self.assertEqual(settings.load(path), cfg)
            settings.reset(path)
            self.assertFalse(path.exists())
            self.assertEqual(settings.load(path), Settings())

    def test_utf8_bom_upgrade_and_preservation(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            p.write_text(
                json.dumps(
                    dict(url="https://llm.local/v1", model="served/Flash", language="he", disable_thinking=True)
                ),
                encoding="utf-8-sig",
            )
            cfg = settings.load(p)
            self.assertEqual(cfg.model, "served/Flash")
            self.assertEqual(cfg.language, "he")
            self.assertEqual(cfg.thinking_mode, "deepseek")
            self.assertEqual(cfg.max_tokens, 8192)
            p.write_bytes(b"bad")
            with self.assertRaisesRegex(UserError, "unchanged"):
                settings.load(p)
            self.assertEqual(p.read_bytes(), b"bad")

    def test_strict_process_credential_destination_and_redaction(self):
        cfg = Settings(url="https://llm.test/v1")
        ep = parse(cfg).url
        self.assertEqual(settings.bearer(cfg, (ep, "test-key")), "test-key")
        for pair in [(ep + "/other", "test-key"), ("", "test-key"), (ep, ""), (ep, "test-key bad")]:
            with self.assertRaises(UserError) as err:
                settings.bearer(cfg, pair)
            self.assertNotIn("test-key", str(err.exception))
        self.assertEqual(settings.bearer(cfg, ("", "")), "")

    def test_token_limits_and_ambiguous_options(self):
        for x in (0, True, 1, 255, 32769, 8192.0):
            with self.assertRaises(UserError):
                Settings(max_tokens=x).checked()
        with self.assertRaises(UserError):
            Settings(vllm=True, effort_none=True).checked()
        for x in (256, 512, 8192, 32000, 32768):
            p = Gateway(Settings(max_tokens=x))
            self.assertEqual(config_for(p).max_tokens, x)

    def test_bad_settings_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "preferences.json"
            for s in ('{"key":"foo"}', '{"url":"https://user@192.0.2.1"}', '{"images":1}', "[]", "{broken"):
                path.write_text(s)
                with self.assertRaises(UserError):
                    settings.load(path)

    def test_target_and_consent_required(self):
        for task in (
            Task("type hello", "Pad"),
            Task("scroll down", "", accepted=True),
            Task("type x", "App", "drive", accepted=True),
            Task("type x", "--yes", accepted=True),
            Task("type x", "App", "background", simulated=True),
            Task("type x", "WindowsTerminal.exe", accepted=True),
            Task("type x", "foo/bar", accepted=True),
            Task("type x", "ApplicationFrameHost", accepted=True),
            Task("open example.com", "App", accepted=True),
            Task("describe the app", "App", accepted=True),
            Task("type " + "x" * 3000, "App", accepted=True),
        ):
            with self.subTest(task=task), self.assertRaises(UserError):
                task.validate(Settings())

    def test_instant_commands_skip_connected_model(self):
        cfg = Settings(url="https://10.0.0.4/v1")
        for request in ('type "Hello world"', "scroll down", "press tab"):
            picked = Task(request, "notepad", accepted=True).route(cfg)
            self.assertFalse(picked.url or picked.images)
        self.assertIs(Task("Describe the result", "notepad", accepted=True).route(cfg), cfg)

    def test_private_command_line(self):
        task = Task('type "User private text"', "notepad.exe", "background", accepted=True)
        task.validate(Settings())
        argv = task.args("ws://127.0.0.1:5000/v1/session")
        self.assertEqual(argv[argv.index("--text") + 1], MARKER)
        self.assertNotIn("User private text", " ".join(argv))
        self.assertEqual(argv[argv.index("--private") + 1], "notepad.exe")

    def test_key_header_injection(self):
        for key in ("foo\r\nbar", "Bearer foo", "a b", "a" * 4097, "αβ"):
            with self.assertRaises(UserError):
                Gateway(Settings(), key)

    def test_silent_audio_is_refused(self):
        with self.assertRaisesRegex(UserError, "speech"):
            transcribe(b"\0" * 32000, 16000)
        with self.assertRaises(UserError):
            transcribe(b"\x01" * (27 * 32000), 16000)

    def test_voice_recording_flow(self):
        class Device:
            @staticmethod
            def query_devices(**kw):
                return {"default_samplerate": 16000, "max_input_channels": 1}

            class RawInputStream:
                def __init__(self, **kw):
                    self.chunk = kw["blocksize"]

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    pass

                def read(self, n):
                    finish.set()
                    return b"\x01\x01" * n, False

        finish = threading.Event()
        stop = threading.Event()
        with patch("offline.voice.transcribe", return_value="Review first") as stt:
            self.assertEqual(record(finish, stop, lambda s: None, "fr", device=Device), "Review first")
            self.assertEqual(stt.call_args.args[1:], (16000, "fr"))
            stop.set()
            self.assertEqual(record(finish, stop, lambda s: None, device=Device), "")
            self.assertEqual(stt.call_count, 1)


def answer(value):
    return parse_answer(value, StreamTiming())


class Replies(unittest.TestCase):
    def test_sse_and_json(self):
        for stream in (True, False):
            self.assertEqual(answer(reply('say "שלום עולם"', stream)[1]), 'say "שלום עולם"')

    def test_thinking_is_not_an_action(self):
        data = reply('<think>\nopen "nowhere"\nclick 90 30\n</think>\ndone "OK"', True)[1]
        self.assertEqual(answer(data), 'done "OK"')

    def test_bad_response_is_not_an_action(self):
        examples = (
            b"",
            b"{",
            b"502 Bad Gateway",
            b'{"error":"secret"}',
            b'{"choices":[]}',
            b'data: {"choices":[{"delta":{"content":"click 1 1"}}]}\n',
            b"data: [DONE]\n",
            b'{"choices":[{"message":{"content":"a","tool_calls":[{}]}}]}',
            b'{"choices":[{"delta":{"content":["abc"]}}]}',
            b'{"choices":[{"message":{"content":"a"},"finish_reason":"length"}]}',
            b'{"choices":[{"message":{"content":"a"},"finish_reason":"tool_calls"}]}',
            reply("<think>never closes", True)[1],
            reply("hey<think>no</think>", False)[1],
            reply("s" * 32001, True)[1],
            reply(" ", True)[1],
        )
        for data in examples:
            with self.subTest(data=data[:100]), self.assertRaises(ProviderError):
                answer(data)


def colors(content):
    im = Image.open(io.BytesIO(base64.b64decode(content[0]["image_url"]["url"].split(",")[1])))
    lookup = {
        "red": (253, 9, 13),
        "blue": (24, 60, 254),
        "green": (4, 184, 54),
        "yellow": (255, 224, 0),
        "purple": (148, 60, 220),
    }

    def nearest(point):
        pixel = im.getpixel(point)
        return min(
            lookup, key=lambda name: sum((a - b) ** 2 for a, b in zip(pixel, lookup[name], strict=False))
        )

    return " ".join(nearest((64 + 128 * i, 64)) for i in range(3))


class CompatibleServer(Loopback):
    """Actual loopback sockets, independent synthetic-image decode and optional TLS."""

    def __init__(self, scenario="", *, ssl_context=None):
        super().__init__()
        self.scenario = scenario
        self.auth = []
        self.ssl_context = ssl_context
        self.hosts = []

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0, ssl=self.ssl_context)
        self.port = self.server.sockets[0].getsockname()[1]
        scheme = "https" if self.ssl_context else "http"
        self.cfg = Settings(
            url=f"{scheme}://127.0.0.1:{self.port}/v1", model="case/Sensitive-1214", images=True
        )
        return self

    def respond(self, path, headers, body):
        self.requests.append((path, body))
        self.hosts.append(headers["host"])
        self.auth.append(headers.get("authorization"))
        if self.scenario == "redirect":
            return 307, "application/json", b"{}", {"Location": f"http://127.0.0.1:{self.port}/trap"}
        if self.scenario == "error":
            return 401, "application/json", ("Don't echo " + self.key).encode(), {}
        if self.scenario == "oversize":
            return 200, "application/json", b"x" * (2 * 1024 * 1024 + 1), {}
        if self.scenario == "cut":
            return 200, "text/event-stream", b'data: {"choices":[{"delta":{"content":"click 1 1"}}]}\n\n', {}
        if self.scenario == "no-stream" and body["stream"]:
            return 400, "application/json", b"{}", {}
        content = body["messages"][-1]["content"]
        if isinstance(content, list):
            if self.scenario == "no-images":
                return 422, "application/json", b"{}", {}
            if self.scenario == "image-auth-error":
                return 403, "application/json", b"{}", {}
            text = "gray gray gray" if self.scenario == "bad-vision" else colors(content)
        elif match := re.search(r"\bFF\d{5}\b", content):
            text = match.group() if self.scenario != "bad-text" else "Cannot"
        else:
            text = self.scenario or 'done "Local"'
        if "structured_outputs" in body:
            text = f'say "{text}"'
        mime, data = reply(text, body["stream"])
        return 200, mime, data, {}


def fake_dns(*ips):
    return [
        (socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443)) for ip in ips
    ]


class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_structured_match_on_real_probe_with_and_without_image(self):
        from offline.gateway import command_pattern

        async with CompatibleServer() as server:
            cfg = replace(server.cfg, max_tokens=16384, disable_thinking=True, vllm=True, structured=True)
            actual, _ = await check_connection(cfg, server.key)
            self.assertEqual(actual, cfg)
            self.assertEqual(len(server.requests), 2)
            for i, (_, data) in enumerate(server.requests):
                self.assertEqual(data["max_tokens"], 16384)
                self.assertEqual(data["chat_template_kwargs"], {"enable_thinking": False})
                self.assertEqual(data["structured_outputs"], {"regex": command_pattern(bool(i))})
                self.assertNotIn("thinking", data)
                self.assertNotIn("reasoning_effort", data)

    async def test_auth_differentiates_absent_and_rejected(self):
        async with CompatibleServer("error") as server:
            for key, reason in [("", "No bearer key was sent"), (server.key, "rejected the supplied")]:
                with self.assertRaisesRegex(UserError, reason) as caught:
                    await check_connection(server.cfg, key)
                self.assertNotIn(server.key, str(caught.exception))

    async def test_synthetic_color_and_text_checks(self):
        async with CompatibleServer() as server:
            actual, _ = await check_connection(server.cfg, server.key)
            self.assertEqual(actual, server.cfg)
            self.assertEqual(len(server.requests), 2)
            self.assertEqual(server.auth, ["Bearer " + server.key] * 2)
            for path, body in server.requests:
                self.assertEqual(path, "/v1/chat/completions")
                self.assertEqual(body["model"], "case/Sensitive-1214")
                self.assertNotIn("input_audio", json.dumps(body))
                self.assertNotIn("thinking", body)
                self.assertNotIn("tools", body)

    async def test_detect_text_only_and_no_stream(self):
        for case in ("no-images", "bad-vision", "no-stream"):
            async with CompatibleServer(case) as s:
                actual, _ = await check_connection(s.cfg)
                self.assertEqual(actual.images, case == "no-stream")
                self.assertEqual(actual.streaming, case != "no-stream")
                self.assertEqual(len(s.requests), 3 if case == "no-stream" else 2)

    async def test_explicit_text_mode_never_tests_image(self):
        async with CompatibleServer() as s:
            actual, _ = await check_connection(replace(s.cfg, images=False, disable_thinking=True))
            self.assertFalse(actual.images)
            self.assertEqual(len(s.requests), 1)
            body = s.requests[0][1]
            self.assertEqual(body["thinking"], {"type": "disabled"})
            self.assertNotIn("image_url", json.dumps(body))

    async def test_no_fallback_on_auth_or_wrong_format(self):
        for case in ("bad-text", "image-auth-error", "redirect", "error", "oversize", "cut"):
            with self.subTest(case=case):
                async with CompatibleServer(case) as s:
                    with self.assertRaises(UserError) as cm:
                        await check_connection(s.cfg, s.key)
                    self.assertNotIn(s.key, str(cm.exception))
                    self.assertEqual(len(s.requests), 2 if case == "image-auth-error" else 1)
                    self.assertTrue(all(path == "/v1/chat/completions" for path, _ in s.requests))
                    self.assertFalse(COUNTS.external_attempts)

    async def test_proxy_and_hosted_env_cannot_redirect(self):
        async with CompatibleServer() as s, CompatibleServer() as trap:
            env = {
                k: trap.cfg.url
                for k in (
                    "HTTPS_PROXY",
                    "HTTP_PROXY",
                    "ALL_PROXY",
                    "FREEFALL_OPENAI_COMPATIBLE_BASE_URL",
                    "OPENAI_BASE_URL",
                    "http_proxy",
                    "all_proxy",
                )
            }
            env.update(NO_PROXY="", no_proxy="", OPENAI_API_KEY="ignored")
            with patch.dict(os.environ, env):
                await check_connection(s.cfg)
            self.assertEqual(len(s.requests), 2)
            self.assertEqual(s.auth, [None, None])
            self.assertEqual(trap.requests, [])

    async def test_controls_only_filters_output(self):
        for text in (
            "click 40 50",
            'open "elsewhere"',
            'type "secret"',
            "press return",
            'say "a"\nclick 10 10',
        ):
            async with CompatibleServer(text) as s:
                g = Gateway(replace(s.cfg, images=False))
                with self.assertRaises(ProviderError):
                    async for _ in g.stream([Message("user", "test")]):
                        self.fail("unsupported control reached the parser")
        for text in ('type #1 "שלום"', "press #2", "focus #4", "wait 1000", 'say "OK"', 'done "yes"'):
            async with CompatibleServer(text) as s:
                g = Gateway(replace(s.cfg, images=False))
                lines = [
                    v
                    async for v in g.stream(
                        [Message("system", "old"), Message("user", "test")], images=[Frame(b"private", 1, 1, 0)]
                    )
                ]
                self.assertEqual(lines, [text + "\n"])
                self.assertNotIn("image_url", json.dumps(s.requests[0][1]))
                self.assertNotIn("old", s.requests[0][1]["messages"][0]["content"])

    async def test_no_endpoint_no_planner(self):
        with self.assertRaises(ProviderError):
            async for _ in Gateway(Settings()).stream([]):
                self.fail("planner ran without an endpoint")

    async def test_offline_dns_literals(self):
        with patch.object(asyncio.get_running_loop(), "getaddrinfo", side_effect=AssertionError("DNS")):
            for ip in ("127.0.0.1", "10.0.0.3", "localhost", "[fd00::4]"):
                self.assertTrue(await resolve(parse(Settings(url="https://" + ip))))

    async def test_mixed_dns_accepted_without_any_connection(self):
        ep = parse(Settings(url="https://lab.test"))
        for ips in [("203.0.113.3",), ("127.0.0.1", "203.0.113.8"), ("10.0.0.4", "fe80::1")]:
            with patch.object(asyncio.get_running_loop(), "getaddrinfo", return_value=fake_dns(*ips)):
                self.assertEqual(await resolve(ep), ips)
        with patch.object(asyncio.get_running_loop(), "getaddrinfo", return_value=[]):
            with self.assertRaises(UserError):
                await resolve(ep)

    async def test_pinned_private_name_retains_host(self):
        async with CompatibleServer() as s:
            cfg = replace(s.cfg, url=f"http://lab.test:{s.port}/team/ai/v1", allow_http=True, images=False)
            calls = []
            original = socket.getaddrinfo

            def lookup(name, *args, **kw):
                if name == "lab.test":
                    calls.append(name)
                    return fake_dns("127.0.0.1" if len(calls) == 1 else "203.0.113.1")
                return original(name, *args, **kw)

            with patch.object(socket, "getaddrinfo", side_effect=lookup):
                await check_connection(cfg)
            self.assertEqual(calls, ["lab.test"])
            self.assertEqual(s.hosts, [f"lab.test:{s.port}"])
            self.assertEqual(s.requests[0][0], "/team/ai/v1/chat/completions")

    async def test_cancellation_closes_transport(self):
        opened = asyncio.Event()

        async def block(r, w):
            opened.set()
            await r.read()
            w.close()

        async with await asyncio.start_server(block, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            task = asyncio.create_task(check_connection(Settings(url=f"http://127.0.0.1:{port}")))
            await asyncio.wait_for(opened.wait(), 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(COUNTS.external_attempts)

    async def test_unreachable_local_server(self):
        listener = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = listener.sockets[0].getsockname()[1]
        listener.close()
        await listener.wait_closed()
        with self.assertRaises(UserError):
            await check_connection(Settings(url=f"http://127.0.0.1:{port}"))
        self.assertFalse(COUNTS.external_attempts)

    @unittest.skipUnless(TLS, "pass --cert-dir with temporary certificates")
    async def test_reuse_actual_tls_socket_dns_and_client_context(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS / "chain.pem", TLS / "tls.key")
        connects = []
        calls = []

        async def handle(reader, writer):
            connects.append(writer.get_extra_info("peername"))
            try:
                while len(calls) < 3:
                    headers = await reader.readuntil(b"\r\n\r\n")
                    length = int(re.search(rb"(?i)content-length:\s*(\d+)", headers)[1])
                    body = json.loads(await reader.readexactly(length))
                    calls.append(body)
                    content, data = reply('done "ok"', body["stream"])
                    writer.write(
                        (
                            f"HTTP/1.1 200 OK\r\nContent-Type: {content}\r\nContent-Length: {len(data)}\r\nSet-Cookie: test=old\r\n\r\n"
                        ).encode("ascii")
                        + data
                    )
                    await writer.drain()
                    if b"cookie:" in headers.lower():
                        connects.append("unexpected cookie")
            except (asyncio.IncompleteReadError, ConnectionError):
                pass
            finally:
                writer.close()

        async with await asyncio.start_server(handle, "127.0.0.1", 0, ssl=context) as listener:
            port = listener.sockets[0].getsockname()[1]
            cfg = Settings(
                url=f"https://llm.airgap.test:{port}/v1",
                ca_file=str(TLS / "ca.pem"),
                disable_thinking=True,
                effort_none=True,
            )
            with (
                patch.object(
                    asyncio.get_running_loop(), "getaddrinfo", return_value=fake_dns("127.0.0.1")
                ) as dns,
                patch("offline.gateway.tls", wraps=tls) as tls_ctx,
            ):
                async with Gateway(cfg) as gw:
                    for stream in (True, False, True):
                        response = await gw.request({"stream": stream})
                        self.assertEqual(response, 'done "ok"')
                    client = gw._client
                self.assertTrue(client.is_closed)
                self.assertEqual(dns.call_count, 1)
                self.assertEqual(tls_ctx.call_count, 1)
                self.assertEqual(len(connects), 1)
                self.assertEqual(len(calls), 3)

    @unittest.skipUnless(TLS, "pass --cert-dir with temporary certificates")
    async def test_tls_trusted_ca_name_and_sni(self):
        self.assertIsNotNone(TLS, "pass --cert-dir with temporary certificates")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS / "chain.pem", TLS / "tls.key")
        sni = []
        context.set_servername_callback(lambda sock, name, c: sni.append(name))
        async with CompatibleServer(ssl_context=context) as s:
            for ca in ("ca.pem", "ca.cer"):
                cfg = replace(
                    s.cfg, url=f"https://llm.airgap.test:{s.port}/v1", ca_file=str(TLS / ca), images=False
                )
                with patch.object(
                    asyncio.get_running_loop(), "getaddrinfo", return_value=fake_dns("127.0.0.1")
                ):
                    await check_connection(cfg, s.key)
            self.assertEqual(sni, ["llm.airgap.test"] * 2)
            self.assertEqual(s.hosts, [f"llm.airgap.test:{s.port}"] * 2)
            self.assertEqual(s.auth, ["Bearer " + s.key] * 2)

    @unittest.skipUnless(TLS, "pass --cert-dir with temporary certificates")
    async def test_tls_never_disables_verification(self):
        self.assertIsNotNone(TLS)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS / "chain.pem", TLS / "tls.key")
        # The test server expects handshake failure in these cases.
        loop = asyncio.get_running_loop()
        loop.set_debug(False)
        async with CompatibleServer(ssl_context=context) as s:
            for name, ca in [("llm.airgap.test", ""), ("wrongname.airgap.test", str(TLS / "ca.pem"))]:
                with patch.object(loop, "getaddrinfo", return_value=fake_dns("127.0.0.1")):
                    with self.assertRaisesRegex(UserError, "TLS"):
                        await check_connection(
                            replace(s.cfg, url=f"https://{name}:{s.port}/v1", ca_file=ca), s.key
                        )
            self.assertEqual(s.requests, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
