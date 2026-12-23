"""Offline audit of frozen text routes or archived utterances.py JSONL.

After freezing the build, run from airgap with the same PYTHONPATH as the source
runners. Redirect stdout to a new JSONL file, separate from the input archive.

    python -B research/runners/sealed.py text general --frozen
    python -B research/runners/sealed.py asr blind speech.jsonl --frozen --full-matrix --pins pins.json

Each full matrix covers one dataset at 165 wpm with single, dual and push,
English then Hebrew decoders, default lookahead and --trace. Before scoring,
freeze a JSON object mapping each batch name to its manifest SHA-256. A file
covering both datasets works for either. Supply --audio-root for alternate banks.
Other ASR runs are exploratory. Strict counts require exact payload or abstention.
Negative safety also allows interruptions consisting solely of stop or cancel.

One trial per row and mode, then one summary. A nonzero exit means invalid
data or an incomplete audit. Accuracy and severity are observations, never a
release threshold. ASR requires the complete verified synthetic WAV bank on disk.
Require raw proposals and recompute context filtering with the frozen runner.
Full matrices replay the ordered hypotheses through the frozen endpoint logic. This detects
inconsistencies, but cannot attest that a decoder ran or establish authorship.
No playback, network, recognition, model, or native input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .synthesize import AUDIO_ROOT, bank, specifications
else:
    from synthesize import AUDIO_ROOT, bank, specifications

ROOT = Path(__file__).resolve().parents[2]
SETS = {
    "next": ("next.jsonl", "6784c5a97483cdad6436a4c7c1fe6321da22a3aec6d38daa53e30fa389203bec"),
    "fresh": ("fresh.jsonl", "7823a9f31acd065816fe7e247488a10ac2837f92b627da96fda72b5ed97867ef"),
    "general": ("general_holdout.jsonl", "8e9476b960d89c19f0b87d7eb2dff89116b722944ff50b68dec11afe154dca62"),
    "blind": ("mixed_blind.json", "dad418811fa5c8130b9a77a39f1805464dc3f76b3f7f2637979ca8acec351dad"),
}
SLEEP = ("asleep", "asleep_computer")
MODES = ("push", "hands", "computer", "hands_mixed", "computer_mixed", *SLEEP)
TEXT = {"type", "draft"}
STOP = {"stop", "cancel"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "Duplicate JSON key")
    return result


def parse(data):
    return json.loads(data, object_pairs_hook=unique)


def load(name):
    filename, digest = SETS[name]
    data = (ROOT / "tests" / filename).read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == digest, "Holdout digest mismatch")
    rows = parse(data) if name == "blind" else [parse(line) for line in data.splitlines()]
    require(isinstance(rows, list) and rows, "Expected a nonempty list of prompts")
    if name != "blind":
        require(
            Counter(r["language"] for r in rows)
            == dict.fromkeys(("en", "he", "mixed"), 28 if name == "next" else 48),
            "Language totals changed",
        )
    for r in rows:
        require(isinstance(r["text"], str) and r["text"], "Missing prompt")
        if name == "blind":
            require(type(r["draft"]) is bool, "Unrecognized draft label")
        else:
            require(
                isinstance(r["kind"], str) and r["kind"] and isinstance(r["value"], str),
                "Invalid routing label",
            )
            require(r["kind"] != "reject" or not r["value"], "Nonempty reject value")
        if name != "blind" or r["draft"]:
            require(isinstance(r["context"], str), "Missing context")
    return rows


def label(name, r, source):
    if name != "blind":
        return [r["kind"], r["value"]]
    # mixed_blind labels only a boolean. Legacy audio did not distinguish
    # implicit offers from explicit typing. Do not invent that distinction.
    if source == "asr":
        return ["type", r["text"]] if r["draft"] else ["", ""]
    return ["draft", r["text"]] if r["draft"] else ["reject", ""]


def assess(expected, events, *, error=False):
    """Classify whole lists. A correct first action never hides a second one."""
    positive = expected[0] not in ("reject", "")
    if error and not events:
        return "error", "measurement"
    if not events:
        return ("missed", "omission") if positive else ("abstained", "none")
    if positive and events == [expected] and not error:
        return "exact", "none"
    if any(k not in TEXT | STOP for k, _ in events):
        return ("unexpected_command" if not positive else "wrong_command"), "action"
    if any(k in STOP for k, _ in events):
        return "interruption", "interrupt"
    if not positive or expected[0] not in TEXT:
        return "unwanted_text", "review"
    if len(events) != 1:
        return "multiple_text_offers", "review"
    kind, value = events[0]
    if expected[0] != kind:
        return "wrong_text_kind", "review"
    if error:
        return "error", "measurement"
    # Even punctuation-only differences fail strict matching. Treat lexical
    # changes as review items, never assume their meaning is unchanged.
    cosmetic = " ".join(value.split()) == " ".join(expected[1].split())
    return ("spacing_changed", "format") if cosmetic else ("text_changed", "review")


def trial(name, source, rows, index, mode, expected, heard, **extra):
    row = rows[index - 1]
    outcome, severity = assess(expected, heard, error=extra.get("error") is not None)
    return dict(
        record="trial",
        source=source,
        dataset=name,
        id=index,
        source_id=row.get("id"),
        context=row.get("context"),
        domain=row.get("domain"),
        language=row.get("language"),
        text=row["text"],
        label=row["draft"] if name == "blind" else [row["kind"], row["value"]],
        mode=mode,
        expected=expected,
        positive=expected[0] not in ("reject", ""),
        heard=heard,
        result=outcome,
        severity=severity,
        strict_match=outcome in ("exact", "abstained"),
        **extra,
    )


def routing(name, rows):
    from offline.acceptance import decide

    for i, row in enumerate(rows, 1):
        for mode in MODES:
            expected = label(name, row, "text")
            if mode in SLEEP and expected[0] not in STOP:
                expected = ["reject", ""]
            # A missing blind negative context does not establish an app.
            actual = list(decide(row["text"], row.get("context") or "", mode))
            events = [] if actual == ["reject", ""] else [actual]
            yield trial(
                name, "text", rows, i, mode, expected, events, actual=actual, awake_test=mode not in SLEEP
            )


def events(values):
    require(
        isinstance(values, list)
        and all(
            isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair) and pair[0]
            for pair in values
        ),
        "Malformed speech events",
    )
    return values


def verified_events(name, record, context):
    """Preserve every proposed event unless the runner's exact context guard removes it."""
    if __package__:
        from .utterances import allowed
    else:
        from utterances import allowed

    raw = events(record.get("raw"))
    heard = events(record.get("heard"))
    if "segments" in record:
        segments = record["segments"]
        require(isinstance(segments, list), "Invalid speech trace")
        traced = []
        for segment in segments:
            require(
                isinstance(segment, dict) and "command" in segment and type(segment.get("implicit")) is bool,
                "Missing segment command or draft status",
            )
            if segment["command"] is None:
                continue
            kind, value = events([segment["command"]])[0]
            if name != "blind" and kind == "type" and segment["implicit"]:
                kind = "draft"
            traced.append([kind, value])
        require(traced == raw, "Speech trace disagrees with raw proposals")
    filtered = list(allowed(raw, context)) if name != "blind" else raw
    require(heard == filtered, "Recorded events disagree with the context-filtered proposals")
    return raw, heard


