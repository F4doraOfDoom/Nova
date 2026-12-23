"""Standalone packaged Windows test. Synthetic desktop speech, PCM, replies and loopback model."""

# ruff: noqa: E402
import asyncio
import json
import os
import tempfile
import threading
import time
import wave
import zipfile
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import start

start.prepare()
from PySide6.QtCore import QTimer

from offline import meeting_audio, meeting_notes, microphones, recorder_control
from offline.checks import Loopback, reply
from offline.listener import Heard, choose
from offline.policy import COUNTS
from offline.timings import Timeline
from offline.ui import Review, Window, application
from offline.voice_commands import Box

STATS = dict(suite="executive-flow", checks=0, failures=0, recordings=0, http_posts=0, exports=0)
TITLE = "LOCAL_TITLE_42 ישיבת הנהלה"
RAW = "Proposed release Friday. PRIVATE_DRAFT_43"
FINAL = "Correction: release deferred. מיכל owns QA by Thursday."
ANSWER = dict(
    summary=["Release deferred pending QA."],
    minutes=["Friday was proposed."],
    decisions=["[00:00:01] Release deferred."],
    actions=["[00:00:01] מיכל owns QA by Thursday."],
    open_questions=["New date unknown."],
)


def check(ok, label):
    STATS["checks"] += 1
    if not ok:
        raise AssertionError(label)


class Server(Loopback):
    reject = False

    def respond(self, path, headers, body):
        STATS["http_posts"] += 1
        normal = super().respond(path, headers, body)
        if normal[0] != 200:
            return normal
        if self.reject:
            return 503, "application/json", json.dumps({"error": self.key + RAW}).encode(), {}
        mime, data = reply(json.dumps(ANSWER, ensure_ascii=False), body["stream"])
        return 200, mime, data, {}


class Desktop:
    busy = False

    def __init__(self):
        self.keys = set()
        self.closed = threading.Event()

    def lock(self):
        self.busy = True
        return 1

    def close(self, handle):
        self.busy = False

    def register(self, ref, key, mod, vk):
        self.keys.add(key)
        return True

    def unregister(self, ref, key):
        self.keys.remove(key)

    def held(self, key):
        return False

    def screen_rect(self, screen):
        g = screen.geometry()
        return Box(g.x(), g.y(), g.width(), g.height())

    def listen(self, session, lang, notify, post, win):
        session.speaking_enabled = True
        notify("ready", 1)
        session.stop.wait(30)
        self.closed.set()


class Microphone:
    """A read straddling each spoken control must be discarded, even after resume."""

    def __init__(self, desktop):
        self.desktop = desktop
        self.streams = self.closed = 0
        self.devices = []
        self.endpoint = microphones.Microphone(7, "Boardroom", 0, 16000, True, "Boardroom USB #7")
        self.frames = [sample * meeting_audio.BLOCK for sample in (b"\x00\x20", b"\x00\x30")]
        self.tail = bytes(meeting_audio.BYTES)
        self.boundary = b"\x00\x40" * meeting_audio.BLOCK

    def query_devices(self, index=None, kind=None):
        d = self.desktop
        self.exclusive = d.closed.is_set() and not d.busy and not d.keys
        # The default after approval is a different source. Only the
        # named, previously approved index may ever supply a sample.
        return dict(
            index=7 if index == 7 else 8,
            name="Boardroom" if index == 7 else "Other",
            hostapi=0,
            default_samplerate=16000,
            max_input_channels=1,
        )

    def RawInputStream(self, **kwargs):
        self.devices.append(kwargs.get("device"))
        return self

    def __enter__(self):
        self.index = self.streams
        self.streams += 1
        self.count = 0
        return self

    def __exit__(self, *args):
        self.closed += 1

    def read(self, size):
        if self.disconnect and self.index == 1:
            raise OSError("Synthetic disconnect on resume")
        self.count += 1
        if self.count <= 7:
            return self.frames[self.index], False
        if self.count <= 10:
            return self.tail, False
        limit = time.monotonic() + 6
        while self.controls.snapshot() == (2 * self.index, False) and not self.controls.stopped.wait(0.002):
            if time.monotonic() > limit:
                raise TimeoutError("Spoken recorder control")
        return self.boundary, False

    def decode(self, pcm, mode, terms):
        text = (RAW, FINAL)[self.frames.index(pcm[: meeting_audio.BYTES])]
        if mode == "he":
            return meeting_audio._english_turn(text, lambda: text, terms)
        return text

    def commands(self, pcm):
        return [self.phrases[self.frames.index(pcm[: meeting_audio.BYTES])]]


