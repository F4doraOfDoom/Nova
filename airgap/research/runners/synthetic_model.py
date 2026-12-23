"""Fixed synthetic model exercise. Offline generator and scorer. No production API, keys or desktop access."""

# ruff: noqa: E402
import argparse
import ast
import asyncio
import hashlib
import json
import random
import sys
import threading
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
import meeting_content as quality

from offline import intent
from offline import meeting_notes as notes
from offline.checks import Loopback, reply
from offline.gateway import Gateway
from offline.policy import Settings
from offline.voice_commands import Command


def cases():
    data = (ROOT / "diagnostics/check_model.py").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != "8c2c8250b608220a9f0ccdf7058121e03add89b7901c3516ca30bec6ce439ff9":
        raise ValueError("Review synthetic commands before use")
    samples = next(
        ast.literal_eval(n.value)
        for n in ast.parse(data).body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "SAMPLES"
    )
    rows = [(voice, text, label) for label, en, he in samples for voice, text in (("en", en), ("he", he))]
    random.Random(501).shuffle(rows)
    return rows, quality.load(ROOT / "benchmarks" / quality.FILE)


def prompts(row):
    chunks = list(notes.parts(notes.clean(row["transcript"])))
    kind = "part" if len(chunks) > 1 else "transcript"
    if len(chunks) > 3:
        raise ValueError("Review fixture consolidation")
    return {
        row["id"] + (f"_{i}" if kind == "part" else ""): notes.payload(
            Settings(), row["language"], kind, chunk
        )["messages"]
        for i, chunk in enumerate(chunks, 1)
    }


def consolidation(row, responses):
    items = prompts(row)
    if len(items) == 1:
        return {}
    sections = []
    for key in items:
        data = notes.unpack(json.dumps(responses[key], ensure_ascii=False), allow_empty=True)
        if not any(data.values()):
            raise ValueError("Empty section, inspect response")
        sections.append(notes.display(data, row["language"]))
    return {row["id"]: notes.payload(Settings(), row["language"], "notes", "\n\n".join(sections))["messages"]}


def emit(responses=None):
    commands, meetings = cases()
    tasks = {}
    for row in meetings:
        tasks.update(prompts(row) if responses is None else consolidation(row, responses))
    request = {"meetings": tasks}
    print(
        "Generate test data only. No tool calls, files, code execution or external actions. Each item is independent."
        " Respond with a single raw JSON object, no fences. For each meeting return one"
        " JSON object under its own id, only from its supplied messages. No commentary."
    )
    if responses is None:
        print(
            "For commands, use the supplied instruction independently"
            " on each string and return an array of integers in order under 'commands'."
        )
        request.update(command_instruction=intent.PROMPT, commands=[r[1] for r in commands])
    print(json.dumps(request, ensure_ascii=False))


class Substitute(Loopback):
    def respond(self, path, headers, body):
        normal = super().respond(path, headers, body)
        if normal[0] != 200:
            return normal
        messages, answer = self.pending.pop(0)
        if body["messages"] != messages:
            return 400, "application/json", b"{}", {}
        return 200, *reply(answer, body["stream"]), {}


async def score(data, merged):
    commands, meetings = cases()
    items = {k for r in meetings for k in prompts(r)}
    finals = {k for r in meetings for k in consolidation(r, data)}
    if set(data) != {"commands", *items} or set(merged) != finals or len(data["commands"]) != len(commands):
        raise ValueError("Missing or extra output")
    failures = []
    exchanges = len(commands) + len(items) + len(finals)
    answers = data | merged
    async with Substitute() as server:
        for stream in (True, False):
            cfg = replace(server.cfg, streaming=stream, images=False)
            async with Gateway(cfg, server.key) as client:
                for i, ((lang, text, label), answer) in enumerate(zip(commands, data["commands"], strict=True)):
                    if type(answer) is not int:
                        raise ValueError("Expected an integer per command")
                    server.pending = [
                        (
                            [dict(role="system", content=intent.PROMPT), dict(role="user", content=text)],
                            str(answer),
                        )
                    ]
                    expected = (
                        None
                        if label is None
                        else Command("scroll", label.split()[1])
                        if label.startswith("scroll ")
                        else Command("key", label)
                    )
                    actual = await intent._classify(client, text, None)
                    if actual != expected:
                        failures.append((stream, lang, i, "unwanted" if not label else "mismatch"))
            for row in meetings:
                messages = prompts(row) | consolidation(row, data)
                server.pending = [
                    (msg, json.dumps(answers[key], ensure_ascii=False)) for key, msg in messages.items()
                ]
                result = await notes.summarize(
                    cfg, server.key, row["transcript"], row["language"], threading.Event(), lambda _: None
                )
                if server.pending:
                    raise ValueError("Unconsumed replies")
                flags = quality.grade(row, result, notes.LABELS[row["language"]])
                if flags:
                    failures.append((stream, row["id"], flags))
        if (
            server.failure
            or server.redirects
            or server.unauthenticated
            or len(server.requests) != 2 * exchanges
        ):
            raise ValueError("Unverified loopback exchange")
    print(
        json.dumps(
            dict(
                provider="synthetic response replay",
                commands=len(commands),
                meetings=len(meetings),
                requests=exchanges * 2,
                modes=["SSE", "JSON"],
                flags=failures,
                human_review_required=True,
            ),
            ensure_ascii=False,
        )
    )
    return int(bool(failures))


def load(path):
    raw = path.read_bytes()
    if len(raw) > 500_000:
        raise ValueError("Response exceeds test limit")
    return json.loads(raw, object_pairs_hook=quality.unique)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--emit", action="store_true")
    mode.add_argument("--merge", type=Path)
    mode.add_argument("--score", type=Path, nargs=2)
    args = parser.parse_args()
    if args.emit:
        emit()
    elif args.merge:
        emit(load(args.merge))
    else:
        raise SystemExit(asyncio.run(score(*map(load, args.score))))
