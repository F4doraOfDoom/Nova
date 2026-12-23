"""Offline consent, file recovery and meeting text checks. No microphone, Qt window or server."""

import errno
import json
import sys
import tempfile
import threading
import unittest
import wave
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

if sys.flags.isolated:
    import start

    start.prepare()

from offline import UserError, microphones
from offline import meeting_audio as audio
from offline import meeting_notes as notes
from offline.policy import Settings

SAMPLE = b"\x00\x20\x00\xe0" * (audio.BLOCK // 2)
MIC = microphones.Microphone(7, "QA room", 0, audio.RATE)
CFG = Settings(url="https://fixture.invalid/v1", images=True, structured=True)
TEXT = "[00:00:03] QA will review.\n[00:00:08] תיקון. טרם נקבע מועד."
KEY = "FAKE_TEST_KEY"


class Device:
    def __init__(self, controls):
        self.controls = controls
        self.mic = MIC
        self.opens = self.closes = self.reads = self.scans = 0
        self.on_open = self.on_read = lambda: None

    def query_devices(self, index, *, kind):
        assert kind == "input" and index == MIC.index
        return dict(
            index=self.mic.index,
            name=self.mic.name,
            hostapi=self.mic.hostapi,
            default_samplerate=self.mic.rate,
            max_input_channels=1,
        )

    def query_hostapis(self):
        self.scans += 1
        return [{"name": "Windows WASAPI"}]

    def RawInputStream(self, **options):
        assert options["device"] == MIC.index
        return self

    def __enter__(self):
        self.opens += 1
        self.on_open()
        return self

    def __exit__(self, *_):
        self.closes += 1

    def read(self, count):
        assert count == audio.BLOCK
        self.reads += 1
        self.on_read()
        if self.reads > 4:
            self.controls.stop()
        return SAMPLE if self.mic == MIC else b"XX" * count, False


class Capture(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.folder / "fixture.wav"
        self.controls = audio.Controls()
        self.controls.microphone = MIC
        self.device = Device(self.controls)
        self.events = []
        self.cancel = threading.Event()

    def capture(self, callback=lambda *_: None):
        def observe(event, value):
            self.events.append(event)
            callback(event, value)

        return audio.capture(
            self.path,
            self.controls,
            self.cancel,
            observe,
            "en",
            device=self.device,
            decode=lambda *_: "synthetic",
        )

    def check_pcm(self, blocks, *, interrupted=True):
        with wave.open(str(self.path), "rb") as wav:
            self.assertEqual(wav.getnframes(), blocks * audio.BLOCK)
            self.assertEqual(wav.readframes(wav.getnframes()), SAMPLE * blocks)
        result = audio.from_wav(self.path, threading.Event(), lambda *_: None, decode=lambda *_: "synthetic")
        self.assertAlmostEqual(result.seconds, blocks / 10)
        self.assertEqual(result.interrupted or result.unverified, interrupted)
        self.assertEqual(self.device.opens, self.device.closes)

    def test_device_swapped_inside_open(self):
        self.device.on_open = lambda: setattr(self.device, "mic", replace(MIC, name="other"))
        with self.assertRaisesRegex(UserError, "changed"):
            self.capture()
        self.assertEqual((self.device.opens, self.device.closes, self.device.reads), (1, 1, 0))
        self.assertNotIn("active", self.events)
        self.assertFalse(self.path.exists())

    def test_device_swap_while_reading_discards_the_crossing_block(self):
        def swap():
            if self.device.reads == 4:
                self.device.mic = replace(MIC, rate=48000)

        self.device.on_read = swap
        with self.assertRaisesRegex(UserError, "changed"):
            self.capture()
        self.assertEqual(self.events.count("tick"), 3)
        self.check_pcm(3)

    def test_resume_rechecks_device_and_never_opens_a_replacement(self):
        def pause():
            if self.device.reads == 4:
                self.controls.change()

        def resume(event, _):
            if event == "paused":
                self.device.mic = replace(MIC, name="replacement")
                self.controls.change()

        self.device.on_read = pause
        with self.assertRaisesRegex(UserError, "changed"):
            self.capture(resume)
        self.assertIn("paused", self.events)
        self.assertEqual(self.device.opens, 1)
        self.check_pcm(3)

    def test_live_checkpoint_survives_without_finalization(self):
        snapshots = []

        def save(event, _):
            if event == "tick":
                snapshots.append(self.path.read_bytes())

        self.capture(save)
        self.check_pcm(4, interrupted=False)
        self.assertEqual(len(snapshots), 4)
        self.assertLess(self.device.scans, self.device.reads)  # no full rescan per block
        for i, raw in enumerate(snapshots, 1):
            self.path = self.folder / f"crash-{i}.wav"
            self.path.write_bytes(raw)
            self.check_pcm(i)

    def test_disk_full_short_pcm_write_and_torn_header(self):
        original_open = Path.open
        for fault in ("short", "full", "header", "trailer"):
            with self.subTest(fault=fault):
                self.path = self.folder / (fault + ".wav")
                self.controls = audio.Controls()
                self.controls.microphone = MIC
                self.device = Device(self.controls)
                failures = []

                def inject(path, *args, fault=fault, failures=failures, **kwargs):
                    stream = original_open(path, *args, **kwargs)
                    if path != self.path or args[0] != "x+b":
                        return stream
                    write = stream.write

                    def damaged(data):
                        pcm = len(data) == len(SAMPLE) and stream.tell() == 44 + 3 * len(SAMPLE)
                        header = stream.tell() == 40 and int.from_bytes(data, "little") == 4 * len(SAMPLE)
                        if not failures and (
                            (pcm and fault in ("short", "full"))
                            or (header and fault == "header")
                            or (fault == "trailer" and bytes(data).startswith(b"nv01"))
                        ):
                            failures.append(fault)
                            if fault == "full":
                                raise OSError(errno.ENOSPC, "synthetic fault")
                            return write(data[: len(data) // 2])
                        return write(data)

                    stream.write = damaged
                    return stream

                with patch.object(Path, "open", inject), self.assertRaises(UserError):
                    self.capture()
                self.assertEqual(failures, [fault])
                self.check_pcm(4 if fault == "trailer" else 3)

    def test_disk_flush_error_preserves_unverified_audio(self):
        with (
            patch.object(audio.os, "fsync", side_effect=OSError(errno.ENOSPC, "full")),
            self.assertRaises(UserError),
        ):
            self.capture()
        self.check_pcm(4)


def meeting_class():
    if sys.platform == "win32":
        from offline.meetings import Meetings

        return Meetings
    # Import the actual consent handlers on a host without PySide. No widget
    # is instantiated and no native module is loaded.
    core, widgets = Mock(), Mock()
    core.QObject = widgets.QWidget = object
    with patch.dict(
        sys.modules,
        {
            "PySide6.QtCore": core,
            "PySide6.QtWidgets": widgets,
            "PySide6.QtGui": Mock(),
            "offline.glass": Mock(),
            "offline.mic_ui": Mock(),
        },
    ):
        from offline.meetings import Meetings

        return Meetings


class Consent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meetings = meeting_class()

    def setUp(self):
        m = self.meetings.__new__(self.meetings)
        self.m = m
        m.window = SimpleNamespace(
            desktop=SimpleNamespace(active=None),
            pending_close=False,
            job=None,
            cfg=CFG,
            key=KEY,
            approve_request=Mock(return_value=True),
            begin=Mock(),
        )
        m.transcript, m.notes = Mock(), Mock()
        m.transcript.toPlainText.return_value = TEXT
        m.notes.toPlainText.return_value = ""
        for edit in (m.transcript, m.notes):
            edit.document().revision.return_value = 4
        m.mode, m.language = Mock(), Mock()
        m.mode.currentData.return_value = "en"
        m.language.currentData.return_value = "he"
        m.mic = SimpleNamespace(available=True, selected=MIC, name=MIC.name)
        m.filename = Mock(return_value=Path("fake.wav"))
        m.begin, m.message = Mock(), Mock()
        m.confirm_clear = Mock(return_value=True)
        m.partial = m.unverified = m.stale = False

    def test_recording_requires_consent_on_the_same_session_and_device(self):
        m = self.m
        for outcome in ("denied", "changed", "closing", "edited", "accepted"):
            with self.subTest(outcome=outcome):

                def consent(*_, outcome=outcome):
                    m.begin.assert_not_called()
                    if outcome == "changed":
                        m.mic.selected = replace(MIC, index=8)
                    elif outcome == "closing":
                        m.window.pending_close = True
                    elif outcome == "edited":
                        m.notes.document().revision.return_value += 1
                    return outcome != "denied"

                m.mic.selected = MIC
                m.window.pending_close = False
                m.window.approve_request.side_effect = consent
                with (
                    patch.object(audio, "local_file", return_value=Path("fake.wav")),
                    patch.dict(self.meetings.start_recording.__globals__, {"read_terms": lambda: ()}),
                ):
                    m.start_recording()
                if outcome == "accepted":
                    self.assertEqual(m.begin.call_args.kwargs["microphone"], MIC)
                else:
                    m.begin.assert_not_called()

    def test_voice_handoff_rechecks_device_after_tab_change(self):
        m = self.m
        m.dirty = set()
        m.next_folder = m.previous = None
        m.window.tabs, m.window.footer, m.window.meeting_index = Mock(), Mock(), 2
        m.window.tabs.setCurrentIndex.side_effect = lambda _: setattr(m.mic, "selected", replace(MIC, index=8))
        self.assertFalse(m.start_from_voice(microphone=MIC))
        m.window.tabs.setCurrentIndex.assert_called_once_with(2)
        m.begin.assert_not_called()
        m.window.approve_request.assert_not_called()

    def test_notes_and_transcript_revisions_are_bound_to_consent(self):
        m = self.m
        for unresolved in (
            audio._english_turn("Approved?", lambda: "approved"),
            audio._english_turn("מחר deploy", None),
            audio._english_turn("Declined", lambda: ""),
        ):
            m.transcript.toPlainText.return_value = TEXT + "\n" + unresolved
            m.ask()
            m.message.assert_called_with(audio.REVIEW_INSTRUCTION, error=True)
            m.window.approve_request.assert_not_called()
            m.window.begin.assert_not_called()
        m.transcript.toPlainText.return_value = TEXT
        for edit in (m.notes, m.transcript):

            def edit_during_review(*_, edit=edit):
                edit.document().revision.return_value += 2  # edit, then restore the same text
                return True

            m.window.approve_request.side_effect = edit_during_review
            m.ask()
            m.window.begin.assert_not_called()
        m.window.approve_request.side_effect = None
        m.transcript.toPlainText.return_value = TEXT + "\u202e"
        m.ask()
        preview = m.window.approve_request.call_args.args[2]
        self.assertTrue(preview.endswith(TEXT))
        self.assertIn(CFG.url, preview)
        self.assertNotIn(KEY, preview)
        with patch.object(notes, "generate") as generate:
            m.window.begin.call_args.args[-1](lambda _: None, threading.Event())
        self.assertEqual(generate.call_args.args[:4], (CFG, KEY, TEXT, "he"))

    def test_stale_notes_are_not_exported_after_nested_dialog_edit(self):
        m = self.m
        m.views = Mock()
        m.views.currentIndex.return_value = 1

        def change(_):
            m.stale = True
            m.transcript.document().revision.return_value += 1
            return Path("fake.docx")

        m.filename.side_effect = change
        with patch.object(notes, "save") as save:
            m.export_file()
        save.assert_not_called()


class TextOnly(unittest.TestCase):
    def test_cancelled_or_disconnected_summary_never_opens_transport(self):
        for cancel in (True, False):
            with self.subTest(cancel=cancel):
                stop = threading.Event()
                if cancel:
                    stop.set()
                connection = CFG if cancel else replace(CFG, url="")
                transport = Mock()
                coro = notes.summarize(connection, KEY, TEXT, "he", stop, lambda _: None, transport=transport)
                with self.assertRaises(UserError):
                    coro.send(None)
                transport.assert_not_called()

    def test_approved_gateway_receives_reviewed_text_and_derived_notes_only(self):
        requests = []
        reply = dict(summary=["Draft"], minutes=["Review"], decisions=[], actions=[], open_questions=[])

        class Transport:
            def __init__(self, cfg, key, *, timeout):
                assert cfg == CFG and key == KEY

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_):
                pass

            async def request_text(self, body):
                requests.append(body)
                return json.dumps(reply)

        async def immediate(request, _):
            return await request

        text = "A" * notes.PART + "\n" + TEXT
        with patch.object(notes, "cancelled_call", immediate):
            coro = notes.summarize(CFG, KEY, text, "he", threading.Event(), lambda _: None, transport=Transport)
            with self.assertRaises(StopIteration) as result:
                coro.send(None)
        self.assertEqual(result.exception.value, notes.display(reply, "he"))
        expected = [("part", x) for x in notes.parts(text)] + [
            ("notes", "\n\n".join([notes.display(reply, "he")] * 2))
        ]
        self.assertEqual(len(requests), len(expected))
        for body, (source, value) in zip(requests, expected, strict=True):
            self.assertEqual(body["model"], CFG.model)
            self.assertFalse(set(body) & {"tools", "tool_choice", "structured_outputs", "images"})
            self.assertNotIn(KEY, json.dumps(body))
            system, user = body["messages"]
            self.assertIn("no automatic speaker identification", system["content"])
            self.assertEqual(user["role"], "user")
            self.assertEqual(json.loads(user["content"]), {"source": source, "content": value})

    def test_interrupted_exports_leave_no_plausible_partial_copy(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for suffix in ("txt", "docx"):
            path = folder / ("notes." + suffix)
            with (
                patch.object(notes.os, "fsync", side_effect=OSError(errno.ENOSPC, "full")),
                self.assertRaises(UserError),
            ):
                notes.save(path, "Title", "Draft", TEXT, "en")
            self.assertFalse(path.exists())
            path.write_bytes(b"previous")
            with self.assertRaises(UserError):
                notes.save(path, "Title", "Draft", TEXT, "en")
            self.assertEqual(path.read_bytes(), b"previous")

    def test_localized_warning_for_transcript_and_minutes(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        for lang, warning in (("he", "אינה מזהה דוברים"), ("en", "does not identify speakers")):
            for suffix in ("txt", "docx"):
                for kind in ("transcript", "minutes"):
                    path = folder / f"{lang}-{kind}.{suffix}"
                    notes.save(
                        path,
                        "Title",
                        TEXT if kind == "minutes" else "",
                        TEXT if kind == "transcript" else "",
                        lang,
                    )
                    if suffix == "txt":
                        text = path.read_text(encoding="utf-8-sig")
                    else:
                        with zipfile.ZipFile(path) as doc:
                            text = "".join(ET.fromstring(doc.read("word/document.xml")).itertext())
                    self.assertIn(warning, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
