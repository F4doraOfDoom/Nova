"""No desktop access. Simulated, timestamped Windows frames and command results."""

import asyncio
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from freefall.providers.base import ProviderError
from PIL import Image, ImageDraw

from offline import UserError
from offline.gateway import validated
from offline.observations import HEADER, MAX_STROKES, MAX_TURNS, Observations, material_change, visible_stroke
from offline.policy import Settings
from offline.session import Report, Task

RECT = (6, 16, 122, 83)
LINE = (8, 46, 118, 46)


def make_image(kind=""):
    img = Image.new("RGB", (128, 96), "white")
    draw = ImageDraw.Draw(img)
    draw.line((3, 90, 109, 90), fill="black")
    if kind == "fill":
        draw.rectangle(RECT, fill="black")
    if kind == "caret":
        draw.rectangle((20, 25, 21, 43), fill="black")
    if kind == "dashes":
        for x in range(8, 118, 6):
            draw.line((x, 46, x + 2, 46), fill="black", width=2)
    if kind == "flyout":
        draw.rectangle((8, 16, 118, 64), fill="gray")
    if kind == "status":
        draw.rectangle((0, 88, 124, 94), fill="#322431")
    if kind == "ink":
        draw.line(LINE, fill="black", width=2)
    if kind == "handles":
        for x, y in ((8, 21), (8, 46), (8, 74), (60, 21), (60, 74), (118, 21), (118, 46), (118, 74)):
            draw.rectangle((x - 2, y - 2, x + 2, y + 2), fill="black")
    return img


def frame(obs, seq, at, kind="", x=-120, table="t1", **payload):
    b = io.BytesIO()
    make_image(kind).save(b, "JPEG", quality=90)
    obs.frame(HEADER.pack(1, at, seq) + b.getvalue())
    obs.message(
        "media.frame.meta",
        dict(seq=seq, width=128, height=96, display=1, region=[x, -80, 128, 96], captured=at),
    )
    obs.message("ax.elements", dict(frame_seq=seq, table=table, **payload))


def result(obs, at=3.0, ok=True):
    obs.message("computer.command.results", {"results": [dict(cmd_id="c1", ok=ok, at=at)]})


def cmd(seq=1, line="drag 8 46 118 46"):
    return dict(line=line, frame_seq=seq, cmd_id="c1")


class Images(unittest.TestCase):
    def test_107_dark_pixels_is_unchanged(self):
        a = make_image()
        self.assertEqual(a.convert("L").histogram()[0], 107)
        self.assertFalse(material_change(a, a.copy()))
        self.assertFalse(visible_stroke(a, a.copy(), LINE, RECT))

    def test_cursor_handles_status_bar_are_not_a_stroke(self):
        a = make_image()
        for kind in ("handles", "status"):
            self.assertTrue(material_change(a, make_image(kind)))
            self.assertFalse(visible_stroke(a, make_image(kind), LINE, RECT))
        self.assertTrue(visible_stroke(a, make_image("ink"), LINE, RECT))
        self.assertFalse(visible_stroke(a, make_image("ink"), (8, 46, 118, 60), RECT))

    def test_fill_flyout_selection_and_caret_do_not_verify_ink(self):
        a = make_image()
        for kind in ("fill", "flyout", "dashes", "caret"):
            self.assertFalse(visible_stroke(a, make_image(kind), LINE, RECT), kind)
        self.assertFalse(material_change(a, make_image("caret")))
        for stroke in ((38, 19, 41, 78), (20, 75, 113, 32), (10, 27, 105, 30), (42, 54, 16, 17)):
            for width in (1, 2, 4, 9):
                b = a.copy()
                ImageDraw.Draw(b).line(stroke, fill="black", width=width)
                self.assertTrue(visible_stroke(a, b, stroke, RECT), (stroke, width))

    def test_nondrawing_requests_skip_picker(self):
        for text in (
            "In Paint, undo the last change",
            "Save my drawing",
            "Undo the last stroke",
            "Paint: save",
        ):
            self.assertFalse(Observations(Task(text, "mspaint.exe"), True, lambda _: None).want_canvas, text)

    def test_model_must_revisit_before_done(self):
        for action, visual, mode in (
            ("press #3", False, "background"),
            ("drag 20 20 90 90", True, "drive"),
            ("press ctrl+z", False, "drive"),
        ):
            line = action + '\ndone "finished"'
            self.assertEqual(validated(line, visual, mode=mode), action)
        self.assertEqual(validated('press #3\npress #4\ndone "Done"', False, mode="background"), "press #3")
        self.assertEqual(validated('press #3\ndone "Done"', False), 'press #3\ndone "Done"')
        self.assertEqual(validated('done "Verified"', False, mode="drive"), 'done "Verified"')

    def test_drive_requires_explicit_binding_and_named_shortcut(self):
        for shortcut in ("ctrl+z", "ctrl+s", "ctrl+shift+z"):
            self.assertEqual(validated("press " + shortcut, True, mode="drive"), "press " + shortcut)
            for visual in (False, True):
                with self.assertRaises(ProviderError):
                    validated("press " + shortcut, visual, mode="background")
        for shortcut in ("alt+f4", "ctrl+alt+delete", "ctrl+shift+escape", "win+r", "ctrl+v"):
            with self.assertRaises(ProviderError):
                validated("press " + shortcut, True, mode="drive")
        with self.assertRaisesRegex(UserError, "Foreground"):
            Task("undo", "mspaint.exe", "background", accepted=True).validate(Settings())
        with self.assertRaisesRegex(UserError, "approval"):
            Task("undo", "mspaint.exe", "drive", accepted=True).validate(Settings())
        with self.assertRaisesRegex(UserError, "approval"):
            Task("undo", "mspaint.exe", "drive", accepted=True, bound=object()).validate(Settings())
        bound = SimpleNamespace(hwnd=1, pid=2, created=3)
        Task("undo", "mspaint.exe", "drive", accepted=True, bound=bound).validate(Settings())
        self.assertIn("unverified", Report(input_sent=True, finished=True, acknowledgements=1).result_label)

    def test_bad_visual_output_never_becomes_a_click(self):
        for answer in (
            "click 122 222\nextra prose",
            'click 220 56\ndone "ok"\nclick 223 223',
            "type hi",
            "drag -1 0 41 4",
            "press ctrl+r",
        ):
            with self.assertRaises(ProviderError):
                validated(answer, True, mode="drive")


