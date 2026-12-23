"""Offline regression tests. Never load a model or write the research archive."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import summarize as summary

sys.path.insert(0, str(Path(__file__).parent / "runners"))
import historical
import paths
import study


class Scratch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, rows, name="synthetic"):
        file = self.root / (name + ".jsonl")
        file.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return file


def paint(index, ms=42):
    return dict(trial=index, profile="scroll", outcome="painted", full_ms=ms, stage_ms={"paint": 1})


class Latency(Scratch):
    def test_bilingual_prefix_never_promotes_whole_file(self):
        data = [
            dict(
                trial=i, language="en" if i % 2 else "he", paint_ms=99 if i % 2 else 100, stage_ms={"paint": 1}
            )
            for i in range(1, 41)
        ]
        _, _, table, claim, _ = summary.latency([self.write(data)])
        self.assertIn("buffered he | 20 | 20 | 0 | 0 | 0/20", table)
        self.assertIn("synthetic / buffered en (20/20)", claim)
        self.assertNotIn("buffered he", claim)

    def test_failed_requests_are_in_the_fraction(self):
        data = [paint(i) for i in range(1, 21)]
        data.extend(dict(trial=i, outcome="failed", full_ms=1) for i in range(21, 101))
        _, _, table, claim, _ = summary.latency([self.write(data)])
        self.assertIn("scroll | 100 | 20 | 80 | 0 | 20/100", table)
        self.assertNotIn("20/20", table + claim)
        self.assertIn("no qualifying series", claim)

    def test_gap_and_late_response_are_not_warmups(self):
        data = [dict(trial=1, outcome="response", full_ms=500)]
        data.extend(paint(i) for i in range(2, 22))
        data.append(dict(trial=23, profile="scroll", outcome="response", full_ms=3))
        rows = list(summary.trace_series(self.write(data)))
        self.assertEqual(rows[0][0][2:7], [22, 20, 0, 2, "20/22"])
        self.assertFalse(rows[0][1])
        self.assertIn("warm-up", rows[1][0][1])

    def test_retained_suffix_and_invalid_paint(self):
        data = [paint(i) for i in range(1, 21)]
        row, complete = next(summary.trace_series(self.write(data, "first-english")))
        self.assertEqual(row[2:7], [21, 20, 0, 1, "20/21"])
        self.assertFalse(complete)
        for change in (
            {"stage_ms": {}},
            {"full_ms": None},
            {"full_ms": -1},
            {"full_ms": True},
            {"outcome": "cancelled"},
        ):
            with self.subTest(change=change):
                row, complete = next(summary.trace_series(self.write([*data, dict(paint(21), **change)])))
                self.assertFalse(complete)
                self.assertEqual(row[2:7], [21, 20, 0, 1, "20/21"])

    def test_unassigned_gap_and_duplicate_trial(self):
        data = [dict(paint(i), profile="a" if i <= 20 else "b") for i in range(1, 42) if i != 21]
        rows = list(summary.trace_series(self.write(data)))
        self.assertFalse(any(complete for _, complete in rows))
        self.assertEqual(sum(row[2] for row, _ in rows), 41)
        with self.assertRaises(ValueError):
            list(summary.trace_series(self.write([paint(1), paint(1)])))


class Replay(Scratch):
    def test_study_writer_and_independent_checks(self):
        file = self.root / "e5.onnx.jsonl"
        with patch.object(study, "output", return_value=file), redirect_stdout(io.StringIO()):
            study.score("e5.onnx", lambda question: ("A", 0), threads={"intra_op": 2, "inter_op": 1})
        self.assertEqual(summary.verify_replay(file), 49)
        rows = summary.records(file)
        for change in (
            {"trial": 0},
            {"lang": "h"},
            {"prompt": "changed"},
            {"prompt_sha256": "0" * 64},
            {"fixture_sha256": "0" * 64},
            {"replay": "nova"},
            {"threads": {"intra_op": 3, "inter_op": 1}},
            {"ok": not rows[1]["ok"]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                summary.verify_replay(self.write([rows[0], dict(rows[1], **change), *rows[2:]], file.stem))
        with self.assertRaises(ValueError):
            summary.verify_replay(self.write(rows[:-1], file.stem))

    def test_server_and_legacy_thread_settings(self):
        for name, settings in (("lg", {"batch": 4, "decode": 4}), ("nova", {"intra_op": 3, "inter_op": 1})):
            file = self.root / (name + ".jsonl")
            with patch.object(study, "output", return_value=file), redirect_stdout(io.StringIO()):
                study.score(name, lambda question: ("A", 0), threads=settings)
            self.assertEqual(summary.verify_replay(file), 49)

    def test_retained_historical_targets(self):
        name = "historical-holdout"
        rows = [
            dict(
                r,
                actual=None,
                **paths.provenance(name, r["text"], paths.HISTORICAL_SHA, {"intra_op": 3, "inter_op": 1}),
            )
            for r in historical.holdout()
        ]
        self.assertEqual(summary.verify_replay(self.write(rows, name)), 60)
        rows[0]["expected"] = ["other", "action"]
        with self.assertRaises(ValueError):
            summary.verify_replay(self.write(rows, name))

    def test_changed_fixture_and_matcher_rejected(self):
        for path, digest in (
            (paths.fixtures / "requests.pydata", summary.REQUESTS_SHA),
            (paths.research / "runners/legacy_matching.py", summary.MATCHER_SHA),
            (paths.research / "results/intent/historical-holdout.jsonl", summary.HISTORICAL_SHA),
        ):
            original = summary.pinned(path, digest)
            copy = self.root / path.name
            copy.write_bytes(original.replace("\n", "\r\n").encode())
            self.assertEqual(paths.pinned_text(copy, digest), original)
            copy.write_bytes(copy.read_bytes() + b" ")
            for reader in (paths.pinned_text, summary.pinned):
                with self.assertRaises(ValueError):
                    reader(copy, digest)

    def test_earlier_flags_must_be_consistent(self):
        before = [
            dict(expected=None, actual=None, earlier=True),
            dict(expected=None, actual=["x", "y"], earlier=False),
        ]
        after = [before[0], dict(before[1], actual=None)]
        rows = list(summary.fresh_groups(before, after))
        self.assertEqual([r[2] for r in rows], ["0/1", "1/1", "1/1", "1/1"])
        with self.assertRaises(ValueError):
            list(summary.fresh_groups(before, [before[0], before[0]]))


if __name__ == "__main__":
    unittest.main()
