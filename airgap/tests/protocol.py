"""A loopback protocol fixture for Windows control tables. No OS window access."""

import asyncio
import io
import json
import os
import secrets
import threading
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from offline import UserError, windows
from offline.policy import COUNTS, Settings

COUNTS.install()
from freefall.server import OWNER_APP_ROLE, OWNER_BRAIN_ROLE, Hub, listen, owner_proof
from freefall.server.session import HEADER
from PIL import Image
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from offline.checks import Loopback, check_protocol, reply
from offline.gateway import Gateway
from offline.observations import Observations
from offline.session import (
    MARKER,
    LocalChannel,
    Report,
    Task,
    client_failure,
    config_for,
    launch_env,
    verify_target,
)


class TableModel(Loopback):
    def respond(self, path, headers, body):
        self.requests.append(body)
        text = self.responses.pop(0) if hasattr(self, "responses") else 'type #1 "Jev"\npress #2\ndone "Done"'
        mime, data = reply(text, True)
        return 200, mime, data, {}


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


class BackgroundBinding(unittest.TestCase):
    """Pure launch checks. Never start a process or open a socket."""

    def setUp(self):
        self.task = Task('type "fixture"', "testpad.exe", "background", accepted=True)
        self.bound = SimpleNamespace(hwnd=123, pid=42, created=133778899001122334)
        self.user = Settings()
        self.select = self.enterContext(patch.object(windows, "select_window", return_value=self.bound))

    def env(self, mode):
        return launch_env("fixture", "ws://127.0.0.1:1", self.user, replace(self.task, mode=mode), self.bound)

    def test_only_approved_identity_reaches_client(self):
        with patch.dict(os.environ, {"NOVA_FOREGROUND": "fake", "NOVA_BACKGROUND": "fake"}):
            background = self.env("background")
            self.assertEqual(background["NOVA_BACKGROUND"], "123:42:133778899001122334")
            self.assertNotIn("NOVA_FOREGROUND", background)
            self.select.assert_called_once_with(self.task.app)
            with patch.object(windows, "ensure_foreground") as front:
                drive = self.env("drive")
                front.assert_called_once_with(self.bound)
            self.assertEqual(drive["NOVA_FOREGROUND"], background["NOVA_BACKGROUND"])
            self.assertNotIn("NOVA_BACKGROUND", drive)
            preview = self.env("dry-run")
            self.assertNotIn("NOVA_BACKGROUND", preview)
            self.assertNotIn("NOVA_FOREGROUND", preview)
        self.assertNotIn("private title", client_failure(b"nova_binding_changed: private title"))

    def test_window_process_or_creation_changed_at_launch(self):
        for key in ("hwnd", "pid", "created"):
            values = vars(self.bound).copy()
            values[key] += 1
            self.select.return_value = SimpleNamespace(**values)
            with self.assertRaisesRegex(UserError, "changed"):
                self.env("background")


