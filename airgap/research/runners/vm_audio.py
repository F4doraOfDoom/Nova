"""Offline synthetic VM fixtures. See tests/vm_audio/README.md for replay and attribution."""

import argparse
import hashlib
import json
import subprocess
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CASES = {
    "en_scroll_down": ("Nova, scroll down", "scroll", "down"),
    "en_click_save": ("Nova click Save", "label", "save"),
    "en_click_new_chat": ("Nova click New Chat.", "label", "new chat"),
    "en_type_hello": ("Nova, please type hello.", "type", "hello"),
    "en_type_hello_short": ("Nova type hello", "type", "hello"),
    "en_tab": ("Nova, press Tab.", "key", "tab"),
    **{
        f"en_confirm_{n}": (f"Nova confirm, {word}.", "confirm", str(n))
        for n, word in [(3, "three"), (5, "five"), (6, "six"), (7, "seven"), (9, "nine")]
    },
    "en_cancel": ("Nova cancel", "cancel", ""),
    "en_stop": ("Nova stop", "stop", ""),
    "en_no_wake": ("Click Save", "reject", ""),
    "en_reject": ("Nova, absolutely not", "cancel", ""),
    "en_escape": ("Nova press escape", "key", "escape"),
    "en_enter": ("Nova press enter", "key", "enter"),
    "en_next_tab": ("Nova next tab", "key", "next tab"),
    "he_scroll_up": ("נובה תגלול למעלה", "scroll", "up"),
    "he_click_save": ("נובה תלחץ על שמור", "label", "שמור"),
    "he_click_new_chat": ("נובה תלחץ על שיחה חדשה", "label", "שיחה חדשה"),
    "he_type_hello": ("נובה תכתוב שלום", "type", "שלום"),
    "he_cancel": ("נובה תבטל", "cancel", ""),
    "he_stop": ("נובה תעצור", "stop", ""),
    "mixed_tab": ("נובה תלחץ על Tab", "key", "tab"),
    "mixed_click_save": ("נובה תלחץ על Save", "label", "save"),
}

US = {"en_click_new_chat", "en_tab"} | {name for name in CASES if name.startswith("en_confirm_")}


def render(folder, *, cases=CASES, speaker="bm_george", style="daniel", rate=None, phonemes=None):
    import onnxruntime as ort

    ort.disable_telemetry_events()
    ort.set_seed(23871)
    original = ort.InferenceSession.__init__

    def one(self, path_or_bytes, sess_options=None, *args, **kwargs):
        opts = sess_options or ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return original(self, path_or_bytes, opts, *args, **kwargs)

    import blue_onnx as blue

    with (
        patch.object(ort.InferenceSession, "__init__", one),
        patch.object(blue, "default_num_threads", lambda: 1),
    ):
        synthesize(folder, cases, speaker, style, rate, phonemes)


def synthesize(folder, cases, speaker, style, rate, phonemes):
    import blue_onnx as blue
    import numpy as np
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    cpu = ["CPUExecutionProvider"]
    if any(name.startswith("en_") for name in cases):
        english = Kokoro.from_session(
            ort.InferenceSession("kokoro-v1.0.onnx", providers=cpu), "voices-v1.0.bin"
        )
    if any(not name.startswith("en_") for name in cases):
        hebrew = blue.BlueTTS(onnx_dir="bundle/onnx", style_json=f"bundle/voices/{style}.json", providers=cpu)
    folder.mkdir(exist_ok=True, parents=True)
    for name, (text, _, _) in cases.items():
        speed = rate[name] if isinstance(rate, dict) else rate
        if speed is None:
            speed = 1.04 if name in US else 1.05 if name == "mixed_tab" else 1.0
        if name.startswith("en_"):
            x, sr = english.create(
                text,
                voice=speaker,
                speed=speed,
                lang="en-us" if name in US or speaker.startswith("a") else "en-gb",
            )
        else:
            mixed = name.startswith("mixed_")
            if phonemes is not None:
                text = phonemes[name]
            elif mixed:
                front = hebrew.tts.g2p
                left, right = text.rsplit(" ", 1)
                text = front.site_phonemes(left, "he").strip(". ") + " " + front._espeak(right, "en")
            x, sr = hebrew.synthesize(
                text, lang="he", seed=23871, speed=speed, text_is_phonemes=mixed or phonemes is not None
            )
        x = np.asarray(x, dtype="<f4").reshape(-1)
        if not np.isfinite(x).all() or np.abs(x).max() < 0.01:
            raise ValueError(name)
        x *= min(0.86 / np.abs(x).max(), 0.1 / np.mean(x * x) ** 0.5)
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
        with wave.open(str(folder / (name + ".wav")), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(raw)
        print(name, flush=True)


def replay(folder, models_dir):
    from research.runners.utterances import Model, evaluate

    models = [Model(lang, models_dir, threads=2) for lang in ("en", "he")]
    results = {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        for name, (text, kind, value) in CASES.items():
            path = folder / (name + ".wav")
            with wave.open(str(path)) as wav:
                if wav.getparams()[:3] != (1, 2, 16000):
                    raise ValueError(path)
                pcm = wav.readframes(wav.getnframes())
            heard = evaluate(pcm, "hands", models, pool, True, distinguish_drafts=True, fast_scroll=False)
            expected = [kind, value]
            matches = heard == ([] if kind == "reject" else [expected])
            results[name] = dict(
                text=text,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                expected=expected,
                heard=heard,
                matches=matches,
            )
            print(name, heard, matches, flush=True)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("render", "measure", "check"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--models", type=Path, default=ROOT / ".work/build/Nova/runtime/models/stream")
    args = parser.parse_args()
    if args.action == "render":
        render(args.folder)
        return
    manifest = args.folder / "manifest.json"
    results = replay(args.folder, args.models)
    if args.action == "measure":
        manifest.write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif json.loads(manifest.read_text(encoding="utf-8")) != results:
        raise SystemExit("Wave hashes, recipe or recognition results differ from manifest.")


if __name__ == "__main__":
    main()
