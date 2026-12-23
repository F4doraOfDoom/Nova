"""Inject synthetic voice bar and practice-window events. No VM or device access."""

import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import audit
from run import CLOCK, Trial
from test_audit import PIN, Simulation, sha
from test_evidence import RUN, practice
from test_pixels import paint

from evidence import APPROVE, IDS, LISTENING, SIGNALS, WAITING, Record

HINT = "Say “Nova, help” or “נובה, עזרה”. · Ctrl+Alt+F10 stops."
PROMPT = (
    "Click “new chat” · python.exe · Windows · Display 1 · 450, 250 · Nova Practice? "
    "Nova, confirm 5 · Expires in 15 s. No action on timeout. "
    "נובה, אשר 5 · ללא אישור תוך 15 שניות לא תתבצע פעולה."
)


class Replay(Trial):
    """Use the real case logic. Replace all external I/O and advance a virtual clock."""

    def __init__(self):
        self.record = r = Record({})
        self.cases = []
        self.clips = []
        self.on_next_poll = None
        self.cancel_result = "Cancelled. " + HINT
        self.no_wake_result = HINT
        r.ready = True
        r.frame = [1280, 800]
        handles = {name: 10 + i for i, name in enumerate(IDS)}
        rects = {name: [100 * i, 200, 100 * i + 100, 300] for i, name in enumerate(IDS)}
        r.update(
            dict(
                hwnd=1,
                foreground=1,
                focus=handles["first"],
                handles=handles,
                rects=rects,
                scroll_rect=rects["scroll"],
                counts=dict.fromkeys(SIGNALS, 0),
                seq=0,
                t=0,
                first="",
                second="",
                scroll=0,
                save=0,
                new_chat=0,
                event="ready",
            )
        )
        self.panel(LISTENING, HINT)
        self.checkpoint()

    def panel(self, *lines):
        self.last_panel_at = CLOCK()
        self.record.at += 1.25
        self.record.panel = list(lines)
        self.record.panels.append(self.record.panel)
        self.record.panel_times.append(self.record.at)

    def save(self):
        state = self.record.state
        counts = dict(state["counts"], save=1)
        self.record.update(dict(state, save=1, event="save", t=self.record.at, seq=1, counts=counts))

    def play(self, name):
        self.clips.append(name)
        if name == "en_click_new_chat":
            self.panel(WAITING, APPROVE, "Cancel", PROMPT)
        elif name == "en_cancel":
            if self.cancel_result.startswith("Approval expired"):
                self.record.at += 15
            self.panel(LISTENING, self.cancel_result)
        elif name == "en_no_wake":
            self.panel(LISTENING, self.no_wake_result)
        else:
            raise AssertionError(f"Unexpected audio {name}")

    def pump(self):
        if self.on_next_poll:
            action, self.on_next_poll = self.on_next_poll, None
            action()
        self.panel(*self.record.panel)

    def wait(self, test, message, timeout=50):
        deadline = self.record.at + timeout
        while self.record.at < deadline:
            self.pump()
            if test():
                return
        raise RuntimeError(message)

    def capture(self, label):
        pass

    def spoken(self, clip):
        pass

    def event(self, kind, **data):
        pass


