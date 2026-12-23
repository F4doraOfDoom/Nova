"""Regenerate historical command scores with the old classifier. No desktop input."""

import json

from paths import HISTORICAL_SHA, MATCHER_SHA, cache, output, pinned_text, provenance, research, verify
from study import labels, samples, score


def holdout():
    # Later test catalogues reclassified historical drawing commands.
    # Replay the published targets, without importing or consulting live test sets.
    source = research / "results/intent/historical-holdout.jsonl"
    for line in pinned_text(source, HISTORICAL_SHA).splitlines():
        row = json.loads(line)
        yield {k: row[k] for k in ("id", "language", "expected", "text")}


def main():
    pinned_text(research / "runners/legacy_matching.py", MATCHER_SHA)
    rows = list(holdout())
    verify("e5")
    from legacy_matching import HEADERS, SAMPLES, Matcher, UserError, clean
    from tokenizers import Tokenizer

    threads = {"intra_op": 3, "inter_op": 1}
    matcher = Matcher(root=cache, threads=threads["intra_op"], build=True)
    tokenizer = Tokenizer.from_file(str(cache / "tokenizer.json"))
    for _, q in SAMPLES + tuple((x[0], x[2]) for x in samples):
        q = clean(q)
        if matcher.tokenizer.encode(q) != tokenizer.encode("query: " + q).ids:
            raise ValueError("Historical tokenization mismatch")

    def classify(s):
        try:
            cmd = matcher.propose(s)
            return labels[HEADERS.index(cmd) + 1], 1
        except UserError:
            return "A", 0

    score("nova", classify, threads=threads)
    with output("historical-holdout.jsonl").open("w", encoding="utf-8", newline="\n") as dest:
        for row in rows:
            try:
                cmd = matcher.propose(row["text"])
                actual = [cmd.kind, cmd.value]
            except UserError:
                actual = None
            info = provenance("historical-holdout", row["text"], HISTORICAL_SHA, threads)
            print(json.dumps(dict(row, actual=actual, **info), ensure_ascii=False), file=dest)


if __name__ == "__main__":
    main()
