"""Recorder control safety checks with no live device, network or settings.
Optional --audio-dir accepts generated mono PCM16, 16 kHz {en,he}-{start,stop}.wav.
Fixtures: Samantha "Nova record this meeting", "Nova stop recording".
Samantha can pronounce “start recording” as “starred recording” to the model.
Carmit "נובה תתחיל להקליט", "נובה תעצור את ההקלטה". No fixture is bundled.
"""

# ruff: noqa: E402
import argparse
import json
import sys
import tempfile
import threading
import wave
from collections import Counter
from contextlib import contextmanager
from itertools import product
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()
from offline import meeting_audio as audio
from offline import recorder_control as rc
from offline.features import recorder_command
from offline.policy import COUNTS
from offline.settings import local_drive
from offline.voice_commands import Command, parse

stats = Counter(checks=0, failures=0)
Event = threading.Event
QUIET = bytes(audio.BYTES)
VOICE = b"\x00\x10" * audio.BLOCK


def require(x):
    if not x:
        raise AssertionError


@contextmanager
def case(group):
    stats["checks"] += 1
    stats[group] += 1
    try:
        yield
    except Exception as exc:
        stats["failures"] += 1
        if stats["failures"] <= 20:
            tb = exc.__traceback__
            lines = []
            while tb:
                if tb.tb_frame.f_code.co_filename == __file__:
                    lines.append(tb.tb_lineno)
                tb = tb.tb_next
            print("FAIL", group, stats[group], type(exc).__name__, lines, flush=True)


def fixture(directory, lang, action):
    path = local_drive(directory / f"{lang}-{action}.wav")
    require(path.is_file() and not path.is_symlink() and path.stat().st_size < 200000)
    with wave.open(str(path), "rb") as f:
        require(f.getparams()[:3] == (1, 2, 16000))
        data = f.readframes(f.getnframes())
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    decoded = []
    events = []
    done = Event()

    def decode(pcm):
        decoded.extend(rc.hear(pcm))
        done.set()
        return decoded

    detector = rc.RecorderControl(ctrl, Event(), lambda k, v: events.append(k), decode)
    try:
        padded = QUIET * 2 + data + QUIET * 5
        for i in range(0, len(padded) - len(QUIET) + 1, len(QUIET)):
            detector.feed(0, padded[i : i + len(QUIET)])
        require(done.wait(30))
        detector.work.put(None, timeout=1)
        detector.worker.join(1)
        require(not detector.worker.is_alive() and len(decoded) == 2)
        if action == "start":
            require(not events and parse(decoded[int(lang == "en")], hands_free=True) == Command("record"))
        else:
            require(
                events == ["spoken_stop"]
                and recorder_command([decoded[int(lang == "en")]], "nova") == "spoken_stop"
            )
    finally:
        detector.close()


def grammar():
    names = {"nova": ("Nova", "נובה"), "computer": ("Computer", "מחשב")}
    phrases = {
        "spoken_stop": (
            "stop recording",
            "stop the meeting recording",
            "stop recording the meeting",
            "תפסיק להקליט את הפגישה",
            "תפסיקי להקליט את הפגישה",
            "הפסק את ההקלטה",
            "הפסיקי את ההקלטה",
            "תסיימי את ההקלטה",
            "עצרי את ההקלטה",
            "finish recording",
            "עצור את ההקלטה",
            "תפסיק להקליט",
            "תעצור את ההקלטה",
        ),
        "spoken_pause": (
            "pause recording",
            "pause the recording",
            "pause recording the meeting",
            "pause the meeting recording",
            "תשהי את הקלטת הפגישה",
            "השהי את ההקלטה",
            "השהה הקלטה",
            "תשהה את ההקלטה",
        ),
    }
    for word, wakes in names.items():
        wrong = "computer" if word == "nova" else "nova"
        for intent, samples in phrases.items():
            for wake, sample, lead in product(wakes, samples, ("", "HEY, ", "היי ", "hey ")):
                phrase = f"{lead}{wake}, {sample}!"
                with case("positive"):
                    require(recorder_command([phrase], word) == intent)
                    require(recorder_command(["", phrase.upper(), phrase], word) == intent)
                    require(recorder_command([phrase], wrong) is None)
                    require(recorder_command([sample], word) is None)
                for mutation in (
                    "say {}",
                    "do not {}",
                    "{} now",
                    "{} and send",
                    '"{}"',
                    "{} אל תבצע",
                    "לא {}",
                    "{}? yes",
                    "{}\nopen website",
                    "{0} {0}",
                ):
                    with case("context"):
                        require(recorder_command([mutation.format(phrase)], word) is None)
            for wake, sample in product(wakes, samples):
                for i in range(1, len(wake)):
                    with case("hidden"):
                        require(recorder_command([wake[:i] + "\u202e" + wake[i:] + " " + sample], word) is None)
        for wake in wakes:
            for unrelated in (
                "",
                "stop",
                "resume recording",
                "start recording",
                "pause",
                "scroll down",
                "click 100 200",
                "approve",
                "yes",
                "yes 123",
                "open website",
                "open meetings",
                "close tab",
                "type stop recording",
                "stop recording? pause recording",
                "תתחיל להקליט",
                "אישור",
                "פתח אתר",
                "המשך הקלטה",
                "תכתוב תעצור את ההקלטה",
                "עצור",
                "עצור הקלטה ושלח",
                "אל תעצור את ההקלטה",
            ):
                with case("unrelated"):
                    require(recorder_command([wake + " " + unrelated], word) is None)
            for stop, pause in product(*phrases.values()):
                with case("conflict"):
                    a, b = wake + " " + stop, wake + " " + pause
                    require(recorder_command([a, b], word) is None and recorder_command([b, a], word) is None)


