"""Pure assertions for the isolated, synthetic Windows practice desktop."""

import math
import re
from itertools import combinations

from console import check

BUTTONS = ("save", "new_chat")
IDS = ("first", "second", "scroll", *BUTTONS)
SIGNALS = (*IDS, "focus", "foreground")
SETUP = ["Hands-free", "Start listening", "Start voice"]
APPROVE = "Approve the displayed action"
WAITING = "Waiting for approval"
LISTENING = "● Listening"
TITLE = "Nova Practice"
HINT = "Say “Nova, help” or “נובה, עזרה”. · Ctrl+Alt+F10 stops."
DENIED = "Approval cancelled. Repeat the original command. האישור בוטל. חזרו על הפקודה המקורית."
EXPIRED = "Approval expired. Nothing was sent. Repeat the command. פג תוקף האישור. לא בוצעה פעולה."
ACK = {"cancel": "Cancelled. " + HINT, "expiry": EXPIRED, "wrong": DENIED, "stale": DENIED,
       "expired": DENIED, "retarget": "Target changed. Repeat the original command."}
BAR_CONTROLS = frozenset(
    {"Move", "Turn off desktop control and cancel pending actions", "Hands-free", "Push to talk · F8", "Panel"}
)
PROPOSALS = {
    "en_type_hello": ("Type “hello”", "first"),
    "he_type_hello": ("Type “שלום”", "second"),
    "en_tab": ("Tab", "first"),
    "mixed_tab": ("Tab", "first"),
    "en_click_save": ("Click “save”", "save"),
    "he_click_save": ("Click “שמור”", "save"),
    "en_click_new_chat": ("Click “new chat”", "new_chat"),
    "he_click_new_chat": ("Click “שיחה חדשה”", "new_chat"),
}


def clean(text):
    return " ".join(text.translate(dict.fromkeys(map(ord, "\u2067\u2068\u2069\u200b"))).split())


def coordinates(values, n):
    return isinstance(values, (list, tuple)) and len(values) == n and all(type(x) is int for x in values)


def instant(t):
    return type(t) in (int, float) and math.isfinite(t) and t >= 0


def inside(point, box):
    check(coordinates(point, 2), "Invalid pointer.")
    x, y = point
    left, top, right, bottom = box
    return left <= x < right and top <= y < bottom


def in_frame(box, width, height):
    check(coordinates(box, 4), "Invalid control rectangle.")
    left, top, right, bottom = box
    return 0 <= left < right <= width and 0 <= top < bottom <= height


def challenge(panel, state, name):
    """A challenge alone never authorizes audio. Require the complete known prompt."""
    action, control = PROPOSALS[name]
    check(state["foreground"] == state["hwnd"], "Practice lost focus.")
    check(panel.count(WAITING) == panel.count(APPROVE) == 1, "Approval is not ready.")
    check(panel.count("Cancel") == 1 and LISTENING not in panel, "Inconsistent approval UI.")
    if control in BUTTONS:
        left, top, right, bottom = state["rects"][control]
        # Native EDIT and owner-drawn BUTTON rectangles are in physical desktop pixels.
        center = f"{(left + right) // 2}, {(top + bottom) // 2}"
        line = f"{action} · python.exe · Windows · Display 1 · {center} · {TITLE}?"
    else:
        check(state["focus"] == state["handles"][control], "The wrong editor is focused.")
        line = f"{action} · python.exe · {TITLE}?"
    found = [row for row in panel if re.search("confirm|אשר|Expires", row, re.I)]
    check(len(found) == 1, "Expected one complete approval statement.")
    allowed = BAR_CONTROLS | {WAITING, APPROVE, "Cancel", found[0]}
    check(set(panel) <= allowed and len(set(panel)) == len(panel), "Unexpected extra approval text.")
    match = re.fullmatch(
        re.escape(line) + r" Nova, confirm ([35679]) · Expires in ([5-9]|1[0-5]) s\. No action on timeout\. "
        r"נובה, אשר \1 · ללא אישור תוך \2 שניות לא תתבצע פעולה\.",
        found[0],
    )
    check(match and 5 <= int(match[2]) <= 15, "Wrong or stale action, control, code or expiry.")
    return match[1]


def countdown(panel):
    text = " ".join(panel)
    match = re.search(r"Expires in ([1-9]|1[0-5]) s\.", text)
    check(match and "תוך " + match[1] + " שניות" in text, "Invalid expiry countdown.")
    return text.replace("Expires in " + match[1], "Expires in #").replace("תוך " + match[1], "תוך #"), int(
        match[1]
    )


