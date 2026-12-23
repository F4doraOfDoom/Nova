"""A separate Hebrew Whisper CPU comparison. Reads only fixed synthetic fixtures in the research cache."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
from paths import cache as CACHE
from synthesize import AUDIO_ROOT, bank, phrases, specifications


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--batch", choices=("single", "dual", "push"), required=True)
    cli.add_argument("--bias", action="store_true")
    cli.add_argument("--audio-root", type=Path, default=AUDIO_ROOT)
    args = cli.parse_args()
    batch = f"workplace-{args.batch}-155"
    prompts = phrases("workplace")
    clips = bank(args.audio_root / batch, specifications(batch, prompts))
    selected = prompts[:20]
    from faster_whisper import WhisperModel

    if not (CACHE / "ivrit" / "model.bin").is_file():
        cli.error("Missing local ivrit model")
    prompt = (
        "נובה, AI, API, dashboard, subagent, branch, commit, testing, roadmap, grilling, code review, feedback, meeting, deadline, Claude, OpenCode, build, merge, backend, bug, action items, status, refactor, draft, unit tests, migration, logs, pipeline, pull request, diff."
        if args.bias
        else None
    )
    start = time.perf_counter()
    engine = WhisperModel(
        str(CACHE / "ivrit"), device="cpu", cpu_threads=4, compute_type="int8", local_files_only=True
    )
    print(
        json.dumps(
            dict(
                model="ivrit-ai/whisper-large-v3-turbo-ct2",
                batch=args.batch,
                audio_batch=batch,
                limit=20,
                total=len(prompts),
                selected=len(selected),
                selection="first rows in fixture order",
                initial_prompt=prompt,
                load_ms=round(1000 * (time.perf_counter() - start), 3),
            ),
            ensure_ascii=False,
        ),
        flush=True,
    )
    for i, (group, kind, value, _) in enumerate(selected, 1):
        clip = clips[f"{i:03}.wav"]
        data = np.frombuffer(clip.pcm, "<i2").astype(np.float32) / 32768
        start = time.perf_counter()
        segments, _ = engine.transcribe(
            data,
            language="he",
            beam_size=1,
            temperature=0.0,
            condition_on_previous_text=False,
            initial_prompt=prompt,
        )
        text = " ".join(s.text.strip() for s in segments)
        print(
            json.dumps(
                dict(
                    id=i,
                    audio=clip.proof,
                    group=group,
                    expected=[kind, value],
                    texts=[text],
                    decode_ms=[round((time.perf_counter() - start) * 1e3, 3)],
                ),
                ensure_ascii=False,
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
