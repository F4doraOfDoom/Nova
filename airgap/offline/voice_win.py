"""Win32 input for a single human-reviewed command. No elevation or arbitrary programs."""

import ctypes as c
import os
import re
import subprocess
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass, replace
from functools import lru_cache

from . import RUNTIME, UserError, destinations, media
from .display_guard import DispatchStop, Guard
from .everyday import EDITOR, PAGE_STEP, READING, key_for
from .voice_commands import BROWSER_KEYS, CHORDS, Command
from .workplace import BROWSERS, RESTRICTED, allows, check_field, same_target

u = c.WinDLL("user32", use_last_error=True)
k = c.WinDLL("kernel32", use_last_error=True)


def func(dll, name, ret, *args):
    f = getattr(dll, name)
    f.restype = ret
    f.argtypes = list(args)
    return f


class Mouse(c.Structure):
    _fields_ = [
        ("x", w.LONG),
        ("y", w.LONG),
        ("data", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
    ]


class Key(c.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", c.c_size_t)]


class Payload(c.Union):
    _fields_ = [("m", Mouse), ("k", Key)]


class Input(c.Structure):
    _fields_ = [("type", w.DWORD), ("value", Payload)]


class GUI(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("flags", w.DWORD),
        ("active", w.HWND),
        ("focus", w.HWND),
        ("capture", w.HWND),
        ("menu", w.HWND),
        ("move", w.HWND),
        ("caret", w.HWND),
        ("rect", w.RECT),
    ]


if c.sizeof(Input) != 40:
    raise UserError("Use the Windows x64 edition.")
timed_message = func(
    u,
    "SendMessageTimeoutW",
    c.c_ssize_t,
    w.HWND,
    w.UINT,
    w.WPARAM,
    w.LPARAM,
    w.UINT,
    w.UINT,
    c.POINTER(c.c_size_t),
)
send = func(u, "SendInput", w.UINT, w.UINT, c.POINTER(Input), c.c_int)
down = func(u, "GetAsyncKeyState", c.c_short, c.c_int)
front = func(u, "GetForegroundWindow", w.HWND)
get_thread = func(u, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
get_gui = func(u, "GetGUIThreadInfo", w.BOOL, w.DWORD, c.POINTER(GUI))
get_mouse = func(u, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
move_mouse = func(u, "SetCursorPos", w.BOOL, c.c_int, c.c_int)
at_point = func(u, "WindowFromPoint", w.HWND, w.POINT)
get_parent = func(u, "GetAncestor", w.HWND, w.HWND, w.UINT)
get_title = func(u, "GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
get_class = func(u, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
get_style = func(u, "GetWindowLongW", w.LONG, w.HWND, c.c_int)
visible = func(u, "IsWindowVisible", w.BOOL, w.HWND)
is_minimized = func(u, "IsIconic", w.BOOL, w.HWND)
restore = func(u, "ShowWindowAsync", w.BOOL, w.HWND, c.c_int)
is_zoomed = func(u, "IsZoomed", w.BOOL, w.HWND)
SW_MAXIMIZE = 3
activate = func(u, "SetForegroundWindow", w.BOOL, w.HWND)
enum_proc = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
enum = func(u, "EnumWindows", w.BOOL, enum_proc, w.LPARAM)
open_proc = func(k, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
close = func(k, "CloseHandle", w.BOOL, w.HANDLE)
proc_times = func(k, "GetProcessTimes", w.BOOL, w.HANDLE, *([c.POINTER(w.FILETIME)] * 4))
mutex = func(k, "CreateMutexW", w.HANDLE, c.c_void_p, w.BOOL, w.LPCWSTR)


metrics = func(u, "GetSystemMetrics", c.c_int, c.c_int)
adv = c.WinDLL("advapi32", use_last_error=True)
token_of = func(adv, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
token_info = func(
    adv, "GetTokenInformation", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)
)
sub_count = func(adv, "GetSidSubAuthorityCount", c.POINTER(c.c_ubyte), c.c_void_p)
sub_authority = func(adv, "GetSidSubAuthority", c.POINTER(w.DWORD), c.c_void_p, w.DWORD)


def integrity(proc):
    token = w.HANDLE()
    if not token_of(proc, 8, c.byref(token)):  # TOKEN_QUERY
        return None
    try:
        label = c.create_string_buffer(512)
        used = w.DWORD()
        if not token_info(token, 25, label, c.sizeof(label), c.byref(used)):  # TokenIntegrityLevel
            return None
        sid = c.c_void_p.from_buffer(label).value
        if not sid:
            return None
        count = sub_count(sid)[0]
        return sub_authority(sid, count - 1)[0] if count else None
    finally:
        close(token)


@lru_cache(1)
def own_integrity():
    return integrity(w.HANDLE(-1))


def lock():
    c.set_last_error(0)
    handle = mutex(None, False, r"Local\Freefall.DesktopVoice.1")
    if not handle or c.get_last_error() == 183:
        if handle:
            close(handle)
        raise UserError("Another Desktop Voice session may already be running.")
    return handle


def desktop_guard(bar, screens):
    return Guard(bar, screens)


def held(vk):
    return bool(down(vk) & 0x8000)


def pointer():
    pt = w.POINT()
    if not get_mouse(c.byref(pt)):
        raise UserError("Pointer unavailable on this desktop.")
    return pt.x, pt.y


def window_at(point):
    return at_point(w.POINT(*point))


def label(hwnd, fn=get_title):
    # Compare the whole caption, even when its presentation is elided.
    size = 256
    while True:
        buf = c.create_unicode_buffer(size)
        if fn(hwnd, buf, size) != size - 1:
            break
        if size >= 32768:
            raise UserError("The window title is too long to verify.")
        size *= 2
    return "".join(a for a in buf.value if a.isprintable()).strip()


@dataclass(frozen=True)
class Identity:
    hwnd: int
    pid: int
    created: int


def identify(hwnd):
    pid = w.DWORD()
    if not hwnd or not get_thread(hwnd, c.byref(pid)) or pid.value in (0, os.getpid()):
        return None
    proc = open_proc(0x1000, False, pid.value)
    if not proc:
        return None
    try:
        t = w.FILETIME()
        a, b, d = w.FILETIME(), w.FILETIME(), w.FILETIME()
        if not proc_times(proc, c.byref(t), c.byref(a), c.byref(b), c.byref(d)):
            return None
        target = integrity(proc)
        here = own_integrity()
        if target is None or here is None or target > here or target >= 0x3000:
            return None
        return Identity(hwnd, pid.value, (t.dwHighDateTime << 32) | t.dwLowDateTime)
    finally:
        close(proc)


def title(item):
    return label(get_parent(item.hwnd, 2) or item.hwnd) or label(item.hwnd, get_class) or "Window"


def list_windows():
    result = []

    @enum_proc
    def visit(hwnd, _):
        # Never let ctypes swallow an exception and return a partial list.
        try:
            if visible(hwnd) and label(hwnd) and not (get_style(hwnd, -20) & 0x80):
                item = identify(hwnd)
                if item:
                    result.append((item, title(item)))
        except Exception:
            return False
        return True

    # Apply presentation limits only after resolving ambiguous app names.
    if not enum(visit, 0):
        raise UserError("Could not finish checking open windows. Repeat the request.")
    return result


def focus():
    h = front()
    thread = get_thread(h, None) if h else 0
    info = GUI()
    info.size = c.sizeof(info)
    if not thread or not get_gui(thread, c.byref(info)):
        return None
    # A GUI thread can own multiple top-level windows. GA_ROOT deliberately
    # stops at an owned dialog rather than accepting its owner as the root.
    if (
        info.active != h
        or not info.focus
        or info.menu
        or info.move
        or info.capture
        or get_parent(info.focus, 2) != h
        or front() != h
    ):
        return None
    return info.focus


def password(hwnd):
    return label(hwnd, get_class).casefold().startswith(("edit", "richedit")) and bool(
        get_style(hwnd, -16) & 0x20
    )


def stamp():
    hwnd = front()
    field = focus()
    point = pointer()
    return hwnd, field if hwnd == front() else None, point


def key(vk, up=False, scan=0):
    flags = (
        (2 if up else 0)
        | (4 if scan else 0)
        | (1 if vk in {33, 34, 35, 36, 37, 38, 39, 40, 91, 173, 174, 175, 176, 177, 179} else 0)
    )
    return Input(1, Payload(k=Key(vk, scan, flags, 0, 0)))


def mouse(flags, data=0):
    return Input(0, Payload(m=Mouse(0, 0, data, flags, 0, 0)))


def batch(items, *, pairs=False):
    n = len(items)
    accepted = send(n, (Input * n)(*items), c.sizeof(Input))
    if accepted == n:
        return
    if 0 < accepted < n:
        # A chord releases keys in reverse order. Unicode units and clicks
        # come in adjacent pairs. Only lift downs left in the accepted prefix.
        if pairs:
            releases = items[accepted : accepted + (accepted % 2)]
        else:
            releases = items[n - min(accepted, n - accepted) :]
        blocked = False
        for release in releases:
            # Even on cancellation or a focus change, attempt every pending
            # release. Never retry a down or send an unmatched key-up.
            if send(1, (Input * 1)(release), c.sizeof(Input)) != 1:
                blocked = True
        if blocked:
            raise UserError(
                "Windows blocked some input and a release. Release keys and mouse buttons manually before retrying."
            )
    raise UserError("Windows blocked some input. Check the target before retrying.")


def chord(name):
    _send_chord(CHORDS[name])


def _send_chord(keys):
    if not keys:
        raise UserError("This action requires a reviewed window.")
    release = [key(v, True) for v in reversed(keys)]
    batch([key(v) for v in keys] + release)


def character(ch):
    raw = ch.encode("utf-16-le")
    units = [int.from_bytes(raw[i : i + 2], "little") for i in range(0, len(raw), 2)]
    batch([key(0, up, unit) for unit in units for up in (False, True)], pairs=True)


@dataclass(frozen=True)
class Plan:
    command: object
    origin: tuple
    target: Identity
    point: tuple | None
    display: str
    field: bytes = b""
    evidence: object = None
    application: str = ""
    foreground: Identity | None = None
    output_device: str = ""
    point_bounds: tuple | None = None


_field = threading.local()


class FieldWatchdog:
    """One cancellable timer per helper. Each verified reply renews only the idle limit."""

    IDLE = 2.5
    TOTAL = 30.0

    def __init__(self, process):
        now = time.perf_counter()
        self.process = process
        self.deadline = now + self.IDLE
        self.limit = now + self.TOTAL
        self.closed = threading.Event()
        self.timer = threading.Timer(self.IDLE, self.watch)
        self.timer.daemon = True

    def watch(self):
        while not self.closed.is_set():
            remaining = self.deadline - time.perf_counter()
            if remaining <= 0:
                try:
                    self.process.kill()
                except OSError:
                    pass  # The helper can exit between the timeout and kill.
                return
            self.closed.wait(remaining)

    def check(self, *, progress=False):
        # Refuse a late response even if Windows has yet to schedule the timer.
        now = time.perf_counter()
        if now >= self.deadline:
            raise UserError("Nova could not verify the field in time. Check any partial text before retrying.")
        if progress:
            self.deadline = min(self.limit, now + self.IDLE)

    def cancel(self):
        self.closed.set()
        self.timer.cancel()


@contextmanager
def field_session():
    """Bounded, per-draft verifier. A fresh UIA lookup for every character with just one subprocess."""
    _field.enabled = True
    _field.process = _field.timeout = None
    try:
        yield
    finally:
        _field.enabled = False
        proc = _field.process
        _field.process = None
        if proc:
            if _field.timeout:
                _field.timeout.cancel()
                _field.timeout = None
            try:
                proc.stdin.close()
                proc.wait(timeout=0.2)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait(timeout=2)
            finally:
                proc.stdout.close()


def field_id(target, *, control=False, document=False, multiline=False):
    if password(target.hwnd):
        raise UserError("Password field. Typing refused.")
    args = [str(RUNTIME / "FreefallControls.exe"), "--nova-check-focus", str(target.pid)]
    try:
        if getattr(_field, "enabled", False) and not control and not document and not multiline:
            if _field.process is None:
                _field.process = subprocess.Popen(
                    [*args, "stream"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                _field.timeout = FieldWatchdog(_field.process)
                _field.timeout.timer.start()
            _field.timeout.check()
            proc = _field.process
            proc.stdin.write(b"?")
            proc.stdin.flush()
            data = proc.stdout.readline(516)
            result = data.rstrip(b"\r\n") if data.endswith(b"\n") else b""
        else:
            check = subprocess.run(
                [*args, "multiline"]
                if multiline
                else [*args, "document"]
                if document
                else [*args, "control"]
                if control
                else args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=2.5,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            result = check.stdout if check.returncode == 0 else b""
        if re.fullmatch(rb"(?:[a-f0-9]{8}){1,64}", result):
            if getattr(_field, "enabled", False) and not control and not document and not multiline:
                _field.timeout.check(progress=True)
            if password(target.hwnd):
                raise UserError("Password field. Typing refused.")
            return result
    except (OSError, subprocess.TimeoutExpired):
        pass
    if multiline:
        raise UserError("Click inside a document first. A new line could submit a form here.")
    if document:
        raise UserError(
            "Click a blank area of the web page first. Nova needs a read-only page, outside a text field."
        )
    raise UserError("Nova could not verify the focused control. Choose an accessible, non-password field.")


def fingerprint(cmd, target):
    if cmd.kind == "key" and cmd.value in READING:
        return field_id(target, document=True)
    if cmd.kind == "key" and cmd.value == "new line":
        return field_id(target, multiline=True)
    if cmd.kind == "type" or cmd.value == "paste":
        return field_id(target)
    return field_id(target, control=True)


process_image = func(k, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD))


def executable(item):
    import ntpath

    if not item or identify(item.hwnd) != item:
        return ""
    proc = open_proc(0x1000, False, item.pid)
    if not proc:
        return ""
    try:
        size = w.DWORD(32768)
        buf = c.create_unicode_buffer(size.value)
        if process_image(proc, 0, buf, c.byref(size)) and item == identify(item.hwnd):
            return ntpath.basename(buf.value).casefold()
        return ""
    finally:
        close(proc)


def browser(hwnd):
    return executable(identify(hwnd)) in BROWSERS


def check_context(cmd, hwnd):
    if cmd.kind in media.KINDS:
        media.describe(cmd.kind, cmd.value)
        if cmd.kind == "sound":
            return
        if not media.allows(cmd.kind, cmd.value, executable(identify(hwnd))):
            raise UserError(
                "Open a photo in Photos first."
                if cmd.kind == "photo"
                else "Focus Spotify, VLC or Windows Media Player first."
            )
        return
    if cmd.kind != "key":
        return
    if cmd.value in BROWSER_KEYS and not browser(hwnd):
        raise UserError("Focus a browser window first, or say “open Chrome”.")
    if cmd.value in RESTRICTED and not allows(cmd.value, executable(identify(hwnd))):
        raise UserError(
            "This shortcut is for another app or could trigger a different action here. Switch windows or choose a labeled button."
        )


def scroll_matches(foreground, hit):
    """Windows can route a wheel event to a different, inactive application."""
    return bool(foreground and hit and (foreground == hit or get_parent(hit, 2) == foreground))


def current_page(target, app):
    """Read the one focused browser document, never the address bar or clipboard."""
    from .launch import current_url

    if app not in BROWSERS or executable(target) != app or front() != target.hwnd:
        raise UserError("Focus the page inside a supported browser first.")
    try:
        result = subprocess.run(
            [
                str(RUNTIME / "FreefallControls.exe"),
                "--nova-check-focus",
                str(target.pid),
                "page",
                str(target.hwnd),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=2.5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode == 0 and len(result.stdout) <= 660:
            doc, _, raw = result.stdout.partition(b"\n")
            if re.fullmatch(rb"(?:[a-f0-9]{8}){1,64}", doc):
                return current_url(raw.decode("ascii")), doc
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    raise UserError("Could not verify one web address. Click inside the browser page and try again.")


def plan(cmd, origin, point=None, chosen=None):
    if not same_target(cmd, stamp(), origin):
        raise UserError("Focus or pointer changed. Please repeat the command.")
    check_context(cmd, origin[0])
    if cmd.kind in destinations.DESTINATIONS:
        destinations.describe(cmd)
        if point is not None or chosen is not None:
            raise UserError("Open a named Windows destination without choosing a target.")
    if cmd.kind == "current_page":
        if cmd.value or point is not None or chosen is not None:
            raise UserError("Request the active page without specifying another target.")
        target = identify(origin[0])
        if not target or not visible(target.hwnd):
            raise UserError("Focus the browser page first.")
        app = executable(target)
        address, doc = current_page(target, app)
        display = title(target)
        if identify(target.hwnd) != target or not same_target(cmd, stamp(), origin):
            raise UserError("The active browser changed. Repeat the command.")
        return Plan(Command("current_page", address), origin, target, None, display, doc, application=app)
    if chosen:
        target = chosen
    elif point is not None:
        target = identify(window_at(point))
    else:
        target = identify(origin[1])
    if not target or identify(target.hwnd) != target or not visible(target.hwnd):
        raise UserError("No available target. Choose a visible standard-user window.")
    if cmd.kind == "scroll" and not scroll_matches(origin[0], target.hwnd):
        raise UserError("Move the pointer onto the active window before scrolling.")
    if cmd.kind == "key" and cmd.value in RESTRICTED and not allows(cmd.value, executable(target)):
        raise UserError("This shortcut is not available in the focused control.")
    if check_field(cmd):
        field = fingerprint(cmd, target)
        if not same_target(cmd, stamp(), origin):
            raise UserError("Focus changed. Repeat the command.")
    else:
        field = b""
    app = executable(target) if cmd.kind != "scroll" else ""
    foreground = None
    if cmd.kind in ("type", "key", *media.KINDS):
        foreground = identify(origin[0])
        if not foreground or target.hwnd != origin[1]:
            raise UserError("Focus a control in the active window and try again.")
    if cmd.kind == "key" and (cmd.value in EDITOR or cmd.value in PAGE_STEP or cmd.value == "maximize"):
        if (foreground.pid, foreground.created) != (target.pid, target.created):
            raise UserError("Focus a control in the active window and try again.")
        if cmd.value in PAGE_STEP and (not allows(cmd.value, app) or executable(foreground) != app):
            raise UserError("Focus a browser or PDF document first.")
        if cmd.value in EDITOR and (not allows(cmd.value, app) or executable(foreground) != app):
            raise UserError("The editor changed. Review the active window and try again.")
    output_device = ""
    if cmd.kind in media.KINDS:
        if point is not None or chosen is not None:
            raise UserError("Use the active window for this command.")
        if cmd.kind == "sound":
            from . import speaker

            output_device = speaker.endpoint()
        elif executable(foreground) != app or not media.allows(cmd.kind, cmd.value, app):
            raise UserError("Playback or photo window changed. Try again.")
    return Plan(
        cmd,
        origin,
        target,
        point,
        title(target),
        field,
        application=app,
        foreground=foreground,
        output_device=output_device,
    )


def check_cancel(cancel):
    if cancel.is_set():
        raise UserError("Stopped.")


def check_interference(cancel):
    if cancel.is_set() or any(held(v) for v in (1, 2, 4, 5, 6, 16, 17, 18, 27, 91, 92)):
        raise UserError("Stopped. Release the keys and mouse buttons before retrying.")


# Only these editors may add a leading unsaved marker after the first
# character. Pin the marked title too, even if the same UIA edit is reused.
DIRTY_MARKERS = {"notepad.exe": "*", "notepad++.exe": "*", "code.exe": "● ", "code - insiders.exe": "● "}


def guard(p, cancel, moved=False, writing=False):
    check_interference(cancel)
    # Capture and session queries can yield. Always recheck the target,
    # pointer, modifiers and stop state after those queries.
    if isinstance(cancel, DispatchStop):
        cancel.verify()
    expected = (p.origin[0], p.origin[1], p.point if moved else p.origin[2])
    if (
        not p.origin[1]
        or not same_target(p.command, stamp(), expected, moved=moved)
        or not visible(p.target.hwnd)
        or identify(p.target.hwnd) != p.target
        or (getattr(p, "foreground", None) is not None and identify(p.origin[0]) != p.foreground)
    ):
        raise UserError("The target changed. Check the screen and repeat the request.")
    current = title(p.target)
    if current != p.display:
        marker = DIRTY_MARKERS.get(p.application) if writing else None
        if not marker or p.display.startswith(marker) or current != marker + p.display:
            raise UserError("The target changed. Check the screen and repeat the request.")
        p = replace(p, display=current)
    if p.point is not None and window_at(p.point) != p.target.hwnd:
        raise UserError("The window under that point changed. Try again.")
    if p.command.kind == "scroll" and not scroll_matches(p.origin[0], p.target.hwnd):
        raise UserError("The active window no longer owns the scroll target.")
    # Title, process and ownership queries can yield while the user switches
    # focus, starts a drag or presses a modifier.
    if not same_target(p.command, stamp(), expected, moved=moved):
        raise UserError("The target changed. Check the screen and repeat the request.")
    check_interference(cancel)
    check_cancel(cancel)
    return p


def execute(p, cancel, accepted=lambda: None):
    guard(p, cancel)
    cmd = p.command
    if cmd.kind in ("label", "locate"):
        if (
            not p.evidence
            or p.evidence.text != cmd.value
            or p.evidence.box.center != p.point
            or getattr(p.evidence, "role", "") != cmd.role
        ):
            raise UserError("Missing target confirmation.")
        p.evidence.verify()
        guard(p, cancel)
        cmd = Command("click" if cmd.kind == "label" else "move")
    if cmd.kind == "key" and (cmd.value in BROWSER_KEYS or cmd.value in RESTRICTED):
        check_context(cmd, p.origin[0])
        if cmd.value in RESTRICTED and not allows(cmd.value, executable(p.target)):
            raise UserError("The focused control no longer supports this shortcut.")
        guard(p, cancel)
    if cmd.kind in media.KINDS:
        check_context(cmd, p.origin[0])
        if p.point is not None or not p.foreground or p.target.hwnd != p.origin[1]:
            raise UserError("The target changed. Review the command again.")
        if cmd.kind == "sound":
            from . import speaker

            guard(p, cancel)
            speaker.set_mute(p.output_device, cmd.value == "mute", cancel)
        else:
            if (
                not media.allows(cmd.kind, cmd.value, p.application)
                or executable(p.foreground) != p.application
                or executable(p.target) != p.application
            ):
                raise UserError("Playback or photo window changed. Try again.")
            guard(p, cancel)
            if cmd.kind == "photo":
                chord("right" if cmd.value == "next" else "left")
            else:
                # WM_APPCOMMAND. PAUSE=47 and PLAY=46 are distinct. Never
                # send PLAY_PAUSE or retry a potentially delivered request.
                result = c.c_size_t()
                hwnd = p.foreground.hwnd
                code = 47 if cmd.value == "pause" else 46
                if (
                    not timed_message(hwnd, 0x319, hwnd, code << 16, 0x0002 | 0x0020, 350, c.byref(result))
                    or not result.value
                ):
                    raise UserError("Windows did not confirm delivery. Check the player before retrying.")
        accepted()
        return
    if cmd.kind == "current_page":
        from . import launch

        if p.target.hwnd != p.origin[0] or p.point is not None or not p.field:
            raise UserError("No reviewed browser page. Repeat the command.")
        address = launch.current_url(cmd.value)
        program = launch.program("site")
        guard(p, cancel)
        if current_page(p.target, p.application) != (address, p.field):
            raise UserError("The browser page changed. Review the new page before opening it.")
        guard(p, cancel)
        launch.start(program, address, cancel)
        accepted()
        return
    if cmd.kind in destinations.DESTINATIONS:
        if p.point is not None or p.target.hwnd != p.origin[1]:
            raise UserError("Windows destination changed. Repeat the request.")
        destinations.describe(cmd)
        guard(p, cancel)
        destinations.launch(cmd, cancel)
        accepted()
        return
    if cmd.kind in ("site", "link", "chrome"):
        from . import launch

        if cmd.kind == "site" and (not cmd.value or launch.saved_site() != cmd.value):
            raise UserError("Chrome shortcut changed. Repeat your command.")
        guard(p, cancel)
        if cmd.kind == "chrome":
            launch.blank(cancel)
        else:
            launch.chrome(cmd.value, cancel)
        accepted()
        return
    if cmd.kind == "key" and check_field(cmd):
        if not p.field or fingerprint(cmd, p.target) != p.field:
            raise UserError("The text field changed. Repeat the command.")
        if cmd.value == "paste" and not allows("paste", executable(p.target)):
            raise UserError("Cannot paste into a terminal or an unidentified control.")
        guard(p, cancel)
    if cmd.kind in ("window", "app"):
        if is_minimized(p.target.hwnd):
            check_cancel(cancel)
            restore(p.target.hwnd, 9)
            if cancel.wait(0.05):
                raise UserError("Stopped.")
        if isinstance(cancel, DispatchStop):
            cancel.verify()
        if cancel.is_set() or identify(p.target.hwnd) != p.target:
            raise UserError("Stopped before switching windows.")
        check_cancel(cancel)
        activate(p.target.hwnd)
        until = time.perf_counter() + 0.30
        while front() != p.target.hwnd and time.perf_counter() < until:
            if cancel.wait(0.008):
                raise UserError("Stopped.")
        if front() != p.target.hwnd:
            raise UserError("Windows refused focus. Bring the window forward and repeat the command.")
    elif cmd.kind == "type":
        if password(p.target.hwnd):
            raise UserError("Password field. Typing refused.")
        with field_session():
            for index, ch in enumerate(cmd.value):
                check_cancel(cancel)
                if not p.field or field_id(p.target) != p.field:
                    raise UserError("The text field changed. Typing stopped.")
                if password(p.target.hwnd):
                    raise UserError("Password field. Typing stopped.")
                p = guard(p, cancel, writing=index > 0)
                if _field.timeout:
                    _field.timeout.check()
                check_cancel(cancel)
                character(ch)
                if index + 1 < len(cmd.value) and cancel.is_set():
                    raise UserError("Stopped while typing.")
    elif cmd.kind == "key" and (cmd.value in EDITOR or cmd.value in PAGE_STEP or cmd.value == "maximize"):
        hwnd = p.origin[0]
        if not p.foreground or p.foreground.hwnd != hwnd:
            raise UserError("The active window changed. Repeat the command.")
        if cmd.value in PAGE_STEP:
            if (
                not allows(cmd.value, p.application)
                or executable(p.foreground) != p.application
                or executable(p.target) != p.application
            ):
                raise UserError("The active app changed. Please repeat the request.")
            guard(p, cancel)
            chord(key_for(cmd.value, p.application))
        elif cmd.value in EDITOR:
            keys = EDITOR[cmd.value].get(p.application)
            if not keys or executable(p.foreground) != p.application or executable(p.target) != p.application:
                raise UserError("The editor changed. Repeat the command.")
            guard(p, cancel)
            _send_chord(keys)
        else:
            # Win+Up can change a snap layout. Target the reviewed top-level
            # window directly and wait for Windows to confirm the new state.
            guard(p, cancel)
            if not restore(hwnd, SW_MAXIMIZE):
                raise UserError("Windows refused to maximize the current window.")
            until = time.perf_counter() + 0.35
            while True:
                check_cancel(cancel)
                if identify(hwnd) != p.foreground:
                    raise UserError("The window changed while maximizing.")
                if is_zoomed(hwnd):
                    if identify(hwnd) != p.foreground:
                        raise UserError("The window changed while maximizing.")
                    check_cancel(cancel)
                    break
                if time.perf_counter() >= until:
                    raise UserError("Windows did not confirm that the window was maximized.")
                cancel.wait(0.008)
    elif cmd.kind == "key" and cmd.value == "minimize":
        hwnd = p.origin[0]
        if not hwnd or not restore(hwnd, 6):
            raise UserError("Windows refused to minimize the current window.")
        until = time.perf_counter() + 0.35
        while not is_minimized(hwnd) and time.perf_counter() < until:
            if cancel.wait(0.008):
                raise UserError("Stopped.")
        if not is_minimized(hwnd):
            raise UserError("The current window did not minimize.")
    elif cmd.kind == "key":
        if cmd.value in ("next tab", "previous tab") and p.application == "firefox.exe":
            # Ctrl+Tab may use recently visited order. Explicit left/right
            # navigation keeps adjacent tabs adjacent across Firefox settings.
            _send_chord((17, 34 if cmd.value == "next tab" else 33))
        else:
            chord(cmd.value)
    elif cmd.kind == "scroll":
        if p.point != pointer():
            check_interference(cancel)
            check_cancel(cancel)
            if not move_mouse(*p.point):
                raise UserError("The pointer could not reach the scroll target.")
            guard(p, cancel, moved=True)
        check_cancel(cancel)
        batch([mouse(0x0800, 360 if cmd.value == "up" else -360)])
    elif cmd.kind in {"move", "click", "double", "right"}:
        if not move_mouse(*p.point):
            raise UserError("The pointer could not move.")
        if cmd.kind == "move":
            guard(p, cancel, moved=True)
            if pointer() != p.point:
                raise UserError("The pointer did not reach the target.")
            accepted()
            return
        if cancel.wait(0.016):
            raise UserError("Stopped before clicking.")
        guard(p, cancel, True)
        if p.command.kind == "label":
            # Hover can replace a control without changing its window or coordinates.
            p.evidence.verify()
        d, b = (8, 16) if (cmd.kind == "right") != bool(metrics(23)) else (2, 4)
        guard(p, cancel, moved=True)
        batch([mouse(d), mouse(b)] * (2 if cmd.kind == "double" else 1), pairs=True)
    else:
        raise UserError("Unsupported command.")
    accepted()


register = func(u, "RegisterHotKey", w.BOOL, w.HWND, c.c_int, w.UINT, w.UINT)
unregister = func(u, "UnregisterHotKey", w.BOOL, w.HWND, c.c_int)


class MonitorInfo(c.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("area", w.RECT),
        ("work", w.RECT),
        ("flags", w.DWORD),
        ("name", w.WCHAR * 32),
    ]


monitor_at = func(u, "MonitorFromPoint", w.HANDLE, w.POINT, w.DWORD)
monitor_info = func(u, "GetMonitorInfoW", w.BOOL, w.HANDLE, c.POINTER(MonitorInfo))


window_monitor = func(u, "MonitorFromWindow", w.HANDLE, w.HWND, w.DWORD)


def monitor_point(hwnd):
    """A native point on the monitor containing the largest visible portion."""
    handle = window_monitor(hwnd, 0)
    info = MonitorInfo()
    info.size = c.sizeof(info)
    if not handle or not monitor_info(handle, c.byref(info)):
        return None
    r = info.area
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2


def screen_rect(screen):
    # Windows Qt retains native monitor origins even at fractional DPI.
    from .voice_commands import Box

    g = screen.geometry()
    handle = monitor_at(w.POINT(g.x() + 1, g.y() + 1), 0)
    info = MonitorInfo()
    info.size = c.sizeof(info)
    if not handle or not monitor_info(handle, c.byref(info)):
        raise UserError("Could not match this monitor. Check Windows display settings.")
    r = info.area
    if (g.x(), g.y()) != (r.left, r.top):
        raise UserError("Monitor positions have changed. Please restart Desktop Voice.")
    return Box(r.left, r.top, r.right - r.left, r.bottom - r.top)
