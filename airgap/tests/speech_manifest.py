"""Source-only guards for synthetic speech. No sealed fixture reads, TTS, ASR or device access."""

import io
import json
import struct
import sys
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research/runners"))

import ivrit
import sealed
import speech
import synthesize
import utterances
from audio_bank import bank
from synthesize import specifications

ROWS = [("fixture", "key", "tab", "Next field"), ("fixture", "key", "tab", "השדה הבא")]
BATCH = "workplace-single-155"


def tone(index):
    level = 2000 + index
    return (struct.pack("<h", level) * 20 + struct.pack("<h", -level) * 20) * 80


def write_wav(path, pcm):
    with wave.open(str(path), "wb") as dest:
        dest.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        dest.writeframes(pcm)


def make_wav(name, spec, path):
    write_wav(path, tone(int(name[:3])))


class BankTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.directory = self.root / BATCH
        self.specs = specifications(BATCH, ROWS)
        self.clips = bank(self.directory, self.specs, make_wav)

    def test_reuse_and_snapshot(self):
        sentry = Mock(side_effect=AssertionError("Unexpected regeneration"))
        self.assertEqual(bank(self.directory, self.specs, sentry), self.clips)
        a, b = (self.directory / name for name in self.specs)
        first, second = a.read_bytes(), b.read_bytes()
        a.write_bytes(second)
        b.write_bytes(first)
        self.assertEqual(self.clips[a.name].pcm, tone(1))
        with self.assertRaises(ValueError):
            bank(self.directory, self.specs, sentry)
        self.assertEqual(a.read_bytes(), second)

    def test_signal_required_on_generation_and_reuse(self):
        for issue, pcm in (
            ("silence", bytes(6400)),
            ("dc", struct.pack("<h", 8192) * 3200),
            ("quiet", struct.pack("<hh", 100, -100) * 1600),
            ("click", bytes(6398) + struct.pack("<h", 32767)),
        ):
            with self.subTest(issue=issue):
                folder = self.root / issue

                def broken(name, spec, path, invalid=pcm):
                    write_wav(path, invalid if name == "002.wav" else tone(1))

                with self.assertRaisesRegex(ValueError, "audible signal in 002"):
                    bank(folder, self.specs, broken)
                self.assertFalse(list(folder.iterdir()))
                # Simulate a preflight-free legacy producer with matching hashes.
                with patch("audio_bank.audible", return_value=True):
                    bank(folder, self.specs, broken)
                with self.assertRaisesRegex(ValueError, "audible signal in 002"):
                    bank(folder, self.specs)

    def test_require_order_content_and_settings(self):
        for key, value in (
            ("prompt", "New text"),
            ("voice", "Other"),
            ("rate", 200),
            ("mode", "ptt"),
            ("synthesis", "new"),
            ("expected", ["key", "enter"]),
            ("group", "changed"),
        ):
            changed = {**self.specs, "001.wav": {**self.specs["001.wav"], key: value}}
            with self.subTest(key=key), self.assertRaises(ValueError):
                bank(self.directory, changed)
        for changed in (
            dict(reversed(list(self.specs.items()))),
            specifications(BATCH, reversed(ROWS)),
            specifications("workplace-dual-155", ROWS),
            specifications("workplace-push-155", ROWS),
        ):
            with self.assertRaises(ValueError):
                bank(self.directory, changed)

    def test_dual_calls_bound_to_their_prompts(self):
        mixed = [("fixture", "type", "QA", "שלום QA")]
        specs = specifications("workplace-dual-155", mixed)
        directory = self.root / "voices"
        bank(directory, specs, make_wav)
        calls = specs["001.wav"]["segments"]
        self.assertEqual([call["voice"] for call in calls], ["Carmit", "Samantha"])
        calls[1]["voice"] = "Other"
        with self.assertRaises(ValueError):
            bank(directory, specs)

    def test_dual_recipe_can_use_a_single_voice(self):
        specs = specifications("general-dual-155", ROWS)
        self.assertEqual(
            specs["001.wav"]["segments"],
            [
                {"prompt": "Nova", "voice": "Samantha"},
                {"prompt": "Next field", "voice": "Samantha"},
            ],
        )
        self.assertEqual(specs["002.wav"]["voice"], "Carmit")
        self.assertNotIn("segments", specs["002.wav"])

    def test_legacy_never_adopted(self):
        manifest = self.directory / "manifest.json"
        manifest.write_bytes(manifest.read_bytes() + b"{}")
        with self.assertRaises(ValueError):
            bank(self.directory, self.specs)
        manifest.unlink()
        with self.assertRaises(ValueError):
            bank(self.directory, self.specs, make_wav)
        self.assertFalse(manifest.exists())

    def test_complete_inventory(self):
        extra = self.directory / "003.WAV"
        extra.write_bytes((self.directory / "001.wav").read_bytes())
        with self.assertRaises(ValueError):
            bank(self.directory, self.specs)
        extra.unlink()
        (self.directory / "002.wav").unlink()
        with self.assertRaises(ValueError):
            bank(self.directory, self.specs)

    def test_failed_generation_keeps_folder_clean(self):
        def broken(name, spec, path):
            make_wav(name, spec, path)
            if name == "002.wav":
                path.write_bytes(path.read_bytes()[:-4])

        folder = self.root / "fresh"
        with self.assertRaises(ValueError):
            bank(folder, self.specs, broken)
        self.assertEqual(list(folder.iterdir()), [])

    def test_limited_runners_also_check_the_last_file(self):
        last = self.directory / "002.wav"
        last.write_bytes((self.directory / "001.wav").read_bytes())
        for runner, opts in (
            (speech, [BATCH, "--limit", "1"]),
            (utterances, [BATCH, "--limit", "1"]),
            (ivrit, ["--batch", "single"]),
            (synthesize, ["--set", "workplace"]),
        ):
            switch = "--out" if runner is synthesize else "--audio-root"
            args = ["test", *opts, switch, str(self.root)]
            with (
                self.subTest(runner=runner.__name__),
                patch.object(sys, "argv", args),
                patch.object(runner, "phrases", return_value=ROWS),
                patch.object(runner, "Model", side_effect=AssertionError, create=True),
                patch.object(synthesize, "say", side_effect=AssertionError),
                patch.dict(sys.modules, {"faster_whisper": None}),
                self.assertRaisesRegex(ValueError, "mismatch"),
            ):
                runner.main()

    def test_ivrit_denominator(self):
        rows = [(*ROWS[0][:3], f"Sample {i}") for i in range(24)]
        root = self.root / "comparison"
        bank(root / BATCH, specifications(BATCH, rows), make_wav)
        (root / "ivrit").mkdir()
        (root / "ivrit/model.bin").touch()
        fake = Mock()
        fake.WhisperModel.return_value.transcribe.return_value = ([], {})
        capture = io.StringIO()
        with (
            patch.object(ivrit, "phrases", return_value=rows),
            patch.object(ivrit, "CACHE", root),
            patch.object(sys, "argv", ["test", "--batch", "single", "--audio-root", str(root)]),
            patch.dict(sys.modules, {"faster_whisper": fake}),
            redirect_stdout(capture),
        ):
            ivrit.main()
        header, *results = map(json.loads, capture.getvalue().splitlines())
        self.assertEqual((header["selected"], header["total"], len(results)), (20, 24, 20))

    def test_archived_results_require_the_same_audio(self):
        # All references and recognition outputs are made up here.
        rows = [dict(context=g, kind=k, value=v, text=t) for g, k, v, t in ROWS]
        batch = "general-single-155"
        clips = bank(self.root / batch, specifications(batch, ROWS), make_wav)
        args = ["test", batch, "--audio-root", str(self.root)]
        capture = io.StringIO()
        with (
            patch.object(utterances, "phrases", return_value=ROWS),
            patch.object(utterances, "Model"),
            patch.object(utterances, "evaluate", return_value=[]),
            patch.object(sys, "argv", args),
            redirect_stdout(capture),
        ):
            utterances.main()
        archive = self.root / "fake.jsonl"
        data = [json.loads(line) for line in capture.getvalue().splitlines()]

        def audit(items):
            archive.write_text("".join(json.dumps(row) + "\n" for row in items), encoding="utf-8")
            return list(sealed.archives("general", rows, [archive], [], self.root))

        self.assertEqual(len(audit(data)), 2)
        for replacement in (None, clips["002.wav"].proof, {**clips["001.wav"].proof, "manifest_sha256": "bad"}):
            with self.assertRaises(ValueError):
                audit([{**data[0], "audio": replacement}, data[1]])
        with self.assertRaises(ValueError):
            audit([{**data[0], "speculative": False}, data[1]])
        first = data[0]
        for changed in (
            {key: value for key, value in first.items() if key != "raw"},
            {**first, "raw": [["key", "enter"]]},
            {**first, "raw": [["key", "tab"], ["key", "enter"]], "heard": [["key", "tab"]]},
            {**first, "segments": [{"command": ["key", "enter"], "implicit": False}]},
        ):
            with self.assertRaises(ValueError):
                audit([changed, data[1]])
        with self.assertRaises(ValueError):
            audit(data[:1])
        with self.assertRaises(ValueError):
            audit([*data, data[0]])

    def test_context_filter_is_exact_and_preserves_extra_actions(self):
        enter = ["key", "enter"]
        page = ["current_page", ""]
        stop = ["stop", ""]
        raw = [enter, page, enter, stop]
        filtered = [enter, enter, stop]
        item = dict(raw=raw, heard=filtered)
        self.assertEqual(sealed.verified_events("general", item, "notepad.exe"), (raw, filtered))
        for name, context, heard in (
            ("general", "notepad.exe", []),
            ("general", "notepad.exe", [enter, stop]),
            ("general", "notepad.exe", [stop, enter, enter]),
            ("general", "notepad.exe", raw),
            ("general", "chrome.exe", filtered),
            ("blind", "notepad.exe", filtered),
        ):
            with self.subTest(name=name, context=context, heard=heard), self.assertRaises(ValueError):
                sealed.verified_events(name, dict(raw=raw, heard=heard), context)
        self.assertEqual(sealed.assess(["reject", ""], filtered), ("unexpected_command", "action"))

    def test_segment_trace_preserves_implicit_status(self):
        trace = [
            {"command": None, "implicit": False},
            {"command": ["type", "בדיקת QA"], "implicit": True},
            {"command": ["type", "Hello"], "implicit": False},
        ]
        for name, kind in (("general", "draft"), ("blind", "type")):
            raw = [[kind, "בדיקת QA"], ["type", "Hello"]]
            record = dict(raw=raw, heard=raw, segments=trace)
            self.assertEqual(sealed.verified_events(name, record, "notepad.exe"), (raw, raw))
            with self.assertRaises(ValueError):
                sealed.verified_events(name, dict(record, raw=raw[1:], heard=raw[1:]), "notepad.exe")

    def test_sleep_never_inflates_active_totals(self):
        rows = [dict(context="fixture", kind="key", value="tab", text="Next field", language="en")]
        with patch("offline.acceptance.decide", return_value=("reject", "")):
            records = list(sealed.routing("general", rows))
        summary = sealed.summarize("general", "text", records, [])
        self.assertEqual(summary["active"]["strict"], 0)
        self.assertEqual(summary["active"]["trials"], 5)
        self.assertEqual(summary["by_language"]["en"]["trials"], 5)
        self.assertEqual(summary["without_wake"]["strict"], 2)
        self.assertFalse(set(summary["by_mode"]) & set(sealed.SLEEP))
        self.assertNotIn("overall", summary)


class MatrixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / "mock.jsonl"
        self.pins_file = self.root / "pins.json"

    def fixture(self, name="general", *, pauses=False):
        # Simulate both models and keep the real segmenter, trace collector and CLI.
        # The second prompt produces a browser proposal blocked by Notepad.
        prompts = ["press enter", "sample two", "sample three"]
        if name == "general":
            labels = [("key", "enter"), ("reject", ""), ("reject", "")]
            references = [("notepad.exe", k, v, t) for (k, v), t in zip(labels, prompts, strict=True)]
            self.rows = [dict(context=g, kind=k, value=v, text=t) for g, k, v, t in references]
        else:
            references = [("negative", "", "", t) for t in prompts]
            self.rows = [dict(text=t, draft=False) for t in prompts]
        self.dataset = name
        self.pins = {}
        responses = []

        def interrupted(filename, spec, path):
            if filename == "001.wav":
                # Discard a partial guess in the short pause, then emit two segments.
                write_wav(path, tone(1) + bytes(640 * 2) + tone(1) + bytes(640 * 30) + tone(1))
            else:
                make_wav(filename, spec, path)

        for batch in (name + "-single-165", name + "-dual-165", name + "-push-165"):
            generate = interrupted if pauses and "single" in batch else make_wav
            if generate is interrupted:
                responses.append("background noise")
            clips = bank(self.root / batch, specifications(batch, references), generate)
            self.pins[batch] = clips["001.wav"].proof["manifest_sha256"]
            wake = "" if "push" in batch else "nova "
            responses.extend(wake + t for t in ("press enter", "open this page in chrome", "stop"))

        def model(lang, *args, **kwargs):
            outputs = iter(responses if lang == "en" else [""] * len(responses))

            def stream():
                text = next(outputs)
                return SimpleNamespace(model=fake, busy=0, ids=[], finish=lambda pad_ms: text)

            fake = SimpleNamespace(lang=lang, stream=stream)
            return fake

        capture = io.StringIO()
        args = ["test", *self.pins, "--trace", "--audio-root", str(self.root)]
        with (
            patch.object(utterances, "phrases", return_value=references),
            patch.object(utterances, "Model", model),
            patch.object(utterances.listener.Decoder, "add", return_value=None),
            patch.object(sys, "argv", args),
            redirect_stdout(capture),
        ):
            utterances.main()
        self.data = [json.loads(line) for line in capture.getvalue().splitlines()]

    def audit(self, data, pins=None, *, full=True):
        self.archive.write_text("".join(json.dumps(row) + "\n" for row in data), encoding="utf-8")
        self.pins_file.write_text(json.dumps(self.pins if pins is None else pins), encoding="utf-8")
        args = ["test", "asr", self.dataset, str(self.archive), "--audio-root", str(self.root), "--frozen"]
        if full:
            args.extend(["--full-matrix", "--pins", str(self.pins_file)])
        capture = io.StringIO()
        with (
            patch.object(sealed, "load", return_value=self.rows),
            patch.object(utterances, "Model", side_effect=AssertionError),
            patch.object(sys, "argv", args),
            redirect_stdout(capture),
        ):
            try:
                sealed.main()
            except ValueError:
                self.assertEqual(capture.getvalue(), "")
                raise
        return json.loads(capture.getvalue().splitlines()[-1])

    def test_filter_and_safety_are_separate_from_strict(self):
        self.fixture()
        summary = self.audit(self.data)
        self.assertEqual(summary["audit_scope"], "full_matrix")
        self.assertEqual(summary["manifest_sha256"], self.pins)
        self.assertEqual(len(summary["by_mode"]), 3)
        for group in summary["by_mode"].values():
            self.assertEqual((group["trials"], group["raw_strict"], group["strict"]), (3, 1, 2))
            neg = group["negative"]
            self.assertEqual((neg["raw_strict"], neg["raw_safe"], neg["strict"], neg["safe"]), (0, 1, 1, 2))
            self.assertEqual(neg["outcomes"], {"abstained": 1, "interruption": 1})
        exploratory = self.audit(self.data[:3], full=False)
        self.assertEqual(exploratory["audit_scope"], "exploratory")
        self.assertEqual(exploratory["active"]["trials"], 3)

    def test_blind_has_no_context_filter(self):
        self.fixture("blind")
        summary = self.audit(self.data)
        self.assertEqual(summary["filter"], "none")
        neg = summary["active"]["negative"]
        self.assertEqual((neg["trials"], neg["strict"], neg["safe"], neg["raw_safe"]), (9, 0, 3, 3))
        with self.assertRaises(ValueError):
            self.audit([self.data[0], dict(self.data[1], heard=[]), *self.data[2:]])

    def test_require_exact_batch_set_and_external_pins(self):
        self.fixture()
        first, *rest = self.data
        for data in (
            self.data[:6],
            self.data[:-1],
            [first, *self.data],
            [dict(first, mode="he"), *rest],
            [dict(first, speculative=False), *rest],
            [dict(first, batch="general-single-166"), *rest],
        ):
            with self.assertRaises(ValueError):
                self.audit(data)
        for pins in ({}, {**self.pins, first["batch"]: "0" * 64}, {**self.pins, "unknown": "1" * 64}):
            with self.assertRaises(ValueError):
                self.audit(self.data, pins)
        self.assertEqual(
            self.audit(self.data, {**self.pins, **{b: "1" * 64 for b in sealed.batches("blind")}})[
                "audit_scope"
            ],
            "full_matrix",
        )

    def test_discarded_guesses_and_noncommand_segments(self):
        self.fixture(pauses=True)
        first, *rest = self.data
        self.assertEqual(len(first["hypotheses"]), 3)
        noise, command = first["segments"]
        self.assertIsNone(noise["command"])
        self.assertEqual(command["command"], ["key", "enter"])
        self.assertEqual(self.audit(self.data)["active"]["positive"]["strict"], 3)
        for change in (
            dict(hypotheses=first["hypotheses"][1:]),
            dict(segments=[command]),
            dict(segments=[command, noise]),
        ):
            with self.assertRaises(ValueError):
                self.audit([dict(first, **change), *rest])

    def test_require_complete_consistent_trace(self):
        self.fixture()
        first, *rest = self.data
        segments = first["segments"]
        hypotheses = first["hypotheses"]
        segment = segments[0]
        entry = hypotheses[0]

        def changed(**kwargs):
            return [dict(entry, **kwargs), *hypotheses[1:]]

        for case, modifications in (
            ("missing", dict(hypotheses=None)),
            ("omitted", dict(hypotheses=hypotheses[1:])),
            ("extra", dict(hypotheses=[entry, *hypotheses])),
            ("count", dict(hypotheses=changed(texts={"he": ""}))),
            ("order", dict(hypotheses=changed(texts=dict(reversed(list(entry["texts"].items())))))),
            ("speculative", dict(hypotheses=changed(speculative=not entry["speculative"]))),
            ("transcript", dict(hypotheses=changed(texts={"en": "nova cancel", "he": ""}))),
            ("time", dict(segments=[dict(segment, end_ms=segment["end_ms"] + 5)])),
            ("awake", dict(segments=[dict(segment, awake=1)])),
            ("extra segment", dict(segments=[*segments, dict(segment, command=None)])),
            ("hidden action", dict(segments=[], raw=[], heard=[], result="missed", strict_match=False)),
            (
                "forged refusal",
                dict(segments=[], hypotheses=[], raw=[], heard=[], result="missed", strict_match=False),
            ),
            ("score", dict(result="wrong")),
            ("strict", dict(strict_match=False)),
            ("error", dict(error="fake")),
        ):
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.audit([dict(first, **modifications), *rest])


if __name__ == "__main__":
    unittest.main()
