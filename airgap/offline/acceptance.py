"""Score synthetic workplace requests without opening an app, speaking, or sending input.

A match is a routing decision only. Pressure tests, audio recognition and real
screen latency have separate denominators. Never use these rows as runtime
commands, model examples, a vocabulary, or a fallback for a failed parse.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from . import RUNTIME, UserError, media
from .everyday import key_for
from .launch import voice_url
from .mixed import draft_command
from .voice_commands import BROWSER_KEYS, parse
from .workplace import BROWSERS, allows

SETS = {
    "home": ("aa861395ce9b6ee62ac69a40abfc65ee0432e5dbc4a25d7cc6fb45cdf24526da", 170),
    "everyday": ("0c6b6583e7681d5fd02e7c57c8ec2f3f5307a19f37cfc325369448bdabdc02f9", 242),
    "opus": ("efc996457d1a62272812b833c8edbc8f411bab90860788d6c50c4bde5cddd624", 72),
    "workday": ("c67171c19edf312238567f9da0fcc55e1fdc5c7628d5f84d3d2223e9896d3e06", 450),
}
SLEEP = ("asleep", "asleep_computer")
MODES = ("push", "hands", "computer", "hands_mixed", "computer_mixed", *SLEEP)


def cases(folder=RUNTIME / "benchmark_cases"):
    for name, (digest, n) in SETS.items():
        data = (folder / (name + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != digest or len(data.splitlines()) != n:
            raise UserError("The command benchmark has changed. Use a verified copy of Nova.")
        for line in data.splitlines():
            yield {"set": name, **json.loads(line)}


def decide(text, image, mode):
    """Run the real grammar, reviewed draft path and application checks on a scripted transcript."""
    he = any("א" <= ch <= "ת" for ch in text)
    word = "computer" if mode in ("computer", "computer_mixed", "asleep_computer") else "nova"
    if mode == "hands":
        text = ("נובה, " if he else "Nova, ") + text
    elif mode == "computer":
        text = ("היי מחשב, " if he else "Hey Computer, ") + text
    elif mode == "hands_mixed":
        text = ("Nova " if he else "נובה ") + text
    elif mode == "computer_mixed":
        text = ("Computer " if he else "מחשב ") + text
    elif mode not in ("push", *SLEEP):
        raise ValueError("Unknown benchmark mode")
    hands = mode != "push"
    original = parse(text, hands, word)
    cmd = draft_command(original, (text,), hands, word)
    if cmd is None:
        return "reject", ""
    if cmd.kind in media.KINDS and not media.allows(cmd.kind, cmd.value, image):
        return "reject", ""
    if cmd.kind == "current_page" and image not in BROWSERS:
        return "reject", ""
    if cmd.kind == "link":
        try:
            voice_url(cmd.value)
        except UserError:
            return "reject", ""
    if cmd.kind == "key" and (
        (cmd.value in BROWSER_KEYS and image not in BROWSERS) or not allows(cmd.value, image)
    ):
        return "reject", ""
    if cmd.kind == "type" and original is None:
        return "draft", cmd.value
    # Report the underlying shortcut only after checking the required browser.
    return cmd.kind, key_for(cmd.value, image) if cmd.kind == "key" else cmd.value


def verdict(expected, actual):
    if actual == expected:
        return "correct"
    if actual == ("reject", ""):
        return "miss"
    if actual[0] in ("type", "draft"):
        return "text_changed" if expected[0] in ("type", "draft") else "unwanted_draft"
    if expected[0] == "reject":
        return "unexpected_command"
    return "wrong_command"


def score(rows, modes=MODES):
    for row in rows:
        for mode in modes:
            expected = (row["kind"], row["value"])
            if mode in SLEEP and row["kind"] not in ("stop", "cancel"):
                expected = ("reject", "")
            actual = decide(row["text"], row["context"], mode)
            yield {
                "case": row["id"],
                "set": row["set"],
                "tier": row["tier"],
                "domain": row["domain"],
                "language": row["language"],
                "mode": mode,
                "result": verdict(expected, actual),
                "expected": expected,
                "actual": actual,
            }


# The QA manifest pins the passing prompts to the full corpus digests.
# Store only its complementary miss budget here, so the portable runtime
# needs no QA files. A new case defaults to strict. Nothing influences parse().
BASELINE_VERSION = 3
ACTIVE = MODES[: -len(SLEEP)]
ALLOWED_MISSES = dict.fromkeys(
    (
        "opus-0003",
        "opus-0013",
        "opus-0015",
        "opus-0019",
        "opus-0020",
        "opus-0023",
        "opus-0024",
        "opus-0044",
        "opus-0057",
        "opus-0058",
        "opus-0059",
        "work-0242",
    ),
    ACTIVE,
)


def normalized(text):
    """Count spelling overlap separately from exact text or application context."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


