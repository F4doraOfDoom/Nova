"""Offline-only synthetic commands. Run with the cached TTS environment in voice-lab."""

import argparse
import hashlib
import subprocess
import wave
from pathlib import Path

import numpy as np
import onnxruntime as ort
from cohort import LOCK, cases

ort.disable_telemetry_events()
original = ort.InferenceSession.__init__


def one(self, path_or_bytes, sess_options=None, *args, **kwargs):
    opts = sess_options or ort.SessionOptions()
    opts.intra_op_num_threads = opts.inter_op_num_threads = 1
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    return original(self, path_or_bytes, opts, *args, **kwargs)


ort.InferenceSession.__init__ = one
import blue_onnx as blue  # noqa: E402

blue.default_num_threads = lambda: 1
from kokoro_onnx import Kokoro  # noqa: E402


def tts(engine, r, i):
    front = engine.tts.g2p
    heb = front.site_phonemes(r["he"], "he").strip(". ")
    en = front._espeak(r["en"], "en")
    assert en != r["en"]
    text = heb + " " + en
    print(i, r["text"], text, flush=True)
    return engine.synthesize(text, lang="he", text_is_phonemes=True, seed=19261 + i, speed=1.0)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("cohort", choices=LOCK)
    a.add_argument("directory", type=Path)
    opts = a.parse_args()
    WAV = opts.directory
    WAV.mkdir(parents=True, exist_ok=False)
    rows = cases(opts.cohort)
    prev = None
    for i, r in enumerate(rows):
        out = WAV / f"{i:03}.wav"

        name = r["speaker"]
        if name != prev:
            if r["language"] == "he":
                engine = blue.BlueTTS(
                    onnx_dir="bundle/onnx",
                    style_json="bundle/voices/" + name + ".json",
                    providers=["CPUExecutionProvider"],
                )
            else:
                engine = Kokoro.from_session(
                    ort.InferenceSession("kokoro-v1.0.onnx", providers=["CPUExecutionProvider"]),
                    "voices-v1.0.bin",
                )
            prev = name
        if opts.cohort == "ipa":
            x, sr = tts(engine, r, i)
        elif r["language"] == "he":
            x, sr = engine.synthesize(r["text"], lang="he", seed=11337 + i, speed=1.0)
        else:
            x, sr = engine.create(
                r["text"],
                voice=name,
                speed=1.0,
                lang="en-us" if name.startswith("a") else "en-gb",
            )
        x = np.asarray(x, dtype="<f4").reshape(-1)
        assert np.isfinite(x).all() and np.abs(x).max() > 0.01
        x = x * min(0.86 / np.abs(x).max(), 0.1 / np.mean(x * x) ** 0.5)
        raw = subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-threads",
                "1",
                "-filter_threads",
                "1",
                "-f",
                "f32le",
                "-ac",
                "1",
                "-ar",
                str(sr),
                "-i",
                "pipe:0",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ],
            input=x.astype("<f4").tobytes(),
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
        assert 4000 < len(raw) < 260000
        with wave.open(str(out) + ".part", "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(raw)
        Path(str(out) + ".part").rename(out)
        print(i, name, len(raw), hashlib.sha256(raw).hexdigest(), flush=True)


if __name__ == "__main__":
    main()
