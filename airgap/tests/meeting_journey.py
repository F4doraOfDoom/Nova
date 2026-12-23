"""Bilingual room rehearsal. Real bundled ASR, two synthetic voices, mock Chat Completions and real exports."""

import asyncio
import json
import sys
import tempfile
import threading
import unittest
import wave
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree as ET

if sys.flags.isolated:
    import start

    start.prepare()

from offline import RUNTIME, UserError
from offline import meeting_audio as audio
from offline import meeting_notes as notes
from offline.checks import Loopback, reply


class Summary(Loopback):
    """A fixed response tests transport and document fidelity, never model accuracy."""

    def respond(self, path, headers, body):
        normal = super().respond(path, headers, body)
        if normal[0] != 200:
            return normal
        text = json.dumps(
            dict(
                summary=["הסקירה נדחתה ליום חמישי."],
                minutes=["הישיבה תתקיים ביום שני בשעה 10 בבוקר."],
                decisions=["הסקירה נדחתה."],
                actions=["דנה תבדוק את ה-API ביום חמישי."],
                open_questions=["טרם נקבע מועד להפצה."],
            ),
            ensure_ascii=False,
        )
        return 200, *reply(text, body["stream"]), {}


def meeting(path):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        for lang in ("he", "en", "mixed"):
            with wave.open(str(RUNTIME / "samples" / f"minutes-{lang}.wav"), "rb") as src:
                if src.getparams()[:3] != (1, 2, 16000):
                    raise ValueError("Changed sample format")
                out.writeframes(src.readframes(src.getnframes()))
                out.writeframes(bytes(32000))


