"""A loopback protocol fixture for Windows control tables. No OS window access."""

import asyncio
import io
import json
import secrets
import threading
import unittest
from dataclasses import replace

from offline.policy import POLICY

POLICY.install()
from freefall.server import OWNER_APP_ROLE, OWNER_BRAIN_ROLE, Hub, listen, owner_proof
from freefall.server.session import HEADER
from PIL import Image
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from offline.checks import Loopback, reply
from offline.gateway import Gateway
from offline.session import MARKER, LocalChannel, Report, Task, config_for


class TableModel(Loopback):
    def respond(self, path, headers, body):
        self.requests.append(body)
        mime, data = reply('type #1 "Jev"\npress #2\ndone "Done"', True)
        return 200, mime, data, {}


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


class ControlTable(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = await TableModel().__aenter__()
        self.addAsyncCleanup(self.server.__aexit__)
        self.cfg = replace(self.server.cfg, images=False)
        self.token = secrets.token_hex(32)
        self.task = Task("Look for Jev in the search box", "testpad.exe", simulated=True)
        self.report = Report()
        self.gateway = Gateway(self.cfg, self.server.key)
        self.hub = Hub(config_for(self.gateway), owner_token=self.token)
        self.stop = threading.Event()
        self.listener = await listen(
            self.handle, "127.0.0.1", 0, origins=[None], compression=None, close_timeout=1
        )
        self.url = f"ws://127.0.0.1:{self.listener.sockets[0].getsockname()[1]}/v1/session"

    async def handle(self, ws):
        await self.hub.websocket(LocalChannel(ws, self.task, self.report, lambda s: None, self.stop))

    async def asyncTearDown(self):
        self.listener.close()
        await self.listener.wait_closed()
        self.assertFalse(POLICY.destinations)

    async def hello(self, ws, token=None, nonce=None, **overrides):
        nonce = nonce or secrets.token_hex(32)
        proof = owner_proof(token or self.token, OWNER_APP_ROLE, nonce)
        fields = dict(
            platform="windows", target_app=self.task.app, mode="dry-run", owner_nonce=nonce, owner_proof=proof
        )
        await send(ws, "session.create", **(fields | overrides))
        first = json.loads(await asyncio.wait_for(ws.recv(), 3))
        self.assertEqual(first["type"], "session.created")
        self.assertEqual(first["data"]["owner_proof"], owner_proof(self.token, OWNER_BRAIN_ROLE, nonce))
        self.assertEqual(first["data"]["stt"], "off")
        self.assertEqual(first["data"]["decider"], "local")

    async def test_control_names_and_references_reach_model_and_client(self):
        async with connect(self.url, proxy=None) as ws:
            await self.hello(ws)
            b = io.BytesIO()
            Image.new("RGB", (128, 96)).save(b, "JPEG")
            await ws.send(HEADER.pack(1, 0.5, 17) + b.getvalue())
            await send(ws, "media.frame.meta", seq=17, display=1)
            rows = [
                dict(n=1, role="AXTextField", placeholder="Search here", x=5, y=10, w=78, h=20),
                dict(n=2, role="AXButton", title="Lookup", x=89, y=10, w=30, h=20),
                dict(
                    n=3, role="AXTextField", placeholder="Off window", value="Hidden", x=301, y=40, w=30, h=12
                ),
            ]
            await send(ws, "ax.elements", table="t1", frame_seq=17, frame=[128, 96], elements=rows)
            await send(ws, "input.text.append", text=MARKER)
            actions = []
            async with asyncio.timeout(12):
                async for raw in ws:
                    obj = json.loads(raw)
                    kind, data = obj["type"], obj["data"]
                    if kind == "computer.commands":
                        for c in data["cmds"]:
                            self.assertEqual(c["mode"], "dry-run")
                            actions.append(c)
                            await send(
                                ws,
                                "computer.command.results",
                                results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)],
                            )
                    if kind == "error":
                        self.fail(str(data))
                    if kind == "task.updated" and data["state"] in ("done", "stopped"):
                        break
        self.assertEqual(len(self.server.requests), 1)
        request = json.dumps(self.server.requests[0])
        self.assertIn("Search here", request)
        self.assertIn("Lookup", request)
        self.assertNotIn("Hidden", request)
        self.assertNotIn("image_url", request)
        self.assertNotIn("data:image", request)
        self.assertNotIn("audio", request.lower())
        self.assertIn(self.task.text, request)
        self.assertNotIn(MARKER, request)
        self.assertEqual([a["line"] for a in actions], ['type #1 "Jev"', "press #2", 'done "Done"'])
        self.assertEqual([a["element"]["table"] for a in actions[:2]], ["t1", "t1"])
        self.assertTrue(self.report.verified and self.report.finished)

    async def test_wrong_token_denied(self):
        async with connect(self.url, proxy=None) as ws:
            with self.assertRaises(ConnectionClosed):
                await self.hello(ws, token="1" * 64)
        self.assertFalse(self.report.verified or self.server.requests)

    async def test_reused_nonce_rejected(self):
        nonce = secrets.token_hex(32)
        async with connect(self.url, proxy=None) as ws:
            await self.hello(ws, nonce=nonce)
        async with connect(self.url, proxy=None) as ws:
            with self.assertRaises(ConnectionClosed):
                await self.hello(ws, nonce=nonce)
        self.assertFalse(self.server.requests)

    async def test_mismatched_target_or_action_mode_refused(self):
        for args in ({"target_app": "Other.exe"}, {"mode": "background"}, {"platform": "linux"}):
            async with connect(self.url, proxy=None) as ws:
                with self.assertRaises(ConnectionClosed):
                    await self.hello(ws, **args)

    async def test_no_audio_or_task_injection(self):
        for invalid in (
            HEADER.pack(2, 0.5, 1) + b"\0" * 42,
            json.dumps(dict(type="input.text.append", data={"text": "other"})),
            json.dumps(dict(type="routines.set", data={})),
            json.dumps(dict(type="live.start", data={})),
        ):
            async with connect(self.url, proxy=None) as ws:
                await self.hello(ws)
                await ws.send(invalid)
                async with asyncio.timeout(3):
                    with self.assertRaises(ConnectionClosed):
                        while True:
                            await ws.recv()
        self.assertFalse(self.server.requests)


if __name__ == "__main__":
    unittest.main(verbosity=2)
