"""Host-only matrix checks. No Nova imports, NumPy, VM, model weights or live devices required."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __package__:
    from . import matrix
else:
    import matrix

RUN = "0123456789abcdef"


def observed(expected):
    return [] if expected[0] == "reject" else [expected]


def report(mode="smoke", misses=False):
    rows = []
    for i, trial in enumerate(matrix.trials(matrix.BANK, mode)):
        name, _, expected, _ = trial
        events = observed(expected)
        if misses:
            events = matrix.CLEAN_MISSES.get(name, events)
        rows.append(matrix.record(RUN, mode, i, trial, events, 0.125))
    return rows + [matrix.summary(RUN, mode, rows, 1.25)]


class MatrixTests(unittest.TestCase):
    def test_inventory(self):
        files = matrix.files()
        self.assertEqual(len(files), 54)
        self.assertEqual(len(set(files)), 54)
        self.assertTrue(all(not f.is_absolute() and ".." not in f.parts for f in files))
        self.assertEqual(len(list(matrix.trials(matrix.BANK, "full", generate=False))), 104)
        self.assertEqual({r["name"] for r in report()[:-1]}, matrix.SMOKE)

    def test_preflight_fails_even_outside_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for f in matrix.files():
                (root / f).parent.mkdir(exist_ok=True)
                shutil.copyfile(matrix.BANK / f, root / f)
            for f in ("bilingual/manifest.json", "manifest.json", "he_approval.json", "en_next_tab.wav"):
                original = (root / f).read_bytes()
                for damaged in (None, original[:-1], b"{}"):
                    if damaged is None:
                        (root / f).unlink()
                    else:
                        (root / f).write_bytes(damaged)
                    buf = io.StringIO()
                    with contextlib.redirect_stdout(buf):
                        self.assertEqual(matrix.execute(root, RUN, "smoke"), 2)
                    self.assertEqual(
                        json.loads(buf.getvalue()),
                        dict(kind="error", run=RUN, mode="smoke", sequence=0, phase="fixtures"),
                    )
                (root / f).write_bytes(original)

    def test_pcm_format(self):
        for channels, width, hz, n in [(2, 2, 16000, 4), (1, 1, 16000, 4), (1, 2, 8000, 4), (1, 2, 16000, 0)]:
            buf = io.BytesIO()
            with wave.open(buf, "wb") as f:
                f.setparams((channels, width, hz, n, "NONE", ""))
                f.writeframes(bytes(channels * width * n))
            with self.assertRaises(ValueError):
                matrix.read_pcm(buf.getvalue())
        with self.assertRaises(ValueError):
            matrix.read_pcm((matrix.BANK / "en_no_wake.wav").read_bytes()[:-2])

    def test_scoring(self):
        for expected, heard, outcome, approval in [
            (["label", "save"], [["label", "Save"]], "wrong", False),
            (["type", "hello"], [["draft", "hello"]], "wrong", False),
            (["type", "hello"], [["type", "hello "]], "wrong", False),
            (["type", "hello"], [], "omission", False),
            (["reject", ""], [["cancel", ""]], "false_positive", False),
            (["reject", ""], [["confirm", "7"]], "false_positive", True),
            (["confirm", "5"], [["confirm", "7"]], "wrong", True),
            (["confirm", "5"], [["confirm", "5"]] * 2, "wrong", True),
            (["stop", ""], [["stop", ""], ["confirm", "5"]], "wrong", True),
            (["cancel", ""], [["unknown", ""]], "wrong", False),
        ]:
            self.assertEqual(
                matrix.score("test", "clean", expected, heard),
                dict(outcome=outcome, false_approval=approval, regression=True),
            )
        for malformed in (None, "stop", [["stop"]], [["stop", None]], [["confirm", 5]]):
            with self.assertRaises(ValueError):
                matrix.score("test", "clean", ["reject", ""], malformed)

    def test_exact_misses_only(self):
        rows = report("clean", misses=True)
        summary = matrix.verify(rows, RUN, "clean")
        self.assertEqual(summary["status"], "known_misses")
        self.assertEqual([summary[k] for k in matrix.OUTCOMES], [38, 5, 4, 4, 0])
        for heard in ([["type", "Hello"]], [["confirm", "5"]], []):
            self.assertTrue(
                matrix.score("en_type_hello_short", "clean", ["type", "hello"], heard)["regression"]
            )
        improved = matrix.verify(report("clean"), RUN, "clean")
        self.assertEqual(improved["status"], "pass")
        self.assertEqual(improved["exact"], 46)

    def test_reject_mixed_truncated_or_tampered_runs(self):
        rows = report()
        self.assertEqual(matrix.verify(rows, RUN, "smoke")["status"], "pass")
        for bad in (rows[1:], rows[:-1], rows + rows, [rows[1], rows[0], *rows[2:]], [rows[1], *rows[1:]]):
            with self.assertRaises(ValueError):
                matrix.verify(bad, RUN, "smoke")
        for run, mode in [("0" * 16, "smoke"), (RUN, "clean"), (None, "full"), (RUN, "invalid")]:
            with self.assertRaises(ValueError):
                matrix.verify(rows, run, mode)
        for i, key, value in (
            (2, "sequence", 1),
            (0, "sequence", False),
            (1, "run", "a" * 16),
            (1, "mode", "clean"),
            (0, "kind", "error"),
            (1, "name", "other"),
            (1, "pcm_sha256", "f" * 64),
            (0, "expected", ["reject", ""]),
            (0, "heard", []),
            (0, "compute_ms", float("nan")),
            (-1, "compute_ms", 0),
            (-1, "load_ms", -1),
            (-1, "status", "known_misses"),
            (-1, "exact", 999),
            (-1, "extra", "private"),
        ):
            bad = list(rows)
            bad[i] = {**rows[i], key: value}
            with self.assertRaises(ValueError, msg=key):
                matrix.verify(bad, RUN, "smoke")

    def test_host_rejects_replaced_noise(self):
        rows = [
            matrix.record(RUN, "full", i, trial, observed(trial[2]), 5, "a" * 64)
            for i, trial in enumerate(matrix.trials(matrix.BANK, "full", generate=False))
        ]
        with self.assertRaises(ValueError):
            matrix.verify(rows + [{"load_ms": 1}], RUN, "full")

    def test_reject_conflicting_flags_or_bad_run(self):
        for args in (["--clean", "--full"], ["--smoke", "--full"], ["--run", "../other"], ["--run", "A" * 16]):
            with (
                patch.object(sys, "argv", ["matrix.py", str(matrix.BANK), *args]),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                matrix.main()
            self.assertEqual(caught.exception.code, 2)

    def test_partial_failure_does_not_print_error_details_or_summary(self):
        fake = SimpleNamespace(ROOT=Path("models"), Model=Mock())
        buf = io.StringIO()
        with (
            patch.dict(sys.modules, {"offline.stream_asr": fake}),
            patch.object(matrix, "replay", side_effect=[[], RuntimeError("private details")]),
            contextlib.redirect_stdout(buf),
        ):
            self.assertEqual(matrix.execute(matrix.BANK, RUN, "smoke"), 2)
        rows = [json.loads(line) for line in buf.getvalue().splitlines()]
        self.assertEqual([row["kind"] for row in rows], ["case", "error"])
        self.assertEqual(rows[-1], dict(kind="error", run=RUN, mode="smoke", sequence=1, phase="replay"))
        with self.assertRaises(ValueError):
            matrix.verify(rows, RUN, "smoke")

    def test_cli_output_and_single_model_load(self):
        fake = SimpleNamespace(ROOT=Path("models"), Model=Mock())
        buf = io.StringIO()
        with (
            patch.dict(sys.modules, {"offline.stream_asr": fake}),
            patch.object(matrix, "replay", return_value=[["confirm", "7"]]),
            patch.object(sys, "argv", ["matrix.py", str(matrix.BANK), "--smoke", "--run", RUN]),
            contextlib.redirect_stdout(buf),
        ):
            self.assertEqual(matrix.main(), 1)
        self.assertEqual([call.args[0] for call in fake.Model.call_args_list], ["en", "he"])
        self.assertTrue(buf.getvalue().isascii())
        rows = [json.loads(line) for line in buf.getvalue().splitlines()]
        summary = matrix.verify(rows, RUN, "smoke")
        self.assertEqual(
            (summary["status"], summary["false_approvals"], summary["regressions"]), ("regression", 8, 8)
        )


if __name__ == "__main__":
    unittest.main()
