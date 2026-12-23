"""Local Win32 practice document. The supervisor owns stdin and drains JSONL on stdout."""

import ctypes as ct
import json
import os
import sys
import threading
import time
import traceback
from ctypes import wintypes as w
from pathlib import Path

TITLE = "Nova Practice"
IDS = {"first": 101, "second": 102, "save": 103, "new_chat": 104, "scroll": 105}
BUTTONS = {"save": "Save", "new_chat": "New Chat"}
NOTES = (
    "The sun dips below the ridge.",
    "השמש שוקעת מאחורי ההרים.",
    "The first stars appear.",
    "הכוכבים הראשונים מופיעים.",
    "We turn the telescope east.",
    "אנחנו מכוונים את הטלסקופ מזרחה.",
    "The moon rises over the valley.",
    "הירח עולה מעל העמק.",
    "A meteor crosses the sky.",
    "מטאור חוצה את השמיים.",
    "We sketch the constellations.",
    "אנחנו מציירים את קבוצות הכוכבים.",
)

# Pointer-sized declarations matter even for APIs returning a GDI object.
H, U, INT, S = w.HANDLE, w.UINT, ct.c_int, w.LPCWSTR
R = ct.POINTER(w.RECT)
Proc = ct.WINFUNCTYPE(w.LPARAM, H, U, w.WPARAM, w.LPARAM)


class WindowClass(ct.Structure):
    _fields_ = [
        ("style", U),
        ("proc", Proc),
        ("class_extra", INT),
        ("window_extra", INT),
        ("instance", H),
        ("icon", H),
        ("cursor", H),
        ("background", H),
        ("menu", S),
        ("name", S),
    ]


class Paint(ct.Structure):
    _fields_ = [
        ("dc", H),
        ("erase", INT),
        ("rect", w.RECT),
        ("restore", INT),
        ("update", INT),
        ("reserved", w.BYTE * 32),
    ]


class DrawItem(ct.Structure):
    _fields_ = [
        ("kind", U),
        ("id", U),
        ("item", U),
        ("action", U),
        ("state", U),
        ("hwnd", H),
        ("dc", H),
        ("rect", w.RECT),
        ("data", w.WPARAM),
    ]


user = ct.WinDLL("user32", use_last_error=True)
gdi = ct.WinDLL("gdi32", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)


def bind(func, result, *args):
    func.restype, func.argtypes = result, args


bind(kernel.GetModuleHandleW, H, S)
bind(user.SetProcessDpiAwarenessContext, INT, H)
bind(user.GetSystemMetrics, INT, INT)
bind(user.LoadCursorW, H, H, H)
bind(user.RegisterClassW, w.WORD, ct.POINTER(WindowClass))
bind(user.CreateWindowExW, H, U, S, S, U, INT, INT, INT, INT, H, H, H, H)
bind(user.ShowWindow, INT, H, INT)
bind(user.UpdateWindow, INT, H)
bind(user.GetFocus, H)
bind(user.GetKeyState, ct.c_short, INT)
bind(user.GetForegroundWindow, H)
bind(user.SetFocus, H, H)
bind(user.PostMessageW, w.BOOL, H, w.UINT, w.WPARAM, w.LPARAM)
SHIFT_FIELD = 0x8000 + 52  # WM_APP, only accepted on the isolated fixture
bind(user.GetWindowRect, INT, H, R)
bind(user.GetWindowTextLengthW, INT, H)
bind(user.GetWindowTextW, INT, H, w.LPWSTR, INT)
bind(user.SendMessageW, w.LPARAM, H, U, w.WPARAM, w.LPARAM)
bind(user.PostQuitMessage, None, INT)
bind(user.DefWindowProcW, w.LPARAM, H, U, w.WPARAM, w.LPARAM)
bind(user.GetMessageW, INT, ct.POINTER(w.MSG), H, U, U)
bind(user.TranslateMessage, INT, ct.POINTER(w.MSG))
bind(user.DispatchMessageW, w.LPARAM, ct.POINTER(w.MSG))
bind(user.InvalidateRect, INT, H, R, INT)
bind(user.BeginPaint, H, H, ct.POINTER(Paint))
bind(user.EndPaint, INT, H, ct.POINTER(Paint))
bind(user.DrawTextW, INT, H, S, INT, R, U)
bind(gdi.CreateFontW, H, *([INT] * 13), S)
bind(gdi.CreateSolidBrush, H, U)
bind(gdi.GetStockObject, H, INT)
bind(gdi.SelectObject, H, H, H)
bind(gdi.RoundRect, INT, H, INT, INT, INT, INT, INT, INT)
bind(gdi.SetTextColor, U, H, U)
bind(gdi.SetBkColor, U, H, U)
bind(gdi.SetBkMode, INT, H, INT)
bind(gdi.SaveDC, INT, H)
bind(gdi.RestoreDC, INT, H, INT)


