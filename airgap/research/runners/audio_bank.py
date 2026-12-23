"""Bind synthetic WAVs to ordered prompts. This checks consistency, not authorship.

A bank is immutable. Regenerate in a fresh directory if inputs change or an
older experiment has no manifest. Only use synthetic, nonpersonal prompts.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import struct
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Clip:
    pcm: bytes
    proof: dict


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def decode(data, name):
    with wave.open(io.BytesIO(data), "rb") as stream:
        if stream.getparams()[:3] != (1, 2, 16000) or not stream.getnframes():
            raise ValueError(f"Expected nonempty mono 16-bit 16 kHz WAV in {name}")
        pcm = stream.readframes(stream.getnframes())
        if len(pcm) != stream.getnframes() * 2:
            raise ValueError(f"Truncated WAV in {name}")
        return pcm


def audible(pcm):
    """Require three 20 ms frames of varying signal above −45 dBFS.

    Remove DC per frame and tolerate intervening gaps. This excludes empty
    negatives and isolated clicks. It cannot establish intelligibility.
    """
    frame = struct.Struct("<320h")
    floor = 32768**2 * 10 ** (-45 / 10)
    count = 0
    for offset in range(0, len(pcm) - frame.size + 1, frame.size):
        samples = frame.unpack_from(pcm, offset)
        variance = sum(x * x for x in samples) / len(samples) - (sum(samples) / len(samples)) ** 2
        if variance > floor:
            count += 1
            if count == 3:
                return True
    return False


def inspect(folder, specs):
    rows, frames = [], []
    for name, spec in specs.items():
        path = folder / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or linked WAV {name}")
        # Hash and decode the same bytes. Replay never reopens an unchecked file.
        data = path.read_bytes()
        pcm = decode(data, name)
        if not audible(pcm):
            raise ValueError(f"Insufficient audible signal in {name}")
        frames.append(pcm)
        rows.append(
            dict(file=name, prompt_sha256=digest(spec["prompt"].encode()), wav_sha256=digest(data), spec=spec)
        )
    manifest = canonical(dict(format="nova-speech-v1", clips=rows)) + b"\n"
    checksum = digest(manifest)
    return manifest, {
        row["file"]: Clip(
            pcm,
            dict(
                file=row["file"],
                manifest_sha256=checksum,
                prompt_sha256=row["prompt_sha256"],
                wav_sha256=row["wav_sha256"],
            ),
        )
        for row, pcm in zip(rows, frames, strict=True)
    }


def bank(folder, specs, generate=None):
    """Verify an entire batch before returning even one sample. Never adopt loose WAVs.

    specs maps WAV basenames to ordered JSON inputs. generate(name, spec, path)
    may create a clean bank. It never repairs or overwrites previously saved files.
    """
    folder = Path(folder)
    if not specs or folder.is_symlink():
        raise ValueError("Expected a nonempty specification and a local directory")
    for name, spec in specs.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]+\.wav", name) or not (
            all(isinstance(spec.get(key), str) and spec[key].strip() for key in ("voice", "prompt", "mode"))
            and type(spec.get("rate")) is int
            and spec["rate"] > 0
        ):
            raise ValueError("Invalid WAV name or missing synthesis parameters")
    if len(set(name.casefold() for name in specs)) != len(specs):
        raise ValueError("Duplicate WAV filename")
    path = folder / "manifest.json"
    if generate is not None and (not folder.exists() or not any(folder.iterdir())):
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as work:
            stage = Path(work)
            for name, spec in specs.items():
                generate(name, json.loads(canonical(spec)), stage / name)
            manifest = inspect(stage, specs)[0]
            # Exclusive creation also refuses a concurrent/partial producer.
            for name in specs:
                with (folder / name).open("xb") as dest:
                    dest.write((stage / name).read_bytes())
            with path.open("xb") as dest:
                dest.write(manifest)
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"Missing local manifest in {folder}. Synthesize to a fresh directory.")
    if {p.name for p in folder.iterdir() if p.suffix.lower() == ".wav"} != set(specs):
        raise ValueError(f"Unexpected WAV inventory in {folder}")
    manifest, clips = inspect(folder, specs)
    if path.read_bytes() != manifest:
        raise ValueError(f"Prompt, settings or WAV mismatch in {folder}. Synthesize to a fresh directory.")
    return clips
