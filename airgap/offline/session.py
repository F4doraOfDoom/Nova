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

from . import RUNTIME, UserError, windows
from .gateway import Gateway
from .observations import MAX_TURNS, Observations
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
    bound: object = None

    def validate(self, cfg):
        if self.bound is not None and not all(
            type(value) is int and value > 0
            for value in (getattr(self.bound, key, None) for key in ("hwnd", "pid", "created"))
        ):
            raise UserError("Select a valid window before approval.")
        if self.mode == "drive" and (not self.bound or not self.accepted or self.simulated):
            raise UserError("Foreground actions require a selected window and explicit approval.")
        if self.mode not in ("dry-run", "background", "drive"):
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
        if windows.app_name(self.app) in windows.EXCLUDED:
            raise UserError("This app cannot be targeted. Choose the executable of the intended app.")
        if self.simulated and self.mode != "dry-run":
            raise UserError("The demonstration is preview-only.")
        intent = instant.match(self.text, platform="windows", app=self.app)
        if intent and intent.kind == "press" and len(intent.keys) > 1:
            from .gateway import permitted_chord

            chord = "+".join(intent.keys)
            if not permitted_chord(chord):
                raise UserError(
                    "Use a supported app shortcut such as Ctrl+Z, Ctrl+Y, Ctrl+S, Ctrl+A or Ctrl+F."
                )
            if self.mode == "background":
                raise UserError(
                    "Select Foreground for keyboard shortcuts. Nova will ask before switching focus."
                )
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
    preview: bool = False
    input_sent: bool = False
    pending: dict[str, bool] = field(default_factory=dict, repr=False)
    observed: int = 0
    observations: Observations | None = field(default=None, repr=False)

    @property
    def result_label(self):
        if self.preview:
            return "Preview complete"
        if any(self.pending.values()):
            return "Input not acknowledged · check the result"
        if self.input_sent:
            return "App changed · check the result" if self.observed else "Input accepted · result unverified"
        return "Model replied · no input sent" if self.calls else "No input sent"


