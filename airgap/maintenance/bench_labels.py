"""Measure every shipped local command without the network, audio or live input."""

from __future__ import annotations

import json
import time
from pathlib import Path

from offline import UserError
from offline.matching import HEADERS, SAMPLES, Matcher


def main():
    matcher = Matcher(Path(".work/cache/local"))
    hits = 0
    for i, (index, s) in enumerate(SAMPLES):
        expected = HEADERS[index]
        t = time.perf_counter_ns()
        try:
            actual = matcher.propose(s)
        except UserError:
            actual = None
        ok = expected == actual
        hits += int(ok)
        print(
            json.dumps(
                {
                    "sample": i,
                    "profile": "catalog",
                    "ms": round((time.perf_counter_ns() - t) / 1e6, 3),
                    "ok": ok,
                    "wanted": [expected.kind, expected.value],
                    "got": [actual.kind, actual.value] if actual else None,
                    "query": s,
                },
                ensure_ascii=False,
            )
        )
    print(f"{hits}/{len(SAMPLES)} catalog prompts. These examples are part of the command index.")


if __name__ == "__main__":
    main()
