"""Inject synthetic voice bar and practice-window events. No VM or device access."""

import unittest

from run import CLOCK, Trial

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


if __name__ == "__main__":
    unittest.main()
