"""Offline tests for research-only model evidence, with no microphone, network or execution."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "runners"))
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1] / "src"))

import intent_probe as probe  # noqa: E402
import synthetic_model as replay  # noqa: E402


class Evidence(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "response.json"
        self.item = ["chrome.exe", ["new tab"]]
        self.gold = {"language": "en", "kind": "key", "value": "new tab", "context": "chrome.exe"}
        self.example = {"1": (self.item, self.gold)}
        self.batch = probe.bind(self.example, "fresh", "gold")
        self.path.write_text(json.dumps({next(iter(self.batch)): "key:new tab"}))

    def test_source_prompt_and_dataset_are_bound(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(probe.check(self.batch, self.path), 0)
        switched = {"1": (["chrome.exe", ["close tab"]], self.gold)}
        for items, dataset, mode in (
            (self.example, "next", "gold"),
            (self.example, "fresh", "dual"),
            (switched, "fresh", "gold"),
        ):
            with self.assertRaises(ValueError):
                probe.check(probe.bind(items, dataset, mode), self.path)

    def test_output_cannot_hide_trailing_data_or_duplicate_ids(self):
        key = next(iter(self.batch))
        for payload in (
            self.path.read_bytes() + b" " * 40000 + b"!",
            b"[]",
            b"{}",
            ('{"%s":"key:save","%s":"key:new tab"}' % (key, key)).encode(),
        ):
            self.path.write_bytes(payload)
            with self.assertRaises(ValueError):
                probe.check(self.batch, self.path)

    def test_no_answer_or_dataset_identifiers_in_prompt(self):
        changed = {"1": (self.item, dict(self.gold, value="SECRET_ANSWER"))}
        self.assertEqual(probe.bind(changed, "fresh", "gold").keys(), self.batch.keys())
        with redirect_stdout(io.StringIO()) as output:
            probe.emit(probe.bind(changed, "fresh", "gold"))
        self.assertNotIn("SECRET_ANSWER", output.getvalue())
        self.assertEqual(json.loads(output.getvalue().splitlines()[-1]), {next(iter(self.batch)): self.item})

    def test_static_guards_require_supported_app(self):
        for key, context, expected in (
            ("paste", "windowsterminal.exe", "reject:"),
            ("paste", "notepad.exe", "key:paste"),
            ("save as", "winword.exe", "reject:"),
            ("save as", "notepad.exe", "key:save as"),
            ("open chrome downloads", "chrome.exe", "key:open downloads"),
            ("open chrome downloads", "msedge.exe", "reject:"),
            ("new tab", "winword.exe", "reject:"),
            ("not a supported key", "chrome.exe", "invalid"),
        ):
            self.assertEqual(probe.apply_key_rules("key:" + key, context), expected)

    def test_no_unverified_audio_source(self):
        self.assertEqual(len(probe.rows("gold", None)), 120)
        self.assertEqual(len(probe.rows("gold", None, "next")), 84)
        with self.assertRaises(ValueError):
            probe.rows("dual", self.path)

    def test_normalized_meetings_use_real_section_boundaries(self):
        commands, meetings = replay.cases()
        self.assertEqual((len(commands), len(meetings)), (56, 24))
        for row in meetings:
            chunks = list(replay.prompts(row).values())
            self.assertEqual(len(chunks), 2 if row["id"] == "MX08" else 1)
            text = "".join(json.loads(messages[1]["content"])["content"] for messages in chunks)
            self.assertEqual(text, replay.notes.clean(row["transcript"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
