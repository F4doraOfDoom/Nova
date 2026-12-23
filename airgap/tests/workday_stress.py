"""Stateful Windows voice journeys. Decoded phrases in, synthetic Win32 event records out."""

import ctypes
import json
import os
import random
import sys
import threading
import traceback
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start

start.prepare()
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QObject

from offline import desktop_voice as voice
from offline import launch, locator, settings, sight, timings
from offline import voice_win as win
from offline.listener import Heard, choose
from offline.mixed import draft_command
from offline.voice_commands import Box, Command

SEED = 0xD35C2026
PANELS = (Box(0, 0, 1537, 863), Box(-1920, -120, 1920, 1080), Box(0, -1440, 2560, 1440))
CHROME = Path("C:/Synthetic/Chrome/chrome.exe")
APPS = {
    1: "chrome.exe",
    2: "winword.exe",
    3: "excel.exe",
    4: "POWERPNT.EXE",
    5: "outlook.exe",
    6: "olk.exe",
    7: "Code.exe",
    8: "WindowsTerminal.exe",
    9: "WindowsTerminalPreview.exe",
    10: "claude.exe",
    11: "claude-code.exe",
    12: "opencode-desktop.exe",
    13: "ms-teams.exe",
    14: "notepad.exe",
}


def equal(actual, expected, context=""):
    if actual != expected:
        raise AssertionError(f"{context} expected {expected!r}, got {actual!r}")


def keys(hwnd, *code):
    """Independent expectation for a single chord, including reverse-order key releases."""
    return ("keys", hwnd, tuple(code), tuple(reversed(code)))


def units(hwnd, text):
    # A unit pair has one down and one up. A non-BMP character uses two pairs in one batch.
    return [("text", hwnd, ch.encode("utf-16-le")) for ch in text]


@dataclass
class Window:
    image: str
    title: str
    born: int = 1
    integrity: int | None = 0x2000
    visible: bool = True
    minimized: bool = False
    password: bool = False
    field: bytes = b"a1b2c3d4"
    multiline: bool = True


class Clock:
    """Run checks and dispatch one job at a time, with a controllable gap after approval."""

    def __init__(self):
        self.now = 100.0
        self.jobs = []

    def perf_counter(self):
        return self.now

    def Thread(self, *, target, daemon):
        return SimpleNamespace(start=lambda: self.jobs.append(target))

    def Event(self):
        event = threading.Event()

        def wait(seconds):
            self.now += seconds
            return event.is_set()

        event.wait = wait
        return event

    def flush(self):
        while self.jobs:
            self.jobs.pop(0)()


class GeneratedReader(sight.Reader):
    """Stub only detector/recognizer output. Keep normalization, confidence and uniqueness rules."""

    def __init__(self, desktop):
        self.desktop = desktop
        self.cache_lock = threading.Lock()
        self.cached = None

    def detect(self, image, limit):
        return self.desktop.ocr

    def read(self, image, boxes):
        return iter(boxes)


class FocusStream:
    """Stand in for the UIA helper pipes. The per-character protocol and session stay real."""

    def __init__(self, machine, hwnd):
        self.machine, self.hwnd = machine, hwnd
        self.stdin = SimpleNamespace(write=self.write, flush=self.flush, close=self.close_input)
        self.stdout = SimpleNamespace(readline=self.read, close=self.close_output)
        self.state = "ready"
        self.reads = 0
        self.killed = False

    def write(self, data):
        equal((self.state, data), ("ready", b"?"))
        self.state = "written"
        return 1

    def flush(self):
        equal(self.state, "written")
        self.state = "flushed"

    def read(self, limit):
        equal((self.state, limit), ("flushed", 516))
        self.state = "ready"
        self.reads += 1
        if self.killed:
            return b""
        if self.machine.stream_reply is not None:
            return self.machine.stream_reply
        return self.machine.windows[self.hwnd].field + b"\r\n"

    def kill(self):
        self.killed = True

    def close_input(self):
        equal(self.state, "ready")
        self.state = "closed"

    def wait(self, timeout):
        equal(self.state, "closed")
        self.state = "waited"
        return 0

    def close_output(self):
        equal(self.state, "waited")
        self.state = "done"


