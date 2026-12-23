"""End-to-end local replay to an actual GDI paint in a separate disposable Windows target.

No cursor movement, global input, activation, screenshots or private window enumeration.
Only post a wheel event to the test window with the PID created here.
"""

from __future__ import annotations

import asyncio
import ctypes as c
import math
import statistics
import subprocess
import time
from contextlib import contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass

from . import RUNTIME, UserError
from .gateway import Gateway
from .intent import cancelled_call, prime, propose
from .listener import BLOCK_MS, HANDS_END_MS, replay, replay_pool
from .timings import GOAL_MS, STAGES, STRETCH_MS, Result, Timeline, amount, fits, statistics_for
from .voice_commands import Command

QUERY = 0x8000 + 73


class Target:
    """Match the test window by class *and* live child, even with multiple instances."""

    def __enter__(self):
        from .voice_win import func, u

        self.find = func(u, "FindWindowExW", w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)
        self.pid = func(u, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
        self.post = func(u, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        self.query = func(
            u,
            "SendMessageTimeoutW",
            w.LPARAM,
            w.HWND,
            w.UINT,
            w.WPARAM,
            w.LPARAM,
            w.UINT,
            w.UINT,
            c.POINTER(c.c_size_t),
        )
        self.hwnd = None
        self.child = subprocess.Popen(
            [str(RUNTIME / "FreefallTestPad.exe"), "--scroll-test"],
            cwd=RUNTIME,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            until = time.perf_counter() + 6
            while self.child.poll() is None and time.perf_counter() < until:
                handle = None
                while handle := self.find(None, handle, "NovaBenchScroll", None):
                    if self.owns(handle):
                        self.hwnd = handle
                        if self.frame() == 0:
                            return self
                time.sleep(0.025)
            raise UserError("The benchmark window could not open. Close other test windows and retry.")
        except BaseException:
            self.__exit__()
            raise

    def owns(self, hwnd):
        owner = w.DWORD()
        return bool(
            hwnd
            and self.child.poll() is None
            and self.pid(hwnd, c.byref(owner))
            and owner.value == self.child.pid
        )

    def frame(self):
        result = c.c_size_t()
        if (
            not self.owns(self.hwnd)
            or not self.query(self.hwnd, QUERY, 0, 0, 2, 350, c.byref(result))
            or not result.value
        ):
            raise UserError("The benchmark window stopped responding.")
        return result.value - 1

    def scroll(self, meter, index, stop):
        try:
            if stop.is_set() or self.frame() != index:
                raise UserError("Benchmark interrupted. Please leave the sample window alone during the test.")
            meter.enter("dispatch")
            # WM_MOUSEWHEEL, one negative notch, delivered only to the child.
            # Synthetic coordinates identify this trial in the disposable pad.
            tag = 0x4E560000 + index + 1
            if not self.owns(self.hwnd) or stop.is_set():
                raise UserError("Benchmark interrupted before dispatch.")
            if not self.post(self.hwnd, 0x20A, (-120 & 0xFFFF) << 16, tag):
                raise UserError("Windows refused the benchmark scroll.")
            meter.enter("paint")
            until = time.perf_counter() + 1.5
            while not stop.is_set() and time.perf_counter() < until:
                observed = self.frame()
                if stop.is_set() or time.perf_counter() >= until:
                    break
                if observed == index + 1:
                    meter.finish("painted")
                    return meter.result()
                if observed != index:
                    break
                stop.wait(0.001)
            raise UserError("The scroll did not produce the expected paint.")
        finally:
            if meter.active:
                meter.finish("stopped" if stop.is_set() else "failed")

    def __exit__(self, *_):
        if self.owns(self.hwnd):
            self.post(self.hwnd, 0x10, 0, 0)  # WM_CLOSE
        try:
            self.child.wait(1)
        except subprocess.TimeoutExpired:
            self.child.terminate()
            self.child.wait(2)


TRIALS = 20


def verified_prediction(r):
    """Validate elapsed local inference evidence separately from critical path time."""
    details = dict(r.extra)
    total = details.get("inference_total", -1)
    overlap = details.get("inference_overlap", -1)
    wait = dict(r.stages).get("local_ai", -1)
    return (
        len(details) == len(r.extra)
        and math.isfinite(total)
        and total > 0
        and 0 <= overlap <= total
        and 0 <= wait < math.inf
        and total - overlap <= wait + 0.00001
    )


@dataclass(frozen=True)
class Speed:
    """One homogeneous series of verified paints, including any server time."""

    rows: tuple[Result, ...]
    warmup: Result | None = None

    def __post_init__(self):
        warm = {"model_scroll": "warm_model", "e5_scroll": "warm_e5"}
        if (
            not self.rows
            or len({r.number for r in self.rows}) != len(self.rows)
            or (
                self.rows[0].profile in warm
                and (
                    self.warmup is None
                    or self.warmup.profile != warm[self.rows[0].profile]
                    or self.warmup.outcome != "response"
                )
            )
            or any(
                r.profile not in ("standard_scroll", "scroll_test", "model_scroll", "e5_scroll")
                # The 1 ms energy reference can trail the VAD's final 20 ms frame.
                # Validate the standard endpoint independently of the response goal.
                or (r.profile == "standard_scroll" and dict(r.stages).get("end", 0) < HANDS_END_MS - BLOCK_MS)
                or r.profile != self.rows[0].profile
                or r.outcome != "painted"
                or not r.scorable
                or len(r.stages) != len(dict(r.stages))
                or any(not math.isfinite(v) or v < 0 for _, v in r.stages)
                or r.active
                or r.origin
                or r.language not in ("Auto", "EN", "HE")
                or (r.sample and r.sample not in (("EN", "HE") if r.language == "Auto" else (r.language,)))
                or r.language != self.rows[0].language
                or not math.isfinite(r.full)
                or r.full <= 0
                or set(dict(r.stages)) - r.budgets.keys()
                or r.budgets.keys() - dict(r.stages).keys() - {"rest"}
                or (self.inference and "body" not in dict(r.extra))
                or (r.profile == "e5_scroll" and not verified_prediction(r))
                or not math.isclose(sum(v for _, v in r.stages), r.full, abs_tol=0.00001)
                for r in self.rows
            )
        ):
            raise UserError("Incomplete scroll benchmark. No speed score recorded.")

    @property
    def inference(self):
        return self.rows[0].profile == "model_scroll"

    @property
    def label(self):
        return {
            "model_scroll": "Fast scroll · With model",
            "standard_scroll": "Standard hands-free · Direct",
            "scroll_test": "Fast scroll · Direct",
            "e5_scroll": "Fast scroll · Local E5",
        }[self.rows[0].profile]

    @property
    def slowest(self):
        return max(self.rows, key=lambda r: r.full)

    @property
    def passed(self):
        return fits(self.slowest.full, GOAL_MS, total=True)

    @property
    def by_language(self):
        return {
            lang: [r.full for r in self.rows if r.sample == lang]
            for lang in ("EN", "HE")
            if any(r.sample == lang for r in self.rows)
        }

    @property
    def summary(self):
        n = len(self.rows)
        return f"{n}/{n} verified scrolls   ·   " + self.describe(r.full for r in self.rows)

    @staticmethod
    def describe(times):
        values = sorted(times)
        n = len(values)
        below = sum(fits(v, GOAL_MS, total=True) for v in values)
        detail = f"{below}/{n} under {GOAL_MS} ms   ·   Best {amount(values[0], GOAL_MS, total=True)}   ·   Median {amount(statistics.median(values), GOAL_MS, total=True)}"
        if n >= TRIALS:
            detail += f"   ·   P95 {amount(values[math.ceil(0.95 * n) - 1], GOAL_MS, total=True)}"
        stretch = sum(fits(v, STRETCH_MS, total=True) for v in values)
        return (
            detail
            + f"   ·   Slowest {amount(values[-1], GOAL_MS, total=True)}"
            + f"   ·   {stretch}/{n} at stretch goal < {STRETCH_MS} ms"
        )

    def print_report(self, status):
        status(
            self.label
            + (
                "   ·   English + Hebrew samples   ·   Both recognizers"
                if self.rows[0].language == "Auto"
                else "   ·   Hebrew samples and recognizer"
                if self.rows[0].language == "HE"
                else "   ·   English sample and recognizer"
            )
        )
        status("Stage   ·   Budget   ·   Median   ·   Slowest")
        for k, budget in self.rows[0].budgets.items():
            values = [dict(r.stages)[k] for r in self.rows if k in dict(r.stages)]
            if not values:
                status(f"{STAGES[k][0]}   ·   {budget} ms   ·   Included in wait for first text")
                continue
            status(
                f"{STAGES[k][0]}   ·   {budget} ms   ·   {amount(statistics.median(values), budget)}   ·   {amount(max(values), budget)}"
            )
        if self.rows[0].profile == "e5_scroll":
            total = [dict(r.extra)["inference_total"] for r in self.rows]
            overlap = [dict(r.extra)["inference_overlap"] for r in self.rows]
            status(
                f"Full E5 computation   ·   Median {amount(statistics.median(total))}   ·   Median overlap {amount(statistics.median(overlap))}"
            )
        if self.inference:
            http = [dict(r.extra)["body"] for r in self.rows]
            status(
                f"Model request   ·   First {amount(http[0])}   ·   Median {amount(statistics.median(http))}   ·   Slowest {amount(max(http))}"
            )
        for lang, values in self.by_language.items():
            status(f"{lang}   ·   {self.describe(values)}")
        status(
            "Fixed commands only. Each verified scroll required the expected recognition and test-window "
            "repaint. Timing starts at the end of speech. Excludes microphone, monitor refresh and remote session."
        )
        status(("SPEED MET   " if self.passed else "SPEED MISSED   ") + self.label + "   ·   " + self.summary)


@contextmanager
def model_session(server, stop, post, status, engine="e5"):
    """Warm the authorized model session once, separately measured. No cached actions."""
    if server is None:
        if engine == "direct":
            yield None
            return
        if engine != "e5":
            raise UserError("Unknown benchmark model.")
        from .matching import router

        meter = Timeline("warm_" + engine, "local_ai", post)
        model = None
        try:
            status(f"Preparing {engine.upper()} on this CPU. A separate scroll-up request warms the model.")
            model = router()
            if stop.is_set() or model.propose("scroll up") != Command("scroll", "up"):
                raise UserError("The local model missed the scroll-up warm-up. No input sent.")
            meter.finish("response")
            status(
                f"Local model warm-up   ·   {amount(meter.result().full)}   ·   Recorded separately · Unscored"
            )
            yield None, model, meter.result()
        except BaseException:
            meter.finish("stopped" if stop.is_set() else "failed")
            raise
        return
    cfg, key = server
    if not cfg.url:
        raise UserError("Save your model in Connection to time the full path.")
    with asyncio.Runner() as runner:
        gateway = Gateway(cfg, key, timeout=15)
        runner.run(gateway.__aenter__())
        try:
            status("Timing a separate model warm-up using a generated scroll-up request…")
            first = runner.run(prime(gateway, stop, post))
            status(f"Model warm-up   ·   {amount(first.full)}   ·   Recorded separately · Unscored")
            yield runner, gateway, first
        finally:
            runner.run(gateway.__aexit__())


def verified_scroll(pad, index, stop, meter, session, *, hebrew=False):
    """Only called for a parsed scroll-down command. Never send transcripts or execute returned input."""
    try:
        if stop.is_set():
            raise UserError("Cancelled.")
        if session is not None:
            runner, gateway, _ = session
            meter.enter("route")
            # Canonical rendering of the recognized intent. Never send free-form microphone text.
            from .matching import resolve, scroll_query

            recognized = Command("scroll", "down")
            query = scroll_query(recognized, hebrew)
            if runner is None:
                meter.enter("local_ai")
                command = resolve(meter, gateway, recognized, query)
            else:
                command = runner.run(cancelled_call(propose(gateway, query, meter), stop))
            if command != Command("scroll", "down"):
                raise UserError("The model chose the wrong action. No scroll sent for this trial.")
        if stop.is_set():
            raise UserError("Cancelled.")
        meter.enter("check")
        return pad.scroll(meter, index, stop)
    except BaseException:
        meter.finish("stopped" if stop.is_set() else "failed")
        raise


def battery(stop, post, status, *, count=TRIALS, server=None, language="", engine="e5", fast_scroll=True):
    if stop.is_set():
        raise UserError("Cancelled.")
    if not fast_scroll and (engine != "direct" or server is not None):
        raise UserError("Standard scroll replay requires the direct local path.")
    runs = []
    if language not in ("", "he", "en"):
        raise UserError("Choose Hebrew, English or automatic language.")
    status("A temporary test window will scroll. Leave it open until the test ends.")
    with (
        model_session(server, stop, post, status, engine) as session,
        Target() as pad,
        replay_pool() as workers,
    ):
        for i in range(count):
            if stop.is_set():
                raise UserError("Cancelled.")
            hebrew = language == "he" or (not language and bool(i % 2))
            alternate = i % 2 if language == "he" else i % 4 == 3
            sample = ("scroll-he-2" if alternate else "scroll-he") if hebrew else "scroll-en"
            meter = replay(
                stop,
                post,
                lambda _: None,
                action=True,
                inference=session is not None,
                language=language,
                workers=workers,
                source=RUNTIME / "samples" / (sample + ".wav"),
                wake=True,
                profile="e5_scroll" if session and session[0] is None else None,
                fast_scroll=fast_scroll,
                local_model=session[1] if session and session[0] is None else None,
                sample="HE" if hebrew else "EN",
            )
            r = verified_scroll(pad, i, stop, meter, session, hebrew=hebrew)
            runs.append(r)
            status(f"{sample} · Scroll {i + 1}/{count}   ·   {amount(r.full, GOAL_MS, total=True)}")
        if session and session[0] and session[1].calls < count + 1:
            raise UserError("Incomplete model test. No end-to-end score recorded.")
        if session and session[0] and session[1].observed:
            status("The model reported reasoning. Its time is included.")
    if stop.is_set():
        raise UserError("Cancelled.")
    result = Speed(tuple(runs), session[2] if session else None)
    result.print_report(status)
    return result


def measure(stop, post, status, *, count=5):
    result = battery(stop, post, status, count=count)
    return f"Fast scroll · Audio → E5 → scroll paint   ·   {result.summary}\nBundled English and Hebrew recordings. Excludes microphone, display scan-out and RDP transport."


def live(
    stop, post, status, language, word, *, device=None, count=1, server=None, microphone=None, engine="e5"
):
    """One opt-in hands-free test session. A fixed scroll is the only permitted input."""
    from types import SimpleNamespace

    from .listener import listen
    from .voice_commands import WAKE_NAMES

    class Limit:
        deadline = None
        finished = False

        def is_set(self):
            return (
                self.finished
                or stop.is_set()
                or (self.deadline is not None and time.perf_counter() >= self.deadline)
            )

    limit = Limit()
    control = SimpleNamespace(
        setting=("hands", 0), word=word, stop=limit, count_all=True, microphone=microphone, fast_scroll=True
    )
    # No hooks or private desktop context. Only the sample receives a message.
    local = SimpleNamespace(stamp=lambda: None, held=lambda _: False)
    en, he = WAKE_NAMES[word]
    results = []
    finished = []
    issue = ""
    profile = "mic_model_scroll" if server else "live_test" if engine == "direct" else "mic_e5_scroll"

    def sample(row):
        from dataclasses import replace

        shown = replace(row, profile=profile)
        if not shown.active:
            finished.append(shown)
        post(shown)

    def prompt():
        status(
            f"Listening   ·   {len(results) + 1} of {count}   ·   Say “{en}, scroll down” or “{he}, גלול למטה”."
        )
        limit.deadline = time.perf_counter() + 15

    def notify(kind, value):
        nonlocal issue
        if kind == "ready":
            prompt()
        elif kind == "heard":
            value.meter.profile = profile
            if value.command == Command("scroll", "down"):
                # Discard frames received while the previous model request was in flight.
                if server:
                    control.listen_after = float("inf")
                    status(f"Waiting for model   ·   {len(results) + 1} of {count}")
                he_command = session is not None and any("א" <= char <= "ת" for char in value.text)
                results.append(
                    verified_scroll(pad, len(results), stop, value.meter, session, hebrew=he_command)
                )
                if server:
                    control.listen_after = time.perf_counter()
                limit.finished = len(results) >= count
                if not limit.finished:
                    prompt()
            elif value.command.kind in ("stop", "cancel"):
                value.meter.finish("stopped")
                issue = "Voice test stopped."
                limit.finished = True
            else:
                value.meter.finish("miss")
                status("Expected a scroll-down command. No input sent. Try again.")
        elif kind == "warning":
            status("Try again. Say the wake word and “scroll down” or “גלול למטה”.")

    status("Opening the local recognizer. Wait for the listening prompt.")
    with model_session(server, stop, post, status, engine=engine) as session, Target() as pad:
        if session and session[0] is None:
            control.local_model = session[1]
        listen(control, language, notify, sample, local, device=device)
    if len(results) != count:
        raise UserError(
            issue or f"Test timed out after {len(results)} of {count} scrolls. Check the microphone and retry."
        )
    from .timings import PROFILES

    label = PROFILES[profile][0]
    if count > 1 or len(finished) > 1:
        return f"{label}   ·   {statistics_for(finished, results[-1])}\nExcludes monitor refresh and RDP transport."
    result = results[-1]
    if result.estimated:
        return f"{label}   ·   About {amount(result.full)}. Mic delay estimated. Unscored."
    return (
        f"{label}   ·   {amount(result.full, GOAL_MS, total=True)}. Excludes monitor refresh and RDP transport."
    )
