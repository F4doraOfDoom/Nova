"""Build static bilingual TTS replies in a disposable build environment, with networking denied."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import wave
from pathlib import Path

from offline.spoken_text import PROMPTS


def synthesize(lang):
    if lang == "en":
        from kokoro_onnx import Kokoro

        engine = Kokoro("kokoro-v1.0.onnx", "voices-v1.0.bin")
        return lambda text: engine.create(text, voice="bm_george", speed=1.04, lang="en-gb")
    from blue_onnx import BlueTTS

    engine = BlueTTS(
        onnx_dir="bundle/onnx", style_json="bundle/voices/daniel.json", providers=["CPUExecutionProvider"]
    )
    return lambda text: engine.synthesize(text, lang="he", seed=23871, speed=1.05)


def main():
    import numpy as np
    import soundfile as sf

    parser = argparse.ArgumentParser()
    parser.add_argument("lang", choices=("he", "en"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    create = synthesize(args.lang)
    folder = args.output / args.lang
    folder.mkdir(exist_ok=True, parents=True)
    for key, words in PROMPTS.items():
        p = folder / (key + ".wav")
        text = words[args.lang == "he"]
        x, rate = create(text)
        samples = np.asarray(x, dtype=np.float32).reshape(-1)
        voiced = np.flatnonzero(np.abs(samples) > 0.004)
        samples = samples[max(0, voiced[0] - rate // 18) : voiced[-1] + rate // 10]
        if not np.isfinite(samples).all() or not rate / 6 < samples.size < 6 * rate:
            raise ValueError(key)
        gain = min(0.86 / max(abs(samples)), 0.10 / np.mean(samples**2) ** 0.5)
        orig = p.with_suffix(".original.wav")
        sf.write(orig, samples * gain, rate, subtype="PCM_16")
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-i",
                str(orig),
                "-ar",
                "22050",
                "-ac",
                "1",
                "-acodec",
                "pcm_s16le",
                "-fflags",
                "+bitexact",
                "-flags:a",
                "+bitexact",
                str(p),
            ],
            check=True,
        )
        orig.unlink()
        with wave.open(str(p)) as f:
            duration = round(f.getnframes() / f.getframerate(), 3)
        print(
            json.dumps(
                dict(
                    key=key, lang=args.lang, seconds=duration, sha256=hashlib.sha256(p.read_bytes()).hexdigest()
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
