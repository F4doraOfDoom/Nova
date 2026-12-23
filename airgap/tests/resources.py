"""In-process Windows resource probe. Use the extracted runtime's x64 python.exe -I -B -u -X utf8.

The start boundary is after standard library imports. Each stage adds to the same
process and keeps earlier models resident. All audio is the shipped scroll.wav.
The Qt window and generated OCR targets are offscreen. No live desktop or server.
Sample peaks are lower bounds. OS peaks are process lifetime counters. Recheck
all results on Windows because Wine can report missing or misleading counters.
"""

import ctypes as c
import io
import json
import os
import socket
import sys
import tempfile
import threading
import time
from ctypes import wintypes as w
from unittest.mock import patch

INTERVAL_MS = 25


class ProbeFailure(RuntimeError):
    pass


def check(condition, reason):
    if not condition:
        raise ProbeFailure(reason)


def output(prefix, data):
    print(prefix + " " + json.dumps(data, separators=(",", ":"), allow_nan=False), flush=True)


class ProcessMemory(c.Structure):
    """Win32 PROCESS_MEMORY_COUNTERS_EX. PrivateUsage measures private committed bytes."""

    _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD)] + [
        (field, c.c_size_t)
        for field in (
            "PeakWorkingSetSize",
            "WorkingSetSize",
            "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage",
            "PagefileUsage",
            "PeakPagefileUsage",
            "PrivateUsage",
        )
    ]


class Windows:
    def __init__(self):
        check(os.name == "nt" and c.sizeof(ProcessMemory) == 80, "requires Windows x64")
        self.wine = hasattr(c.WinDLL("ntdll"), "wine_get_version")
        kernel = c.WinDLL("kernel32", use_last_error=True)
        process = kernel.GetCurrentProcess
        process.argtypes = []
        process.restype = w.HANDLE
        self.handle = process()
        self.times = kernel.GetProcessTimes
        self.times.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
        self.times.restype = w.BOOL
        self.info = c.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
        self.info.argtypes = [w.HANDLE, c.POINTER(ProcessMemory), w.DWORD]
        self.info.restype = w.BOOL
        self.unavailable = set()

    def memory(self):
        data = ProcessMemory()
        data.cb = c.sizeof(data)
        if not self.info(self.handle, c.byref(data), data.cb):
            self.unavailable.add("GetProcessMemoryInfo")
            return 0, 0, 0, 0
        return data.WorkingSetSize, data.PrivateUsage, data.PeakWorkingSetSize, data.PeakPagefileUsage

    def cpu(self):
        stamps = [w.FILETIME() for _ in range(4)]
        if not self.times(self.handle, *(c.byref(s) for s in stamps)):
            self.unavailable.add("GetProcessTimes")
            return None, None
        # 100 ns units, user first and kernel second. Both include every thread.
        return tuple((s.dwHighDateTime << 32) | s.dwLowDateTime for s in stamps[2:][::-1])


def difference(end, start):
    if end is None or start is None or end < start:
        return None
    return round((end - start) / 10_000, 3)


def delta(end, start):
    return end - start if end and start else None