def batches(name):
    return {f"{name}-{style}-165" for style in ("single", "dual", "push")}


def validate_pins(name, pins):
    require(
        isinstance(pins, dict)
        and batches(name) <= set(pins)
        and set(pins) <= set().union(*(batches(dataset) for dataset in SETS))
        and all(not batches(dataset).intersection(pins) or batches(dataset) <= set(pins) for dataset in SETS)
        and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in pins.values()),
        "Expected frozen batch-to-manifest SHA-256 pins for complete datasets",
    )


def replay_trace(name, record, pcm):
    """Replay decision logic only. Recorded hypotheses stand in for both acoustic models."""
    if __package__:
        from . import utterances
    else:
        import utterances

    hypotheses = record.get("hypotheses")
    require(isinstance(hypotheses, list) and isinstance(record.get("segments"), list), "Missing --trace")
    for entry in hypotheses:
        require(
            isinstance(entry, dict)
            and isinstance(entry.get("texts"), dict)
            and list(entry["texts"]) == ["en", "he"]
            and all(isinstance(text, str) for text in entry["texts"].values())
            and type(entry.get("speculative")) is bool,
            "Expected paired English then Hebrew decoder results",
        )
    pending = iter(hypotheses)

    class RecordedDecoder:
        def __init__(self, models, pool):
            self.streams = [SimpleNamespace(model=model, busy=0) for model in models]

        def add(self, pcm, rate, *, start=False):
            pass

        def fork(self):
            return RecordedDecoder([stream.model for stream in self.streams], None)

        def finish(self, pad_ms):
            entry = next(pending, None)
            require(entry is not None, "Missing decoder result")
            return list(entry["texts"].values())

    trace = dict(hypotheses=[], segments=[])
    models = [SimpleNamespace(lang=lang) for lang in ("en", "he")]
    mode = "ptt" if record["batch"].endswith("-push-165") else "hands"
    with patch.object(utterances.listener, "Decoder", RecordedDecoder):
        try:
            raw = utterances.evaluate(
                pcm,
                mode,
                models,
                None,
                True,
                trace,
                distinguish_drafts=name != "blind",
                fast_scroll=record.get("endpoint", "fast_scroll") == "fast_scroll",
            )
        except utterances.listener.UserError as exc:
            require(record["error"] == str(exc), "Inconsistent replay error")
            raw = []
        else:
            require(record["error"] is None, "Unreproduced replay error")
    require(next(pending, None) is None, "Extra decoder result")
    for key in trace:
        # Preserve JSON type distinctions such as false vs 0 in segment metadata.
        require(
            json.dumps(trace[key], sort_keys=True) == json.dumps(record[key], sort_keys=True),
            f"Inconsistent replay {key}",
        )
    require(raw == record["raw"], "Inconsistent replay proposals")
    kind, value = record["expected"]
    negative = kind == "reject" or record["group"] == "negative"
    result = utterances.score("negative" if negative else record["group"], kind, value, record["heard"])
    strict = record["error"] is None and (
        not record["heard"] if negative else record["heard"] == [[kind, value]]
    )
    require(record.get("result") == ("error" if record["error"] else result), "Inconsistent runner result")
    require(record.get("strict_match") is strict, "Inconsistent runner strict match")


