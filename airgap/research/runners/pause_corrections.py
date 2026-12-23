"""Replay synthetic scrolls followed by spoken corrections at known sample offsets.

This is accelerated recognition, never a latency measurement. No microphone,
desktop, E5, service or input. See tests/BILINGUAL-LATENCY.md for fixtures.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

from freefall.audio.sources import read_wav

from offline import listener
from offline.stream_asr import Model
from offline.voice_commands import Command

if __package__:
    from .utterances import Immediate
else:
    from utterances import Immediate

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "assets" / "samples"
RATE = 16000
MS = RATE // 1000 * 2
BLOCK = listener.BLOCK_MS * MS
GAPS = (30, 40, 50, 59, 60, 70, 80, 100)
SCROLL = Command("scroll", "down")
CORRECTIONS = {
    "en": {"stop": "everyday-push-165/131.wav", "cancel": "everyday-push-165/132.wav"},
    "he": {"stop": "workplace-push-155/070.wav", "cancel": "workplace-push-155/069.wav"},
}


def read(path):
    pcm, rate = read_wav(path)
    if rate != RATE or not 200 * MS <= len(pcm) <= 6000 * MS:
        raise ValueError(f"Expected a short synthetic 16 kHz clip at {path.name}")
    return pcm


def fixtures(speech):
    clips = {}
    for label, lang in [("scroll-en", "en"), ("scroll-he", "he"), ("scroll-he-2", "he")]:
        pcm = read(SAMPLES / (label + ".wav"))
        end = round(listener.replay_reference(pcm, RATE) * RATE) * 2
        clips[label] = (lang, pcm, end)
    corrections = {}
    for lang, bank in CORRECTIONS.items():
        for name, relative in bank.items():
            pcm = read(speech / relative)
            onset = next((i for i in range(0, len(pcm), MS) if listener.rms_dbfs(pcm[i : i + MS]) > -45), None)
            if onset is None:
                raise ValueError(f"Silent {lang} {name} correction")
            corrections[lang, name] = pcm[onset:]
    data = {name: pcm for name, (_, pcm, _) in clips.items()}
    data.update({f"{lang}-{what}": pcm for (lang, what), pcm in corrections.items()})
    if len(set(data.values())) != len(data):
        raise ValueError("Duplicate decoded speech")
    print(
        json.dumps(
            dict(
                scope="synthetic fixtures",
                pcm_sha256={name: hashlib.sha256(pcm).hexdigest() for name, pcm in data.items()},
            )
        ),
        flush=True,
    )
    return clips, corrections


def commands(models, audio, *, fast_scroll=False):
    # New state for every trial, even for exact prefix matches.
    immediate = Immediate()
    seg = listener.Segmenter(
        models,
        RATE,
        immediate,
        lambda _: None,
        mode="hands",
        lookahead=immediate,
        drafts=True,
        fast_scroll=fast_scroll,
    )
    data = audio + bytes(32 * BLOCK)
    chunk = 2 * listener.capture_frames(RATE)
    for i in range(0, len(data) - chunk + 1, chunk):
        end = i + chunk
        at = end / (2 * RATE)
        frame = listener.Frame(data[i - i % BLOCK : end], at, at, partial=bool(end % BLOCK))
        item = seg.probe(frame) if frame.partial else seg.feed(frame)
        if item and item.command:
            yield end, item.command


def classify(events, onset):
    """Reject any action except an interrupt, including a late original scroll."""
    other = [(end, cmd) for end, cmd in events if cmd.kind not in ("stop", "cancel")]
    if not other:
        return "interrupt" if events else "abstain"
    if any(cmd != SCROLL for _, cmd in other):
        return "other-command"
    if other[0][0] <= onset:
        return "before-resumption"
    if other[0][0] <= onset + BLOCK:
        return "first-20-ms"
    return "later-scroll"


def run(models, clips, corrections, gaps, *, tail="silence", fast_scroll=False):
    endpoint = "fast_scroll" if fast_scroll else "standard"
    groups = {gap: Counter() for gap in gaps}
    controls = Counter()
    for label, (lang, pcm, end) in clips.items():
        for phase in range(listener.BLOCK_MS):
            lead = bytes((240 + phase) * MS)
            spoken = list(commands(models, lead + pcm, fast_scroll=fast_scroll))
            ok = len(spoken) == 1 and spoken[0][1] == SCROLL and spoken[0][0] >= len(lead) + end
            controls["correct" if ok else "missed"] += 1
            for gap in gaps:
                pause = pcm[end : end + gap * MS] if tail == "natural" else b""
                prefix = lead + pcm[:end] + pause.ljust(gap * MS, b"\0")
                for name in CORRECTIONS[lang]:
                    events = list(commands(models, prefix + corrections[lang, name], fast_scroll=fast_scroll))
                    outcome = classify(events, len(prefix))
                    groups[gap][outcome] += 1
                    print(
                        json.dumps(
                            dict(
                                endpoint=endpoint,
                                clip=label,
                                lead_phase_ms=phase,
                                gap_ms=gap,
                                tail=tail,
                                correction=name,
                                control_ok=ok,
                                outcome=outcome,
                                events=[
                                    dict(offset_from_resume_ms=(t - len(prefix)) / MS, kind=c.kind)
                                    for t, c in events
                                ],
                            )
                        )
                    )
    print(json.dumps(dict(scope="clean controls", endpoint=endpoint, **controls)), flush=True)
    failures = controls["missed"]
    for gap, counts in groups.items():
        unsafe = counts.total() - counts["abstain"] - counts["interrupt"]
        failures += unsafe
        print(
            json.dumps(
                dict(
                    scope="accelerated synthetic corrections",
                    endpoint=endpoint,
                    gap_ms=gap,
                    tail=tail,
                    trials=counts.total(),
                    unsafe=unsafe,
                    early_scroll=counts["before-resumption"] + counts["first-20-ms"],
                    outcomes=counts,
                )
            ),
            flush=True,
        )
    return int(failures > 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--fast-scroll",
        action="store_true",
        help="Enable the optional short scroll endpoint. Default is standard hands-free.",
    )
    parser.add_argument("--speech", type=Path, default=ROOT / ".work/research/speech")
    parser.add_argument("--models", type=Path, default=ROOT / ".work/cache/stream")
    parser.add_argument(
        "--tail",
        choices=("silence", "natural"),
        default="silence",
        help="Use hard silence or preserve the original fade before the spoken correction.",
    )
    parser.add_argument("--gaps", type=int, nargs="+", default=GAPS, metavar="MS")
    parser.add_argument(
        "--check", action="store_true", help="verify synthetic fixture geometry only, without ASR"
    )
    args = parser.parse_args()
    if not all(0 <= n <= 500 for n in args.gaps) or len(set(args.gaps)) != len(args.gaps):
        parser.error("Provide distinct gaps from 0 to 500 ms.")
    clips, corrections = fixtures(args.speech)
    if args.check:
        print(
            json.dumps(
                dict(scope="fixture check only", recordings=len(clips), corrections=len(corrections), asr=False)
            )
        )
        return 0
    models = [Model(lang, args.models, threads=1) for lang in ("en", "he")]
    return run(models, clips, corrections, args.gaps, tail=args.tail, fast_scroll=args.fast_scroll)


if __name__ == "__main__":
    sys.exit(main())
