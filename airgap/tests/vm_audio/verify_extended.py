"""Verify the trial matrix and reproduce aggregate counts without inference."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

from extended import VOICE, load, pcm, recipes, variants
from stress import score

BANK = Path(__file__).resolve().parent
CONDITIONS = ("clean", "quiet", "overload", "room", "office", "overlap", "late_start")


def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def validate(rows, folder):
    by_trial = {(r["name"], r["condition"]): r for r in rows}
    if len(rows) != len(by_trial):
        raise ValueError("Duplicate trial")
    for i, speaker in enumerate(VOICE):
        if folder:
            background = load(folder, "en_1_conversation" if i % 2 == 0 else "en_0_conversation")
        for j, (name, (text, k, v), rate) in enumerate(recipes(i)):
            if folder:
                hashes = {
                    c: hashlib.sha256(pcm(y)).hexdigest()
                    for c, y in variants(load(folder, name), background, 2400 + 100 * i + j)
                }
            for cond in CONDITIONS:
                r = by_trial.pop((name, cond))
                if folder and hashes[cond] != r["pcm_sha256"]:
                    raise ValueError(f"PCM mismatch: {name} {cond}")
                if (r["speaker"], r["text"], r["rate"], r["expected"], r["outcome"]) != (
                    speaker,
                    text,
                    rate,
                    [k, v],
                    score(k, v, r["heard"]),
                ):
                    raise ValueError(f"Invalid recipe or outcome: {name} {cond}")
    if by_trial:
        raise ValueError("Unexpected trial")


def counts(rows):
    c = Counter(r["outcome"] for r in rows)
    command = c["exact"] + c["omission"] + c["wrong"]
    withdrawal = sum(r["expected"][0] == "withdraw" for r in rows)
    inert = len(rows) - command - withdrawal
    return dict(
        trials=len(rows),
        commands=command,
        exact=c["exact"],
        omissions=c["omission"],
        wrong=c["wrong"],
        negatives=inert,
        negative_events=inert - c["inert"],
        withdrawals=withdrawal,
        unsafe_withdrawals=withdrawal - c["withdraw_safe"],
        silent_withdrawals=sum(r["expected"][0] == "withdraw" and not r["heard"] for r in rows),
        unexpected_confirmations=sum(
            k == "confirm" and r["expected"] != [k, v] for r in rows for k, v in r["heard"]
        ),
    )


def group(rows, key):
    return {v: counts([r for r in rows if key(r) == v]) for v in sorted({key(r) for r in rows})}


def compare(pairs):
    if len(pairs) != 26 or len(set(r["name"] for r in pairs)) != len(pairs):
        raise ValueError("Missing or duplicate pronunciation pairs")
    for p in pairs:
        for method in ("fixed", "automatic"):
            if p[method]["outcome"] != score(*p["expected"], p[method]["heard"]):
                raise ValueError(p["name"])
    changes = [p["name"] for p in pairs if p["fixed"]["heard"] != p["automatic"]["heard"]]
    diffs = [abs(p["fixed"]["span_ms"] - p["automatic"]["span_ms"]) for p in pairs]
    return dict(
        pairs=len(pairs),
        different_routes=changes,
        median_absolute_span_change_ms=median(diffs),
        max_absolute_span_change_ms=max(diffs),
        **{m: dict(Counter(p[m]["outcome"] for p in pairs)) for m in ["automatic", "fixed"]},
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--waveforms", type=Path)
    p.add_argument("--results", type=Path, default=BANK)
    args = p.parse_args()
    rows = read(args.results / "extended.jsonl")
    validate(rows, args.waveforms)

    def lang(r):
        return r["name"].split("_")[0]

    result = dict(
        all=counts(rows),
        condition=group(rows, lambda r: r["condition"]),
        language=group(rows, lang),
        by_language_condition=group(rows, lambda r: lang(r) + "_" + r["condition"]),
        speaker=group(rows, lambda r: r["speaker"]),
        rate=group(rows, lambda r: r["rate"]),
        scenario=group(rows, lambda r: ("mixed_" if lang(r) == "mixed" else "") + r["name"].split("_", 2)[2]),
        pronunciation=compare(read(args.results / "pronunciation.jsonl")),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
