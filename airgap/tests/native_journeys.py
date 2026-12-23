"""Opt-in real Windows input test. Read NATIVE-JOURNEYS.md before using --windows."""

import argparse
import ctypes as ct
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from ctypes import wintypes as w
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

TITLE = "Nova disposable input check"
FIRST = "Blue 42 שלום"
SECOND = "תודה Green 73"
SCRIPT = Path(__file__).absolute()
KEYS = {"start of text": (17, 36), "select to end of line": (16, 35), "end of text": (17, 35)}
WM_GETTEXT, EM_GETSEL, EM_GETFIRSTVISIBLELINE = 13, 0xB0, 0xCE


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def no_network(event, args):
    if event in {
        "socket.connect",
        "socket.bind",
        "socket.sendto",
        "socket.sendmsg",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.gethostbyaddr",
    }:
        raise RuntimeError("Network operation refused")


def fixture(win):
    """Only system window classes. No injected key handlers or test-specific responses."""
    require(sys.stdin.buffer.readline(32) == f"{os.getppid()}\n".encode(), "Missing parent handshake")

    # Parent death closes the pipe, even if the parent never reaches its cleanup.
    def monitor():
        sys.stdin.buffer.read(1)
        os._exit(0)

    threading.Thread(target=monitor, daemon=True).start()
    api = win.func
    dpi = api(win.u, "SetProcessDpiAwarenessContext", w.BOOL, w.HANDLE)
    require(dpi(-4), "Per-monitor V2 DPI awareness unavailable")
    create = api(
        win.u,
        "CreateWindowExW",
        w.HWND,
        w.DWORD,
        w.LPCWSTR,
        w.LPCWSTR,
        w.DWORD,
        ct.c_int,
        ct.c_int,
        ct.c_int,
        ct.c_int,
        w.HWND,
        w.HMENU,
        w.HINSTANCE,
        ct.c_void_p,
    )
    show = api(win.u, "ShowWindow", w.BOOL, w.HWND, ct.c_int)
    focus = api(win.u, "SetFocus", w.HWND, w.HWND)
    get = api(win.u, "GetMessageW", ct.c_int, ct.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
    translate = api(win.u, "TranslateMessage", w.BOOL, ct.POINTER(w.MSG))
    dispatch = api(win.u, "DispatchMessageW", w.LPARAM, ct.POINTER(w.MSG))
    root = create(0, "STATIC", TITLE, 0x82C00000, 60, 60, 640, 470, None, None, None, None)
    require(root, "Could not create test window")
    fields = []
    for index, y in enumerate((20, 86, 152)):
        # Child, visible, border. Single-line fields use auto-HScroll.
        # Final edit is multiline, read-only, vertical scroll, no custom message handler.
        flags = 0x50800000 | (0x00200844 if index == 2 else 0x80)
        value = "\r\n".join(f"Local line {n:03}" for n in range(160)) if index == 2 else ""
        handle = create(
            0, "EDIT", value, flags, 20, y, 560, 230 if index == 2 else 42, root, 101 + index, None, None
        )
        require(handle, "Could not create edit control")
        fields.append(handle)
    show(root, 5)
    focus(fields[0])
    print(json.dumps([root, *fields]), flush=True)
    msg = w.MSG()
    while get(ct.byref(msg), None, 0, 0) > 0:
        translate(ct.byref(msg))
        dispatch(ct.byref(msg))


@contextmanager
def owned_child():
    proc = subprocess.Popen(
        [sys.executable, "-I", "-B", "-u", str(SCRIPT), "--windows", "--fixture"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        proc.stdin.write(f"{os.getpid()}\n".encode())
        proc.stdin.flush()
        ready = queue.Queue()
        threading.Thread(target=lambda: ready.put(proc.stdout.readline(256)), daemon=True).start()
        raw = ready.get(timeout=15)
        require(raw.endswith(b"\n"), "Fixture never became ready")
        handles = json.loads(raw)
        require(
            isinstance(handles, list)
            and len(handles) == len(set(handles)) == 4
            and all(type(h) is int and h > 0 for h in handles),
            "Bad fixture handles",
        )
        yield proc, handles
    finally:
        proc.stdin.close()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
        proc.stdout.close()


def wait_for(test):
    end = time.monotonic() + 2
    while not test():
        require(time.monotonic() < end, "Expected control state did not appear")
        time.sleep(0.02)


def expected_batches(command):
    """Independent, closed list of permitted native events. No clipboard or system shortcuts."""
    kind, value = command.kind, command.value
    if kind == "type" and value in (FIRST, SECOND):
        return [[(1, 0, ord(ch), 4), (1, 0, ord(ch), 6)] for ch in value]
    if kind == "key" and value in KEYS:
        keys = KEYS[value]
        return [
            [(1, a, 0, int(a in (35, 36))) for a in keys]
            + [(1, a, 0, 2 | int(a in (35, 36))) for a in reversed(keys)]
        ]
    if kind == "click" and value == "5":
        return [[(0, 2, 0), (0, 4, 0)]]
    if kind == "scroll" and value in ("up", "down"):
        return [[(0, 0x800, 360 if value == "up" else -360)]]
    raise RuntimeError("Command outside the native test manifest")


def deliver(sender, packet_type, items, size, expected):
    """Only a verified batch reaches here. Release its outstanding downs on a short write."""
    n = len(expected)
    accepted = sender(n, items, size)
    if accepted == n:
        return accepted
    if 0 < accepted < n:
        # All approved batches are singleton wheels or symmetric down/up pairs
        # in reverse order. A prefix can leave exactly this suffix outstanding.
        # Do not consult foreground again for releases, or send an unmatched up.
        held = min(accepted, n - accepted)
        missed = 0
        for index in range(n - held, n):
            down = expected[n - 1 - index]
            up = expected[index]
            require(
                (down == (0, 2, 0) and up == (0, 4, 0))
                or (down[0] == 1 and not down[3] & 2 and up == (*down[:3], down[3] | 2)),
                "Invalid release mapping",
            )
            if sender(1, (packet_type * 1)(items[index]), size) != 1:
                missed += 1
        require(not missed, "Windows blocked cleanup. Release all keys and mouse buttons manually.")
    # The fixture owns the cleanup on this path. Raising prevents the
    # production caller from releasing the same prefix a second time.
    raise RuntimeError("Input batch was incomplete")


def verify_proposal(proposals, plan, meter, pending):
    require(
        len(proposals) == 1 and pending is not None and proposals[0] is pending, "Expected one approval prompt"
    )
    require(
        pending.plan is plan and pending.meter is meter and not meter.active and meter.outcome == "proposal",
        "Approval prompt is incomplete or unrelated",
    )
    require(pending.digit in tuple("35679"), "Unexpected approval digit")
    return pending.digit


def inert_backend():
    """Load the shipped Python implementation with no live Win32 entry points."""

    # An isolated packaged interpreter already resolves the release modules.
    # A plain source checkout can run the same exercise on another platform.
    if not sys.flags.isolated and (SCRIPT.parents[1] / "offline" / "voice_win.py").is_file():
        sys.path.insert(0, str(SCRIPT.parents[1]))
    require("offline.voice_win" not in sys.modules, "Requires a fresh test process")

    class InertDLL:
        def __init__(self, *args, **kwargs):
            pass

        def __getattr__(self, name):
            def denied(*args):
                raise AssertionError("Unexpected native operation " + name)

            return denied

    with (
        patch.object(ct, "WinDLL", InertDLL, create=True),
        patch.object(ct, "WINFUNCTYPE", ct.CFUNCTYPE, create=True),
        patch.object(w, "LONG", ct.c_int32),
        patch.object(w, "DWORD", ct.c_uint32),
    ):
        from offline import voice_win as win
    return win


def evidence(metadata, *, packaged=False):
    from offline import ROOT, VERSION

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    metadata.update(version=VERSION, suite_sha256=digest(SCRIPT))
    manifest = ROOT / "Info" / "files.sha256"
    launcher = ROOT / "Nova.exe"
    if packaged or (manifest.is_file() and launcher.is_file()):
        metadata.update(manifest_sha256=digest(manifest), executable_sha256=digest(launcher))


def inert_desktop():
    """Stub only dependencies outside dispatch. No QApplication, sound or requests."""
    stubs = {
        "PySide6.QtCore": SimpleNamespace(QObject=object, Qt=None, QTimer=None, Signal=lambda *a: None),
        "PySide6.QtWidgets": SimpleNamespace(QApplication=None, QLineEdit=None, QVBoxLayout=None, QWidget=None),
        "offline.glass": SimpleNamespace(Combo=None, Tick=None),
        "offline.intent": SimpleNamespace(Assistant=None),
        "offline.listener": SimpleNamespace(listen=None),
        "offline.overlay": SimpleNamespace(HELP=None, Bar=None, Display=None, modes=None),
        "offline.replies": SimpleNamespace(Replies=None),
    }
    with patch.dict(sys.modules, stubs):
        from offline.desktop_voice import Desktop
    return Desktop


def bind_dispatch(d, desktop):
    """Run the production worker and collect its terminal signal without a Qt event loop."""
    reports = queue.Queue()
    d.overlay = SimpleNamespace(hide=lambda: None)
    d.message = lambda text: None
    d.report = lambda kind, payload: reports.put((kind, payload))
    d.execute = desktop.execute.__get__(d)

    def finish(heard, plan, *, failed=False):
        require(d.executing is heard and d.last_action == plan.command, "Desktop did not start dispatch")
        try:
            kind, (completed, issue) = reports.get(timeout=12)
        except queue.Empty:
            d.action_cancel.set()
            raise RuntimeError("Desktop dispatch timed out") from None
        require(kind == "ran" and completed is heard and reports.empty(), "Unexpected dispatch report")
        require(
            bool(issue) == failed
            and not heard.meter.active
            and heard.meter.outcome == ("failed" if failed else "sent"),
            issue or "Unexpected dispatch outcome",
        )
        # Simulate the consumed completion signal before checking approval replay.
        d.executing = d.action_cancel = None
        return issue

    return finish


def worker_faults(win, chord):
    from offline import UserError
    from offline.timings import Timeline
    from offline.voice_commands import Command

    desktop = inert_desktop()

    def exercise(partial):
        s = Surface(win)
        if partial:
            s.returns = [1]
            s.after_send = lambda: setattr(s, "front", s.dialog)
        with s.mocks():
            plan = win.plan(Command("key", "start of text"), win.stamp())
            heard = SimpleNamespace(meter=Timeline("hands", "route"))
            d = SimpleNamespace(win=win, executing=None)
            finish = bind_dispatch(d, desktop)
            d.execute(heard, plan)
            issue = finish(heard, plan, failed=partial)
            if partial:
                require("blocked" in issue.lower(), "Wrong short-write error")
                require(s.writes == [chord, [chord[3]]], "Missing Ctrl release")
            else:
                require(s.writes == [chord], "Wrong desktop shortcut")

    def omit_release(items, *, pairs=False):
        # Match the real short-write error while stranding Ctrl in the inert sink.
        n = len(items)
        win.send(n, (win.Input * n)(*items), ct.sizeof(win.Input))
        raise UserError("Windows blocked some input. Check the target before retrying.")

    mutants = []
    for name, partial, mutation, expected in (
        (
            "desktop-no-op",
            False,
            patch.object(desktop, "execute", lambda *args: None),
            "Desktop did not start dispatch",
        ),
        ("omitted-ctrl-up", True, patch.object(win, "batch", omit_release), "Missing Ctrl release"),
    ):
        exercise(partial)
        with mutation:
            try:
                exercise(partial)
            except RuntimeError as exc:
                require(str(exc) == expected, "Unrelated mutation failure: " + str(exc))
                mutants.append(name)
            else:
                raise AssertionError("Undetected " + name)
    return mutants


class Surface:
    """One process, two roots and two edits with unrelated opaque handles."""

    root, dialog, first, second = 0x7040A, 0x110052, 0x508BC, 0x30042
    point = (305, 92)

    def __init__(self, win):
        self.win = win
        self.front = self.active = self.root
        self.focus = self.first
        self.parent = self.root
        self.capture = self.menu = None
        self.cursor = (210, 401)
        self.down = set()
        self.password = self.swapped = False
        self.field = b"0abe12fe"
        self.born = 47092415
        self.hit = self.second
        self.cancel = threading.Event()
        self.writes = []
        self.accepted = []
        self.moves = []
        self.returns = []
        self.after_title = self.after_move = self.after_send = lambda: None

    def gui(self, thread, pointer):
        info = pointer._obj
        info.active, info.focus = self.active, self.focus
        info.capture, info.menu = self.capture, self.menu
        return True

    def title(self, _):
        self.after_title()
        return "Same title"

    def move(self, x, y):
        self.cursor = x, y
        self.moves.append(self.cursor)
        self.after_move()
        return True

    def send(self, count, items, size):
        # Record every attempted write, including unsafe ones. Deliberately
        # no Target.dispatch preconditions or cleanup in this transport.
        require(count == len(items) and size == 40, "Invalid INPUT size")
        packets = []
        for event in items:
            if event.type == 1:
                k = event.value.k
                packets.append((1, k.vk, k.scan, k.flags))
            else:
                m = event.value.m
                packets.append((event.type, m.flags, ct.c_int32(m.data).value))
        self.writes.append(packets)
        self.after_send()
        return self.returns.pop(0) if self.returns else count

    def mocks(self):
        return patch.multiple(
            self.win,
            subprocess=SimpleNamespace(),  # Never spawn the UIA helper.
            front=lambda: self.front,
            get_thread=lambda hwnd, _: 4652,
            get_gui=self.gui,
            get_parent=lambda hwnd, mode: self.parent if hwnd in (self.first, self.second) else hwnd,
            pointer=lambda: self.cursor,
            window_at=lambda xy: self.hit,
            visible=lambda hwnd: True,
            identify=lambda hwnd: self.win.Identity(hwnd, 8216, self.born) if hwnd else None,
            title=self.title,
            executable=lambda target: "notepad.exe",
            field_id=lambda target, control=False: self.field,
            password=lambda hwnd: self.password,
            down=lambda vk: 0x8000 if vk in self.down else 0,
            metrics=lambda key: int(self.swapped),
            move_mouse=self.move,
            send=self.send,
        )

    def attempt(self, command, configure, *, pointer=False, mutant=None):
        from offline import UserError
        from offline.voice_commands import Command

        win = self.win
        with self.mocks():
            plan = win.plan(Command(*command), win.stamp(), self.point if pointer else None)
            configure(self)
            # Disable only the indicated production observation in a negative
            # control. The same injected fault must now reach the inert sink.
            replacements = {
                "focus": lambda: self.first,
                "held": lambda vk: False,
                "field_id": lambda target, control=False: b"0abe12fe",
                "password": lambda hwnd: False,
                "window_at": lambda xy: self.second,
            }
            with patch.multiple(win, **{mutant: replacements[mutant]}) if mutant else nullcontext():
                try:
                    win.execute(plan, self.cancel, lambda: self.accepted.append(True))
                except UserError as exc:
                    return str(exc)
        return ""


def dispatch_faults(win):
    checked = []
    mutants = []
    first = [(1, 0, ord("A"), 4), (1, 0, ord("A"), 6)]
    second = [(1, 0, ord("ב"), 4), (1, 0, ord("ב"), 6)]
    draft = ("type", "Aב")
    shortcut = ("key", "start of text")
    click = ("click", "5")

    def trial(name, command, configure, expected, *, error=True, moves=False, mutant=None):
        pointer = command[0] in ("click", "double", "right", "move")
        surface = Surface(win)
        reason = surface.attempt(command, configure, pointer=pointer)
        require(surface.writes == expected, f"{name} wrote {surface.writes!r}")
        require(surface.moves == ([surface.point] if moves else []), "Wrong movement on " + name)
        require(
            bool(reason) == error and surface.accepted == ([] if error else [True]), "Wrong status on " + name
        )
        checked.append(name)
        if mutant:
            changed = Surface(win)
            result = changed.attempt(command, configure, pointer=pointer, mutant=mutant)
            require(
                not result and changed.accepted == [True] and changed.writes != expected,
                "Undetected mutant " + name,
            )
            mutants.append(name)
        return reason

    def change(field, value, when=None):
        def configure(s):
            if when:
                setattr(s, when, lambda: setattr(s, field, value))
            else:
                setattr(s, field, value)

        return configure

    trial("same-hwnd-new-uia-element", draft, change("field", b"450ab901"), [], mutant="field_id")
    trial("typing", draft, lambda s: None, [first, second], error=False)
    for field, value in (
        ("focus", Surface.second),
        ("focus", None),
        ("active", Surface.dialog),
        ("parent", Surface.dialog),
        ("capture", Surface.second),
        ("menu", Surface.root),
        ("born", 47092418),
        ("down", {17}),
        ("field", b"42deaafe"),
        ("password", True),
    ):
        mutant = {"focus": "focus", "field": "field_id", "password": "password"}.get(field)
        trial(f"mid-text-{field}-{value}", draft, change(field, value, "after_send"), [first], mutant=mutant)
    trial("focus-during-title", shortcut, change("focus", Surface.second, "after_title"), [], mutant="focus")
    for key in (1, 2, 4, 5, 6, 16, 17, 18, 27, 91, 92):
        trial(
            f"late-held-{key}",
            shortcut,
            change("down", {key}, "after_title"),
            [],
            mutant="held" if key == 16 else None,
        )
    trial("covered", click, change("hit", Surface.first, "after_move"), [], moves=True, mutant="window_at")
    trial("drag", click, change("down", {1}, "after_move"), [], moves=True)
    for kind in ("click", "move"):
        trial(
            "stop-after-" + kind, (kind, "5"), lambda s: setattr(s, "after_move", s.cancel.set), [], moves=True
        )

    left, right = [(0, 2, 0), (0, 4, 0)], [(0, 8, 0), (0, 16, 0)]
    for kind, expected in (("click", right), ("right", left), ("double", right * 2)):
        trial("swapped-" + kind, (kind, "5"), change("swapped", True), [expected], error=False, moves=True)

    chord = [(1, 17, 0, 0), (1, 36, 0, 1), (1, 36, 0, 3), (1, 17, 0, 2)]
    emoji = [(1, 0, unit, flag) for unit in (0xD83D, 0xDE00) for flag in (4, 6)]
    for command, events, releases in (
        (shortcut, chord, ((), (3,), (2, 3), (3,))),
        (("double", "5"), left * 2, ((), (1,), (), (3,))),
        (("type", "😀"), emoji, ((), (1,), (), (3,))),
    ):
        for prefix, indices in enumerate(releases):

            def short(s, prefix=prefix):
                s.returns = [prefix]
                s.after_send = lambda: setattr(s, "front", s.dialog)

            trial(
                f"partial-{command[0]}-{prefix}",
                command,
                short,
                [events, *[[events[i]] for i in indices]],
                moves=command[0] == "double",
            )

    reason = trial("blocked-release", shortcut, change("returns", [2, 0, 1]), [chord, [chord[2]], [chord[3]]])
    require("release" in reason.lower() and "manually" in reason.lower(), "Missing blocked release warning")
    mutants.extend(worker_faults(win, chord))
    checked.extend(("desktop-shortcut", "desktop-partial-ctrl"))
    require(len(checked) == len(set(checked)) == 46 and len(set(mutants)) == 10, "Incomplete dispatch matrix")
    return dict(production_checks=len(checked), detected_mutants=mutants)


def mock_checks():
    """In-memory failure cases only. No Win32 imports or input."""
    passed = []

    def reject(fn):
        try:
            fn()
        except RuntimeError:
            return
        raise AssertionError("Expected the native guard to refuse")

    plan = object()
    meter = SimpleNamespace(active="", outcome="proposal")
    pending = SimpleNamespace(plan=plan, meter=meter, digit="7")
    require(verify_proposal([pending], plan, meter, pending) == "7", "Valid proposal failed")
    for prompts in ([], [pending, pending], [object()]):
        reject(lambda prompts=prompts: verify_proposal(prompts, plan, meter, pending))
    reject(lambda: verify_proposal([pending], object(), meter, pending))
    passed.append("missing-duplicate-or-replaced-proposal")
    for kind, value in (("key", "start of text"), ("type", FIRST), ("click", "5")):
        expected = expected_batches(SimpleNamespace(kind=kind, value=value))[0]
        n = len(expected)
        for prefix in range(n):
            calls = []

            def sender(count, items, size, log=calls, accepted=prefix):
                log.append(list(items))
                # The first call takes focus away. Only single releases may follow.
                return accepted if len(log) == 1 else count

            def partial(send=sender, batch=expected):
                deliver(send, ct.c_int, list(range(len(batch))), 40, batch)

            reject(partial)
            # Expected record indices written independently of the cleanup code.
            tails = {4: ([], [3], [2, 3], [3]), 2: ([], [1])}
            require(calls == [list(range(n)), *[[i] for i in tails[n][prefix]]], "Incorrect release sequence")
            passed.append(f"{kind}-partial-{prefix}")
    simulated_focus_loss()
    passed.append("lost-focus-cleanup")
    require(len(passed) == 10, "Incomplete guard checks")
    return passed


class Target:
    def __init__(self, win, proc, handles):
        self.win, self.proc = win, proc
        self.proposals = self.dispatches = 0
        self.root, self.first, self.second, self.lines = handles
        self.fields = handles[1:]
        self.identities = {h: win.identify(h) for h in handles}
        require(all(item and item.pid == proc.pid for item in self.identities.values()), "Wrong child PID")
        require(len({item.created for item in self.identities.values()}) == 1, "Different control owners")
        self.query = win.func(
            win.u,
            "SendMessageTimeoutW",
            w.LPARAM,
            w.HWND,
            w.UINT,
            w.WPARAM,
            w.LPARAM,
            w.UINT,
            w.UINT,
            ct.POINTER(ct.c_size_t),
        )
        self.rect = win.func(win.u, "GetWindowRect", w.BOOL, w.HWND, ct.POINTER(w.RECT))
        self.check(self.first)
        require(win.label(self.root) == TITLE, "Wrong fixture title")
        for hwnd in self.fields:
            require(win.label(hwnd, win.get_class).casefold() == "edit", "Unexpected control class")

    def check(self, focus=None):
        win = self.win
        require(self.proc.poll() is None and win.front() == self.root, "Fixture lost foreground")
        for hwnd, pinned in self.identities.items():
            require(
                win.identify(hwnd) == pinned and win.visible(hwnd) and win.get_parent(hwnd, 2) == self.root,
                "Fixture identity changed",
            )
        active = win.focus()
        require(active in self.fields and (focus is None or focus == active), "Unexpected focus")
        require(win.front() == self.root, "Foreground changed during inspection")
        return active

    def read(self, hwnd, message=WM_GETTEXT):
        self.check()
        require(
            hwnd in self.fields and message in (WM_GETTEXT, EM_GETSEL, EM_GETFIRSTVISIBLELINE),
            "Refusing non-fixture read",
        )
        data = ct.create_unicode_buffer(256)
        result = ct.c_size_t()
        args = (len(data), ct.addressof(data)) if message == WM_GETTEXT else (0, 0)
        require(self.query(hwnd, message, *args, 0x23, 750, ct.byref(result)), "Window read timed out")
        self.check()
        if message == WM_GETTEXT:
            return data.value
        if message == EM_GETSEL:
            return result.value & 65535, (result.value >> 16) & 65535
        return result.value

    def center(self, hwnd):
        self.check()
        require(hwnd in self.fields, "Not a fixture control")
        r = w.RECT()
        require(self.rect(hwnd, ct.byref(r)), "Control has no geometry")
        from offline.voice_commands import Box

        # The fixture supplies a bounded grid for each child, never the whole display.
        point = Box(r.left, r.top, r.right - r.left, r.bottom - r.top).part("5").center()
        require(self.win.window_at(point) == hwnd, "Target is covered")
        return point

    def dispatch(self, plan, cancel, accepted):
        win = self.win
        focused = plan.origin[1]
        hwnd = plan.target.hwnd
        require(hwnd in self.fields and plan.target == self.identities[hwnd], "Unapproved destination")
        require(plan.origin[0] == self.root and focused in self.fields, "Invalid source")
        require(
            (plan.point is None and hwnd == focused)
            or (plan.point is not None and plan.point == self.center(hwnd)),
            "Wrong destination",
        )
        batches = expected_batches(plan.command)
        native_send, native_move = win.send, win.move_mouse

        def hands_off():
            require(
                not any(win.held(k) for k in (1, 2, 4, 5, 6, 16, 17, 18, 27, 91, 92)), "Physical input active"
            )
            require(win.front() == self.root and win.focus() == focused, "Foreground changed before input")

        def verified_move(x, y):
            self.check(focused)
            require(
                plan.command.kind == "click" and (x, y) == plan.point == self.center(hwnd),
                "Unsafe pointer move",
            )
            hands_off()
            return native_move(x, y)

        def verified_send(n, items, size):
            actual = []
            for entry in items:
                if entry.type == 1:
                    k = entry.value.k
                    actual.append((1, k.vk, k.scan, k.flags))
                else:
                    m = entry.value.m
                    require(entry.type == 0 and m.x == m.y == 0, "Unexpected native event")
                    actual.append((0, m.flags, ct.c_int32(m.data).value))
            expected = batches.pop(0) if batches else None
            require(actual == expected and n == len(actual) and size == 40, "Unexpected input batch")
            self.check(focused)
            if plan.point:
                require(win.pointer() == plan.point == self.center(hwnd), "Pointer target changed")
            hands_off()
            return deliver(native_send, win.Input, items, size, expected)

        self.check(focused)
        with patch.object(win, "send", verified_send), patch.object(win, "move_mouse", verified_move):
            win.execute(plan, cancel, accepted)
        require(not batches, "Incomplete input")
        self.check()


def simulated_focus_loss():
    """Drive the actual wrapper with inert integer packets and a fake foreground."""

    class Packet(ct.Structure):
        _fields_ = [("vk", ct.c_uint32), ("flags", ct.c_uint32), ("reserved", ct.c_byte * 32)]
        type = 1
        scan = 0

        @property
        def value(self):
            return SimpleNamespace(k=self)

    calls = []
    foreground = [1]

    def sender(n, items, size):
        calls.append([(item.vk, item.flags) for item in items])
        foreground[0] = 99
        return 1

    def check(focus=None):
        require(foreground[0] == 1, "Foreground changed")

    def execute(plan, cancel, accepted):
        packets = (Packet * 4)(Packet(17, 0), Packet(36, 1), Packet(36, 3), Packet(17, 2))
        win.send(4, packets, 40)

    win = SimpleNamespace(
        Input=Packet,
        send=sender,
        move_mouse=None,
        execute=execute,
        front=lambda: foreground[0],
        focus=lambda: 2,
        held=lambda key: False,
    )
    plan = SimpleNamespace(
        command=SimpleNamespace(kind="key", value="start of text"),
        origin=(1, 2, None),
        target=SimpleNamespace(hwnd=2),
        point=None,
    )
    fake = SimpleNamespace(win=win, fields=[2], identities={2: plan.target}, root=1, check=check)
    try:
        Target.dispatch(fake, plan, threading.Event(), lambda: None)
    except RuntimeError as error:
        require(
            "incomplete" in str(error) and calls == [[(17, 0), (36, 1), (36, 3), (17, 2)], [(17, 2)]],
            "Lost focus suppressed cleanup or allowed more input",
        )
    else:
        raise AssertionError("A short write succeeded")


def review(target, screen, phrase, expected, destination, *, wrong=False, stale=None):
    """Real parsing, proposal and approval checks. Replace paint and sound with synchronous checks."""
    from offline import UserError
    from offline import desktop_voice as voice
    from offline.timings import Timeline
    from offline.voice_commands import Command, parse

    win = target.win
    expected_batches(expected)
    command = parse("Nova, " + phrase, True)
    require(command == expected, "Unexpected transcript interpretation")
    target.check()
    origin = win.stamp()
    point = target.center(destination) if command.kind in ("click", "scroll") else None
    if command.kind == "scroll":
        require(point == origin[2] and origin[1] == destination, "Wheel destination not focused")
    plan = win.plan(command, origin, point)
    require(plan.target == target.identities[destination], "Wrong plan target")
    meter = Timeline("hands", "route")
    d = SimpleNamespace(
        win=SimpleNamespace(screen_rect=win.screen_rect),
        mode="hands",
        words=("Nova", "נובה"),
        typed_only=False,
        screen=screen,
        area=win.screen_rect(screen),
        topology=voice.layout_stamp(),
        executing=None,
        replies=SimpleNamespace(say=lambda *a, **k: None),
    )
    d.approval_text = voice.Desktop.approval_text.__get__(d)
    proposals = []
    sent = []
    confirmation = None

    def feedback(measure, text, *, proposal):
        require(not proposals and measure is meter and proposal, "Repeated or unrelated approval")
        require(
            TITLE in text
            and text.count("Nova, confirm " + d.pending.digit) == 1
            and "נובה, אשר " + d.pending.digit in text,
            "Missing approval details",
        )
        if command.kind == "type":
            require(command.value in text, "Missing proposed text")
        elif command.kind == "key":
            require(command.value.capitalize() in text, "Missing proposed shortcut")
        else:
            require(
                ("Click grid position 5" if command.kind == "click" else "Scroll " + command.value) in text
                and f"{point[0]}, {point[1]}" in text,
                "Missing proposed destination",
            )
        proposals.append(d.pending)
        measure.finish("proposal")

    def dispatch(reviewed, cancel, accepted):
        require(
            confirmation is not None
            and d.executing is confirmation
            and cancel is d.action_cancel
            and d.pending is None
            and not wrong
            and stale is None
            and reviewed is plan
            and not sent,
            "Unexpected approval",
        )
        try:
            target.dispatch(reviewed, cancel, accepted)
        except RuntimeError as exc:
            # Keep the fixture's manual release warning visible through the worker.
            raise UserError(str(exc)) from exc
        target.dispatches += 1
        sent.append(True)

    d.feedback = feedback
    d.win.execute = dispatch
    finish = bind_dispatch(d, voice.Desktop)
    voice.Desktop.request_approval(d, SimpleNamespace(meter=meter, text=phrase), plan, False)
    digit = verify_proposal(proposals, plan, meter, d.pending)
    target.proposals += 1
    if stale:
        stale()
        require(target.check() != origin[1], "Focus did not change")
    else:
        target.check(origin[1])
    confirm = parse("Nova, confirm " + ("1" if wrong else digit), True)
    require(confirm == Command("confirm", "1" if wrong else digit), "Invalid confirmation")
    heard = SimpleNamespace(
        command=confirm, origin=win.stamp(), began=time.perf_counter(), meter=Timeline("hands", "route")
    )
    confirmation = heard
    try:
        voice.Desktop.route(d, heard)
    except UserError as exc:
        reason = "Approval cancelled" if wrong else "Target changed"
        require((wrong or stale is not None) and reason in str(exc) and not sent, "Unexpected rejection")
    else:
        finish(heard, plan)
        require(sent == [True], "No authorized dispatch")
    confirmation = None
    require(d.pending is None and len(proposals) == 1, "Approval not consumed exactly once")
    try:
        voice.Desktop.route(d, heard)
    except UserError as exc:
        require("Approval cancelled" in str(exc), "Unexpected replay error")
    else:
        raise RuntimeError("Approval replay accepted")


def journeys(target, screen, passed):
    from offline.voice_commands import Command

    a, b, lines = target.fields

    def run(text, kind, value, dest, **kwargs):
        review(target, screen, text, Command(kind, value), dest, **kwargs)

    require(target.read(a) == target.read(b) == "", "Fields not initially empty")
    run(f'type "{FIRST}"', "type", FIRST, a, wrong=True)
    require(target.read(a) == target.read(b) == "", "Wrong approval modified text")
    passed.append("wrong-digit")
    run(f'type "{FIRST}"', "type", FIRST, a)
    wait_for(lambda: target.read(a) == FIRST and target.read(b) == "")
    passed.append("mixed-dictation")
    for phrase, key, selection in (
        ("תחילת הטקסט", "start of text", (0, 0)),
        ("select to end of line", "select to end of line", (0, len(FIRST))),
        ("end of text", "end of text", (len(FIRST), len(FIRST))),
    ):
        run(phrase, "key", key, a)
        wait_for(lambda sel=selection: target.read(a, EM_GETSEL) == sel)
        require(target.read(a) == FIRST, "Unexpected edit")
        passed.append(key)

    def focus_second():
        run("click five", "click", "5", b)
        wait_for(lambda: target.check() == b)
        passed.append("click-focus")

    run(f'type "{SECOND}"', "type", SECOND, a, stale=focus_second)
    require(target.read(a) == FIRST and target.read(b) == "", "Stale destination received text")
    passed.append("stale-approval")
    run(f'type "{SECOND}"', "type", SECOND, b)
    wait_for(lambda: target.read(b) == SECOND)
    passed.append("second-field")
    run("click five", "click", "5", lines)
    wait_for(lambda: target.check() == lines)
    before = target.read(lines, EM_GETFIRSTVISIBLELINE)
    run("scroll down", "scroll", "down", lines)
    wait_for(lambda: target.read(lines, EM_GETFIRSTVISIBLELINE) > before)
    passed.append("wheel-down")
    lower = target.read(lines, EM_GETFIRSTVISIBLELINE)
    run("scroll up", "scroll", "up", lines)
    wait_for(lambda: target.read(lines, EM_GETFIRSTVISIBLELINE) < lower)
    require(target.read(a) == FIRST and target.read(b) == SECOND, "Unexpected text after navigation")
    passed.append("wheel-up")


def native(child, passed, metadata):
    require(
        sys.platform == "win32" and ct.sizeof(ct.c_void_p) == 8 and sys.flags.isolated,
        "Requires isolated packaged Windows x64 Python",
    )
    require(not hasattr(ct.WinDLL("ntdll"), "wine_get_version"), "Wine is not supported")
    version = sys.getwindowsversion().platform_version
    metadata["windows_version"] = ".".join(map(str, version))
    metadata["windows_build"] = version[2]
    require(version[0] == 10 and version[2] >= 14393, "Requires Windows 10 or 11")
    sys.addaudithook(no_network)
    import start

    start.prepare()
    from offline import RUNTIME
    from offline import voice_win as win

    local = win.func(win.k, "GetDriveTypeW", w.UINT, w.LPCWSTR)
    require(
        all(local(path.anchor) == 3 for path in (SCRIPT, RUNTIME, Path(sys.executable))),
        "Local fixed disks required",
    )
    require(
        Path(sys.executable).resolve().parent == RUNTIME and (RUNTIME / "FreefallControls.exe").is_file(),
        "Use the extracted runtime and its UIA helper",
    )
    require(
        win.own_integrity() == 0x2000 and win.metrics(23) == 0,
        "Requires medium integrity and standard mouse buttons",
    )
    if child:
        fixture(win)
        return
    evidence(metadata, packaged=True)
    from PySide6.QtWidgets import QApplication

    from offline.desktop_voice import displays

    app = QApplication([])
    screens = displays()
    metadata.update(qt_displays=len(screens), windows_displays=win.metrics(80))
    require(
        app.platformName() == "windows" and len(screens) == win.metrics(80) == 1,
        "Requires one real Windows display",
    )
    screen = screens[0]
    metadata.update(logical_geometry=list(screen.geometry().getRect()), scale=screen.devicePixelRatio())
    require(
        screen.devicePixelRatio() == 1
        and screen.geometry().width() >= 900
        and screen.geometry().height() >= 640,
        "Requires a 100% scale display of at least 900 by 640",
    )
    lock = win.lock()
    try:
        with owned_child() as (proc, handles):
            target = Target(win, proc, handles)
            dpi = win.func(win.u, "GetDpiForWindow", w.UINT, w.HWND)
            metadata["window_dpi"] = dpi(target.root)
            require(metadata["window_dpi"] == 96, "Requires actual 96 DPI")
            journeys(target, screen, passed)
            require(target.proposals == 11 and target.dispatches == 9, "Unexpected approval or dispatch count")
            metadata.update(
                proposals=target.proposals, authorized_dispatches=target.dispatches, synthetic_confirmation=True
            )
            require(len(passed) == 10, "Incomplete journey")
    finally:
        win.close(lock)


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--windows", action="store_true", help="Permit real input on an isolated disposable Windows desktop"
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Check the portable fixture and mocked production dispatch only. No native input",
    )
    cli.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = cli.parse_args()
    if args.fixture and not args.windows:
        cli.error("Fixture requires the native parent")
    passed = []
    metadata = dict(
        scope="native-disposable-desktop" if args.windows else "portable-guards",
        real_input_authorized=args.windows,
    )
    failed = 1
    try:
        if args.check:
            win = inert_backend()
            evidence(metadata)
            metadata.update(dispatch_faults(win))
            passed = mock_checks()
        else:
            native(args.fixture, passed, metadata)
        failed = 0
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Journey check aborted: {type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        if not args.fixture:
            print(
                "NOVA_BENCHMARK "
                + json.dumps(
                    dict(
                        suite="native-journeys" if args.windows else "native-journey-guards",
                        checks=len(passed) + failed,
                        failures=failed,
                        completed=passed,
                        planned=10,
                        **metadata,
                    )
                ),
                flush=True,
            )
    return failed


if __name__ == "__main__":
    sys.exit(main())