class LocalChannel:
    """Constrain the native protocol to one task. Keep Freefall's owner proof and safety gate intact."""

    def __init__(self, ws, task, report, status, stop, meter=None, check_target=None):
        self.check_target = check_target
        self.meter = meter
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
        if self.task.mode == "drive" and (
            not self.task.bound or not self.task.accepted or data.get("drive_consent") is not True
        ):
            raise ValueError("Foreground consent missing.")
        data.update(
            confirmations=True,
            drive_consent=self.task.mode == "drive",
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
                if self.report.observations:
                    self.report.observations.frame(raw)
                continue
            obj = json.loads(raw)
            kind, data = obj["type"], obj["data"]
            if kind not in ALLOWED:
                raise ValueError("Unknown client message")
            if kind == "input.text.append":
                if data.get("text") != MARKER or self.used or self.stop.is_set():
                    raise ValueError("Invalid task")
                self.used = True
                if self.meter and self.meter.active == "observe" and not self.meter.profile == "app":
                    self.meter.enter("check")
                obj["data"] = {"text": self.task.text}
                raw = json.dumps(obj, ensure_ascii=False)
            if kind == "computer.command.results":
                for result in data.get("results", []):
                    is_input = self.report.pending.pop(result.get("cmd_id"), None)
                    if is_input is None:
                        continue
                    if result.get("ok") is True:
                        self.report.input_sent |= is_input
                        self.report.acknowledgements += 1
                        if self.meter and self.meter.active == "dispatch":
                            self.meter.finish("preview" if self.task.mode == "dry-run" else "client")
                    else:
                        self.report.errors.append(str(result.get("error") or "App refused an action.")[:220])
            if kind == "confirm.reply" and data.get("approved"):
                raise ValueError("Approval by the unattended client is not permitted")
            yield raw
            if self.report.observations:
                self.report.observations.message(kind, data)

    async def send(self, raw):
        if not isinstance(raw, str):
            raise ValueError("Unexpected binary output")
        obj = json.loads(raw)
        data, kind = obj["data"], obj["type"]
        r = self.report
        if kind == "session.created":
            if self.meter:
                self.meter.enter("observe")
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
                if r.errors and not line.startswith("release "):
                    await self.inner.close(1008, "client refused a previous action")
                    raise UserError("A previous input was refused. Session stopped.")
                verb = line.partition(" ")[0]
                is_input = self.task.mode != "dry-run" and verb not in {"say", "done", "wait", "release"}
                try:
                    if r.observations:
                        await r.observations.dispatch(action)
                    if is_input and self.check_target:
                        self.check_target()
                except UserError as e:
                    r.errors.append(str(e))
                    await self.inner.close(1008, "input verification stopped")
                    raise
                if self.stop.is_set() and verb != "release":
                    raise ValueError("Stopped")
                r.pending[action["cmd_id"]] = is_input
                r.commands.append(line)
                if not line.startswith(("say ", "done ")):
                    if self.meter:
                        self.meter.enter("dispatch")
                    self.status(("Preview   " if self.task.mode == "dry-run" else "Action   ") + line[:240])
        elif kind == "computer.safety.finished" and data.get("outcome") == "block":
            r.denied = True
            self.status("Blocked by the local safety check.")
        elif kind == "confirm.request":
            r.denied = True
            self.status("A step needs confirmation. Finish that step manually.")
        elif kind == "say":
            if self.meter:
                self.meter.finish("answer")
            answer = str(data.get("text", ""))[:2000]
            r.answers.append(answer)
            self.status(answer)
        elif kind == "task.updated" and data.get("origin") == "user":
            r.stopped = data.get("state") == "stopped"
            if data.get("state") == "done":
                r.finished = True
                notes = data.get("notes") or []
                if notes and r.input_sent and r.observations and r.observations.observed:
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
        max_tokens=provider.cfg.max_tokens,
        max_seconds=180,
        max_turns=MAX_TURNS,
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


def verify_target(task, bound):
    """Check the original selection, never adopt a replacement by app name."""
    if task.mode == "background" and (not bound or windows.select_window(task.app) != bound):
        raise UserError("The selected background window changed. Repeat the request.")
    if task.mode == "drive":
        windows.ensure_foreground(bound)


def launch_env(token, url, settings, task, bound):
    env = client_env(token, url, settings)
    verify_target(task, bound)
    if task.mode in ("drive", "background"):
        name = "NOVA_FOREGROUND" if task.mode == "drive" else "NOVA_BACKGROUND"
        env[name] = f"{bound.hwnd}:{bound.pid}:{bound.created}"
    return env


def client_failure(stderr):
    message = stderr.decode("utf-8", "replace").strip()
    if "nova_binding_changed" in message:
        return "The approved window changed or is unavailable. Select the window again."
    if "nova_focus_changed" in message:
        return "The selected window lost focus. Check the app before starting a new request."
    if "foreign exceptions" in message or "fatal runtime error" in message:
        return "The Windows client stopped during an action. Inspect any dialog before continuing. Nova did not retry."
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


async def run(
    cfg: Settings,
    key: str,
    task: Task,
    status=lambda s: None,
    stop=None,
    *,
    review=None,
    meter=None,
    select_canvas=None,
):
    task.validate(cfg)
    client = CLIENT if cfg.url and cfg.images else CONTROLS
    if not client.is_file():
        raise UserError("The desktop client is missing. Extract the complete ZIP and run Offline check.")
    if os.name != "nt":
        raise UserError("Desktop actions require the Windows edition.")
    # Legacy Offline check supplies only an app name. Require a single
    # matching window and keep that identity for the entire background run.
    bound = task.bound
    if task.mode == "background" and bound is None:
        bound = windows.select_window(task.app)
    if task.mode == "drive":
        from . import voice_win

        windows.ensure_foreground(bound)
        if windows.app_name(voice_win.executable(bound)) != windows.app_name(task.app):
            raise UserError("The approved window does not belong to the selected app.")

    def check_target():
        verify_target(task, bound)

    stop = stop or threading.Event()
    provider = Gateway(cfg, key)
    provider.mode = task.mode
    provider.meter = meter
    provider.status = status
    token = secrets.token_hex(32)
    hub = Hub(config_for(provider), owner_token=token)
    report = Report(preview=task.mode == "dry-run")

    async def choose_canvas(jpeg):
        if not select_canvas or stop.is_set():
            return None
        if meter:
            meter.enter("review")
        try:
            rect = await select_canvas(jpeg)
            if stop.is_set() or not rect:
                return None
            if task.mode == "drive":
                windows.ensure_foreground(task.bound, allow_activation=True)
            return rect
        finally:
            if meter:
                meter.enter("check")

    if cfg.url and not task.simulated and not report.preview and task.route(cfg).url:
        report.observations = provider.observations = Observations(task, cfg.images, status, choose_canvas)

    async def review_once(summary, reason):
        if task.simulated or task.mode not in ("background", "drive") or stop.is_set() or not review:
            report.denied = True
            return False
        if meter:
            meter.enter("review")
        approved = await review(task.app, summary, reason)
        if meter:
            meter.enter("check")
        if stop.is_set() or approved is not True:
            report.denied = True
            return False
        if task.mode == "drive":
            windows.ensure_foreground(task.bound, allow_activation=True)
        return True

    provider.reviewer = review_once

    async def handle(ws):
        await hub.websocket(LocalChannel(ws, task, report, status, stop, meter, check_target))

    async with (
        provider,
        listen(
            handle,
            "127.0.0.1",
            0,
            max_size=8 << 20,
            origins=[None],
            logger=ws_logger(),
            close_timeout=2,
            open_timeout=5,
            compression=None,
        ) as server,
    ):
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/session"
        if stop.is_set():
            report.cancelled = True
            return report
        env = launch_env(token, url, cfg, task, bound)
        try:
            proc = await asyncio.create_subprocess_exec(
                *task.args(url, client),
                cwd=str(RUNTIME),
                env=env,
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
    problem = ""
    if report.observations:
        problem = report.observations.problem
        report.observed = report.observations.observed
        if report.observations.pending or report.observations.quiet:
            report.observed = 0
        # No frame or canvas bytes should escape in the returned report.
        report.observations = provider.observations = None
    if not report.input_sent or not report.observed or any(report.pending.values()):
        report.summary = ""
    if report.cancelled or b"stopped: Esc pressed twice" in stdout:
        report.cancelled = True
        return report
    if problem:
        raise UserError(problem)
    if report.denied:
        raise UserError("A step was declined or blocked. Review the target app before continuing.")
    if report.errors:
        raise UserError(report.errors[-1])
    if proc.returncode:
        raise UserError(client_failure(stderr))
    if not report.verified or b"brain verified:" not in stdout:
        raise UserError("The desktop client could not verify its local session.")
    if any(report.pending.values()):
        raise UserError("Input was not acknowledged. Check the result before retrying.")
    if not report.frames or report.stopped or not report.finished:
        raise UserError("The session stopped before completion. Check that the target window remains visible.")
    return report
