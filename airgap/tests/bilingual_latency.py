"""Timed replay through both voice recognizers and the Windows paint fixture.

Supply one or more local, non-sensitive WAVs per language saying the complete
phrase “Nova, scroll down” / “נובה, גלול למטה”. Rotate recordings and vary
callback alignment. Repeated trials do not represent independent speakers.
Check labels against the accepted command script. Both recognizers run on
every trial. This cross-check cannot identify the speaker or prove language.
No microphone, server requests or system-wide input. Only the sample scrolls.
The clock starts at the final 1 ms PCM bin above −45 dBFS of the clean recording after resampling.
This energy proxy includes noise and may miss quiet speech. The paint endpoint
excludes physical display refresh, transport and model warm-up.
Exit 0 requires every trial under 500 ms. Exit 3 indicates a speed miss.
Exit 1 indicates a failed or incomplete measurement. Exit 2 is a usage error.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

if __name__ == "__main__":
    import start

    start.prepare()

from freefall.audio.sources import read_wav, resample

from offline import listener
from offline.action_test import live, verified_prediction
from offline.listener import BLOCK_MS, replay_reference
from offline.policy import COUNTS
from offline.settings import local_drive
from offline.timings import GOAL_MS, fits, ms
from offline.voice_commands import WAKE, Command

RATE = 16000
BLOCK = RATE * BLOCK_MS // 1000 * 2


def prepare(path):
    file = local_drive(path.absolute())
    if file.suffix.lower() != ".wav" or file.stat().st_size > 4_000_000:
        raise ValueError("Use a short local WAV, at most 4 MB.")
    pcm, rate = read_wav(file)
    if not (8000 <= rate <= 192000 and 0.2 <= len(pcm) / (2 * rate) <= 6):
        raise ValueError("Use an 8–192 kHz, 0.2–6 second recording.")
    return resample(pcm, rate, RATE)


@dataclass(frozen=True)
class Trial:
    language: str
    recording: int
    lead_ms: int
    reference: float
    chunks: list


def add_fan(data, lead, pcm, snr, seed):
    """Scale a stationary fan against active clean 1 ms bins. Avoid clipping."""
    import numpy as np

    clean = np.frombuffer(data, "<i2").astype(float)
    bins = np.frombuffer(pcm, "<i2").astype(float)
    bins = bins[: len(bins) // 16 * 16].reshape(-1, 16)
    active = np.mean(bins**2, axis=1) > 32768**2 * 10 ** (-45 / 10)
    if not active.any():
        raise ValueError("No active speech for calibration.")
    t = np.arange(len(clean)) / RATE
    air = np.convolve(np.random.default_rng(seed).standard_normal(len(clean)), np.ones(12) / 4, "same")
    fan = air + np.sin(2 * np.pi * 120 * t) + 0.4 * np.sin(2 * np.pi * 240 * t)
    aligned = fan[lead // 2 : lead // 2 + bins.size].reshape(-1, 16)
    gain = np.sqrt(np.mean(bins[active] ** 2) / np.mean(aligned[active] ** 2)) * 10 ** (-snr / 20)
    mixed = clean + gain * fan
    mixed *= min(1.0, 32767 / np.abs(mixed).max())
    return np.rint(mixed).astype("<i2").tobytes()


def schedule(english, hebrew, each, snr=None):
    """One pass over all supplied recordings before repeating any in a language."""
    banks = {"en": english, "he": hebrew}
    if any(not bank or len(bank) > each for bank in banks.values()):
        raise ValueError("Supply at least one WAV per language and enough trials to cover all recordings.")
    clips = {}
    for lang, bank in banks.items():
        clips[lang] = [prepare(path) for path in bank]
    audio = clips["en"] + clips["he"]
    if len(set(audio)) != len(audio):
        raise ValueError("Duplicate decoded audio. Supply distinct recordings or use --each to repeat.")
    ends = {pcm: replay_reference(pcm, RATE) for pcm in audio}
    for i in range(each):
        for lang, files in clips.items():
            index = i % len(files)
            pcm = files[index]
            # Sweep the endpoint across all 20 callback phases, even with
            # different WAV lengths. Do not tune offsets to recognition.
            # A fixed stride across interleaved files would starve every
            # second recording of half the callback phases. Allocate each
            # file a consecutive section of a single permuted sequence.
            full, extra = divmod(each, len(files))
            ordinal = full * index + min(index, extra) + i // len(files)
            phase = ordinal * 7 % BLOCK_MS
            lead_ms = (phase - round(ends[pcm] * 1000)) % BLOCK_MS
            lead = 15 * BLOCK + lead_ms * RATE // 1000 * 2
            data = bytes(lead) + pcm + bytes(38 * BLOCK)
            if snr is not None:
                data = add_fan(data, lead, pcm, snr, 1901 + i)
            chunks = [data[j : j + BLOCK] for j in range(0, len(data) - BLOCK + 1, BLOCK)]
            yield Trial(lang, index + 1, lead_ms, lead / (RATE * 2) + ends[pcm], chunks)


class Source:
    """Clock each 20 ms buffer independently of recognition and UI work."""

    def __init__(self, samples, delay):
        self.samples = samples
        self.delay = delay
        self.ends = []
        self.closed = threading.Event()

    def query_devices(self, **_):
        return dict(default_samplerate=RATE, max_input_channels=1)

    def RawInputStream(self, *, callback, **options):
        chunk = 2 * options["blocksize"]
        if chunk not in (BLOCK, BLOCK // 2, BLOCK // 4) or options["samplerate"] != RATE:
            raise ValueError("Unexpected audio format")
        source = self

        class Stream:
            def __enter__(self):
                self.active = True
                self.thread = threading.Thread(target=self.play, daemon=True)
                self.thread.start()
                return self

            def play(self):
                t = time.perf_counter()
                try:
                    for trial in source.samples:
                        source.ends.append((trial, t + trial.reference))
                        for i, data in enumerate(trial.chunks):
                            for offset in range(0, BLOCK, chunk):
                                adc = t + (i * BLOCK + offset) / (2 * RATE)
                                arrival = adc + chunk / (2 * RATE) + source.delay
                                if source.closed.wait(max(0, arrival - time.perf_counter())):
                                    return
                                clock = SimpleNamespace(inputBufferAdcTime=adc, currentTime=time.perf_counter())
                                callback(data[offset : offset + chunk], chunk // 2, clock, False)
                        t += len(trial.chunks) / 50
                finally:
                    self.active = False

            def __exit__(self, *_):
                source.closed.set()
                self.thread.join(1)

        return Stream()


def script(text):
    """Use only the recognized command body. Never log a transcript."""
    wake = WAKE.match(text.strip())
    if not wake:
        return "unresolved"
    letters = [c for c in text.strip()[wake.end() :] if c.isalpha()]
    if letters and all("א" <= c <= "ת" for c in letters):
        return "he"
    if letters and all(c.isascii() for c in letters):
        return "en"
    return "unresolved"


def trial_row(number, trial):
    return dict(
        trial=number,
        language=trial.language,
        observed="unresolved",
        outcome="missing",
        recording=trial.recording,
        pad_ms=trial.lead_ms,
        phase_ms=round(trial.reference * 1000, 6) % BLOCK_MS,
    )


class Measurements:
    def __init__(self, source):
        self.source = source
        self.rows = [trial_row(n, t) for n, t in enumerate(source.samples, 1)]
        self.observed = {}
        self.events = {}
        self.unmatched = 0

    def observe(self, listen):
        def capture(control, language, notify, *args, **kwargs):
            def seen(kind, value):
                if kind == "heard" and value.command == Command("scroll", "down"):
                    self.observed[value.meter.number] = script(value.text)
                return notify(kind, value)

            return listen(control, language, seen, *args, **kwargs)

        return capture

    def record(self, r):
        if r.active in ("dispatch", "paint"):
            self.events.setdefault((r.number, r.active), r.at)
        if r.active or (r.profile == "warm_e5" and r.outcome == "response"):
            return
        # A missed command must never shift all later results by one trial.
        matches = [(i, end) for i, (_, end) in enumerate(self.source.ends) if abs(r.start - end) <= 0.061]
        if len(matches) != 1:
            self.unmatched += 1
            return
        i, end = matches[0]
        row = self.rows[i]
        if row["outcome"] != "missing":
            row["outcome"] = "duplicate"
            return
        observed = self.observed.get(r.number, "unresolved")
        row.update(observed=observed, outcome=r.outcome)
        if r.outcome != "painted":
            return
        dispatch = self.events.get((r.number, "dispatch"), -1)
        posted = self.events.get((r.number, "paint"), -1)
        if not r.scorable or not (end <= dispatch <= posted <= r.at):
            row["outcome"] = "invalid-clock"
        elif r.profile != "mic_e5_scroll" or not verified_prediction(r):
            row["outcome"] = "missing-inference"
        elif observed == "unresolved":
            row["outcome"] = "unresolved"
        elif observed != row["language"]:
            row["outcome"] = "wrong-language"
        else:
            row.update(
                dispatch_start_ms=ms(dispatch - end),
                posted_ms=ms(posted - end),
                paint_ms=ms(r.at - end),
                meter_ms=r.full,
                meter_start_offset_ms=round((r.start - end) * 1000, 6),
                stage_ms={k: round(v, 3) for k, v in r.stages},
                e5_ms=dict(r.extra)["inference_total"],
                overlapped_ms=dict(r.extra)["inference_overlap"],
            )


def summarize(rows, name, delay, snr, *, interrupted=False, unmatched=0):
    group = [row for row in rows if name in ("all", row["language"])]
    valid = [row for row in group if row["outcome"] == "painted"]
    values = sorted(row["paint_ms"] for row in valid)
    count = len(group)
    recordings = {(r["language"], r["recording"]) for r in group}
    complete = len(valid) == count and not interrupted and not unmatched
    summary = dict(
        group=name,
        count=count,
        scored=len(valid),
        missed=count - len(valid),
        unmatched_in_run=unmatched,
        complete=complete,
        recordings=len(recordings),
        phases=len({r["phase_ms"] for r in group}),
        phases_per_recording={
            f"{lang}-{index}": len(
                {r["phase_ms"] for r in group if (r["language"], r["recording"]) == (lang, index)}
            )
            for lang, index in sorted(recordings)
        },
        language_source="accepted command script after wake, checked against supplied label",
        reference="last clean 1 ms bin above -45 dBFS, 16 kHz mono",
        path="paced PCM, both recognizers, warm E5, local Windows sample GDI paint",
        excludes="physical microphone, display refresh, transport, model warm-up",
        driver_ms=delay,
        fan_snr_db=snr,
        goal_ms=GOAL_MS,
        under_500=sum(fits(x, GOAL_MS, total=True) for x in values),
        p95=None,
        p95_status="incomplete" if not complete else "need 20 trials",
    )
    if complete:
        summary.update(
            dispatch_start_median_ms=statistics.median(r["dispatch_start_ms"] for r in valid),
            posted_median_ms=statistics.median(r["posted_ms"] for r in valid),
            median=round(statistics.median(values), 3),
            minimum=round(min(values), 3),
            maximum=round(max(values), 3),
        )
        if count >= 20:
            summary.update(p95=values[math.ceil(0.95 * count) - 1], p95_status="nearest rank")
    return summary


def exit_status(summary):
    if not summary["complete"]:
        return 1
    return 0 if summary["under_500"] == summary["count"] else 3


def main():
    COUNTS.install()
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("--english", "--hebrew"):
        parser.add_argument(name, required=True, type=Path, nargs="+", action="extend")
    parser.add_argument("--each", type=int, default=20, choices=range(1, 61), metavar="1..60")
    parser.add_argument("--buffer-ms", type=int, default=8, choices=range(0, 201), metavar="0..200")
    parser.add_argument(
        "--snr-db", type=int, choices=(10, 20, 30), help="Add a seeded synthetic fan to the whole trial"
    )
    args = parser.parse_args()
    samples = list(schedule(args.english, args.hebrew, args.each, args.snr_db))
    device = Source(samples, args.buffer_ms / 1000)
    report = Measurements(device)
    before = COUNTS.lookups, COUNTS.external_attempts
    interrupted = False
    try:
        with patch.object(listener, "listen", report.observe(listener.listen)):
            live(
                threading.Event(), report.record, lambda _: None, "", "nova", device=device, count=len(samples)
            )
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Trial interrupted ({type(exc).__name__}).", file=sys.stderr)
        interrupted = True
    if before != (COUNTS.lookups, COUNTS.external_attempts):
        print("Unexpected network activity.", file=sys.stderr)
        interrupted = True
    for row in report.rows:
        print(json.dumps(row), flush=True)
    for name in ("en", "he", "all"):
        summary = summarize(
            report.rows, name, args.buffer_ms, args.snr_db, interrupted=interrupted, unmatched=report.unmatched
        )
        print(json.dumps(summary), flush=True)
    return exit_status(summary)


if __name__ == "__main__":
    raise SystemExit(main())