def verified_expiry(panels, times):
    """A real timeout needs an observed countdown and enough guest time."""
    check(len(panels) == len(times) and len(times) >= 3, "Missing expiry observations.")
    original, initial = countdown(panels[0])
    remaining = initial
    for panel, now in zip(panels[1:], times[1:], strict=True):
        elapsed = now - times[0]
        if ACK["expiry"] in panel:
            check(
                remaining < initial and initial - 1.5 <= elapsed <= initial + 3,
                "Premature, stalled or unobserved expiry.",
            )
            return
        current, seconds = countdown(panel)
        check(
            current == original and seconds <= remaining and abs(elapsed - (initial - seconds)) <= 1.6,
            "Changed, frozen or restarted expiry prompt.",
        )
        remaining = seconds
    raise RuntimeError("No explicit expiry.")


class Record:
    def __init__(self, kit):
        self.kit = kit
        self.sequence = -1
        self.at = -1
        self.state = None
        self.frame = None
        self.steps = []
        self.panel = []
        self.fixture = []
        self.inputs = []
        self.panels = []
        self.panel_times = []
        self.last_ready_panel = None
        self.source_floor = self.last_source = 0
        self.retarget = None
        self.alive = False
        self.ready = self.launched = self.visible = self.closed = self.finished = False

    def observe(self, msg):
        check(not self.finished and msg.get("run") == self.kit["run"], "Wrong test run.")
        check(
            type(msg["sequence"]) is int
            and msg["sequence"] == self.sequence + 1
            and instant(msg["at"])
            and msg["at"] >= self.at,
            "Lost, stale or reordered guest observation.",
        )
        self.at, self.sequence = msg["at"], msg["sequence"]
        kind = msg["kind"]
        check(self.sequence > 0 or kind == "boot", "Missing guest boot evidence.")
        if kind == "error":
            raise RuntimeError(f"Guest failure: {msg['reason']}")
        if kind == "boot":
            check(self.sequence == 0, "Unexpected restart.")
        elif kind == "system":
            check(
                self.sequence == 1 and self.frame is None and coordinates(msg["build"], 3)
                and list(msg["build"][:2]) == [10, 0] and msg["build"][2] >= 22000, "Invalid Windows build."
            )
            check(all(msg[k] == v for k, v in self.kit["files"].items()), "Wrong extracted program.")
            screen = msg["screen"]
            check(
                coordinates(screen, 2) and 1024 <= screen[0] < 32768 and 720 <= screen[1] < 32768,
                "Expected a usable Windows desktop.",
            )
            self.frame = screen
        elif kind == "input":
            self.source(msg.get("observed"))
            raw = msg["raw"]
            check(
                self.state and type(raw["n"]) is int and raw["n"] == len(self.inputs) + 1,
                "Lost or reordered practice input.",
            )
            self.inputs.append(raw)
        elif kind == "fixture":
            check(self.frame, "Missing desktop size.")
            self.source(msg["state"]["t"])
            self.update(msg["state"])
        elif kind == "launched":
            pids = {msg[k] for k in ("nova_pid", "window_pid", "fixture_pid")}
            check(self.state and not self.launched and len(pids) == 3 and min(pids) > 0, "Wrong launcher.")
            self.launched = True
        elif kind == "main_visible":
            check(self.launched and not self.visible and msg["hwnd"], "Unexpected landing screen.")
            self.visible = True
        elif kind == "setup":
            self.steps.append(msg["action"])
            check(self.visible and self.steps == SETUP[: len(self.steps)], "Unexpected startup UI input.")
        elif kind == "ready":
            check(
                not self.ready and self.steps == SETUP and inside(msg["cursor"], self.state["scroll_rect"]),
                "Invalid microphone setup or cursor.",
            )
            self.ready = True
        elif kind == "panel":
            check(self.steps == SETUP and msg["positioned"] == self.ready, "Out-of-order voice bar.")
            if self.ready:
                check(not self.closed and msg["front"] == self.state["hwnd"], "Voice lost target.")
                check(self.last_ready_panel is None or self.at - self.last_ready_panel <= 2,
                      "Voice bar evidence gap exceeded two guest seconds.")
                self.last_ready_panel = self.at
            self.panel = []
            for text, *rect in msg["panel"]:
                check(in_frame(rect, *self.frame), "Offscreen voice control.")
                self.panel.append(clean(text))
            self.panels.append(self.panel)
            self.panel_times.append(self.at)
        elif kind == "retarget":
            check(self.ready and not self.closed and self.retarget is None and WAITING in self.panel
                  and self.state["second"] == "שלום" and self.state["focus"] == self.state["handles"]["second"],
                  "Unexpected practice focus challenge.")
            self.retarget = self.at
        elif kind == "bar_closed":
            check(
                self.ready
                and not self.closed
                and msg["launcher_alive"]
                and msg["main"]
                and msg.get("stopped") is True,
                "Nova crashed or disappeared instead of returning to Desktop.",
            )
            self.closed = True
        elif kind == "stopped_alive":
            check(self.closed and not self.alive, "Unexpected microphone recheck.")
            self.alive = True
        elif kind == "finished":
            check(self.closed and self.alive, "Missing stop evidence.")
            self.finished = True
        else:
            raise RuntimeError("Unknown guest observation.")

    def source(self, stamp):
        check(instant(stamp) and max(self.source_floor, self.last_source) <= stamp <= self.at,
              "Stale, reordered or future practice event.")
        self.last_source = stamp

    def update(self, s):
        count = s["counts"]
        check(
            set(count) == set(SIGNALS)
            and instant(s["t"])
            and type(s["seq"]) is int
            and all(type(n) is int and n >= 0 for n in count.values())
            and s["seq"] == len(self.fixture) == sum(count.values()),
            "Missing or extra fixture events.",
        )
        check(s["save"] == count["save"] and s["new_chat"] == count["new_chat"], "Button count mismatch.")
        check(s["scroll_rect"] == s["rects"]["scroll"], "Changed scroll region.")
        if self.state is None:
            check(
                s["event"] == "ready"
                and type(s["hwnd"]) is int
                and s["hwnd"] > 0
                and all(type(h) is int for h in s["handles"].values())
                and set(s["handles"]) == set(s["rects"]) == set(IDS)
                and len(set(s["handles"].values()) | {s["hwnd"]}) == len(IDS) + 1,
                "Missing or overlapping practice controls.",
            )
            for k in IDS:
                check(in_frame(s["rects"][k], *self.frame) and s["handles"][k] > 0, "Invalid target geometry.")
            for a, b in combinations(s["rects"].values(), 2):
                check(
                    a[0] >= b[2] or b[0] >= a[2] or a[1] >= b[3] or b[1] >= a[3],
                    "Overlapping practice controls.",
                )
            check(
                not s["first"] and not s["second"] and s["scroll"] == s["save"] == s["new_chat"] == 0,
                "Practice window was not empty.",
            )
        else:
            old = self.state
            expected = old["counts"].copy()
            expected[s["event"]] += 1
            check(
                count == expected
                and s["t"] >= old["t"]
                and all(s[k] == old[k] for k in ("hwnd", "handles", "rects")),
                "Practice state discontinuity.",
            )
        self.state = s
        self.fixture.append(s)

    def listening(self):
        return self.ready and not self.closed and self.panel.count(LISTENING) == 1 and not self.proposal()

    def proposal(self):
        return any(row in (WAITING, APPROVE) or "confirm " in row.lower() for row in self.panel)

    def require_focus(self):
        check(self.state["foreground"] == self.state["hwnd"], "Practice is not the foreground window.")