class Machine:
    """Win32 boundary for one simulated workday. No actual windows, desktop pixels or helper processes."""

    def __init__(self):
        self.clock = Clock()

    def reset(self, rng):
        self.clock.jobs.clear()
        self.clock.now = 100.0
        self.rng = rng
        self.windows = {n: Window(image, f"Document {n} · מסמך") for n, image in APPS.items()}
        self.front = 1
        self.monitors, self.roots = {}, {}
        self.cursor = (400, 440)
        self.cover = None
        self.surfaces = []
        self.processes = {}
        self.streams, self.timers = [], []
        self.stream_reply = None
        self.pressed = set()
        self.swapped = False
        self.refuse_focus = False
        self.refuse_move = False
        self.after_move = self.after_send = None
        self.accept_count = None
        self.saved = "https://portal.example.test/Daily"
        self.controls, self.queries, self.ocr = [], [], []
        self.reader = GeneratedReader(self)
        self.frame = b"generated"
        self.events = []
        self.typed = defaultdict(bytes)
        self.tab, self.tabs = 1, 5
        self.slide = self.sheet = 1
        self.forbidden = []
        self.turns = 0

    def deny(self, *args, **kwargs):
        self.forbidden.append("unexpected external call")
        raise AssertionError(self.forbidden[-1])

    def thread_id(self, hwnd, pid):
        if hwnd not in self.windows:
            return 0
        if pid is not None:
            pid._obj.value = self.processes.get(hwnd, hwnd) + 1000000
        return hwnd

    def times(self, handle, created, *args):
        created._obj.dwLowDateTime = self.windows[handle].born
        return True

    def process_image(self, handle, flags, buf, length):
        buf.value = "C:/Synthetic/" + self.windows[handle].image
        return True

    def enum(self, visit, flags):
        for hwnd in self.windows:
            if not visit(hwnd, flags):
                return False
        return True

    def restore(self, hwnd, mode):
        self.events.append(("show", hwnd, mode))
        self.windows[hwnd].minimized = mode == 6
        return True

    def activate(self, hwnd):
        self.events.append(("focus", hwnd))
        if not self.refuse_focus:
            self.front = hwnd
        return not self.refuse_focus

    def monitor_info(self, number, info):
        box = PANELS[number - 1]
        area = info._obj.area
        area.left, area.top = box.x, box.y
        area.right, area.bottom = box.x + box.width, box.y + box.height
        return True

    def hit(self, point):
        if self.surfaces:
            return next((hwnd for area, hwnd in self.surfaces if area.contains(point)), 0)
        return self.cover or self.front

    def timer(self, delay, callback):
        equal(delay, 2.5)
        timer = threading.Timer(delay, callback)
        # Keep real Timer.cancel semantics without starting a background thread.
        timer.start = lambda: self.timers.append(timer)
        return timer

    def move(self, x, y):
        self.events.append(("move", x, y))
        if not self.refuse_move:
            self.cursor = (x, y)
            if self.after_move:
                self.after_move()
        return not self.refuse_move

    def helper(self, argv, **kwargs):
        # Simulate the protocol, including lookup ambiguity and inaccessible fields.
        self.queries.append((argv[1:], kwargs.get("input")))
        if argv[1] == "--nova-check-focus":
            window = self.windows[int(argv[2]) - 1000000]
            if argv[-1] == "multiline" and not window.multiline:
                return SimpleNamespace(returncode=5, stdout=b"")
            data = window.field
            return SimpleNamespace(returncode=0, stdout=data)
        if argv[1] == "--nova-find-label" and int(argv[2]) == self.front:
            labels = kwargs["input"].decode().splitlines()
            qualified = labels[0].startswith("@role:")
            if qualified:
                equal(labels.pop(0), "@role:button")
            hits = [box for name, box in self.controls if name in labels]
            data = (
                " ".join(map(str, hits[0])).encode() + b" 0000002a00000007" + b"00000000" * 16
                if len(hits) == 1
                else b""
            )
            return SimpleNamespace(returncode=0 if data else 6 if hits or qualified else 5, stdout=data)
        self.deny()

    def popen(self, argv, **kwargs):
        if argv[1] == "--nova-check-focus" and argv[-1] == "stream":
            stream = FocusStream(self, int(argv[2]) - 1000000)
            self.streams.append(stream)
            return stream
        self.events.append(("launch", *argv, kwargs["shell"]))

    def capture(self, area):
        self.queries.append(("capture", area))
        return SimpleNamespace(
            size=(area.right - area.left, area.bottom - area.top),
            tobytes=lambda: self.frame,
            crop=lambda rect: SimpleNamespace(tobytes=lambda: self.frame),
        )

    def send(self, count, array, size):
        """Decode Nova's actual INPUT ctypes array. Reject unexpected keys, order or mouse flags."""
        equal(size, 40)
        equal(count, len(array))
        hwnd = self.front
        if array[0].type == 0:
            equal([event.type for event in array], [0] * count)
            mouse = tuple((e.value.m.flags, ctypes.c_int32(e.value.m.data).value) for e in array)
            self.events.append(("mouse", self.hit(self.cursor), self.cursor, mouse))
        else:
            equal([event.type for event in array], [1] * count)
            events = [e.value.k for e in array]
            if events[0].flags & 4:
                raw = b""
                for i in range(0, count, 2):
                    down, up = events[i : i + 2]
                    equal((down.vk, down.flags, up.vk, up.flags, up.scan), (0, 4, 0, 6, down.scan))
                    raw += down.scan.to_bytes(2, "little")
                self.events.append(("text", hwnd, raw))
                self.typed[hwnd] += raw
            else:
                for event in events:
                    equal(event.scan, 0)
                    equal(event.flags & ~2, int(event.vk in {33, 34, 35, 36, 37, 38, 39, 40, 91}))
                downs = tuple(e.vk for e in events if not e.flags & 2)
                ups = tuple(e.vk for e in events if e.flags & 2)
                equal(tuple(e.vk for e in events), downs + ups)
                self.events.append(("keys", hwnd, downs, ups))
                if self.accept_count is None:
                    self.apply_keys(hwnd, downs)
        if self.after_send:
            self.after_send()
        accepted, self.accept_count = self.accept_count, None
        return count if accepted is None else accepted

    def apply_keys(self, hwnd, downs):
        if hwnd == 1:
            if downs == (17, 84):
                self.tabs += 1
                self.tab = self.tabs
            elif downs == (17, 87):
                self.tabs -= 1
                self.tab = min(self.tab, self.tabs)
            elif downs == (17, 9):
                self.tab = self.tab % self.tabs + 1
            elif downs == (17, 16, 9):
                self.tab = (self.tab - 2) % self.tabs + 1
            elif len(downs) == 2 and downs[0] == 17 and 49 <= downs[1] <= 57:
                self.tab = self.tabs if downs[1] == 57 else min(downs[1] - 48, self.tabs)
        if hwnd == 3:
            self.sheet += {(17, 34): 1, (17, 33): -1}.get(downs, 0)
        if hwnd == 4:
            self.slide += {(34,): 1, (33,): -1}.get(downs, 0)

    @contextmanager
    def isolated(self):
        # Deny every native function first, then allow only explicit synthetic responses.
        with ExitStack() as stack:
            for module in (win, locator):
                native = {k: self.deny for k, v in vars(module).items() if isinstance(v, ctypes._CFuncPtr)}
                stack.enter_context(patch.multiple(module, **native))
            stack.enter_context(
                patch.multiple(
                    win,
                    get_thread=self.thread_id,
                    open_proc=lambda access, inherit, pid: pid - 1000000,
                    close=lambda handle: True,
                    proc_times=self.times,
                    process_image=self.process_image,
                    integrity=lambda handle: self.windows[handle].integrity,
                    own_integrity=lambda: 0x2000,
                    enum_proc=lambda visit: visit,
                    enum=self.enum,
                    get_style=lambda hwnd, kind: 0,
                    get_parent=lambda hwnd, kind: self.roots.get(hwnd, hwnd),
                    window_monitor=lambda hwnd, flags: self.monitors.get(hwnd, 1),
                    monitor_info=self.monitor_info,
                    label=lambda hwnd: self.windows[hwnd].title,
                    password=lambda hwnd: self.windows[hwnd].password,
                    visible=lambda hwnd: self.windows[hwnd].visible,
                    front=lambda: self.front,
                    focus=lambda: self.front,
                    pointer=lambda: self.cursor,
                    held=lambda key: key in self.pressed,
                    window_at=self.hit,
                    is_minimized=lambda hwnd: self.windows[hwnd].minimized,
                    activate=self.activate,
                    restore=self.restore,
                    move_mouse=self.move,
                    send=self.send,
                    metrics=lambda key: int(self.swapped),
                    screen_rect=lambda screen: screen,
                    threading=SimpleNamespace(Timer=self.timer, Event=threading.Event),
                    time=self.clock,
                )
            )
            stack.enter_context(
                patch.multiple(
                    locator,
                    area_for=lambda target: sight.Region(-1920, -1440, 2560, 1080),
                    capture=self.capture,
                    reader=lambda: self.reader,
                )
            )
            stack.enter_context(
                patch.multiple(launch, program=lambda kind: CHROME, saved_site=lambda: self.saved)
            )
            stack.enter_context(
                patch.multiple(
                    voice,
                    threading=self.clock,
                    time=self.clock,
                    displays=lambda: PANELS,
                    layout_stamp=lambda: PANELS,
                    Assistant=self.deny,
                    listen=self.deny,
                    secrets=SimpleNamespace(choice=lambda choices: self.rng.choice(choices)),
                )
            )
            stack.enter_context(patch.object(timings, "time", self.clock))
            stack.enter_context(patch.multiple("subprocess", run=self.helper, Popen=self.popen))
            stack.enter_context(patch.multiple("socket", socket=self.deny, getaddrinfo=self.deny))
            stack.enter_context(patch("offline.voice.record", self.deny))
            yield