async def scenario(app, folder, server, lang, stack, disconnect):
    errors = []
    desktop = Desktop()
    mic = Microphone(desktop)
    mic.disconnect = disconnect
    capture = meeting_audio.capture
    detector = recorder_control.RecorderControl

    def record(path, controls, *args):
        mic.controls = controls
        return capture(path, controls, *args, device=mic, decode=mic.decode)

    def spoken(*args):
        return detector(*args, decode=mic.commands)

    def intercept(target, **kwargs):
        return stack.enter_context(patch(target, **kwargs))

    english = lang == "en"
    word = "nova" if english else "computer"
    mic.phrases = (
        ("Nova pause recording", "Nova stop recording") if english else ("מחשב השהה הקלטה", "מחשב עצור הקלטה")
    )
    cfg = replace(server.cfg, wake=word, streaming=english)
    intercept("sys.excepthook", new=lambda t, e, tb: errors.append(e))
    intercept("threading.excepthook", new=lambda event: errors.append(event.exc_value))
    intercept("offline.settings.load", return_value=cfg)
    intercept("offline.settings.bearer", return_value=server.key)
    intercept("offline.windows.visible_apps", return_value=[])
    intercept("offline.meetings.read_terms", return_value=())
    intercept("offline.meeting_audio.capture", new=record)
    intercept("offline.recorder_control.RecorderControl", new=spoken)
    playback = intercept("offline.replies.play")
    discovery = intercept("offline.microphones.enumerate_inputs", return_value=[mic.endpoint])
    w = Window()
    d, m = w.desktop, w.meetings
    m.mic.attach()
    w.show()
    w.tabs.setCurrentIndex(w.desktop_index)
    d.switch("hands")
    d.model.setChecked(False)
    m.mode.setCurrentIndex(m.mode.findData(lang))
    m.language.setCurrentIndex(m.language.findData(lang))

    async def until(test, stage):
        deadline = time.monotonic() + 10
        while True:
            app.processEvents()
            if errors:
                raise errors[0]
            if test():
                return
            if time.monotonic() > deadline:
                raise AssertionError(f"{stage}: {w.job}, {d.state.text()}, {m.state.text()}, {m.notice.text()}")
            await asyncio.sleep(0.003)

    async def say(text):
        cmd, awake, line = choose([text], True, word)
        check(awake and cmd, "wake and parse")
        meter = Timeline(d.mode, "route", w.bench.feed)
        d.report("heard", Heard(cmd, (100, 101, (50, 60)), meter, awake, d.active.setting[1], line))
        await until(lambda: not meter.active, "desktop feedback")
        await until(
            lambda: (
                not d.active
                or (not d.replies.stop and time.perf_counter() >= getattr(d.active, "listen_after", 0))
            ),
            "reply echo guard",
        )

    async def handoff():
        desktop.closed.clear()
        w.tabs.setCurrentIndex(w.desktop_index)
        d.start(desktop, desktop.listen)
        await until(lambda: d.ready, "desktop start")
        for correct in (False, True):
            await say("Nova record this meeting" if english else "מחשב תקליט את הפגישה")
            check(
                d.pending
                and d.pending.digit in d.bar.status.text()
                and d.pending.plan.microphone == mic.endpoint
                and mic.endpoint.label in d.bar.status.text()
                and d.pending.plan.language == m.mode.currentData()
                and m.mode.currentText() in d.bar.status.text(),
                "visible consent challenge for the exact microphone",
            )
            check(playback.call_args.args[0][-1] == "code" + d.pending.digit, "spoken challenge matches")
            check(not mic.streams and not list(folder.rglob("*.wav")), "no recording before consent")
            code = d.pending.digit if correct else ("1" if d.pending.digit != "1" else "2")
            await say(("Nova confirm " if english else "מחשב אשר ") + code)
            if not correct:
                check(d.active and not d.pending and not mic.streams, "wrong challenge declined")
        await until(lambda: not d.active, "desktop shutdown")

    prompts = []

    def decide(approve):
        dialog = app.activeModalWidget()
        if isinstance(dialog, Review):
            prompts.append((dialog.details.toPlainText(), dialog.cancel.isDefault()))
            (dialog.approve if approve else dialog.cancel).click()

    def review(button, approve):
        count = len(prompts)
        check(button.isEnabled(), "review action enabled")
        QTimer.singleShot(0, lambda: decide(approve))
        button.click()
        check(len(prompts) == count + 1 and prompts[-1][1], "fresh review with cancellation default")

    if disconnect:
        m.transcript.setPlainText(RAW)
        m.title.setText(TITLE)
        d.start(desktop, desktop.listen)
        await until(lambda: d.ready and m.mic.available, "desktop and room microphone ready")
        await say("Nova record this meeting" if english else "מחשב תקליט את הפגישה")
        check(
            d.active and d.ready and not d.pending and w.job == "desktop",
            "no code requested and still listening",
        )
        check("New meeting" in d.bar.status.text(), "clear recovery without losing the draft")
        check(
            not playback.called and not mic.streams and not server.requests and not m.saved and not m.badge,
            "unsaved work blocks spoken handoff",
        )
        await say("Nova open meetings" if english else "מחשב פתח פגישות")
        await until(
            lambda: not d.active and m.mic.available and w.tabs.currentIndex() == w.meeting_index,
            "speaker opened Meetings",
        )
        check(
            (m.title.text(), m.transcript.toPlainText(), m.notes.toPlainText()) == (TITLE, RAW, ""),
            "blocked handoff preserves prior work",
        )
        review(m.new, True)
        prompts.clear()

    await handoff()
    await until(lambda: mic.closed == 1 and m.transcript.toPlainText(), "spoken pause")
    check(discovery.call_count == 1 + int(disconnect), "input discovery before consent only")
    check(mic.exclusive and not d.active and not d.bar and mic.devices == [7], "exclusive handoff")
    check(w.isVisible() and w.tabs.currentIndex() == w.meeting_index, "meeting page")
    check(
        m.badge.isVisible()
        and m.badge.pause.isEnabled()
        and m.controls.snapshot() == (1, True)
        and mic.streams == 1,
        "paused mic off",
    )
    check(m.controls.wake == word and not server.requests, "wake preserved, local only")
    m.badge.pause.click()
    await until(lambda: w.job is None, "spoken stop and transcript drain")
    check(
        not m.badge and not m.controls and mic.streams == mic.closed == 2 and mic.devices == [7, 7],
        "all streams closed on the approved device",
    )
    check(m.saved.is_relative_to(folder) and m.partial == disconnect, "local WAV status")
    frames = mic.frames[:1] if disconnect else mic.frames
    with wave.open(str(m.saved), "rb") as wav:
        check(
            wav.readframes(wav.getnframes()) == b"".join(f * 7 + mic.tail * 3 for f in frames),
            "WAV excludes buffers crossing pause or stop",
        )
    STATS["recordings"] += 1
    if disconnect:
        check(m.interrupted and m.warning.isVisible() and not m.retry.isVisible(), "interruption marked")
        check(m.transcript.toPlainText() == f"[00:00:00] {RAW}", "last valid audio retained")
        review(m.generate, False)
        check(not server.requests and not w.job, "declined partial transcript stays local")
        txt = folder / "partial.txt"
        intercept("offline.meetings.QFileDialog.getSaveFileName", return_value=(str(txt), ""))
        m.export.click()
        text = txt.read_text(encoding="utf-8-sig")
        check(RAW in text and FINAL not in text and "חלקי" in text, "partial export explicitly marked")
        STATS["exports"] += 1
        check(w.close(), "partial recording shutdown")
        w.deleteLater()
        app.processEvents()
        return
    original = f"[00:00:00] {RAW}\n[00:00:01] {FINAL}"
    if not english:
        pending = original + " " + meeting_audio.REVIEW_ENGLISH
        # Decline an unexpected modal so a failed guard fails the test instead of hanging.
        QTimer.singleShot(0, lambda: decide(False))
        m.generate.click()
        app.processEvents()
        check(
            m.generate.isEnabled()
            and not prompts
            and m.transcript.toPlainText() == pending
            and m.notice.text() == meeting_audio.REVIEW_INSTRUCTION
            and not w.job
            and not server.requests,
            "unverified mixed reading blocks submission until reviewed",
        )
        # Simulate checking the mixed reading against the scripted audio.
        m.transcript.setPlainText(original)
    check(m.transcript.toPlainText() == original, "complete timestamped transcript")
    reviewed = original.replace(" PRIVATE_DRAFT_43", "")
    m.title.setText(TITLE)
    review(m.generate, False)
    check(
        not w.job and not server.requests and m.transcript.toPlainText() == original, "decline preserves work"
    )
    w.tabs.setCurrentIndex(w.desktop_index)
    w.tabs.setCurrentIndex(w.meeting_index)
    m.transcript.setPlainText(reviewed)

    # A busy server gets one disclosed retry of the same approved text.
    if english:
        review(m.generate, True)
        await until(lambda: w.job is None, "initial draft")
        check(m.notes.isVisible() and not m.notes.isReadOnly(), "first draft available to edit")
        local = "LOCAL_ONLY_MINUTES_44"
        m.notes.setPlainText(local)
        server.reject = True
        review(m.generate, True)
        await until(lambda: w.job is None, "summary service unavailable")
        check(
            "one retry per busy request" in prompts[-1][0]
            and len(server.requests) == 3
            and m.notes.toPlainText() == local,
            "failure after the disclosed retry preserves local draft",
        )
        check(m.transcript.toPlainText() == reviewed and m.unsaved, "failure preserves corrected transcript")
        feedback = m.notice.text() + w.footer.text()
        check(server.key not in feedback and RAW not in feedback, "server echo kept out of UI")
        server.reject = False
        review(m.generate, False)
        check(not w.job and len(server.requests) == 3, "declining retry prevents resubmission")

    review(m.generate, True)
    await until(lambda: w.job is None, "executive notes")
    check(all(cfg.url in p and server.key not in p for p, _ in prompts), "review destination")
    expected = 4 if english else 1
    check(
        not (server.failure or server.redirects or server.unauthenticated) and len(server.requests) == expected,
        "only approved submissions and one disclosed busy retry",
    )
    for body in server.requests:
        check(body == meeting_notes.payload(cfg, lang, "transcript", reviewed), "only reviewed text sent")
        check(
            json.loads(body["messages"][1]["content"]) == {"source": "transcript", "content": reviewed},
            "exact approved transcript",
        )
    if english:
        check(m.previous and m.previous[0] == local, "edited draft recoverable after retry")
    check(
        m.views.currentIndex() == 1 and m.notes.toPlainText() == meeting_notes.display(ANSWER, lang),
        "complete executive draft",
    )
    doc, txt = folder / "minutes.docx", folder / "transcript.txt"
    intercept("offline.meetings.QFileDialog.getSaveFileName", side_effect=[(str(doc), ""), (str(txt), "")])
    m.export.click()
    m.tabs[0].click()
    m.export.click()
    with zipfile.ZipFile(doc) as archive:
        root = ElementTree.fromstring(archive.read("word/document.xml"))
        minutes = "".join(root.itertext())
    check(
        all(
            s in minutes
            for s in [
                TITLE,
                meeting_notes.SPEAKERS[lang],
                *meeting_notes.LABELS[lang],
                *(a[0] for a in ANSWER.values()),
            ]
        )
        and RAW not in minutes
        and reviewed not in minutes,
        "minutes DOCX",
    )
    check(
        txt.read_text(encoding="utf-8-sig")
        == "\n\n".join((TITLE, meeting_notes.SPEAKERS[lang], reviewed)) + "\n",
        "transcript TXT",
    )
    STATS["exports"] += 2
    check(not m.unsaved and len(server.requests) == expected, "local exports clear dirty flags")
    if english:

        def keep_previous():
            dialog = app.activeModalWidget()
            if isinstance(dialog, Review):
                dialog.cancel.click()

        QTimer.singleShot(0, keep_previous)
        check(not w.close() and w.isVisible(), "previous draft protected after exporting replacement")
        check(m.previous[0] == local, "previous unsaved text retained")

        def discard_previous():
            dialog = app.activeModalWidget()
            if isinstance(dialog, Review):
                dialog.approve.click()

        QTimer.singleShot(0, discard_previous)
    check(w.close(), "clean shutdown")
    w.deleteLater()
    app.processEvents()


async def main():
    COUNTS.install()
    with tempfile.TemporaryDirectory() as root:
        os.environ.update(QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=root)
        app = application()
        app.setQuitOnLastWindowClosed(False)
        check(app.platformName() == "offscreen", "offscreen only")
        for lang, disconnect in (("en", False), ("he", False), ("en", True)):
            folder = Path(root) / ("disconnect" if disconnect else lang)
            folder.mkdir()
            os.environ["LOCALAPPDATA"] = str(folder)
            async with Server() as server:
                with ExitStack() as stack:
                    await scenario(app, folder, server, lang, stack, disconnect)
        check(not COUNTS.external_attempts and not COUNTS.lookups, "loopback only")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except BaseException:
        STATS["failures"] += 1
        raise
    finally:
        print("NOVA_BENCHMARK " + json.dumps(STATS, separators=(",", ":")), flush=True)
