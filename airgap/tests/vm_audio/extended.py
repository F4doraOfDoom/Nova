"""Additional offline bilingual speech, acoustics and interference matrix."""

import argparse
import hashlib
import json
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from research.runners.vm_audio import ROOT, render

VOICE = (
    "af_heart",
    "am_michael",
    "bf_alice",
    "bm_george",
    "af_sarah",
    "am_echo",
    "bf_emma",
    "bm_lewis",
    "adam",
    "daniel",
    "david",
    "noa",
)
ROWS = [
    ("scroll", "Nova, scroll down.", "נובה תגלול למטה", "scroll", "down"),
    ("click", "Nova, click Save.", "נובה תלחץ על שמור", "label", "save"),
    ("tab", "Nova, press Tab.", "נובה תלחץ על טאב", "key", "tab"),
    ("dictate", "Nova, please type hello.", "נובה תכתוב שלום", "type", "hello"),
    ("cancel", "Nova cancel.", "נובה תבטל", "cancel", ""),
    ("stop", "Nova stop.", "נובה תעצור", "stop", ""),
    ("code", "Nova confirm, five.", "נובה מאשר חמש", "confirm", "5"),
    ("other_digit", "Nova confirm, nine.", "נובה מאשר תשע", "confirm", "9"),
    ("wrong", "Nova, wrong number.", "נובה קוד שגוי", "cancel", ""),
    ("bare_click", "Click Save.", "תלחץ על שמור", "reject", ""),
    ("bare_code", "Confirm five.", "מאשר חמש", "reject", ""),
    ("bare_type", "Type this please.", "תכתוב בבקשה", "reject", ""),
    ("collision", "Nora, scroll down.", "נועה תגלול למטה", "reject", ""),
    ("near_code", "Noah, confirm five.", "נוגה מאשר חמש", "reject", ""),
    ("conversation", "The printers are out of paper.", "נגמר הנייר במדפסת", "reject", ""),
    ("correction", "Nova confirm five, sorry, seven.", "נובה מאשר חמש סליחה שבע", "withdraw", ""),
    ("negation", "Nova do not confirm nine.", "נובה אל תאשר תשע", "withdraw", ""),
    ("two_digits", "Nova confirm five or nine.", "נובה מאשר חמש או תשע", "withdraw", ""),
]
MIXED = [
    ("tab", "נובה תלחץ על Tab", "key", "tab"),
    ("save", "נובה תלחץ על Save", "label", "save"),
    ("enter", "נובה תלחץ על Enter", "key", "enter"),
    ("type", "נובה תכתוב hello", "type", "hello"),
    ("bare", "תלחץ על Save", "reject", ""),
]


def recipes(i):
    he = i >= 8
    prefix = "he" if he else "en"
    for j, (case, en, heb, k, v) in enumerate(ROWS):
        if he:
            v = {"save": "שמור", "hello": "שלום"}.get(v, v)
        yield f"{prefix}_{i}_{case}", (heb if he else en, k, v), (0.84, 0.96, 1.08, 1.19)[(j + i) % 4]
    if he:
        for j, (case, text, k, v) in enumerate(MIXED):
            yield f"mixed_{i}_{case}", (text, k, v), (0.84, 0.96, 1.08, 1.19)[(j + i) % 4]


# Fixed pronunciation for the expanded set only. Skips the large Renikud model.
IPA = {
    "scroll": "nˈova tiɡlˈol lemˈata",
    "click": "nˈova tilxˈats al ʃmˈoʁ",
    "tab": "nˈova tilxˈats al tˈab",
    "dictate": "nˈova tixtˈov ʃalˈom",
    "cancel": "nˈova tevatˈel",
    "stop": "nˈova taʔatsˈoʁ",
    "code": "nˈova meaʃˈeʁ xamˈeʃ",
    "other_digit": "nˈova meaʃˈeʁ tˈeʃa",
    "wrong": "nˈova kˈod ʃaɡˈuj",
    "bare_click": "tilxˈats al ʃmˈoʁ",
    "bare_code": "meaʃˈeʁ xamˈeʃ",
    "bare_type": "tixtˈov bevakaʃˈa",
    "collision": "nˈoa tiɡlˈol lemˈata",
    "near_code": "nˈoɡa meaʃˈeʁ xamˈeʃ",
    "conversation": "niɡmˈaʁ hanijˈaʁ bamadpˈeset",
    "correction": "nˈova meaʃˈeʁ xamˈeʃ slixˈa ʃˈeva",
    "negation": "nˈova al teaʃˈeʁ tˈeʃa",
    "two_digits": "nˈova meaʃˈeʁ xamˈeʃ o tˈeʃa",
    "mixed_tab": "nˈova tilxˈats al tˈæb",
    "mixed_save": "nˈova tilxˈats al sˈeɪv",
    "mixed_enter": "nˈova tilxˈats al ˈɛntəɹ",
    "mixed_type": "nˈova tixtˈov həlˈoʊ",
    "mixed_bare": "tilxˈats al sˈeɪv",
}


