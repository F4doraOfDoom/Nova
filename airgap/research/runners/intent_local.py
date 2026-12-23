"""Non-executing local comparison on command gold text. No training on either evaluation set."""

import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
from intent_probe import apply_key_rules
from sealed import load

from offline import UserError, acceptance, matching
from offline.voice_commands import ALIASES, CHORDS, NAMES, SCROLL

ROOT = Path(__file__).resolve().parents[2]


def prototypes():
    # No held-out prompts, labels or thresholds are used to construct the library.
    samples = {(p, cmd.kind, cmd.value) for cmd, text in matching.CATALOG for p in text.split("|")}
    samples.update((k, "key", k) for k in CHORDS)
    samples.update((p, "key", k) for p, k in ALIASES.items() if k in CHORDS)
    samples.update((p, "scroll", side) for p, side in SCROLL.items())
    samples.update(("switch to " + p, "app", app) for p, app in NAMES.items())
    return sorted(samples)


def scoped(key, app):
    return tuple(apply_key_rules(":".join(key), app).split(":", 1))


def evaluate(name, model, library, labels):
    rows = [r for r in load(name) if r["kind"] not in ("draft", "type")]
    tally = {key: Counter() for key in ("parser", "nearest", "margin", "nearest_scoped", "margin_scoped")}
    times = []
    for row in rows:
        start = time.perf_counter()
        try:
            vector = model.encode(matching.clean(row["text"]))
        except UserError:
            vector = None
        if vector is None:
            vector = np.zeros(library.shape[1], dtype=np.float32)
        sims = np.einsum("ij,j->i", library, vector, optimize=False)
        first = int(np.argmax(sims))
        key = labels[first]
        runner = max(s for s, label in zip(sims, labels, strict=True) if label != key)
        safe = key if sims[first] >= 0.85 and sims[first] - runner >= 0.03 else ("reject", "")
        if not vector.any():
            key = safe = ("reject", "")
        times.append(1000 * (time.perf_counter() - start))
        for method, pred in (
            ("parser", acceptance.decide(row["text"], row["context"], "push")),
            ("nearest", key),
            ("margin", safe),
            ("nearest_scoped", scoped(key, row["context"])),
            ("margin_scoped", scoped(safe, row["context"])),
        ):
            gold = (row["kind"], row["value"])
            outcome = (
                ("inert" if gold[0] == "reject" else "exact")
                if pred == gold
                else ("false_positive" if gold[0] == "reject" else "miss" if pred[0] == "reject" else "wrong")
            )
            tally[method][outcome] += 1
    return dict(
        dataset=name,
        n=len(rows),
        examples=len(labels),
        candidate_count=len(set(labels)),
        tally=tally,
        warm_cpu_wall_ms=np.percentile(times, [50, 95]).tolist(),
    )


if __name__ == "__main__":
    # Existing positive example index only. The unguarded nearest result intentionally exposes
    # errors. Neither arm can actuate Windows, supply approval, or participate in dispatch.
    model = matching.Matcher(ROOT / ".work/build/Nova/runtime/brain", threads=2, active=False)
    examples = prototypes()
    labels, vectors = [], []
    for phrase, kind, value in examples:
        try:
            vectors.append(model.encode(matching.clean(phrase)))
        except UserError:
            continue
        labels.append((kind, value))
    print(json.dumps({"unencodable_examples": len(examples) - len(labels)}))
    library = np.stack(vectors)
    for dataset in ("fresh", "next"):
        print(json.dumps(evaluate(dataset, model, library, labels)), flush=True)
