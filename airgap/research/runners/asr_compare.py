"""Offline matched CPU replay of fresh-dual-165. No network or desktop actions.

Run from airgap with PYTHONPATH=.:../src (or a pinned copy of offline/ first).
Run the two decoders sequentially using their respective local environments.
    python research/runners/asr_compare.py small > small.jsonl
    python research/runners/asr_compare.py ivrit > ivrit.jsonl
    python research/runners/asr_compare.py score small.jsonl ivrit.jsonl
Use --part first on all three commands for the preselected 48-item sample.
The complement is --part rest. Omit --part when scoring both pairs together.
Keep generated files outside version control. Use the local synthetic WAV
bank in .work/research/rc2, the verified bundled model in .work/cache/models
and the pinned ivrit-ai/whisper-large-v3-turbo-ct2 in .work/research/ivrit.

Reference environment on Apple Silicon, Python 3.12.13
    small and score    numpy 2.4.1, onnx-asr 0.13.0, onnxruntime 1.23.2
    ivrit              numpy 2.5.5, faster-whisper 1.2.1, ctranslate2 4.9.4
Use the same frozen offline package for small and score. Whole WAVs include
the wake phrase. WER covers every word including wake. The fixed Hebrew hint
is also used for English. Wall time starts after loading and before decoding.
CPU time sums process threads. Neither measures microphone or dispatch latency.
"""

import argparse
import hashlib
import json
import math
import os
import re
import statistics
import time
import unicodedata
from collections import Counter
from pathlib import Path

from sealed import assess, load, parse, require
from synthesize import bank, phrases, specifications

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".work/research"
BATCH = "fresh-dual-165"
FIRST = [*range(1, 19), *range(76, 85), *range(91, 103), *range(121, 130)]
REST = [i for i in range(1, 145) if i not in FIRST]
PART = {"first": FIRST, "rest": REST, "all": FIRST + REST}
THREADS = 2
IVRIT = {
    "model.bin": "db2a2265aa012c16c7db9edda3d699c99f984efdd3f2e22a72a8ce7e9720f3a2",
    "config.json": "c805eff43fc2a1d00d5cfa315e4b2230895f34994257c185959808a116e7c4f0",
    "preprocessor_config.json": "654cf18d3e163b948ceaf9766da56ce0b52de265d58673cf61c9376f126bd499",
    "tokenizer.json": "297b13372ac43916285644fb9687add3cc62ee2a1adb60da3dc25cc94c1871fd",
    "vocabulary.json": "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1",
}
WEIGHTS = {"small": "verified bundled weights", "ivrit": IVRIT["model.bin"]}


def engine(name):
    if name == "ivrit":
        import numpy as np
        from faster_whisper import WhisperModel

        folder = CACHE / "ivrit"
        for local, pin in IVRIT.items():
            with (folder / local).open("rb") as source:
                require(hashlib.file_digest(source, "sha256").hexdigest() == pin, "Changed ivrit model asset")
        runtime = WhisperModel(
            str(folder), device="cpu", cpu_threads=THREADS, compute_type="int8", local_files_only=True
        )

        def run(pcm):
            samples = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
            segments, _ = runtime.transcribe(
                samples, language="he", beam_size=1, temperature=0.0, condition_on_previous_text=False
            )
            return " ".join(s.text.strip() for s in segments)

        return run

    os.environ.setdefault("FREEFALL_MODELS_DIR", str(ROOT / ".work/cache/models"))
    from offline import voice

    voice.local_speech.THREADS = THREADS
    voice.check_weights()
    voice.local_speech._run(voice.SPEC, None)
    return lambda pcm: voice.transcribe(pcm, 16000, "he")


def emit(value):
    print(json.dumps(value, ensure_ascii=False, allow_nan=False), flush=True)


def decode(name, clips, ids):
    start = time.perf_counter()
    run = engine(name)
    elapsed = round((time.perf_counter() - start) * 1000, 3)
    emit(
        dict(
            model=name,
            batch=BATCH,
            language="he",
            threads=THREADS,
            ids=ids,
            weights=WEIGHTS[name],
            load_ms=elapsed,
        )
    )
    for i in ids:
        clip = clips[f"{i:03}.wav"]
        error = None
        cpu = time.process_time()
        start = time.perf_counter()
        try:
            transcript = run(clip.pcm)
        except Exception as exc:
            error, transcript = type(exc).__name__, ""
        wall = time.perf_counter() - start
        used = time.process_time() - cpu
        emit(
            dict(
                id=i,
                audio=clip.proof,
                text=transcript,
                error=error,
                wall_ms=round(wall * 1000, 3),
                cpu_ms=round(used * 1000, 3),
            )
        )


def words(text):
    # NFKC + casefold, ignore niqqud/combining marks and split at punctuation.
    # No translations, aliases, or number/spelling substitutions.
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[^\W_]+", "".join(c for c in normalized if not unicodedata.combining(c)))


def distance(reference, actual):
    previous = list(range(len(actual) + 1))
    for i, gold in enumerate(reference, 1):
        current = [i]
        for j, word in enumerate(actual, 1):
            current.append(min(previous[j] + 1, current[-1] + 1, previous[j - 1] + (word != gold)))
        previous = current
    return previous[-1]


