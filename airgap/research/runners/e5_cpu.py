"""Airgapped CPU screen. Fresh model.run for every measured single-intent query.

The stock and comparison sessions coexist. No audio, device input or network.
Both three-thread and four-thread policies are selected explicitly.
The suffix f enables intra-op spinning only during a run. Adding d
requests dynamic blocks with base 4. Exit 1 indicates incomplete
inference or a change in decisions or tensor bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import random
import statistics
import sys
from pathlib import Path
from time import perf_counter_ns as ns
from time import process_time_ns as cpu
from time import sleep
from unittest.mock import patch

if sys.platform == "win32":
    import start

    start.prepare()

import numpy as np
import onnxruntime as ort

from offline import UserError
from offline import matching as m
from offline.policy import COUNTS
from offline.settings import local_drive

# A stock warm-up. Distinct synthetic queries plus the actual canonical inputs.
UP = "scroll up"
CANON = ("scroll down", "גלול למטה")
PAIRS = (
    ("please scroll down", "גלול למטה בבקשה"),
    ("scroll down this document", "גלול את המסמך למטה"),
    ("move lower on this page", "רד בעמוד הזה"),
    ("show more of the page below", "הצג את המשך העמוד"),
    ("go higher in this document", "גלול את הדף למעלה"),
    ("scroll up this page please", "גלול למעלה בבקשה"),
    ("switch to another window", "החלף לחלון הקודם"),
    ("show my desktop", "הצג את שולחן העבודה"),
    ("open file explorer please", "פתח בבקשה את סייר הקבצים"),
    ("move to the next tab", "עבור בבקשה ללשונית הבאה"),
    ("return to the previous tab", "חזור לטאב הקודם בבקשה"),
    ("maximize this window", "הגדל את החלון הנוכחי"),
    ("please minimize the window", "מזער בבקשה את החלון"),
    ("find a word on this page", "חפש מילה בדף הזה"),
    ("open my saved website", "פתח את האתר שלי"),
    ("create a new tab", "פתח טאב חדש"),
    ("focus the address bar", "הצג את שורת הכתובת בבקשה"),
    ("refresh the current page", "רענן את העמוד הנוכחי"),
    ("reopen the last tab", "שחזר את הלשונית האחרונה"),
    ("switch to the previous application", "עבור ליישום הקודם"),
)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


class TimedNet:
    def __init__(self, net):
        self.net = net
        self.calls = 0

    def run(self, outputs, feeds):
        self.calls += 1
        self.start = ns()
        result = self.net.run(outputs, feeds)
        self.end = ns()
        self.out = result[0]
        self.length = feeds["input_ids"].shape[1]
        return result


class Observed(m.Matcher):
    def encode(self, text):
        self.vec = super().encode(text)
        return self.vec


def execute(model, config, block, item):
    group, query_id, language, text = item
    net = model.net
    before = net.calls
    c0 = cpu()
    t0 = ns()
    try:
        cmd = model.propose(text)
        outcome = (cmd.kind, cmd.value)
    except UserError as exc:
        if str(exc) != m.NO_MATCH:
            raise
        outcome = None
    t1 = ns()
    c1 = cpu()
    calls = net.calls - before
    row = dict(
        kind="query",
        config=config,
        block=block,
        group=group,
        query=query_id,
        lang=language,
        decision=outcome,
        calls=calls,
        total_us=(t1 - t0) / 1000,
        cpu_us=(c1 - c0) / 1000,
    )
    if calls == 1:
        row.update(
            pre_us=(net.start - t0) / 1000,
            onnx_us=(net.end - net.start) / 1000,
            post_us=(t1 - net.end) / 1000,
            tokens=net.length,
            raw_sha=digest(net.out.tobytes()),
            vector_sha=digest(model.vec.tobytes()),
        )
    emit(**row)
    if calls != 1:
        raise RuntimeError(f"Expected exactly one inference on query {query_id}, got {calls}")
    if group == "canonical" and outcome != ("scroll", "down"):
        raise RuntimeError(f"Canonical decision failed on {language}")
    if group == "warmup" and outcome != ("scroll", "up"):
        raise RuntimeError("Stock warmup failed")
    return row


def load(config, brain):
    native = ort.InferenceSession

    def create(*args, **kwargs):
        opts = kwargs["sess_options"]
        if "d" in config:
            opts.add_session_config_entry("session.dynamic_block_base", "4")
        return native(*args, **kwargs)

    start = ns()
    with patch.object(ort, "InferenceSession", create):
        model = Observed(brain, threads=int(config.rstrip("fd")), active="f" in config)
    emit(
        kind="session",
        config=config,
        block=-1,
        threads=int(config.rstrip("fd")),
        load_ms=(ns() - start) / 1e6,
        shapes={i.name: i.shape for i in model.net.get_inputs()},
    )
    model.net = TimedNet(model.net)
    return model


def summarize(rows):
    values = sorted(r["total_us"] / 1000 for r in rows)
    return dict(
        count=len(rows),
        median_ms=statistics.median(values),
        p95_ms=values[math.ceil(0.95 * len(values)) - 1] if len(values) >= 20 else None,
        worst_ms=max(values),
        median_onnx_ms=statistics.median(r["onnx_us"] for r in rows) / 1000,
        mean_cpu_ms=statistics.mean(r["cpu_us"] for r in rows) / 1000,
        declined=sum(r["decision"] is None for r in rows),
        calls=sum(r["calls"] for r in rows),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("candidate", choices=("1", "2", "4", "6", "2f", "3f", "3fd", "4f", "4fd"))
    parser.add_argument("--idle-ms", type=int, default=175)
    parser.add_argument("--pairs", type=int, default=30, help="English and Hebrew canonical pairs per session")
    parser.add_argument("--seed", type=int, default=37)
    parser.add_argument("--single", action="store_true", help="Only canonical scroll-down trials after warm-up")
    parser.add_argument("--brain", type=Path, default=m.BRAIN)
    args = parser.parse_args()
    if not (0 <= args.idle_ms <= 5000 and 1 <= args.pairs <= 500):
        parser.error("Choose 0–5000 ms and 1–500 pairs.")
    root = local_drive(args.brain.absolute())
    COUNTS.install()
    initial = COUNTS.lookups, COUNTS.external_attempts
    configs = ["3", args.candidate]
    rr = random.Random(args.seed)
    rr.shuffle(configs)
    emit(
        kind="experiment",
        architecture=platform.machine(),
        ort=ort.__version__,
        numpy=np.__version__,
        python=sys.version.split()[0],
        model_sha=m.MODEL_SHA,
        idle_ms=args.idle_ms,
        seed=args.seed,
        load_order=configs,
        scope="synthetic warm CPU inference only",
    )
    models = {}
    for config in configs:
        models[config] = load(config, root)
        execute(models[config], config, -1, ("warmup", "stock", "en", UP))
    trials = []
    if not args.single:
        trials = [
            ("unique", str(i) + lang, lang, pair[j])
            for i, pair in enumerate(PAIRS)
            for j, lang in enumerate(("en", "he"))
        ]
    trials.extend(
        ("canonical", "c" + str(i) + lang, lang, CANON[j])
        for i in range(args.pairs)
        for j, lang in enumerate(("en", "he"))
    )
    rr.shuffle(trials)
    order = [i % 2 for i in range(len(trials))]
    rr.shuffle(order)
    idle = {key: [] for key in configs}
    rows = {key: [] for key in configs}
    last = configs[-1]
    for trial, (reverse, item) in enumerate(zip(order, trials, strict=True)):
        for key in configs[::-1] if reverse else configs:
            t = cpu()
            sleep(args.idle_ms / 1000)
            idle[last].append((cpu() - t) / 1000)
            rows[key].append(execute(models[key], key, trial, item))
            last = key
    for key, events in rows.items():
        for group in ("canonical", "unique", "all"):
            subset = [r for r in events if group in (r["group"], "all")]
            if subset:
                emit(kind="summary", config=key, group=group, **summarize(subset))
        emit(kind="post_call_idle", config=key, mean_cpu_us=statistics.mean(idle[key]), samples=len(idle[key]))
    comparisons = list(zip(rows["3"], rows[args.candidate], strict=True))
    changes = {
        field: sum(a[field] != b[field] for a, b in comparisons)
        for field in ("raw_sha", "vector_sha", "decision")
    }
    savings = [(a["total_us"] - b["total_us"]) / 1000 for a, b in comparisons]
    offline = initial == (COUNTS.lookups, COUNTS.external_attempts)
    emit(
        kind="comparison",
        candidate=args.candidate,
        matched=len(savings),
        faster=sum(x > 0 for x in savings),
        median_saved_ms=statistics.median(savings),
        changes=changes,
        offline=offline,
    )
    return int(any(changes.values()) or not offline)


if __name__ == "__main__":
    raise SystemExit(main())
