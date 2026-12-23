"""Monotonic stage accounting. Only fixed labels, counters and durations cross into reports."""

from __future__ import annotations

import itertools
import math
import statistics
import time
from dataclasses import dataclass, replace

GOAL_MS = 500
BUDGET_MS = 490
STRETCH_MS = 100
STAGES = {
    "buffer": (
        "Mic delivery",
        "Delay for the last required audio block, measured from the device clock. If unavailable, the run is unscored.",
    ),
    "end": (
        "End of speech",
        "From the last audible millisecond to the end signal or F8 release. Standard hands-free waits for 380 ms of quiet. Optional Fast scroll and interruptions can finish after 72 ms. Spoken hands-free approval requires 760 ms of quiet to allow withdrawal. This safety check exceeds the 500 ms goal.",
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
# Targets allocate time for analysis only. They never control endpointing or safety waits.
MIC = dict(buffer=15, end=390, queue=10)
FAST = dict(buffer=15, end=90, queue=15)
PTT = dict(buffer=15, end=120, queue=15)
LOCAL = dict(**PTT, speech=125, route=35, check=50, dispatch=130)
ASSIST = dict(**PTT, speech=60, route=10, dns=10, link=40, first=130, rest=50, check=10, paint=30)
APP = dict(start=45, observe=65, dns=10, link=60, first=155, rest=70, check=35, dispatch=50)
NET = dict(route=20, dns=10, link=60, first=240, rest=120, check=40)
MODEL_PAINT = dict(route=10, dns=10, link=35, first=135, rest=60, check=20, dispatch=15, paint=30)
PROFILES = {
    "hands_fast": ("Hands-free · Fast scroll", dict(**FAST, speech=105, route=35, check=80, dispatch=150)),
    "hands": ("Hands-free · Standard", dict(**MIC, speech=25, route=8, check=12, dispatch=30)),
    "ptt": ("Push to talk · F8 release", LOCAL),
    "hands_fast_prompt": (
        "Hands-free · Fast scroll feedback",
        dict(**FAST, speech=105, route=35, check=80, paint=150),
    ),
    "hands_prompt": ("Hands-free · feedback", dict(**MIC, speech=25, route=8, check=12, paint=30)),
    "ptt_prompt": (
        "Push to talk · feedback",
        {("paint" if k == "dispatch" else k): v for k, v in LOCAL.items()},
    ),
    "hands_ask": (
        "Hands-free · model",
        dict(**MIC, speech=15, route=4, dns=2, link=8, first=18, rest=8, check=5, paint=15),
    ),
    "ptt_ask": ("Push to talk · model", ASSIST),
    "typed": ("Typed · after approval", dict(check=140, dispatch=350)),
    "typed_prompt": ("Typed · preview", dict(route=160, check=120, paint=210)),
    "typed_local": ("Typed · E5", dict(route=60, local_ai=240, check=70, paint=120)),
    "typed_ask": ("Typed · model", dict(route=30, dns=10, link=55, first=195, rest=90, check=40, paint=70)),
    "typed_label": ("Typed · label search", dict(route=40, observe=300, check=60, paint=90)),
    "task": ("Selected app · local", dict(start=140, observe=160, check=70, dispatch=120)),
    "app": ("Selected app · model", APP),
    "whisper": ("Task · dictation", dict(end=120, speech=300, paint=70)),
    "sample": ("Audio replay · local", dict(end=140, queue=20, speech=160, route=50, paint=120)),
    "live_test": (
        "Fast scroll · Mic to scroll paint",
        dict(**FAST, speech=105, route=35, check=80, dispatch=50, paint=100),
    ),
    "standard_scroll": (
        "Standard · 380 ms pause · Audio to scroll paint",
        dict(end=390, queue=10, speech=25, route=5, check=10, dispatch=10, paint=40),
    ),
    "scroll_test": (
        "Fast scroll · Audio to scroll paint",
        dict(end=90, queue=15, speech=120, route=35, check=80, dispatch=50, paint=100),
    ),
    "e5_scroll": (
        "Fast scroll · Audio → E5 → scroll paint",
        dict(end=90, queue=15, speech=80, route=20, local_ai=145, check=40, dispatch=30, paint=70),
    ),
    "mic_e5_scroll": (
        "Fast scroll · Mic → E5 → scroll paint",
        dict(**FAST, speech=75, route=20, local_ai=135, check=40, dispatch=30, paint=70),
    ),
    "warm_e5": ("E5 warm-up", dict(local_ai=490)),
    "hands_label": (
        "Hands-free · label search",
        dict(**MIC, speech=20, route=5, observe=20, check=10, paint=20),
    ),
    "ptt_label": (
        "Push to talk · label search",
        dict(**PTT, speech=70, route=15, observe=160, check=30, paint=65),
    ),
    "hands_local": ("Hands-free · E5", dict(**MIC, speech=20, route=5, local_ai=20, check=10, paint=20)),
    "ptt_local": ("Push to talk · E5", dict(**PTT, speech=70, route=15, local_ai=160, check=30, paint=65)),
    "model_scroll": (
        "Fast scroll · Audio → model → scroll paint",
        dict(end=90, queue=15, speech=70, **MODEL_PAINT),
    ),
    "mic_model_scroll": ("Fast scroll · Mic → model → scroll paint", dict(**FAST, speech=55, **MODEL_PAINT)),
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
    model_proposal: bool = False
    connection: int = 0

    def for_connection(self, revision):
        """Use a session-local counter only. Local timings stay comparable across saves."""
        if self.model_proposal or "first" in self.budgets:
            return replace(self, connection=revision)
        return self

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
    def observed(self):
        # Some status messages finish immediately without a paint acknowledgement.
        return self.action or (self.outcome in {"proposal", "feedback"} and "paint" in dict(self.stages))

    @property
    def warmup(self):
        return self.profile in ("warm_model", "warm_e5")

    @property
    def scorable(self):
        return self.observed and not self.warmup and not self.estimated and not self.active

    @property
    def budgets(self):
        return PROFILES[self.profile][1]

    @property
    def title(self):
        return (
            PROFILES[self.profile][0]
            + (f" · {self.language}" if self.language else "")
            + (f" · {self.sample} clip" if self.sample else "")
            + (f" · Connection {self.connection}" if self.connection else "")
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
        self.model_proposal = False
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
            self.model_proposal,
        )

    def publish(self):
        self.post(self.result())

    def connect(self, proposal):
        self.previous = proposal.total
        self.wait = ms(self.start - proposal.at)
        self.origin = proposal.number
        self.model_proposal = "first" in proposal.budgets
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
    if result.warmup:
        return "Warm-up only · Unscored"
    attempts = [
        r
        for r in rows
        if r.profile == result.profile
        and r.connection == result.connection
        and r.model_proposal == result.model_proposal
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
    completed = [r for r in attempts if r.ok and r.observed == result.observed]
    timed = [r for r in completed if not r.estimated]
    values = sorted(r.full for r in timed)
    counts = f"{failed} failed · {missed} missed · {late} expired before dispatch · {stopped} stopped"
    if result.observed:
        counts = f"{len(completed)}/{len(attempts)} observed · " + counts
    uncertain = sum(r.estimated for r in attempts)
    if uncertain:
        counts += f" · {uncertain} estimated (unscored)"
    if not values:
        return counts
    count = len(values)
    below = sum(fits(v, GOAL_MS, total=True) for v in values)
    speed = (
        f"{below}/{count} under {GOAL_MS} ms"
        if result.observed
        else f"{count} measurements"
        if count != 1
        else "1 measurement"
    )
    # Failed and unscored attempts count against the action target. Only
    # completed durations can contribute to descriptive speed statistics.
    incomplete = len(attempts) != count
    if incomplete and result.observed:
        speed = f"{below}/{len(attempts)} attempts under {GOAL_MS} ms · {count} timed"
    summary = (
        speed
        + f"    ·    Best {amount(values[0], GOAL_MS, total=True)}    ·    Median {amount(statistics.median(values), GOAL_MS, total=True)}"
    )
    if incomplete and len(attempts) >= 20:
        summary += "    ·    P95 unverified (incomplete attempts)"
    elif count >= 20:
        summary += f"    ·    P95 {amount(values[math.ceil(0.95 * count) - 1], GOAL_MS, total=True)}"
    summary += f"    ·    Worst {amount(values[-1], GOAL_MS, total=True)}"
    if result.origin:
        post = sorted(r.total for r in timed)
        follow = f"After confirmation · Median {amount(statistics.median(post), GOAL_MS, total=True)}"
        if not incomplete and count >= 20:
            follow += f" · P95 {amount(post[math.ceil(0.95 * count) - 1], GOAL_MS, total=True)}"
        if result.observed:
            fast = sum(fits(v, GOAL_MS, total=True) for v in post)
            follow += f" · {fast}/{len(attempts)} under {GOAL_MS} ms"
        follow += f" · Worst {amount(post[-1], GOAL_MS, total=True)}"
        summary = "Full total · " + summary + "\n" + follow
    return summary + "\n" + counts