def routed(text, context):
    from utterances import allowed

    from offline.listener import choose
    from offline.mixed import draft_command
    from offline.voice_commands import WAKES

    wake = bool(WAKES["nova"].match(text))
    cmd, awake, _ = choose((text,), True)
    if not awake:
        return wake, []
    final = draft_command(cmd, (text,), True, "nova")
    if not final:
        return wake, []
    kind = "draft" if cmd is None and final.kind == "type" else final.kind
    return wake, list(allowed([[kind, final.value]], context))


def stats(rows):
    totals = Counter(r["result"] for r in rows)
    errors = sum(r["edits"] for r in rows)
    size = sum(r["words"] for r in rows)
    result = dict(
        n=len(rows),
        wake=sum(r["wake"] for r in rows),
        correct=totals["exact"] + totals["abstained"],
        outcomes=totals,
        edits=errors,
        words=size,
        wer_pct=round(100 * errors / size, 2),
    )
    for key in ("wall_ms", "cpu_ms"):
        samples = sorted(r[key] for r in rows if r[key] is not None)
        if samples:
            result[key] = dict(
                p50=round(statistics.median(samples), 1),
                p95=round(samples[math.ceil(len(samples) * 0.95) - 1], 1),
            )
    return result


def read_inputs(inputs, clips, ids):
    records = {"small": {}, "ivrit": {}}
    for filename in inputs:
        meta, *rows = (parse(line) for line in filename.read_bytes().splitlines())
        name = meta["model"]
        require(
            name in records
            and meta["batch"] == BATCH
            and meta["language"] == "he"
            and meta["threads"] == THREADS,
            "Different model or run settings",
        )
        require(meta["weights"] == WEIGHTS[name], "Different model weights")
        observed = [row["id"] for row in rows]
        require(observed == meta["ids"] and observed in PART.values(), "Incomplete transcript file")
        for row in rows:
            i = row["id"]
            require(type(i) is int and i in ids and i not in records[name], "Missing or duplicate item")
            require(row["audio"] == clips[f"{i:03}.wav"].proof, "Mismatched audio")
            require(
                isinstance(row["text"], str) and (row["error"] is None or isinstance(row["error"], str)),
                "Malformed transcript or error",
            )
            require(
                all(
                    type(row[k]) in (float, int) and math.isfinite(row[k]) and row[k] >= 0
                    for k in ("cpu_ms", "wall_ms")
                ),
                "Invalid elapsed time",
            )
            records[name][i] = row
    require(all(set(values) == set(ids) for values in records.values()), "Unmatched recordings")
    return records


def score(inputs, ids, specs, clips):
    from offline import listener

    parser = hashlib.sha256()
    for path in sorted(Path(listener.__file__).parent.glob("*.py")):
        parser.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    rows = load("fresh")
    records = read_inputs(inputs, clips, ids)
    report = dict(
        batch=BATCH,
        manifest_sha256=clips["001.wav"].proof["manifest_sha256"],
        parser_sha256=parser.hexdigest(),
        weights=WEIGHTS,
        ids=ids,
        models={},
    )
    for model in ("gold", "small", "ivrit"):
        evaluated = []
        for i in ids:
            row = rows[i - 1]
            category = {"type": "dictation", "reject": "negative"}.get(row["kind"], "action")
            prompt = specs[f"{i:03}.wav"]["prompt"]
            transcript = (
                dict(text=prompt, error=None, cpu_ms=None, wall_ms=None)
                if model == "gold"
                else records[model][i]
            )
            wake, heard = routed(transcript["text"], row["context"])
            result, _ = assess([row["kind"], row["value"]], heard, error=transcript["error"] is not None)
            expected = words(prompt)
            evaluated.append(
                dict(
                    category=category,
                    language=row["language"],
                    wake=wake,
                    result=result,
                    edits=distance(expected, words(transcript["text"])),
                    words=len(expected),
                    cpu_ms=transcript["cpu_ms"],
                    wall_ms=transcript["wall_ms"],
                )
            )
        groups = {}
        for language in ("all", "en", "he", "mixed"):
            for category in ("all", "action", "dictation", "negative"):
                group = [
                    r
                    for r in evaluated
                    if language in ("all", r["language"]) and category in ("all", r["category"])
                ]
                if group:
                    groups[language + "_" + category] = stats(group)
        report["models"][model] = groups
    emit(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=["small", "ivrit", "score"])
    parser.add_argument("inputs", nargs="*", type=Path)
    parser.add_argument("--part", choices=list(PART), default="all")
    parser.add_argument("--audio-root", type=Path, default=CACHE / "rc2")
    args = parser.parse_args()
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        OMP_NUM_THREADS="2",
        OPENBLAS_NUM_THREADS="2",
        VECLIB_MAXIMUM_THREADS="2",
    )
    specs = specifications(BATCH, phrases("fresh"))
    clips = bank(args.audio_root / BATCH, specs)
    ids = PART[args.part]
    if args.task == "score":
        score(args.inputs, ids, specs, clips)
    else:
        require(not args.inputs, "Unexpected transcript files")
        decode(args.task, clips, ids)


if __name__ == "__main__":
    main()