class Observer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.task = Task("draw a line", "mspaint.exe", "background", accepted=True)
        self.pick = AsyncMock(return_value=RECT)
        self.obs = Observations(self.task, True, lambda _: None, self.pick)
        frame(self.obs, 1, 1.0)

    async def test_budget_and_coordinates(self):
        obs = self.obs
        await obs.before_turn()
        guidance = await obs.guidance()
        self.assertIn(f"Turn 1 of {MAX_TURNS}", guidance)
        self.assertIn(f"{MAX_STROKES} of {MAX_STROKES} strokes left", guidance)
        self.assertIn("Approved canvas", guidance)
        await obs.dispatch(cmd())
        result(obs)
        frame(obs, 2, 3.1, "ink")
        await obs.before_turn()
        self.assertEqual(obs.observed, 1)
        self.assertIsNone(obs.pending)
        self.assertIn(f"{MAX_STROKES - 1} of {MAX_STROKES}", await obs.guidance())
        self.pick.assert_awaited_once()
        with self.assertRaisesRegex(UserError, "Repeated"):
            await obs.dispatch(cmd(2, "drag 118 46 8 46"))
        obs.paths = [LINE] * MAX_STROKES
        with self.assertRaisesRegex(UserError, "limit"):
            await obs.dispatch(cmd(2, "drag 20 30 80 36"))

    async def test_before_does_not_count_as_after(self):
        obs = self.obs
        await obs.dispatch(cmd())
        frame(obs, 2, 2.7, "ink")
        result(obs)
        frame(obs, 3, 3.01, "ink")
        wait = asyncio.create_task(obs.before_turn())
        await asyncio.sleep(0.08)
        self.assertFalse(wait.done())
        self.assertFalse(obs.observed)
        frame(obs, 4, 3.1, "ink")
        await wait
        self.assertEqual(obs.basis.seq, 4)

    async def test_bad_bounds_and_cancel(self):
        for value in (None, (-1, 2, 20, 46), (8, 90, 100, 99), (1, 1, 5, 5)):
            self.pick.return_value = value
            with self.assertRaises(UserError):
                await self.obs.dispatch(cmd())
            self.assertFalse(self.obs.paths)
        self.pick.return_value = RECT
        for line in ("drag 2 46 118 46", "drag 15 46 122 46", "drag 51 31 53 33"):
            with self.assertRaises(UserError):
                await self.obs.dispatch(cmd(line=line))

    async def test_no_ink_no_new_model_call(self):
        await self.obs.dispatch(cmd())
        result(self.obs)
        frame(self.obs, 2, 4.0, "status", table="t2")
        await self.obs.before_turn()
        with self.assertRaisesRegex(ProviderError, "No visible stroke"):
            await self.obs.guidance()
        self.assertFalse(self.obs.observed)
        self.assertEqual(len(self.obs.paths), 1)

    async def test_moved_window_stops(self):
        await self.obs.dispatch(cmd())
        result(self.obs)
        frame(self.obs, 2, 4.0, "ink", x=0)
        await self.obs.before_turn()
        self.assertIn("moved", self.obs.problem)
        with self.assertRaises(UserError):
            await self.obs.dispatch(cmd(2))

    async def test_changed_rows_prohibit_stale_coordinate_even_after_picker(self):
        obs = self.obs
        await obs.before_turn()
        frame(obs, 2, 1.5, "ink")
        with self.assertRaisesRegex(UserError, "changed at the target"):
            await obs.dispatch(cmd(line="click 116 46 left"))
        self.assertIsNone(obs.pending)
        with self.assertRaisesRegex(UserError, "changed at the target"):
            await obs.dispatch(cmd())
        self.assertFalse(obs.paths)
        await obs.dispatch(cmd(line="click 116 8 left"))
        self.assertEqual(obs.pending.before.seq, 2)

    async def test_refusal_wakes_observer_and_stops_retries(self):
        obs = self.obs
        await obs.dispatch(cmd())
        waiting = asyncio.create_task(obs.before_turn())
        await asyncio.sleep(0.01)
        result(obs, ok=False)
        await asyncio.wait_for(waiting, 0.3)
        self.assertIsNone(obs.pending)
        with self.assertRaisesRegex(ProviderError, "refused"):
            await obs.guidance()
        with self.assertRaisesRegex(UserError, "refused"):
            await obs.dispatch(cmd(line="click 12 13 left"))

    async def test_button_highlight_cannot_complete_before_dialog(self):
        obs = self.obs
        await obs.dispatch(cmd(line="press #1"))
        result(obs)
        frame(obs, 2, 3.06, kind="status", table="highlight")
        wait = asyncio.create_task(obs.before_turn())
        await asyncio.sleep(0.03)
        self.assertFalse(wait.done())
        frame(obs, 3, 3.44, kind="flyout", table="dialog")
        await asyncio.wait_for(wait, 0.4)
        self.assertEqual(obs.basis.table, "dialog")

    async def test_focus_without_visible_change_bound_to_same_field(self):
        obs = Observations(self.task, False, lambda _: None)
        frame(obs, 1, 1.0)
        await obs.dispatch(cmd(line="focus #2"))
        result(obs)
        frame(obs, 2, 4.0)
        await obs.before_turn()
        self.assertFalse(obs.observed)
        self.assertIn("No change was verified", await obs.guidance())
        for line in ("focus #2", 'type #1 "test"', "press #2"):
            with self.assertRaises(UserError):
                await obs.dispatch(cmd(2, line))
        await obs.dispatch(cmd(2, 'type #2 "test"'))
        self.assertFalse(obs.quiet)
        self.assertEqual(obs.pending.before.seq, 2)

    async def test_controls_only_uses_no_image(self):
        obs = Observations(self.task, False, lambda _: None, self.pick)
        rows = [dict(n=1, role="AXButton", title="Draft"), dict(n=2, role="AXButton", title="Help")]
        frame(obs, 1, 1.0, elements=rows)
        frame(obs, 2, 1.1, unchanged=True)
        self.assertFalse(obs.latest.jpeg)
        await obs.dispatch(cmd(line="press #1"))
        with self.assertRaises(UserError):
            await obs.dispatch(cmd(line="press #2"))
        result(obs)
        renumbered = [dict(rows[1], n=1), dict(rows[0], n=2)]
        frame(obs, 3, 4.0, table="t2", elements=renumbered)
        wait = asyncio.create_task(obs.before_turn())
        await asyncio.sleep(0)
        self.assertFalse(wait.done())
        self.assertFalse(obs.observed)
        frame(obs, 4, 4.2, table="t3")
        await asyncio.sleep(0.02)
        self.assertFalse(wait.done())
        frame(obs, 5, 4.5, table="t4", elements=[dict(rows[0], title="Saved"), rows[1]])
        frame(obs, 6, 4.6, table="t4", unchanged=True)
        await asyncio.wait_for(wait, 0.5)
        self.assertEqual(obs.observed, 1)
        self.pick.assert_not_awaited()
        with self.assertRaises(UserError):
            await obs.dispatch(cmd(2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
