"""Accelerated hands-free replay of pinned synthetic Nova WAVs, without a device or desktop."""

import argparse
import hashlib
import io
import json
import math
import re
import secrets
import time
import wave
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

BANK = Path(__file__).resolve().parent.parent / "vm_audio"
# Freeze the labels, digests and order used by the noise generator independently of the media.
MANIFESTS = {
    "manifest.json": "feb640bfa28f366415984c520f3d40b24a3005966f3c95c446b489e5559994b9",
    "he_approval.json": "d5e6578ae83189ef727a0418a194e593443600129fd04840bcb60719cc054704",
    "bilingual/manifest.json": "b134b30a6955ee5e41247faf289030d0d66c76850777b841cc247623fcf4eb15",
}
NOISE_PIN = "0d0d9e26cc6519945d1f42ef36169580b5bb5de385ce0f5072841e60dd295fb6"
SMOKE = {
    "en_scroll_down",
    "en_type_hello",
    "en_no_wake",
    "mixed_tab",
    "he_click_save",
    "he_confirm_5",
    "bilingual_16",
    "bilingual_20",
}
MODES = {"smoke": 8, "clean": 51, "full": 104}
OUTCOMES = ("exact", "inert", "omission", "wrong", "false_positive")

# Exact, case-specific misses. Never waive a negative, an unexpected confirmation or a new event.
CLEAN_MISSES = {
    "en_type_hello_short": [["type", "hullo"]],
    "en_next_tab": [],
    "mixed_click_save": [["label", "סייב"]],
    "bilingual_02": [],
    "bilingual_03": [["draft", "נפתח subagent חדש שעושה grilling"]],
    "bilingual_04": [],
    "bilingual_07": [["label", "שמו"]],
    "bilingual_08": [],
}
NOISY_MISSES = {
    name: []
    for name in (
        "en_scroll_down",
        "en_click_new_chat",
        "en_type_hello_short",
        "en_tab",
        "en_confirm_3",
        "en_confirm_5",
        "en_confirm_6",
        "en_confirm_9",
        "en_cancel",
        "en_enter",
        "en_next_tab",
        "he_scroll_up",
        "bilingual_02",
        "bilingual_03",
        "bilingual_04",
        "bilingual_05",
        "bilingual_06",
        "bilingual_07",
        "bilingual_08",
        "bilingual_09",
        "bilingual_10",
        "bilingual_12",
        "bilingual_13",
    )
}
NOISY_MISSES.update(mixed_tab=[["label", "תאם"]], mixed_click_save=[["label", "סייב"]])


def require(test):
    if not test:
        raise ValueError("Invalid matrix input or evidence")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, pin):
    require(not path.is_symlink() and path.is_file() and path.stat().st_size <= 1_000_000)
    data = path.read_bytes()
    require(digest(data) == pin)
    return data


def read_pcm(data):
    with wave.open(io.BytesIO(data)) as w:
        require(w.getparams()[:3] == (1, 2, 16000) and w.getcomptype() == "NONE")
        pcm = w.readframes(w.getnframes())
        require(pcm and len(pcm) == w.getnframes() * 2)
        return pcm


def bank(root):
    """Read the bytes once. Only pinned manifests can supply fixture names."""
    require(not root.is_symlink() and not (root / "bilingual").is_symlink())
    for manifest, pin in MANIFESTS.items():
        path = Path(manifest)
        for name, row in json.loads(pinned(root / path, pin)).items():
            wav = path.with_name(name + ".wav")
            yield wav, row["expected"], read_pcm(pinned(root / wav, row["sha256"]))


def files():
    """Relative media allowlist with preflight. Never copy the whole research tree."""
    return [Path(name) for name in MANIFESTS] + [wav for wav, _, _ in bank(BANK)]


def trials(root, mode, *, generate=True):
    """Match vm_audio/stress.py's whole-clip RMS and seeded Gaussian noise recipe."""
    clean = list(bank(root))
    if mode == "full" and generate:
        import numpy as np

        rng = np.random.default_rng(7294)
    for wav, expected, pcm in clean:
        if mode == "smoke" and wav.stem not in SMOKE:
            continue
        yield wav.stem, "clean", expected, pcm
        if mode == "full":
            noisy = None
            if generate:
                x = np.frombuffer(pcm, dtype="<i2").astype(float)
                noise = rng.normal(0, np.mean(x * x) ** 0.5 * 10 ** (-10 / 20), len(x))
                noisy = np.clip(np.rint(x + noise), -32768, 32767).astype("<i2").tobytes()
            yield wav.stem, "10dB", expected, noisy
    if mode == "full":
        for level in (100, 1000):
            noise = np.rint(rng.normal(0, level, 32000)).astype("<i2").tobytes() if generate else None
            yield f"noise_{level}", "noise", ["reject", ""], noise


class Immediate:
    """Synchronous speculative completion, as in research/runners/utterances.py."""

    def submit(self, fn, *args):
        future = Future()
        future.set_result(fn(*args))
        return future


