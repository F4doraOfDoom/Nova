"""Monotonic stage accounting. Only fixed labels, counters and durations cross into reports."""

from __future__ import annotations

import itertools
import math
import statistics
import time
from dataclasses import dataclass, replace

GOAL_MS = 100
BUDGET_MS = 95
STAGES = {
    "buffer": (
        "Mic delivery",
        "Delay for the last required audio block, measured from the device clock. If unavailable, the run is unscored.",
    ),
    "end": (
        "End of speech",
        "Quiet after the last audible millisecond, or time to release F8. Quick actions need at least 72 ms. Approvals and recording requests leave extra time for corrections.",
    ),
    "queue": (
        "Audio backlog",
        "Time to drain recorded blocks after the end signal. Includes unfinished work during speech.",
    ),
    "speech": (
        "Speech decoding",
        "Finish streaming recognition on this CPU. Earlier decoding overlaps speech and is excluded.",
    ),
    "route": ("Interpret command", "Match wake word, language and local command, or prepare a model request."),
    "local_ai": (
        "Local inference",
        "Time still needed for a fresh CPU prediction after recognition. The full local computation and its overlap appear below.",
    ),
    "start": ("Start client", "Start the local Windows client, authenticate and establish a session."),
    "observe": ("Read app and plan", "Read visible controls or pixels and prepare the request."),
    "dns": ("Resolve server", "Resolve the configured name. A literal address requires no DNS query."),
    "link": ("Connect and send", "Build the client if cold, connect, negotiate TLS and send request body."),
    "first": (
        "Wait for first text",
        "From the end of request upload to first streamed content. Includes network and server work. With streaming off, includes the entire reply.",
    ),
    "rest": (
        "Rest of reply",
        "From first streamed content until the bounded reply completes. Reasoning fields are never acted on.",
    ),
    "check": ("Validate and target", "Validate the full reply or local command and check the intended target."),
    "dispatch": (
        "Send input",
        "Send input through Windows. The receiving app may repaint later.",
    ),
    "paint": (
        "Paint feedback",
        "UI scheduling and painting through Nova’s paint handler or the test window’s GDI acknowledgement. Excludes monitor scan-out and RDP transport.",
    ),
    "review": (
        "Human approval",
        "Elapsed time while waiting for an additional safety decision. Included in the total.",
    ),
}
# Each profile leaves 5 ms under the strict limit. A budget is never a timeout.
MIC = dict(buffer=8, end=74, queue=1)
PTT = dict(buffer=8, end=40, queue=2)
LOCAL = dict(**PTT, speech=30, route=3, check=5, dispatch=7)
ASSIST = dict(**PTT, speech=6, route=2, dns=1, link=3, first=18, rest=8, check=2, paint=5)
APP = dict(start=18, observe=14, dns=1, link=4, first=25, rest=12, check=8, dispatch=13)
NET = dict(route=3, dns=2, link=10, first=53, rest=22, check=5)
MODEL_PAINT = dict(route=1, dns=1, link=1, first=3, rest=1, check=1, dispatch=1, paint=1)
PROFILES = {
    "hands": ("Hands-free", dict(**MIC, speech=4, route=2, check=2, dispatch=4)),
    "ptt": ("Push to talk", LOCAL),
    "hands_prompt": (
        "Hands-free · feedback",
        dict(**MIC, speech=4, route=2, check=2, paint=4),
    ),
    "ptt_prompt": (
        "Push to talk · feedback",
        {("paint" if k == "dispatch" else k): v for k, v in LOCAL.items()},
    ),
    "hands_ask": (
        "Hands-free · model",
        dict(**MIC, speech=2, route=1, dns=1, link=1, first=3, rest=1, check=1, paint=2),
    ),
    "ptt_ask": ("Push to talk · model", ASSIST),
    "typed": ("Typed · after approval", dict(check=20, dispatch=75)),
    "typed_prompt": ("Typed · preview", dict(route=45, check=20, paint=30)),
    "typed_local": ("Typed · E5", dict(route=42, local_ai=25, check=8, paint=20)),
    "typed_ask": ("Typed · model", dict(route=40, dns=2, link=4, first=20, rest=12, check=7, paint=10)),
    "typed_label": ("Typed · label search", dict(route=40, observe=35, check=10, paint=10)),
    "task": ("Selected app · local", dict(start=30, observe=30, check=10, dispatch=25)),
    "app": ("Selected app · model", APP),
    "whisper": ("Task · dictation", dict(end=20, speech=65, paint=10)),
    "sample": ("Audio replay · local", dict(end=75, queue=2, speech=7, route=3, paint=8)),
    "live_test": ("Mic to scroll paint", dict(**MIC, speech=4, route=2, check=2, dispatch=1, paint=3)),
    "scroll_test": (
        "Audio to scroll paint",
        dict(end=75, queue=2, speech=7, route=2, check=3, dispatch=2, paint=4),
    ),
    "e5_scroll": (
        "Audio → E5 → scroll paint",
        dict(end=75, queue=2, speech=5, route=2, local_ai=5, check=2, dispatch=1, paint=3),
    ),
    "mic_e5_scroll": (
        "Mic → E5 → scroll paint",
        dict(**MIC, speech=3, route=1, local_ai=4, check=1, dispatch=1, paint=2),
    ),
    "warm_e5": ("E5 warm-up", dict(local_ai=95)),
    "hands_label": ("Hands-free · label search", dict(**MIC, speech=2, route=1, observe=5, check=2, paint=2)),
    "ptt_label": ("Push to talk · label search", dict(**PTT, speech=15, route=2, observe=18, check=5, paint=5)),
    "hands_local": ("Hands-free · E5", dict(**MIC, speech=2, route=1, local_ai=5, check=2, paint=2)),
    "ptt_local": ("Push to talk · E5", dict(**PTT, speech=18, route=3, local_ai=12, check=5, paint=7)),
    "model_scroll": ("Audio → model → scroll paint", dict(end=75, queue=2, speech=8, **MODEL_PAINT)),
    "mic_model_scroll": ("Mic → model → scroll paint", dict(**MIC, speech=2, **MODEL_PAINT)),
    "warm_model": ("Model warm-up", NET),
    "server": ("Server test", NET),
}
ENDPOINTS = {
    "pending": "Measuring",
    "feedback": "Nova feedback painted",
    "proposal": "Approval prompt painted",
    "painted": "Test window acknowledged scroll paint",
    "overlay": "Desktop overlay painted",
    "pointer": "Pointer position verified",
    "minimized": "Window minimized",
    "sent": "Windows input accepted",
    "launch": "Launch requested · window not verified",
    "switch": "Window focus verified",
    "preview": "First preview delivered",
    "client": "First client action acknowledged",
    "answer": "Reply delivered",
    "dictated": "Transcript displayed",
    "replay": "Replay indicator painted",
    "response": "Reply validated",
    "failed": "Failed",
    "late": "Too late to act",
    "stopped": "Cancelled",
    "miss": "Unrecognized",
}
EXTRA = {
    "clock_unknown": "Estimated mic delay · unscored",
    "warm": "Load / warm-up",
    "talk": "Speaking time",
    "overlap": "Decoding during speech",
    "inference_total": "Full E5 computation",
    "inference_overlap": "E5 already elapsed",
    "headers": "Send to response headers",
    "ttft": "Request to first content",
    "body": "Total model request",
    "complete": "First input to completion",
}
_IDS = itertools.count(1)


