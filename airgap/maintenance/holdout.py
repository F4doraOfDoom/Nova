"""Run from airgap with python -m maintenance.holdout [model directory]. No actions are dispatched."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from offline import UserError, matching
from offline.matching import HEADERS, NO_MATCH, Matcher, signature

DATA = Path(__file__).resolve().parents[1] / "tests" / "intent_holdout.json"
FROZEN = "a96cb8d9813320647198a0e11ea700e2a788e0b272393ccad798a898b267be99"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path(".work/cache/local"))
    args = parser.parse_args()
    data = DATA.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != FROZEN:
        raise ValueError("The frozen test set changed.")
    rows = json.loads(data)
    # Preserve the original negative labels, including the now supported refresh command.
    # Four drawing presets were removed after the original trial. Keep the original
    # file frozen, but score these requests as unsupported on the released catalog.
    for row in rows:
        if row["expect"] and row["expect"][0] == "art":
            row["expect"] = None
    for language in ("en", "he"):
        cases = [r["expect"] for r in rows if r["language"] == language]
        expected = Counter((c.kind, c.value) for c in HEADERS[:11])
        if cases.count(None) != 19 or Counter(tuple(c) for c in cases if c) != expected:
            raise ValueError(
                "Expected one positive for every retained catalog entry and 19 negatives per language."
            )

    build = not (args.root / "commands.bin").exists()
    matcher = Matcher(args.root, build=build)
    print("Test set", FROZEN, "catalog", signature().hex())
    print("Matcher source", hashlib.sha256(Path(matching.__file__).read_bytes()).hexdigest())
    print("Vectors", "built in memory" if build else "loaded from commands.bin")
    totals = {"en": Counter(), "he": Counter()}
    for number, row in enumerate(rows, 1):
        language, text, expected = row["language"], row["text"], row["expect"]
        try:
            proposal = matcher.propose(text)
            actual = [proposal.kind, proposal.value]
        except UserError as exc:
            if str(exc) != NO_MATCH:
                raise
            actual = None
        if expected is None:
            result = "rejected" if actual is None else "unsupported"
        elif actual is None:
            result = "missed"
        else:
            result = "correct" if actual == expected else "wrong"
        totals[language][result] += 1
        if actual != expected:
            print(f"{number:02} {language} {result} {text!r} expected={expected} proposed={actual}")

    print("group  correct  missed  wrong  rejected  unsupported")
    totals["all"] = totals["en"] + totals["he"]
    for group, c in totals.items():
        print(
            f"{group:<6} {c['correct']:7} {c['missed']:7} {c['wrong']:6} {c['rejected']:9} {c['unsupported']:12}"
        )


if __name__ == "__main__":
    main()