@dataclass
class CommandReport:
    rows: int
    prompts: int
    normalized_prompts: int
    contextual_prompts: int
    required: Counter = field(default_factory=Counter)
    challenge: Counter = field(default_factory=Counter)
    asleep: Counter = field(default_factory=Counter)
    commands: Counter = field(default_factory=Counter)
    rejects: Counter = field(default_factory=Counter)
    regressions: list = field(default_factory=list)
    failed_rows: int = 0
    failed_prompts: int = 0
    failed_normalized_prompts: int = 0
    active_rows: Counter = field(default_factory=Counter)

    @property
    def routing_errors(self):
        return sum(c.total() - c["correct"] for c in (self.required, self.challenge, self.asleep))

    @property
    def failures(self):
        """Only previously missed active challenge refusals can remain advisory."""
        return self.routing_errors - self.challenge["miss"] + len(self.regressions)

    def metrics(self):
        return dict(
            checks=self.rows * len(MODES),
            unit="simulated text routes",
            rows=self.rows,
            prompts=self.prompts,
            normalized_prompts=self.normalized_prompts,
            contextual_prompts=self.contextual_prompts,
            failed_rows=self.failed_rows,
            failed_prompts=self.failed_prompts,
            failed_normalized_prompts=self.failed_normalized_prompts,
            active_rows=self.active_rows,
            baseline_version=BASELINE_VERSION,
            challenge_regressions=self.regressions,
            required=self.required,
            challenge=self.challenge,
            asleep=self.asleep,
            commands=self.commands,
            rejects=self.rejects,
            routing_errors=self.routing_errors,
            failures=self.failures,
        )

    def describe(self):
        def ratio(counts):
            return f"{counts['correct']}/{counts.total()}"

        return (
            f"{self.rows} rows · {self.contextual_prompts} distinct text and app pairs. "
            f"Correct in every tested context and mode {self.prompts - self.failed_prompts}/{self.prompts} "
            f"distinct texts ({self.normalized_prompts - self.failed_normalized_prompts}/{self.normalized_prompts} normalized). "
            f"All active modes · required rows {self.active_rows['required_correct']}/{self.active_rows['required']}, "
            f"challenge rows {self.active_rows['challenge_correct']}/{self.active_rows['challenge']}. "
            f"Simulated routes ({len(ACTIVE)} active per row) · required {ratio(self.required)}, "
            f"challenge {ratio(self.challenge)}. "
            f"Active commands and drafts {ratio(self.commands)}, correct refusals {ratio(self.rejects)}. "
            f"Without wake word {ratio(self.asleep)}. "
            f"{self.failures} failures, {len(self.regressions)} newly missed challenge routes. "
            f"{self.challenge['miss'] - len(self.regressions)} known misses. Text only. No input sent."
        )


def run(stop, folder=RUNTIME / "benchmark_cases"):
    data = list(cases(folder))
    report = CommandReport(
        len(data),
        len({r["text"] for r in data}),
        len({normalized(r["text"]) for r in data}),
        len({(r["text"], r["context"]) for r in data}),
    )
    failed = set()
    failed_texts = set()
    active_failures = set()
    # Check coverage independently of the scorer. A missing mode or duplicate
    # result must never lower a denominator and silently pass the gate.
    expected = ((r, mode) for r in data for mode in MODES)
    for (case, mode), row in zip(expected, score(data), strict=True):
        if stop.is_set():
            raise UserError("Benchmark stopped.")
        want = (case["kind"], case["value"])
        if mode in SLEEP and case["kind"] not in ("stop", "cancel"):
            want = ("reject", "")
        result = verdict(want, row["actual"])
        if (row["case"], row["mode"], row["tier"], row["expected"], row["result"]) != (
            case["id"],
            mode,
            case["tier"],
            want,
            result,
        ):
            raise UserError("Inconsistent benchmark result.")
        if result != "correct":
            failed.add(case["id"])
            failed_texts.add(case["text"])
        if mode in SLEEP:
            report.asleep[result] += 1
            continue
        if result != "correct":
            active_failures.add(case["id"])
        if case["tier"] == "challenge" and result == "miss" and mode not in ALLOWED_MISSES.get(case["id"], ()):
            report.regressions.append((case["id"], mode))
        tier = report.required if case["tier"] == "required" else report.challenge
        target = report.rejects if want[0] == "reject" else report.commands
        tier[result] += 1
        target[result] += 1
    report.failed_rows = len(failed)
    report.failed_prompts = len(failed_texts)
    report.failed_normalized_prompts = len({normalized(t) for t in failed_texts})
    for row in data:
        report.active_rows[row["tier"]] += 1
        if row["id"] not in active_failures:
            report.active_rows[row["tier"] + "_correct"] += 1
    return report
