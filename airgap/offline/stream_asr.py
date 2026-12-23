"""On-device Zipformer transducers. Audio is processed while the user speaks.

Use the bundled ONNX Runtime, NumPy and local weights. Each microphone turn
gets a fresh decoder state. No network or service initialization.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from functools import lru_cache
from pathlib import Path

from . import RUNTIME, UserError

RATE = 16000
STEP = 160
WINDOW = 400
ROOT = RUNTIME / "models" / "stream"
_guard = threading.Lock()


@lru_cache(1)
def _banks():
    import numpy as np

    # Kaldi-compatible 25 ms Povey window and 80 triangular mel filters.
    def mel(hz):
        return 1127 * np.log1p(hz / 700)

    freq = mel(np.arange(256) * RATE / 512)
    edges = np.linspace(mel(20), mel(7600), 82)
    width = edges[1] - edges[0]
    filt = np.maximum(0, 1 - np.abs(freq[:, None] - edges[1:-1]) / width).astype(np.float32)
    return (np.hanning(WINDOW) ** 0.85).astype(np.float32), filt


def features(pcm):
    import numpy as np

    win, bank = _banks()
    frames = np.lib.stride_tricks.sliding_window_view(pcm, WINDOW)[::STEP]
    data = frames - frames.mean(axis=1, keepdims=True)
    data[:, 1:] -= 0.97 * data[:, :-1]
    data[:, 0] *= 0.03
    data *= win
    spec = np.fft.rfft(data, n=512, axis=1)[:, :256]
    power = (spec.real**2 + spec.imag**2).astype(np.float32, copy=False)
    # Avoid spawning a BLAS thread pool for these small arrays.
    bins = np.einsum("ij,jk->ik", power, bank, optimize=False)
    return np.log(np.maximum(bins, np.finfo(np.float32).eps))


def verify(directory, lang):
    spec = json.loads((RUNTIME / "stream-lock.json").read_text(encoding="utf-8"))
    expected = {
        lang + "/" + file
        for file in ("README.md", "tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx")
    }
    items = [item for item in spec if item["name"].startswith(lang + "/")]
    if len(items) != len(expected) or {item["name"] for item in items} != expected:
        raise UserError("The speech inventory is incomplete. Extract a verified ZIP again.")
    for item in items:
        if item["name"] in expected:
            p = directory / item["name"]
            if p.stat().st_size != item["size"]:
                raise UserError("The local speech files are incomplete. Extract the ZIP again.")
            with p.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != item["sha256"]:
                    raise UserError("A speech model has changed. Extract a verified copy.")


class Model:
    def __init__(self, lang, root=ROOT, threads=2, *, active=False):
        import numpy as np
        import onnxruntime as ort

        ort.disable_telemetry_events()
        self.lang = lang
        path = Path(root) / lang
        if Path(root) == ROOT:
            verify(root, lang)
        self.tokens = [
            x.rsplit(" ", 1)[0] for x in (path / "tokens.txt").read_text(encoding="utf-8").splitlines()
        ]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "1" if active else "0")
        if active:
            opts.add_session_config_entry("session.force_spinning_stop", "1")
        opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
        opts.log_severity_level = 3

        def session(name):
            return ort.InferenceSession(
                str(path / (name + ".int8.onnx")), sess_options=opts, providers=["CPUExecutionProvider"]
            )

        self.enc = session("encoder")
        self.dec = session("decoder")
        self.join = session("joiner")
        metadata = self.enc.get_modelmeta().custom_metadata_map
        self.frames = int(metadata["T"])
        self.stride = int(metadata["decode_chunk_len"])
        self.length = WINDOW + (self.frames - 1) * STEP
        self.inputs = [i.name for i in self.enc.get_inputs()]
        self.zeros = [
            np.zeros(
                [1 if n == "N" else n for n in i.shape],
                dtype=np.int64 if i.type == "tensor(int64)" else np.float32,
            )
            for i in self.enc.get_inputs()[1:]
        ]
        self.first = self.predict(0, 0)

    def predict(self, prev, last):
        import numpy as np

        return self.dec.run(None, {"y": np.array([[prev, last]], dtype=np.int64)})[0]

    def stream(self):
        return Stream(self)


class Stream:
    def __init__(self, model):
        import numpy as np

        self.model = model
        self.pcm = np.zeros(120, dtype=np.float32)
        self.mem = model.zeros
        self.ids = [0]
        self.pred = model.first
        self.busy = 0.0
        self.samples = 0
        self.frames = 0

    def read(self):
        return "".join(self.model.tokens[i] for i in self.ids[1:]).replace("▁", " ").strip()

    def advance(self, chunk):
        import numpy as np

        self.samples += len(chunk)
        m = self.model
        self.pcm = np.concatenate((self.pcm, chunk))
        while len(self.pcm) >= m.length:
            t = time.perf_counter()
            x = features(self.pcm[: m.length])[None, :, :]
            self.pcm = self.pcm[m.stride * STEP :]
            args = dict(zip(m.inputs, [x, *self.mem], strict=True))
            encoded, *self.mem = m.enc.run(None, args)
            self.frames += m.stride
            for vector in encoded[0]:
                out = m.join.run(None, {"encoder_out": vector[None, :], "decoder_out": self.pred})[0]
                idx = int(out.argmax())
                if idx not in (0, 2):
                    self.ids.append(idx)
                    self.pred = m.predict(self.ids[-2], idx)
            self.busy += time.perf_counter() - t

    def finish(self, extra_ms=160):
        import numpy as np

        m = self.model
        wanted = self.samples + extra_ms * RATE // 1000 - self.frames * STEP
        chunks = math.ceil(wanted / (m.stride * STEP))
        n = m.length + (chunks - 1) * m.stride * STEP - len(self.pcm)
        if n > 0:
            self.advance(np.zeros(n, dtype=np.float32))
        return self.read()


_cache = {}


def models(language):
    """Shared session weights. Models can process independent streams."""
    if language not in ("en", "he", ""):
        raise UserError("Select English, Hebrew or automatic desktop recognition.")
    with _guard:
        result = []
        for lang in [language] if language else ["en", "he"]:
            if lang not in _cache:
                obj = Model(lang, threads=min(4 if lang == "he" else 2, max(1, (os.cpu_count() or 2) // 2)))
                obj.stream().finish()
                _cache[lang] = obj
            result.append(_cache[lang])
    return result
