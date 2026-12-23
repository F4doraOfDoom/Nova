"""One explicitly started microphone, local WAV, live timestamped transcript. Never sends any data."""

from __future__ import annotations

import hashlib
import os
import queue
import struct
import threading
import unicodedata
import wave
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from freefall.audio.sources import resample
from freefall.audio.vad import rms_dbfs

from . import ROOT, UserError
from .microphones import input_stream, level, meeting_session, resolve
from .settings import local_drive

RATE = 16000
BLOCK = RATE // 10
BYTES = BLOCK * 2
# One byte per ~100 ms of audio. Keep room for the RIFF trailer even
# at unusual device rates where resampling rounds down by two frames.
MIN_BLOCK = BLOCK - 2
LIMIT = (2**32 - 128) // (2 * MIN_BLOCK + 1) * (2 * MIN_BLOCK)
RESUMED, LOST = 1, 2
LOW_LEVEL = "[Unclear audio · Low level · בדקו את ההקלטה]"


def timestamp(seconds):
    n = int(seconds)
    return f"{n // 3600:02}:{n // 60 % 60:02}:{n % 60:02}"


def local_file(value, extensions, *, new=True):
    """Select a local regular file outside the application. No drive-relative or UNC paths."""
    try:
        path = local_drive(Path(value))
        if os.name == "nt" and (":" in str(path)[2:] or os.path.isreserved(path)):
            raise UserError("Choose a regular file on this PC.")
        if path.suffix.lower() not in extensions:
            raise UserError("Use a file ending in " + " or ".join(extensions) + ".")
        parent = local_drive(path.parent.resolve(strict=True))
        if new and parent.is_relative_to(ROOT.resolve()):
            raise UserError("Save outside the Nova program folder.")
        p = parent / path.name
        if new and (p.exists() or p.is_symlink()):
            raise UserError("That name is taken. Choose a new file name to keep the existing copy.")
        if not new and (p.is_symlink() or not p.is_file() or local_drive(p.resolve(strict=True)) != p):
            raise UserError("Select a regular WAV file on this PC.")
        return p
    except (ValueError, OSError) as exc:
        raise UserError("Choose an existing local folder on this PC.") from exc


class Controls:
    """Discard any input buffer crossing a pause or stop. A resume gets a fresh device stream."""

    def __init__(self):
        self.lock = threading.Lock()
        self.epoch = 0
        self.wake = None
        self.microphone = None
        self.paused = False
        self.stopped = threading.Event()

    def change(self):
        with self.lock:
            if not self.stopped.is_set():
                self.epoch += 1
                self.paused = not self.paused
            return self.paused

    def stop(self):
        self.stopped.set()

    def snapshot(self):
        with self.lock:
            return self.epoch, self.paused


@dataclass(frozen=True)
class Result:
    seconds: float
    segments: int
    gaps: int
    path: Path
    dropouts: int = 0
    interrupted: bool = False
    unverified: bool = False


def _finish_wav(raw, frames, flags, interrupted, checksum):
    """Standard PCM followed by an ignorable RIFF chunk. No transcript or device name.

    nv01 stores the resampled block length, interruption flag and one byte per
    block. Bit 0 marks resume and bit 1 marks a dropout before this block.
    The digest binds this information to the PCM for accidental edit detection.
    """
    header = struct.pack("<HH", frames, int(interrupted))
    checksum.update(header)
    checksum.update(flags)
    size = len(header) + len(flags) + checksum.digest_size
    raw.seek(0, os.SEEK_END)
    raw.write(struct.pack("<4sI", b"nv01", size))
    raw.write(header)
    raw.write(flags)
    raw.write(checksum.digest())
    if size % 2:
        raw.write(b"\0")
    total = raw.tell()
    raw.seek(4)
    raw.write(struct.pack("<I", total - 8))


def _recording_info(raw, wav):
    """Only interpret this writer's exact PCM layout. Other imports remain unverified."""
    start = raw.tell()
    if start != 44 or wav.getframerate() != RATE:
        return None
    try:
        raw.seek(0)
        header = raw.read(44)
        samples = wav.getnframes()
        end = start + 2 * samples
        raw.seek(end)
        extra = raw.read(12)
        if not samples or len(extra) != 12 or extra[:4] != b"nv01":
            return None
        size, frames, interrupted = struct.unpack("<IHH", extra[4:])
        if not MIN_BLOCK <= frames <= BLOCK or samples % frames or interrupted > 1:
            return None
        count = samples // frames
        total = end + 8 + size + size % 2
        if (
            size != count + 36
            or raw.seek(0, os.SEEK_END) != total
            or struct.unpack_from("<I", header, 4)[0] != total - 8
            or header[36:40] != b"data"
            or struct.unpack_from("<I", header, 40)[0] != 2 * samples
        ):
            return None
        raw.seek(end + 12)
        flags = raw.read(count)
        if len(flags) != count or flags[0] & RESUMED or any(f > 3 for f in flags):
            return None
        return frames, flags, bool(interrupted), extra[8:], raw.read(32)
    finally:
        raw.seek(start)