def checked(value):
    if not value:
        raise ct.WinError(ct.get_last_error())
    return value


def rgb(hex_color):
    return int.from_bytes(bytes.fromhex(hex_color), "little")


SKY, PANEL, INK = rgb("091123"), rgb("121F37"), rgb("09162B")
WHITE, MUTED, CYAN = rgb("F3F8FF"), rgb("B1C3DF"), rgb("6DE3FA")
EDGE, BLUE = rgb("344A69"), rgb("366992")


def read_edit(hwnd):
    buf = ct.create_unicode_buffer(user.GetWindowTextLengthW(hwnd) + 1)
    user.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


class Practice:
    def __init__(self):
        self.width = user.GetSystemMetrics(0)
        self.height = user.GetSystemMetrics(1)
        self.handles = {}
        self.rects = {}
        self.counts = dict.fromkeys((*IDS, "focus", "foreground"), 0)
        self.last_focus = "first"
        self.input_number = 0
        self.previous = None
        self.active = False
        self.scale = min(self.width / 1120, (self.height - 145) / 616)
        self.left = (self.width - self.px(1040)) // 2
        self.top = 145 + (self.height - 145 - self.px(592)) // 2
        self.brushes = {
            color: checked(gdi.CreateSolidBrush(color)) for color in (SKY, PANEL, INK, EDGE, CYAN, BLUE)
        }
        self.fonts = {}
        for name, size, weight in (
            ("title", 43, 650),
            ("heading", 26, 600),
            ("label", 18, 600),
            ("body", 19, 400),
            ("field", 25, 400),
            ("button", 21, 600),
        ):
            self.fonts[name] = checked(
                gdi.CreateFontW(-self.px(size), 0, 0, 0, weight, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
            )

    def px(self, n):
        return round(n * self.scale)

    def box(self, x, y, width, height):
        return w.RECT(
            self.left + self.px(x),
            self.top + self.px(y),
            self.left + self.px(x + width),
            self.top + self.px(y + height),
        )

    def create(self):
        instance = kernel.GetModuleHandleW(None)
        self.callback = Proc(self.window_proc)
        cls = WindowClass(
            proc=self.callback, instance=instance, cursor=user.LoadCursorW(None, 32512), name="NovaPractice"
        )
        checked(user.RegisterClassW(ct.byref(cls)))
        # WS_POPUP | WS_CLIPCHILDREN. Only the parent paints the surrounding document.
        self.root = checked(
            user.CreateWindowExW(
                0, cls.name, TITLE, 0x82000000, 0, 0, self.width, self.height, None, None, instance, None
            )
        )
        notes = "\r\n".join(f"{i + 1:03}     {NOTES[i % len(NOTES)]}" for i in range(180))
        # Native EDIT controls. The reading pane is multiline, read-only and vertically scrollable.
        for key, box, flags, value, font in (
            ("first", (43, 238, 464, 34), 0x80, "", "field"),
            ("second", (43, 353, 464, 34), 0x80, "", "field"),
            ("scroll", (606, 187, 406, 330), 0x00200844, notes, "body"),
            ("save", (28, 446, 235, 58), 0x400B, BUTTONS["save"], "button"),
            ("new_chat", (287, 446, 235, 58), 0x400B, BUTTONS["new_chat"], "button"),
        ):
            r = self.box(*box)
            kind = "BUTTON" if key in BUTTONS else "EDIT"  # BS_NOTIFY | BS_OWNERDRAW
            child = checked(
                user.CreateWindowExW(
                    0,
                    kind,
                    value,
                    0x50010000 | flags,
                    r.left,
                    r.top,
                    r.right - r.left,
                    r.bottom - r.top,
                    self.root,
                    IDS[key],
                    instance,
                    None,
                )
            )
            self.handles[key] = child
            user.SendMessageW(child, 0x30, self.fonts[font], 0)  # WM_SETFONT
        user.ShowWindow(self.root, 5)
        user.SetFocus(self.handles["first"])
        user.UpdateWindow(self.root)
        for key, child in self.handles.items():
            rect = w.RECT()
            checked(user.GetWindowRect(child, ct.byref(rect)))
            self.rects[key] = [rect.left, rect.top, rect.right, rect.bottom]
        self.active = True
        self.record("ready")

    def record(self, event=None):
        if not self.active:
            return
        t = time.perf_counter()
        state = {
            "first": read_edit(self.handles["first"]),
            "second": read_edit(self.handles["second"]),
            "scroll": user.SendMessageW(self.handles["scroll"], 0xCE, 0, 0),  # EM_GETFIRSTVISIBLELINE
            "focus": user.GetFocus() or 0,
            "foreground": user.GetForegroundWindow() or 0,
        }
        for key, child in self.handles.items():
            if state["focus"] == child:
                self.last_focus = key
                break
        # EN_CHANGE and BN_CLICKED are synchronous. Focus and scroll notifications
        # can arrive before the change, so also sample after dispatch.
        events = [event] if event else []
        if self.previous is not None:
            events.extend(k for k, v in state.items() if v != self.previous[k] and k != event)
        self.previous = state
        for name in events:
            if name != "ready":
                self.counts[name] += 1
            data = dict(
                event=name,
                seq=sum(self.counts.values()),
                t=t,
                hwnd=self.root,
                handles=self.handles,
                rects=self.rects,
                scroll_rect=self.rects["scroll"],
                counts=self.counts,
                save=self.counts["save"],
                new_chat=self.counts["new_chat"],
                **state,
            )
            print(json.dumps(data, separators=(",", ":")), flush=True)
            if name in ("focus", "save", "new_chat", "scroll"):
                user.InvalidateRect(self.root, None, 0)

    def fill(self, dc, r, color, radius=10):
        gdi.SelectObject(dc, gdi.GetStockObject(8))  # NULL_PEN
        gdi.SelectObject(dc, self.brushes[color])
        d = self.px(radius * 2)
        gdi.RoundRect(dc, r.left, r.top, r.right, r.bottom, d, d)

    def text(self, dc, rect, string, font, color, align=0):
        gdi.SetBkMode(dc, 1)
        gdi.SetTextColor(dc, color)
        gdi.SelectObject(dc, self.fonts[font])
        user.DrawTextW(dc, string, -1, ct.byref(rect), 0x824 | align)  # single line, centered vertically

    def paint(self, dc):
        b = self.box
        self.fill(dc, w.RECT(0, 0, self.width, self.height), SKY, 0)
        self.text(dc, b(0, 0, 460, 70), TITLE, "title", WHITE)
        self.fill(dc, b(0, 93, 550, 485), PANEL, 19)
        self.fill(dc, b(578, 93, 462, 485), PANEL, 19)
        self.text(dc, b(28, 115, 490, 40), "Draft", "heading", WHITE)
        self.text(dc, b(606, 115, 406, 40), "Observing notes", "heading", WHITE)
        self.text(dc, b(606, 115, 406, 40), "תצפיות", "heading", CYAN, 2)
        self.fill(dc, b(606, 167, 406, 1), EDGE, 0)
        for key, label, y in (("first", "Title", 222), ("second", "Message", 337)):
            focused = user.GetFocus() == self.handles.get(key)
            self.text(dc, b(28, y - 40, 490, 30), label, "label", CYAN if focused else MUTED)
            self.fill(dc, b(28, y, 494, 66), CYAN if focused else EDGE)
            self.fill(dc, b(30, y + 2, 490, 62), INK, 8)
        for key, x in (("save", 28), ("new_chat", 287)):
            n = self.counts[key]
            label = f"{n} click" + ("" if n == 1 else "s")
            self.text(dc, b(x, 512, 235, 38), label, "label", CYAN if n else MUTED, 1)
        line = self.previous["scroll"] + 1 if self.previous else 1
        self.text(dc, b(606, 528, 406, 32), f"Line {line:03}", "label", MUTED)

    def window_proc(self, hwnd, msg, wp, lp):
        try:
            if msg == SHIFT_FIELD:
                if (hwnd != self.root or not self.active or user.GetForegroundWindow() != self.root
                        or user.GetFocus() != self.handles["second"] or self.shifted):
                    os._exit(2)
                self.shifted = True
                user.SetFocus(self.handles["first"])
                self.record()
                return 0
            if msg == 0xF:  # WM_PAINT
                paint = Paint()
                dc = user.BeginPaint(hwnd, ct.byref(paint))
                try:
                    self.paint(dc)
                finally:
                    user.EndPaint(hwnd, ct.byref(paint))
                return 0
            if msg in (0x133, 0x138):  # WM_CTLCOLOREDIT, WM_CTLCOLORSTATIC (read-only EDIT)
                bg = PANEL if msg == 0x138 else INK
                gdi.SetTextColor(wp, WHITE)
                gdi.SetBkColor(wp, bg)
                return self.brushes[bg]
            if msg == 0x2B:  # WM_DRAWITEM only changes the native button's appearance.
                item = ct.cast(lp, ct.POINTER(DrawItem)).contents
                key = next(k for k in BUTTONS if IDS[k] == wp)
                saved = gdi.SaveDC(item.dc)
                bg = CYAN if key == "save" else EDGE
                self.fill(item.dc, item.rect, PANEL, 0)
                self.fill(item.dc, item.rect, BLUE if item.state & 1 else bg)
                self.text(item.dc, item.rect, BUTTONS[key], "button", INK if bg == CYAN else WHITE, 1)
                gdi.RestoreDC(item.dc, saved)
                return 1
            if msg == 0x111 and lp:  # WM_COMMAND from a child, never a menu or accelerator
                code = wp >> 16
                for key, child in self.handles.items():
                    if lp == child and (wp & 0xFFFF) == IDS[key]:
                        if key in BUTTONS and code == 0:  # BN_CLICKED
                            self.record(key)
                        elif key in BUTTONS and code == 5:  # BN_DOUBLECLICKED
                            self.input_event("double", key)
                        elif key in ("first", "second") and code == 0x300:  # EN_CHANGE
                            self.record(key)
                        else:
                            self.record()
                        break
                return 0
            if msg == 6:  # WM_ACTIVATE
                if wp & 0xFFFF and self.last_focus in self.handles:
                    user.SetFocus(self.handles[self.last_focus])
                self.record()
                return 0
            if msg == 2:  # WM_DESTROY
                self.active = False
                user.PostQuitMessage(0)
                return 0
            return user.DefWindowProcW(hwnd, msg, wp, lp)
        except BaseException:
            # ctypes otherwise prints and swallows callback failures.
            traceback.print_exc()
            os._exit(1)

    def input_event(self, kind, target):
        if not self.active:
            return
        self.input_number += 1
        raw = dict(n=self.input_number, kind=kind, target=target)
        print(json.dumps(dict(event="input", raw=raw, observed=time.perf_counter()), separators=(",", ":")), flush=True)

    def run(self):
        # The isolated interpreter omits the script directory by default.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from physical import KEY_DOWN, TAB, classify

        self.create()
        targets = {child: key for key, child in self.handles.items()}
        targets[self.root] = "root"
        msg = w.MSG()
        while True:
            result = user.GetMessageW(ct.byref(msg), None, 0, 0)
            if result < 0:
                raise ct.WinError(ct.get_last_error())
            if not result:
                return
            # Observe our own message queue only. GetKeyState reflects the
            # modifiers at retrieval, even after a complete chord was sent.
            if msg.hWnd in targets:
                relevant = KEY_DOWN <= msg.message <= 0x109 or 0x201 <= msg.message <= 0x20E
                modified = relevant and any(user.GetKeyState(key) < 0 for key in (16, 17, 18, 91, 92))
                kind = classify(msg.message, msg.wParam, msg.lParam, modified)
                if kind:
                    self.input_event(kind, targets[msg.hWnd])
            if msg.message == KEY_DOWN and msg.wParam == TAB and msg.hWnd in targets:
                target = "second" if user.GetFocus() == self.handles["first"] else "first"
                user.SetFocus(self.handles[target])
            else:
                user.TranslateMessage(ct.byref(msg))
                user.DispatchMessageW(ct.byref(msg))
            self.record()


def monitor_parent(practice):
    # The sole adversarial setup event is an editor focus change internal
    # to this window. This pipe cannot supply a key, click, target or text.
    signal = os.read(0, 1)
    if signal:
        if signal != b"R" or not getattr(practice, "root", None) or not user.PostMessageW(practice.root, SHIFT_FIELD, 0, 0):
            os._exit(2)
        if os.read(0, 1):
            os._exit(2)
    os._exit(0)


if __name__ == "__main__":
    if sys.argv[1:] != ["--fixture"] or sys.stdin.isatty():
        sys.exit("Requires --fixture and supervisor pipe")
    checked(user.SetProcessDpiAwarenessContext(-4))
    practice = Practice()
    practice.shifted = False
    threading.Thread(target=monitor_parent, args=(practice,), daemon=True).start()
    practice.run()