class Adversarial(unittest.TestCase):
    def test_explicit_cancel_and_inert_control_pass(self):
        trial = Replay()
        trial.negative()
        trial.review("en_click_new_chat", "new_chat", response="cancel")
        self.assertEqual(trial.clips, ["en_no_wake", "en_click_new_chat", "en_cancel"])
        self.assertEqual(trial.cases, ["en_no_wake", "cancel-en_click_new_chat"])

    def test_frozen_prompt_cannot_trigger_response(self):
        trial = Replay()
        original = trial.pump

        def stale():
            original()
            trial.last_panel_at -= 3

        trial.pump = stale
        with self.assertRaisesRegex(RuntimeError, "Lost fresh"):
            trial.review("en_click_new_chat", "new_chat", response="cancel")
        self.assertEqual(trial.clips, ["en_click_new_chat"])

    def test_approval_with_additional_action_rejected_before_voice(self):
        trial = Replay()

        play = trial.play

        def contradict(clip):
            play(clip)
            trial.panel(WAITING, APPROVE, "Cancel", PROMPT, "Click Delete in another window")

        trial.play = contradict
        with self.assertRaises(RuntimeError):
            trial.review("en_click_new_chat", "new_chat")
        self.assertEqual(trial.clips, ["en_click_new_chat"])

    def test_prompt_dismissal_alone_is_not_cancellation(self):
        for status in (
            "Approval expired. Nothing was sent. Repeat the command.",
            "Cancelled. But a different message was sent.",
            "Approval cancelled. Repeat the original command.",
            HINT,
        ):
            with self.subTest(status=status):
                trial = Replay()
                trial.cancel_result = status
                with self.assertRaises(RuntimeError):
                    trial.review("en_click_new_chat", "new_chat", response="cancel")
                self.assertEqual(trial.clips, ["en_click_new_chat", "en_cancel"])
                self.assertEqual(trial.cases, [])

    def test_no_wake_does_not_route_cancel(self):
        trial = Replay()
        trial.no_wake_result = "Cancelled. " + HINT
        with self.assertRaises(RuntimeError):
            trial.negative()
        self.assertEqual(trial.cases, [])

    def test_transient_response_before_next_clip_is_rejected(self):
        trial = Replay()

        def flicker():
            trial.panel(WAITING, APPROVE, "Cancel", PROMPT)
            trial.panel(LISTENING, HINT)

        trial.on_next_poll = flicker
        with self.assertRaises(RuntimeError):
            trial.negative()
        self.assertEqual(trial.clips, [])

    def test_screenshot_does_not_hide_late_save(self):
        trial = Replay()

        def capture(label):
            self.assertEqual(label, "after-en_no_wake")
            trial.on_next_poll = trial.save

        trial.capture = capture
        with self.assertRaises(RuntimeError):
            trial.negative()
        self.assertEqual(trial.clips, ["en_no_wake"])
        self.assertEqual(trial.cases, [])

    def test_changed_proposal_gets_no_approval_audio(self):
        trial = Replay()

        def capture(label):
            if label == "shown-en_click_new_chat":
                return
            self.assertEqual(label, "proposal-en_click_new_chat")
            other = PROMPT.replace("confirm 5", "confirm 9").replace("אשר 5", "אשר 9")
            trial.panel(WAITING, APPROVE, "Cancel", other)

        trial.capture = capture
        with self.assertRaises(RuntimeError):
            trial.review("en_click_new_chat", "new_chat")
        self.assertEqual(trial.clips, ["en_click_new_chat"])
        self.assertEqual(trial.cases, [])

    def test_late_click_cannot_become_the_next_baseline(self):
        trial = Replay()
        trial.negative()
        trial.on_next_poll = trial.save
        with self.assertRaises(RuntimeError):
            trial.negative()
        self.assertEqual(trial.clips, ["en_no_wake"])
        self.assertEqual(trial.cases, ["en_no_wake"])


class NativeOrder(Simulation):
    """The actual WM_CHAR dispatch can finish before the packet's key-up."""

    def apply(self):
        if self.command not in ("en_type_hello", "he_type_hello"):
            return super().apply()
        field = self.target
        for c in "hello" if field == "first" else "שלום":
            self.raw_event("packet_down", field)
            self.raw_event("char", field)
            self.update(field, **{field: self.record.state[field] + c})
            self.raw_event("packet_up", field)


