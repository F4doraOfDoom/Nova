"""Run from the sealed lab CD in a disposable Windows guest. Never import the Nova UI.

The only provisioned app-side inputs are clicks on its initial three setup
buttons (using UI Automation) and conventional mouse positioning on the test
document. The launch closes that control path before accepting speech.
"""

import ctypes as c
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = Path(sys.executable).resolve().parent
APP = RUNTIME.parent
CLOCK = time.perf_counter
LOCK = threading.Lock()
SERIAL = None
LOG = None
RUN = None
SEQ = 0


def require(value, why):
    if not value:
        raise RuntimeError(why)
    return value


def send(kind, **data):
    global SEQ
    with LOCK:
        msg = dict(run=RUN, sequence=SEQ, at=CLOCK(), kind=kind, **data)
        line = ("NOVA_VM " + json.dumps(msg, ensure_ascii=True, separators=(",", ":")) + "\n").encode("ascii")
        LOG.write(line)
        if SERIAL:
            require(SERIAL.write(line) == len(line), "Short serial write")
        SEQ += 1


def check_lab():
    require(
        sys.flags.isolated and sys.platform == "win32" and c.sizeof(c.c_void_p) == 8,
        "Use packaged isolated Windows x64 Python",
    )
    require(
        platform.machine().upper() == "AMD64" and not hasattr(c.WinDLL("ntdll"), "wine_get_version"),
        "Native AMD64 Windows required",
    )
    require(
        os.environ.get("COMPUTERNAME", "").upper() == "NOVA-LAB"
        and os.environ.get("USERNAME", "").upper() == "NOVAQA",
        "Wrong lab account or machine",
    )
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as key:
        require(
            winreg.QueryValueEx(key, "SystemManufacturer")[0].casefold() == "qemu",
            "A disposable QEMU guest is required",
        )
    require(
        c.windll.kernel32.GetDriveTypeW(w.LPCWSTR(HERE.anchor)) == 5, "Run the verifier from a read-only lab CD"
    )
    require(
        c.windll.kernel32.GetDriveTypeW(w.LPCWSTR(APP.anchor)) == 3 and (APP / "Nova.exe").is_file(),
        "Missing local Nova install",
    )
    require(not any(str(p).startswith("\\\\") for p in (HERE, APP)), "Remote storage prohibited")
    require((RUNTIME / "pythonw.exe").is_file() and (APP / "Info/files.sha256").is_file(), "Incomplete kit")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def child_pid(launcher):
    """Bind UIA to the child of this exact launcher, never match by caption alone."""

    class Entry(c.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("usage", w.DWORD),
            ("pid", w.DWORD),
            ("heap", c.c_size_t),
            ("module", w.DWORD),
            ("threads", w.DWORD),
            ("parent", w.DWORD),
            ("priority", w.LONG),
            ("flags", w.DWORD),
            ("name", w.WCHAR * 260),
        ]

    k = c.WinDLL("kernel32", use_last_error=True)
    snapshot = k.CreateToolhelp32Snapshot
    snapshot.argtypes = [w.DWORD, w.DWORD]
    snapshot.restype = w.HANDLE
    h = snapshot(2, 0)
    require(h and h != c.c_void_p(-1).value, "Cannot verify process tree")
    row = Entry()
    row.size = c.sizeof(row)
    found = []
    try:
        step = k.Process32FirstW
        while step(w.HANDLE(h), c.byref(row)):
            if row.parent == launcher.pid and row.name.lower() == "pythonw.exe":
                found.append(row.pid)
            step = k.Process32NextW
    finally:
        k.CloseHandle(w.HANDLE(h))
    if not found:
        return None
    require(len(found) == 1, "More than one Nova process")
    k.OpenProcess.restype = w.HANDLE
    proc = require(k.OpenProcess(0x1000, False, found[0]), "Cannot open Nova")
    try:
        text = c.create_unicode_buffer(1024)
        size = w.DWORD(len(text))
        require(
            k.QueryFullProcessImageNameW(w.HANDLE(proc), 0, text, c.byref(size)),
            "Cannot check Nova's interpreter",
        )
        require(Path(text.value).resolve() == RUNTIME / "pythonw.exe", "Wrong Nova interpreter")
    finally:
        k.CloseHandle(w.HANDLE(proc))
    return found[0]


