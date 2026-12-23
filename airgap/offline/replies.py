"""Local speech replies. No credentials, prompts, titles, screen text or transcripts are spoken."""

from __future__ import annotations

import re
import threading
import time
import wave
from concurrent.futures import Future
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, Signal

from . import RUNTIME, UserError, microphones, settings
from .glass import Combo
from .spoken_text import PROMPTS

VOICE_MODES = {"permissions": "Approvals only", "actions": "All actions", "off": "Off"}
VOICES = {"auto": "Match speech", "he": "עברית", "en": "British English", "custom": "Custom voice"}
ECHO_GUARD = 0.24
STALL_TIMEOUT = 2.0
SHUTDOWN_TIMEOUT = 1.5
OUTPUT_UNSAFE = "Speaker did not close. Listening stopped. Check Windows sound and restart Nova if needed."
OUTPUT_TIMEOUT = "Speaker stopped responding. Check Windows sound output."


def language(voice, text, fallback=""):
    if voice in ("en", "he"):
        return voice
    if re.search(r"[א-ת]", text):
        return "he"
    if re.search("[a-zA-Z]", text):
        return "en"
    return fallback or "he"


def custom_folder():
    return settings.file_name().parent / "Voices" / "Custom"


def clip(key, lang, custom=False):
    if key not in PROMPTS or lang not in ("he", "en"):
        raise UserError("Unknown voice reply.")
    name = key + ".wav"
    path = RUNTIME / "replies" / lang / name
    supplied = False
    if custom:
        folder = custom_folder()
        candidate = folder / lang / name
        for part in (folder.parent, folder, candidate.parent, candidate):
            if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
                raise UserError("Use regular local files for your custom voice.")
        if candidate.exists():
            path = candidate
            supplied = True
        elif key == "preview":
            raise UserError("Add preview.wav to your local Custom voice folder first.")
    try:
        if path.stat().st_size > 500000:
            raise ValueError
        with wave.open(str(path), "rb") as f:
            rate = f.getframerate()
            frames = f.getnframes()
            if (
                f.getnchannels() != 1
                or f.getsampwidth() != 2
                or f.getcomptype() != "NONE"
                or not 8000 <= rate <= 48000
                or not rate // 10 <= frames <= 6 * rate
            ):
                raise ValueError
            pcm = f.readframes(frames)
            if len(pcm) != 2 * frames:
                raise ValueError
            if supplied:
                import numpy as np

                # Reject DC, nearly silent clips and isolated ticks. These
                # are audibility checks, not verification of the spoken words.
                samples = np.frombuffer(pcm, "<i2").astype(float)
                block = rate // 50
                levels = samples[: len(samples) // block * block].reshape(-1, block).std(axis=1)
                if abs(samples.mean()) > 0.05 * 32768 or np.count_nonzero(levels > 32768 * 0.01) < 3:
                    raise ValueError
            return pcm, rate
    except (OSError, wave.Error, EOFError, ValueError, RuntimeError, OverflowError):
        raise UserError("Check the local voice WAV files or choose a different voice.") from None


def _prepare(keys, lang, custom, stop, device):
    from freefall.audio.sources import resample

    if device is None:
        device = microphones.backend()
    info = device.query_devices(kind="output")
    rate = int(info["default_samplerate"])
    channels = min(2, int(info["max_output_channels"]))
    if not 8000 <= rate <= 192000 or channels < 1:
        raise UserError("No speaker available. Check Windows sound settings.")
    frames = rate // 50
    pieces = []
    for key in keys:
        if stop.is_set():
            return
        try:
            pcm, original = clip(key, lang, custom)
        except UserError:
            if not custom or key == "preview":
                raise
            # A missing or damaged custom phrase should not silence the
            # consent question or suppress future confirmation numbers.
            pcm, original = clip(key, lang, False)
        pieces.append(resample(pcm, original, rate))
    data = bytes(frames * 8).join(pieces)
    if channels == 2:
        import numpy as np

        data = np.frombuffer(data, dtype="<i2").repeat(2).tobytes()
    if stop.is_set():
        return
    size = frames * channels * 2
    return device, rate, channels, size, data


@microphones.audio_session
def play(keys, lang, custom, stop, *, device=None):
    """Bound driver calls without aborting a native write from another thread."""
    if stop.is_set():
        return
    halt = threading.Event()
    done = threading.Event()
    drained = threading.Event()
    release = Future()
    issue = None
    progress = time.monotonic()
    deadline = progress + microphones.OPEN_TIMEOUT + STALL_TIMEOUT
    playing = False

    def worker():
        nonlocal deadline, progress, playing, issue
        sink = None
        try:
            prepared = _prepare(keys, lang, custom, stop, device)
            if prepared is None or halt.is_set() or stop.is_set():
                return
            backend, rate, channels, size, data = prepared
            position = 0

            def fill(output, frames, clock, status):
                nonlocal position, progress
                count = frames * channels * 2
                if halt.is_set() or stop.is_set() or status:
                    output[:] = bytes(count)
                    raise backend.CallbackAbort
                part = data[position : position + count]
                output[:] = part.ljust(count, b"\0")
                position += len(part)
                progress = time.monotonic()
                if position == len(data):
                    raise backend.CallbackStop

            sink = backend.RawOutputStream(
                samplerate=rate,
                channels=channels,
                dtype="int16",
                latency="low",
                blocksize=size // (channels * 2),
                callback=fill,
                finished_callback=drained.set,
            )
            if halt.is_set() or stop.is_set():
                return
            progress = time.monotonic()
            deadline = progress + len(data) / (2 * rate * channels) + STALL_TIMEOUT
            playing = True
            sink.start()
            while not drained.wait(0.02):
                if halt.is_set() or stop.is_set():
                    sink.abort()
                    return
            if position != len(data) and not stop.is_set():
                raise UserError(OUTPUT_TIMEOUT)
        except BaseException as exc:
            halt.set()
            issue = exc
            if sink is not None:
                try:
                    sink.abort()
                except Exception:
                    pass
        finally:
            halt.set()
            try:
                if sink is not None:
                    sink.close(ignore_errors=False)
                release.set_result(time.monotonic() + ECHO_GUARD)
            except BaseException:
                # Never report a successful drain or re-enable capture on
                # an unconfirmed device close, even after cancellation.
                issue = UserError(OUTPUT_UNSAFE)
            finally:
                done.set()

    threading.Thread(target=worker, name="nova-speaker", daemon=True).start()
    expired = False
    while not done.wait(0.02):
        now = time.monotonic()
        expired = now >= deadline or (playing and now - progress >= STALL_TIMEOUT)
        if expired or stop.is_set():
            halt.set()
            done.wait(SHUTDOWN_TIMEOUT)
            break
    if not done.is_set() or not release.done():
        microphones.quarantine_output(release)
        raise UserError(OUTPUT_UNSAFE)
    if expired:
        raise UserError(OUTPUT_TIMEOUT)
    if issue:
        if isinstance(issue, UserError):
            raise issue
        raise UserError("Cannot play speech. Check Windows sound output.") from None


class Replies(QObject):
    completed = Signal(object, object, str)

    def __init__(self, owner, layout, label, row, button):
        super().__init__(owner)
        self.owner = owner
        self.window = owner.window
        self.stop = None
        self.previewing = False
        self.session = None
        self.chosen = "he"
        self.completed.connect(self.done, Qt.ConnectionType.QueuedConnection)
        self.mode = Combo()
        self.mode.setAccessibleName("Speak out loud")
        self.voice = Combo()
        self.voice.setAccessibleName("Assistant voice")
        for control, items in ((self.mode, VOICE_MODES), (self.voice, VOICES)):
            for key, title in items.items():
                control.addItem(title, key)
            control.currentIndexChanged.connect(self.save)
        self.test = button("Listen", self.preview, "quiet", "Hear this voice. The microphone stays off.")
        self.test.setAccessibleName("Preview assistant voice")
        self.note = label("", "small", True)
        layout.addWidget(label("Spoken replies", "section"))
        layout.addLayout(row((self.mode, 1), (self.voice, 1), self.test))
        layout.addWidget(self.note)
        self.load()

    def load(self):
        for control, key in ((self.mode, self.window.cfg.replies), (self.voice, self.window.cfg.speaker)):
            old = control.blockSignals(True)
            control.setCurrentIndex(control.findData(key))
            control.blockSignals(old)
        self.describe()

    def describe(self):
        text = "During replies, hands-free listens only for Stop or Cancel. Drafts stay private."
        if self.mode.currentData() == "off":
            text = "Spoken replies are off. Questions and actions still appear on screen."
        elif self.voice.currentData() == "custom":
            text = "Use your local voice pack in %LOCALAPPDATA%\\Freefall On-Prem\\Voices\\Custom. Missing phrases use the bundled voice."
        self.note.setText(text)

    def save(self, *_):
        w = self.window
        w.cfg = replace(w.cfg, replies=self.mode.currentData(), speaker=self.voice.currentData())
        self.describe()
        if w.can_save_preferences:
            try:
                settings.save(w.cfg)
            except UserError as exc:
                self.note.setText(f"{exc} This change lasts only for this session.")

    def sync(self, idle):
        self.mode.setEnabled(idle)
        self.voice.setEnabled(idle)
        self.test.setEnabled(idle or self.previewing)
        self.test.setText("Stop" if self.previewing else "Play sample")

    def preview(self):
        if self.previewing:
            self.cancel()
            return
        w = self.window
        if self.stop or w.job is not None:
            return
        self.previewing = True
        w.job = "preview_voice"
        w.source_index = w.desktop_index
        self.describe()
        w.footer.setText("Playing a sample   ·   Microphone off")
        self.launch(
            None, ("preview",), language(self.voice.currentData(), "", self.owner.language.currentData())
        )
        w.sync()

    def say(self, keys, *, text="", action=False):
        d = self.owner
        s = d.active
        if (
            not s
            or not getattr(s, "speaking_enabled", False)
            or s.stop.is_set()
            or self.stop
            or not d.ready
            or d.typed_only
            or self.mode.currentData() == "off"
            or (action and self.mode.currentData() != "actions")
        ):
            return
        self.chosen = language(self.voice.currentData(), text, d.language_code or self.chosen)
        # Drop queued and future microphone frames, including any pending confirmation.
        s.listen_after = float("inf")
        d.invalidate_audio()
        self.launch(s, keys, self.chosen)
        d.indicator()
        if d.pending and d.bar:
            d.bar.approve.setEnabled(False)

    def launch(self, session, keys, lang):
        self.session = session
        token = self.stop = threading.Event()
        custom = self.voice.currentData() == "custom"

        def run():
            issue = ""
            try:
                play(keys, lang, custom, token)
            except Exception as exc:
                issue = (
                    str(exc)
                    if isinstance(exc, UserError)
                    else "Cannot play speech. Check Windows sound output."
                )
            try:
                self.completed.emit(session, token, issue)
            except RuntimeError:
                pass

        try:
            threading.Thread(target=run, name="nova-reply", daemon=True).start()
        except RuntimeError:
            self.completed.emit(session, token, "Cannot start speech playback.")

    def cancel(self):
        if self.stop:
            self.stop.set()

    def done(self, session, token, issue):
        if token is not self.stop:
            return
        self.stop = self.session = None
        d = self.owner
        w = self.window
        if self.previewing:
            self.previewing = False
            w.job = None
            if issue:
                self.note.setText(issue)
            w.footer.setText(
                issue or "Voice preview stopped" if token.is_set() else issue or "Voice preview finished"
            )
            w.sync()
            if w.pending_close:
                w.close()
            return
        if d.active is not session:
            return
        if issue:
            self.note.setText(issue)
            session.speaking_enabled = False
            session.speech_failed = True
            if issue == OUTPUT_UNSAFE:
                d.stop(issue=issue)
                return
        if session.stop.is_set():
            d.finish_if_ready()
            return
        session.listen_after = time.perf_counter() + ECHO_GUARD
        if d.pending and not token.is_set():
            # Do not charge the user for playback or echo suppression.
            d.pending.expires = session.listen_after + d.pending.remaining
        d.invalidate_audio()
        d.indicator()