class Workday(voice.Desktop):
    """Keep the Desktop controller, replace Qt surfaces with synchronous paint acknowledgements."""

    def __init__(self, pc, mode, word):
        QObject.__init__(self)
        self.pc, self.win = pc, win
        self.replies = SimpleNamespace(stop=None, say=lambda *args, **kwargs: None)
        self.last_action = None
        self.mode = mode
        self.active = voice.Session((mode, 0), word)
        self.ready = True
        self.quick = self.quick_tabs = self.local_sight = False
        self.assistant = self.pending = self.painted = self.checking = self.asking = None
        self.action_cancel = self.executing = self.grid = None
        self.history, self.windows, self.items, self.markers = [], [], [], []
        self.remembered = {}
        self.topology, self.area, self.screen = PANELS, PANELS[0], PANELS[0]
        self.wake = SimpleNamespace(currentData=lambda: word)
        self.monitor_box = SimpleNamespace(setCurrentIndex=lambda i: equal(PANELS[i], self.screen))
        self.overlay = SimpleNamespace(hide=lambda: None)
        self.bar = SimpleNamespace(reject=SimpleNamespace(hide=lambda: None), keep_clear=lambda *_: None)
        self.report = lambda kind, value: self.receive(self.active, kind, value)
        self.status = ""
        self.deferred = None

    def paint(self, painted=None):
        if painted:
            painted()

    def message(self, text, painted=None):
        self.status = text
        if painted and self.deferred is not None:
            self.deferred.append(painted)
        elif painted:
            painted()

    def say(self, phrase, outcome, *effects, before_worker=None, began=None, issue="", generation=None):
        m = self.pc
        m.turns += 1
        m.clock.now += 0.1
        prefix = self.words[int("א" <= phrase[0] <= "ת")] + ", " if self.mode == "hands" else ""
        cmd, awake, text = choose([prefix + phrase], self.mode == "hands", self.active.word)
        if self.active.drafts and awake:
            cmd = draft_command(
                cmd, [prefix + phrase], self.mode == "hands", self.active.word, self.active.terms
            )
        if cmd is None:
            raise AssertionError(f"Unrecognized phrase {phrase!r}")
        meter = timings.Timeline(self.mode, "route")
        gen = self.active.setting[1] if generation is None else generation
        turn = Heard(cmd, win.stamp(), meter, awake, gen, text, began)
        offset = len(m.events)
        self.receive(self.active, "heard", turn)
        if before_worker:
            equal(len(m.clock.jobs), 1, "scheduled work")
            before_worker()
        m.clock.flush()
        equal(m.events[offset:], list(effects), phrase)
        equal(meter.outcome, outcome, f"{phrase}: {self.status}")
        equal((self.executing, self.checking, self.asking), (None, None, None))
        if issue and issue.casefold() not in self.status.casefold():
            raise AssertionError((phrase, issue, self.status))
        return meter

    def preview(self, phrase, command, target=None):
        meter = self.say(phrase, "proposal")
        p = self.pending
        equal(p.meter, meter)
        equal(p.plan.command, command, phrase)
        hwnd = self.pc.front if target is None else target
        equal(p.plan.target, win.identify(hwnd))
        equal(p.plan.display, self.pc.windows[hwnd].title)
        for detail in (p.plan.display, "Confirm " + p.digit, "אשר " + p.digit):
            equal(detail.casefold() in self.status.casefold(), True, self.status)
        if command.kind in {"type", "link", "site", "label", "locate"}:
            equal(command.value in self.status, True, self.status)
        return p

    def confirm(self, outcome, *effects, **changes):
        p = self.pending
        phrase = self.pc.rng.choice(("אשר ", "confirm ")) + p.digit
        meter = self.say(phrase, outcome, *effects, **changes)
        equal(self.pending, None, "approval consumed")
        if outcome not in {"failed", "stopped"}:
            equal(meter.origin, p.meter.number, "approval linked to preview")

    def cancel(self):
        old = self.pending
        self.say(self.pc.rng.choice(("בטל", "cancel")), "feedback")
        equal(self.pending, None)
        self.say("confirm " + old.digit, "failed", issue="Approval cancelled")

    def switch_to(self, phrase, target, kind="app"):
        restore = [("show", target, 9)] if self.pc.windows[target].minimized else []
        events = [*restore, ("focus", target)]
        if self.quick:
            self.say(phrase, "switch", *events)
        else:
            self.say(phrase, "proposal")
            equal(self.pending.plan.command.kind, kind)
            equal(self.pending.plan.target.hwnd, target)
            self.confirm("switch", *events)
        equal(self.pc.front, target)
        equal(self.pc.windows[target].minimized, False)
        equal((self.windows, self.items, self.pending), ([], [], None))

    def shortcut(self, phrase, name, code, *, quick=False):
        event = keys(self.pc.front, *code)
        if quick:
            self.say(phrase, "sent", event)
            equal(self.pending, None)
        else:
            self.preview(phrase, Command("key", name))
            self.confirm("sent", event)

    def draft(self, text, verb="type"):
        hwnd = self.pc.front
        before = self.pc.typed.copy()
        self.preview(f'{verb} "{text}"', Command("type", text))
        self.confirm("sent", *units(hwnd, text))
        before[hwnd] = before.get(hwnd, b"") + text.encode("utf-16-le")
        equal(self.pc.typed, before, "only the reviewed field receives text")


# Hand-authored journeys exercise state carried between commands and overlapping app names.
def office(d):
    m = d.pc
    d.switch_to("עבור לוורד", 2)
    d.shortcut("new document", "new document", (17, 78))
    d.shortcut("הדגש טקסט", "bold", (17, 66))
    d.draft("תקציר Q4 — Review v2.0", "כתוב")
    d.shortcut("save", "save", (17, 83))
    d.say("next sheet", "failed", issue="another app")
    d.switch_to("switch to Excel", 3)
    d.shortcut("חוברת עבודה חדשה", "new workbook", (17, 78))
    d.shortcut("next worksheet", "next sheet", (17, 34))
    equal(m.sheet, 2)
    d.draft("Pipeline דצמבר 2026")
    d.shortcut("גיליון קודם", "previous sheet", (17, 33))
    equal(m.sheet, 1)
    m.windows[4].minimized = True
    d.switch_to("עבור למצגת", 4)
    d.shortcut("present from here", "present from here", (16, 116))
    d.shortcut("שקף הבא", "next slide", (34,))
    equal(m.slide, 2)
    d.shortcut("previous slide", "previous slide", (33,))
    equal(m.slide, 1)
    d.preview("מזער חלון", Command("key", "minimize"))
    d.confirm("minimized", ("show", 4, 6))
    equal(m.windows[4].minimized, True)
    d.say("switch to Outlook", "overlay")
    equal([i.hwnd for i, _ in d.windows], [5, 6])
    d.switch_to("window one", 5, "window")
    d.shortcut("כתוב מייל חדש", "new email", (17, 16, 77))
    d.draft("מייל חדש", "כתוב")
    d.draft("שלום Dana, see Q4.xlsx", "הקלד")
    d.say("עבור לדואר", "overlay")
    d.switch_to("חלון שתיים", 6, "window")
    d.say("כתוב מייל חדש", "failed", issue="another app")
    d.say("מייל חדש", "failed", issue="another app")
    d.shortcut("reply to message", "reply", (17, 82))
    d.preview("type Draft", Command("type", "Draft"))
    d.cancel()
    d.draft("תודה! Reply tomorrow.")
    equal(set(m.typed), {2, 3, 5, 6})