def ms(seconds):
    return max(0, round(seconds * 1000, 6))


def fits(n, limit, *, total=False):
    # Values shown to 0.1 ms must not round across the pass threshold.
    n = round(n, 6)
    return n < limit if total else n <= limit


def amount(n, limit=None, *, total=False):
    if n is None:
        return "—"
    if 0 < n < 0.1:
        return "<0.1 ms"
    if limit is not None and n != limit and round(n, 1) == limit:
        return ("<" if n < limit else ">") + f"{limit} ms"
    return f"{n:,.1f} ms"


@dataclass(frozen=True)
class Result:
    number: int
    profile: str
    outcome: str
    start: float
    at: float
    stages: tuple
    extra: tuple
    active: str = ""
    previous: float = 0.0
    wait: float = 0.0
    origin: int = 0
    language: str = ""
    estimated: bool = False
    sample: str = ""

    @property
    def total(self):
        return ms(self.at - self.start)

    @property
    def full(self):
        return round(self.previous + self.wait + self.total, 6)

    @property
    def ok(self):
        return self.outcome not in {"pending", "failed", "miss", "stopped", "late"}

    @property
    def action(self):
        return self.outcome in {"painted", "overlay", "pointer", "switch", "minimized"}

    @property
    def scorable(self):
        return self.action and not self.estimated and not self.active

    @property
    def budgets(self):
        return PROFILES[self.profile][1]

    @property
    def title(self):
        return (
            PROFILES[self.profile][0]
            + (f" · {self.language}" if self.language else "")
            + (f" · {self.sample} clip" if self.sample else "")
        )

    def now(self, at=None):
        if not self.active:
            return self
        latest = max(self.at, time.perf_counter() if at is None else at)
        stages = dict(self.stages)
        stages[self.active] = stages.get(self.active, 0) + ms(latest - self.at)
        return replace(self, at=latest, stages=tuple(stages.items()))

    def rows(self):
        values = dict(self.stages)
        for code, budget in self.budgets.items():
            yield code, budget, values.pop(code, None)
        for code, value in values.items():
            yield code, None, value


