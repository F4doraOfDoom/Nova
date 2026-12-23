"""Rebuild MODEL-RESULTS.md from historical files, with no model or network access."""

import argparse
import hashlib
import json
import math
import re
import struct
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean, median

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
OUTPUT = ROOT / "MODEL-RESULTS.md"
TIMES = ["Best", "Median", "p95", "Max"]
GROUPS = ("intent", "grounding", "latency", "game")


def require(test, message):
    if not test:
        raise ValueError(message)


def lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def records(path):
    rows = [json.loads(line) for line in lines(path)]
    require(rows, f"Empty file {path}")
    for row in rows:
        if "ms" in row:
            numbers([row["ms"]])
    return rows


def fraction(rows, key="ok"):
    return f"{sum(row[key] for row in rows)}/{len(rows)}" if rows else "—"


def numbers(values):
    vals = list(values)
    require(all(math.isfinite(v) and v >= 0 for v in vals), "Invalid time")
    return [f"{v:,.3f}" for v in vals]


def times(rows, key="ms"):
    values = sorted(row[key] for row in rows)
    require(all(math.isfinite(v) and v >= 0 for v in values), key)
    if not values:
        return ["—"] * 4
    return numbers([values[0], median(values), values[math.ceil(0.95 * len(values)) - 1], values[-1]])


def table(headers, rows):
    def render(row):
        require(len(row) == len(headers), f"Wrong column count {row}")
        return "| " + " | ".join(str(x).replace("|", r"\|") for x in row) + " |"

    return "\n".join(map(render, [headers, ["---"] * len(headers), *rows]))


def subset(rows, key, value):
    return [r for r in rows if r[key] == value]


# Independent of runners/paths.py. Review these locks before comparing a
# revised experiment with any retained request set or legacy matcher.
REQUESTS_SHA = "ab0fc263a9f82842606d10d411183bafd612feed55504564ddad58ac58e92eac"
HISTORICAL_SHA = "b45cc8bf347e40929a71f4edd5c1fce8054e7bc4b03d7bd83f5219487d80479a"
MATCHER_SHA = "df55132a1956c98b0a553826f12beb85aeef19fc552f6563f431750de5fcd271"


def pinned(path, expected):
    data = path.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == expected, "Changed replay fixture " + path.name)
    return data.decode("utf-8")


def verify_replay(path):
    """Validate a new scratch log against the retained schedule without a model."""
    name = path.stem
    if name in {"q3", "q17", "q35", "lg"}:
        settings = {"decode": 4, "batch": 4}
    elif name in {"nova", "historical-holdout"}:
        pinned(ROOT / "runners/legacy_matching.py", MATCHER_SHA)
        settings = {"intra_op": 3, "inter_op": 1}
    elif name in {"e5.onnx", "model_int8.onnx"}:
        settings = {"intra_op": 2, "inter_op": 1}
    else:
        raise ValueError("Unknown replay filename " + path.name)
    data = records(path)
    if name == "historical-holdout":
        digest = HISTORICAL_SHA
        lines = pinned(RESULTS / "intent/historical-holdout.jsonl", digest).splitlines()
        expected = [{k: r[k] for k in ("id", "text", "language", "expected")} for r in map(json.loads, lines)]
    else:
        digest = REQUESTS_SHA
        text = pinned(ROOT / "fixtures/requests.pydata", digest)
        cases = [line.split("|") for line in text.strip().split("\n\n")[1].splitlines()]
        expected = [dict(lang="warm", want="C", prompt="scroll up")]
        expected.extend(
            dict(lang=lang, want=r[0], prompt=r[col]) for col, lang in enumerate("eh", 1) for r in cases
        )
    require(len(data) == len(expected), "Incomplete replay " + name)
    for i, (saved, reference) in enumerate(zip(data, expected, strict=True), 1):
        prompt = reference.get("text") or reference["prompt"]
        reference.update(
            prompt=prompt,
            replay=name,
            threads=settings,
            fixture_sha256=digest,
            prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        )
        if name == "historical-holdout":
            require("actual" in saved, "Missing historical prediction")
            actual = saved["actual"]
            require(
                actual is None
                or (type(actual) is list and len(actual) == 2 and all(isinstance(v, str) for v in actual)),
                name,
            )
        else:
            require("got" in saved and "ms" in saved, "Missing classifier result or timing")
            reference.update(trial=i, ok=saved["got"] == reference["want"])
            require(isinstance(saved["got"], str) and duration(saved["ms"]), name)
        require(reference.keys() <= saved.keys(), f"Missing replay evidence in {name} row {i}")
        fields = {k: saved[k] for k in reference}
        require(
            json.dumps(fields, sort_keys=True) == json.dumps(reference, sort_keys=True),
            f"Replay mismatch in {name} row {i}",
        )
    return len(data)