def coding(d):
    m = d.pc
    d.switch_to("switch to Visual Studio Code", 7)
    d.shortcut("quick open", "file picker", (17, 80))
    d.draft("docs/מדדים.md")
    d.shortcut("פתח פקודות", "palette", (17, 16, 80))
    d.shortcut("search in files", "project search", (17, 16, 70))
    d.shortcut("מעבר לשורה", "go to line", (17, 71))
    d.switch_to("switch to Claude Code", 11)
    d.draft("Review README בלי להריץ דבר", "dictate")
    d.switch_to("עבור לאופן קוד", 12)
    d.draft("סכם את diff #12 — draft only")
    d.switch_to("switch to Claude", 10)
    d.quick = True
    for i, (name, phrase) in enumerate(
        (("claude code", "remember window as Claude Code"), ("opencode", "זכור חלון אופן קוד")), 1
    ):
        d.say("switch to terminal", "overlay")
        equal([i.hwnd for i, _ in d.windows], [8, 9])
        d.switch_to("window " + str(i), 7 + i, "window")
        d.preview(phrase, Command("bind", name))
        d.confirm("feedback")
        equal(d.remembered[name], win.identify(7 + i))
    d.switch_to("עבור לקלוד קוד", 8)
    d.draft("Check build 42 בבקשה", "טיוטה")
    d.switch_to("switch to OpenCode", 9)
    d.draft("כתוב test for release 🚀")
    d.preview("pin window as Claude Code", Command("bind", "claude code"))
    d.cancel()
    d.switch_to("switch to Claude Code", 8)
    m.windows[9].born += 1
    d.say("switch to OpenCode", "failed", issue="remembered window closed")
    equal("opencode" in d.remembered, False)
    d.switch_to("switch to OpenCode", 12)
    equal(set(m.typed), {7, 8, 9, 11, 12})


def aliases(d, terminal, reference, interruption, quick):
    m = d.pc
    m.front = terminal
    d.quick = quick
    alias, phrase = reference
    d.preview(phrase, Command("bind", alias))
    if interruption == "replace":
        m.windows[terminal].born += 1
        d.confirm("failed", issue="target changed")
    elif interruption == "focus":
        m.front = 14
        d.confirm("failed", issue="target changed")
        m.front = terminal
    elif interruption == "cancel":
        d.cancel()
    elif interruption == "permission":
        m.windows[terminal].integrity = 0x3000
        d.confirm("failed", issue="target changed")
        m.windows[terminal].integrity = 0x2000
    equal(d.remembered, {})
    equal(m.events, [])
    d.preview(phrase, Command("bind", alias))
    d.confirm("feedback")
    equal(d.remembered, {alias: win.identify(terminal)})
    d.switch_to("switch to Word", 2)
    d.switch_to("switch to " + alias, terminal)
    d.draft("Review בלבד, ללא הפעלה")
    equal(set(m.typed), {terminal})


def browser(d):
    m = d.pc
    d.quick_tabs = True
    d.shortcut("תפתח לשונית חדשה", "new tab", (17, 84), quick=True)
    equal((m.tabs, m.tab), (6, 6))
    d.shortcut("next tab", "next tab", (17, 9), quick=True)
    equal(m.tab, 1)
    d.shortcut("טאב קודם", "previous tab", (17, 16, 9), quick=True)
    equal(m.tab, 6)
    d.shortcut("switch to tab three", "tab 3", (17, 51), quick=True)
    equal(m.tab, 3)
    d.shortcut("שורת הכתובת", "address bar", (17, 76), quick=True)
    d.draft("https://reports.example.test/CaseSensitive")
    d.shortcut("last tab", "tab 9", (17, 57), quick=True)
    d.shortcut("close this tab", "close tab", (17, 87))
    equal((m.tabs, m.tab), (5, 5))
    d.preview("open my website", Command("site", m.saved))
    m.saved = "https://changed.example.test/"
    d.confirm("failed", issue="shortcut changed")
    for phrase, cmd, address in [
        ("פתח אתר בכרום", Command("site", m.saved), m.saved),
        ("open chrome", Command("chrome"), "about:blank"),
        ("open Docs dot Test in Chrome", Command("link", "https://docs.test"), "https://docs.test"),
        ("visit https://docs.test/Q4", Command("link", "https://docs.test/Q4"), "https://docs.test/Q4"),
    ]:
        d.preview(phrase, cmd)
        d.confirm("launch", ("launch", str(CHROME), address, False))
    for address in ("https://docs.test/path?q=A", "https://docs.test/#A", "https://name@docs.test"):
        d.say("open " + address, "failed")
    d.switch_to("switch to Word", 2)
    d.say("new tab", "failed", issue="browser")
    d.say("address bar", "failed", issue="browser")
    d.say("ask for the next tab", "failed", issue="requests are off")


# The allowlists and keystrokes below are expectations, deliberately independent of workplace.py.
SHORTCUT_CASES = (
    ("bold", "הדגש", (17, 66), (2, 3, 4)),
    ("italic", "כתב נטוי", (17, 73), (2, 3, 4)),
    ("new document", "מסמך חדש", (17, 78), (2,)),
    ("new workbook", "קובץ אקסל חדש", (17, 78), (3,)),
    ("next sheet", "גיליון הבא", (17, 34), (3,)),
    ("previous sheet", "גליון קודם", (17, 33), (3,)),
    ("start slides", "התחל מצגת", (116,), (4,)),
    ("present from here", "הצג מכאן", (16, 116), (4,)),
    ("next slide", "השקף הבא", (34,), (4,)),
    ("previous slide", "השקף הקודם", (33,), (4,)),
    ("new email", "כתוב מייל חדש", (17, 16, 77), (5,)),
    ("reply", "השב למייל", (17, 82), (5, 6)),
    ("file picker", "חפש קובץ", (17, 80), (7,)),
    ("palette", "לוח פקודות", (17, 16, 80), (7,)),
    ("project search", "חפש בפרויקט", (17, 16, 70), (7,)),
    ("go to line", "עבור לשורה", (17, 71), (7,)),
    ("new tab", "פתח טאב חדש", (17, 84), (1,)),
    ("close tab", "סגור טאב", (17, 87), (1,)),
    ("reopen tab", "שחזר טאב", (17, 16, 84), (1,)),
    ("address bar", "שורת כתובת", (17, 76), (1,)),
    ("reload page", "רענן דף", (17, 82), (1,)),
    ("next tab", "טאב הבא", (17, 9), (1,)),
    ("previous tab", "טאב הקודם", (17, 16, 9), (1,)),
    ("zoom page in", "page zoom in", (17, 187), (1,)),
    ("zoom page out", "page zoom out", (17, 189), (1,)),
    ("reset zoom", "reset zoom", (17, 48), (1,)),
    *((f"tab {n}", f"לשונית {n}", (17, 48 + n), (1,)) for n in range(1, 9)),
    ("tab 9", "טאב אחרון", (17, 57), (1,)),
)


def shortcut_matrix(d, start_hwnd, index, instant):
    m = d.pc
    m.front = start_hwnd
    d.quick_tabs = d.quick = instant
    name, alias, code, permitted = SHORTCUT_CASES[index]
    phrase = m.rng.choice(("last tab" if name == "tab 9" else name, alias))
    if start_hwnd not in permitted:
        # A misleading title may never stand in for the process image.
        m.windows[start_hwnd].title = APPS[permitted[0]]
        d.say(phrase, "failed", issue="browser" if permitted == (1,) else "another app")
        equal(d.pending, None)
        target = m.rng.choice(permitted)
        d.say("הצג חלונות", "overlay")
        equal([item.hwnd for item, _ in d.windows], list(APPS))
        d.switch_to("window " + str(target), target, "window")
    else:
        d.say("help", "overlay")
    quick = instant and (
        name.startswith("tab ") or name in {"new tab", "next tab", "previous tab", "address bar"}
    )
    d.shortcut(phrase, name, code, quick=quick)
    equal(m.front in permitted, True)


