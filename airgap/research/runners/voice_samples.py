"""Rebuild Nova's synthetic QA speech in the same offline environment as replies.py.

No microphone, user audio or inference service. Keep the sources and attribution
with the QA samples. Variations here are engineering probes, not independent users.
"""

import argparse
import hashlib
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
import soundfile as sf
from replies import synthesize

SAMPLES = {
    "scroll-he": ("he", "נוֹבָה, גְּלוֹל לְמַטָּה."),
    "scroll-he-2": ("he", "נובה גלול למטה"),
    "scroll-en": ("en", "Nova, scroll down."),
    "minutes-he": ("he", "הישיבה תתקיים ביום שני, בשעה עשר בבוקר."),
    "minutes-mixed": ("he", "דנה תבדוק את ה-API ביום חמישי."),
    "minutes-en": ("en", "The review was postponed until Thursday."),
}


def produce(folder):
    folder.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as scratch:
        raw = Path(scratch) / "raw.wav"
        for language in ("he", "en"):
            create = synthesize(language)
            for key, (lang, text) in SAMPLES.items():
                if lang != language:
                    continue
                path = folder / (key + ".wav")
                x, rate = create(text)
                signal = np.asarray(x, dtype=np.float32).reshape(-1)
                active = np.flatnonzero(np.abs(signal) > 0.004)
                signal = signal[max(0, active[0] - rate // 6) : active[-1] + rate // 8]
                if not np.isfinite(signal).all() or not rate / 2 < signal.size < 12 * rate:
                    raise ValueError(key)
                gain = min(0.86 / max(abs(signal)), 0.10 / np.mean(signal**2) ** 0.5)
                sf.write(raw, signal * gain, rate, subtype="PCM_16")
                subprocess.run(
                    [
                        "ffmpeg",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-y",
                        "-i",
                        str(raw),
                        "-ar",
                        "16000",
                        "-ac",
                        "1",
                        "-acodec",
                        "pcm_s16le",
                        "-fflags",
                        "+bitexact",
                        "-flags:a",
                        "+bitexact",
                        str(path),
                    ],
                    check=True,
                )
                with wave.open(str(path)) as f:
                    assert f.getparams()[:3] == (1, 2, 16000)
                print(hashlib.sha256(path.read_bytes()).hexdigest(), path.name, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    produce(parser.parse_args().folder)
