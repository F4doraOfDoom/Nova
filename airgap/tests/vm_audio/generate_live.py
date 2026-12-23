"""Reproduce four shorter synthetic interrupt clips for the live timing harness."""

import argparse
import hashlib
import io
import json
import struct
import wave
from pathlib import Path

BANK = Path(__file__).resolve().parent
TRIMS = {"he_cancel": 410, "en_cancel": 75, "he_stop": 410, "en_stop": 60}
MANIFEST_SHA256 = "feb640bfa28f366415984c520f3d40b24a3005966f3c95c446b489e5559994b9"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pcm(data):
    with wave.open(io.BytesIO(data), "rb") as w:
        if w.getparams()[:3] != (1, 2, 16000) or w.getcomptype() != "NONE":
            raise ValueError("Expected mono PCM16 at 16 kHz")
        raw = w.readframes(w.getnframes())
        if not raw or len(raw) != 2 * w.getnframes():
            raise ValueError("Missing PCM samples")
        return raw


def trim(data, ms):
    samples = pcm(data)
    cut = len(samples) - ms * 32
    if not 0 < cut < len(samples):
        raise ValueError("Invalid trim duration")
    # Even the loudest individual discarded sample must be below -54 dBFS.
    if any(abs(v) > 64 for (v,) in struct.iter_unpack("<h", samples[cut:])):
        raise ValueError("Refusing to remove audible samples")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(samples[:cut])
    return buf.getvalue()


def products(bank):
    manifest = (bank / "manifest.json").read_bytes()
    if digest(manifest) != MANIFEST_SHA256:
        raise ValueError("Unexpected source manifest")
    sources = json.loads(manifest)
    files = {}
    rows = {}
    for name, ms in TRIMS.items():
        original = (bank / (name + ".wav")).read_bytes()
        source_hash = digest(original)
        if source_hash != sources[name]["sha256"]:
            raise ValueError(f"Source mismatch for {name}")
        file = name + "_live.wav"
        files[file] = trim(original, ms)
        rows[name] = dict(file=file, sha256=digest(files[file]), source_sha256=source_hash, trim_ms=ms)
    files["live.json"] = (json.dumps(rows, indent=2, sort_keys=True) + "\n").encode("ascii")
    return files


def replay(bank):
    from concurrent.futures import ThreadPoolExecutor

    from offline.listener import replay_reference
    from research.runners.utterances import Model, evaluate

    models = [Model(lang, BANK.parents[1] / ".work/cache/stream", threads=1) for lang in ("en", "he")]
    with ThreadPoolExecutor(max_workers=1) as pool:
        for name in TRIMS:
            intended = [[name.split("_")[1], ""]]
            previous = None
            for suffix in ("", "_live"):
                file = name + suffix + ".wav"
                raw = pcm((bank / file).read_bytes())
                trace = {"segments": [], "hypotheses": []}
                heard = evaluate(
                    raw, "hands", models, pool, True, trace, distinguish_drafts=True, fast_scroll=False
                )
                end = [s["end_ms"] for s in trace["segments"] if s["command"]]
                audible = replay_reference(raw, 16000)
                if heard != intended or (previous is not None and previous != (audible, end)):
                    raise ValueError(f"Changed command or speech timing for {file}")
                previous = audible, end
                print(file, heard, "audible_ms", round(audible * 1000, 3), "route_ms", end)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Regenerate the four derivatives and live.json")
    parser.add_argument(
        "--replay", action="store_true", help="Also check the source listener with cached models"
    )
    args = parser.parse_args()
    files = products(BANK)
    for name, data in files.items():
        path = BANK / name
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink for {name}")
        if args.write and not path.exists():
            path.write_bytes(data)
        if path.read_bytes() != data:
            raise ValueError(f"File differs from the derived bytes: {name}")
    print("live.json", digest(files["live.json"]))
    if args.replay:
        replay(BANK)


if __name__ == "__main__":
    main()