class SavedTrials(unittest.TestCase):
    """Keep valid hashes so that each mutation has to fail a semantic check."""

    def trial(self, scenario):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / ("run-" + RUN)
        return NativeOrder(folder, scenario, None)

    def reject(self, sim):
        sim.save()
        with self.assertRaises((RuntimeError, ValueError)):
            audit.verify(sim.folder, PIN)

    @staticmethod
    def first_h(sim):
        return next(
            i for i, r in enumerate(sim.trace) if r.get("guest", {}).get("state", {}).get("first") == "h"
        )

    def test_native_character_before_release_and_repeated_letters(self):
        sim = self.trial("edit")
        states = [r["guest"]["state"] for r in sim.trace if "state" in r.get("guest", {})]
        prefixes = [s["first"] for s in states if s["event"] == "first"]
        self.assertEqual(prefixes, ["h", "he", "hel", "hell", "hello"])
        self.assertTrue(audit.verify(sim.folder, PIN)["passed"])

    def test_repeated_state_or_input_is_not_removed_by_the_audit(self):
        for kind in ("fixture", "input"):
            with self.subTest(kind=kind):
                sim = self.trial("edit")
                i = self.first_h(sim) - (kind == "input")
                self.assertEqual(sim.trace[i]["guest"]["kind"], kind)
                sim.trace.insert(i, deepcopy(sim.trace[i]))
                # Preserve event continuity and the exact final document.
                for row in sim.trace[i + 1 :]:
                    if guest := row.get("guest"):
                        guest["sequence"] += 1
                        if guest["kind"] == kind == "fixture":
                            guest["state"]["seq"] += 1
                            guest["state"]["counts"]["first"] += 1
                        if guest["kind"] == kind == "input":
                            guest["raw"]["n"] += 1
                self.reject(sim)

    def test_first_letter_cannot_appear_before_its_character_message(self):
        sim = self.trial("edit")
        i = self.first_h(sim)
        raw, edit = (row["guest"] for row in sim.trace[i - 1 : i + 1])
        self.assertEqual(raw["raw"]["kind"], "char")
        raw["kind"], edit["kind"] = "fixture", "input"
        raw["state"] = edit.pop("state")
        edit["raw"] = raw.pop("raw")
        edit["observed"], raw["state"]["t"] = raw["state"]["t"], raw.pop("observed")
        self.reject(sim)

    def test_missing_prefix_cannot_be_hidden_by_recounting_the_final_document(self):
        sim = self.trial("edit")
        i = self.first_h(sim)
        sim.trace.pop(i)
        for row in sim.trace[i:]:
            if guest := row.get("guest"):
                guest["sequence"] -= 1
                if state := guest.get("state"):
                    state["seq"] -= 1
                    state["counts"]["first"] -= 1
        self.reject(sim)

    def test_transient_digit_change_during_speech_even_if_waiting_prompt_is_correct(self):
        for language in ("both", "hebrew-only"):
            with self.subTest(language=language):
                sim = self.trial("edit")
                statement = next(
                    control
                    for row in sim.trace
                    for control in row.get("guest", {}).get("panel", [])
                    if "Nova, confirm " in control[0]
                )
                old = statement[0].split("Nova, confirm ")[1][0]
                new = "9" if old != "9" else "7"
                self.assertIn("אשר " + old, statement[0])
                statement[0] = statement[0].replace("אשר " + old, "אשר " + new)
                if language == "both":
                    statement[0] = statement[0].replace("confirm " + old, "confirm " + new)
                self.reject(sim)

    def test_expired_prompt_cannot_reopen_and_disappear_before_the_next_command(self):
        sim = self.trial("refusals")
        i = next(i for i, row in enumerate(sim.trace) if row["kind"] == "echo_done")
        expired = next(row for row in reversed(sim.trace[:i]) if "panel" in row.get("guest", {}))
        prior = next(
            row["guest"]["panel"]
            for row in reversed(sim.trace[:i])
            if any(c[0] == WAITING for c in row.get("guest", {}).get("panel", []))
        )
        # Restore the correct status immediately, preserving the full quiet interval.
        reopened, restored = deepcopy(expired), deepcopy(expired)
        reopened["guest"]["panel"] = deepcopy(prior)
        for offset, row in enumerate((reopened, restored), 1):
            row["host_ms"] = sim.trace[i]["host_ms"]
            row["guest"]["at"] += offset * 0.001
            row["guest"]["sequence"] += offset
        for row in sim.trace[i + 1 :]:
            if "guest" in row:
                row["guest"]["sequence"] += 2
        sim.trace[i + 1 : i + 1] = [reopened, restored]
        self.reject(sim)

    def test_loopback_bounds_apply_to_the_delta_on_warm_runs(self):
        sim = self.trial("refusals")
        armed = next(row for row in sim.trace if row["kind"] == "echo_armed")
        done = next(row for row in sim.trace if row["kind"] == "echo_done")
        armed["sent"] = 700_000
        done["sent"] = armed["sent"] + 4800
        sim.save()
        self.assertTrue(audit.verify(sim.folder, PIN)["passed"])
        # 48 kHz, ten seconds including the initial 4,800 silent frames.
        for delta in (-1, 0, 1199, 475_201):
            with self.subTest(delta=delta):
                done["sent"] = armed["sent"] + delta
                self.reject(sim)
        done.update(sent=armed["sent"] + 4800, dropped=armed["dropped"] + 1)
        self.reject(sim)

    def test_no_wake_requires_silent_speaker_during_playback_and_quiet_window(self):
        for delayed in (False, True):
            with self.subTest(delayed=delayed):
                sim = self.trial("scroll")
                i = next(
                    i
                    for i, row in enumerate(sim.trace)
                    if row["kind"] == "played" and row["name"] == "en_no_wake"
                )
                # Keep the cumulative counter monotone on every later sample.
                for row in sim.trace[i + int(delayed) :]:
                    if "voiced" in row:
                        row["voiced"] += 4800
                self.reject(sim)

    def test_rehashed_refusal_and_shutdown_frames_must_agree_with_telemetry(self):
        for scenario, label, changes in (
            ("edit", "after-cancel-mixed_tab", {"second": "unexpected"}),
            ("refusals", "after-expired-he_click_new_chat", {"new_chat": 1}),
            ("smoke", "microphone-off", {}),
        ):
            with self.subTest(label=label):
                sim = self.trial(scenario)
                frame = next(r for r in sim.trace if r.get("name", "").endswith("-" + label + ".png"))
                data = paint("listening", practice() | changes)
                (sim.folder / frame["name"]).write_bytes(data)
                frame["sha256"] = sha(data)
                self.reject(sim)

    def test_rehashed_approval_cannot_hide_a_stale_prompt_or_a_second_effect(self):
        for scenario, label, changes, error in (
            ("edit", "proposal-en_type_hello", {}, "approval text"),
            ("edit", "after-approve-en_type_hello", {"first": "hello", "second": "duplicate"}, "second"),
            ("edit", "after-approve-mixed_tab", {"first": "hello", "save": 1, "focus": 12}, "save"),
            (
                "buttons",
                "after-approve-en_click_new_chat",
                {"first": "extra", "save": 1, "new_chat": 1, "focus": 15},
                "first",
            ),
        ):
            with self.subTest(label=label):
                sim = self.trial(scenario)
                self.assertTrue(audit.verify(sim.folder, PIN)["passed"])
                frame = next(r for r in sim.trace if r.get("name", "").endswith("-" + label + ".png"))
                data = paint("listening", practice() | changes)
                self.assertNotEqual(frame["sha256"], sha(data))
                (sim.folder / frame["name"]).write_bytes(data)
                frame["sha256"] = sha(data)
                sim.save()
                with self.assertRaisesRegex(RuntimeError, error):
                    audit.verify(sim.folder, PIN)


if __name__ == "__main__":
    unittest.main()