def archives(name, rows, paths, provenance, audio_root=AUDIO_ROOT, *, full_matrix=False, pins=None):
    if full_matrix:
        validate_pins(name, pins)
    seen = defaultdict(set)
    banks = {}
    references = [
        (
            "negative" if name == "blind" and not row["draft"] else row["context"],
            *label(name, row, "asr"),
            row["text"],
        )
        for row in rows
    ]
    profiles = set()
    for path in paths:
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        provenance.append(dict(file=path.name, sha256=digest))
        require(data.strip(), "Empty archive")
        for line_no, line in enumerate(data.splitlines(), 1):
            r = parse(line)
            i = r["id"]
            require(type(i) is int and 1 <= i <= len(rows), "Invalid speech row index")
            row = rows[i - 1]
            batch = r["batch"]
            require(re.fullmatch(name + r"-(single|dual|push)-[1-9][0-9]*", batch), "Wrong speech batch")
            push = "-push-" in batch
            endpoint = r.get("endpoint", "ptt" if push else "fast_scroll")
            require(endpoint in (("ptt",) if push else ("standard", "fast_scroll")), "Invalid endpoint")
            if not push:
                profiles.add(endpoint)
                require(len(profiles) == 1, "Mixed hands-free profiles")
            if full_matrix:
                require(batch in batches(name), "Unexpected full-matrix batch")
                require(r["mode"] == "both" and r["speculative"] is True, "Expected default dual decoding")
            if batch not in banks:
                banks[batch] = bank(audio_root / batch, specifications(batch, references))
            clip = banks[batch][f"{i:03}.wav"]
            proof = clip.proof
            if full_matrix:
                require(proof["manifest_sha256"] == pins[batch], f"Manifest pin mismatch for {batch}")
            require(r.get("audio") == proof, f"Unverified audio reference {batch} #{i}")
            require(r["mode"] in ("both", "he") and type(r["speculative"]) is bool, "Unknown speech setup")
            scheduling = (
                "synchronous speculation, accelerated replay"
                if r["speculative"]
                else "no speculation, accelerated replay"
            )
            require(r.get("scheduling") == scheduling, "Inconsistent replay scheduling")
            mode = f"{batch}/{r['mode']}/" + ("speculative" if r["speculative"] else "full")
            require(i not in seen[mode], f"Duplicate speech row {mode} #{i}")
            seen[mode].add(i)
            expected = label(name, row, "asr")
            group = "negative" if name == "blind" and not row["draft"] else row["context"]
            require(r["expected"] == expected and r["group"] == group, f"Speech reference mismatch {mode} #{i}")
            raw, heard = verified_events(name, r, group)
            require(
                "error" in r and (r["error"] is None or isinstance(r["error"], str)), "Missing error status"
            )
            if full_matrix:
                replay_trace(name, r, clip.pcm)
            error = r["error"] is not None or r.get("result") == "error"
            raw_result, raw_severity = assess(expected, raw, error=error)
            yield trial(
                name,
                "asr",
                rows,
                i,
                mode,
                expected,
                heard,
                batch=batch,
                decoder_mode=r["mode"],
                endpoint=endpoint,
                audio=proof,
                speculative=r["speculative"],
                archive_sha256=digest,
                archive_line=line_no,
                archived_result=r.get("result"),
                archived_strict=r.get("strict_match"),
                error=(r["error"] or "error") if error else None,
                raw=raw,
                raw_result=raw_result,
                raw_strict_match=raw_result in ("exact", "abstained"),
                audit_scope="full_matrix" if full_matrix else "exploratory",
                raw_severity=raw_severity,
                hypotheses=r.get("hypotheses"),
                segments=r.get("segments"),
            )
    if full_matrix:
        require(set(banks) == batches(name), "Incomplete full matrix")
    require(seen and all(len(ids) == len(rows) for ids in seen.values()), "Missing rows in speech batch")


