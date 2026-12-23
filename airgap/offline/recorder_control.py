"""An isolated, stop/pause-only recognizer on the existing room microphone buffer."""

import queue
import threading
import time
from collections import deque
from dataclasses import dataclass

from freefall.audio.vad import rms_dbfs

from .features import bare_recorder_command, recorder_command, recorder_wake, split_recorder_command
from .voice_commands import WAKE_NAMES


def hear(pcm):
    from .listener import Decoder
    from .stream_asr import RATE, models

    # Independent streaming states. The same read-only ORT sessions can also transcribe minutes.
    for lang in ("he", "en"):
        decoder = Decoder(models(lang), None)
        decoder.add(pcm, RATE, start=True)
        yield decoder.finish(240)[0]


@dataclass(slots=True)
class _Wake:
    """One possible predecessor. Only the decoder worker reads or writes matches."""

    ended: float
    short: bytes | None
    matches: tuple[bool, ...] = ()


class RecorderControl:
    """Never starts or resumes a microphone. STT overload drops controls, never recording buffers."""

    def __init__(self, controls, cancel, publish, decode=hear, clock=time.perf_counter):
        self.controls = controls
        self.word = controls.wake
        if self.word not in WAKE_NAMES:
            raise ValueError("Unknown recorder wake word")
        self.cancel = cancel
        self.publish = publish
        self.decode = decode
        self.clock = clock
        self.work = queue.Queue(maxsize=2)
        self.closed = threading.Event()
        self.noisy = False
        self.reset(-1)
        self.worker = threading.Thread(target=self.run, name="recorder-controls", daemon=True)
        self.worker.start()

    def reset(self, epoch, prefix=None):
        if self.noisy:
            self.noisy = False
            self.publish("spoken_noise", (self.epoch, False))
        self.prefix = prefix
        self.gap = 3
        self.epoch = epoch
        self.lead = deque(maxlen=2)
        self.chunks = []
        self.quiet = self.talk = 0

    def valid(self, epoch):
        return (
            not self.cancel.is_set()
            and not self.closed.is_set()
            and not self.controls.stopped.is_set()
            and self.controls.snapshot() == (epoch, False)
        )

    def feed(self, epoch, block):
        if not self.valid(epoch):
            self.reset(-1)
            return
        if self.epoch != epoch:
            self.reset(epoch)
        # Same 100 ms frames and energy floor as meeting_audio.Boundaries.
        if rms_dbfs(block) > -48:
            if not self.talk:
                self.chunks.extend(self.lead)
                # The audio gap is capped separately at eight blocks. Allow a
                # block of scheduling jitter, but never join across a stalled input.
                if self.prefix and not 0 <= self.clock() - self.prefix.ended <= 0.7:
                    self.prefix = None
            self.talk += 1
            self.quiet = 0
        elif not self.talk:
            self.gap += 1
            if self.gap > 8:
                self.prefix = None
            self.lead.append(block)
            return
        else:
            self.quiet += 1
        if len(self.chunks) < 54:
            self.chunks.append(block)
        if self.quiet < 3:
            # A continuous open gate cannot recognize a safe command boundary.
            # Warn once per stretch without splitting a conversation into commands.
            if self.talk == 120 and not self.quiet:
                self.noisy = True
                self.publish("spoken_noise", (epoch, True))
            return

        prefix = None
        if self.talk >= 2 and len(self.chunks) < 54:
            then = self.clock()
            pcm = b"".join(self.chunks)
            # Nova can be shorter than the minimum command. Decode short audio
            # only if the immediately following utterance is an exact bare command.
            if len(self.chunks) <= 17:
                prefix = _Wake(then, pcm if self.talk < 4 else None)
            if self.talk >= 4:
                self.enqueue((epoch, then, pcm, prefix, self.prefix))
        self.reset(epoch, prefix)

    def enqueue(self, item):
        # Single capture producer. Retire the oldest queued utterance on overload.
        try:
            self.work.put_nowait(item)
        except queue.Full:
            try:
                self.work.get_nowait()
            except queue.Empty:
                pass
            self.work.put_nowait(item)

    def fresh(self, epoch, then):
        return self.valid(epoch) and 0 <= self.clock() - then < 2

    def recognize(self, epoch, then, pcm, candidate, prior):
        if not self.fresh(epoch, then):
            return
        lines = tuple(self.decode(pcm))
        result = recorder_command(lines, self.word)
        if not self.fresh(epoch, then):
            return
        if not result and prior and bare_recorder_command(lines):
            # A dropped queue item never populated matches, so cannot authorize
            # an unrelated tail. Short wakes are checked lazily on this thread.
            matches = prior.matches
            if prior.short is not None:
                matches = recorder_wake(self.decode(prior.short), self.word)
            result = split_recorder_command(matches, lines)
        if self.fresh(epoch, then):
            if result:
                self.publish(result, (epoch, then))
            elif candidate:
                candidate.matches = recorder_wake(lines, self.word)

    def run(self):
        while not self.closed.is_set():
            try:
                item = self.work.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                return
            try:
                self.recognize(*item)
            except Exception:
                if self.valid(item[0]):
                    self.publish("spoken_unavailable", None)
                    return
            finally:
                del item

    def close(self):
        self.closed.set()
        self.reset(-1)
        try:
            self.work.put_nowait(None)
        except queue.Full:
            pass
        self.worker.join(timeout=0.4)
