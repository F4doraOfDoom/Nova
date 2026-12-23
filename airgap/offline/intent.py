"""Opt-in short command classification. The model can select one fixed proposal, never approve it."""

from __future__ import annotations

import asyncio
import re
import threading

from freefall.providers.base import ProviderError
from freefall.types import Message

from . import UserError
from .gateway import Gateway, make_payload
from .timings import Timeline
from .voice_commands import Command

CHOICES = (
    "none",
    "scroll down",
    "scroll up",
    "switch windows",
    "show desktop",
    "start menu",
    "file explorer",
    "next tab",
    "previous tab",
    "page down",
    "page up",
    "maximize",
    "minimize",
    "tab",
    "back tab",
    "escape",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "back",
    "forward",
    "find",
)
HEBREW = (
    "אחר",
    "גלול למטה",
    "גלול למעלה",
    "החלף חלון",
    "הצג שולחן עבודה",
    "פתח תפריט התחלה",
    "סייר הקבצים",
    "לשונית הבאה",
    "לשונית קודמת",
    "עמוד למטה",
    "עמוד למעלה",
    "הגדל חלון",
    "מזער חלון",
    "טאב",
    "חזרה טאב",
    "אסקייפ",
    "למעלה",
    "למטה",
    "שמאלה",
    "ימינה",
    "התחלה",
    "סוף",
    "אחורה",
    "קדימה",
    "חפש",
)
PROMPT = (
    "Output the number only for one command. For negated, unsupported, ambiguous or multiple actions, return 0.\n"
    + "\n".join(f"{he} / {name} -> {i}" for i, (name, he) in enumerate(zip(CHOICES, HEBREW, strict=True)))
)
SAMPLE = "I want to scroll down the page."
CHECKS = (
    (SAMPLE, Command("scroll", "down")),
    ("גלול למעלה", Command("scroll", "up")),
    ("Show the desktop.", Command("key", "show desktop")),
    ("Do not scroll down.", None),
)
DISABLED = "Model warm-up failed. Ask is off for this session. Local commands still work. Check Connection."


async def _classify(gateway, text, meter):
    """Only the exact refusal code is a valid no-action response."""
    if not gateway.cfg.url:
        raise UserError("Configure the model in Connection first.")
    payload = make_payload(
        gateway.cfg, [Message("system", PROMPT), Message("user", text)], choices=len(CHOICES)
    )
    gateway.meter = meter
    try:
        answer = await gateway.request(payload)
    except ProviderError as exc:
        raise UserError(str(exc)) from None
    finally:
        gateway.meter = None
    if answer == "0":
        return None
    if not isinstance(answer, str) or not re.fullmatch("[1-9][0-9]?", answer) or int(answer) >= len(CHOICES):
        raise UserError("Expected one command number from the model. No Windows input sent.")
    choice = CHOICES[int(answer)]
    if choice.startswith("scroll "):
        return Command("scroll", choice.split()[1])
    return Command("key", choice)


async def propose(gateway, text, meter):
    command = await _classify(gateway, text, meter)
    if command is None:
        raise UserError("No single supported command. Try a direct command, such as “scroll down”.")
    return command


async def cancelled_call(coro, stop):
    task = asyncio.create_task(coro)
    try:
        while not task.done():
            if stop.is_set():
                raise UserError("Cancelled.")
            await asyncio.wait({task}, timeout=0.04)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def prime(gateway, stop, post):
    """Open the approved connection using a different, generated command. Never send input."""
    meter = Timeline("warm_model", "route", post)
    try:
        if stop.is_set():
            raise UserError("Cancelled.")
        result = await cancelled_call(propose(gateway, "scroll up", meter), stop)
        if stop.is_set():
            raise UserError("Cancelled.")
        if result != Command("scroll", "up"):
            raise UserError("The model missed the initial scroll-up check. No input sent.")
        meter.finish("response")
        return meter.result()
    except BaseException:
        meter.finish("stopped" if stop.is_set() else "failed")
        raise


async def server_test(cfg, key, meter, stop):
    """Run only the explicitly selected fixed reply checks. Each has its own clock."""
    output = []
    reasoning = []
    try:
        async with Gateway(cfg, key, timeout=15) as gateway:
            for index, (text, expected) in enumerate(CHECKS, 1):
                if index > 1:
                    meter = Timeline("server", "route", meter.post)
                if stop.is_set():
                    raise UserError("Cancelled.")
                actual = await cancelled_call(_classify(gateway, text, meter), stop)
                if stop.is_set():
                    raise UserError("Cancelled.")
                if actual != expected:
                    raise UserError(
                        f"Model reply {index} of {len(CHECKS)} was incorrect. No Windows input sent."
                    )
                meter.finish("response")
                output.append(gateway.timing.output_tokens)
                reasoning.append(gateway.timing.reasoning_tokens)
        message = f"Matched {len(CHECKS)} fixed English and Hebrew examples. No Windows input. Each reply timed separately."
        if cfg.disable_thinking and gateway.observed:
            message += " The server still reported reasoning."
        if None not in output:
            message += f" Total output tokens {sum(output)}."
        if None not in reasoning:
            message += f" Total reasoning tokens {sum(reasoning)}."
        return message
    except BaseException:
        meter.finish("stopped" if stop.is_set() else "failed")
        raise


class Assistant:
    """One asynchronous transport per desktop session. UI and stop controls never block on inference."""

    def __init__(self, cfg, key, report, post=lambda _: None):
        self.post = post
        self.cfg, self.key, self.report = cfg, key, report
        self.loop = None
        self.cancel = threading.Event()
        self.ready = threading.Event()
        self.disabled = threading.Event()
        self.finish = threading.Event()
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        async def serve():
            async with Gateway(self.cfg, self.key, timeout=10) as gateway:
                self.gateway = gateway
                self.loop = asyncio.get_running_loop()
                self.closed = asyncio.Event()
                self.serial = asyncio.Lock()
                self.ready.set()
                if not self.stopping.is_set():
                    async with self.serial:
                        try:
                            await prime(gateway, self.stopping, self.post)
                        except Exception:
                            # Set this before releasing the lock to a queued request.
                            self.disabled.set()
                            if not self.stopping.is_set():
                                self.report("warning", DISABLED)
                    if not self.stopping.is_set():
                        await self.closed.wait()

        try:
            asyncio.run(serve())
        finally:
            self.finish.set()

    def request(self, heard):
        if self.disabled.is_set():
            raise UserError(DISABLED)
        if not self.ready.is_set() or self.finish.is_set() or self.stopping.is_set():
            raise UserError("Model connection unavailable. Check Connection and try again.")
        self.cancel.set()
        self.cancel = threading.Event()
        cancel = self.cancel

        async def run():
            try:
                async with self.serial:
                    if cancel.is_set() or self.stopping.is_set():
                        return
                    if self.disabled.is_set():
                        raise UserError(DISABLED)
                    cmd = await cancelled_call(propose(self.gateway, heard.command.value, heard.meter), cancel)
                result = (heard, cmd, None)
            except UserError as exc:
                result = (heard, None, str(exc))
            except Exception:
                result = (heard, None, "Model request failed. Check Connection.")
            if not cancel.is_set() and not self.stopping.is_set():
                self.report("proposal", result)

        asyncio.run_coroutine_threadsafe(run(), self.loop)

    def stop(self):
        self.stopping.set()
        self.cancel.set()
        if self.ready.is_set() and not self.finish.is_set() and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(self.closed.set)
            except RuntimeError:
                pass
