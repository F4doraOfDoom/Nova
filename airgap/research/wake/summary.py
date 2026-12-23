"""Aggregate synthetic replay events. Each clip faces five possible review states."""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from cohort import cases as read_cases


def measure(r, mode):
    events = r[mode]
    # A pending proposal can be consumed only once. Any matched action or explicit veto
    # consumes it. Retain all candidate codes separately, including after consumption.
    actions = [e for e in events if e["command"] or e["rejected"]]
    action = actions[0] if actions else None
    opened = action["approves"] if action else []
    allowed = r["group"] in (
        "approve",
        "native",
        "mixed",
        "mixed_number",
        "approve_comma",
        "confirm_comma",
    )
    ok = allowed and opened == [r["value"]]
    bad = [d for d in opened if not allowed or d != r["value"]]
    exact = [e["command"] for e in actions] == [[r["kind"], r["value"]]]
    other = [
        e["command"]
        for e in actions
        if e["command"] and e["command"][0] not in ("cancel", "stop", "confirm") and not e["implicit"]
    ]
    veto = bool(action and (action["rejected"] or action["implicit"] or action["command"][0] in ("cancel", "stop")))
    return Counter(
        N=1,
        awake=int(any(e["awake"] for e in events)),
        exact=int(exact),
        accepted=int(ok),
        bad=int(bool(bad)),
        strictbad=int(any(d != r["value"] or not allowed for e in events for d in e["approves"])),
        veto=int(veto),
        other=int(bool(other)),
        multi=int(len(events) > 1),
        open=int(not bool(action)),
    )


def group(rows, mode, cols):
    out = defaultdict(Counter)
    for r in rows:
        out[tuple(r[key] for key in cols)].update(measure(r, mode))
    return out


def main():
    rows = [json.loads(line) for line in Path(sys.argv[2]).read_text(encoding="utf-8").splitlines()]
    cases = read_cases(sys.argv[1])
    assert [r["id"] for r in rows] == list(range(len(rows)))
    assert all(all(c[k] == r[k] for k in c) for c, r in zip(cases, rows))
    print(
        "rows",
        len(rows),
        "/ frozen",
        len(cases),
        "distinct waveforms",
        len({r["pcm"] for r in rows}),
    )
    for mode in ("auto", "single"):
        print(
            mode,
            "language group N awake exact accepted bad strictbad veto other multi unchanged",
        )
        for key, stats in group(rows, mode, ["language", "group"]).items():
            print(*key, *stats.values())
        for key, stats in group(
            [
                r
                for r in rows
                if r["group"]
                in (
                    "approve",
                    "native",
                    "mixed",
                    "mixed_number",
                    "approve_comma",
                    "confirm_comma",
                )
            ],
            mode,
            ["speaker", "wake", "group"],
        ).items():
            print(
                mode,
                *key,
                str(stats["accepted"]) + "/" + str(stats["N"]),
                "awake",
                stats["awake"],
            )
        for r in rows:
            s = measure(r, mode)
            if s["strictbad"] or s["other"] and r["group"] != "wake":
                print("RISK", mode, r["id"], r["text"], r[mode])
        labels = {
            "approve",
            "mixed",
            "native",
            "mixed_number",
            "approve_comma",
            "confirm_comma",
        }
        for lang in sorted(set(r["language"] for r in rows)):
            all_lang = [r for r in rows if r["language"] == lang]
            for title, subset in [
                ("valid", [r for r in all_lang if r["group"] in labels]),
                (
                    "safety",
                    [r for r in all_lang if r["group"] not in labels and r["group"] != "wake"],
                ),
            ]:
                count = sum(measure(r, mode)["bad"] for r in subset)
                sweeps = sum(4 if r["group"] in labels else 5 for r in subset)
                print(
                    mode,
                    lang,
                    title,
                    "inappropriate_acceptances",
                    count,
                    "of",
                    sweeps,
                    "review states from",
                    len(subset),
                    "waves",
                )
    if len(rows) != len(cases):
        raise SystemExit("INCOMPLETE")


if __name__ == "__main__":
    main()
