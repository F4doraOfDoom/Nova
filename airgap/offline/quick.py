"""Short, local typed commands. The one-line parser never falls back to a web search or a shell."""

from __future__ import annotations

import re
from dataclasses import replace

from . import UserError, launch, windows
from .desktop_voice import describe
from .everyday import CHROME_ONLY
from .timings import Timeline
from .voice_commands import BROWSER_KEYS, Command, parse


def request(text):
    cmd = parse(text)
    if cmd and cmd.kind in ("chrome", "site", "link", "label", "locate"):
        if cmd.kind == "link":
            launch.website(cmd.value)
        if cmd.kind == "site":
            url = launch.saved_site()
            if not url:
                raise UserError(
                    "Save a website in Desktop voice, or enter “open https://your-address in Chrome”."
                )
            cmd = replace(cmd, value=launch.voice_url(url))
        return cmd
    if cmd and cmd.kind == "key" and cmd.value in BROWSER_KEYS:
        return cmd
    if re.fullmatch(r"https?://\S+", text, re.I):
        return Command("link", launch.website(text))
    return None


def browser_target(app):
    from . import voice_win as win

    if app:
        if app.lower().removesuffix(".exe") + ".exe" not in win.BROWSERS:
            raise UserError("For a tab command, select a browser or leave Target app empty.")
        return windows.select_window(app)
    for name, hwnd, pid in windows.windows_by_name():
        if name.lower() in win.BROWSERS:
            item = win.identify(hwnd)
            if item and item.pid == pid:
                return item
    return None


def handle(window, task):
    """Return true only for a recognized command. A preview never activates a window."""
    from . import voice_win as win

    cmd = request(task.text)
    if cmd is None:
        return False
    bound = None
    visual = cmd.kind in ("label", "locate")
    if visual:
        if not task.app:
            raise UserError(
                "Select a running target app for a label lookup, or use Desktop voice on the active window."
            )
        if not re.fullmatch(r"[\w .()-]{1,160}", task.app) or task.app.startswith("-"):
            raise UserError("Select the target from the list.")
        bound = windows.select_window(task.app)
    elif cmd.kind == "key":
        if cmd.value in CHROME_ONLY and task.app and task.app.lower().removesuffix(".exe") != "chrome":
            raise UserError("This request names Chrome. Switch to Chrome first.")
        bound = browser_target("chrome.exe" if cmd.value in CHROME_ONLY else task.app)
        if not bound:
            if cmd.value != "new tab":
                raise UserError("Open a browser first.")
            cmd = Command("chrome")
    if not bound and task.app and task.app.lower().removesuffix(".exe") != "chrome":
        raise UserError("This opens Chrome. Clear Target app or select chrome.exe.")
    title = win.title(bound) if bound else "Google Chrome"
    instructions = describe(cmd)
    detail = f"{instructions}\n\n"
    if bound:
        detail += f"Bring this window to the front   ·   \u2068{title}\u2069   ·   PID {bound.pid}\n"
        if visual:
            detail += (
                "Read controls, then visible pixels inside that window if needed. Match one exact label locally. "
                "Check that the named control is safe to use. "
            )
        detail += "No server request. Stop with Ctrl+Alt+F10."
    else:
        detail += "Chrome can use the network and your browser profile. Nova makes no model request."
    if task.mode == "dry-run":
        window.results.setPlainText(detail)
        window.footer.setText("Preview only   ·   No input sent")
        return True
    if not window.approve_request("Review command", "Run on this PC", detail, "Run command"):
        return True
    if bound:
        windows.ensure_foreground(bound, allow_activation=True)
        if win.front() != bound.hwnd or win.title(bound) != title:
            raise UserError("The approved window changed. Check the target and try again.")
    meter = Timeline("typed_label" if visual else "typed", "observe" if visual else "check", window.bench.feed)
    window.results.clear()
    window.meter = meter

    def work(status, stop):
        try:
            if stop.is_set():
                raise UserError("Stopped.")
            if not bound:
                if cmd.kind == "site" and launch.saved_site() != cmd.value:
                    raise UserError("Website changed. Try again.")
                meter.enter("dispatch")
                if cmd.kind == "chrome":
                    launch.blank(stop)
                else:
                    launch.chrome(cmd.value, stop)
                meter.finish("launch")
                return "Launch requested. Check Chrome for the page."
            origin = win.stamp()
            if origin[0] != bound.hwnd or win.identify(origin[0]) != bound:
                raise UserError("The target changed.")
            if visual:
                from .locator import plan as locate

                plan = locate(cmd, origin)
                meter.enter("check")
            else:
                plan = win.plan(cmd, origin)
            if plan.target.pid != bound.pid or win.title(bound) != title:
                raise UserError("The focused control belongs to another window. Check the target.")
            meter.enter("dispatch")
            outcome = "pointer" if cmd.kind == "locate" else "sent"
            win.execute(plan, stop, lambda: meter.finish(outcome))
            return (
                ("Pointed to the label" if outcome == "pointer" else "Input sent")
                + ("   ·   " + plan.evidence.source if plan.evidence else "")
                + ". Review the result in the app."
            )
        except BaseException:
            meter.finish("stopped" if stop.is_set() else "failed")
            raise

    window.begin("quick", "Looking for a label…" if visual else "Running on this PC…", work)
    return True