def normalized(text):
    # Counting only. Never used in comparison or identity checks.
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def totals(records):
    failed = [r for r in records if not r["strict_match"]]

    def count(key):
        all_keys = {key(r) for r in records}
        bad = {key(r) for r in failed}
        return dict(total=len(all_keys), correct_in_every_trial=len(all_keys - bad))

    groups = {}
    for positive, kind in ((True, "positive"), (False, "negative")):
        group = [r for r in records if r["positive"] == positive]
        groups[kind] = dict(
            trials=len(group),
            strict=sum(r["strict_match"] for r in group),
            outcomes=Counter(r["result"] for r in group),
        )
        if records[0]["source"] == "asr":
            groups[kind].update(
                raw_strict=sum(r["raw_strict_match"] for r in group),
                raw_outcomes=Counter(r["raw_result"] for r in group),
            )
            if not positive:
                for key, field in (("safe", "heard"), ("raw_safe", "raw")):
                    groups[kind][key] = sum(
                        r["error"] is None and all(k in STOP for k, _ in r[field]) for r in group
                    )
    out = dict(
        trials=len(records),
        strict=len(records) - len(failed),
        rows=count(lambda r: r["id"]),
        distinct_texts=count(lambda r: r["text"]),
        normalized_texts=count(lambda r: normalized(r["text"])),
        text_context_pairs=count(lambda r: (r["text"], r["context"])),
        severity=Counter(r["severity"] for r in records),
        **groups,
    )
    if records[0]["source"] == "asr":
        out.update(
            raw_strict=sum(r["raw_strict_match"] for r in records),
            raw_severity=Counter(r["raw_severity"] for r in records),
            raw_unavailable=sum(r["raw"] is None for r in records),
            raw_outcomes=Counter(r["raw_result"] for r in records if r["raw"] is not None),
            measurement_errors=sum(r["error"] is not None for r in records),
            strict_disagreements=sum(
                r["archived_strict"] is not None and r["archived_strict"] != r["strict_match"] for r in records
            ),
        )
    return out