class Timeline:
    """Exactly one active stage. Transfer ownership from worker to UI on a queue."""

    def __init__(self, profile, first, post=lambda row: None, *, at=None, language=""):
        self.number = next(_IDS)
        self.profile = profile
        self.language = language
        self.sample = ""
        self.outcome = "pending"
        self.active = first
        self.start = self.at = time.perf_counter() if at is None else at
        self.stages = {}
        self.extra = {}
        self.post = post
        self.previous = self.wait = 0.0
        self.origin = 0
        # Ephemeral worker state. Never copied into Result, logs or exports.
        self.prediction = None
        self.publish()

    def result(self):
        return Result(
            self.number,
            self.profile,
            self.outcome,
            self.start,
            self.at,
            tuple(self.stages.items()),
            tuple(self.extra.items()),
            self.active,
            self.previous,
            self.wait,
            self.origin,
            self.language,
            "clock_unknown" in self.extra,
            self.sample,
        )

    def publish(self):
        self.post(self.result())

    def connect(self, proposal):
        self.previous = proposal.total
        self.wait = ms(self.start - proposal.at)
        self.origin = proposal.number
        if proposal.estimated:
            self.extra.setdefault("clock_unknown", dict(proposal.extra).get("clock_unknown", 0.0))

    def note(self, key, milliseconds):
        if key not in EXTRA or milliseconds < 0 or not math.isfinite(milliseconds):
            raise ValueError("Invalid timing")
        self.extra[key] = milliseconds

    def enter(self, code, at=None):
        if not self.active:
            return
        if code and code not in STAGES:
            raise ValueError("Unknown stage")
        end = max(self.at, time.perf_counter() if at is None else at)
        self.stages[self.active] = self.stages.get(self.active, 0.0) + ms(end - self.at)
        self.at = end
        self.active = code
        self.publish()

    def finish(self, outcome, at=None):
        if not self.active:
            return
        if outcome not in ENDPOINTS or outcome == "pending":
            raise ValueError("Unknown endpoint")
        self.outcome = outcome
        self.enter("", at)


def statistics_for(rows, result):
    """Group like-for-like measurements only. P95 uses nearest rank."""
    attempts = [
        r
        for r in rows
        if r.profile == result.profile
        and r.language == result.language
        and r.sample == result.sample
        and not r.active
        and bool(r.origin) == bool(result.origin)
        and (not r.ok or r.outcome == result.outcome)
    ]
    failed = sum(r.outcome == "failed" for r in attempts)
    missed = sum(r.outcome == "miss" for r in attempts)
    late = sum(r.outcome == "late" for r in attempts)
    stopped = sum(r.outcome == "stopped" for r in attempts)
    values = sorted(
        r.full
        for r in attempts
        if not r.estimated and r.ok and r.outcome == result.outcome and bool(r.origin) == bool(result.origin)
    )
    counts = f"{failed} failed · {missed} missed · {late} expired before dispatch · {stopped} stopped"
    uncertain = sum(r.estimated for r in attempts)
    if uncertain:
        counts += f" · {uncertain} estimated (unscored)"
    if not values:
        return counts
    count = len(values)
    below = sum(fits(v, GOAL_MS, total=True) for v in values)
    speed = (
        f"{below}/{count} under {GOAL_MS} ms"
        if result.action
        else f"{count} measurements"
        if count != 1
        else "1 measurement"
    )
    # Failed and unscored attempts count against the action target. Only
    # completed durations can contribute to descriptive speed statistics.
    incomplete = len(attempts) != count
    if incomplete and result.action:
        speed = f"{below}/{len(attempts)} attempts under {GOAL_MS} ms · {count} timed"
    summary = (
        speed
        + f"    ·    Best {amount(values[0], GOAL_MS, total=True)}    ·    Median {amount(statistics.median(values), GOAL_MS, total=True)}"
    )
    if incomplete and len(attempts) >= 20:
        summary += "    ·    P95 unverified (incomplete attempts)"
    elif count >= 20:
        summary += f"    ·    P95 {amount(values[math.ceil(0.95 * count) - 1], GOAL_MS, total=True)}"
    return summary + "\n" + counts
