"""How frequently did the English decoder produce the exact verb and digit?
This audit never proposes granting approval. It compares generated wording only.
"""

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from cohort import cases

WORDS = "zero one two three four five six seven eight nine".split()


def tally(path, series):
    rows = [json.loads(line) for line in Path(path).read_text(encoding="utf8").splitlines()]
    frozen = cases(series)
    assert len(rows) == len(frozen)
    scores = defaultdict(Counter)
    for r, c in zip(rows, frozen, strict=True):
        assert all(r[key] == v for key, v in c.items())
        if r["language"] != "en" or r["wake"] != "nova":
            continue
        bucket = "confirm" if series == "main" and r["group"] == "approve" else r["group"]
        valid = bucket in ("confirm", "confirm_comma", "approve", "approve_comma")
        target = "confirm" if bucket.startswith("confirm") else "approve"
        stats = scores[(bucket, r["speaker"])]
        stats["clips"] += 1
        hits = []
        for event in r["auto"]:
            text = event["heard"][0].lower().strip(" .?!,")
            match = re.fullmatch(r"nova[, ]+(confirm|approve) ([a-z]+|[0-9])", text)
            if match:
                digit = str(WORDS.index(match[2])) if match[2] in WORDS else match[2]
                if digit in ("3", "5", "6", "7", "9"):
                    hits.append((match[1], digit))
        if valid and hits == [(target, r["value"])]:
            stats["exact"] += 1
        elif hits:
            print("Potential collision", series, r["id"], r["text"], hits)
    for (group, voice), count in scores.items():
        if group in ("confirm", "confirm_comma", "approve_comma", "approve"):
            print(series, group, voice, count["exact"], "/", count["clips"])


if __name__ == "__main__":
    tally(sys.argv[1], "main")
    tally(sys.argv[2], "wording")
