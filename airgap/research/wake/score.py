"""Fast serial audio replay with one CPU thread. No microphone, output device or real app.
The real Segmenter and two speech models run. Desktop.route receives confirmations only.
No timing claims. In-memory UI shims and a fake dispatch spy. Run from airgap.
"""

import argparse
import hashlib
import json
import sys
import time
import wave
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from cohort import LOCK, cases

from offline import UserError
from offline import listener as L
from offline import stream_asr as S
from offline.voice_commands import Command

sys.modules.update(
    {
        "PySide6": NS(),
        "PySide6.QtCore": NS(QObject=object, Qt=object, QTimer=object, Signal=lambda *a: None),
        "PySide6.QtWidgets": NS(QApplication=object, QLineEdit=object, QVBoxLayout=object, QWidget=object),
        "offline.glass": NS(Combo=object, Tick=object),
        "offline.overlay": NS(HELP=[], Bar=object, Display=Mock, modes=Mock),
        "offline.replies": NS(Replies=object),
    }
)
from offline import desktop_voice as desktop  # noqa: E402

assert desktop.CHALLENGE == "35679"
desktop.layout_stamp = lambda: ("screen",)

ORIGIN = (21, 33, (2, 3))


class Serial:
    def submit(self, fn, *args):
        f = Future()
        f.set_result(fn(*args))
        return f


def accepted(digit, cmd):
    meter = NS(active=False, outcome="proposal", at=1, result=lambda: None)
    plan = NS(origin=ORIGIN, command=Command("key", "new tab"))
    pending = desktop.Pending(plan, digit, time.perf_counter() + 15, meter, "screen")
    spy = []
    d = NS(
        pending=pending,
        executing=None,
        screen="screen",
        topology=("screen",),
        win=NS(screen_rect=lambda s: s),
        execute=lambda _, p: spy.append(p),
    )
    heard = NS(
        command=cmd,
        meter=NS(enter=lambda _: None, connect=lambda _: None),
        origin=ORIGIN,
        began=2,
    )
    try:
        desktop.Desktop.route(d, heard)
    except UserError:
        pass
    assert d.pending is None and len(spy) <= 1
    return bool(spy)


for n in "0123456789":
    assert [d for d in desktop.CHALLENGE if accepted(d, Command("confirm", n))] == (
        [n] if n in desktop.CHALLENGE else []
    )
original = L.choose


def trace(texts, *args, **kwargs):
    global latest
    latest = list(texts)
    return original(texts, *args, **kwargs)


L.choose = trace


def decode(row, pcm, models):
    global latest
    latest = []
    s = L.Segmenter(
        models,
        16000,
        Serial(),
        lambda _: None,
        mode="hands",
        stamp=lambda: ORIGIN,
        word=row["wake"],
        lookahead=Serial(),
        drafts=True,
    )
    data = bytes(7680) + pcm + bytes(32000)
    out = []
    for pos in range(0, len(data) - 159, 160):
        width = pos % 640 + 160
        end = 1000 + (pos + 160) / 32000
        block = L.Frame(data[pos + 160 - width : pos + 160], end, end, partial=width < 640)
        result = s.probe(block) if block.partial else s.feed(block)
        if result:
            cmd = result.command
            opens = [d for d in desktop.CHALLENGE if accepted(d, cmd)] if cmd and cmd.kind == "confirm" else []
            out.append(
                dict(
                    end=round(end - 1000, 3),
                    heard=latest,
                    awake=result.awake,
                    command=[cmd.kind, cmd.value] if cmd else None,
                    implicit=result.implicit,
                    rejected=result.rejected,
                    approves=opens,
                )
            )
    return out


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("cohort", choices=LOCK)
    a.add_argument("directory", type=Path)

    opts = a.parse_args()
    source = Path("offline").resolve()
    versions = {
        name: hashlib.sha256((source / (name + ".py")).read_bytes()).hexdigest()
        for name in (
            "listener",
            "stream_asr",
            "desktop_voice",
            "voice_commands",
            "mixed",
        )
    }
    import numpy
    import onnxruntime

    meta = dict(src=versions, ort=onnxruntime.__version__, np=numpy.__version__, threads=1)
    S.RUNTIME = Path.cwd()
    root = Path(".work/cache/stream")
    for lang in ("en", "he"):
        S.verify(root, lang)
    models = [S.Model(lang, root=root, threads=1) for lang in ("en", "he")]
    with opts.out.open("x", encoding="utf-8", newline="\n") as f:
        for row in cases(opts.cohort):
            path = opts.directory / f"{row['id']:03}.wav"
            with wave.open(str(path)) as w:
                assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (
                    16000,
                    1,
                    2,
                )
                pcm = w.readframes(w.getnframes())
            case = dict(
                row,
                pcm=hashlib.sha256(pcm).hexdigest(),
                meta=meta,
                seconds=len(pcm) / 32000,
            )
            case["auto"] = decode(row, pcm, models)
            case["single"] = decode(row, pcm, [m for m in models if m.lang == row["language"]])
            print(json.dumps(case, ensure_ascii=False), file=f, flush=True)


if __name__ == "__main__":
    main()
