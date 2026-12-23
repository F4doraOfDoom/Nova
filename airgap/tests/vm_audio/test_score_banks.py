"""Fast, offline checks for strict scoring, stored evidence and text routing."""

import json
import unittest

import score_banks as scorer


class ScoringTests(unittest.TestCase):
    def test_negatives_and_extra_events_are_strict(self):
        reject = ["reject", ""]
        stop = ["stop", ""]
        self.assertEqual(scorer.outcome(reject, []), "correct")
        self.assertEqual(scorer.outcome(reject, [stop]), "unexpected")
        self.assertEqual(scorer.outcome(stop, []), "omitted")
        self.assertEqual(scorer.outcome(stop, [stop, stop]), "wrong")
        self.assertEqual(scorer.outcome(["confirm", "5"], [["confirm", "9"]]), "wrong")
        self.assertEqual(scorer.outcome(["draft", "תפתח"], [["draft", "נפתח"]]), "wrong")
        self.assertEqual(scorer.outcome(["draft", "hello"], [["type", "hello"]]), "wrong")
        self.assertEqual(scorer.outcome(["label", "new chat"], [["label", "new chat"]]), "correct")

    def test_strict_summary(self):
        rows = [
            (["stop", ""], "correct"),
            (["reject", ""], "correct"),
            (["reject", ""], "unexpected"),
            (["key", "tab"], "omitted"),
            (["confirm", "9"], "wrong"),
        ]
        counts = scorer.summarize({i: dict(expected=k, outcome=v) for i, (k, v) in enumerate(rows)})
        self.assertEqual(
            counts,
            dict(
                trials=5,
                correct=2,
                omitted=1,
                wrong=1,
                unexpected=1,
                commands=3,
                exact_commands=1,
                negatives=2,
                inert=1,
            ),
        )

    def test_malformed_psv(self):
        lines = (scorer.BANK / "opus.psv").read_text(encoding="utf-8").splitlines()
        for bad in [
            lines[:-1],
            lines + [lines[0]],
            ["N01|text|confirm 7", *lines[1:]],
            ["N01|text|reject|other", *lines[1:]],
        ]:
            with self.assertRaises(ValueError):
                scorer.prompts(bad)

    def test_text_snapshot(self):
        snapshot = json.loads(scorer.RESULTS.read_text(encoding="utf-8"))["opus"]
        self.assertEqual(scorer.opus(), snapshot)
        self.assertEqual(snapshot["summary"]["inert"], 36)
        self.assertEqual(snapshot["records"]["P04"]["outcome"], "omitted")

    def test_audio_snapshot_keeps_manifest_and_waveforms(self):
        folder = scorer.BANK / "bilingual"
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        audio = json.loads(scorer.RESULTS.read_text(encoding="utf-8"))["bilingual"]
        self.assertEqual(set(manifest), set(audio["records"]))
        self.assertEqual(len(manifest), 20)
        for name, source in manifest.items():
            with self.subTest(name=name):
                r = audio["records"][name]
                for field in ["text", "sha256", "expected"]:
                    self.assertEqual(r[field], source[field])
                self.assertEqual(r["original_heard"], source["heard"])
                self.assertEqual(r["original_outcome"] == "correct", source["matches"])
                self.assertEqual(scorer.outcome(source["expected"], source["heard"]), r["original_outcome"])
                self.assertEqual(scorer.outcome(source["expected"], r["heard"]), r["outcome"])
                self.assertTrue(scorer.read_pcm(folder / (name + ".wav"), source["sha256"]))
        self.assertEqual(audio["summary"], scorer.summarize(audio["records"]))
        self.assertEqual(audio["changed_events"], ["bilingual_03"])
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            scorer.read_pcm(folder / "bilingual_01.wav", "0" * 64)


if __name__ == "__main__":
    unittest.main()