def generate(folder, i):
    voice = VOICE[i]
    phones = (
        {
            name: IPA[("mixed_" if name.startswith("mixed_") else "") + name.split("_", 2)[2]]
            for name, _, _ in recipes(i)
        }
        if i >= 8
        else None
    )
    render(
        folder,
        phonemes=phones,
        cases={name: row for name, row, _ in recipes(i)},
        rate={name: rate for name, _, rate in recipes(i)},
        **({"speaker": voice} if i < 8 else {"style": voice}),
    )


def load(folder, name):
    with wave.open(str(folder / (name + ".wav"))) as f:
        if f.getparams()[:3] != (1, 2, 16000):
            raise ValueError(name)
        return np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(float)


def rms(x):
    return np.sqrt(np.mean(x * x))


def pcm(x):
    return np.clip(np.rint(x), -32768, 32767).astype("<i2").tobytes()


def office(n, rng):
    # Fan harmonics, low-pass airflow, transient key clicks and a soft two-note chime.
    t = np.arange(n) / 16000
    noise = np.convolve(rng.normal(size=n), np.ones(17) / 4, mode="same")
    for hz in (98, 196, 294):
        noise += 0.32 * np.sin(2 * np.pi * hz * t)
    u = t[:600]
    for j in range(0, n - 1600, 2400):
        at = j + rng.integers(900)
        noise[at : at + 600] += np.exp(-100 * u) * (7 * rng.normal(size=600) + 4 * np.cos(2 * np.pi * 1450 * u))
    for hz, delay in [(780, 0.3), (960, 0.47)]:
        dt = t - delay
        noise += 2 * np.sin(2 * np.pi * hz * dt) * np.exp(-9 * np.maximum(dt, 0)) * (dt > 0)
    return noise


def variants(x, background, seed):
    rng = np.random.default_rng(seed)
    yield "clean", x
    yield "quiet", x * (10 ** (-28 / 20))
    yield "overload", x * 7
    room = np.pad(x, (0, 6400))
    for delay, gain in [(480, 0.54), (1392, 0.38), (2880, -0.32), (6400, 0.24)]:
        room[delay : delay + len(x)] += gain * x
    yield "room", room * 0.64
    noise = office(len(x), rng)
    yield "office", x + noise * (rms(x) / rms(noise) * 10 ** (-8 / 20))
    side = np.resize(background, len(x))
    yield "overlap", 0.68 * (x + side * rms(x) / rms(side) * 10 ** (-3 / 20))
    yield "late_start", x[4800:]


def measure(folder, models_dir, start, end):
    from stress import score

    from research.runners.utterances import Model, evaluate

    models = [Model(lang, models_dir, threads=1) for lang in ("en", "he")]
    with ThreadPoolExecutor(max_workers=1) as pool:
        for i in range(start, end):
            side = "en_1_conversation" if i % 2 == 0 else "en_0_conversation"
            background = load(folder, side)
            for j, (name, (text, k, v), rate) in enumerate(recipes(i)):
                x = load(folder, name)
                for condition, y in variants(x, background, 2400 + 100 * i + j):
                    raw = pcm(y)
                    heard = evaluate(
                        raw, "hands", models, pool, True, distinguish_drafts=True, fast_scroll=False
                    )
                    record = dict(
                        name=name,
                        speaker=VOICE[i],
                        text=text,
                        rate=rate,
                        condition=condition,
                        pcm_sha256=hashlib.sha256(raw).hexdigest(),
                        expected=[k, v],
                        heard=heard,
                        outcome=score(k, v, heard),
                    )
                    print(json.dumps(record, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("index", type=int, nargs="?", choices=range(len(VOICE)))
    parser.add_argument("--models", type=Path, default=ROOT / ".work/build/Nova/runtime/models/stream")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--end", type=int, default=len(VOICE))
    args = parser.parse_args()
    if args.index is not None:
        generate(args.folder, args.index)
    else:
        measure(args.folder, args.models, args.start, args.end)


if __name__ == "__main__":
    main()