def multiple_windows(d, app, name, change, instant):
    m = d.pc
    m.front = 14
    d.quick = instant
    m.windows[15] = Window(APPS[app], "Draft ב")
    m.windows[16] = Window(APPS[app], "Private", integrity=0x3000)
    m.windows[17] = Window(APPS[app], "Hidden", visible=False)
    m.windows[18] = Window(APPS[app], "Unknown", integrity=None)
    m.windows[14].title = name
    request = "switch to " + name
    d.say(request, "overlay")
    equal([i.hwnd for i, _ in d.windows], [app, 15])
    if change == "title":
        m.windows[15].title = "A different document"
    elif change == "reused":
        m.windows[15].born += 1
    elif change == "hidden":
        m.windows[15].visible = False
    elif change == "elevated":
        m.windows[15].integrity = 0x3000
    elif change == "index":
        d.say("window three", "failed", issue="listed number")
    if change not in {"index", "none"}:
        d.say("window two", "failed", issue="changed" if change == "title" else "available target")
    equal(m.front, 14)
    d.switch_to("חלון אחד", app, "window")
    m.windows[app].visible = m.windows[15].visible = False
    d.say(request, "failed", issue="current window list")


def approval_race(d, start_hwnd, action, change):
    m = d.pc
    m.front = start_hwnd
    if action in ("save", "paste") and start_hwnd in (8, 9):
        # Ctrl+S may suspend the terminal and paste can run a trailing newline.
        # Require refusal, then exercise the same race on the editor fixture.
        d.say("שמור קובץ" if action == "save" else "הדבק", "failed", issue="another app")
        equal(m.events, [])
        equal(d.pending, None)
        m.front = start_hwnd = 14
    w = m.windows[start_hwnd]
    phrase, command = {
        "type": ("הקלד שינוי V3", Command("type", "שינוי V3")),
        "paste": ("paste", Command("key", "paste")),
        "save": ("שמור קובץ", Command("key", "save")),
        "click": ("click here", Command("click")),
        "url": ("open my website", Command("site", m.saved)),
    }[action]
    p = d.preview(phrase, command)
    original = m.front
    other = 1 + start_hwnd % len(APPS)
    if change == "cancel":
        d.cancel()
    elif change == "digit":
        d.say("אשר 1", "failed", issue="Approval cancelled")
    elif change == "expired":
        m.clock.now = p.expires + 0.001
        d.confirm("failed", issue="Approval cancelled")
    elif change == "early":
        d.confirm("failed", began=p.meter.at - 0.02, issue="Approval cancelled")
    elif change == "foreground":
        m.front = other
        d.confirm("failed", issue="target changed")
    elif change == "old audio":
        d.cancel_pending()
        d.say("confirm " + p.digit, "stopped", generation=0)
    else:

        def interrupt():
            if change == "focus":
                m.front = other
            elif change == "pointer":
                m.cursor = (405, 490)
            elif change == "reused":
                w.born += 1
            elif change == "title":
                w.title = "Unreviewed"
            elif change == "permission":
                w.integrity = 0x3000
            elif change == "blocked":
                m.pressed.add(m.rng.choice((1, 2, 4, 16, 17, 18, 27, 91, 92)))
            elif change == "field":
                w.field = b"01234567"
            elif change == "password":
                w.password = True
            elif change == "covered":
                m.cover = other
            else:
                raise AssertionError(change)

        issue = {
            "blocked": "release",
            "field": "field changed",
            "password": "password",
            "covered": "under that point changed",
        }.get(change, "target changed")
        d.confirm("failed", before_worker=interrupt, issue=issue)
    equal(m.events, [], "no input after declined or stale confirmation")
    equal(m.front, other if change in {"focus", "foreground"} else original)
    d.say("confirm " + p.digit, "failed", issue="Approval cancelled")


def drafts(d, hwnd, damage, length):
    m = d.pc
    m.front = hwnd
    w = m.windows[hwnd]
    text = ("סיכום V2 🚀 " + "ABCא1 " * 30)[:length].rstrip()
    prompt = "type " + text
    if damage == "password":
        w.password = True
        d.say(prompt, "failed", issue="password")
        equal(m.queries, [])
        w.password = False
    elif damage == "unknown":
        w.field = b"unknown"
        d.say(prompt, "failed", issue="non-password")
        w.field = b"12345678"
    elif damage == "cancel":
        d.preview(prompt, Command("type", text))
        d.cancel()
    else:
        index = m.rng.randint(1, len(text) - 1)
        d.preview(prompt, Command("type", text))

        def interrupt():
            if len(m.events) == index:
                if damage == "focus":
                    m.front = 1 + hwnd % len(APPS)
                elif damage == "password mid-text":
                    w.password = True
                elif damage == "cancel mid-text":
                    d.action_cancel.set()
                elif damage == "document changed":
                    w.title += " (another file)"
                elif damage == "same-window field":
                    w.field = b"deadbeef"

        m.after_send = interrupt
        d.confirm("stopped" if damage == "cancel mid-text" else "failed", *units(hwnd, text[:index]))
        equal(m.typed, {hwnd: text[:index].encode("utf-16-le")})
        m.front, w.password, m.after_send = hwnd, False, None
    d.draft(text, m.rng.choice(("type", "טיוטה", "dictate", "כתוב", "תקליד")))
    equal(set(m.typed), {hwnd})
    for invalid in ("type " + "x" * 161, "type שלום\nEnter", "type draft\tSend"):
        equal(choose([invalid], False)[0], None)


def mixed_draft(d, hwnd, spoken, expected):
    m = d.pc
    m.front = hwnd
    d.active.drafts = True
    d.active.terms = (("מגדלור", "Lighthouse"),)
    d.preview(spoken, Command("type", expected))
    d.cancel()
    equal(m.events, [])
    d.preview(spoken, Command("type", expected))
    d.confirm("sent", *units(hwnd, expected))
    equal(m.typed, {hwnd: expected.encode("utf-16-le")})
    # Commands embedded in explicit text stay literal, even in a coding terminal or email.
    d.draft("confirm 7 ואז Enter", "כתוב")


def target_race(d, mode, condition):
    equal(d.mode, mode)
    m = d.pc
    m.front = 1
    if condition == "suffix":
        common = "Shared account title " * 20
        m.windows[1].title = common + "Alpha"
        d.say("close tab", "proposal")
        m.windows[1].title = common + "Beta"
        d.confirm("failed", issue="changed")
    elif condition == "child":
        with patch.object(win, "focus", return_value=8):
            d.say("copy", "failed", issue="focused control")
    elif condition == "single":
        m.front = 2
        m.windows[2].multiline = False
        d.say("שורה חדשה", "failed", issue="document")
        m.windows[2].multiline = True
        d.say("שורה חדשה", "proposal")
        m.windows[2].multiline = False
        d.confirm("failed", issue="document")
    else:
        m.front = 8
        d.say("תעשי redo", "failed", issue="another app")
    equal(m.events, [])


def guarded_edit(d, hwnd, name, vk):
    m = d.pc
    m.front = hwnd
    if name in {"copy", "paste", "undo", "redo"} and hwnd in {8, 9}:
        d.say(name, "failed")
        equal(d.pending, None)
        equal(m.events, [])
        d.switch_to("switch to Word", 2)
    if name == "new line" and hwnd not in {2, 14}:
        d.say("שורה חדשה", "failed")
        equal(d.pending, None)
        equal(m.events, [])
        d.switch_to("switch to Word", 2)
    window = m.windows[m.front]
    window.password = True
    d.say(name, "failed", issue="password")
    window.password = False
    d.preview(name, Command("key", name))
    window.field = b"deadbeef"
    d.confirm("failed", issue="field changed")
    d.shortcut(name, name, vk)


