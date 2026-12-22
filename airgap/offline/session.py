"""Own one Freefall Hub and one native Windows client for each explicitly approved request."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import subprocess
import threading
from dataclasses import dataclass, field

from freefall import instant
from freefall.config import Config
from freefall.server import Hub, listen, ws_logger

from . import RUNTIME, UserError
from .gateway import Gateway
from .policy import Settings, parse

CLIENT = RUNTIME / "freefall-windows.exe"
CONTROLS = RUNTIME / "FreefallControls.exe"
# Only the launcher holds the request. A marker, never the user's text, appears on the command line.
MARKER = "Request from Freefall"
ALLOWED = {
    "input.text.append",
    "computer.command.results",
    "computer.input.nack",
    "confirm.reply",
    "client.state",
    "media.frame.meta",
    "ax.result",
    "ax.elements",
    "task.dismiss",
    "task.finish",
}


@dataclass(frozen=True)
class Task:
    text: str
    app: str
    mode: str = "dry-run"
    simulated: bool = False
    accepted: bool = False

    def validate(self, cfg):
        if self.mode not in ("dry-run", "background"):
            raise UserError("Choose Preview or Run in app.")
        if not self.simulated and not self.accepted:
            raise UserError("Confirm the destination and app before sharing.")
        if not self.text.strip() or len(self.text) > 2000 or "\0" in self.text:
            raise UserError("Enter a request up to 2,000 characters.")
        if self.app and (
            len(self.app) > 160
            or self.app.startswith("-")
            or not self.app.isprintable()
            or any(v in self.app for v in '\\/:*?"<>|')
            or self.app.strip() != self.app
        ):
            raise UserError("Choose a running app or enter its executable name, for example notepad.exe.")
        if not self.app:
            raise UserError("Select a running app first.")
        if self.app.lower().removesuffix(".exe") in (
            "freefall",
            "freefall-windows",
            "freefallcontrols",
            "pythonw",
            "windowsterminal",
            "applicationframehost",
        ):
            raise UserError("This app cannot be targeted. Choose the executable of the intended app.")
        if self.simulated and self.mode != "dry-run":
            raise UserError("The demonstration is preview-only.")
        intent = instant.match(self.text, platform="windows", app=self.app)
        if intent and intent.kind == "open":
            raise UserError("Open the target yourself. This edition cannot open links or start other apps.")
        if cfg.url:
            parse(cfg)
        else:
            if not intent or intent.kind == "repeat":
                raise UserError(
                    "Connect your internal model for this task. Built-in requests such as “scroll down” work without it."
                )

    def route(self, cfg):
        """Recognized commands never need to inspect controls or pixels, even with a saved endpoint."""
        self.validate(cfg)
        intent = instant.match(self.text, platform="windows", app=self.app)
        if intent and intent.kind in ("type", "scroll", "press"):
            return Settings(images=False, language=cfg.language)
        return cfg

    def args(self, url, client=CLIENT):
        args = [str(client), "--brain", url, "--seconds", "200", "--mode", self.mode, "--text", MARKER]
        if self.app:
            args.extend(["--private", self.app])
        if self.simulated:
            args.append("--fake")
        elif self.accepted:
            # The GUI has just named the target app, destination, data and action mode and obtained consent.
            # Client --yes covers first-frame disclosure only. Additional requests use the GUI.
            args.append("--yes")
        return args


@dataclass
class Report:
    verified: bool = False
    frames: int = 0
    finished: bool = False
    stopped: bool = False
    cancelled: bool = False
    commands: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    answers: list = field(default_factory=list)
    acknowledgements: int = 0
    denied: bool = False
    calls: int = 0
    summary: str = ""


class LocalChannel:
    """Constrain the native protocol to one task. Keep Freefall's owner proof and safety gate intact."""

    def __init__(self, ws, task, report, status, stop):
        self.inner = ws
        self.request = ws.request
        self.task = task
        self.report = report
        self.status = status
        self.stop = stop
        self.used = False

    async def close(self, *args):
        return await self.inner.close(*args)

    async def recv(self):
        raw = await self.inner.recv()
        if not isinstance(raw, str):
            raise ValueError("Expected handshake")
        first = json.loads(raw)
        data = first["data"]
        if (
            first["type"] != "session.create"
            or data.get("platform") != "windows"
            or (data.get("target_app") or "") != self.task.app
            or data.get("mode") != self.task.mode
        ):
            raise ValueError("Session mismatch")
        data.update(
            confirmations=True,
            drive_consent=False,
            app_notes=False,
            modes=[self.task.mode],
            capture="app" if self.task.app else "screen",
        )
        return json.dumps(first)

    async def __aiter__(self):
        async for raw in self.inner:
            if isinstance(raw, bytes):
                if raw[:1] != b"\x01":
                    raise ValueError("Only desktop frames are allowed")
                self.report.frames += 1
                yield raw
                continue
            obj = json.loads(raw)
            kind, data = obj["type"], obj["data"]
            if kind not in ALLOWED:
                raise ValueError("Unknown client message")
            if kind == "input.text.append":
                if data.get("text") != MARKER or self.used or self.stop.is_set():
                    raise ValueError("Invalid task")
                self.used = True
                obj["data"] = {"text": self.task.text}
                raw = json.dumps(obj, ensure_ascii=False)
            if kind == "computer.command.results":
                for result in data.get("results", []):
                    if result.get("ok") is True:
                        self.report.acknowledgements += 1
                    else:
                        self.report.errors.append(str(result.get("error") or "App refused an action.")[:220])
            if kind == "confirm.reply" and data.get("approved"):
                raise ValueError("Approval by the unattended client is not permitted")
            yield raw

    async def send(self, raw):
        if not isinstance(raw, str):
            raise ValueError("Unexpected binary output")
        obj = json.loads(raw)
        data, kind = obj["data"], obj["type"]
        r = self.report
        if kind == "session.created":
            r.verified = (
                bool(data.get("owner_proof")) and data.get("decider") == "local" and data.get("stt") == "off"
            )
            if not r.verified:
                raise ValueError("Local authentication failed.")
        if kind == "computer.commands":
            for action in data.get("cmds", []):
                if action.get("mode") != self.task.mode:
                    raise ValueError("Mode changed")
                line = str(action.get("line", ""))
                if line.strip().lower().startswith(("open ", "copy ")):
                    r.denied = True
                    raise ValueError("Changing the target or using the clipboard is disabled")
                if self.stop.is_set() and not line.startswith("release "):
                    raise ValueError("Stopped")
                r.commands.append(line)
                if not line.startswith(("say ", "done ")):
                    self.status(("Preview   " if self.task.mode == "dry-run" else "Action   ") + line[:240])
        elif kind == "computer.safety.finished" and data.get("outcome") == "block":
            r.denied = True
            self.status("Blocked by the local safety check.")
        elif kind == "confirm.request":
            r.denied = True
            self.status("A step needs confirmation. Finish that step manually.")
        elif kind == "say":
            answer = str(data.get("text", ""))[:2000]
            r.answers.append(answer)
            self.status(answer)
        elif kind == "task.updated" and data.get("origin") == "user":
            r.stopped = data.get("state") == "stopped"
            if data.get("state") == "done":
                r.finished = True
                notes = data.get("notes") or []
                if notes:
                    note = notes[-1]
                    if isinstance(note, dict):
                        note = note.get("text", "")
                    if isinstance(note, str):
                        r.summary = note[:1400]
        elif kind == "error":
            r.errors.append(str(data.get("message", "The session failed."))[:500])
        await self.inner.send(raw)