def effect(before, events, kind, value=None):
    """Check every event, including transient mutations hidden by a matching final frame."""
    previous = before
    reached = False
    for cur in events:
        check(
            cur["foreground"] == before["hwnd"] and cur["event"] != "foreground",
            "Focus moved to another process.",
        )
        changed = {k for k in SIGNALS if cur[k] != previous[k]}
        if kind == "none":
            raise RuntimeError("Unexpected desktop effect.")
        if kind == "retarget":
            check(not reached and changed == {"focus"} and cur["event"] == "focus"
                  and previous["focus"] == cur["handles"]["second"] and cur["focus"] == cur["handles"]["first"],
                  "Only the adversarial editor focus change is allowed.")
            reached = True
        elif kind == "scroll":
            sign = 1 if value == "down" else -1
            check(
                changed == {"scroll"}
                and cur["event"] == "scroll"
                and sign * (cur["scroll"] - previous["scroll"]) > 0,
                "Scroll wrong direction or wrong target.",
            )
            reached = True
        elif kind == "tab":
            check(
                not reached
                and changed == {"focus"}
                and cur["event"] == "focus"
                and previous["focus"] == cur["handles"]["first"]
                and cur["focus"] == cur["handles"]["second"],
                "Unexpected Tab effect.",
            )
            reached = True
        elif kind in ("first", "second"):
            check(
                not reached
                and changed == {kind}
                and cur["event"] == kind
                and cur["focus"] == cur["handles"][kind]
                and value.startswith(cur[kind])
                and cur[kind].startswith(previous[kind])
                and len(cur[kind]) > len(previous[kind]),
                "Wrong, duplicate or misplaced text.",
            )
            reached = cur[kind] == value
        elif kind in BUTTONS:
            check(
                cur["event"] in ("focus", kind)
                and changed <= {"focus", kind}
                and cur["focus"] == cur["handles"][kind]
                and cur[kind] <= before[kind] + 1,
                "Wrong or repeated button click.",
            )
            if cur["event"] == kind:
                check(not reached and cur[kind] == before[kind] + 1, "Button did not fire exactly once.")
                reached = True
        else:
            raise RuntimeError("Unsupported transition.")
        previous = cur
    return reached
