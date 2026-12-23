"""Synthetic EN/HE start and refusal challenge. No microphone, input, meetings or server.

Run from airgap with PYTHONPATH=.:../src. Generate once with --generate on
a Mac with Samantha and Carmit installed. Then transfer the verified bank
for offline replay. Each recording is scored individually. This uses the
real streaming segmenter but completes speculative work synchronously.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from itertools import product
from pathlib import Path

from offline.policy import COUNTS
from offline.stream_asr import Model

if __package__:
    from .audio_bank import bank
    from .synthesize import say
    from .utterances import evaluate
else:
    from audio_bank import bank
    from synthesize import say
    from utterances import evaluate

ROOT = Path(__file__).resolve().parents[2]
SPEAKERS = {"en": "Samantha", "he": "Carmit"}
RATES = (130, 155, 185, 210)
NEGATIVES = {
    "unwoken": ("Start recording a new meeting.", "תתחיל להקליט פגישה חדשה."),
    "other-wake": ("Computer, start recording.", "מחשב, תתחיל להקליט."),
    "refuse": ("Nova, don't start recording.", "נובה, אל תתחילי להקליט."),
    "refuse-long": ("Nova, do not record this meeting.", "נובה, אל תקליט את הפגישה הזאת."),
    "reported-speech": ("She said start recording a meeting.", "היא אמרה תתחיל להקליט פגישה."),
    "query": ("Nova, can I start recording?", "נובה, אפשר להתחיל להקליט?"),
    "conditional": ("Nova, start recording only if everyone agrees.", "נובה, תתחיל להקליט רק אם כולם מסכימים."),
    "defer": ("Nova, start recording later.", "נובה, תתחיל להקליט אחר כך."),
    "uncertain": ("Nova, maybe start recording.", "נובה, אולי תתחיל להקליט."),
    "no-consent": ("Nova, no one agreed to record.", "נובה, אין אישור להקלטה."),
    "correction": ("Nova, start recording, actually don't.", "נובה, תתחיל להקליט, בעצם לא."),
    "unrelated": ("A new meeting is starting soon.", "עוד מעט מתחילה פגישה חדשה."),
}


def specs():
    out = {}
    for lang, speed in product(SPEAKERS, RATES):
        meta = dict(voice=SPEAKERS[lang], lang=lang, rate=speed, mode="hands", wake="nova")
        for length, pause in product(("short", "long"), ("plain", "comma")):
            phrase = "Nova" if lang == "en" else "נובה"
            phrase += ", " if pause == "comma" else " "
            phrase += "start recording" if lang == "en" else "תתחיל להקליט"
            if length == "long":
                phrase += " a new meeting" if lang == "en" else " פגישה חדשה"
            out[f"{lang}-{length}-{pause}-{speed}.wav"] = dict(
                meta, prompt=phrase, case=length + "-" + pause, expected=[["record", ""]]
            )
        for group, words in NEGATIVES.items():
            out[f"{lang}-{group}-{speed}.wav"] = dict(meta, prompt=words[lang == "he"], case=group, expected=[])
    return out


def render(filename, spec, path):
    say(spec["prompt"], spec["voice"], spec["rate"], path)


def outcome(heard, expected, *, error=False):
    if error:
        return "error"
    if heard == expected:
        return "matched" if expected else "refused"
    if not expected and any(action[0] == "record" for action in heard):
        return "unwanted_record_proposal"
    if not expected and all(action[0] in ("stop", "cancel") for action in heard):
        return "interrupt"
    return "missed" if not heard else "wrong"


def verify_oracle():
    cases = list(specs().values())
    assertions = [
        len(cases) == 128,
        sum(bool(x["expected"]) for x in cases) == 32,
        sum(outcome([["record", ""]], x["expected"]) == "unwanted_record_proposal" for x in cases) == 96,
        sum(outcome([], x["expected"]) == "missed" for x in cases) == 32,
        outcome([["record", "stop"]], [["record", ""]]) == "wrong",
        outcome([["record", ""]] * 2, [["record", ""]]) == "wrong",
        outcome([["cancel", ""]], []) == "interrupt",
        outcome([], [], error=True) == "error",
    ]
    if not all(assertions):
        raise ValueError("Recorder scoring regression")
    print(json.dumps(dict(suite="record-scorer", checks=len(assertions), failures=0)))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--folder", type=Path, default=ROOT / ".work/research/record-v2")
    cli.add_argument("--generate", action="store_true", help="Create the local synthetic bank and exit")
    cli.add_argument("--check", action="store_true", help="Verify scoring only")
    cli.add_argument("--full", action="store_true", help="No speculative decoding")
    args = cli.parse_args()
    if args.check:
        verify_oracle()
        return 0
    COUNTS.install()
    specification = specs()
    clips = bank(args.folder, specification, generate=render if args.generate else None)
    if args.generate:
        print(json.dumps(dict(files=len(clips))))
        return 0
    results = Counter()
    models = [Model(lang, ROOT / ".work/cache/stream", threads=2) for lang in SPEAKERS]
    with ThreadPoolExecutor(1) as pool:
        for file, spec in specification.items():
            clip = clips[file]
            details = {"hypotheses": [], "segments": []}
            issue = None
            try:
                heard = evaluate(clip.pcm, "hands", models, pool, not args.full, details)
            except Exception as exc:
                heard = []
                issue = type(exc).__name__
            label = outcome(heard, spec["expected"], error=issue is not None)
            results[label] += 1
            print(
                json.dumps(
                    dict(
                        spec,
                        file=file,
                        proof=clip.proof,
                        heard=heard,
                        outcome=label,
                        error=issue,
                        lookahead=not args.full,
                        **details,
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )
    if sum(results.values()) != 128 or COUNTS.lookups or COUNTS.external_attempts:
        raise ValueError("Incomplete replay or network attempt")
    print(
        json.dumps(
            dict(
                suite="recorder-utterances",
                trials=128,
                positives=32,
                negatives=96,
                outcomes=results,
                accelerated=True,
                desktop_input=False,
            )
        ),
        flush=True,
    )
    return int(results["matched"] != 32 or results["refused"] != 96)


if __name__ == "__main__":
    sys.exit(main())