def center(panel, path):
    # Compute the expected cell independently from Box.part, including odd extents.
    x, y, w, h = panel.x, panel.y, panel.width, panel.height
    for digit in path:
        row, col = divmod(int(digit) - 1, 3)
        left, top = w * col // 3, h * row // 3
        x, y = x + left, y + top
        w, h = w * (col + 1) // 3 - left, h * (row + 1) // 3 - top
    return x + w // 2, y + h // 2


def click_event(m, point, kind):
    buttons = (8, 16) if m.swapped != (kind == "right") else (2, 4)
    return ("mouse", m.front, point, tuple((f, 0) for f in buttons) * (2 if kind == "double" else 1))


def grid(d, display, zoom, cell, kind):
    m = d.pc
    m.front = m.rng.choice(tuple(APPS))
    m.swapped = m.rng.choice((False, True))
    m.cursor = center(PANELS[display % 3], "7")
    d.say("תראי את הרשת על מסך " + str(display), "overlay")
    equal(d.screen, PANELS[display - 1])
    d.say("scroll down", "failed", issue="another display")
    d.say("zoom " + zoom, "overlay")
    point = center(PANELS[display - 1], zoom + cell)
    d.say("הזז " + cell, "pointer", ("move", *point))
    equal(m.cursor, point)
    sign = m.rng.choice((1, -1))
    d.say("scroll up" if sign == 1 else "גלול למטה", "sent", ("mouse", m.front, point, ((0x0800, 360 * sign),)))
    verb = {"click": "לחץ", "right": "right click", "double": "לחיצה כפולה"}[kind]
    p = d.preview(verb + " " + cell, Command(kind, cell))
    equal(p.plan.point, point)
    equal(f"Display {display}" in d.status, True)
    d.confirm("sent", ("move", *point), click_event(m, point, kind))
    equal((d.grid, d.history, m.cursor), (None, [], point))
    d.say("click " + cell, "failed", issue="button name")


def scroll_after_switch(d, source, destination, quick, up):
    """Switch the foreground app while the pointer stays over the previous app."""
    m = d.pc
    d.quick = quick
    m.monitors = {1: source, 2: destination}
    d.say("show grid on screen " + str(source), "overlay")
    old = center(PANELS[source - 1], "2")
    d.say("move two", "pointer", ("move", *old))
    m.cover = m.front
    d.switch_to("switch to Word", 2)
    equal((m.cursor, d.grid, d.screen), (old, None, PANELS[destination - 1]))
    phrase = "גלול למעלה" if up else "scroll down"
    d.say(phrase, "failed", issue="active window")
    equal((m.cursor, d.screen), (old, PANELS[destination - 1]))
    # No grid is pinned. The user moves the foreground app to the cursor's
    # display themselves. Follow it only after checking wheel ownership.
    m.cover = 2
    d.say(phrase, "sent", ("mouse", 2, old, ((0x0800, 360 if up else -360),)))
    equal((m.cursor, d.screen), (old, PANELS[source - 1]))
    d.say("screen " + str(destination), "feedback")
    equal(d.grid, None)
    # Retarget to a child of Word, and change only its root while dispatch is queued.
    d.say("show grid", "overlay")
    new = center(PANELS[destination - 1], "5")
    m.cover = 15
    m.windows[15] = Window("winword.exe", "Child")
    m.roots[15] = 2
    m.windows[1].title = m.windows[2].title
    d.say("move five", "pointer", ("move", *new))
    d.say(phrase, "failed", before_worker=lambda: m.roots.update({15: 1}), issue="no longer owns")
    m.roots[15] = 2
    d.say(phrase, "sent", ("mouse", 15, new, ((0x0800, 360 if up else -360),)))
    equal((d.screen, m.front, m.cursor), (PANELS[destination - 1], 2, new))


def pointer_jitter(d, display, dx, dy, allowed):
    m = d.pc
    d.say("screen " + str(display), "feedback")
    equal(d.grid, None)
    home = center(PANELS[display - 1], "5")
    away = (home[0] + dx, home[1] + dy)
    m.cursor = home
    d.preview("type A", Command("type", "A"))
    m.cursor = away
    if allowed:
        d.confirm("sent", *units(m.front, "A"))
    else:
        d.confirm("failed", issue="target changed")
    # Even one pixel of movement invalidates pointer-relative clicks and wheel events.
    d.preview("click here", Command("click"))
    m.cursor = home
    d.confirm("failed", issue="target changed")
    d.say("scroll up", "failed", before_worker=lambda: setattr(m, "cursor", away), issue="target changed")
    equal(m.cursor, away)


def controls(d, display, text, english, kind, condition):
    m = d.pc
    d.local_sight = condition != "disabled"
    p = center(PANELS[display - 1], str(m.rng.randint(1, 9)) + "5")
    x, y = p
    cmd = Command(kind, text, role="button")
    phrase = ("לחץ על כפתור " if kind == "label" else "find button ") + text
    box = (x - 20, y - 10, x + 20, y + 10)
    m.controls = [(english, box), (english + " as", (12, 24, 60, 62))]
    if condition == "disabled":
        d.say(phrase, "failed", issue="Enable “Find buttons by name” on Desktop")
        equal(m.queries, [])
        d.local_sight = True
    elif condition == "duplicate":
        m.controls.append((text, (44, 77, 88, 99)))
        d.say(phrase, "failed", issue="unique")
        equal(len(m.queries), 1, "ambiguous Windows labels must not fall back to OCR")
        m.controls.pop()
    elif condition == "obscured":
        m.cover = 2
        d.say(phrase, "failed", issue="covered")
        m.cover = None
    elif condition.startswith("ocr"):
        m.controls = []
        local = sight.Region(box[0] + 1920, box[1] + 1440, box[2] + 1920, box[3] + 1440)
        m.ocr = [(english.upper(), 0.99, local)]
        # An exact role cannot be established from pixels alone.
        d.say(phrase, "failed", issue="unique")
        phrase = ("לחץ על " if kind == "label" else "locate ") + text
        cmd = Command(kind, text)
        if condition == "ocr duplicate":
            m.ocr.append((english, 0.97, sight.Region(4, 5, 60, 30)))
        if condition == "ocr low":
            m.ocr[0] = (english, 0.859, local)
        if condition == "ocr absent":
            m.ocr = [(english + " as", 1.0, local)]
        if condition in {"ocr duplicate", "ocr low", "ocr absent"}:
            d.say(phrase, "failed", issue="unique")
            m.ocr = [(english.upper(), 0.99, local)]
    pending = d.preview(phrase, cmd)
    equal((d.screen, pending.plan.point), (PANELS[display - 1], p))
    equal(pending.plan.evidence.source, "Local OCR · boxed text" if condition.startswith("ocr") else "Windows")
    if condition == "changed":
        m.controls[0] = (english, (x, y, x + 30, y + 30))
        d.confirm("failed", issue="label changed")
    elif condition == "ocr pixels":
        m.frame = b"changed"
        d.confirm("failed", issue="label changed")
    elif condition in ("hover swap", "ocr hover swap"):

        def swap():
            if condition == "hover swap":
                m.controls = [("delete", box)]
            else:
                m.frame = b"replaced"
                m.ocr = [("delete", 0.98, local)]

        m.after_move = swap
        d.confirm("failed", ("move", *p))
    elif condition == "covered after moving":
        m.after_move = lambda: setattr(m, "cover", 2)
        d.confirm("failed", ("move", *p), issue="under that point changed")
    elif kind == "label":
        d.confirm("sent", ("move", *p), click_event(m, p, "click"))
    else:
        d.confirm("pointer", ("move", *p))
    if m.events:
        equal(m.cursor, p)