def intent(files, models):
    lookup = {"model_int8.onnx": "e5q", "e5.onnx": "e5"}
    spec = pinned(ROOT / "fixtures/requests.pydata", REQUESTS_SHA).strip().split("\n\n")[1]
    expected = [(lang, line.split("|")[0]) for lang in "eh" for line in spec.splitlines()]
    pinned(RESULTS / "intent/historical-holdout.jsonl", HISTORICAL_SHA)
    pinned(ROOT / "runners/legacy_matching.py", MATCHER_SHA)
    scores, studies = [], {}
    for path in files:
        rows = records(path)
        name = path.stem
        if "expected" in rows[0]:
            studies[name] = rows
            continue
        first, *cases = rows
        require(first["lang"] == "warm" and [(r["lang"], r["want"]) for r in cases] == expected, name)
        require(all(r["ok"] is (r["want"] == r["got"]) for r in rows), name)
        model = "Legacy Nova matcher" if name == "nova" else models[lookup.get(name, name)]["id"]
        scores.append(
            [
                f"{model} ({name})",
                fraction(cases),
                fraction(subset(cases, "lang", "e")),
                fraction(subset(cases, "lang", "h")),
                fraction([r for r in cases if r["want"] != "A"]),
                fraction(subset(cases, "want", "A")),
                *times(cases),
            ]
        )

    yield "## Text intent classification"
    yield (
        "The archived runs agree with the language and expected-letter sequence in [the retained fixture](fixtures/requests.pydata). "
        "They omit the requests themselves, fixture digests and thread settings. Identical wording across models and "
        "the original runtime configuration cannot be verified. Model names below follow the file names and manifest. "
        "One labelled warm-up per run is excluded. Exact letter matches count, including A for refusal. "
        "Action and refusal columns split the same cases as the language columns."
    )
    yield table(["Model and file stem", "All", "EN", "HE", "Action", "Refusal", *TIMES], scores)
    yield (
        "The retained [server runner](runners/study.py) requests four CPU threads each for decoding and batching, "
        "a 2,048-token context and seed 42. Qwen uses prompt caching and a one-letter grammar. Laya uses a choice "
        "API with English criteria. The [embedding runner](runners/find.py) requests two ONNX intra-op threads and "
        "one inter-op thread. [Legacy Nova](runners/historical.py) requests three and one respectively and adds "
        "a phrase catalogue, filters, similarity and margin thresholds. The replay timer covers the classifier call. "
        "These settings describe the retained code only. Historical drawing commands are outside current support."
    )

    yield "## Replayed request sets"
    yield (
        "Scores compare the entire expected and returned action pair, including a correct refusal when both are null. "
        "Missed means an expected action was declined. Wrong means a different action was proposed. False accepts count "
        "proposals on requests that required refusal. All recorded requests are included, even those marked earlier."
    )
    counts = []
    replay_order = ["historical-holdout", "holdout-before", "holdout-after", "fresh-before", "fresh-after"]
    require(set(studies) == set(replay_order), "Review request sets")
    for name in replay_order:
        rows = studies[name]
        require([r["id"] for r in rows] == list(range(1, len(rows) + 1)), name)
        outcomes = Counter()
        for r in rows:
            wanted, got = r["expected"], r["actual"]
            if wanted is None:
                result = "rejected" if got is None else "unsupported"
            else:
                result = "correct" if wanted == got else "missed" if got is None else "wrong"
            outcomes[result] += 1
            require(r.get("result", result) == result, name)
            r["ok"] = wanted == got
        valid = [r for r in rows if r["expected"] is not None]
        timings = [r for r in rows if "ms" in r]
        counts.append(
            [
                name,
                fraction(rows),
                fraction(subset(rows, "language", "en")),
                fraction(subset(rows, "language", "he")),
                fraction(valid),
                fraction(subset(rows, "expected", None)),
                outcomes["missed"],
                outcomes["wrong"],
                outcomes["unsupported"],
                len(timings),
                *times(timings),
            ]
        )
    yield table(
        ["Run", "All", "EN", "HE", "Action", "Refusal", "Missed", "Wrong", "False accepts", "Timed", *TIMES],
        counts,
    )
    for a, b in (
        ("historical-holdout", "holdout-before"),
        ("holdout-before", "holdout-after"),
        ("fresh-before", "fresh-after"),
    ):
        pairs = list(zip(studies[a], studies[b], strict=True))
        require(all(x[k] == y[k] for x, y in pairs for k in ("id", "language", "text")), f"Unaligned {a}, {b}")
        same = [(x, y) for x, y in pairs if x["expected"] == y["expected"]]
        changed = [str(x["id"]) for x, y in pairs if x["expected"] != y["expected"]]
        revised = sum(x["actual"] != y["actual"] for x, y in same)
        note = f"{a} → {b}. "
        if changed:
            note += f"Excluded {len(changed)} relabelled rows from this comparison only (IDs {', '.join(changed)}). "
        note += f"On {len(same)} unchanged labels, {revised} outputs changed. Exact scores were "
        note += f"{fraction([x for x, _ in same])} and {fraction([y for _, y in same])}."
        yield note
    art = sum(
        x["expected"] is not None and x["expected"][0] == "art" and y["expected"] is None
        for x, y in zip(studies["historical-holdout"], studies["holdout-before"], strict=True)
    )
    fresh = [studies[name] for name in ("fresh-before", "fresh-after")]
    yield "### Separating earlier requests"
    yield (
        "The two files labelled fresh each include earlier requests. The split follows the saved earlier flag. "
        "An unflagged row has no independent guarantee of novelty. The table above retains the complete file totals."
    )
    yield table(["Run", "Earlier flag", "Exact", "Actions", "Refusals"], fresh_groups(*fresh))
    yield (
        "The historical holdout has no timings. A [frozen matcher replay](runners/historical.py) is available. "
        f"{art} drawing targets became refusals in the later set. "
        "Before and after are file labels, with no independent evidence here of blind evaluation or a particular build."
    )


