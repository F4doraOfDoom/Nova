"""Replay synthetic guest telemetry and desktop effects without opening a VM."""

import io
import unittest
from unittest.mock import Mock, patch

import guest
from run import Trial

from evidence import Record, challenge, effect

RUN = "0123456789abcdef"
FILES = dict(nova="a" * 64, interpreter="b" * 64, manifest="c" * 64)
SYSTEM = dict(build=[10, 0, 22631], screen=[1280, 800], **FILES)
HANDLES = dict(first=11, second=12, scroll=13, save=14, new_chat=15)
WAIT = "Waiting for approval"
APPROVE = "Approve the displayed action"
MIC = "● Listening"
HEBREW = "Click “שיחה חדשה” · python.exe · Windows · Display 1 · 390, 640 · Nova Practice?"


def practice():
    rects = dict(
        first=[80, 350, 500, 390],
        second=[80, 450, 500, 490],
        scroll=[650, 300, 1080, 600],
        save=[80, 610, 260, 670],
        new_chat=[300, 610, 481, 671],
    )
    return dict(
        hwnd=10,
        handles=HANDLES.copy(),
        rects=rects,
        scroll_rect=rects["scroll"],
        focus=11,
        foreground=10,
        first="",
        second="",
        scroll=0,
        save=0,
        new_chat=0,
        event="ready",
        t=0,
        seq=0,
        counts=dict.fromkeys((*HANDLES, "focus", "foreground"), 0),
    )


def change(state, event, **data):
    counts = state["counts"].copy()
    counts[event] += 1
    return dict(state, event=event, seq=state["seq"] + 1, t=state["t"] + 1, counts=counts, **data)


def opening():
    yield "boot", {}
    yield "system", SYSTEM
    yield "fixture", dict(state=practice())
    yield "launched", dict(nova_pid=20, window_pid=21, fixture_pid=22)
    yield "main_visible", dict(hwnd=30)
    for action in ("Hands-free", "Start listening", "Start voice"):
        yield "setup", dict(action=action)
    yield "ready", dict(cursor=[865, 450])


def observe(r, kind, **fields):
    if kind == "input":
        fields.setdefault("observed", r.at + 0.1)
    r.observe(dict(run=RUN, sequence=r.sequence + 1, at=r.at + (0.2 if r.ready else 1), kind=kind, **fields))


def replay(events):
    r = Record(dict(run=RUN, files=FILES))
    for kind, fields in events:
        observe(r, kind, **fields)
    return r


def panel(*labels):
    rows = [[s, 10, 30 * i, 680, 30 * i + 25] for i, s in enumerate(labels)]
    return dict(front=10, positioned=True, panel=rows)


def statement(action=HEBREW, code="7", expiry=15):
    return (
        f"{action} Nova, confirm {code} · Expires in {expiry} s. No action on timeout. "
        f"נובה, אשר {code} · ללא אישור תוך {expiry} שניות לא תתבצע פעולה."
    )