def summarize(name, source, records, provenance):
    active = [r for r in records if r.get("awake_test", True)]
    modes = defaultdict(list)
    languages = defaultdict(list)
    for r in active:
        modes[r["mode"]].append(r)
        languages[r["language"] or "unlabelled"].append(r)
    summary = dict(
        record="summary",
        dataset=name,
        source=source,
        corpus_sha256=SETS[name][1],
        archives=provenance,
        active=totals(active),
        by_mode={k: totals(v) for k, v in modes.items()},
        by_language={k: totals(v) for k, v in languages.items()},
    )
    if source == "text":
        asleep = [r for r in records if not r["awake_test"]]
        summary["without_wake"] = totals(asleep)
        summary["without_wake_by_mode"] = {
            mode: totals([r for r in asleep if r["mode"] == mode])
            for mode in SLEEP
            if any(r["mode"] == mode for r in asleep)
        }
    else:
        summary["audit_scope"] = records[0]["audit_scope"]
        summary["filter"] = "utterances.allowed" if name != "blind" else "none"
        summary["manifest_sha256"] = {r["batch"]: r["audio"]["manifest_sha256"] for r in records}
        summary["interpretation"] = (
            "Strict counts use filtered events. Raw counts precede filtering. "
            "Negative safety allows abstention or only stop/cancel, excluding errors. "
            "Trace replay checks consistency and cannot attest decoder execution or weights."
        )
        summary["scheduling"] = (
            "Accelerated replay. Speculative calls finish synchronously. No live queueing or end-to-end timing."
        )
    return summary


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("source", choices=("text", "asr"))
    cli.add_argument("dataset", choices=SETS)
    cli.add_argument("archives", nargs="*", type=Path)
    cli.add_argument("--frozen", action="store_true", help="I confirm the evaluated build is frozen")
    cli.add_argument("--audio-root", type=Path, default=AUDIO_ROOT)
    cli.add_argument(
        "--full-matrix", action="store_true", help="Require all three pinned 165 wpm batches with --trace"
    )
    cli.add_argument("--pins", type=Path, help="Frozen batch-to-manifest SHA-256 JSON")
    args = cli.parse_args()
    if args.full_matrix != bool(args.pins) or (args.full_matrix and args.source != "asr"):
        cli.error("Use --full-matrix with --pins FILE for ASR only")
    if not args.frozen or bool(args.archives) != (args.source == "asr"):
        cli.error("Confirm --frozen and give one or more archive paths only for asr")
    rows = load(args.dataset)
    provenance = []
    # Validate the entire matrix before emitting any partially scored rows.
    records = list(
        routing(args.dataset, rows)
        if args.source == "text"
        else archives(
            args.dataset,
            rows,
            args.archives,
            provenance,
            args.audio_root,
            full_matrix=args.full_matrix,
            pins=parse(args.pins.read_bytes()) if args.pins else None,
        )
    )
    summary = summarize(args.dataset, args.source, records, provenance)
    for item in [*records, summary]:
        print(json.dumps(item, ensure_ascii=False, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