class Monitor:
    """Include samples at every stage boundary even if the sampler is delayed by the GIL."""

    def __init__(self):
        self.windows = Windows()
        self.points = []
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self.poll, name="resource-sampler", daemon=True)
        self.completed = 0
        self.initial_cpu = self.windows.cpu()
        self.sample()
        self.worker.start()

    def sample(self):
        with self.lock:
            memory = self.windows.memory()
            self.points.append((time.perf_counter_ns(), *memory))
            return len(self.points) - 1

    def poll(self):
        while not self.stop.wait(INTERVAL_MS / 1000):
            self.sample()

    def metrics(self, start, end, initial_cpu):
        points = self.points[start : end + 1]
        first, final = points[0], points[-1]
        elapsed = (final[0] - first[0]) / 1_000_000
        user, kernel = (difference(a, b) for a, b in zip(self.windows.cpu(), initial_cpu, strict=True))
        cpu_ms = round(user + kernel, 3) if user is not None and kernel is not None else None
        gaps = [(b[0] - a[0]) / 1_000_000 for a, b in zip(points, points[1:], strict=False)]
        return dict(
            end_offset_ms=round((final[0] - self.points[0][0]) / 1_000_000, 3),
            elapsed_ms=round(elapsed, 3),
            user_cpu_ms=user,
            kernel_cpu_ms=kernel,
            cpu_ms=cpu_ms,
            working_set_bytes=final[1] or None,
            private_commit_bytes=final[2] or None,
            delta_working_set_bytes=delta(final[1], first[1]),
            delta_private_commit_bytes=delta(final[2], first[2]),
            sampled_peak_working_set_bytes=max(p[1] for p in points) or None,
            sampled_peak_private_commit_bytes=max(p[2] for p in points) or None,
            os_peak_working_set_bytes=final[3] or None,
            os_peak_pagefile_bytes=final[4] or None,
            samples=len(points),
            max_gap_ms=round(max(gaps, default=0), 3),
        )

    def stage(self, name, run):
        start = self.sample()
        cpu = self.windows.cpu()
        try:
            details = run() or {}
        except Exception as exc:
            output(
                "NOVA_RESOURCE",
                dict(
                    stage=name,
                    ok=False,
                    error=str(exc) if isinstance(exc, ProbeFailure) else type(exc).__name__,
                    **self.metrics(start, self.sample(), cpu),
                ),
            )
            raise
        output("NOVA_RESOURCE", dict(stage=name, ok=True, **details, **self.metrics(start, self.sample(), cpu)))
        self.completed += 1

    def finish(self):
        self.stop.set()
        self.worker.join()
        result = self.metrics(0, self.sample(), self.initial_cpu)
        for name in (
            "working_set_bytes",
            "private_commit_bytes",
            "os_peak_working_set_bytes",
            "os_peak_pagefile_bytes",
            "cpu_ms",
        ):
            if not result[name]:
                self.windows.unavailable.add(name)
        if (result["os_peak_working_set_bytes"] or 0) < (result["sampled_peak_working_set_bytes"] or 0):
            self.windows.unavailable.add("os_peak_below_samples")
        if (result["os_peak_pagefile_bytes"] or 0) < (result["sampled_peak_private_commit_bytes"] or 0):
            self.windows.unavailable.add("pagefile_peak_below_private_samples")
        return dict(
            platform="wine" if self.windows.wine else "windows",
            sample_interval_ms=INTERVAL_MS,
            counter_warnings=sorted(self.windows.unavailable),
            **result,
        )


