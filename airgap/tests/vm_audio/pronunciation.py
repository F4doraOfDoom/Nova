"""Paired clean BlueV3 replays with fixed vs automatic pronunciation."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from extended import IPA, VOICE, load, pcm, recipes
from stress import score

from research.runners.vm_audio import ROOT, render

BANK = Path(__file__).resolve().parent


def references():
    # Use only existing, exact speaker/prompt matches. Keep different rates separate.
    for line in (BANK / "stress.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["condition"] == "clean" and row["name"].startswith("he_"):
            yield row
    base = json.loads((BANK / "manifest.json").read_text(encoding="utf-8"))
    for name in sorted(base):
        if name.startswith(("he_", "mixed_")):
            yield dict(name=name, speaker="daniel", rate=1.05 if name == "mixed_tab" else 1.0, **base[name])


def matches(speaker):
    available = {}
    for name, (text, k, v), _ in recipes(VOICE.index(speaker)):
        key = ("mixed_" if name.startswith("mixed_") else "") + name.split("_", 2)[2]
        available[text] = (IPA[key], k, v)
    for ref in references():
        if speaker == ref["speaker"] and ref["text"] in available:
            phones, k, v = available[ref["text"]]
            if [k, v] != ref["expected"]:
                raise ValueError(ref)
            yield ref, phones


def generate(folder, speaker):
    rows = list(matches(speaker))
    render(
        folder,
        style=speaker,
        cases={r["name"]: (r["text"], *r["expected"]) for r, _ in rows},
        phonemes={r["name"]: phon for r, phon in rows},
        rate={r["name"]: r["rate"] for r, _ in rows},
    )


def compare(folder, automatic, models_dir):
    from research.runners.utterances import Model, evaluate

    models = [Model(lang, models_dir, threads=1) for lang in ("en", "he")]
    with ThreadPoolExecutor(max_workers=1) as pool:
        for speaker in ("daniel", "noa"):
            for row, phones in matches(speaker):
                name = row["name"]
                record = dict(
                    name=name,
                    speaker=speaker,
                    text=row["text"],
                    rate=row["rate"],
                    expected=row["expected"],
                    ipa=phones,
                )
                source = BANK if "sha256" in row else automatic
                for method, path in [("automatic", source), ("fixed", folder)]:
                    x = load(path, name)
                    raw = pcm(x)
                    digest = hashlib.sha256(raw).hexdigest()
                    if method == "automatic":
                        if source == BANK:
                            if (
                                hashlib.sha256((BANK / (name + ".wav")).read_bytes()).hexdigest()
                                != row["sha256"]
                            ):
                                raise ValueError(name)
                        elif digest != row["pcm_sha256"]:
                            raise ValueError(name)
                    heard = evaluate(
                        raw, "hands", models, pool, True, distinguish_drafts=True, fast_scroll=False
                    )
                    voiced = np.flatnonzero(np.abs(x) > 32768 * 0.01)
                    record[method] = dict(
                        pcm_sha256=digest,
                        span_ms=round((int(voiced[-1]) - int(voiced[0]) + 1) / 16),
                        heard=heard,
                        outcome=score(*row["expected"], heard),
                    )
                print(json.dumps(record, ensure_ascii=False), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument("--render", choices=("daniel", "noa"))
    group.add_argument("--compare", type=Path)
    p.add_argument("--models", type=Path, default=ROOT / ".work/build/Nova/runtime/models/stream")
    args = p.parse_args()
    if args.render:
        generate(args.folder, args.render)
    else:
        compare(args.folder, args.compare, args.models)


if __name__ == "__main__":
    main()
