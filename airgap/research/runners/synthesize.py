"""Generate local speech on a Mac for developer tests. Audio is never included in a release."""

import argparse
import hashlib
import json
import re
import subprocess
import tempfile
import wave
from pathlib import Path

if __package__:
    from .audio_bank import bank, decode
else:
    from audio_bank import bank, decode

ROOT = Path(__file__).resolve().parents[1]
AUDIO_ROOT = ROOT.parent / ".work/research/speech"
FROZEN = {
    "next": ("tests/next.jsonl", "6784c5a97483cdad6436a4c7c1fe6321da22a3aec6d38daa53e30fa389203bec", 84),
    "home": ("benchmarks/home.jsonl", "aa861395ce9b6ee62ac69a40abfc65ee0432e5dbc4a25d7cc6fb45cdf24526da", 170),
    "opus": ("benchmarks/opus.jsonl", "efc996457d1a62272812b833c8edbc8f411bab90860788d6c50c4bde5cddd624", 72),
    "workday": (
        "benchmarks/workday.jsonl",
        "c67171c19edf312238567f9da0fcc55e1fdc5c7628d5f84d3d2223e9896d3e06",
        450,
    ),
    "pairs": ("benchmarks/pairs.jsonl", "e292912472690266662d3304f3336eaf40e78b56ac00cfaf9caff11cbe9bc143", 30),
    "fresh": ("tests/fresh.jsonl", "7823a9f31acd065816fe7e247488a10ac2837f92b627da96fda72b5ed97867ef", 144),
    "general": (
        "tests/general_holdout.jsonl",
        "8e9476b960d89c19f0b87d7eb2dff89116b722944ff50b68dec11afe154dca62",
        144,
    ),
    "everyday": (
        "benchmarks/everyday.jsonl",
        "0c6b6583e7681d5fd02e7c57c8ec2f3f5307a19f37cfc325369448bdabdc02f9",
        242,
    ),
}


def frozen(name):
    path, digest, count = FROZEN[name]
    raw = (ROOT.parent / path).read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != digest or len(raw.splitlines()) != count:
        raise ValueError(f"Frozen {name} prompts changed")
    return [json.loads(line) for line in raw.splitlines()]


def say(words, voice, rate, dest):
    subprocess.run(
        [
            "/usr/bin/say",
            "-v",
            voice,
            "-r",
            str(rate),
            "-o",
            str(dest),
            "--file-format=WAVE",
            "--data-format=LEI16@16000",
        ],
        input=words.encode("utf-8"),
        check=True,
    )


def segments(text):
    for part in re.split("([a-zA-Z]+(?: [a-zA-Z]+)*)", text):
        phrase = part.strip()
        if any(c.isalnum() for c in phrase):
            yield dict(prompt=phrase, voice="Samantha" if phrase.isascii() else "Carmit")


def dual(parts, rate, dest):
    """Alternate Hebrew and English voices. Trim extra silence at artificial joins."""
    import numpy as np

    frames = []
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        for index, part in enumerate(parts):
            name = Path(d) / f"word{index}.wav"
            say(part["prompt"], part["voice"], rate, name)
            raw = decode(name.read_bytes(), name)
            points = np.flatnonzero(np.abs(np.frombuffer(raw, "<i2").astype(np.int32)) > 140)
            if not len(points):
                raise ValueError(f"No speech in segment {index}")
            frames.append(raw[max(0, points[0] - 240) * 2 : (points[-1] + 240) * 2])
    with wave.open(str(dest), "wb") as output:
        output.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        output.writeframes(b"".join(frames))


def phrases(name):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", name):
        raise ValueError("Invalid fixture name")
    if name in FROZEN:
        return [(r["context"], r["kind"], r["value"], r["text"]) for r in frozen(name)]
    if name == "blind":
        raw = (ROOT.parent / "tests/mixed_blind.json").read_bytes().replace(b"\r\n", b"\n")
        if (
            hashlib.sha256(raw).hexdigest()
            != "dad418811fa5c8130b9a77a39f1805464dc3f76b3f7f2637979ca8acec351dad"
        ):
            raise ValueError("Frozen blind prompts changed")
        return [
            (
                r["context"] if r["draft"] else "negative",
                "type" if r["draft"] else "",
                r["text"] if r["draft"] else "",
                r["text"],
            )
            for r in json.loads(raw)
        ]
    lines = (ROOT / "fixtures" / (name + ".txt")).read_text(encoding="utf-8").splitlines()
    return [line.split("|") for line in lines if line and not line.startswith("#")]


def specifications(batch, rows):
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*-(single|dual|push)-[1-9][0-9]*", batch):
        raise ValueError("Expected a local NAME-STYLE-RATE batch")
    name, style, rate = batch.rsplit("-", 2)
    specs = {}
    for i, (group, kind, value, text) in enumerate(rows, 1):
        english = name in FROZEN and not re.search("[א-ת]", text)
        wake = "" if style == "push" else ("Nova, " if english else "נובה, ")
        words = wake + text
        split = style == "dual" and bool(re.search("[a-zA-Z]", words))
        specs[f"{i:03}.wav"] = dict(
            batch=batch,
            group=group,
            expected=[kind, value],
            text=text,
            prompt=words,
            mode="ptt" if style == "push" else "hands",
            voice="Carmit+Samantha" if split else ("Samantha" if english else "Carmit"),
            rate=int(rate),
            synthesis="say-dual-v1" if split else "say-v1",
            **({"segments": list(segments(words))} if split else {}),
        )
    return specs


def generate(name, spec, pending):
    if spec["synthesis"] == "say-dual-v1":
        dual(spec["segments"], spec["rate"], pending)
    else:
        say(spec["prompt"], spec["voice"], spec["rate"], pending)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--set", default="workplace")
    parser.add_argument("--style", choices=("single", "dual", "push"), default="single")
    parser.add_argument("--rate", type=int, default=155)
    parser.add_argument(
        "--out", type=Path, default=AUDIO_ROOT, help="Use a fresh root for changed or legacy inputs"
    )
    args = parser.parse_args()
    if args.rate < 1:
        parser.error("Choose a positive speech rate")
    batch = f"{args.set}-{args.style}-{args.rate}"
    specs = specifications(batch, phrases(args.set))
    clips = bank(args.out / batch, specs, generate)
    print(batch, len(clips), "verified", next(iter(clips.values())).proof["manifest_sha256"], flush=True)


if __name__ == "__main__":
    main()
