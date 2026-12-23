"""Timed CPU comparison on isolated synthetic fixtures. No requests outside loopback."""

import json
import math
import statistics
import time

from paths import fixtures, output
from PIL import Image

rows = json.loads((fixtures / "Screens/cases.json").read_bytes())


def run(model, infer, cases=rows):
    out = []
    with output(model + "-screens.jsonl").open("w", encoding="utf-8") as f:
        for i, row in enumerate([cases[0]] + cases):
            im = Image.open(fixtures / "Screens" / row["file"]).convert("RGB")
            w, h = im.size
            t = time.perf_counter_ns()
            p, extra = infer(im, row["query"])
            elapsed = round((time.perf_counter_ns() - t) / 1e6, 3)
            box = row["target"]
            if p and box:
                x, y, bw, bh = box
                ok = x <= p[0] * w < x + bw and y <= p[1] * h < y + bh
            else:
                ok = not box and p is None
            item = dict(id=i, kind=row["kind"], ok=bool(ok), ms=elapsed, xy=p, extra=extra)
            print(json.dumps(item), file=f, flush=True)
            if i > 0:
                out.append(item)
    if out:
        t = sorted(r["ms"] for r in out)
        print(
            model,
            [
                (k, sum(r["ok"] for r in out if r["kind"] == k), sum(r["kind"] == k for r in out))
                for k in sorted(set(r["kind"] for r in out))
            ],
            min(t),
            statistics.median(t),
            t[math.ceil(0.95 * len(t)) - 1],
            max(t),
            flush=True,
        )