class Journey(unittest.TestCase):
    def test_turns_to_reviewed_text_and_export(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "room.wav"
            meeting(path)
            lines = []
            result = audio.from_wav(
                path, threading.Event(), lambda k, v: lines.append(v) if k == "line" else None, "he"
            )
            self.assertEqual((result.segments, result.gaps, result.unverified), (3, 0, True))
            self.assertEqual(len(lines), 3)
            self.assertEqual(len({line[:10] for line in lines}), 3)
            for line, required in zip(
                lines,
                (
                    ("ישיב", "שני", "בבוקר"),
                    ("review", "postponed", "thursday"),
                    ("דנה", "api", "חמישי"),
                ),
                strict=True,
            ):
                self.assertRegex(line, r"^\[\d\d:\d\d:\d\d\] ")
                # Every anchor must come from one reading of the turn.
                readings = line.casefold().split(audio.REVIEW_ENGLISH.casefold())
                self.assertTrue(any(all(word in reading for word in required) for reading in readings))
            self.assertNotIn(audio.REVIEW_ENGLISH, lines[0])
            self.assertTrue(lines[2].endswith(audio.REVIEW_ENGLISH))
            # Simulate a human checking English and mixed turns against the independent reference.
            pending = "\n".join(lines)
            lines[1] = lines[1][:10] + " The review was postponed until Thursday."
            lines[2] = lines[2][:10] + " דנה תבדוק את ה-API ביום חמישי."
            reviewed = "\n".join(lines) + "\nהערת עורך: טרם נקבע מועד להפצה."
            shown = asyncio.run(self.send(pending, reviewed, result.unverified))
            for suffix in (".txt", ".docx"):
                document = path.with_suffix(suffix)
                notes.save(document, "Weekly review", shown, reviewed, "he")
                if suffix == ".txt":
                    content = document.read_text(encoding="utf-8-sig")
                else:
                    with zipfile.ZipFile(document) as doc:
                        xml = ET.fromstring(doc.read("word/document.xml"))
                        content = "\n".join("".join(p.itertext()) for p in xml.findall(".//{*}p"))
                        self.assertNotIn('TargetMode="External"', doc.read("_rels/.rels").decode())
                for phrase in [
                    *lines,
                    notes.SPEAKERS["he"],
                    *notes.LABELS["he"],
                    "דנה תבדוק את ה-API",
                    "טרם נקבע",
                ]:
                    self.assertIn(phrase, content)

    async def send(self, pending, reviewed, unverified):
        async with Summary() as endpoint:
            for unresolved in (pending, audio._english_turn("Approved?", lambda: "Approved.")):
                with self.assertRaisesRegex(UserError, "Compare the two"):
                    await notes.summarize(
                        endpoint.cfg,
                        endpoint.key,
                        unresolved,
                        "he",
                        threading.Event(),
                        lambda _: None,
                    )
                self.assertFalse(endpoint.requests)
            for stream in (False, True):
                cfg = replace(endpoint.cfg, streaming=stream, images=True, model="internal-test-alias")
                shown = await notes.summarize(
                    cfg,
                    endpoint.key,
                    reviewed,
                    "he",
                    threading.Event(),
                    lambda _: None,
                    unverified=unverified,
                )
                body = endpoint.requests[-1]
                self.assertEqual(body["model"], cfg.model)
                self.assertEqual(body["stream"], stream)
                system, user = body["messages"]
                self.assertEqual((system["role"], user["role"]), ("system", "user"))
                self.assertIn("completeness is unknown", system["content"])
                self.assertEqual(json.loads(user["content"]), {"source": "transcript", "content": reviewed})
                self.assertNotIn("image_url", json.dumps(body))
                self.assertNotIn("tools", body)
            self.assertEqual(len(endpoint.requests), 2)
            self.assertFalse(endpoint.redirects or endpoint.unauthenticated or endpoint.failure)
            return shown

    def test_hebrew_code_switching_keeps_the_original_decoder(self):
        other = Mock(side_effect=AssertionError)
        for text in ("הסקירה נדחתה", "פגישה בשעה 10:00?", "לא."):
            self.assertEqual(audio._english_turn(text, other), text)
        for text in ("דנה תבדוק את ה-API", "Approved? לא", "דנה אמרה Yes"):
            self.assertEqual(audio._english_turn(text, other), f"{text}   {audio.REVIEW_ENGLISH}")
        self.assertEqual(
            audio._english_turn("דנה תבדוק איי פי איי", other),
            f"דנה תבדוק API   {audio.REVIEW_ENGLISH}",
        )
        self.assertIn(audio.REVIEW_ENGLISH, audio._english_turn("Declined.", None))
        self.assertEqual(
            audio._english_turn("Approved?", lambda: "no", (("בדקו אנגלית", "Site"),)),
            f"Approved?   {audio.REVIEW_ENGLISH}   no",
        )
        other.assert_not_called()

    def test_english_crosscheck_never_changes_numbers_or_adds_decisions(self):
        text = "We did not approve 300 builds."
        for proposal in (
            "We did not approve 30 builds.",
            "We did approve 300 builds.",
            "We did now approve 300 builds.",
        ):
            self.assertEqual(
                audio._english_turn(text, lambda text=proposal: text),
                f"{text}   {audio.REVIEW_ENGLISH}   {proposal}",
            )
        for before, after in (
            ("-30", "+30"),
            ("eighty", "eight"),
            ("Tuesday", "Thursday"),
            ("inactive", "active"),
            ("accept", "accepted"),
        ):
            first, second = "The agenda says " + before, "The agenda says " + after
            reading = audio._english_turn(first, lambda text=second: text)
            self.assertEqual(reading, f"{first}   {audio.REVIEW_ENGLISH}   {second}")
        for first, second in (
            ("Approved?", "Approved."),
            ("Approved.", "Approved?"),
            ("We approved it.", "We approved it?"),
            ("No", "Yes"),
            ("Not yet", "Now"),
            ("API v2", "API v3"),
            ("We can’t proceed", "We can proceed"),
        ):
            reading = audio._english_turn(first, lambda text=second: text)
            self.assertEqual(reading, f"{first}   {audio.REVIEW_ENGLISH}   {second}")
        self.assertEqual(audio._english_turn("Not yet.", lambda: "not yet"), "Not yet.")
        for missing in (Mock(side_effect=RuntimeError), Mock(return_value=" ")):
            self.assertEqual(audio._english_turn(text, missing), f"{text}   {audio.REVIEW_ENGLISH}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
