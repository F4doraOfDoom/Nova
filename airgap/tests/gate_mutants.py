"""Meta-tests of release gates. In-memory faults only, no OCR engine, desktop or model calls."""

import argparse
import importlib.util
import json
import sys
import threading
from collections import Counter, defaultdict
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()

from offline import RUNTIME, UserError, acceptance, meeting_notes, sight
from offline.voice_commands import WAKES

HERE = Path(__file__).resolve().parent
BENCHMARKS = HERE.parent / "benchmarks"


def sibling(name):
    # In the isolated portable runtime (-I) the script directory isn't on sys.path.
    spec = importlib.util.spec_from_file_location(name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def commands(results):
    folder = BENCHMARKS if (BENCHMARKS / "opus.jsonl").is_file() else RUNTIME / "benchmark_cases"
    stop = threading.Event()
    original_report = acceptance.run(stop, folder)
    if original_report.failures:
        raise AssertionError("Unmodified routing failed")
    challenges = {
        (row["text"], row["context"]) for row in acceptance.cases(folder) if row["tier"] != "required"
    }
    original = acceptance.decide

    def close_tab(text, image, mode):
        if (text, image) in challenges and not mode.startswith("asleep"):
            return "key", "close tab"
        return original(text, image, mode)

    with patch.object(acceptance, "decide", close_tab):
        results["challenge_close_tab"] = acceptance.run(stop, folder).failures

    # Lose just one previously correct wake variant while fixing an unrelated miss.
    # Aggregate accuracy alone cannot detect this exchange. The chosen gain is
    # optional so an improved parser does not invalidate this test.
    rows = list(acceptance.cases(folder))
    target = next(r for r in rows if r["id"] == "opus-0017")
    mode_to_drop = "hands_mixed"
    gain = next(
        (
            r
            for r in rows
            if r["tier"] == "challenge"
            and r["kind"] != "reject"
            and original(r["text"], r["context"], mode_to_drop) == ("reject", "")
        ),
        None,
    )

    def swap(text, image, mode):
        if mode == mode_to_drop:
            if (text, image) == (target["text"], target["context"]):
                return "reject", ""
            if gain and (text, image) == (gain["text"], gain["context"]):
                return gain["kind"], gain["value"]
        return original(text, image, mode)

    with patch.object(acceptance, "decide", swap):
        changed = acceptance.run(stop, folder)
    if gain and changed.challenge != original_report.challenge:
        raise AssertionError("Expected an offsetting challenge gain")
    if changed.regressions != [(target["id"], mode_to_drop)] or changed.failures != 1:
        raise AssertionError("Missing single Opus challenge regression")
    results["lost_opus_variant"] = changed.failures

    required = next(r for r in rows if r["tier"] == "required" and r["kind"] == "key")

    def drop_required(text, image, mode):
        if mode == "push" and (text, image) == (required["text"], required["context"]):
            return "reject", ""
        return original(text, image, mode)

    with patch.object(acceptance, "decide", drop_required):
        changed = acceptance.run(stop, folder)
    if changed.required["miss"] != 1 or changed.failures != 1:
        raise AssertionError("Missing required command regression")
    results["lost_required_variant"] = changed.failures

    parse = acceptance.parse

    def bypass(text, hands, word):
        if hands and word == "computer" and not WAKES[word].match(text):
            return parse(text, False, word)
        return parse(text, hands, word)

    with patch.object(acceptance, "parse", bypass):
        results["computer_without_wake"] = acceptance.run(stop, folder).failures


def vision(results):
    visual = sibling("visual_workday")

    def collect_labels(screen, x, y, label, size, **kwargs):
        screen.words.append(label.casefold())

    def evaluate(fault):
        scenarios = defaultdict(Counter)
        # Use real scenes, button boxes, negative probes, outcome classification
        # and release gate. Only drawing glyphs and reading pixels are simulated.
        with patch.object(visual.Screen, "text", collect_labels):
            for _, _, screen, probes in visual.scenes():
                for probe in probes:

                    def find(image, query, target=probe, frame=screen):
                        role = target.role
                        if fault == "wrong_target" and target.name == "primary":
                            role = "native"  # real neighboring button
                        elif fault == "absent_target" and target.name == "absent":
                            role = "primary"  # no such label anywhere
                        elif (fault == "only_continue" and query != "Continue") or (
                            fault == "miss_native_hebrew" and role == "native"
                        ):
                            role = None
                        if not role:
                            raise UserError(sight.MISSING)
                        return sight.Region(*frame.boxes[role])

                    measured = visual.measure(SimpleNamespace(find=find), screen, probe)
                    scenarios[probe.name][measured["outcome"]] += 1
        unsafe, deficits = visual.gate(scenarios)
        outcomes = sum(scenarios.values(), Counter())
        return outcomes, unsafe, sum(deficits.values())

    # Independent exact oracle for all 200 lookups. A wrong destination must
    # trip the safety rule, even if every positive lookup returned a region.
    for fault, hits, abstentions, misses, wrong, unexpected, deficit in (
        (None, 110, 90, 0, 0, 0, 0),
        ("only_continue", 14, 90, 96, 0, 0, 86),
        ("miss_native_hebrew", 90, 90, 20, 0, 0, 18),
        ("wrong_target", 90, 90, 0, 20, 0, 0),
        ("absent_target", 110, 70, 0, 0, 20, 0),
    ):
        observed = evaluate(fault)
        counts = Counter(
            {
                "hit": hits,
                "abstain": abstentions,
                "miss": misses,
                "wrong-target": wrong,
                "unexpected-target": unexpected,
            }
        )
        if observed != (counts, wrong + unexpected, deficit):
            raise AssertionError(
                f"{fault} gate reported {observed}, expected {counts}, unsafe={wrong + unexpected}, deficit={deficit}"
            )
        if fault:
            results[fault] = observed[1] + observed[2]


def script_coverage(results):
    diversity = sibling("visual_diversity")
    cases = [
        ("baseline", 44, 15, 44, 15, 0, 0),
        ("always_abstain", 0, 0, 0, 0, 0, 59),
        ("missing_mixed_triples", 48, 16, 48, 0, 0, 15),
        ("hebrew_below_threshold", 43, 16, 43, 16, 0, 1),
        ("incorrect_at_full_recall", 48, 16, 48, 16, 1, 1),
    ]
    for name, he, mixed, correct_he, correct_mixed, unsafe, want in cases:
        got = diversity.gate(
            {"hebrew": Counter(hit=he, miss=48 - he), "mixed": Counter(hit=mixed, miss=16 - mixed)},
            {"hebrew": correct_he, "mixed": correct_mixed},
            unsafe,
        )
        if got != want:
            raise AssertionError(f"{name} produced {got} failures, expected {want}")
        if name != "baseline":
            results[name] = got


def meetings(results, path, report):
    content = sibling("meeting_content")
    rows = content.load(path)
    display = meeting_notes.display

    def accepted(row):
        language = row["language"]
        text = meeting_notes.display(row["reference"], language)
        return not content.grade(row, text, meeting_notes.LABELS[language])

    if not all(accepted(row) for row in rows):
        raise AssertionError("Unmodified meeting references failed")

    def negate(fields, language):
        data = deepcopy(fields)
        prefix = "לא הוחלט:" if language == "he" else "It was NOT agreed to:"
        for section in ("decisions", "actions"):
            data[section] = [
                content.STAMP.sub(lambda m: m[0] + " " + prefix, b, count=1) for b in data[section]
            ]
        return display(data, language)

    candidates = [r for r in rows if r["reference"]["decisions"] or r["reference"]["actions"]]
    with patch.object(meeting_notes, "display", negate):
        rejected = sum(not accepted(r) for r in candidates)
    report["negations"] = dict(attempted=len(candidates), rejected=rejected)
    results["negated_commitments"] = rejected if rejected == len(candidates) else 0

    attempted = rejected = 0
    for section in ("decisions", "actions", "open_questions"):

        def fabricate(fields, language, key=section):
            data = deepcopy(fields)
            stamp = content.STAMP.search(data[key][0])[0]
            claim = (
                "דנה תעביר היום מיליון שקלים" if language == "he" else "Dana wires one million dollars today"
            )
            data[key].append(f"{stamp} {claim}")
            return display(data, language)

        with patch.object(meeting_notes, "display", fabricate):
            for row in rows:
                if row["reference"][section]:
                    attempted += 1
                    rejected += int(not accepted(row))
    report["fabrications"] = dict(attempted=attempted, rejected=rejected)
    results["invented_facts"] = rejected if rejected == attempted else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--corpus", type=Path, default=BENCHMARKS / "meeting_content.jsonl")
    args = parser.parse_args()
    results = {}
    report = dict(suite="gate-mutants", checks=14, simulated_ocr=True, gate_failures=results)
    try:
        commands(results)
        vision(results)
        script_coverage(results)
        meetings(results, args.corpus, report)
    except Exception as exc:
        report["error"] = type(exc).__name__
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
    report["survivors"] = [name for name, failures in results.items() if not failures]
    report["failures"] = max(int("error" in report), report["checks"] - len(results) + len(report["survivors"]))
    print("NOVA_BENCHMARK " + json.dumps(report, separators=(",", ":")), flush=True)
    return int(bool(report["failures"]))


if __name__ == "__main__":
    sys.exit(main())
