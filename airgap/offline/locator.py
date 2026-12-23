"""Exact, foreground-only control lookup. No desktop streaming or remote calls."""

from __future__ import annotations

import ctypes as c
import hashlib
import re
import struct
import subprocess
from ctypes import wintypes as w
from dataclasses import dataclass, replace

from . import RUNTIME, UserError
from . import voice_win as win
from .sight import MISSING, Region, labels, reader

OCR_SOURCE = "Local OCR · boxed text"
BAD = "Window or label changed. Repeat the request."
NO_FRAME = "Windows couldn't read this window. Bring it to the front and repeat the button name."
rectangle = win.func(win.u, "GetWindowRect", w.BOOL, w.HWND, c.POINTER(w.RECT))
get_dc = win.func(win.u, "GetDC", w.HDC, w.HWND)
release_dc = win.func(win.u, "ReleaseDC", c.c_int, w.HWND, w.HDC)
gdi = c.WinDLL("gdi32", use_last_error=True)
make_dc = win.func(gdi, "CreateCompatibleDC", w.HDC, w.HDC)
delete_dc = win.func(gdi, "DeleteDC", w.BOOL, w.HDC)
select = win.func(gdi, "SelectObject", w.HANDLE, w.HDC, w.HANDLE)
free = win.func(gdi, "DeleteObject", w.BOOL, w.HANDLE)
dib = win.func(
    gdi, "CreateDIBSection", w.HANDLE, w.HDC, c.c_char_p, w.UINT, c.POINTER(c.c_void_p), w.HANDLE, w.DWORD
)
blit = win.func(
    gdi, "BitBlt", w.BOOL, w.HDC, c.c_int, c.c_int, c.c_int, c.c_int, w.HDC, c.c_int, c.c_int, w.DWORD
)
flush = win.func(gdi, "GdiFlush", w.BOOL)


def capture(area):
    """Copy exactly this bounded region of the visible desktop, in physical pixels."""
    from PIL import Image

    x, y = area.left, area.top
    width, height = area.right - x, area.bottom - y
    if min(width, height) < 1 or max(width, height) > 8192 or width * height > 16777216:
        raise UserError(NO_FRAME)
    dc = get_dc(None)
    buf = bitmap = old = None
    try:
        if not dc:
            raise UserError(NO_FRAME)
        buf = make_dc(dc)
        if not buf:
            raise UserError(NO_FRAME)
        info = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = c.c_void_p()
        bitmap = dib(dc, info, 0, c.byref(bits), None, 0)
        if not (bitmap and bits.value):
            raise UserError(NO_FRAME)
        old = select(buf, bitmap)
        if old == c.c_void_p(-1).value:
            old = None
        if not old or not blit(buf, 0, 0, width, height, dc, x, y, 0x00CC0020 | 0x40000000) or not flush():
            raise UserError(NO_FRAME)
        return Image.frombytes(
            "RGB", (width, height), c.string_at(bits.value, width * height * 4), "raw", "BGRX"
        )
    finally:
        if old:
            select(buf, old)
        if bitmap:
            free(bitmap)
        if buf:
            delete_dc(buf)
        if dc:
            release_dc(None, dc)


def area_for(target):
    if not target or win.front() != target.hwnd or win.identify(target.hwnd) != target:
        raise UserError(BAD)
    r = w.RECT()
    if not rectangle(target.hwnd, c.byref(r)) or win.is_minimized(target.hwnd):
        raise UserError(NO_FRAME)
    x, y = win.metrics(76), win.metrics(77)
    a = Region(
        max(x, r.left), max(y, r.top), min(x + win.metrics(78), r.right), min(y + win.metrics(79), r.bottom)
    )
    if a.right <= a.left or a.bottom <= a.top:
        raise UserError(NO_FRAME)
    return a


ROLES = frozenset(("button", "field", "link", "tab"))