class Reporting(unittest.IsolatedAsyncioTestCase):
    """Exercise both directions of LocalChannel without a listener or desktop."""

    def setUp(self):
        self.ws = MagicMock()
        self.ws.send = AsyncMock()
        self.task = Task("Save the draft", "testpad.exe", "background", accepted=True)
        self.report = Report(calls=1)
        self.channel = LocalChannel(self.ws, self.task, self.report, lambda _: None, threading.Event())

    async def command(self, cid, line):
        action = dict(cmd_id=cid, mode=self.task.mode, line=line)
        await send(self.channel, "computer.commands", cmds=[action])

    async def receive(self, *results):
        raw = json.dumps(dict(type="computer.command.results", data=dict(results=results)))
        self.ws.__aiter__.return_value = [raw]
        self.assertEqual([item async for item in self.channel], [raw])

    async def test_background_changes_after_launch(self):
        bound = SimpleNamespace(hwnd=64, pid=404, created=856)
        self.channel.check_target = lambda: verify_target(self.task, bound)
        replacement = SimpleNamespace(hwnd=65, pid=404, created=856)
        with patch.object(windows, "select_window", side_effect=[bound, replacement]):
            launch_env("fixture", "ws://127.0.0.1:1", Settings(), self.task, bound)
            self.ws.close = AsyncMock()
            with self.assertRaisesRegex(UserError, "changed"):
                await self.command("swapped", 'type "wrong window"')
        self.ws.close.assert_awaited_once_with(1008, "input verification stopped")
        self.ws.send.assert_not_awaited()
        self.assertFalse(self.report.pending or self.report.commands)

    async def test_done_cannot_claim_input_or_success(self):
        await self.command("c1", 'done "Saved"')
        await self.receive(dict(cmd_id="c1", ok=True))
        await send(self.channel, "task.updated", state="done", origin="user", notes=[dict(text="Saved")])
        self.assertTrue(self.report.finished)
        self.assertFalse(self.report.input_sent)
        self.assertFalse(self.report.summary)
        self.assertIn("no input sent", self.report.result_label.lower())

    async def test_only_matching_success_confirms_input_once(self):
        await self.command("c1", "press #1")
        await self.command("c2", "wait 1")
        await self.receive(dict(cmd_id="old", ok=True), dict(cmd_id="c2", ok=True))
        self.assertEqual(self.report.acknowledgements, 1)
        self.assertFalse(self.report.input_sent)
        self.assertIn("not acknowledged", self.report.result_label)
        await self.receive(dict(cmd_id="c1", ok=True), dict(cmd_id="c1", ok=True))
        self.assertEqual(self.report.acknowledgements, 2)
        self.assertTrue(self.report.input_sent)
        self.assertIn("unverified", self.report.result_label)
        self.report.observed = 1
        self.assertIn("App changed", self.report.result_label)

    async def test_rejection_cannot_be_replaced_with_late_success(self):
        await self.command("c1", "focus #2")
        await self.receive(dict(cmd_id="c1", ok=False, error="Refused"), dict(cmd_id="c1", ok=True))
        self.assertEqual(self.report.errors, ["Refused"])
        self.assertFalse(self.report.input_sent or self.report.acknowledgements)

    async def test_target_changed_before_dispatch(self):
        self.ws.close = AsyncMock()
        self.channel.check_target = MagicMock(side_effect=UserError("Target changed"))
        with self.assertRaisesRegex(UserError, "Target changed"):
            await self.command("c1", "press #1")
        self.ws.send.assert_not_awaited()
        self.ws.close.assert_awaited_once()
        self.assertFalse(self.report.pending or self.report.input_sent)
        self.assertEqual(self.report.errors, ["Target changed"])

    async def test_preview_counts_client_replies_only(self):
        self.channel.task = self.task = replace(self.task, mode="dry-run")
        self.report.preview = True
        await self.command("c1", "press #1")
        await self.command("c2", 'done "Ready"')
        await self.receive(dict(cmd_id="c1", ok=True), dict(cmd_id="c2", ok=True))
        self.assertEqual(self.report.acknowledgements, 2)
        self.assertFalse(self.report.input_sent)


