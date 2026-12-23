"""Offline gateway edge cases. Synthetic HTTP streams, no sockets to a server and no real keys."""

import json
import ssl
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()

import httpx
from freefall.providers.base import ProviderError, StreamTiming
from freefall.types import Message

from offline import UserError, gateway, intent, meeting_notes, settings
from offline.policy import Settings, parse, tls
from offline.timings import Timeline

REAL_CLIENT = httpx.AsyncClient
CFG = Settings(url="https://inference_node.example.invalid/team/v1")
IPS = ("192.0.2.1", "192.0.2.2")
DONE = b"data: [DONE]\n\n"
stats = dict(suite="gateway-edges", simulated_http=True)


def body(text, *, stream=False, reason=None):
    choice = {"delta" if stream else "message": {"content": text}}
    if reason is not None:
        choice["finish_reason"] = reason
    raw = json.dumps({"choices": [choice]}).encode()
    return b"data: " + raw + b"\n\n" if stream else raw


class Source(httpx.AsyncByteStream):
    def __init__(self, *chunks, forbid_read=False):
        self.chunks, self.forbid_read = chunks, forbid_read
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk
        if self.forbid_read:
            raise AssertionError("Read past SSE completion")

    async def aclose(self):
        self.closed = True


def reply(source, stream=True):
    mime = "text/event-stream" if stream else "application/json"
    return httpx.Response(200, headers={"Content-Type": mime}, stream=source)