def config_for(provider):
    cfg = Config(
        provider=provider.name,
        decider="local",
        stt="off",
        live_provider="",
        grounder="",
        pointer="",
        dry_run=True,
        drive_allowed=False,
        confirmations=True,
        risk_check="mutating",
        stt_early="off",
        app_notes=False,
        log_sessions=False,
        base_urls={},
        key_envs={},
        max_tokens=2048,
        max_seconds=180,
        coordinate_space="norm1000",
        frames_per_turn=1,
        stt_language=provider.cfg.language,
    )
    cfg.onprem = provider
    if provider.cfg.url:
        cfg.base_urls["openai-compatible"] = parse(provider.cfg).url.removesuffix("/chat/completions")
    return cfg


def client_env(token, url, settings):
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "SYSTEMROOT",
            "COMSPEC",
            "WINDIR",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "SYSTEMDRIVE",
            "TEMP",
            "TMP",
            "PROGRAMDATA",
            "PROGRAMFILES",
            "PROGRAMFILES(X86)",
            "PUBLIC",
            "LANG",
            "PATHEXT",
            "PROCESSOR_ARCHITECTURE",
            "NUMBER_OF_PROCESSORS",
            "USERNAME",
            "HOMEDRIVE",
            "HOMEPATH",
        }
    }
    if os.name == "nt":
        env["PATH"] = os.path.join(os.environ["SystemRoot"], "System32")
    if not settings.url:
        env["FREEFALL_DIRECT_INPUT_ONLY"] = "1"
    env.update(
        FREEFALL_OWNER_TOKEN=token,
        FREEFALL_OWNER_BRAIN=url,
        FREEFALL_OPENAI_COMPATIBLE_BASE_URL=parse(settings).url if settings.url else "http://127.0.0.1",
    )
    return env