class Boundaries:
    """Cut at a pause, a speaker gap or a duration limit. All offsets refer to the saved audio."""

    def __init__(self, send):
        self.send = send
        self.cursor = 0
        self.start = 0
        self.last = 0
        self.speaking = False
        self.gate = 0
        self.low = deque(maxlen=5)
        self.low_warned = False
        self.silence = 0

    def split(self, *, pause=False):
        if self.speaking:
            end = min(self.cursor, self.last + 2 * BYTES)
            if end - self.start >= 2 * BYTES:
                self.send((self.start, end - self.start))
            self.gate = end
        self.speaking = False
        if pause:
            self.gate = self.cursor
            self.low.clear()
            self.low_warned = False
            self.silence = 0

    def check_level(self, db, size):
        # Keep the speech gate unchanged. A distant voice and background noise
        # can both occupy this band. Queue a zero-length review marker in audio
        # order, never a request for the decoder to guess what was said.
        self.silence = self.silence + size if db < -60 else 0
        if self.silence >= 20 * BYTES:
            self.low_warned = False
        if self.speaking or db > -48 or self.low_warned:
            self.low.clear()
            return
        # Five of eight 100 ms blocks. Coalesce until two seconds of silence
        # or a recording boundary so a running fan cannot fill the transcript.
        if db >= -60:
            self.low.append(self.cursor)
            if len(self.low) == self.low.maxlen and self.cursor - self.low[0] <= 7 * BYTES:
                self.send((self.low[0], 0))
                self.low_warned = True

    def add(self, pcm):
        db = rms_dbfs(pcm)
        self.check_level(db, len(pcm))
        if db > -48:
            if not self.speaking:
                self.start = max(self.gate, self.cursor - 2 * BYTES)
                self.speaking = True
            self.last = self.cursor + len(pcm)
        self.cursor += len(pcm)
        if self.speaking and (self.cursor - self.last >= 5 * BYTES or self.cursor - self.start >= 150 * BYTES):
            self.split()


REVIEW_ENGLISH = "[Check English · בדקו אנגלית]"
REVIEW_INSTRUCTION = (
    "Listen to each marked line. Compare the two readings if shown. "
    f"Keep only the correct text and remove {REVIEW_ENGLISH} before summarizing."
)


def _english_turn(text, decode_en, terms=()):
    """Cross-check even a one-word English decision. Keep mixed speech for human review."""
    from .vocabulary import render

    # Apply the site glossary before attaching the marker. Otherwise a custom
    # Hebrew term could rewrite the marker and bypass the summary review.
    text = " ".join(text.split())
    rendered = render(text, terms)
    if not any(unicodedata.name(c, "").startswith("LATIN ") for c in rendered):
        return rendered
    marked = f"{rendered}   {REVIEW_ENGLISH}"
    # An English-only recognizer cannot arbitrate a mixed turn, including
    # terms rendered in English from the original Hebrew spelling.
    if decode_en is None or any(c.isalpha() and not unicodedata.name(c, "").startswith("LATIN ") for c in text):
        return marked
    try:
        alternate = " ".join(decode_en().split())
    except Exception:
        # A failed second model must not discard the first reading or
        # silently turn it into a successful cross-check.
        return marked
    if not alternate:
        return marked
    # The English decoder lowercases words. Never erase a question mark.
    if alternate.removesuffix(".").casefold() == rendered.removesuffix(".").casefold():
        return rendered
    return f"{marked}   {alternate}"


def speech(pcm, mode, terms):
    if mode == "whisper":
        from .voice import transcribe

        return _english_turn(transcribe(pcm, RATE, "he"), None, terms)

    from .listener import Decoder
    from .stream_asr import models

    def decode(language):
        decoder = Decoder(models(language), None)
        decoder.add(bytes(BYTES * 2) + pcm, RATE, start=True)
        return decoder.finish(240)[0]

    text = decode(mode)
    if mode == "he":
        return _english_turn(text, lambda: decode("en"), terms)
    return " ".join(text.split())


def _decode_segment(read, at, length, mode, terms, decode):
    """Both live capture and import count review markers as gaps."""
    if length == 0:
        return LOW_LEVEL, 1
    try:
        pcm = read(at, length)
        if len(pcm) != length:
            raise ValueError
        text = " ".join(decode(pcm, mode, terms).split())
        if not text:
            raise ValueError
        return text, 0
    except Exception:
        return "[Unclear audio · בדקו את ההקלטה]", 1