class Prompt(unittest.TestCase):
    def test_bilingual_targets_and_countdown(self):
        cases = (
            ("en_type_hello", "Type “hello”", 11),
            ("he_type_hello", "Type “שלום”", 12),
            ("mixed_tab", "Tab", 11),
            ("en_tab", "Tab", 11),
            ("en_click_save", "Click “save” · python.exe · Windows · Display 1 · 170, 640", 11),
            ("he_click_save", "Click “שמור” · python.exe · Windows · Display 1 · 170, 640", 11),
            ("en_click_new_chat", "Click “new chat” · python.exe · Windows · Display 1 · 390, 640", 11),
            ("he_click_new_chat", "Click “שיחה חדשה” · python.exe · Windows · Display 1 · 390, 640", 11),
        )
        for clip, text, focus in cases:
            if "click" not in clip:
                text += " · python.exe"
            action = text + " · Nova Practice?"
            for digit, expiry in zip("35679", (5, 6, 10, 14, 15), strict=True):
                with self.subTest(clip=clip, digit=digit):
                    line = statement(action, digit, expiry)
                    self.assertEqual(
                        challenge([WAIT, APPROVE, "Cancel", line], dict(practice(), focus=focus), clip), digit
                    )

    def test_actual_banner_format_through_record(self):
        r = replay(opening())
        text = (
            "Click “\u2068שיחה חדשה\u2069”   ·   python.exe   ·   Windows   ·   Display 1   ·   390, 640"
            "   ·   \u2068Nova Practice\u2069?\nNova, confirm 7     ·     Expires in 15 s. No action on timeout.\n"
            "\u2067נובה, אשר 7     ·     ללא אישור תוך 15 שניות לא תתבצע פעולה.\u2069"
        )
        observe(r, "panel", **panel(WAIT, "Hands-free", APPROVE, "Cancel", "Move", text))
        self.assertFalse(r.listening())
        self.assertTrue(r.proposal())
        self.assertEqual(challenge(r.panel, r.state, "he_click_new_chat"), "7")

    def test_unsafe_or_ambiguous_challenge(self):
        valid = statement()
        wrong = [
            valid.replace(a, b)
            for a, b in (
                ("שיחה חדשה", "שמור"),
                ("python.exe", "pythonw.exe"),
                ("Windows", "OCR"),
                ("Display 1", "Display 2"),
                ("390, 640", "391, 640"),
                ("Practice", "Practice (2)"),
                ("אשר 7", "אשר 9"),
                ("תוך 15", "תוך 14"),
                ("No action", "Action"),
                ("confirm 7", "confirm ７"),
                ("שיחה", "\u202eשיחה"),
            )
        ]
        wrong.extend([valid.split("נובה")[0], valid + " extra", statement(code="1"), statement(code="77")])
        wrong.extend(statement(expiry=t) for t in (0, 4, "05", 16, 100))
        base = [WAIT, APPROVE, "Cancel", valid]
        malformed = [base[:3] + [line] for line in wrong]
        malformed.extend(base[:i] + base[i + 1 :] for i in range(4))
        malformed.extend(base + [row] for row in (*base, MIC, "אשר 9", "Confirm again"))
        for rows in malformed:
            with self.subTest(rows=rows), self.assertRaises(RuntimeError):
                challenge(rows, practice(), "he_click_new_chat")

    def test_wrong_editor_or_foreground(self):
        prompt = [WAIT, APPROVE, "Cancel", statement("Type “שלום” · python.exe · Nova Practice?")]
        for state in (practice(), dict(practice(), focus=12, foreground=123)):
            with self.subTest(state=state), self.assertRaises(RuntimeError):
                challenge(prompt, state, "he_type_hello")


