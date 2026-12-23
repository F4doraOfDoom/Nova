"""Measure complete-utterance decoding and transcriptions on synthetic fixtures only. No desktop input."""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from paths import app as ROOT
from synthesize import AUDIO_ROOT, FROZEN, bank, phrases, specifications

from offline.listener import Decoder
from offline.stream_asr import Model
from offline.voice_commands import parse

CACHE = ROOT / ".work/cache"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batch")
    cli.add_argument("--model", choices=("stream", "whisper"), default="stream")
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--audio-root", type=Path, default=AUDIO_ROOT)
    args = cli.parse_args()
    match = re.fullmatch(r"([a-zA-Z0-9_][a-zA-Z0-9_-]*)-(single|dual|push)-[1-9][0-9]*", args.batch)
    if not match or args.limit < 0:
        cli.error("Use a synthetic batch such as workplace-single-155")
    if match[1] in FROZEN or match[1] == "blind":
        cli.error("Use utterances.py for command datasets")
    examples = phrases(match[1])
    clips = bank(args.audio_root / args.batch, specifications(args.batch, examples))
    from freefall.audio import local_speech

    local_speech.models_root = lambda: CACHE / "models"
    started = time.perf_counter()
    if args.model == "stream":
        nets = [Model(lang, CACHE / "stream", threads=4 if lang == "he" else 2) for lang in ["he", "en"]]
    else:
        import onnxruntime as ort

        ort.disable_telemetry_events()
        if not local_speech.installed("whisper:small"):
            cli.error("Missing local Whisper small model")
        net = local_speech.Model("whisper:small")
    print(
        json.dumps(
            dict(
                model=args.model,
                batch=args.batch,
                total=len(examples),
                selected=min(args.limit or len(examples), len(examples)),
                scheduling="complete utterance, unpaced audio, decode compute only",
                load_ms=round((time.perf_counter() - started) * 1000, 3),
            )
        ),
        flush=True,
    )
    for i, (group, kind, value, _phrase) in enumerate(examples, 1):
        if args.limit and i > args.limit:
            break
        clip = clips[f"{i:03}.wav"]
        pcm, rate = clip.pcm, 16000
        answers = []
        timings = []
        if args.model == "stream":
            for model in nets:
                start = time.perf_counter()
                decoder = Decoder([model], None)
                decoder.add(pcm[:640], rate, start=True)
                decoder.add(pcm[640:], rate)
                answers.extend(decoder.finish(100))
                timings.append(round((time.perf_counter() - start) * 1e3, 3))
        else:
            start = time.perf_counter()
            answers.append(net.transcribe(pcm, rate, "he"))
            timings.append(round((time.perf_counter() - start) * 1e3, 3))
        preliminary = parse(answers[0], match[2] != "push")
        print(
            json.dumps(
                dict(
                    id=i,
                    audio=clip.proof,
                    group=group,
                    expected=[kind, value],
                    texts=answers,
                    decode_ms=timings,
                    first_parse=[preliminary.kind, preliminary.value] if preliminary else None,
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
