"""Windows QA only. Read Nova's public UI Automation surface from another process.

Use UIA InvokePattern only for the initial two setup screens. Nothing in this
module can invoke the floating voice bar's action approval or alter a challenge.
The desktop fixture, not a status label, is authoritative for action delivery.
"""

import ctypes as c
from contextlib import contextmanager
from ctypes import wintypes as w
from uuid import UUID

P = c.c_void_p
INT = c.c_int32
ole = c.OleDLL("ole32")
bstr = c.WinDLL("oleaut32")
bstr.SysFreeString.argtypes = [P]
bstr.SysFreeString.restype = None
user = c.WinDLL("user32")
process = user.GetWindowThreadProcessId
process.argtypes = [w.HWND, c.POINTER(w.DWORD)]
process.restype = w.DWORD
visible = user.IsWindowVisible
visible.argtypes = [w.HWND]
visible.restype = w.BOOL
get_title = user.GetWindowTextW
get_title.argtypes = [w.HWND, w.LPWSTR, c.c_int]
get_title.restype = INT
enumproc = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
enum = user.EnumWindows
enum.argtypes = [enumproc, w.LPARAM]
enum.restype = w.BOOL

SETUP = {
    "Nova — The air-gapped Skyfall": ("Hands-free", "Start listening"),
    "Start desktop voice?": ("Start voice",),
}
BAR = "Nova voice controls"


def guid(text):
    return c.create_string_buffer(UUID(text).bytes_le)


def raw(obj, slot, *types):
    if not obj or not obj.value:
        raise RuntimeError("Missing UI Automation object")
    return c.WINFUNCTYPE(INT, P, *types)(c.cast(obj, c.POINTER(c.POINTER(P)))[0][slot])


def call(obj, slot, *args):
    # Slots follow the Windows SDK UIAutomationClient.h vtables, including IUnknown.
    hr = raw(obj, slot, *(type(v) for v in args))(obj, *args)
    if hr < 0:
        raise OSError(f"UI Automation call {slot} failed (0x{hr & 0xFFFFFFFF:08X})")


def get(obj, slot, *args, kind=INT):
    result = kind()
    call(obj, slot, *args, c.pointer(result))
    return result


@contextmanager
def owned(obj):
    try:
        yield obj
    finally:
        if obj:
            raw(obj, 2)(obj)  # IUnknown::Release


def name_of(elem):
    text = get(elem, 23, kind=P)
    try:
        return c.wstring_at(text) if text else ""
    finally:
        bstr.SysFreeString(text)


def title(hwnd, pid):
    current = w.DWORD()
    if not visible(hwnd) or not process(hwnd, c.byref(current)) or (pid is not None and current.value != pid):
        return ""
    text = c.create_unicode_buffer(160)
    get_title(hwnd, text, len(text))
    return text.value


def windows(pid):
    found = []

    @enumproc
    def visit(hwnd, _):
        if label := title(hwnd, pid):
            found.append((hwnd, label))
        return True

    if not enum(visit, 0):
        raise RuntimeError("Window enumeration failed")
    return found


class Observer:
    """One COM apartment on an independent observer thread. No application hooks."""

    def __init__(self, pid):
        self.pid = pid
        ole.CoInitializeEx(None, 0)
        self.tree = P()
        ole.CoCreateInstance(
            guid("ff48dba4-60ef-4201-aa87-54103eef594e"),
            None,
            1,
            guid("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee"),
            c.byref(self.tree),
        )
        self.true = get(self.tree, 21, kind=P)
        self.armed = False

    @contextmanager
    def elements(self, hwnd):
        with (
            owned(get(self.tree, 6, P(hwnd), kind=P)) as root,
            owned(get(root, 6, INT(4), self.true, kind=P)) as array,
        ):
            size = get(array, 3).value
            if size not in range(1, 800):
                raise OSError("Window is not ready")
            yield array, size

    def stopped(self, hwnd):
        """Wait for actual capture teardown and an error-free return to Desktop."""
        if not self.armed or title(hwnd, self.pid) != "Nova — The air-gapped Skyfall":
            return False
        labels = set()
        with self.elements(hwnd) as (array, size):
            for index in range(size):
                with owned(get(array, 4, INT(index), kind=P)) as elem:
                    if get(elem, 20).value == self.pid and get(elem, 21).value == 50020:
                        labels.add(name_of(elem))
        return {"Desktop control stopped", "Microphone off"}.issubset(labels)

    def panel(self, hwnd):
        if title(hwnd, self.pid) != BAR:
            raise OSError("Voice controls closed")
        rows = []
        with self.elements(hwnd) as (array, size):
            for index in range(size):
                with owned(get(array, 4, INT(index), kind=P)) as elem:
                    if get(elem, 21).value not in (50000, 50002, 50020) or get(elem, 38).value:
                        continue
                    if get(elem, 20).value != self.pid:
                        raise RuntimeError("Unexpected control owner")
                    name = name_of(elem)
                    rect = get(elem, 43, kind=w.RECT)
                    if name and rect.right > rect.left and rect.bottom > rect.top:
                        rows.append([name, *[rect.left, rect.top, rect.right, rect.bottom]])
        return rows

    def setup(self, hwnd, action):
        page = title(hwnd, self.pid)
        if self.armed or action not in SETUP.get(page, ()):
            raise RuntimeError("UI driver cannot operate this button")
        with self.elements(hwnd) as (array, size):
            candidates = []
            for index in range(size):
                with owned(get(array, 4, INT(index), kind=P)) as elem:
                    if get(elem, 21).value in (50000, 50002, 50013) and name_of(elem) == action:
                        candidates.append(index)
            if len(candidates) != 1:
                return False
            with owned(get(array, 4, INT(candidates[0]), kind=P)) as button:
                if (
                    title(hwnd, self.pid) != page
                    or name_of(button) != action
                    or get(button, 20).value != self.pid
                ):
                    raise RuntimeError("The setup window changed")
                if not get(button, 28).value:
                    return False
                with owned(get(button, 16, INT(10000), kind=P)) as pattern:
                    # An Invoke error does not tell us whether the click was
                    # delivered. Retrying could press an irreversible button twice.
                    if action == "Start voice":
                        self.armed = True
                    call(pattern, 3)
            return True