def feed(detector, epoch=0, lead=2, talk=5, gap=3):
    for b in [QUIET] * lead + [VOICE] * talk + [QUIET] * gap:
        detector.feed(epoch, b)


def drain(detector):
    detector.work.put(None, timeout=2)
    detector.worker.join(timeout=2)
    require(not detector.worker.is_alive())


def transition(action, delay, command):
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    cancel = Event()
    decoding = Event()
    resume = Event()
    outputs = []
    now = [10.0]

    def decode(pcm):
        decoding.set()
        if not resume.wait(3) or action == "error":
            raise RuntimeError
        return [command]

    d = rc.RecorderControl(ctrl, cancel, lambda k, v: outputs.append((k, v)), decode, lambda: now[0])
    try:
        feed(d)
        require(decoding.wait(2))
        if action == "stop":
            ctrl.stop()
        elif action == "pause":
            ctrl.change()
        elif action == "epoch":
            ctrl.change()
            ctrl.change()
        elif action == "cancel":
            cancel.set()
        elif action == "close":
            d.close()
        now[0] += delay
        resume.set()
        if action not in ("close", "error"):
            drain(d)
        else:
            d.worker.join(2)
        expected = []
        if action == "error":
            expected = [("spoken_unavailable", None)]
        elif action == "normal" and delay < 2:
            expected = [("spoken_stop" if command.endswith("recording") else "spoken_pause", (0, 10.0))]
        require(not d.worker.is_alive() and outputs == expected)
    finally:
        resume.set()
        d.close()


def pressure(change):
    ctrl = audio.Controls()
    ctrl.wake = "computer"
    entered = Event()
    release = Event()
    now = [0.0]
    out = []
    seen = []

    def decode(pcm):
        seen.append(pcm)
        entered.set()
        require(release.wait(2))
        return ["Computer stop recording"]

    d = rc.RecorderControl(ctrl, Event(), lambda k, v: out.append(k), decode, lambda: now[0])
    try:
        feed(d)
        require(entered.wait(2))
        for n in range(6, 16):
            feed(d, talk=n)
        require(d.work.qsize() == 2)
        if change == "age":
            now[0] = 2.0
        elif change == "epoch":
            ctrl.change()
            ctrl.change()
        release.set()
        drain(d)
        expected = [5, 14, 15] if change == "none" else [5]
        require(seen == [QUIET * 2 + VOICE * n + QUIET * 3 for n in expected])
        require(out == ["spoken_stop"] * (3 if change == "none" else 0))
    finally:
        release.set()
        d.close()


def thresholds(lead, talk, gap):
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    seen = []
    d = rc.RecorderControl(ctrl, Event(), lambda *_: None, lambda pcm: seen.append(pcm) or [])
    try:
        feed(d, lead=lead, talk=talk, gap=gap)
        drain(d)
        prefix = min(2, lead)
        valid = talk >= 4 and gap >= 3 and prefix + talk + 3 < 54
        require(seen == ([QUIET * prefix + VOICE * talk + QUIET * 3] if valid else []))
    finally:
        d.close()


def stale():
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    seen = []
    d = rc.RecorderControl(ctrl, Event(), lambda *_: None, lambda pcm: seen.append(pcm) or [])
    try:
        feed(d, gap=0)
        ctrl.change()
        feed(d, 1)
        ctrl.change()
        feed(d, 0)
        feed(d, 2, talk=3)
        feed(d, 2, talk=7)
        drain(d)
        require(seen == [QUIET * 2 + VOICE * 7 + QUIET * 3])
    finally:
        d.close()