def transcribe_segments(read, mode, terms, publish, cancel, decode):
    """One recognizer worker. The queue holds offsets only, never minutes of audio."""
    work = queue.Queue()
    totals = [0, 0]

    def worker():
        while not cancel.is_set():
            item = work.get()
            if item is None or cancel.is_set():
                return
            at, length = item
            stamp = timestamp(at / (2 * RATE))
            text, gap = _decode_segment(read, at, length, mode, terms, decode)
            totals[1] += gap
            if cancel.is_set():
                return
            totals[0] += 1
            publish("line", f"[{stamp}] {text}")

    thread = threading.Thread(target=worker, name="meeting-asr", daemon=True)
    thread.start()
    return work, thread, totals


class _RecordingFile:
    """Make short writes visible to wave, which otherwise counts the whole buffer."""

    def __init__(self, raw):
        self.raw = raw
        self.committed = 0

    def __getattr__(self, name):
        return getattr(self.raw, name)

    def write(self, data):
        size = self.raw.write(data)
        if size != len(data):
            raise OSError("Incomplete recording write")
        return size

    def recover(self):
        # Only the handle we created. Keep complete PCM blocks and drop any
        # torn block or trailer. A trailerless import is always unverified.
        end = 44 + self.committed
        if self.seek(0, os.SEEK_END) < end:
            raise OSError("Recording was shortened")
        self.truncate(end)
        self.seek(4)
        self.write(struct.pack("<I", end - 8))
        self.seek(40)
        self.write(struct.pack("<I", self.committed))
        self.seek(end)
        self.flush()


@contextmanager
def _new_recording(path):
    try:
        # A failed buffered flush could replay a torn block on close. The
        # writer checkpoints the WAV header after every accepted block.
        raw = path.open("x+b", buffering=0)
    except OSError as exc:
        raise UserError("Cannot create this WAV. Choose a new name in a writable local folder.") from exc
    # Only remove an empty, failed creation. Never unlink a pre-existing file,
    # a replaced path or a partial recording, even on a driver failure.
    with raw:
        created = os.fstat(raw.fileno())
        try:
            yield _RecordingFile(raw)
        finally:
            raw.close()
            try:
                current = path.lstat()
                if current.st_size <= 44 and os.path.samestat(created, current):
                    path.unlink()
            except OSError:
                pass