class Requests(unittest.IsolatedAsyncioTestCase):
    def setup_gateway(self, handler, cfg=CFG):
        # Intercept only the transport. A preconfigured mock client would
        # hide changes to verification, redirects and environment proxy use.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_factory = self.enterContext(patch.object(gateway, "tls", return_value=context))
        self.enterContext(patch.object(gateway, "resolve", return_value=IPS))

        def construct(**options):
            # A replacement context could bypass a configured internal CA.
            tls_factory.assert_called_once_with(cfg)
            self.assertIs(options.get("verify"), context)
            self.assertIs(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
            # Neither a proxy nor a redirect may change the approved destination.
            self.assertIs(options.get("trust_env"), False)
            self.assertIs(options.get("follow_redirects"), False)
            for key in ("proxy", "proxies", "mounts", "transport"):
                self.assertNotIn(key, options)
            client = REAL_CLIENT(**options, transport=httpx.MockTransport(handler))
            self.addAsyncCleanup(client.aclose)
            return client

        self.constructor = self.enterContext(patch.object(gateway.httpx, "AsyncClient", side_effect=construct))
        return gateway.Gateway(cfg, "fake-token")

    async def test_redirects_cannot_resend_prompts_or_bearer(self):
        # A 307 or 308 can replay a POST, even within the same authority.
        for status, destination in ((307, "/unexpected"), (308, "https://other.example.invalid/steal")):
            attempts = []

            def handler(request, code=status, location=destination, seen=attempts):
                seen.append(request.url)
                return httpx.Response(code, headers={"Location": location})

            g = self.setup_gateway(handler)
            with self.assertRaisesRegex(ProviderError, "Redirect refused"):
                await g.request({"messages": [{"role": "user", "content": "fixture"}]})
            self.constructor.assert_called_once()
            self.assertEqual(len(attempts), 1)
            self.assertEqual(attempts[0].host, IPS[0])
            self.assertEqual(g.calls, 1)

    async def test_context_verifies_peer_and_loads_server_trust(self):
        # Exercise production context construction without consulting host roots.
        with patch.object(ssl.SSLContext, "load_default_certs", autospec=True) as load:
            context = tls(CFG)
        load.assert_called_once_with(context, ssl.Purpose.SERVER_AUTH)
        self.assertIs(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

    async def test_missing_finish_is_never_a_command(self):
        for stream in (False, True):
            for reason in (None, ""):
                with self.subTest(stream=stream, reason=reason):
                    data = body("press #1", stream=stream, reason=reason) + (DONE if stream else b"")
                    with self.assertRaises(ProviderError):
                        gateway.parse_answer(data, StreamTiming())
                    g = self.setup_gateway(lambda _, raw=data, s=stream: reply(Source(raw), s))
                    with self.assertRaises(ProviderError):
                        await anext(g.stream([Message("user", "test")]))
                    self.assertEqual(g.calls, 1)

    async def test_compatible_text_only(self):
        data = body('{"summary":["ok"]}')
        g = self.setup_gateway(lambda _: reply(Source(data), False))
        self.assertEqual(await g.request_text({}), '{"summary":["ok"]}')
        for stream in (True, False):
            for reason in ("stop", "end_turn", "eos"):
                data = body("press #1", stream=stream, reason=reason)
                self.assertEqual(gateway.parse_answer(data, StreamTiming()), "press #1")
            with self.assertRaises(ProviderError):
                gateway.parse_answer(
                    body("partial", stream=stream, reason="length"), StreamTiming(), require_finish=False
                )

    async def test_connection_probe_and_command_compatibility(self):
        for stream in (True, False):
            for reason in (None, "stop"):
                with self.subTest(stream=stream, reason=reason):
                    cfg = replace(CFG, streaming=stream)

                    def handler(request, s=stream, finish=reason):
                        data = json.loads(request.content)
                        self.assertEqual(data["stream"], s)
                        self.assertEqual(len(data["messages"]), 1)
                        prompt = data["messages"][0]["content"]
                        echo = prompt.split("exact text ")[1].split()[0]
                        return reply(Source(body(echo, stream=s, reason=finish) + (DONE if s else b"")), s)

                    self.setup_gateway(handler, cfg)
                    checked, note = await gateway.check_connection(cfg)
                    self.assertEqual(checked, cfg)
                    self.assertIn("Test model", note)
                    self.assertEqual("finish_reason" in note, reason is None)
                    self.assertEqual(self.constructor.call_count, 1)

        notes = json.dumps(dict.fromkeys(meeting_notes.FIELDS, ["sample"]))
        self.setup_gateway(lambda _: reply(Source(body(notes, stream=True) + DONE)))
        summary = await meeting_notes.summarize(CFG, "", "sample", "en", threading.Event(), lambda _: None)
        self.assertIn("Executive summary", summary)

        # The separate model test needs an explicit finish and an exact command number.
        for answer, reason, problem in (("1", None, "finish reason"), ("scroll down", "stop", "number")):
            stream_data = body(answer, stream=True, reason=reason) + DONE
            self.setup_gateway(lambda _, data=stream_data: reply(Source(data)))
            with self.assertRaisesRegex(UserError, problem):
                await intent.server_test(CFG, "", Timeline("server", "route"), threading.Event())
            self.assertEqual(self.constructor.call_count, 1)

    async def test_structured_probe_requires_quoted_say(self):
        cfg = replace(CFG, structured=True, images=True)
        for fault in ("text", "image", "none"):

            def handler(request, invalid=fault):
                data = json.loads(request.content)
                prompt = data["messages"][0]["content"]
                if isinstance(prompt, str):
                    echo = prompt.split("exact text ")[1].split(" and nothing")[0]
                    answer = echo.upper() if invalid == "text" else echo
                else:
                    answer = "red green blue" if invalid == "image" else 'say "red green blue"'
                return reply(Source(body(answer, stream=True, reason="stop") + DONE))

            self.setup_gateway(handler, cfg)
            if fault == "text":
                with self.assertRaisesRegex(UserError, "text check"):
                    await gateway.check_connection(cfg)
            else:
                with patch.object(
                    gateway.secrets.SystemRandom, "sample", return_value=["red", "green", "blue"]
                ):
                    checked, note = await gateway.check_connection(cfg)
                self.assertEqual(checked.images, fault == "none")
                self.assertEqual("format" in note, fault == "image")

    async def test_failover_only_before_send(self):
        attempts = []

        def handler(request):
            attempts.append(request.url.host)
            self.assertEqual(request.headers["Host"], "inference_node.example.invalid")
            self.assertEqual(request.extensions["sni_hostname"], request.headers["Host"])
            self.assertEqual(request.url.path, "/team/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer fake-token")
            if len(attempts) == 1:
                raise httpx.ConnectTimeout("no route")
            return reply(Source(body("done", reason="stop")), False)

        g = self.setup_gateway(handler)
        self.assertEqual(await g.request({}), "done")
        self.assertEqual(attempts, list(IPS))

    async def test_never_replay_after_transmission(self):
        for error in (httpx.ConnectTimeout, httpx.ConnectError, httpx.ReadTimeout, httpx.WriteTimeout):
            with self.subTest(error=error.__name__):

                async def handler(request, exc=error):
                    await request.extensions["trace"]("http11.send_request_headers.started", {})
                    raise exc("fake-token")

                g = self.setup_gateway(handler)
                with self.assertRaises(ProviderError) as problem:
                    await g.request({})
                self.assertEqual(g.calls, 1)
                self.assertNotIn("fake-token", str(problem.exception))

    async def test_no_replay_of_response_failure(self):
        data = body("press #1", stream=True)
        g = self.setup_gateway(lambda _: reply(Source(data, httpx.ConnectTimeout("interrupted"))))
        with self.assertRaises(ProviderError):
            await g.request({})
        self.assertEqual(g.calls, 1)

    async def test_certificate_error_does_not_fail_over(self):
        def handler(_):
            raise httpx.ConnectError("SSL certificate verify failed")

        g = self.setup_gateway(handler)
        with self.assertRaisesRegex(ProviderError, "TLS"):
            await g.request({})
        self.assertEqual(g.calls, 1)

    async def test_split_done_without_transport_eof(self):
        source = Source(body("ok", stream=True, reason="stop"), b"data: [DO", b"NE]\r\n\r\n", forbid_read=True)
        g = self.setup_gateway(lambda _: reply(source))
        self.assertEqual(await g.request({}), "ok")
        self.assertTrue(source.closed)

    async def test_large_reasoning_stream(self):
        event = b'data: {"choices":[{"delta":{"reasoning_content":"x"}}],"padding":"' + b"x" * 214 + b'"}\n\n'
        stats["reasoning_bytes"] = len(event) * 8192
        self.assertGreater(stats["reasoning_bytes"], 2 * 1024 * 1024)
        source = Source(*([event * 64] * 128), body("42", stream=True, reason="stop"), DONE)
        g = self.setup_gateway(lambda _: reply(source))
        self.assertEqual(await g.request({}), "42")
        self.assertTrue(g.observed)
        self.assertGreater(g.timeout, 100)
        self.assertEqual(gateway.Gateway(CFG, timeout=10).timeout, 10)
        self.assertGreater(gateway.Gateway(replace(CFG, max_tokens=16384)).timeout, g.timeout)

    async def test_wire_limit_still_bounded(self):
        cfg = replace(CFG, max_tokens=256)
        g = self.setup_gateway(lambda _: reply(Source(b"x" * (2 * 1024 * 1024 + 1)), False), cfg)
        with self.assertRaisesRegex(ProviderError, "response limit"):
            await g.request({})


class Preferences(unittest.TestCase):
    def test_whitespace_preserves_word_boundaries(self):
        self.assertEqual(meeting_notes.clean("4\u00a012\u202fדקות\u202e"), "4 12 דקות")
        self.assertEqual(meeting_notes.clean("one\r\ntwo\rthree"), "one\ntwo\nthree")

    def test_token_binding_is_destination_specific(self):
        endpoint = parse(CFG)
        for url in (CFG.url, endpoint.url):
            self.assertEqual(settings.bearer(CFG, (url, "synthetic")), "synthetic")
        for url in (
            CFG.url + "2",
            CFG.url.replace("team", "else"),
            CFG.url.replace("https", "http"),
            CFG.url.replace("node", "node2"),
            CFG.url.replace("/team", ":9443/team"),
        ):
            with self.assertRaises(UserError):
                settings.bearer(CFG, (url, "synthetic"))
        with self.assertRaises(UserError):
            settings.bearer(replace(CFG, url=endpoint.url, exact_path=True), (CFG.url, "synthetic"))

    def test_process_token_normalizes_the_resolved_endpoint(self):
        host = "https://inference.example.invalid"
        full = host + "/v1/chat/completions"
        for url in (host, host + "/", host + "/v1", full):
            cfg = Settings(url=url, allow_http=True)
            for paired in (host, host + "/", host.upper() + ":443/v1/", full):
                self.assertEqual(settings.bearer(cfg, (paired, "synthetic")), "synthetic")
            for other in (host + ":9443", host + "/v2", host.replace("https", "http"), host + "/V1"):
                with self.assertRaises(UserError):
                    settings.bearer(cfg, (other, "synthetic"))
        literal = Settings(url=host + "/v1/", exact_path=True)
        for other in (host, host + "/v1", full):
            with self.assertRaises(UserError):
                settings.bearer(literal, (other, "synthetic"))
        self.assertEqual(settings.bearer(literal, (host + ":443/v1/", "synthetic")), "synthetic")
        with self.assertRaises(UserError):
            settings.bearer(Settings(url=host + "/chat/completions"), (host, "synthetic"))

    def test_ca_drive_unavailable_preserves_saved_preferences(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "test.json"
            cfg = replace(CFG, ca_file=str(Path(root) / "test.pem"), replies="actions", speaker="he")
            settings.save(cfg, path)
            old = path.read_bytes()
            with patch.object(settings, "local_drive", side_effect=UserError("offline drive")):
                self.assertEqual(settings.load(path), cfg)
                with self.assertRaises(UserError):
                    tls(cfg)
                with self.assertRaises(UserError):
                    settings.save(cfg, path)
            self.assertEqual(path.read_bytes(), old)

    def test_bom_pem_is_passed_to_tls_without_bom(self):
        with tempfile.TemporaryDirectory() as root, patch.object(ssl, "SSLContext") as context:
            path = Path(root) / "test.pem"
            pem = "-----BEGIN CERTIFICATE-----\nsynthetic\n-----END CERTIFICATE-----"
            path.write_text(pem, encoding="utf-8-sig", newline="")
            tls(replace(CFG, ca_file=str(path)))
            context.assert_called_once_with(ssl.PROTOCOL_TLS_CLIENT)
            context.return_value.load_verify_locations.assert_called_once_with(cadata=pem)


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    stats.update(checks=result.testsRun, failures=len(result.errors) + len(result.failures))
    print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)
    raise SystemExit(int(not result.wasSuccessful()))