def accessible(target, text, role=""):
    """Send only the approved label via stdin, never a command-line argument."""
    if role and role not in ROLES:
        raise UserError(MISSING)
    names = labels(text)
    query = "\n".join((f"@role:{role}", *names) if role else names).encode()
    try:
        test = subprocess.run(
            [str(RUNTIME / "FreefallControls.exe"), "--nova-find-label", str(target.hwnd), str(target.pid)],
            input=query,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=1.5,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired:
        raise UserError(
            "The window is still busy. Wait for it to respond and repeat the button name."
        ) from None
    except OSError:
        raise UserError("Run Offline check to verify the control reader.") from None
    if test.returncode == 5 and not test.stdout and not role:
        return None
    if test.returncode == 7 and not role and len(test.stdout) <= 27 and test.stdout.isascii():
        choices = test.stdout.decode("ascii").split(" ")
        if 2 <= len(choices) == len(set(choices)) and ROLES.issuperset(choices):
            examples = " or ".join(f"“click the \u2068{text}\u2069 {choice}”" for choice in choices)
            raise UserError(f"More than one match. Say {examples}.")
    if role and test.returncode in (5, 6):
        raise UserError(
            f"I couldn't identify a unique {role} with that name. Check the label in the active window."
        )
    if test.returncode != 0 or not re.fullmatch(
        rb"-?[0-9]{1,8}(?: -?[0-9]{1,8}){3} (?:[a-f0-9]{8}){17,80}", test.stdout
    ):
        raise UserError(MISSING)
    *coordinates, runtime_id = test.stdout.split()
    return Region(*map(int, coordinates)), runtime_id


def view(target, text, *, expected=None, role=""):
    area = area_for(target)
    match = accessible(target, text, role)
    if match is None:
        # Losing the UIA control after approval must not switch to OCR.
        if role or (expected and expected.source != OCR_SOURCE):
            raise UserError(BAD)
        if area_for(target) != area:
            raise UserError(BAD)
        image = capture(area)
        local = reader().find_unchanged(image, text)
        place = Region(
            local.left + area.left, local.top + area.top, local.right + area.left, local.bottom + area.top
        )
        source = OCR_SOURCE
    else:
        place, signature = match
        source = "Windows"
    if (
        area_for(target) != area
        or not area.left <= place.left < place.right <= area.right
        or not area.top <= place.top < place.bottom <= area.bottom
    ):
        raise UserError(BAD)
    x, y = place.center
    child = win.window_at((x, y))
    # Stay inside the foreground root. An owned popup can share a PID
    # without being a child of this window or its approved UIA tree.
    if not child or win.get_parent(child, 2) != target.hwnd:
        raise UserError("That label is covered. Uncover the window and try again.")
    ident = win.identify(child)
    if (
        not ident
        or ident.hwnd != child
        or ident.pid != target.pid
        or ident.created != target.created
        or win.password(child)
    ):
        raise UserError(BAD)
    if match is None:
        # Retain only a digest. Cover the whole text, including long labels
        # where a changing suffix can lie well outside the center patch.
        patch = Region(
            max(area.left, min(place.left, x - 52)),
            max(area.top, min(place.top, y - 18)),
            min(area.right, max(place.right, x + 52)),
            min(area.bottom, max(place.bottom, y + 18)),
        )
        left, top = patch.left - area.left, patch.top - area.top
        original = image.crop((left, top, patch.right - area.left, patch.bottom - area.top)).tobytes()
        if capture(patch).tobytes() != original or area_for(target) != area:
            raise UserError(BAD)
        signature = hashlib.sha256(original).digest()
    return Evidence(target, area, place, text, source, signature, ident, role)


@dataclass(frozen=True)
class Evidence:
    target: win.Identity
    area: Region
    box: Region
    text: str
    source: str
    signature: bytes
    hit: win.Identity
    role: str = ""

    def verify(self):
        if view(self.target, self.text, expected=self, role=self.role) != self:
            raise UserError(BAD)


def plan(cmd, origin):
    if win.stamp() != origin:
        raise UserError(BAD)
    parent = win.identify(origin[0])
    evidence = view(parent, cmd.value, role=cmd.role)
    p = win.plan(cmd, origin, point=evidence.box.center)
    if p.target != evidence.hit or win.stamp() != origin:
        raise UserError(BAD)
    return replace(p, evidence=evidence)
