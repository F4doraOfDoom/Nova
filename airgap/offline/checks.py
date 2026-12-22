"""Repeatable check of the actual extracted files, using only loopback and simulated windows."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import threading
import time
from dataclasses import replace
from pathlib import PurePosixPath

from freefall.providers.base import ProviderError

from . import ROOT, RUNTIME, VERSION, UserError
from .gateway import Gateway
from .policy import POLICY, Settings, parse
from .session import Task, run
from .voice import audio_backend_check, sample


def need(result, message):
    if not result:
        raise UserError(message)


def check_files(stop, root=ROOT):
    manifest = root / "Info" / "files.sha256"
    count = 0
    names = set()
    try:
        for line in manifest.read_text(encoding="utf-8").splitlines():
            if stop.is_set():
                raise UserError("Check cancelled.")
            checksum, rel = line.split("  ", 1)
            path = PurePosixPath(rel)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in rel
                or ":" in rel
                or rel in names
                or not re.fullmatch("[0-9a-f]{64}", checksum)
            ):
                raise ValueError
            names.add(rel)
            p = root / path
            if not p.is_file() or p.is_symlink():
                raise UserError(f"Missing file {rel}. Extract the complete ZIP into a new folder.")
            with p.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != checksum:
                    raise UserError(f"Changed file {rel}. Extract the verified ZIP into a new folder.")
            count += 1
        need(
            {
                "runtime/python.exe",
                "runtime/start.py",
                "runtime/freefall-windows.exe",
                "Freefall.exe",
                "runtime/models/whisper-small-quantized/encoder_model_quantized.onnx",
            }
            <= names,
            "The file list is incomplete. Extract the full ZIP.",
        )
        # Extra program files can override DLL imports. Ignore ordinary Explorer-created metadata.
        for p in root.rglob("*"):
            if (
                p.is_file()
                and p.relative_to(root).as_posix() not in names
                and p.suffix.lower()
                in {".dll", ".pyd", ".exe", ".pth", ".zip", ".py", ".pyc", ".pyw", ".ini", ".bat", ".cmd"}
            ):
                raise UserError("Unexpected program file in the installation. Extract into an empty folder.")
    except (ValueError, OSError, UnicodeError):
        raise UserError(
            "The package or checksum list is unreadable. Extract the entire ZIP into a new folder."
        ) from None
    return count


def reply(answer, stream):
    if stream:
        pieces = [
            ({"reasoning_content": 'open "unused"'}, None),
            ({"content": answer[:5]}, None),
            ({"content": answer[5:]}, None),
            ({}, "stop"),
        ]
        payload = "".join(
            "data: " + json.dumps({"choices": [{"index": 0, "delta": d, "finish_reason": f}]}) + "\r\n\r\n"
            for d, f in pieces
        )
        return "text/event-stream", (payload + "data: [DONE]\r\n\r\n").encode("utf-8")
    return "application/json", json.dumps(
        {"choices": [{"message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}]}
    ).encode()


class Loopback:
    """Ephemeral mock accepting only the generated token. No capture, real credentials or user config."""

    def __init__(self):
        self.key = secrets.token_hex(16)
        self.requests = []
        self.redirects = 0
        self.unauthenticated = 0
        self.failure = None
        self.cfg = None
        self.server = None

    async def __aenter__(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.cfg = Settings(
            url=f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/v1", model="offline-simulator"
        )
        return self

    async def __aexit__(self, *args):
        self.server.close()
        await self.server.wait_closed()

    def respond(self, path, headers, body):
        if path != "/v1/chat/completions":
            self.redirects += 1
            return 404, "application/json", b"{}", {}
        if headers.get("authorization") != "Bearer " + self.key:
            self.unauthenticated += 1
            return 401, "application/json", b'{"error":"discard this response"}', {}
        if body.get("test_redirect"):
            return 307, "application/json", b"{}", {"Location": self.cfg.url + "/outside"}
        self.requests.append(body)
        answer = (
            'click 500 500\ndone "Preview ready"'
            if body.get("stream")
            else 'say "Controls ready"\ndone "Checked"'
        )
        mime, data = reply(answer, body.get("stream"))
        return 200, mime, data, {}

    async def handle(self, reader, writer):
        try:
            async with asyncio.timeout(10):
                head = (await reader.readuntil(b"\r\n\r\n")).decode("latin1").split("\r\n")
                method, path, _ = head[0].split()
                headers = {k.lower(): v.strip() for h in head[1:] if ":" in h for k, v in [h.split(":", 1)]}
                length = int(headers["content-length"])
                if method != "POST" or not 0 < length < 4 * 1024 * 1024:
                    raise ValueError
                content = json.loads(await reader.readexactly(length))
                status, mime, data, extra = self.respond(path, headers, content)
                response = f"HTTP/1.1 {status} Test\r\nContent-Length: {len(data)}\r\nContent-Type: {mime}\r\nConnection: close\r\n"
                response += "".join(f"{k}: {v}\r\n" for k, v in extra.items()) + "\r\n"
                writer.write(response.encode("ascii") + data)
                await writer.drain()
        except Exception as e:
            self.failure = type(e).__name__
        finally:
            writer.close()


async def check_protocol(status, stop, transcript):
    if stop.is_set():
        raise UserError("Check cancelled.")
    r = await run(Settings(), "", Task(transcript, "notepad", simulated=True), stop=stop)
    need(
        r.verified
        and r.finished
        and r.frames
        and r.acknowledgements
        and r.commands[0].startswith("scroll ")
        and r.calls == 0,
        "The built-in command did not complete.",
    )
    status("PASS   Voice to preview, with zero model calls and a verified local client.")
    async with Loopback() as server:
        for vision in (True, False):
            cfg = replace(server.cfg, images=vision, streaming=vision)
            question = "Check the demo display" if vision else "Describe these controls"
            r = await run(cfg, server.key, Task(question, "notepad", simulated=True), stop=stop)
            need(not r.cancelled, "Check cancelled.")
            need(
                r.finished and r.verified and r.calls == 1 and r.frames and not r.errors and not r.denied,
                "The simulated task did not complete.",
            )
            payload = server.requests[-1]
            text = json.dumps(payload)
            need(
                payload["model"] == cfg.model
                and payload["stream"] is vision
                and question in text
                and "input_audio" not in text
                and server.key not in text
                and ("data:image/jpeg;base64," in text) == vision,
                "Unexpected model data in the simulation.",
            )
            if vision:
                need(
                    r.acknowledgements == 2 and r.commands == ["click 640 400 left", 'done "Preview ready"'],
                    "The client did not acknowledge the simulated click.",
                )
                status("PASS   Typed task, sample frame, streamed reply and simulated click.")
            else:
                need(
                    "Controls ready" in r.answers and r.commands == ['say "Controls ready"', 'done "Checked"'],
                    "The controls-only reply was incomplete.",
                )
                status("PASS   Controls-only task and JSON reply. No image or audio in the request.")
        for key, body, code in ((server.key, {"test_redirect": True}, 307), ("", {"test": True}, 401)):
            try:
                await Gateway(server.cfg, key).request(body)
            except ProviderError as e:
                need(e.status == code and "discard" not in str(e), "Unexpected gateway diagnostic.")
            else:
                raise UserError("An invalid server response was accepted.")
        need(
            len(server.requests) == 2
            and server.unauthenticated == 1
            and not server.redirects
            and not server.failure,
            "Unexpected connection while testing the model protocol.",
        )
        status("PASS   Redirect and invalid authorization refused.")


def offline_check(status=print, stop=None):
    stop = stop or threading.Event()
    t = time.monotonic()
    POLICY.install()

    def counters():
        return (POLICY.lookups, POLICY.external_attempts, POLICY.denied)

    before = counters()
    status(f"Freefall On-Prem {VERSION}   ·   Checking the local package…")
    count = check_files(stop)
    status(f"PASS   {count:,} files verified by SHA-256.")
    need(os.name == "nt", "Use the Windows edition for the full offline check.")
    for bad in (
        "https://192.0.2.1",
        "http://10.0.0.4",
        "https://169.254.169.254",
        "https://[2001:db8::7]",
        "https://demo@localhost",
    ):
        try:
            parse(Settings(url=bad))
        except UserError:
            continue
        raise UserError("Network validation failed.")
    status("PASS   Unsafe server addresses refused before connection.")
    audio_backend_check()
    status("Checking the two bundled voice samples on this CPU…")
    for name, words in (("scroll", "scroll down"), ("click", "click the search button")):
        if stop.is_set():
            raise UserError("Check cancelled.")
        text = sample(name)
        need(words in text.lower(), "The local speech check did not recognize a bundled sample.")
        if name == "scroll":
            transcript = text
    status("PASS   Microphone library loaded and both local Whisper samples recognized.")
    asyncio.run(check_protocol(status, stop, transcript))
    need(
        before == counters() and not POLICY.destinations and POLICY.host is None,
        "Unexpected Python network activity during simulation.",
    )
    status("PASS   No DNS lookups or external socket attempts observed by the Python guard.")
    return f"Offline check passed in {time.monotonic() - t:.1f} seconds. No real screen, microphone or server used."


def desktop_check(status, stop, mode="direct"):
    """Opt-in only. No model server. Exercise real Windows capture and input on a throwaway app."""
    import ctypes as ct
    import subprocess
    from ctypes import wintypes as w

    user = ct.WinDLL("user32")
    user.FindWindowW.argtypes = [w.LPCWSTR, w.LPCWSTR]
    user.FindWindowW.restype = w.HWND
    user.GetWindowThreadProcessId.argtypes = [w.HWND, ct.POINTER(w.DWORD)]

    def lookup():
        hwnd = user.FindWindowW("FreefallTestWindow", "Freefall desktop check")
        pid = w.DWORD()
        if hwnd:
            user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
        return pid.value

    name = "FreefallTestPad.exe"
    need(not lookup(), "An existing test window is open. Close it and try again.")
    status("Opening the temporary test window…")
    try:
        child = subprocess.Popen([str(RUNTIME / name), "--check-window"], cwd=str(RUNTIME))
    except OSError:
        raise UserError(
            "The temporary test program could not start. Check your Windows application policy."
        ) from None
    try:
        timeout = time.monotonic() + 10
        while not lookup() and child.poll() is None and not stop.is_set() and time.monotonic() < timeout:
            time.sleep(0.05)
        time.sleep(0.6)
        need(not stop.is_set(), "Check cancelled.")
        need(lookup() == child.pid and child.poll() is None, "Could not identify the temporary test window.")
        task = Task("type OfflineOK", name, "background", accepted=True)

        async def test_window():
            if mode == "direct":
                status("Testing direct input without taking screenshots or reading controls…")
                return await run(Settings(), "", task, status, stop)
            status(
                "Testing app images and input…"
                if mode == "images"
                else "Testing Windows accessibility and input without screenshots…"
            )
            async with Loopback() as server:
                cfg = replace(server.cfg, images=mode == "images")
                report = await run(cfg, server.key, task, status, stop)
                need(not server.requests and report.calls == 0, "The local input test must never call a model.")
                return report

        r = asyncio.run(test_window())
        need(
            r.verified and r.finished and r.frames and r.acknowledgements and r.calls == 0 and not r.cancelled,
            "Windows did not acknowledge the test command.",
        )
        try:
            code = child.wait(timeout=7)
        except subprocess.TimeoutExpired:
            raise UserError(
                "The test window did not receive the expected text. Check desktop permissions."
            ) from None
        need(code == 0, "The test window closed before the expected text arrived.")
        return "Desktop check passed. The temporary window verified the exact text."
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=5)
