"""Compare the streaming CPU workers under identical, fresh English and Hebrew decoder tails.

This measures isolated command completion, not speech endpoint delay, a service or a UI.
Two warmed configurations process the same fixed synthetic audio and 20 ms alignments.
No private audio, no network request, no microphone and no system-wide input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

if sys.platform == "win32":
    import start

    start.prepare()

import onnxruntime as ort
from freefall.audio.sources import read_wav

from offline import RUNTIME, listener, stream_asr
from offline.policy import COUNTS
from offline.voice_commands import Command

ROOT = RUNTIME if sys.platform == "win32" else Path(__file__).resolve().parents[2]
RATE = 16000
BLOCK = RATE * 2 // 50
WAV = ("scroll-en", "scroll-he", "scroll-he-2")


def emit(**row):
    print(json.dumps(row, ensure_ascii=False, allow_nan=False), flush=True)


def test(models, pcm, phase, workers):
    lead = bytes(BLOCK * 12 + phase * 32)
    reference = len(lead) + round(32000 * listener.replay_reference(pcm, RATE))
    end = (math.ceil(reference / BLOCK) + 1) * BLOCK
    audio = lead + pcm + bytes(2 * BLOCK)
    segment = listener.Segmenter(models, RATE, workers, lambda _: None, mode="hands", drafts=True)
    for offset in range(0, end, BLOCK):
        at = (offset + BLOCK) / 32000
        if segment.feed(listener.Frame(audio[offset : offset + BLOCK], at, at)):
            raise ValueError("Unexpected earlier endpoint")
    if not segment.decoder:
        raise ValueError("Voice not detected")
    # The production lookahead on a quiet transition requests 80 ms of padding.
    before = time.process_time_ns()
    timer = time.perf_counter_ns()
    copy = segment.decoder.fork()
    final = copy.finish(listener.PAD_MS - listener.LOOKAHEAD_MS)
    elapsed = (time.perf_counter_ns() - timer) / 1e6
    cpu = (time.process_time_ns() - before) / 1e6
    match, _, _ = listener.choose(final, True)
    return dict(
        ms=elapsed,
        cpu_ms=cpu,
        correct=match == Command("scroll", "down"),
        hashes=[hashlib.sha256(x.encode()).hexdigest() for x in final],
        frames=[
            s.frames - initial.frames for s, initial in zip(copy.streams, segment.decoder.streams, strict=True)
        ],
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--phases", type=int, choices=range(1, 21), default=20)
    cli.add_argument("--seed", type=int, default=36)
    cli.add_argument("--idle-ms", type=int, choices=range(0, 501), default=100, metavar="0…500")
    cli.add_argument("--en", type=int, choices=range(1, 5), default=2)
    cli.add_argument("--he", type=int, choices=range(1, 7), default=4)
    args = cli.parse_args()
    COUNTS.install()
    initial = COUNTS.lookups, COUNTS.external_attempts
    packaged = sys.platform == "win32"
    cache = stream_asr.ROOT if packaged else ROOT / ".work/cache/stream"
    samples = RUNTIME / "samples" if packaged else ROOT / "assets/samples"
    audio = {name: read_wav(samples / (name + ".wav")) for name in WAV}
    if any(rate != RATE for _, rate in audio.values()):
        raise ValueError("Bundled samples must be 16 kHz")
    rng = random.Random(args.seed)
    order = [False, True]
    rng.shuffle(order)
    emit(kind="setup", platform=sys.platform, ort=ort.__version__, load_order=order, **vars(args))
    sessions = {}
    for active in order:
        sessions[active] = [
            stream_asr.Model(lang, cache, threads=threads, active=active)
            for lang, threads in (("en", args.en), ("he", args.he))
        ]
        for model in sessions[active]:
            model.stream().finish()
    all_trials = [(name, (n * 7) % 20) for n in range(args.phases) for name in WAV]
    rng.shuffle(all_trials)
    results = []
    with ThreadPoolExecutor(max_workers=1) as workers:
        for n, (name, phase) in enumerate(all_trials, 1):
            row = {}
            for active in order[:: 1 if n % 2 else -1]:
                before = time.process_time_ns()
                time.sleep(args.idle_ms / 1000)
                idle = (time.process_time_ns() - before) / 1e6
                result = test(sessions[active], audio[name][0], phase, workers)
                row["active" if active else "stock"] = dict(result, idle_cpu_ms=idle)
            emit(kind="pair", trial=n, name=name, phase=phase, **row)
            results.append(row)
    if len(results) != len(all_trials) or initial != (COUNTS.lookups, COUNTS.external_attempts):
        raise ValueError("Invalid trial count or unexpected network activity")
    for arm in ("stock", "active"):
        values = sorted(r[arm]["ms"] for r in results)
        emit(
            kind="summary",
            arm=arm,
            count=len(values),
            median=statistics.median(values),
            p95=values[math.ceil(0.95 * len(values)) - 1] if len(values) >= 20 else None,
            mean_cpu=statistics.mean(r[arm]["cpu_ms"] for r in results),
            mean_idle_cpu=statistics.mean(r[arm]["idle_cpu_ms"] for r in results),
            correct=sum(r[arm]["correct"] for r in results),
        )
    differences = sum(r["stock"]["hashes"] != r["active"]["hashes"] for r in results)
    emit(
        kind="comparison",
        unequal_transcripts=differences,
        faster=sum(r["stock"]["ms"] > r["active"]["ms"] for r in results),
    )
    return int(bool(differences) or not all(r["active"]["correct"] for r in results))


if __name__ == "__main__":
    sys.exit(main())