class OfflineEvidence(unittest.IsolatedAsyncioTestCase):
    async def test_broken_preview_cannot_pass_the_offline_check(self):
        valid = Report(
            verified=True,
            finished=True,
            preview=True,
            frames=1,
            acknowledgements=1,
            commands=["scroll 640 400 0 360"],
        )
        with patch("offline.checks.Loopback", side_effect=AssertionError("failed to stop at preview")):
            for defect in (
                dict(commands=[]),
                dict(commands=["scroll bananas"]),
                dict(commands=["scroll 640 400 0 0"]),
                dict(commands=["scroll 640 400 0 -360"]),
                dict(commands=["scroll 640 400 0 360", "click 640 400 left"]),
                dict(commands=valid.commands * 2, acknowledgements=2),
                dict(preview=False),
                dict(cancelled=True),
                dict(denied=True),
                dict(input_sent=True),
                dict(acknowledgements=2),
                dict(acknowledgements=0),
                dict(frames=0),
                dict(calls=1),
                dict(errors=["fail"]),
                dict(pending={"missing": False}),
            ):
                with (
                    self.subTest(defect=defect),
                    patch("offline.checks.run", return_value=replace(valid, **defect)),
                    self.assertRaisesRegex(UserError, "built-in command"),
                ):
                    await check_protocol(lambda _: None, threading.Event(), "scroll down")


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
        self.assertFalse(COUNTS.external_attempts)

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

    async def live_plan(self, *, drawing, changed=True):
        # The socket emulates the Windows client. Only this synthetic model
        # and disposable app state participate. No actual desktop input.
        from PIL import ImageDraw

        self.task = Task(
            "Please draw a horizontal line" if drawing else "Select the test button",
            "mspaint.exe" if drawing else "testpad.exe",
            "background",
            accepted=True,
        )
        self.cfg = replace(self.cfg, images=drawing)
        self.gateway = Gateway(self.cfg, self.server.key)
        self.gateway.mode = "background"
        self.hub = Hub(config_for(self.gateway), owner_token=self.token)
        self.server.responses = [
            'drag 125 500 750 500\ndone "Premature"' if drawing else 'press #1\ndone "Premature"',
            'done "Reviewed"',
        ]

        async def selected(_):
            return (10, 10, 110, 80)

        async def approve(*_):
            return True

        self.gateway.reviewer = approve
        obs = self.report.observations = self.gateway.observations = Observations(
            self.task, drawing, lambda _: None, selected
        )

        async def frame(ws, number, actual):
            b = io.BytesIO()
            img = Image.new("RGB", (128, 96), "white")
            if actual and drawing:
                ImageDraw.Draw(img).line((16, 48, 96, 48), fill="black", width=3)
            img.save(b, "JPEG")
            await ws.send(HEADER.pack(1, number + 0.01, number) + b.getvalue())
            await send(
                ws,
                "media.frame.meta",
                width=128,
                height=96,
                seq=number,
                display=1,
                captured=number + 0.005,
                region=[-120, 13, 128, 96],
            )
            rows = (
                []
                if drawing
                else [
                    dict(n=1, role="AXButton", title="Selected" if actual else "Test", x=20, y=10, w=60, h=23)
                ]
            )
            await send(
                ws,
                "ax.elements",
                table="t2" if actual and not drawing else "t1",
                frame_seq=number,
                frame=[128, 96],
                elements=rows,
            )

        actions = []
        async with self.gateway, connect(self.url, proxy=None) as ws, asyncio.timeout(16):
            await self.hello(ws, mode="background")
            await frame(ws, 1, False)
            await send(ws, "input.text.append", text=MARKER)
            async for raw in ws:
                obj = json.loads(raw)
                kind, data = obj["type"], obj["data"]
                if kind == "computer.commands":
                    for c in data["cmds"]:
                        actions.append(c["line"])
                        self.assertNotIn("Premature", c["line"])
                        await send(
                            ws,
                            "computer.command.results",
                            results=[dict(cmd_id=c["cmd_id"], at=1.2 if len(actions) == 1 else 2.2, ok=True)],
                        )
                        if len(actions) == 1:
                            await asyncio.sleep(0.12)
                            self.assertEqual(len(self.server.requests), 1)
                            await frame(ws, 2, changed)
                if kind == "error":
                    if changed:
                        self.fail(str(data))
                    break
                if kind == "task.updated" and data["state"] in ("done", "stopped"):
                    break
        self.assertTrue(self.report.verified)
        self.assertEqual(len(self.server.requests), 2 if changed else 1)
        self.assertEqual(obs.observed, int(changed))
        self.assertIn("Turn 1 of", json.dumps(self.server.requests[0]))
        if changed:
            self.assertIn("A change was observed", json.dumps(self.server.requests[1]))
            self.assertTrue(self.report.finished)
            self.assertEqual(actions[-1], 'done "Reviewed"')
        else:
            self.assertIn("No visible stroke", obs.problem)
            self.assertEqual(len(actions), 1)
        if drawing:
            self.assertEqual(actions[0], "drag 16 48 96 48")
            self.assertIn("Approved canvas", json.dumps(self.server.requests[0]))
        else:
            self.assertEqual(actions[0], "press #1")
            self.assertIn("Selected", json.dumps(self.server.requests[-1]))
            self.assertNotIn("data:image", json.dumps(self.server.requests))

    async def test_wait_for_changed_control_before_accepting_done(self):
        await self.live_plan(drawing=False)

    async def test_new_paint_frame_required(self):
        await self.live_plan(drawing=True)

    async def test_unchanged_canvas_blocks_another_inference(self):
        await self.live_plan(drawing=True, changed=False)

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