class Telemetry(unittest.TestCase):
    def test_guest_serial_to_controller_including_stop(self):
        # Exercise real ASCII framing, split serial reads, UI observations and evidence order.
        log, serial = io.BytesIO(), io.BytesIO()
        with patch.multiple(guest, SEQ=0, RUN=RUN, LOG=log, SERIAL=serial):
            for name, data in opening():
                guest.send(name, **data)
            guest.send("panel", **panel(MIC, "נובה"))
            guest.send("input", raw=dict(n=1, kind="wheel_down", target="scroll"), observed=guest.CLOCK())
            guest.send("fixture", state=change(practice(), "scroll", scroll=3) | {"t":guest.CLOCK()})
            guest.send("bar_closed", main=True, stopped=True, launcher_alive=True)
            guest.send("stopped_alive")
            guest.send("finished")
        self.assertEqual(serial.getvalue(), log.getvalue())
        trial = Trial.__new__(Trial)
        trial.record = r = replay([])
        trial.setup, trial.buffer, trial.film = b"NOVA_CD " + RUN.encode() + b" ", b"", False
        trial.event, trial.capture = Mock(), Mock()
        lines = serial.getvalue().splitlines(keepends=True)
        trial.serial = Mock()
        trial.serial.read.side_effect = [
            b"".join(lines[:-5]) + lines[-5][:8],
            lines[-5][8:] + b"".join(lines[-4:]),
        ]
        with patch("run.print"):
            trial.pump()
            self.assertTrue(r.listening())
            self.assertEqual(r.panel, [MIC, "נובה"])
            self.assertFalse(r.inputs)
            trial.pump()
        self.assertTrue(r.finished)
        self.assertFalse(r.listening())
        self.assertEqual(r.inputs, [dict(n=1, kind="wheel_down", target="scroll")])
        self.assertTrue(effect(r.fixture[0], r.fixture[1:], "scroll", "down"))
        with self.assertRaises(RuntimeError):
            observe(r, "panel", **panel(MIC))

    def test_stale_reordered_and_foreign_telemetry(self):
        boot = dict(run=RUN, kind="boot", sequence=0, at=0)
        for delta in (
            dict(run="deadbeef"),
            dict(kind="finished"),
            dict(sequence=False),
            dict(sequence=2),
            dict(at=-0.1),
            dict(at=float("nan")),
            dict(at=float("inf")),
        ):
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                replay([]).observe(boot | delta)
        for delta in (dict(sequence=0), dict(sequence=2), dict(sequence=True), dict(at=0.99)):
            r = replay([])
            r.observe(dict(boot, at=1))
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                r.observe(dict(boot, kind="system", sequence=1, at=1, **SYSTEM) | delta)

    def test_prerequisites_and_clean_shutdown(self):
        for patch_system in (
            dict(build=[10, 0, 21999]),
            dict(screen=[1023, 720]),
            dict(screen=[1024, 719]),
            *({key: "0" * 64} for key in FILES),
        ):
            with self.subTest(patch_system=patch_system), self.assertRaises(RuntimeError):
                replay([("boot", {}), ("system", SYSTEM | patch_system)])
        for index, (kind, data) in enumerate(opening()):
            with self.subTest(omitted=kind, data=data), self.assertRaises(RuntimeError):
                r = replay(event for i, event in enumerate(opening()) if i != index)
                observe(r, "panel", **panel(MIC))
        for key in ("main", "launcher_alive", "stopped"):
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                observe(
                    replay(opening()),
                    "bar_closed",
                    **(dict(main=True, launcher_alive=True, stopped=True) | {key: False}),
                )

    def test_offscreen_or_stale_voice_bar(self):
        for bounds in (
            [-1, 0, 10, 10],
            [0, -1, 10, 10],
            [0, 0, 1281, 20],
            [0, 0, 10, 801],
            [10, 0, 10, 20],
            [0, 21, 10, 20],
            [0.5, 0, 10, 10],
        ):
            data = panel(WAIT, APPROVE, "Cancel", statement())
            data["panel"][-1][1:] = bounds
            with self.subTest(bounds=bounds), self.assertRaises(RuntimeError):
                observe(replay(opening()), "panel", **data)
        for delta in (dict(front=999), dict(positioned=False)):
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                observe(replay(opening()), "panel", **(panel(MIC) | delta))

    def test_invalid_practice_baseline(self):
        s = practice()
        for delta in (
            dict(rects=dict(s["rects"], first=[-1, 1, 20, 50])),
            dict(rects=dict(s["rects"], save=[20, 100, 400, 620])),
            dict(rects=dict(s["rects"], save=[10.5, 100, 400, 200])),
            dict(handles=dict(HANDLES, first=10)),
            dict(handles=dict(HANDLES, second=11)),
            dict(first="old"),
            dict(scroll=3),
            dict(counts=dict(s["counts"], first=-1, focus=1)),
        ):
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                observe(replay(list(opening())[:2]), "fixture", state=s | delta)

    def test_discontinuities_after_ready(self):
        first = change(practice(), "first", first="h")
        second = change(first, "first", first="he")
        for delta in (
            dict(t=0),
            dict(seq=3),
            dict(counts=dict(second["counts"], first=1, second=1)),
            dict(handles=dict(HANDLES, first=99)),
            dict(hwnd=99),
            dict(save=1),
            dict(rects=dict(second["rects"], first=[1, 2, 3, 4])),
        ):
            r = replay(opening())
            observe(r, "fixture", state=first)
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                observe(r, "fixture", state=second | delta)
        with self.assertRaises(RuntimeError):
            observe(replay(opening()), "input", raw=dict(n=2, target="first", kind="tab_down"))