def client_failure(stderr):
    message = stderr.decode("utf-8", "replace").strip()
    if "uia:" in message.lower():
        return "Windows UI Automation is unavailable in this session. Use a supported, unlocked Windows desktop or a built-in command."
    if "windows.graphics.capture" in message.lower() or "d3d11" in message.lower():
        return "Windows Graphics Capture is unavailable. Use a signed-in desktop with a display driver, or choose app controls only in Connection."
    if "no visible window" in message.lower():
        return "No visible target window. Open or restore the app, check its .exe name and refresh the list."
    # Some errors include all open window titles. Never reproduce that list.
    return (
        message.split("Windows considered")[0].split("\n")[0][:430]
        or "Windows could not start the desktop client. Re-extract the full ZIP and run Offline check."
    )


async def run(cfg: Settings, key: str, task: Task, status=lambda s: None, stop=None, *, review=None):
    task.validate(cfg)
    client = CLIENT if cfg.url and cfg.images else CONTROLS
    if not client.is_file():
        raise UserError("The desktop client is missing. Extract the complete ZIP and run Offline check.")
    if os.name != "nt":
        raise UserError("Desktop actions require the Windows edition.")
    stop = stop or threading.Event()
    provider = Gateway(cfg, key)
    token = secrets.token_hex(32)
    hub = Hub(config_for(provider), owner_token=token)
    report = Report()

    async def review_once(summary, reason):
        if task.simulated or task.mode != "background" or stop.is_set() or not review:
            report.denied = True
            return False
        approved = await review(task.app, summary, reason)
        if stop.is_set() or approved is not True:
            report.denied = True
            return False
        return True

    provider.reviewer = review_once

    async def handle(ws):
        await hub.websocket(LocalChannel(ws, task, report, status, stop))

    async with listen(
        handle,
        "127.0.0.1",
        0,
        max_size=8 << 20,
        origins=[None],
        logger=ws_logger(),
        close_timeout=2,
        open_timeout=5,
        compression=None,
    ) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/session"
        if stop.is_set():
            report.cancelled = True
            return report
        try:
            proc = await asyncio.create_subprocess_exec(
                *task.args(url, client),
                cwd=str(RUNTIME),
                env=client_env(token, url, cfg),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError:
            raise UserError(
                "Windows could not start the bundled client. Check application policy and run Offline check."
            ) from None
        output = asyncio.create_task(proc.communicate())
        try:
            deadline = asyncio.get_running_loop().time() + 220
            while not output.done():
                await asyncio.wait({output}, timeout=0.08)
                if stop.is_set() or asyncio.get_running_loop().time() > deadline:
                    report.cancelled = True
                    for s in list(hub.sessions):
                        with contextlib.suppress(Exception):
                            await asyncio.wait_for(s.stop(), 1.25)
                    server.close()
                    await asyncio.wait({output}, timeout=2.5)
                    break
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
            try:
                stdout, stderr = await asyncio.wait_for(asyncio.shield(output), 4)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
                raise UserError("Stopped a desktop client that did not respond.") from None
    report.calls = provider.calls
    if report.cancelled or b"stopped: Esc pressed twice" in stdout:
        report.cancelled = True
        return report
    if report.denied:
        raise UserError("A step was declined or blocked. Review the target app before continuing.")
    if report.errors:
        raise UserError(report.errors[-1])
    if proc.returncode:
        raise UserError(client_failure(stderr))
    if not report.verified or b"brain verified:" not in stdout:
        raise UserError("The desktop client could not verify its local session.")
    if not report.frames or report.stopped or not report.finished:
        raise UserError("The session stopped before completion. Check that the target window remains visible.")
    return report