def fresh_groups(before, after):
    for a, b in zip(before, after, strict=True):
        require(type(a["earlier"]) is bool and a["earlier"] is b["earlier"], "Earlier flag changed")
    for flag in (False, True):
        for name, data in (("fresh-before", before), ("fresh-after", after)):
            rows = [dict(r, ok=r["expected"] == r["actual"]) for r in data if r["earlier"] is flag]
            actions = [r for r in rows if r["expected"] is not None]
            yield [
                name,
                str(flag).lower(),
                fraction(rows),
                fraction(actions),
                fraction(subset(rows, "expected", None)),
            ]


def grounding(files, models):
    yield "## Screen targets"
    yield (
        "Each run uses three synthetic Qt panels. [The scorer](runners/measure.py) discards ID 0, a repeat of the first query. "
        "A point must land inside the target rectangle. An absent target requires explicit null. Empty coordinate lists "
        "count as failures even for absent controls. Invalid counts those empty lists. Times cover inference on an "
        "already loaded image. These probes did not operate a desktop."
    )
    base = ROOT / "fixtures/Screens"
    cases = json.loads((base / "cases.json").read_bytes())
    sizes = {}
    for filename in {c["file"] for c in cases}:
        with (base / filename).open("rb") as f:
            head = f.read(24)
        require(head[:8] == b"\x89PNG\r\n\x1a\n", filename)
        sizes[filename] = struct.unpack(">II", head[16:])
    scores = []
    for path in files:
        if path.name == "hebrew-screen.jsonl":
            hebrew = records(path)
            continue
        if path.name == "paddle.txt":
            paddle = lines(path)
            continue
        name = path.name.removesuffix("-screens.jsonl")
        rows = records(path)
        for i, (r, c) in enumerate(zip(rows, [cases[0], *cases], strict=True)):
            require(r["id"] == i and r["kind"] == c["kind"], name)
            point, box = r["xy"], c["target"]
            hit = point is None and box is None
            if point and box:
                x, y, width, height = box
                w, h = sizes[c["file"]]
                hit = x <= point[0] * w < x + width and y <= point[1] * h < y + height
            require(r["ok"] is hit, f"Grounding mismatch {name} {i}")
        cases_run = rows[1:]
        model = "OCR" if name.startswith("ocr") else models["go" if name == "go2" else name]["id"]
        scores.append(
            [
                f"{model} ({name})",
                fraction(cases_run),
                *(fraction(subset(cases_run, "kind", kind)) for kind in ("icon", "text", "Hebrew", "absent")),
                len(subset(cases_run, "xy", [])),
                *times(cases_run),
            ]
        )
    yield table(["Model and run", "All", "Icons", "Text", "HE query", "Absent", "Invalid", *TIMES], scores)
    yield (
        "The Hebrew query asks for the English Cancel button on each panel. It tests label mapping. "
        "The OCR records do not specify exact detector and recognizer checkpoints. "
        "OCR numbers denote the image size limit. [The OCR runner](runners/ocrtest.py) disables Hebrew recognition "
        "and maps lookup errors to null, which earns credit on absent targets. The two GoClick files are separate attempts. "
        "The [ONNX runner](runners/onvision.py) emits go2. The [VLM runner](runners/vlm.py) includes PNG encoding and loopback HTTP, disables prompt caching "
        "and constrains output to a point or NONE. Different model interfaces make direct speed comparisons approximate."
    )
    yield "### OCR diagnostics"
    require(
        all(r["model"] == "mobile-word/rec.onnx" and "load_error" not in r for r in hebrew),
        "Review new Hebrew OCR model or load failure",
    )
    probes = [r for r in hebrew if "batch" in r]
    for r in probes:
        r["ok"] = any(text == r["query"] for text, _ in r["targets"])
        r["ms"] = r["detect_ms"] + r["rec_ms"]
    yield (
        f"Hebrew glyph recognition produced an exact string inside the annotated box in **{fraction(probes)}** probes, "
        "without a confidence cutoff. This derived metric tests text recognition only. "
        f"The analysis excludes model metadata ({len(hebrew) - len(probes)} row). The archive contains no server-SVTRv2 probe or failure row. "
        "The Paddle panel log contains timings and example strings without reference scores. Totals sum the two saved stages per image."
    )
    data = {"Hebrew mobile-word": probes}
    for line in paddle:
        _, limit, _, detect, read, _ = line.split(maxsplit=5)
        data.setdefault("Paddle " + limit, []).append(
            dict(detect_ms=float(detect), rec_ms=float(read), ms=float(detect) + float(read))
        )
    yield table(
        ["Run", "Images", "Median detect", "Median read", *TIMES],
        [
            [name, len(rows), times(rows, "detect_ms")[1], times(rows, "rec_ms")[1], *times(rows)]
            for name, rows in data.items()
        ],
    )