@meeting_session
def capture(path, controls, cancel, publish, mode="he", terms=(), *, device=None, decode=speech):
    """Write only accepted buffers. Audio persists locally even after a later recognition error."""
    if mode not in ("en", "he", "whisper"):
        raise UserError("Select a meeting language.")
    path = local_file(path, (".wav",))
    if cancel.is_set() or controls.stopped.is_set():
        raise UserError("Recording stopped before it began.")
    device, mic = resolve(getattr(controls, "microphone", None), device)
    rate = mic.rate
    dropouts = 0
    with _new_recording(path) as raw:
        io_lock = threading.Lock()

        def read(at, n):
            with io_lock:
                pos = raw.tell()
                try:
                    raw.seek(offset + at)
                    return raw.read(n)
                finally:
                    raw.seek(pos)

        failure = None
        checksum = hashlib.sha256()
        flags = bytearray()
        frames = (rate // 10) * RATE // rate
        try:
            with wave.open(raw, "wb") as wav:
                wav.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
                wav.writeframes(b"")
                offset = raw.tell()
                work, thread, totals = transcribe_segments(read, mode, terms, publish, cancel, decode)
                cuts = Boundaries(work.put)
                detector = None
                try:
                    if getattr(controls, "wake", None):
                        from .recorder_control import RecorderControl

                        detector = RecorderControl(controls, cancel, publish)
                    while not controls.stopped.is_set() and not cancel.is_set():
                        epoch, paused = controls.snapshot()
                        if paused:
                            controls.stopped.wait(0.05)
                            continue

                        def interrupted(epoch=epoch):
                            return (
                                controls.stopped.is_set()
                                or cancel.is_set()
                                or controls.snapshot() != (epoch, False)
                            )

                        with input_stream(mic, device, interrupted) as receive:
                            recent_losses = deque(maxlen=10)
                            boundary = RESUMED if flags else 0
                            if receive is not None:
                                publish("active", None)
                            while receive is not None and not interrupted():
                                block = receive()
                                if block is None or interrupted():
                                    break
                                data, overflow = block
                                chunk = resample(data, rate, RATE)
                                if cuts.cursor + len(chunk) > LIMIT:
                                    raise UserError("WAV length limit reached. Start a new file to continue.")
                                if interrupted():
                                    break
                                recent_losses.append(bool(overflow))
                                if overflow:
                                    cuts.split(pause=True)
                                    if detector:
                                        detector.reset(-1)
                                    dropouts += 1
                                    publish("dropout", dropouts)
                                with io_lock:
                                    wav.writeframes(chunk)
                                    raw.flush()
                                    raw.committed += len(chunk)
                                checksum.update(chunk)
                                flags.append(boundary | (LOST if overflow else 0))
                                boundary = 0
                                cuts.add(chunk)
                                if detector:
                                    detector.feed(epoch, chunk)
                                publish("tick", (cuts.cursor / (RATE * 2), level(data)))
                                if sum(recent_losses) >= 3:
                                    raise UserError(
                                        "Microphone repeatedly dropped audio. Check the partial WAV and close busy apps."
                                    )
                        cuts.split(pause=True)
                        if controls.snapshot()[1]:
                            publish("paused", None)
                except UserError as exc:
                    failure = exc
                except OSError:
                    failure = UserError(
                        "Recording interrupted. Check the microphone and available disk space. Inspect the partial WAV."
                    )
                except Exception:
                    failure = UserError(
                        "Recording interrupted. Check microphone access and inspect the saved portion."
                    )
                finally:
                    # After draining begins, Stop only cancels transcription.
                    capture_interrupted = failure is not None or cancel.is_set()
                    controls.stop()
                    if detector:
                        detector.close()
                    cuts.split(pause=True)
                    work.put(None)
                    publish("draining", str(failure) if failure else None)
                    thread.join()
                    raw.flush()
            if failure:
                raw.recover()
            if flags:
                _finish_wav(raw, frames, flags, capture_interrupted, checksum)
                raw.flush()
                os.fsync(raw.fileno())
        except (OSError, wave.Error) as exc:
            try:
                raw.recover()
            except OSError:
                # The device may still be full or unavailable. Keep the file.
                pass
            raise UserError(
                "The WAV could not be finalized. Check the disk and keep any partial file."
            ) from exc
    if failure:
        raise failure
    if not cuts.cursor:
        raise UserError("No audio captured. Choose a new name to try again.")
    return Result(cuts.cursor / (2 * RATE), *totals, path, dropouts, capture_interrupted)


def from_wav(path, cancel, publish, mode="he", terms=(), *, decode=speech):
    path = local_file(path, (".wav",), new=False)
    if mode not in ("en", "he", "whisper"):
        raise UserError("Select a meeting language.")
    try:
        with path.open("rb") as raw, wave.open(raw, "rb") as wav:
            rate = wav.getframerate()
            if (
                wav.getnchannels() != 1
                or wav.getsampwidth() != 2
                or not 8000 <= rate <= 96000
                or wav.getcomptype() != "NONE"
            ):
                raise UserError("Open a mono, 16-bit PCM WAV, 8–96 kHz. Nova recordings use this format.")
            info = _recording_info(raw, wav)
            frames = info[0] if info else rate // 10
            checksum = hashlib.sha256()
            blocks = bytearray()
            skipped = 0
            count = 0
            offset = 0

            def read(at, n):
                return bytes(blocks[at - offset : at - offset + n])

            def emit(item):
                nonlocal count, skipped
                at, n = item
                if cancel.is_set():
                    return
                text, gap = _decode_segment(read, at, n, mode, terms, decode)
                skipped += gap
                if cancel.is_set():
                    return
                count += 1
                publish("line", f"[{timestamp(at / (2 * RATE))}] {text}")

            cuts = Boundaries(emit)
            while not cancel.is_set():
                index = wav.tell() // frames
                buf = wav.readframes(frames)
                if not buf:
                    if wav.tell() != wav.getnframes():
                        raise UserError("The WAV ended early. Recover the original recording.")
                    break
                if len(buf) % 2:
                    raise UserError("A WAV sample is incomplete. Recover the original recording.")
                if info:
                    checksum.update(buf)
                    if info[1][index]:
                        cuts.split(pause=True)
                pcm = resample(buf, rate, RATE)
                blocks.extend(pcm)
                cuts.add(pcm)
                keep = cuts.start if cuts.speaking else max(0, cuts.cursor - 2 * BYTES)
                if keep > offset:
                    del blocks[: keep - offset]
                    offset = keep
                if cuts.cursor % (10 * BYTES) == 0:
                    publish("tick", (cuts.cursor / (2 * RATE), None))
            cuts.split()
            if info and not cancel.is_set():
                _, flags, interrupted, header, digest = info
                checksum.update(header)
                checksum.update(flags)
                if checksum.digest() == digest:
                    losses = sum(bool(f & LOST) for f in flags)
                    return Result(cuts.cursor / (2 * RATE), count, skipped, path, losses, interrupted)
            return Result(cuts.cursor / (2 * RATE), count, skipped, path, unverified=True)
    except (OSError, wave.Error, EOFError, ValueError, RuntimeError, OverflowError) as exc:
        raise UserError("Could not read this WAV. Use a local mono PCM recording.") from exc
