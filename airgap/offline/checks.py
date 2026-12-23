"""Repeatable check of the actual extracted files, using loopback, simulated tasks and an isolated test window."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from freefall.providers.base import ProviderError

from . import ROOT, RUNTIME, VERSION, UserError
from .action_test import Speed, battery
from .gateway import Gateway
from .policy import COUNTS, Settings, parse
from .session import Task, run
from .timings import GOAL_MS, STAGES, amount, fits, ms
from .voice import audio_backend_check, sample


def need(result, message):
    if not result:
        raise UserError(message)


def check_files(stop, root=ROOT):
    manifest = root / "Info" / "files.sha256"
    count = 0
    names = set()
    folded = set()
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
                or not path.name
                or path.as_posix() != rel
                or rel.casefold() in folded
                or not re.fullmatch("[0-9a-f]{64}", checksum)
            ):
                raise ValueError
            names.add(rel)
            folded.add(rel.casefold())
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
                "runtime/benchmark_cases/everyday.jsonl",
                "runtime/benchmark_cases/home.jsonl",
                "runtime/benchmark_cases/workday.jsonl",
                "runtime/benchmark_cases/opus.jsonl",
                "Info/Windows practice.html",
                "runtime/start.py",
                "runtime/freefall-windows.exe",
                "Nova.exe",
                "runtime/FreefallControls.exe",
                "runtime/FreefallTestPad.exe",
                "runtime/brain/commands.bin",
                "runtime/brain/e5.onnx",
                "runtime/brain/tokenizer.json",
                "runtime/brain/detect.onnx",
                "runtime/brain/read.onnx",
                "runtime/brain/read-he.onnx",
                "runtime/brain/alphabet-he.txt",
                "runtime/brain/alphabet.txt",
                "runtime/scroll.wav",
                "runtime/click.wav",
                "runtime/samples/minutes-en.wav",
                "runtime/samples/minutes-he.wav",
                "runtime/samples/minutes-mixed.wav",
                "runtime/samples/scroll-en.wav",
                "runtime/samples/scroll-he-2.wav",
                "runtime/samples/scroll-he.wav",
                "runtime/models/stream/he/encoder.int8.onnx",
                "runtime/models/stream/en/encoder.int8.onnx",
                "runtime/models/whisper-small-quantized/encoder_model_quantized.onnx",
            }
            <= names,
            "The file list is incomplete. Extract the full ZIP.",
        )
        # Also catch data left over from a previous release. A file manifest
        # detects accidental changes, not replacement of the manifest itself.
        for directory, folders, files in root.walk():
            if stop.is_set():
                raise UserError("Check cancelled.")
            for leaf in folders + files:
                item = directory / leaf
                if item.is_symlink() or item.is_junction():
                    raise UserError("Unexpected link in the installation. Use a clean local folder.")
            for leaf in files:
                rel = (directory / leaf).relative_to(root).as_posix()
                if rel in names or rel == "Info/files.sha256" or leaf.casefold() in {"thumbs.db", ".ds_store"}:
                    continue
                raise UserError(
                    f"Unexpected program file {rel}. Extract Nova into an empty folder and keep your old copy separate."
                )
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
            url=f"http://127.0.0.1:{self.server.sockets[0].getsockname()[1]}/v1",
            model="offline-simulator",
            images=True,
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
        and r.preview
        and not (r.cancelled or r.denied or r.errors or r.pending or r.input_sent)
        and r.acknowledgements == 1
        # One downward scroll on the fake client's fixed 1280 × 800 fixture.
        and r.commands == ["scroll 640 400 0 360"]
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
                r.finished
                and r.verified
                and r.calls == 1
                and r.frames
                and r.preview
                and not (r.denied or r.errors or r.pending or r.input_sent)
                and r.acknowledgements == 2,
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
                    r.commands == ["click 640 400 left", 'done "Preview ready"'],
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


@dataclass(frozen=True)
class OfflineReport:
    elapsed: float
    speed: Speed
    with_model: Speed | None = None
    server_failed: bool = False

    def timings(self):
        """Tabular values for the clipboard. No filesystem, request or credential data."""
        headers = [
            "version",
            "profile",
            "run",
            "outcome",
            "elapsed_ms",
            "target_ms",
            "under_target",
            *(k + "_ms" for k in STAGES),
            "model_request_ms",
            "load_ms",
            "during_speech_ms",
            "e5_full_ms",
            "e5_overlap_ms",
            "sample_language",
            "endpoint",
        ]
        lines = ["\t".join(headers)]
        for speed in (self.speed, self.with_model):
            if speed is None:
                continue
            series = list(enumerate(speed.rows, 1))
            if speed.warmup is not None:
                series.insert(0, (0, speed.warmup))
            for index, r in series:
                stages = dict(r.stages)
                details = dict(r.extra)
                row = [
                    VERSION,
                    r.profile,
                    index,
                    r.outcome,
                    f"{r.full:.6f}",
                    GOAL_MS if index and r.scorable else "",
                    int(fits(r.full, GOAL_MS, total=True)) if index and r.scorable else "",
                    *(round(stages[k], 6) if k in stages else "" for k in STAGES),
                    *(
                        details.get(k, "")
                        for k in ("body", "warm", "overlap", "inference_total", "inference_overlap")
                    ),
                    r.sample,
                    ("standard" if r.profile == "standard_scroll" else "fast_scroll") if index else "",
                ]
                lines.append("\t".join(map(str, row)))
        return "\n".join(lines)

    def __str__(self):
        if self.server_failed:
            return (
                "Local checks passed. "
                + self.speed.label
                + " speed target "
                + ("met." if self.speed.passed else "missed.")
                + " Server test failed. No server score. Check Connection and retry."
            )
        result = f"Offline check passed in {self.elapsed:.1f} seconds. No microphone or screen capture used. "
        result += (
            self.speed.label + ". " + ("Speed target met." if self.speed.passed else "Speed target missed.")
        )
        if self.with_model is None:
            return result + " Saved server not tested."
        return result + (
            " Saved server met target." if self.with_model.passed else " Saved server missed target."
        )


def offline_check(status=print, stop=None, post=lambda row: None, *, server=None):
    stop = stop or threading.Event()
    t = time.monotonic()
    COUNTS.install()

    def counters():
        return (COUNTS.lookups, COUNTS.external_attempts)

    before = counters()
    status(f"Nova {VERSION}   ·   Checking the local package…")
    count = check_files(stop)
    status(f"PASS   {count:,} files verified by SHA-256.")
    need(os.name == "nt", "Use the Windows edition for the full offline check.")
    from .acceptance import run as evaluate_commands
    from .replies import clip
    from .spoken_text import PROMPTS

    for lang in ("en", "he"):
        for key in PROMPTS:
            clip(key, lang)
    status(f"PASS   {len(PROMPTS) * 2} offline voice clips read. Nothing was played.")
    report = evaluate_commands(stop)
    need(not report.failures, "Unexpected command result. " + report.describe())
    status("PASS   " + report.describe())
    for bad in (
        "ftp://example.test",
        "http://10.0.0.4",
        "https://not a host",
        "https://[2001:db8::7]:0",
        "https://demo@localhost",
    ):
        try:
            parse(Settings(url=bad))
        except UserError:
            continue
        raise UserError("Network validation failed.")
    status("PASS   URL format and HTTP consent validated.")
    audio_backend_check()
    status("Checking the two bundled voice samples on this CPU…")
    for name, words in (("scroll", "scroll down"), ("click", "click the search button")):
        if stop.is_set():
            raise UserError("Check cancelled.")
        started = time.perf_counter()
        text = sample(name)
        status(
            f"Whisper dictation   ·   {name} sample   ·   {amount(ms(time.perf_counter() - started))} including setup"
        )
        need(words in text.lower(), "The local speech check did not recognize a bundled sample.")
        if name == "scroll":
            transcript = text
    status("PASS   Microphone library loaded and both local Whisper samples recognized.")
    from freefall.audio.sources import read_wav

    from .listener import Decoder, choose
    from .stream_asr import models
    from .voice_commands import Command

    status("Warming English and Hebrew desktop speech…")
    started = time.perf_counter()
    en, he = models("")
    status(f"Desktop speech ready   ·   {amount(ms(time.perf_counter() - started))} including warm-up")
    need(he.lang == "he" and en.lang == "en", "Missing streaming voice model.")
    for model, sample_id in ((en, "scroll-en"), (he, "scroll-he"), (he, "scroll-he-2")):
        audio, hz = read_wav(RUNTIME / "samples" / (sample_id + ".wav"))
        decoder = Decoder([model], None)
        decoder.add(bytes(hz // 2) + audio, hz)
        need(
            choose(decoder.finish(260), True)[0] == Command("scroll", "down"),
            f"The {model.lang.upper()} wake word or scroll command was not recognized.",
        )
    status("PASS   English and Hebrew wake words and scroll commands matched.")
    from .meeting_audio import from_wav

    for filename, language, expected in (
        ("minutes-en", "en", ("review", "thursday")),
        ("minutes-he", "he", ("ישיבה", "שני", "בבוקר")),
        ("minutes-mixed", "he", ("דנה", "api", "חמישי")),
    ):
        if stop.is_set():
            raise UserError("Check cancelled.")
        lines = []
        result = from_wav(
            RUNTIME / "samples" / (filename + ".wav"),
            stop,
            lambda k, v, lines=lines: lines.append(v) if k == "line" else None,
            language,
        )
        need(
            result.segments == 1 and not result.gaps and all(t in " ".join(lines).casefold() for t in expected),
            f"The bundled {filename} meeting sample did not match. Check the voice models.",
        )
    status(
        "PASS   Key words recognized in English, Hebrew and mixed meeting samples. No microphone or server used."
    )
    asyncio.run(check_protocol(status, stop, transcript))
    need(before == counters(), "Unexpected Python network activity during simulation.")
    from .sight import sample_check

    status("Reading a generated button on this PC. No desktop capture.")
    sample_check(status)
    status(
        "Measuring 20 Fast scroll replays with local E5. No microphone or server. Standard listening waits longer for corrections."
    )
    speed = battery(stop, post, status, fast_scroll=True)
    need(
        before == counters(),
        "Unexpected Python network activity during the speed test.",
    )
    status("PASS   Local phase: no external connections or name lookups observed by the Python diagnostic.")
    return _finish_check(t, speed, stop, post, status, server)


def _finish_check(started, speed, stop, post, status, server):
    """Keep the completed local series independent of the optional server phase."""
    with_model = None
    if server is not None:
        status("Starting the separate server phase. Measuring audio → configured model → scroll repaint.")
        try:
            with_model = battery(stop, post, status, server=server, fast_scroll=True)
        except Exception:
            if stop.is_set():
                raise UserError("Check cancelled.") from None
            # Transport exceptions can contain URLs, headers or response text.
            # Never put those in the report or treat partial trials as a score.
            return OfflineReport(time.monotonic() - started, speed, server_failed=True)
    return OfflineReport(time.monotonic() - started, speed, with_model)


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
            r.verified
            and r.finished
            and r.frames
            and r.input_sent
            and not (r.preview or r.pending or r.cancelled or r.denied or r.errors)
            and r.commands == ['type "OfflineOK"']
            and r.acknowledgements == 1
            and r.calls == 0,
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
