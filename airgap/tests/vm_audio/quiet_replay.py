"""Pair opt-in low-input recognition against the stored synthetic extended baseline."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from unittest.mock import patch

from extended import ROOT, VOICE, load, pcm, recipes, variants
from stress import score
from verify_extended import BANK, counts, read, validate

CONTROLS = {"withdraw", "reject"}


def selected(condition, kind):
    return condition in ("clean", "quiet") or (condition in ("office", "overlap") and kind in CONTROLS)


def measure(folder, models_dir, baseline):
    from research.runners.utterances import Model, evaluate, listener

    models = [Model(lang, models_dir, threads=1) for lang in ("en", "he")]
    # Override only the factory used by this isolated replay. Keep the shared
    # evaluator, its other callers and the normal UI default unchanged.
    factory = partial(listener.Segmenter, quiet_mic=True)
    with ThreadPoolExecutor(max_workers=1) as pool, patch.object(listener, "Segmenter", factory):
        for i in range(len(VOICE)):
            background = load(folder, "en_1_conversation" if i % 2 == 0 else "en_0_conversation")
            for j, (name, (_, kind, _), _) in enumerate(recipes(i)):
                for condition, data in variants(load(folder, name), background, 2400 + 100 * i + j):
                    if not selected(condition, kind):
                        continue
                    raw = pcm(data)
                    digest = hashlib.sha256(raw).hexdigest()
                    if digest != baseline[name, condition]["pcm_sha256"]:
                        raise ValueError(f"PCM mismatch: {name} {condition}")
                    heard = evaluate(
                        raw, "hands", models, pool, True, distinguish_drafts=True, fast_scroll=False
                    )
                    print(
                        json.dumps(
                            dict(name=name, condition=condition, pcm_sha256=digest, heard=heard),
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )


def compare(rows, baseline):
    remaining = baseline.copy()
    pairs = {}
    for r in rows:
        key = (r["name"], r["condition"])
        if key not in remaining:
            raise ValueError(f"Unexpected or duplicate trial: {key}")
        before = remaining.pop(key)
        if r["pcm_sha256"] != before["pcm_sha256"]:
            raise ValueError(f"Different audio: {key}")
        after = dict(before, heard=r["heard"], outcome=score(*before["expected"], r["heard"]))
        pairs.setdefault(r["condition"], []).append((before, after))
    if remaining:
        raise ValueError("Missing trials")
    output = {}
    for condition, group in sorted(pairs.items()):
        output[condition] = dict(
            default=counts([a for a, b in group]),
            quiet_mic=counts([b for a, b in group]),
            gained=sum(a["outcome"] != "exact" and b["outcome"] == "exact" for a, b in group),
            lost=sum(a["outcome"] == "exact" and b["outcome"] != "exact" for a, b in group),
            wrong=[
                dict(name=a["name"], expected=a["expected"], default=a["heard"], quiet_mic=b["heard"])
                for a, b in group
                if b["outcome"] == "wrong"
            ],
        )
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--waveforms", type=Path, help="Replay the existing synthetic matrix to stdout")
    action.add_argument("--results", type=Path, default=BANK / "quiet" / "events.jsonl")
    parser.add_argument("--models", type=Path, default=ROOT / ".work/build/Nova/runtime/models/stream")
    args = parser.parse_args()
    rows = read(BANK / "extended.jsonl")
    validate(rows, None)
    baseline = {(r["name"], r["condition"]): r for r in rows if selected(r["condition"], r["expected"][0])}
    if args.waveforms:
        measure(args.waveforms, args.models, baseline)
    else:
        print(json.dumps(compare(read(args.results), baseline), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