def split(prefix, tail, expected, *, talk=4, gap=5, action="", word="nova"):
    ctrl = audio.Controls()
    ctrl.wake = word
    events = []
    now = [2.0]
    second = b"\x00\x20" * audio.BLOCK

    def decode(pcm):
        if second in pcm:
            return tail
        return prefix

    d = rc.RecorderControl(ctrl, Event(), lambda k, v: events.append((k, v)), decode, lambda: now[0])
    try:
        feed(d, talk=talk, gap=gap)
        now[0] += (gap - 3) / 10
        if action == "epoch":
            ctrl.change()
            ctrl.change()
        elif action == "late":
            now[0] += 1
        elif action == "noise":
            feed(d, lead=0, talk=1)
        epoch = ctrl.snapshot()[0]
        for block in [second] * 6 + [QUIET] * 3:
            d.feed(epoch, block)
        drain(d)
        require(events == ([(expected, (epoch, now[0]))] if expected else []))
    finally:
        d.close()


def dropped_wake():
    # Force the worker to finish a wake after an intervening sentence has been
    # evicted from the full queue. The tail must not inherit the earlier wake.
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    entered, release = Event(), Event()
    events, seen = [], []

    def decode(pcm):
        blocks = len(pcm) // audio.BYTES
        seen.append(blocks)
        entered.set()
        require(release.wait(2))
        return [{8: "Nova", 9: "some context", 10: "stop recording", 11: "Nova pause recording"}[blocks]]

    d = rc.RecorderControl(ctrl, Event(), lambda k, v: events.append(k), decode)
    try:
        feed(d, lead=0, talk=5)
        require(entered.wait(2))
        for n in (6, 7, 8):
            feed(d, lead=0, talk=n)
        release.set()
        drain(d)
        require(seen == [8, 10, 11] and events == ["spoken_pause"])
    finally:
        release.set()
        d.close()


def stale_error():
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    entered, release = Event(), Event()
    events = []

    def decode(pcm):
        if not entered.is_set():
            entered.set()
            require(release.wait(2))
            raise RuntimeError
        return ["Nova stop recording"]

    d = rc.RecorderControl(ctrl, Event(), lambda k, v: events.append((k, v)), decode, lambda: 10.0)
    try:
        feed(d)
        require(entered.wait(2))
        ctrl.change()
        ctrl.change()
        feed(d, 2)
        release.set()
        drain(d)
        require(events == [("spoken_stop", (2, 10.0))])
    finally:
        release.set()
        d.close()


def continuous():
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    events = []
    seen = []
    d = rc.RecorderControl(
        ctrl,
        Event(),
        lambda k, v: events.append((k, v)),
        lambda pcm: seen.append(pcm) or ["Nova stop recording"],
        lambda: 10.0,
    )
    try:
        feed(d, talk=119, gap=0)
        require(not events and len(d.chunks) == 54)
        feed(d, lead=0, talk=300, gap=2)
        require(events == [("spoken_noise", (0, True))])
        d.feed(0, QUIET)
        require(events == [("spoken_noise", (0, True)), ("spoken_noise", (0, False))])
        # Below -48 dBFS is silence. -46 dBFS still counts as speech.
        for sample in (100, 164):
            for block in [sample.to_bytes(2, "little") * audio.BLOCK] * 5 + [QUIET] * 3:
                d.feed(0, block)
        drain(d)
        require(len(seen) == 1 and len(events) == 3 and events[-1] == ("spoken_stop", (0, 10.0)))
    finally:
        d.close()


def split_cases():
    for talk, gap in product((2, 3, 4, 6), range(3, 10)):
        with case("split"):
            split(
                ["", "Nova"],
                ["", "stop recording the meeting"],
                "spoken_stop" if gap <= 8 else None,
                talk=talk,
                gap=gap,
            )
        with case("split"):
            split(
                ["מחשב", ""],
                ["תשהי את הקלטת הפגישה", ""],
                "spoken_pause" if gap <= 8 else None,
                talk=talk,
                gap=gap,
                word="computer",
            )
    for action, talk in product(("epoch", "late", "noise"), (2, 5)):
        with case("split_rejected"):
            split(["Nova"], ["stop recording"], None, talk=talk, action=action)
    for prefix, tail in (
        (["Nova"], ["stop recording now"]),
        (["say Nova"], ["stop recording"]),
        (["Nova said"], ["stop recording"]),
        (["Computer"], ["stop recording"]),
        (["Nova"], ["resume recording"]),
        (["Nova"], ["don't stop recording"]),
        (["Nova"], ["start recording"]),
        (["Nova"], ["stop"]),
        (["Nova"], ["confirm three"]),
        (["Nova", ""], ["", "stop recording"]),
        (["Nova", "Computer"], ["stop recording", ""]),
        (["Nova", ""], ["stop recording", "pause recording"]),
        (["Nova", ""], ["stop recording"]),
    ):
        with case("split_rejected"):
            split(prefix, tail, None)