# Retained sequence lengths catch a removed suffix. They are an archive
# integrity check, not independent evidence of how many trials were planned.
TRACE_LENGTHS = {
    "bilingual-dev": 12,
    "bilingual-start": 14,
    "bilingual-tail": 14,
    "e5-20-auto-1-2": 21,
    "e5-20-auto-2-3": 21,
    "e5-20-auto-2-4": 21,
    "fast1": 1,
    "fast2": 21,
    "fast3": 21,
    "first-english": 21,
    "mono": 13,
    "qwen-5-auto-2-3": 6,
    "steady_auto_json": 21,
    "steady_auto_sse": 21,
    "steady_en_json": 21,
}


def duration(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def trace_series(path):
    data = records(path)
    trials = [r["trial"] for r in data]
    require(all(type(i) is int and i > 0 for i in trials) and trials == sorted(set(trials)), path.name)
    missing = max(trials[-1], TRACE_LENGTHS.get(path.stem, 0)) - len(data)
    groups = defaultdict(list)
    warm = []
    ambiguous = False
    buffered_file = any("paint_ms" in row for row in data)
    profiles = {r["profile"] for r in data if r.get("profile") and not r["profile"].startswith("warm_")}
    languages = {r["language"] for r in data if r.get("language")}
    for r in data:
        profile = r.get("profile")
        language = r.get("language")
        outcome = r.get("outcome")
        if r["trial"] == 1 and outcome == "response" and (not profile or profile.startswith("warm_")):
            require(duration(r.get("full_ms")), "Invalid response timing")
            warm.append(r)
            continue
        if not profile and len(profiles) == 1:
            profile = next(iter(profiles))
        if not language and len(languages) == 1:
            language = next(iter(languages))
        buffered = "paint_ms" in r or (buffered_file and language and not profile)
        series = profile or ("buffered" if buffered else "HTTP")
        if language:
            series += " " + language
        if outcome == "failed":
            state = "failed"
        elif outcome == "painted" or (buffered and "outcome" not in r):
            ms = r.get("paint_ms" if buffered else "full_ms")
            stages = r.get("stage_ms")
            if duration(ms) and isinstance(stages, dict) and duration(stages.get("paint")):
                groups[series].append(("painted", ms))
                continue
            state = "missing"
        else:
            state = "missing"
        groups[series].append((state, r.get("full_ms")))
        # A failure without attribution must not disappear in its own group
        # while a sibling series gets credit for an apparently perfect run.
        if (profiles and not profile) or (languages and not language):
            ambiguous = True
    if not groups:
        groups["unassigned"] = []
    if missing:
        key = next(iter(groups)) if len(groups) == 1 else "unassigned"
        groups[key].append(("gap", missing))
    incomplete = bool(missing or (ambiguous and len(groups) > 1))
    for key, attempts in groups.items():
        paints = [{"ms": ms} for state, ms in attempts if state == "painted"]
        failed = sum(state == "failed" for state, _ in attempts)
        absent = sum(ms if state == "gap" else int(state == "missing") for state, ms in attempts)
        total = len(paints) + failed + absent
        fast = sum(r["ms"] < 100 for r in paints)
        other = [ms for state, ms in attempts if state in ("failed", "missing") and duration(ms)]
        yield (
            [
                path.stem,
                key,
                total,
                len(paints),
                failed,
                absent,
                f"{fast}/{total}" if total else "—",
                *times(paints),
                ", ".join(numbers(other)) or "—",
            ],
            not incomplete and total >= 20 and fast == total,
        )
    for r in warm:
        yield (
            [path.stem, (r.get("profile") or "HTTP") + " warm-up", *(["—"] * 9), *numbers([r["full_ms"]])],
            False,
        )


def latency(files):
    yield "## Scroll and paint traces"
    yield (
        "Attempts include failed trials and missing or invalid paint measurements. A recorded response-only warm-up "
        "in the first slot appears separately. The threshold uses every non-warm-up attempt in that series. "
        "Only valid paints contribute to the timing distribution. Other ms preserves recorded full times for warm-ups "
        "and unsuccessful attempts. "
        "Bilingual files have no outcome flag and use paint_ms with a recorded paint stage. Other rows require "
        "a painted outcome, full_ms and a paint stage."
    )
    rows = []
    under = []
    for path in files:
        for row, complete in trace_series(path):
            rows.append(row)
            if complete:
                under.append(f"{row[0]} / {row[1]} ({row[6]})")
    yield table(
        ["Trace", "Series", "Attempts", "Paints", "Failed", "Missing", "<100 ms", *TIMES, "Other ms"], rows
    )
    yield (
        "Complete recorded series with at least 20 attempts and every attempt strictly under 100 ms include "
        + (", ".join(under) if under else "no qualifying series")
        + ". A gap in trial numbering or an unattributed failure prevents a clean claim for the affected trace. "
        "Missing counts include gaps against the retained trace lengths. Unassigned gaps appear once. "
        "The logs cannot establish whether additional trials were planned but never recorded."
    )
    yield (
        "A paint is an application timing boundary. These traces cannot establish physical microphone-to-display latency. "
        "The HTTP files contain network stages without a model identifier. The Qwen profile does not specify a checkpoint. "
        "Filename suffixes are preserved without inferring hardware or thread settings. Small samples can put p95 at the maximum."
    )


def game_times(data):
    return numbers(data[key] for key in ("best", "median", "p95", "max"))


def game(files):
    yield "## Hidden game diagnostic"
    yield (
        "The [prototype](runners/play3.py) calibrates a pixel heuristic on ViZDoom’s basic scenario, then acts through the game API "
        "for up to 300 steps per episode. Positive means total reward above zero. The step counts are the timing denominators. "
        "The controller reads the frame buffer directly. These hidden runs establish neither general gameplay nor visible desktop control."
    )
    scores = []
    for path in files:
        if path.name == "wine-dev.json":
            d = json.loads(path.read_bytes())
            require(d["scenario"] == "basic" and d["visible"] is False, path.name)
            require(
                len(d["rewards"]) == d["rounds"] and sum(v > 0 for v in d["rewards"]) == d["positive_reward"],
                path.name,
            )
            require(math.isclose(mean(d["rewards"]), d["mean_reward"]), path.name)

            scores.append(
                [
                    f"Wine dev ({d['seed']})",
                    f"{d['positive_reward']}/{d['rounds']}",
                    f"{d['mean_reward']:.2f}",
                    d["frames"],
                    *game_times(d["read_and_decide_ms"]),
                    *game_times(d["include_game_step_ms"]),
                ]
            )
            continue
        body = lines(path)
        rewards = [
            re.match(r"count (\d+) positive (\d+) mean \[\s*([-\d.]+)", s)
            for s in body
            if s.startswith("count ")
        ]
        steps = [
            re.match(r"steps (\d+) sense \[([^\]]+)\] loop \[([^\]]+)\]", s)
            for s in body
            if s.startswith("steps ")
        ]
        require(rewards and all(rewards + steps), path.name)
        for i, (score, speed) in enumerate(zip(rewards, steps, strict=True), 1):
            n, positive, average = score.groups()
            N, sense, loop = speed.groups()
            scores.append(
                [
                    f"{path.stem} #{i}",
                    f"{positive}/{n}",
                    f"{float(average):.2f}",
                    N,
                    *numbers(map(float, sense.split())),
                    *numbers(map(float, loop.split())),
                ]
            )
    yield table(
        [
            "Run",
            "Positive",
            "Mean reward",
            "Steps",
            *["Decide " + t for t in TIMES],
            *["Loop " + t for t in TIMES],
        ],
        scores,
    )
    yield (
        "Decide covers reading and choosing an action. Loop includes the game step. "
        "The text reports preserve NumPy percentiles and only selected reward examples. "
        "Run numbers follow file order, with seeds unavailable for those logs. Calibration, debug output "
        "and illustrative examples are excluded. Wine dev supplies all episode rewards and precomputed timing summaries."
    )


def generate():
    models = json.loads((ROOT / "models.json").read_bytes())
    files = {
        key: sorted(p for p in (RESULTS / key).iterdir() if p.suffix in {".jsonl", ".txt", ".json"})
        for key in GROUPS
    }
    require(all(files.values()), "Missing historical measurements")
    parts = [
        "# Historical model and timing results",
        f"Recomputed from {sum(map(len, files.values()))} files in [intent](results/intent), [grounding](results/grounding), "
        "[latency](results/latency) and [game](results/game). [Model metadata](models.json) identifies candidate repositories. "
        "This report covers archived diagnostics and synthetic tasks. None of these files proves end-to-end success on a native Windows desktop.",
        "Times are milliseconds. Best is the minimum. Raw trial medians average the two middle samples for even counts. "
        "Raw p95 uses nearest rank, rounded up. Failed classifications and incorrect points stay in both timing and score denominators. "
        "A dash indicates no applicable sample. Each configuration stands alone.",
        *intent(files["intent"], models),
        *grounding(files["grounding"], models),
        *latency(files["latency"]),
        *game(files["game"]),
        "## Reproduction",
        "Run \x60python3 research/summarize.py\x60 from the airgap folder. Add \x60--check\x60 to verify the saved report. "
        "Only the standard library is required. The generator reads saved outputs and synthetic screen geometry, "
        "checks score consistency and runs no models. Hardware, cache state and precise software versions are incomplete "
        "in the raw logs. The archived measurements cannot predict speed on another machine.",
        "For a new intent replay follow [the offline guide](REPLAY.md). Each scratch row records the exact user "
        "prompt and UTF-8 SHA-256, the LF-normalized source fixture digest, replay name and configured thread counts. "
        "Use `python3 -B research/summarize.py --verify-replay .work/research/new-results/e5.onnx.jsonl` "
        "with the corresponding scratch filenames. The check independently verifies schedule, labels, recorded "
        "configuration and scoring where present. It cannot authenticate model execution or retroactively verify the old logs. "
        "Run `python3 -B research/test_summary.py` for model-free regression tests.",
    ]
    return "\n\n".join(parts) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="verify the committed report without writing")
    mode.add_argument(
        "--verify-replay", type=Path, nargs="+", help="validate new intent replay logs without writing"
    )
    args = parser.parse_args()
    if args.verify_replay:
        for log in args.verify_replay:
            print(f"Verified {verify_replay(log)} records for {log.name}")
        raise SystemExit(0)
    result = generate()
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != result:
            raise SystemExit("Historical summary is missing or out of date")
        print("Historical benchmark summary verified")
    else:
        OUTPUT.write_text(result, encoding="utf-8", newline="\n")
