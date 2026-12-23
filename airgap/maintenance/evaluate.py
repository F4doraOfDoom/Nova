"""Score Nova's local suggestions on frozen fixtures. No microphone, network or desktop input."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

from offline import UserError, matching
from offline.matching import NO_MATCH, Matcher

BASE = Path(__file__).resolve().parents[1]
SETS = {
    "holdout": "a96cb8d9813320647198a0e11ea700e2a788e0b272393ccad798a898b267be99",
    "fresh": "49ef247d7ba914daa438f7713e9e0b29919795e1493b1e70d5d204187c414d35",
}


def load(name):
    data = (BASE / "tests" / f"intent_{name}.json").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != SETS[name]:
        raise ValueError(f"Frozen {name} set changed")
    return json.loads(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=SETS)
    parser.add_argument("--root", type=Path, default=BASE / ".work" / "cache" / "local")
    args = parser.parse_args()
    rows = load(args.name)
    prev = {matching.clean(row["text"]) for row in load("holdout")} if args.name == "fresh" else set()
    examples = {matching.clean(s) for _, s in matching.SAMPLES}
    counts = {"en": Counter(), "he": Counter(), "both": Counter(), "without_overlap": Counter()}
    source = hashlib.sha256(Path(matching.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    vectors = hashlib.sha256((args.root / "commands.bin").read_bytes()).hexdigest()
    start = time.perf_counter_ns()
    model = Matcher(args.root)
    print(
        f"Source {source}\nVectors {vectors}\nLoad {(time.perf_counter_ns() - start) / 1e6:.3f} ms",
        file=sys.stderr,
    )
    for i, row in enumerate(rows, 1):
        query = row["text"]
        expected = row["expect"]
        if expected and expected[0] == "art":
            expected = None  # Historical positives for removed presets.
        overlap = matching.clean(query) in prev
        in_index = matching.clean(query) in examples
        start = time.perf_counter_ns()
        try:
            cmd = model.propose(query)
            actual = [cmd.kind, cmd.value]
        except UserError as exc:
            if str(exc) != NO_MATCH:
                raise
            actual = None
        elapsed = (time.perf_counter_ns() - start) / 1e6
        if expected is None:
            result = "rejected" if actual is None else "unsupported"
        elif actual is None:
            result = "missed"
        else:
            result = "correct" if actual == expected else "wrong"
        counts[row["language"]][result] += 1
        counts["both"][result] += 1
        if not (overlap or in_index):
            counts["without_overlap"][result] += 1
        print(
            json.dumps(
                dict(
                    id=i,
                    language=row["language"],
                    text=query,
                    expected=expected,
                    actual=actual,
                    result=result,
                    earlier=overlap,
                    indexed=in_index,
                    ms=round(elapsed, 3),
                ),
                ensure_ascii=False,
            )
        )
    print(json.dumps(counts), file=sys.stderr)


if __name__ == "__main__":
    main()