class Stream:
    def __init__(self, ctrl, heard):
        self.ctrl = ctrl
        self.heard = heard
        self.opens = self.closes = self.n = 0

    def query_devices(self, kind):
        require(kind == "input")
        return dict(default_samplerate=16000, max_input_channels=1)

    def RawInputStream(self, **opts):
        self.opens += 1
        require(self.opens == 1 and opts["channels"] == 1)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closes += 1

    def read(self, n):
        self.n += 1
        if self.n == 11:
            require(self.heard.wait(3))
            self.ctrl.stop()
        if self.n > 11:
            raise RuntimeError
        return (VOICE if 3 <= self.n <= 7 else QUIET), False


def shared_capture(path, command, expected):
    ctrl = audio.Controls()
    ctrl.wake = "nova"
    outputs = []
    sounds = []
    heard = Event()
    mic = Stream(ctrl, heard)

    def publish(k, v):
        if k.startswith("spoken_"):
            outputs.append(k)

    def decode(pcm):
        sounds.append(pcm)
        return [command]

    def construct(ctrl, cancel, publish):
        def forward(k, v):
            publish(k, v)
            heard.set()

        return cls(ctrl, cancel, forward, decode)

    cls = rc.RecorderControl

    # Wait for the parser, including ignored utterances, before stopping the device.
    def parse_command(lines, word):
        answer = recorder_command(lines, word)
        if not answer:
            heard.set()
        return answer

    with patch.object(rc, "RecorderControl", construct), patch.object(rc, "recorder_command", parse_command):
        r = audio.capture(path, ctrl, Event(), publish, device=mic, decode=lambda *_: "test")
    require(r.seconds == 1 and r.segments == 1 and not r.gaps)
    require(outputs == expected and mic.opens == mic.closes == 1)
    with wave.open(str(path), "rb") as f:
        require(sounds == [f.readframes(f.getnframes())] == [QUIET * 2 + VOICE * 5 + QUIET * 3])
    require(not any(t.name == "recorder-controls" for t in threading.enumerate()))


def synthetic():
    grammar()
    split_cases()
    with case("dropped_wake"):
        dropped_wake()
    with case("stale_error"):
        stale_error()
    with case("noise_recovery"):
        continuous()
    for action, delay, command in product(
        ("normal", "stop", "cancel", "pause", "epoch", "error", "close"),
        (0, 1.99, 2, 4),
        ("Nova stop recording", "נובה השהה הקלטה"),
    ):
        with case("transition"):
            transition(action, delay, command)
    for change in ("none", "age", "epoch"):
        with case("overload"):
            pressure(change)
    for lead, talk, gap in product((0, 1, 2, 6), (0, 1, 3, 4, 5, 48, 49, 50, 51, 54, 75), (2, 3, 6)):
        with case("segmentation"):
            thresholds(lead, talk, gap)
    with case("epoch"):
        stale()
    with tempfile.TemporaryDirectory() as tmp:
        for i, (command, expected) in enumerate(
            [
                ("Nova stop recording", ["spoken_stop"]),
                ("נובה השהה הקלטה", ["spoken_pause"]),
                ("stop recording", []),
                ("Nova start recording", []),
                ("Nova open website", []),
                ("Computer stop recording", []),
            ]
        ):
            with case("shared_capture"):
                shared_capture(Path(tmp) / f"mic{i}.wav", command, expected)


def guard(event, args):
    COUNTS.audit(event, args)
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg") or COUNTS.lookups:
        stats["blocked"] += 1
        raise RuntimeError


def main(directory):
    sys.addaudithook(guard)
    synthetic()
    require(stats["shared_capture"] == 6)
    if directory:
        from offline.stream_asr import models

        models("he")
        models("en")
        for lang, action in product(("en", "he"), ("start", "stop")):
            with case(f"asr_{lang}_{action}"):
                fixture(directory, lang, action)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio-dir", type=Path)
    args = parser.parse_args()
    with case("suite_run"):
        main(args.audio_dir)
        require(not stats["blocked"])
    stats.update(external_attempts=COUNTS.external_attempts, dns_lookups=COUNTS.lookups)
    print(
        "NOVA_BENCHMARK " + json.dumps(dict(suite="recorder-voice", **stats), separators=(",", ":")), flush=True
    )
    sys.exit(int(bool(stats["failures"])))
