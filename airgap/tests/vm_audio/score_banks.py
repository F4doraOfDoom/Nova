"""Read-only scoring of the bilingual WAV bank and Opus text prompts."""

import argparse
import hashlib
import json
import wave
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from stress import score

BANK = Path(__file__).resolve().parent
DEFAULT_MODELS = BANK.parents[1] / ".work/cache/stream"
RESULTS = BANK / "scored_banks.json"
CATEGORIES = {
    "exact": "correct",
    "inert": "correct",
    "omission": "omitted",
    "wrong": "wrong",
    "false_positive": "unexpected",
}


def outcome(expected, heard):
    """One exact command, or no events for a reject. Never normalize words."""
    return CATEGORIES[score(*expected, heard)]


def summarize(records):
    counts = Counter(row["outcome"] for row in records.values())
    negatives = [r for r in records.values() if r["expected"][0] == "reject"]
    return dict(
        trials=len(records),
        **{key: counts[key] for key in ("correct", "omitted", "wrong", "unexpected")},
        commands=len(records) - len(negatives),
        exact_commands=counts["correct"] - len(negatives) + counts["unexpected"],
        negatives=len(negatives),
        inert=len(negatives) - counts["unexpected"],
    )


def read_pcm(path, digest):
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Waveform digest mismatch: {path.name}")
    with wave.open(str(path)) as wav:
        if wav.getparams()[:3] != (1, 2, 16000) or wav.getcomptype() != "NONE":
            raise ValueError(f"Expected mono PCM16 at 16 kHz: {path.name}")
        pcm = wav.readframes(wav.getnframes())
        if not pcm or len(pcm) != wav.getnframes() * 2:
            raise ValueError(f"Empty or incomplete waveform: {path.name}")
        return pcm


def bilingual(models_dir):
    from research.runners.utterances import Model, evaluate

    folder = BANK / "bilingual"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if sorted(manifest) != [f"bilingual_{i:02}" for i in range(1, 21)]:
        raise ValueError("Expected exactly 20 bilingual rows")
    models = [Model(lang, models_dir, threads=1) for lang in ("en", "he")]
    records = {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        for name, original in manifest.items():
            expected = original["expected"]
            previous = outcome(expected, original["heard"])
            if (previous == "correct") != original["matches"]:
                raise ValueError(f"Inconsistent saved outcome: {name}")
            pcm = read_pcm(folder / (name + ".wav"), original["sha256"])
            trace = {"segments": [], "hypotheses": []}
            heard = evaluate(
                pcm, "hands", models, pool, True, trace, distinguish_drafts=True, fast_scroll=False
            )
            records[name] = dict(
                text=original["text"],
                sha256=original["sha256"],
                expected=expected,
                original_heard=original["heard"],
                original_outcome=previous,
                heard=heard,
                outcome=outcome(expected, heard),
                last_decoder_texts=trace["hypotheses"][-1]["texts"] if trace["hypotheses"] else None,
            )
    return dict(
        input="synthetic_audio",
        original_summary=summarize({k: dict(r, outcome=r["original_outcome"]) for k, r in records.items()}),
        changed_events=[name for name, r in records.items() if r["heard"] != r["original_heard"]],
        summary=summarize(records),
        records=records,
    )


def prompts(lines):
    rows = {}
    for line in lines:
        key, text, label = line.split("|")
        kind, _, value = label.partition(" ")
        if key in rows or not text.strip() or not kind or (key.startswith("N") != (label == "reject")):
            raise ValueError(f"Malformed or duplicate Opus prompt: {key}")
        rows[key] = (text, label, [kind, value])
    if list(rows) != [f"{group}{i:02}" for group, size in [("N", 36), ("P", 12)] for i in range(1, size + 1)]:
        raise ValueError("Expected N01–N36 and P01–P12 in order")
    return rows


def opus():
    from offline.listener import choose
    from offline.mixed import draft_command

    records = {}
    for key, (text, label, expected) in prompts(
        (BANK / "opus.psv").read_text(encoding="utf-8").splitlines()
    ).items():
        command, awake, _ = choose((text,), True)
        if awake:
            command = draft_command(command, (text,), True, "nova")
        heard = [[command.kind, command.value]] if command else []
        records[key] = dict(
            text=text, original_label=label, expected=expected, heard=heard, outcome=outcome(expected, heard)
        )
    return dict(input="text_only", summary=summarize(records), records=records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bank", choices=("bilingual", "opus", "all"), default="all")
    parser.add_argument("--models", type=Path, default=DEFAULT_MODELS)
    parser.add_argument("--check", action="store_true", help="Fail on differences from the stored replay")
    args = parser.parse_args()
    result = {}
    if args.bank != "opus":
        result["bilingual"] = bilingual(args.models)
    if args.bank != "bilingual":
        result["opus"] = opus()
    if args.check:
        baseline = json.loads(RESULTS.read_text(encoding="utf-8"))
        changed = []
        for bank, r in result.items():
            print(bank, json.dumps(r["summary"]))
            if baseline[bank] != r:
                changed.append(bank)
        if changed:
            raise SystemExit(
                "Replay changed for " + ", ".join(changed) + ". Run without --check for the full JSON."
            )
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