def rejected_input(d):
    m = d.pc
    d.preview("new tab", Command("key", "new tab"))
    m.accept_count = 1
    d.confirm("failed", keys(1, 17, 84), ("keys", 1, (), (17,)), issue="blocked some input")
    equal(m.tabs, 5)
    m.refuse_focus = True
    d.say("switch to Word", "proposal")
    d.confirm("failed", ("focus", 2), issue="refused focus")
    equal(m.front, 1)
    m.refuse_move = True
    d.say("show grid", "overlay")
    p = center(PANELS[0], "3")
    d.say("move 3", "failed", ("move", *p), issue="could not move")
    equal(m.cursor, (400, 440))
    m.refuse_focus = m.refuse_move = False
    d.switch_to("switch to Word", 2)


def clean_preferences(d):
    """Model initial speech settings without opening a user profile or reading a saved URL."""
    cfg = settings.load(SimpleNamespace(exists=lambda: False))
    equal((cfg.wake, cfg.url), ("nova", ""))
    m = d.pc
    m.saved = ""
    d = Workday(m, "ptt", cfg.wake)
    d.active.drafts = True
    d.local_sight = True
    equal((d.quick, d.quick_tabs, d.local_sight, d.assistant, d.active.terms), (False, False, True, None, ()))
    d.say("open my website", "failed", issue="save a short address")
    d.say("ask for the next tab", "failed", issue="requests are off")
    m.controls = [("save", (180, 90, 254, 120))]
    d.preview("תלחצי על שמור", Command("label", "שמור"))
    d.cancel()
    d.preview("new tab", Command("key", "new tab"))
    d.cancel()
    d.preview("switch to Word", Command("app", "word"), 2)
    d.cancel()
    d.preview("אני בדרך הביתה", Command("type", "אני בדרך הביתה"))
    d.cancel()
    equal((m.events, d.pending), ([], None))


def chrome_pair(m):
    m.windows[15] = Window("chrome.exe", m.windows[1].title)
    m.processes[15] = 1
    first, second = win.identify(1), win.identify(15)
    equal((first.pid, first.created), (second.pid, second.created))
    equal((first.hwnd, second.hwnd), (1, 15))


def instant_race(d, phrase, interruption):
    m = d.pc
    chrome_pair(m)
    d.quick = d.quick_tabs = True
    if phrase == "move five":
        d.say("show grid", "overlay")

    def interrupt():
        if interruption == "focus":
            m.front = 15
        else:
            m.pressed.add(interruption)

    d.say(
        phrase,
        "failed",
        before_worker=interrupt,
        issue="target changed" if interruption == "focus" else "release",
    )
    equal((m.events, m.tabs, m.front), ([], 5, 15 if interruption == "focus" else 1))


def same_process_windows(d, instant):
    m = d.pc
    chrome_pair(m)
    m.front = 2
    d.quick = instant
    d.say("switch to Chrome", "overlay")
    equal([item.hwnd for item, _ in d.windows], [1, 15])
    d.switch_to("window two", 15, "window")
    d.preview("close tab", Command("key", "close tab"))
    m.front = 1
    d.confirm("failed", issue="target changed")
    equal(m.events, [("focus", 15)])


def crowded_desktop(d, instant):
    m = d.pc
    m.front = 2
    d.quick = instant
    for hwnd in range(15, 21):
        m.windows[hwnd] = Window("extra.exe", f"Other {hwnd}")
    m.windows[21] = Window("Code.exe", "Other workspace")
    d.say("show windows", "overlay")
    equal([item.hwnd for item, _ in d.windows], list(range(1, 21)))
    equal(len(d.items), 20)
    d.say("switch to VS Code", "overlay")
    equal([item.hwnd for item, _ in d.windows], [7, 21])
    equal((m.front, m.events), (2, []))
    d.switch_to("window two", 21, "window")
    for hwnd in range(22, 41):
        m.windows[hwnd] = Window("Code.exe", f"Workspace {hwnd}")
    d.say("switch to VS Code", "overlay")
    equal([item.hwnd for item, _ in d.windows], [7, *range(21, 40)])
    equal(len(d.items), 20)
    d.switch_to("window 20", 39, "window")


def point_race(d, display, change):
    m = d.pc
    chrome_pair(m)
    panel = PANELS[display - 1]
    d.say("show grid on screen " + str(display), "overlay")
    point = center(panel, "5")
    x, y = point
    # Frontmost rectangle wins. Two side-by-side Chrome windows share a PID and title.
    m.surfaces = [(Box(x, panel.y, panel.x + panel.width - x, panel.height), 15), (panel, 1)]
    equal((m.hit((x - 1, y)), m.hit(point), m.hit((x, panel.y - 1))), (1, 15, 0))
    m.cursor = (x - 1, y)
    d.say("scroll up", "sent", ("mouse", 1, m.cursor, ((0x0800, 360),)))
    m.cursor = point
    d.say("scroll up", "failed", issue="active window")
    m.cursor = (x - 1, y)
    p = d.preview("click five", Command("click", "5"), 15)
    equal(p.plan.point, point)

    def cover():
        m.surfaces.insert(0, (Box(x, y, 1, 1), 1))

    if change == "before":
        d.confirm("failed", before_worker=cover, issue="under that point changed")
    elif change == "after":
        m.after_move = cover
        d.confirm("failed", ("move", *point), issue="under that point changed")
    elif change == "resize":
        with patch.object(
            win, "screen_rect", return_value=Box(panel.x, panel.y, panel.width - 8, panel.height)
        ):
            d.confirm("failed", issue="target changed")
    elif change == "removed":
        # Keep the controller's stop path real while the simulated listener drains.
        d.done = False
        d.replies.cancel = d.bar.release = d.bar.hide = lambda: None
        d.state = SimpleNamespace(setText=lambda text: None)
        d.window = SimpleNamespace(footer=d.state, showNormal=lambda: None)
        d.start_button = SimpleNamespace(setEnabled=lambda enabled: equal(enabled, False))
        with patch.object(voice, "layout_stamp", return_value=tuple(a for a in PANELS if a != panel)):
            d.confirm("stopped")
        equal((d.ready, d.active.stop.is_set(), "layout changed" in d.alert), (False, True, True))
    else:
        d.confirm("sent", ("move", *point), ("mouse", 15, point, ((2, 0), (4, 0))))
    equal(m.events[0][0], "mouse")


def paint_race(d, change):
    m = d.pc
    d.deferred = []
    old = d.say("new tab", "pending")
    equal((len(d.deferred), old.active, d.pending.meter), (1, "paint", old))
    shown = d.deferred.pop()
    m.clock.now += 0.5
    if change == "early":
        d.confirm("failed", issue="Approval cancelled")
        shown()
    elif change == "cancel":
        d.cancel_pending()
        shown()
    elif change == "stale":
        new = d.say("close tab", "pending")
        shown()
        equal((d.painted, new.active, d.pending.meter), (new, "paint", new))
        d.confirm("failed", issue="Approval cancelled")
        d.deferred.pop()()
        equal(new.outcome, "stopped")
    else:
        shown()
        equal((old.active, old.outcome), ("", "proposal"))
        if change == "late audio":
            d.confirm("failed", began=old.at - 0.01, issue="Approval cancelled")
        else:
            d.confirm("sent", keys(1, 17, 84))
        return
    equal((old.outcome, d.painted, m.events), ("stopped", None, []))


