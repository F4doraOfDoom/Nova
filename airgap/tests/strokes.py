"""Bound input regression test. Uses only a newly created Nova test canvas.

The default test sends window messages. --windows additionally exercises the
foreground Ctrl+Z guard and a dialog-opening UIA button on a real Windows desktop.
No model or external endpoint is used. Do not interact with the fixture during a run.
"""

import argparse
import asyncio
import ctypes as c
import importlib.util
import json
import secrets
import subprocess
import time
import unittest
from ctypes import wintypes as w
from pathlib import Path

import start

start.prepare()

from freefall.server import OWNER_APP_ROLE, OWNER_BRAIN_ROLE, listen, owner_proof, ws_logger

from offline import RUNTIME
from offline import voice_win as win
from offline.policy import COUNTS, Settings
from offline.session import CONTROLS, client_env

COUNTS.install()
NATIVE = False
TEST_APP = "FreefallTestPad.exe"
find = win.func(win.u, "FindWindowW", w.HWND, w.LPCWSTR, w.LPCWSTR)
query = win.func(
    win.u,
    "SendMessageTimeoutW",
    w.LPARAM,
    w.HWND,
    w.UINT,
    w.WPARAM,
    w.LPARAM,
    w.UINT,
    w.UINT,
    c.POINTER(c.c_size_t),
)
position = win.func(win.u, "ClientToScreen", w.BOOL, w.HWND, c.POINTER(w.POINT))
post = win.func(win.u, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
dpi = win.func(win.u, "SetProcessDpiAwarenessContext", w.BOOL, w.HANDLE)
dpi(-4)


class Canvas(unittest.IsolatedAsyncioTestCase):
    def owns(self):
        pid = w.DWORD()
        return bool(
            self.hwnd
            and self.child.poll() is None
            and win.get_thread(self.hwnd, c.byref(pid))
            and self.child.pid == pid.value
        )

    async def asyncSetUp(self):
        self.counts = (COUNTS.lookups, COUNTS.external_attempts)
        self.assertFalse(find("NovaTestCanvas", None), "Close other Nova test windows first")
        self.hwnd = None
        self.child = subprocess.Popen([str(RUNTIME / TEST_APP), "--stroke-test"], cwd=RUNTIME)
        self.addCleanup(self.close)
        until = time.monotonic() + 8
        while not self.owns() and time.monotonic() < until:
            self.hwnd = find("NovaTestCanvas", None)
            await asyncio.sleep(0.04)
        self.assertTrue(self.owns(), "Could not verify the test pad")
        await asyncio.sleep(0.22)
        # The isolated interpreter does not put the test folder on sys.path.
        spec = importlib.util.spec_from_file_location("pad_fixture", Path(__file__).with_name("desktop.py"))
        self.pad = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.pad)
        self.binding = self.pad.verify_pad(self.child, self.hwnd, NATIVE)

    def close(self):
        if self.owns():
            post(self.hwnd, 0x10, 0, 0)
        try:
            self.child.wait(1.5)
        except subprocess.TimeoutExpired:
            self.child.terminate()
            self.child.wait(3)
        self.assertEqual(self.counts, (COUNTS.lookups, COUNTS.external_attempts))

    def result(self, number):
        self.assertTrue(self.owns())
        data = c.c_size_t()
        self.assertTrue(query(self.hwnd, 0x8000 + number, 0, 0, 2, 1000, c.byref(data)))
        return data.value

    def command(self, test, meta, ax):
        self.assertTrue(self.owns())
        if test == "dialog":
            n = next(r["n"] for r in ax["elements"] if r.get("title") == "Resize")
            return dict(line=f"press #{n}", element=dict(n=n, table=ax["table"]))
        if test in ("shortcut", "wrong"):
            return dict(line="press ctrl+z")
        xy = w.POINT(0, 0)
        self.assertTrue(position(self.hwnd, c.byref(xy)))
        x, y, width, height = meta["region"]

        def point(px, py):
            self.assertEqual(win.window_at((xy.x + px, xy.y + py)), self.hwnd)
            a = round((xy.x + px - x) * meta["width"] / width)
            b = round((xy.y + py - y) * meta["height"] / height)
            return f"{a} {b}"

        return dict(line="drag " + point(44, 77) + " " + point(300, 77))

    async def exercise(self, test):
        mode = "drive" if test in ("shortcut", "wrong") else "background"
        token = secrets.token_hex(32)
        results = []
        errors = []

        async def server(ws):
            async def send(kind, **data):
                await ws.send(json.dumps(dict(type=kind, data=data)))

            try:
                first = json.loads(await ws.recv())
                if first["type"] != "session.create":
                    return
                h = first["data"]
                nonce = h["owner_nonce"]
                self.assertEqual(h["owner_proof"], owner_proof(token, OWNER_APP_ROLE, nonce))
                self.assertEqual(h["mode"], mode)
                self.assertEqual(h["target_app"], TEST_APP)
                self.assertEqual(h.get("drive_consent", False), mode == "drive")
                await send(
                    "session.created",
                    session="fixture",
                    brain="local",
                    owner_proof=owner_proof(token, OWNER_BRAIN_ROLE, nonce),
                )
                meta = ax = None
                async for raw in ws:
                    if not isinstance(raw, str):
                        continue
                    message = json.loads(raw)
                    data = message["data"]
                    if message["type"] == "media.frame.meta":
                        meta = data
                    if message["type"] == "ax.elements":
                        ax = data
                    if message["type"] == "input.text.append":
                        self.assertEqual(data["text"], "fixture")
                        self.assertTrue(self.owns())
                        if test in ("wrong", "wrong_hwnd", "wrong_birth", "missing_binding"):
                            raise AssertionError("A stale window binding was accepted")
                        if mode == "drive":
                            self.assertEqual(win.front(), self.hwnd)
                        cmd = self.command(test, meta, ax)
                        await send(
                            "computer.commands",
                            cmds=[dict(cmd_id="c_1", frame_seq=meta["seq"], mode=mode, **cmd)],
                        )
                    if message["type"] == "computer.command.results":
                        results.extend(data["results"])
                        await send("task.updated", task_id="test", state="done", title="fixture")
                        return
            except Exception as err:
                errors.append(err)

        async with listen(
            server, "127.0.0.1", 0, origins=[None], compression=None, logger=ws_logger(), close_timeout=1
        ) as hub:
            url = f"ws://127.0.0.1:{hub.sockets[0].getsockname()[1]}/v1/session"
            env = client_env(token, url, Settings())
            if test == "dialog":
                env.pop("FREEFALL_DIRECT_INPUT_ONLY")
            if mode == "drive":
                if test == "wrong":
                    env["NOVA_FOREGROUND"] = f"{self.hwnd}:{self.child.pid}:1"
                else:
                    bound = win.identify(self.hwnd)
                    self.assertEqual(bound.pid, self.child.pid)
                    self.assertEqual(win.front(), self.hwnd)
                    env["NOVA_FOREGROUND"] = f"{bound.hwnd}:{bound.pid}:{bound.created}"
            elif test != "missing_binding":
                self.assertEqual(self.binding, self.pad.pad_identity(self.child, self.hwnd, NATIVE))
                bound = self.binding[0]
                hwnd = bound.hwnd + 1 if test == "wrong_hwnd" else bound.hwnd
                born = bound.created + 1 if test == "wrong_birth" else bound.created
                env["NOVA_BACKGROUND"] = f"{hwnd}:{bound.pid}:{born}"
            proc = await asyncio.create_subprocess_exec(
                str(CONTROLS),
                "--brain",
                url,
                "--seconds",
                "10",
                "--mode",
                mode,
                "--text",
                "fixture",
                "--private",
                TEST_APP,
                "--yes",
                cwd=RUNTIME,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                out, err = await asyncio.wait_for(proc.communicate(), 19)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
        if errors:
            raise errors[0]
        if test in ("wrong", "wrong_hwnd", "wrong_birth", "missing_binding"):
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(b"nova_binding_changed", err)
            self.assertFalse(results)
        else:
            self.assertEqual(proc.returncode, 0, err[:220])
            self.assertIn(b"brain verified", out)
            self.assertEqual(len(results), 1)
            self.assertTrue(results[0]["ok"], results)
        await asyncio.sleep(0.15)

    async def test_drag_renders_ink_in_target(self):
        self.assertEqual(self.result(74), 0)
        await self.exercise("drag")
        self.assertGreater(self.result(74), 0, "No ink in the actual sample window")

    async def test_stale_process_start_time_refused_before_input(self):
        await self.exercise("wrong")
        self.assertEqual(self.result(75), 0)

    async def test_background_binding_required_before_capture(self):
        for fault in ("wrong_hwnd", "wrong_birth", "missing_binding"):
            with self.subTest(fault=fault):
                await self.exercise(fault)
                self.assertEqual(self.result(74), 0)

    async def test_real_windows_only(self):
        await self.exercise("shortcut")
        self.assertEqual(self.result(75), 1)
        await self.exercise("dialog")
        self.assertEqual(self.result(76), 1)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--windows", action="store_true")
    NATIVE = p.parse_args().windows
    if not NATIVE:
        delattr(Canvas, "test_real_windows_only")
        print("Foreground Ctrl+Z and UIA dialog are separate --windows tests.")
    unittest.main(argv=["strokes"], verbosity=2)