def fixture_output(proc, win, ctx):
    try:
        for raw in proc.stdout:
            e = json.loads(raw)
            if e["event"] == "input":
                send("input", raw=e["raw"], observed=e["observed"])
                continue
            if e["event"] == "ready":
                require("root" not in ctx, "Second fixture")
                root = win.identify(e["hwnd"])
                require(root and root.pid == proc.pid, "Fixture changed")
                ctx.update(root=root, state=e)
            else:
                ctx["state"] = e
            send("fixture", state=e)
    except Exception as exc:
        send("error", reason=f"Fixture event {type(exc).__name__}")
    finally:
        ctx["lost"] = True


def relay(item):
    line = (
        "NOVA_MATRIX " + json.dumps(item, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
    ).encode("ascii")
    require(len(line) < 8192, "Unexpected replay message")
    LOG.write(line)
    require(SERIAL.write(line) == len(line), "Short replay write")


def replay(mode, environment):
    # A separate isolated process releases all sessions and model memory
    # before the real launcher starts. No code is inserted into Nova.
    relay(dict(kind="begin", run=RUN, mode=mode))
    cmd = [
        sys.executable,
        "-I",
        "-B",
        "-u",
        "-X",
        "utf8",
        str(HERE / "matrix.py"),
        str(HERE / "bank"),
        "--run",
        RUN,
        "--" + mode,
    ]
    with subprocess.Popen(
        cmd,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=LOG,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        result = None
        try:
            for raw in process.stdout:
                require(result is None and len(raw) < 8192, "Unexpected replay output")
                item = json.loads(raw)
                require(item["run"] == RUN and item["mode"] == mode, "Wrong replay")
                if item["kind"] == "case":
                    relay(item)
                else:
                    require(item["kind"] == "summary", "Replay could not finish")
                    result = item
            require(
                result is not None and process.wait(timeout=10) == int(result["status"] == "regression"),
                "Replay process failed",
            )
            relay(result)
        finally:
            if process.poll() is None:
                process.terminate()


def run(mode=None):
    # Only QC uses the CD directory. No changes to retail paths or settings.
    import start

    start.prepare()
    from offline import voice_win as win

    sys.path.insert(0, str(HERE))
    from observer import BAR, Observer, windows

    require(win.own_integrity() == 0x2000, "Run as standard user")
    token = w.HANDLE()
    require(win.token_of(w.HANDLE(-1), 8, c.byref(token)), "Cannot verify user token")
    try:
        kind = w.DWORD()
        used = w.DWORD()
        # TokenElevationTypeDefault excludes UAC's split administrator tokens.
        require(
            win.token_info(token, 18, c.byref(kind), c.sizeof(kind), c.byref(used))
            and kind.value == 1
            and not c.windll.shell32.IsUserAnAdmin(),
            "A standard, non-administrator user is required",
        )
    finally:
        win.close(token)
    require(
        sys.getwindowsversion().build >= 22000 and sys.getwindowsversion().product_type == 1,
        "The Windows 11 client lab is required",
    )
    require(
        win.metrics(80) == 1 and win.metrics(0) >= 1024 and win.metrics(1) >= 720,
        "Expected one visible guest display >=1024x720",
    )
    require(c.windll.user32.SetProcessDpiAwarenessContext(c.c_void_p(-4)), "Cannot bind physical pixels")
    require(
        not any(
            title in (BAR, "Nova Practice", "Nova — The air-gapped Skyfall", "Start desktop voice?")
            for _, title in windows(None)
        ),
        "Another Nova session is open",
    )
    profile = APP.parent / "profile"
    profile.mkdir()
    environment = dict(os.environ, LOCALAPPDATA=str(profile), APPDATA=str(profile))
    send(
        "system",
        build=list(sys.getwindowsversion().platform_version),
        screen=[win.metrics(0), win.metrics(1)],
        nova=digest(APP / "Nova.exe"),
        interpreter=digest(RUNTIME / "pythonw.exe"),
        manifest=digest(APP / "Info/files.sha256"),
    )
    if mode:
        replay(mode, environment)
    ctx = {}
    # Start the practice window first so it regains focus after Nova minimizes.
    fixture = subprocess.Popen(
        [sys.executable, "-I", "-B", "-u", "-X", "utf8", str(HERE / "fixture.py"), "--fixture"],
        env=environment,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=LOG,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    monitor = threading.Thread(target=fixture_output, args=(fixture, win, ctx), daemon=True)
    monitor.start()
    app = None
    try:
        deadline = CLOCK() + 90
        while "root" not in ctx and CLOCK() < deadline:
            require(fixture.poll() is None, "Practice window exited")
            time.sleep(0.1)
        require("root" in ctx, "Missing practice window")
        root = ctx["root"]
        if win.front() != root.hwnd:
            win.activate(root.hwnd)
            time.sleep(1)
        require(win.front() == root.hwnd, "Cannot establish foreground")
        app = subprocess.Popen([str(APP / "Nova.exe")], cwd=APP, env=environment)
        who = None
        deadline = CLOCK() + 90
        while not who and CLOCK() < deadline:
            require(app.poll() is None, "Nova closed at startup")
            who = child_pid(app)
            if not who:
                time.sleep(0.25)
        require(who, "Nova did not start its packaged interpreter")
        send("launched", nova_pid=app.pid, window_pid=who, fixture_pid=fixture.pid)
        observer = Observer(who)
        opening = True
        for page, action in (
            ("Nova — The air-gapped Skyfall", "Hands-free"),
            ("Nova — The air-gapped Skyfall", "Start listening"),
            ("Start desktop voice?", "Start voice"),
        ):
            until = CLOCK() + 240
            while True:
                require(
                    app.poll() is None and not ctx.get("lost") and CLOCK() < until,
                    "Unfinished setup step " + action,
                )
                seen = [h for h, label in windows(who) if label == page]
                if len(seen) == 1:
                    if opening:
                        # Capture the real, untouched landing screen from QEMU
                        # before using accessibility to choose the voice mode.
                        send("main_visible", hwnd=seen[0])
                        # Recheck existence and enabled state via UIA on every
                        # attempt, without a fixed presentation delay.
                        opening = False
                    try:
                        if observer.setup(seen[0], action):
                            break
                    except OSError:
                        if observer.armed:
                            raise
                time.sleep(0.12)
            send("setup", action=action)
        require(observer.armed, "Unconfirmed desktop access")
        last = None
        last_at = 0
        positioned = False
        started = CLOCK()
        failed_since = None
        closing = None
        edited = retargeted = False
        while CLOCK() - started < 1200:
            require(fixture.poll() is None and not ctx.get("lost"), "Practice window stopped responding")
            require(app.poll() is None, "Nova closed unexpectedly")
            bars = [h for h, label in windows(who) if label == BAR]
            require(len(bars) <= 1, "Duplicate Nova voice bars")
            if not bars and positioned:
                closing = closing or CLOCK()
                require(CLOCK() - closing < 40, "Nova did not verify clean microphone shutdown")
                main = [h for h, label in windows(who) if label == "Nova — The air-gapped Skyfall"]
                try:
                    stopped = len(main) == 1 and observer.stopped(main[0])
                except OSError:
                    stopped = False
                if not stopped:
                    time.sleep(0.3)
                    continue
                send("bar_closed", launcher_alive=app.poll() is None, main=True, stopped=True)
                # Keep Nova alive while the host verifies virtual capture stopped.
                # Closing the launcher first would make this check meaningless.
                time.sleep(2.8)
                require(app.poll() is None and observer.stopped(main[0]), "Nova did not stay stopped")
                send("stopped_alive")
                return
            panel = []
            if bars:
                try:
                    panel = observer.panel(bars[0])
                    failed_since = None
                except OSError:
                    failed_since = failed_since or CLOCK()
                    require(CLOCK() - failed_since < 10, "Unobservable panel")
                    time.sleep(0.15)
                    continue
            if not positioned and any("Listening" in row[0] for row in panel):
                # Restore no focus here. Nova must return the user's actual desktop.
                require(
                    win.front() == root.hwnd and win.identify(root.hwnd) == root,
                    "The test document is not in front",
                )
                left, top, right, bottom = ctx["state"]["scroll_rect"]
                point = ((left + right) // 2, (top + bottom) // 2)
                require(c.windll.user32.SetCursorPos(*point) and win.pointer() == point, "Pointer setup failed")
                positioned = True
                send("ready", cursor=point)
            now = CLOCK()
            if not positioned:
                require(now - started < 300, "Microphone did not become ready")
            status = dict(panel=panel, front=win.front() or 0, positioned=positioned)
            # Heartbeats bound the age of the host's approval evidence.
            # Emit more often while an approval is on screen.
            waiting = any(row[0] == "Waiting for approval" for row in panel)
            interval = 0.07 if waiting else 0.55
            if status != last or now - last_at > interval:
                send("panel", **status)
                last, last_at = status, now
            if positioned and ctx["state"]["second"] == "שלום":
                # After a successful bilingual edit, repeat the same request
                # and change fields *inside Practice* while it awaits approval.
                # Do not restore focus or inject input through the host.
                if any(row[0] == "● Listening" for row in panel):
                    edited = True
                if edited and not retargeted and waiting and any("Type “" in row[0] and "שלום" in row[0] for row in panel):
                    require(win.front() == root.hwnd and win.identify(root.hwnd) == root, "Lost practice window")
                    send("retarget")
                    fixture.stdin.write(b"R")
                    fixture.stdin.flush()
                    retargeted = True
            time.sleep(0.065 if waiting else 0.07 if positioned else 0.25)
        raise RuntimeError("Session exceeded its limit")
    finally:
        if app and app.poll() is None:
            # Close only this test launcher's own child. The host also
            # discards the entire guest on test completion or a timeout.
            if proc := child_pid(app):
                for hwnd, label in windows(proc):
                    if label.startswith("Nova —"):
                        c.windll.user32.PostMessageW(w.HWND(hwnd), 16, 0, 0)
        fixture.stdin.close()
        try:
            fixture.wait(timeout=2)
        except subprocess.TimeoutExpired:
            fixture.terminate()
            raise
        monitor.join(5)
        if sys.exc_info()[0] is None:
            require(not monitor.is_alive() and fixture.returncode == 0, "Practice event stream did not close")
            require(app is not None and app.wait(timeout=20) == 0, "Nova launcher did not exit cleanly")


def telemetry_port():
    """Communications devices must be opened exclusively with OPEN_EXISTING."""
    import msvcrt

    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.restype = w.HANDLE
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    handle = create(r"\\.\COM1", 0x40000000, 0, None, 3, 0, None)
    if not handle or handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    except Exception:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "wb", buffering=0)


def main():
    global SERIAL, LOG, RUN
    if len(sys.argv) not in (3, 4) or sys.argv[1] != "--guest" or not re.fullmatch("[0-9a-f]{16}", sys.argv[2]):
        sys.exit("Use the Windows VM host launcher")
    RUN = sys.argv[2]
    mode = sys.argv[3] if len(sys.argv) == 4 else None
    require(mode in (None, "smoke", "clean", "full"), "Invalid audio replay mode")
    check_lab()
    LOG = (APP.parent / "evidence.jsonl").open("xb", buffering=0)
    SERIAL = telemetry_port()
    try:
        send("boot")
        run(mode)
        send("finished")
    except Exception as exc:
        send("error", reason=f"{type(exc).__name__}: {str(exc)[:180]}")
        raise
    finally:
        SERIAL.close()


if __name__ == "__main__":
    main()