def stream_race(d, damage):
    m = d.pc
    text = "Aשלום"
    d.preview("type " + text, Command("type", text))

    def change():
        if damage == "timeout":
            m.clock.now += 2.6
            m.timers[0].function()
            equal(m.streams[0].killed, True)
        elif damage == "field":
            m.windows[1].field = b"deadbeef"
        else:
            m.stream_reply = damage

    m.after_send = change
    d.confirm("failed", *units(1, "A"), issue="field changed" if damage == "field" else "could not verify")
    equal(
        (len(m.streams), m.streams[0].reads, m.streams[0].state), (1, 1 if damage == "timeout" else 2, "done")
    )
    equal(m.timers[0].finished.is_set(), True)
    m.stream_reply = m.after_send = None
    d.draft(text)
    equal((len(m.streams), m.streams[1].reads), (2, len(text)))


def scenarios(rng):
    for journey in (office, coding, browser, rejected_input):
        yield (journey,)
    cases = []
    for hwnd, index, instant in product(APPS, range(len(SHORTCUT_CASES)), (True, False)):
        cases.append((shortcut_matrix, hwnd, index, instant))
    apps = (
        (1, "Chrome"),
        (2, "Word"),
        (3, "Excel"),
        (4, "PowerPoint"),
        (7, "VS Code"),
        (10, "Claude"),
        (11, "Claude Code"),
        (12, "OpenCode"),
        (13, "Teams"),
    )
    for app, change, instant in product(
        apps, ("index", "title", "reused", "hidden", "elevated", "none"), (True, False)
    ):
        cases.append((multiple_windows, *app, change, instant))
    bindings = (
        ("claude code", "זכור חלון קלוד קוד"),
        ("claude", "pin window as Claude"),
        ("opencode", "remember this window as OpenCode"),
        ("terminal", "שמור חלון בשם טרמינל"),
    )
    for args in product((8, 9), bindings, ("replace", "focus", "cancel", "permission"), (True, False)):
        cases.append((aliases, *args))
    risks = (
        "cancel",
        "digit",
        "expired",
        "early",
        "foreground",
        "old audio",
        "focus",
        "pointer",
        "reused",
        "title",
        "permission",
        "blocked",
    )
    for hwnd, action in product(APPS, ("type", "paste", "save", "click", "url")):
        extra = {"type": ("field", "password"), "paste": ("field", "password"), "click": ("covered",)}
        cases.extend((approval_race, hwnd, action, risk) for risk in risks + extra.get(action, ()))
    problems = (
        "password",
        "unknown",
        "cancel",
        "focus",
        "password mid-text",
        "cancel mid-text",
        "same-window field",
    )
    for args in product(APPS, problems, (16, 48, 160)):
        cases.append((drafts, *args))
    utterances = (
        ("בבקשה סכם קוד ריוויו 27", "בבקשה סכם code review 27"),
        ("צריך לעדכן את מגדלור", "צריך לעדכן את Lighthouse"),
        ("שלום צוות קלוד קוד", "שלום צוות Claude Code"),
        ("נא לבדוק את אופן קוד", "נא לבדוק את OpenCode"),
        ("אני צריך דוח אקסל", "אני צריך דוח Excel"),
        ("אנחנו מכינים מצגת פאוור פוינט", "אנחנו מכינים מצגת PowerPoint"),
        ("בואו נסכם יוניט טסטים", "בואו נסכם unit tests"),
        ("בוקר טוב צוות VS Code", "בוקר טוב צוות VS Code"),
    )
    for hwnd, sample in product(APPS, utterances):
        cases.append((mixed_draft, hwnd, *sample))
    editing = (
        ("enter", (13,)),
        ("space", (32,)),
        ("delete", (46,)),
        ("backspace", (8,)),
        ("new line", (13,)),
        ("copy", (17, 67)),
        ("undo", (17, 90)),
        ("redo", (17, 89)),
        ("paste", (17, 86)),
    )
    for hwnd, key in product(APPS, editing):
        cases.append((guarded_edit, hwnd, *key))
    for args in product((1, 2, 3), "123456789", "123456789", ("click", "right", "double")):
        cases.append((grid, *args))
    for a, b, quick, up in product((1, 2, 3), (1, 2, 3), (False, True), (False, True)):
        cases.append((scroll_after_switch, a, b, quick, up))
    for display, offset in product((1, 2, 3), ((1, 0, True), (-3, 3, True), (0, -4, False))):
        cases.append((pointer_jitter, display, *offset))
    conditions = (
        "disabled",
        "duplicate",
        "obscured",
        "changed",
        "ocr",
        "ocr absent",
        "ocr duplicate",
        "ocr low",
        "ocr pixels",
    )
    labels = (("שמור", "save"), ("פתיחה", "open"), ("הגדרות", "settings"), ("continue", "continue"))
    for panel, label, kind in product((1, 2, 3), labels, ("label", "locate")):
        for condition in conditions + (
            ("covered after moving", "hover swap", "ocr hover swap") if kind == "label" else ()
        ):
            cases.append((controls, panel, *label, kind, condition))
    cases.extend(
        (target_race, mode, condition)
        for mode, condition in product(("ptt", "hands"), ("suffix", "child", "single", "terminal"))
    )
    rng.shuffle(cases)
    yield from cases

    # Append new cases after the original shuffle to preserve its seed and mode assignments.
    yield (clean_preferences,)
    cases = []
    for args in product(
        ("new tab", "next tab", "switch to Word", "scroll down", "move five"), ("focus", 1, 17, 91)
    ):
        cases.append((instant_race, *args))
    for instant in (True, False):
        cases.append((same_process_windows, instant))
    for args in product((1, 2, 3), ("before", "after", "resize", "removed", "success")):
        cases.append((point_race, *args))
    for change in ("early", "cancel", "stale", "late audio", "success"):
        cases.append((paint_race, change))
    for damage in ("timeout", "field", b"", b"a1b2c3d4", b"not-hex!\n"):
        cases.append((stream_race, damage))
    yield from cases
    for instant in (True, False):
        yield crowded_desktop, instant
    for hwnd in APPS:
        yield drafts, hwnd, "document changed", 48


def main():
    counts, failed = Counter(), Counter()
    failures = turns = 0
    randomizer = random.Random(SEED)
    m = Machine()
    with m.isolated():
        for journey, *params in scenarios(randomizer):
            counts[journey.__name__] += 1
            m.reset(random.Random(randomizer.getrandbits(64)))
            try:
                mode = m.rng.choice(("hands", "ptt"))
                d = Workday(
                    m, params[0] if journey is target_race else mode, m.rng.choice(("nova", "computer"))
                )
                journey(d, *params)
                equal(d.pending, None)
                equal(m.forbidden, [])
                equal(m.clock.jobs, [])
                equal(len(m.timers), len(m.streams))
                for stream, timer in zip(m.streams, m.timers, strict=True):
                    equal((stream.state, timer.finished.is_set()), ("done", True))
                equal(getattr(win._field, "enabled", False), False)
                equal(getattr(win._field, "process", None), None)
            except Exception:
                failures += 1
                failed[journey.__name__] += 1
                if failed[journey.__name__] <= 2:
                    print(f"Scenario {sum(counts.values())} {journey.__name__} {params!r}", flush=True)
                    traceback.print_exc()
            turns += m.turns
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            {
                "suite": "workday-state",
                "checks": sum(counts.values()),
                "failures": failures,
                "seed": SEED,
                "turns": turns,
                "scenarios": counts,
                "failed_scenarios": failed,
            }
        )
    )
    return int(failures != 0)


if __name__ == "__main__":
    sys.exit(main())
