"""Transcribe the bundled synthetic replies. Never open user files or audio devices."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from freefall.audio.sources import read_wav

from offline import listener
from offline.spoken_text import PROMPTS
from offline.stream_asr import Model

APP = Path(__file__).resolve().parents[2]


def main():
    models = [Model(lang, APP / ".work/cache/stream", threads=2) for lang in ("en", "he")]
    with ThreadPoolExecutor(max_workers=1) as pool:
        for index, lang in enumerate(("en", "he")):
            for key, pair in PROMPTS.items():
                path = APP / "assets/replies" / lang / (key + ".wav")
                pcm, rate = read_wav(path)
                decoder = listener.Decoder(models, pool)
                decoder.add(b"\0\0" * (rate // 4) + pcm, rate, start=True)
                texts = decoder.finish(340)
                wake = {}
                for name in ("nova", "computer"):
                    proposal, awake, _ = listener.choose(texts, True, name)
                    wake[name] = {"awake": bool(awake), "kind": proposal.kind if proposal else None}
                print(
                    json.dumps(
                        {
                            "lang": lang,
                            "name": key,
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                            "expected": pair[index],
                            "raw": dict(zip(("en", "he"), texts, strict=True)),
                            "wake": wake,
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