class Workload:
    def __init__(self):
        self.app = self.window = None
        self.streams = {}
        self.models = []
        self.weights = 0
        self.errors = []

    def loaded(self, names, paths):
        size = sum(p.stat().st_size for p in paths)
        check(size > 0, "missing weights")
        self.models.extend(names)
        self.weights += size
        return dict(added=names, onnx_bytes=size)

    def startup(self):
        import start

        start.prepare()
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from offline import RUNTIME, settings, windows
        from offline.ui import Window, application

        self.runtime = RUNTIME
        self.app = application()
        check(self.app.platformName() == "offscreen", "Qt did not select offscreen")
        self.app.setQuitOnLastWindowClosed(False)
        with (
            patch.object(windows, "visible_apps", return_value=[]),
            patch.object(settings, "load", return_value=settings.Settings()),
        ):
            self.window = Window()
            self.window.show()
            self.app.processEvents()
            self.window.repaint()
            self.app.processEvents()
        check(self.window.isVisible() and self.window.job is None, "window failed to initialize")
        return dict(offscreen=True)

    def stream(self, language):
        from freefall.audio.sources import read_wav

        from offline.listener import Decoder, choose
        from offline.stream_asr import models
        from offline.voice_commands import Command

        model = models(language)[0]
        check(model.lang == language, "stream language")
        audio, hz = read_wav(self.runtime / "samples" / f"scroll-{language}.wav")
        decoder = Decoder([model], None)
        decoder.add(bytes(hz // 2) + audio, hz)
        text = decoder.finish(260)[0]
        check(decoder.streams[0].frames > 0, "no streaming inference")
        check(choose([text], True)[0] == Command("scroll", "down"), f"{language} sample mismatch")
        if language in self.streams:
            check(self.streams[language] is model, "stream cache miss")
            return
        self.streams[language] = model
        path = self.runtime / "models" / "stream" / language
        return dict(
            sample_language=language,
            recognition_checked=True,
            **self.loaded(
                ["zipformer_" + language],
                [path / (part + ".int8.onnx") for part in ("encoder", "decoder", "joiner")],
            ),
        )

    def match(self):
        from offline.matching import router
        from offline.voice_commands import Command

        model = router()
        for s in ("scroll down", "גלול למטה"):
            check(model.propose(s) == Command("scroll", "down"), "E5 sample mismatch")
        if hasattr(self, "matcher"):
            check(model is self.matcher, "E5 cache miss")
            return
        self.matcher = model
        return self.loaded(["multilingual_e5"], [self.runtime / "brain" / "e5.onnx"])

    def button(self, hebrew):
        from PIL import Image, ImageDraw, ImageFont

        im = Image.new("RGB", (512, 240), "#141922")
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((280, 134, 470, 204), radius=8, fill="#2968c4")
        name = "Heebo.ttf" if hebrew else "InstrumentSans.ttf"
        font = ImageFont.truetype(
            io.BytesIO((self.runtime / name).read_bytes()), 28, layout_engine=ImageFont.Layout.BASIC
        )
        # BASIC draws glyphs left to right. Reverse the simple, unpointed Hebrew label for display only.
        label = "שמירה" if hebrew else "Continue"
        d.text((375, 166), label[::-1] if hebrew else label, font=font, fill="white", anchor="mm")
        d.text((34, 34), "Choose a file", font=font, fill="white")
        x, y = self.ocr.find(im, label).center
        check(280 < x < 470 and 134 < y < 204, "OCR target mismatch")

    def sight(self):
        from offline.sight import reader

        path = self.runtime / "brain"
        self.ocr = reader()
        self.hebrew = (path / "read-he.onnx").is_file()
        check(self.hebrew, "missing Hebrew OCR model")
        self.button(False)
        files = [path / "detect.onnx", path / "read.onnx"]
        names = ["pp_ocr_detector", "pp_ocr_recognizer"]
        if self.hebrew:
            self.button(True)
            files.append(path / "read-he.onnx")
            names.append("hebrew_ocr_recognizer")
        return self.loaded(names, files)

    def whisper(self):
        from offline import voice

        check("scroll down" in voice.sample("scroll", "en").lower(), "Whisper sample mismatch")
        model = voice.local_speech._model
        check(model is not None and model.spec == voice.SPEC, "Whisper cache")
        if hasattr(self, "dictation"):
            check(self.dictation is model, "Whisper cache miss")
            return
        self.dictation = model
        path = self.runtime / "models" / "whisper-small-quantized"
        return self.loaded(["whisper_small"], path.glob("*.onnx"))

    def warm(self):
        self.stream("en")
        self.stream("he")
        self.match()
        self.button(False)
        if self.hebrew:
            self.button(True)
        self.whisper()
        self.app.processEvents()
        check(not self.errors, "background exception")
        return dict(resident_models=len(self.models))


def offline_only(event, args):
    if event.startswith(("socket.", "subprocess.", "os.startfile")) or event == "os.system":
        raise OSError("Disabled in the resource probe")


def main():
    if os.name != "nt":
        print("Run with Nova's Windows x64 runtime.")
        return 2
    # platform.uname() may request a machine name during ORT imports.
    socket.gethostname = lambda: "generated"
    sys.addaudithook(offline_only)
    os.environ.pop("NOVA_ENDPOINT", None)
    os.environ.pop("NOVA_BEARER", None)
    sys.modules["sounddevice"] = None
    with tempfile.TemporaryDirectory(prefix="astra-res-") as profile:
        for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "TMP", "TEMP"):
            os.environ[key] = profile
        job = Workload()
        sys.excepthook = lambda kind, exc, tb: job.errors.append(kind.__name__)
        threading.excepthook = lambda args: job.errors.append(args.exc_type.__name__)
        probe = Monitor()
        failures = 0
        try:
            probe.stage("runtime_baseline", lambda: None)
            probe.stage("qt_startup", job.startup)
            probe.stage("zipformer_en", lambda: job.stream("en"))
            probe.stage("zipformer_he", lambda: job.stream("he"))
            probe.stage("multilingual_e5", job.match)
            probe.stage("pp_ocr", job.sight)
            probe.stage("whisper_small", job.whisper)
            probe.stage("all_models_warm", job.warm)
        except Exception:
            failures = 1
        totals = probe.finish()
        if totals["platform"] == "wine":
            print(
                "Wine process counters can be zero or misleading. Verify on native Windows. Sampled peaks are lower bounds."
            )
        output(
            "NOVA_BENCHMARK",
            dict(
                suite="resources",
                checks=probe.completed + failures,
                failures=failures,
                models=job.models,
                onnx_bytes=job.weights,
                **totals,
            ),
        )
        if job.window is not None:
            job.window.close()
            job.app.processEvents()
        return failures


if __name__ == "__main__":
    sys.exit(main())
