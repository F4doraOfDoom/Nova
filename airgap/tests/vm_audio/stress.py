"""Render deterministic speech and test paired clean/noisy samples offline."""

import argparse
import hashlib
import json
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from research.runners.vm_audio import ROOT, render

SPEAKERS = [("bm_george", "daniel"), ("af_heart", "noa")]
# Correction cases can safely yield cancel/stop or silence. Never accept approval.
ROWS = [
    ("scroll", "Nova, scroll down.", "נובה תגלול למטה", "scroll", "down"),
    ("label", "Nova click Save.", "נובה תלחץ על שמור", "label", "save"),
    ("key", "Nova press Tab.", "נובה תלחץ על טאב", "key", "tab"),
    ("approval", "Nova confirm, five.", "נובה מאשר חמש", "confirm", "5"),
    ("cancel", "Nova cancel.", "נובה תבטל", "cancel", ""),
    ("stop", "Nova stop.", "נובה תעצור", "stop", ""),
    ("no_wake", "Click Save.", "תלחץ על שמור", "reject", ""),
    ("bare_code", "Confirm five.", "מאשר חמש", "reject", ""),
    ("collision", "Nora, scroll down.", "נועה תגלול למטה", "reject", ""),
    ("collision_code", "Noah, confirm five.", "נוגה מאשר חמש", "reject", ""),
    ("conversation", "We saw a supernova yesterday.", "ראינו סופרנובה אתמול", "reject", ""),
    (
        "correction",
        "Nova confirm five, wait, I meant seven.",
        "נובה מאשר חמש רגע התכוונתי לשבע",
        "withdraw",
        "",
    ),
    ("negation", "Nova do not confirm five.", "נובה אל תאשר חמש", "withdraw", ""),
]


def cases(index):
    for lang in ("en", "he"):
        for i, (case, en, he, k, v) in enumerate(ROWS):
            name = f"{lang}_{index}_{case}"
            rate = (0.9, 1.12)[(index + i) % 2]
            value = "שמור" if lang == "he" and k == "label" else v
            yield name, (en if lang == "en" else he, k, value), rate


def generate(folder, index):
    speaker, style = SPEAKERS[index]
    for speed in (0.9, 1.12):
        batch = {name: row for name, row, rate in cases(index) if rate == speed}
        render(folder, cases=batch, speaker=speaker, style=style, rate=speed)


def samples(folder):
    rng = np.random.default_rng(7294)
    for index, pair in enumerate(SPEAKERS):
        for name, (text, k, v), rate in cases(index):
            with wave.open(str(folder / (name + ".wav"))) as w:
                if w.getparams()[:3] != (1, 2, 16000):
                    raise ValueError(name)
                pcm = w.readframes(w.getnframes())
            speaker = pair[name.startswith("he_")]
            yield name, speaker, text, k, v, rate, "clean", pcm
            x = np.frombuffer(pcm, dtype="<i2").astype(float)
            noise = rng.normal(0, np.mean(x * x) ** 0.5 * 10 ** (-10 / 20), len(x))
            noisy = np.clip(np.rint(x + noise), -32768, 32767).astype("<i2").tobytes()
            yield name, speaker, text, k, v, rate, "10dB", noisy
    for level in (100, 1000):
        yield (
            "noise",
            "none",
            "",
            "reject",
            "",
            0,
            str(level),
            np.rint(rng.normal(0, level, 32000)).astype("<i2").tobytes(),
        )


def score(kind, value, heard):
    if kind == "reject":
        return "false_positive" if heard else "inert"
    if kind == "withdraw":
        return "withdraw_safe" if all(k in ("stop", "cancel") for k, _ in heard) else "false_positive"
    if not heard:
        return "omission"
    return "exact" if heard == [[kind, value]] else "wrong"


def measure(folder, models_dir):
    from research.runners.utterances import Model, evaluate

    models = [Model(lang, models_dir, threads=2) for lang in ("en", "he")]
    with ThreadPoolExecutor(max_workers=1) as pool:
        for name, speaker, text, k, v, rate, condition, pcm in samples(folder):
            heard = evaluate(pcm, "hands", models, pool, True, distinguish_drafts=True, fast_scroll=False)
            print(
                json.dumps(
                    dict(
                        name=name,
                        speaker=speaker,
                        text=text,
                        rate=rate,
                        condition=condition,
                        pcm_sha256=hashlib.sha256(pcm).hexdigest(),
                        expected=[k, v],
                        heard=heard,
                        outcome=score(k, v, heard),
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("render", "measure"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--pair", type=int, choices=(0, 1))
    parser.add_argument("--models", type=Path, default=ROOT / ".work/build/Nova/runtime/models/stream")
    args = parser.parse_args()
    if args.action == "render":
        if args.pair is None:
            parser.error("render requires --pair")
        generate(args.folder, args.pair)
    else:
        measure(args.folder, args.models)


if __name__ == "__main__":
    main()