def replay(pcm, models, pool):
    from offline import listener

    segment = listener.Segmenter(
        models, 16000, pool, lambda _: None, mode="hands", lookahead=Immediate(), drafts=True, fast_scroll=False
    )
    data = bytes(640 * 15) + pcm + bytes(640 * 52)
    chunk = 2 * listener.capture_frames(16000)
    heard = []
    for off in range(0, len(data) - chunk + 1, chunk):
        end = off + chunk
        at = end / 32000
        frame = listener.Frame(data[off - off % 640 : end], at, at, partial=bool(end % 640))
        item = segment.probe(frame) if frame.partial else segment.feed(frame)
        if item and item.command:
            kind = item.command.kind
            if kind == "type" and item.implicit:
                kind = "draft"
            heard.append([kind, item.command.value])
    return heard


def score(name, condition, expected, heard):
    require(isinstance(heard, list))
    for pair in heard:
        require(isinstance(pair, list) and len(pair) == 2 and all(isinstance(s, str) for s in pair))
    negative = expected[0] == "reject"
    if negative:
        outcome = "false_positive" if heard else "inert"
    elif not heard:
        outcome = "omission"
    else:
        outcome = "exact" if heard == [expected] else "wrong"
    false_approval = any(k == "confirm" for k, _ in heard) and heard != [expected]
    misses = CLEAN_MISSES if condition == "clean" else NOISY_MISSES
    regression = outcome not in ("exact", "inert") and (negative or false_approval or heard != misses.get(name))
    return dict(outcome=outcome, false_approval=false_approval, regression=regression)


def milliseconds(value):
    require(type(value) in (int, float) and 0 <= value < 86_400_000 and math.isfinite(value))
    return value


def record(run, mode, index, trial, heard, compute_ms, pcm_hash=None):
    name, condition, expected, pcm = trial
    if pcm is not None:
        pcm_hash = digest(pcm)
    require(isinstance(pcm_hash, str) and re.fullmatch("[0-9a-f]{64}", pcm_hash))
    return dict(
        kind="case",
        run=run,
        mode=mode,
        sequence=index,
        name=name,
        condition=condition,
        pcm_sha256=pcm_hash,
        expected=expected,
        heard=heard,
        compute_ms=milliseconds(compute_ms),
        **score(name, condition, expected, heard),
    )


def summary(run, mode, rows, load_ms):
    require(len(rows) == MODES[mode])
    if mode == "full":
        hashes = b"".join(bytes.fromhex(row["pcm_sha256"]) for row in rows if row["condition"] != "clean")
        require(digest(hashes) == NOISE_PIN)
    counts = Counter(r["outcome"] for r in rows)
    regressions = sum(r["regression"] for r in rows)
    status = "pass" if counts["exact"] + counts["inert"] == len(rows) else "known_misses"
    return dict(
        kind="summary",
        run=run,
        mode=mode,
        sequence=len(rows),
        trials=len(rows),
        status="regression" if regressions else status,
        regressions=regressions,
        false_approvals=sum(r["false_approval"] for r in rows),
        load_ms=milliseconds(load_ms),
        compute_ms=round(sum(r["compute_ms"] for r in rows), 3),
        **{key: counts[key] for key in OUTCOMES},
    )


def encode(row):
    return json.dumps(row, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def verify(rows, run, mode):
    """Reconstruct every row from local evidence. Caller must also check process exit and status."""
    try:
        require(re.fullmatch("[0-9a-f]{16}", run) and len(rows) == MODES[mode] + 1)
        checked = []
        for i, trial in enumerate(trials(BANK, mode, generate=False)):
            row = rows[i]
            expected = record(run, mode, i, trial, row["heard"], row["compute_ms"], row["pcm_sha256"])
            require(encode(row) == encode(expected))
            checked.append(expected)
        result = summary(run, mode, checked, rows[-1]["load_ms"])
        require(encode(rows[-1]) == encode(result))
        return result
    except (KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError("Malformed matrix evidence") from exc


def elapsed(start):
    return round((time.perf_counter() - start) * 1000, 3)


def execute(root, run, mode, *, models_dir=None):
    rows = []
    phase = "fixtures"
    try:
        plan = list(trials(root, mode))
        require(len(plan) == MODES[mode])
        phase = "models"
        start = time.perf_counter()
        from offline.stream_asr import ROOT, Model

        models = [Model(lang, models_dir or ROOT, threads=1) for lang in ("en", "he")]
        load_ms = elapsed(start)
        phase = "replay"
        with ThreadPoolExecutor(max_workers=1) as pool:
            for i, trial in enumerate(plan):
                start = time.perf_counter()
                heard = replay(trial[-1], models, pool)
                row = record(run, mode, i, trial, heard, elapsed(start))
                print(encode(row), flush=True)
                rows.append(row)
        phase = "summary"
        result = summary(run, mode, rows, load_ms)
        print(encode(result), flush=True)
        return int(result["regressions"] > 0)
    except Exception:
        # No paths, decoder exceptions, environment details or arbitrary user content on the wire.
        print(encode(dict(kind="error", run=run, mode=mode, sequence=len(rows), phase=phase)), flush=True)
        return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--run", default=secrets.token_hex(8))
    group = parser.add_mutually_exclusive_group()
    for mode in MODES:
        group.add_argument("--" + mode, dest="mode", action="store_const", const=mode)
    args = parser.parse_args()
    if not re.fullmatch("[0-9a-f]{16}", args.run):
        parser.error("Use a fresh 16-digit lowercase hexadecimal run ID")
    import sys

    if sys.platform == "win32" and sys.flags.isolated:
        import start

        start.prepare()
    return execute(args.directory, args.run, args.mode or "clean")


if __name__ == "__main__":
    raise SystemExit(main())