class Effects(unittest.TestCase):
    def test_scroll_requires_input_effect_and_fresh_listening_together(self):
        for missing in (None, "input", "fixture", "panel"):
            trial = Trial.__new__(Trial)
            trial.record = r = replay(opening())
            observe(r, "panel", **panel(MIC))
            trial.checkpoint()
            trial.cases = []
            trial.pump, trial.capture, trial.event = Mock(), Mock(), Mock()

            def play(clip, record=r, skip=missing):
                if skip != "input":
                    observe(record, "input", raw=dict(n=1, kind="wheel_down", target="scroll"))
                if skip != "fixture":
                    observe(record, "fixture", state=change(record.state, "scroll", scroll=3) | {"t":record.at})
                if skip != "panel":
                    observe(record, "panel", **panel(MIC))

            def wait(test, message, timeout=50):
                if not test():
                    raise RuntimeError(message)

            trial.play, trial.wait, trial.quiet = play, wait, Mock()
            with self.subTest(missing=missing):
                if missing:
                    with self.assertRaises(RuntimeError):
                        trial.direct("en_scroll_down", "down")
                    self.assertEqual(trial.cases, [])
                else:
                    trial.direct("en_scroll_down", "down")
                    self.assertEqual(trial.cases, ["en_scroll_down"])

    def test_typing_prefixes_and_mutations(self):
        for field, text in (("first", "hello"), ("second", "שלום")):
            base = dict(practice(), focus=HANDLES[field])
            rows = []
            other = "first" if field == "second" else "second"
            for i in range(1, len(text) + 1):
                self.assertFalse(effect(base, rows, field, text))
                state = change(rows[-1] if rows else base, field, **{field: text[:i]})
                rows.append(state)
                for mutation in (
                    {other: "!"},
                    {field: text[:i] + "!"},
                    dict(focus=HANDLES[other]),
                    dict(event=other),
                    dict(foreground=77),
                ):
                    with self.subTest(field=field, i=i, mutation=mutation), self.assertRaises(RuntimeError):
                        effect(base, rows[:-1] + [state | mutation], field, text)
            self.assertTrue(effect(base, rows, field, text))
            with self.assertRaises(RuntimeError):
                effect(base, rows + [rows[-1]], field, text)

    def test_tab_and_native_scroll(self):
        base = practice()
        tab = change(base, "focus", focus=12)
        self.assertTrue(effect(base, [tab], "tab"))
        down = change(base, "scroll", scroll=3)
        further = change(down, "scroll", scroll=6)
        self.assertTrue(effect(base, [down, further], "scroll", "down"))
        self.assertTrue(effect(further, [change(further, "scroll", scroll=0)], "scroll", "up"))
        for action, rows in (
            ("none", [tab]),
            ("tab", [tab, tab]),
            ("tab", [dict(tab, first="x")]),
            ("scroll", [down, dict(further, scroll=1), further]),
            ("scroll", [dict(down, focus=12), further]),
            ("scroll", [dict(down, event="first")]),
        ):
            with self.subTest(action=action, rows=rows), self.assertRaises(RuntimeError):
                effect(base, rows, action, "down")

    def test_each_button_needs_one_real_activation(self):
        for key, other in (("save", "new_chat"), ("new_chat", "save")):
            base = practice()
            focus = change(base, "focus", focus=HANDLES[key])
            self.assertFalse(effect(base, [focus], key))
            click = change(focus, key, **{key: 1})
            self.assertTrue(effect(base, [focus, click], key))
            for rows in (
                [focus, click, change(click, key, **{key: 2})],
                [focus, dict(click, event=other)],
                [focus, dict(click, focus=HANDLES[other])],
                [dict(focus, scroll=1), click],
                [focus, dict(click, first="x")],
            ):
                with self.subTest(key=key, rows=rows), self.assertRaises(RuntimeError):
                    effect(base, rows, key)


if __name__ == "__main__":
    unittest.main()
