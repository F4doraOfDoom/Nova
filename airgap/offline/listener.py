"""Streaming microphone and replay. Raw audio never leaves memory or enters the task history."""

from __future__ import annotations

import copy
import math
import queue
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass

from freefall.audio.sources import read_wav, resample
from freefall.audio.vad import EnergyVAD, rms_dbfs

from . import RUNTIME, UserError, microphones
from .stream_asr import RATE, models
from .timings import Timeline, ms
from .voice import _MIC_ERROR
from .voice_commands import WAKE_NAMES, WAKES, Command, incomplete, parse, withdrawal

BLOCK_MS = 20
END_MS = 120
LOOKAHEAD_MS = 20
FAST_END_MS = 60
# Keep a safety margin for a correction beginning just after 60 ms. The
# decision needs audio evidence through this point, not a late CPU clock.
QUIET_MS = 72
# Short commands can be prefixes ("right click", "show grid on screen two").
# Only interruptions and explicitly accelerated scrolls bypass the full endpoint.
HANDS_END_MS = 380
# “Confirm … wait” is a withdrawal. Only spoken approvals require this
# additional stretch of uninterrupted, measured quiet after recognition.
CONFIRM_GUARD_MS = 380
INTERRUPTS = frozenset({"stop", "cancel"})
FAST_KINDS = INTERRUPTS | {"scroll"}
PAD_MS = 100
MAX_SECS = 10
DEFAULT_FLOOR = -45
QUIET_FLOOR = -54


@dataclass(frozen=True)
class Frame:
    pcm: bytes
    end: float
    arrived: float
    pressed: bool = True
    generation: int = 0
    estimated: bool = False
    interrupt_only: bool = False
    partial: bool = False


@dataclass
class Heard:
    command: Command | None
    origin: object
    meter: Timeline
    awake: bool
    generation: int
    text: str = ""
    began: float | None = None
    implicit: bool = False
    rejected: bool = False


class Decoder:
    def __init__(self, streaming, pool):
        self.streams = [model.stream() for model in streaming]
        self.pool = pool
        self.gain = 1.0

    def each(self, fn):
        # Avoid worker switches on chunks too short for any encoder work.
        if len(self.streams) == 1:
            return [fn(self.streams[0])]
        waiting = self.pool.submit(fn, self.streams[1])
        return [fn(self.streams[0]), waiting.result()]

    def add(self, pcm, rate, *, start=False):
        import numpy as np

        x = np.frombuffer(resample(pcm, rate, RATE), "<i2").astype(np.float32) / 32768
        # Quiet speech in a quiet room. A fixed gain avoids pumping
        # between syllables. Reduce it permanently if the speaker gets louder.
        if self.gain > 1 and len(x):
            peak = float(np.max(np.abs(x)))
            if peak * self.gain > 0.9:
                self.gain = max(1.0, 0.9 / peak)
            x *= self.gain
        # The English model needs leading context, also on an immediate F8 press.
        if start and len(x) < 5440:
            x = np.pad(x, (5440 - len(x), 0))
        if start:
            # The Hebrew encoder consumes 1.28 s per step. Align its first
            # window inside the wake phrase so a short command rarely owes
            # two full encoder passes after the last word. Only silence is
            # inserted. The microphone clock still covers the entire utterance.
            for stream in self.streams:
                prefix = max(0, RATE * 880 // 1000 - len(x)) if stream.model.lang == "he" else 0
                stream.advance(np.pad(x, (prefix, 0)) if prefix else x)
            return
        if sum(len(s.pcm) + len(x) >= s.model.length for s in self.streams) > 1:
            self.each(lambda s: s.advance(x))
        else:
            for stream in self.streams:
                stream.advance(x)

    def fork(self):
        # ORT returns fresh state arrays. Only the token list mutates in place.
        alternate = copy.copy(self)
        alternate.streams = [copy.copy(s) for s in self.streams]
        for stream in alternate.streams:
            stream.ids = stream.ids.copy()
        return alternate

    def finish(self, pad_ms):
        def done(stream):
            text = stream.finish(pad_ms)
            return text.lower() if stream.model.lang == "en" else text

        return self.each(done)


def _heard_command(text, hands, word):
    command = parse(text, hands, word)
    if command is None and hands and (wake := WAKES[word].match(text)):
        # The streaming English recognizer often renders the imperative
        # “scroll” as “scrolled”. Never apply this to unprefixed or typed text.
        tail = text[wake.end() :].strip(" .,!").casefold()
        if tail in ("scrolled up", "scrolled down"):
            return Command("scroll", tail.split()[1])
    return command


def choose(texts, hands, word="nova"):
    options = [(_heard_command(text, hands, word), text) for text in texts]
    awake = not hands or any(WAKES[word].match(t) for t in texts)
    meaningful = [(cmd, text) for cmd, text in options if cmd]
    for kind in ("stop", "cancel"):
        for command, text in meaningful:
            if command.kind == kind:
                return command, True, text
    if awake and len(texts) > 1:
        from .mixed import declines

        if declines(
            texts,
            hands,
            word,
            competing=bool(meaningful),
            approval=next((c.value for c, _ in meaningful if c.kind == "confirm"), ""),
        ):
            return None, awake, ""
    if not meaningful and awake:
        from .features import recorder_homophone

        for text in texts:
            if recorder_homophone(text, word):
                return Command("record"), True, text
    if len({cmd for cmd, _ in meaningful}) == 1:
        return meaningful[0][0], awake, meaningful[0][1]
    # Disagreement or noise is never resolved by guessing.
    return None, awake, ""


def audible_bin(pcm, rate, floor):
    for i in range(BLOCK_MS):
        lo, hi = rate * i // 1000, rate * (i + 1) // 1000
        if rms_dbfs(pcm[2 * lo : 2 * hi]) > floor:
            return True
    return False


def lost_room_tone(levels, pcm, floor):
    """An established quiet signal suddenly turning to digital zeros can mask a withdrawal."""
    # A digitally silent source and speech fading to silence are both valid.
    # Require four steady nonzero background frames (80 ms) before flagging
    # a whole zero frame. No PCM test can distinguish all losses from silence.
    if len(levels) < 4 or not pcm or any(pcm):
        return False
    lo, hi = min(levels), max(levels)
    return -95 < lo and hi <= floor and hi - lo <= 6


def _predict_local(future, model, word, benchmark):
    """Run only on this recognition pass. No approved action, network or desktop access."""
    from .matching import predict, scroll_query

    command, awake, text = choose(future.result(), True, word)
    if not awake or not command:
        return None
    if benchmark:
        query = scroll_query(command, any("א" <= c <= "ת" for c in text))
    else:
        query = command.value if command.kind == "suggest" else None
    return predict(model, command, query) if query else None


class Segmenter:
    """Consume 20 ms blocks. Keep capture timestamps separate from recognition work."""

    def __init__(
        self,
        streaming,
        rate,
        pool,
        post,
        *,
        mode="hands",
        stamp=lambda: None,
        warm=None,
        hangover=END_MS,
        word="nova",
        lookahead=None,
        drafts=False,
        terms=(),
        sample_wake=False,
        local_model=None,
        suggest=False,
        fast_scroll=True,
        quiet_mic=False,
    ):
        self.hands = mode == "hands" or (mode == "sample" and sample_wake)
        self.word = word
        self.quiet_mic = quiet_mic and mode == "hands"
        self.streaming, self.rate, self.pool = streaming, rate, pool
        self.post, self.mode, self.stamp = post or (lambda _: None), mode, stamp
        self.hangover = max(hangover, HANDS_END_MS) if self.hands else hangover
        self.fast_kinds = FAST_KINDS if fast_scroll else INTERRUPTS
        self.warm = warm
        self.lookahead = lookahead
        self.drafts = drafts
        self.terms = terms
        self.local_model, self.suggest = local_model, suggest
        self.prediction = None
        self.future = None
        self.ambient = deque(maxlen=16)
        self.reset()

    def reset(self):
        self.confirmation = None
        self.capture_edge = None
        self.capture_break = None
        noise = self.vad.noise_db if hasattr(self, "vad") else -60.0
        if self.future:
            self.future.cancel()
        self.future = None
        self.discard_prediction()
        self.silence = 0
        self.fast_delay = FAST_END_MS
        self.burst_offset = 0
        self.quiet_run = 0
        self.quiet_until = None
        self.peak = -120
        self.levels = deque(maxlen=4)
        self.decay_ms = None
        self.early_at = None
        self.deferred = []
        self.vad = EnergyVAD(
            noise_db=min(-30.0, max(-70.0, noise)),
            rate=self.rate,
            start_ms=60,
            hangover_ms=12000 if self.mode == "ptt" else self.hangover,
            min_db=DEFAULT_FLOOR,
            margin_db=10,
            noise_escape_ms=0 if self.mode == "ptt" else max(280, self.hangover),
            max_utterance_s=MAX_SECS + 0.4,
        )
        self.decoder = None
        self.last = self.before_noise = self.last_burst = None
        self.origin = None
        self.since = None
        self.pressed_since = None
        self.held = False
        self.prefix = None
        self.prefix_origin = self.prefix_began = None
        self.expires = 0
        self.joined = False
        self.prefix_count = 0
        self.previous_texts = ()

    def feed(self, block):
        levels = self.levels
        if self.mode in ("hands", "ptt") and lost_room_tone(levels, block.pcm, self.vad.min_db):
            self.capture_break = block.end
        if self.mode == "hands":
            last = self.capture_edge
            # The permission utterance may start with an incomplete wake
            # phrase. A missing block anywhere after its onset is a veto.
            if (
                block.interrupt_only
                or len(block.pcm) != 2 * (self.rate * BLOCK_MS // 1000)
                or not math.isfinite(block.end)
                or (
                    last is not None
                    and (block.generation != last[1] or not 0 < block.end - last[0] < 1.75 * BLOCK_MS / 1000)
                )
            ):
                self.capture_break = block.end if math.isfinite(block.end) else float("inf")
            self.capture_edge = (block.end, block.generation)
        if self.confirmation is not None:
            heard, floor, quiet_start, remaining, min_floor = self.confirmation
            self.confirmation = None
            level = rms_dbfs(block.pcm)
            # Do not let a capture gap, an interrupted session or a clock jump
            # stand in for actual quiet microphone samples.
            if (
                block.generation != heard.generation
                or self.capture_break is not None
                or level > floor
                or (
                    remaining == BLOCK_MS
                    and block.end - quiet_start < (self.hangover + CONFIRM_GUARD_MS - 6) / 1000
                )
            ):
                self.capture_break = None
                self.levels.clear()
                heard.command, heard.text, heard.rejected = None, "", True
                heard.meter.post = self.post
                return heard
            remaining -= BLOCK_MS
            if remaining > 0:
                # Once the fan falls quiet, do not let its previously high
                # level mask a softer correction. Never raise the threshold.
                floor = min(floor, max(min_floor, level + 6))
                self.levels.append(level)
                self.confirmation = heard, floor, quiet_start, remaining, min_floor
                return None
            self.levels.clear()
            heard.meter.enter("route", block.arrived)
            heard.meter.post = self.post
            return heard

        # _advance resets the gate after a complete phrase. Retain the
        # threshold for this utterance, including its quiet-room setting.
        previous_gate, last_voiced = self.vad, self.last
        edge, gap = self.capture_edge, self.capture_break
        result = self._advance(block)
        if self.prefix is not None:
            self.capture_edge, self.capture_break = edge, gap
        if self.mode in ("hands", "ptt") and result and result.command and result.command.kind == "confirm":
            if last_voiced is None or result.began is None or (gap is not None and gap >= result.began):
                result.command, result.text, result.rejected = None, "", True
                return result
            if self.mode == "ptt":
                return result
            self.capture_edge = edge
            self.capture_break = None
            # _advance reset the segment. Keep the quiet history across the
            # boundary between the recognition endpoint and the reply guard.
            self.levels = levels
            floor = max(previous_gate.min_db, previous_gate.noise_db + 6)
            # A reset discards this speculative result. Publish nothing to the
            # benchmark UI until a full approval or withdrawal is available.
            result.meter.post = lambda _: None
            result.meter.enter("end")
            quiet_start, remaining = last_voiced.end, CONFIRM_GUARD_MS
            min_floor = floor
            if previous_gate._steady_samples * 1000 >= previous_gate.noise_escape_ms * self.rate:
                # A steady-noise endpoint can finish decoding while the VAD
                # still considers every frame voiced. Credit none of those
                # frames as quiet. Require the whole window on the new floor.
                quiet_start = block.end
                min_floor = previous_gate.min_db
                remaining += math.ceil(self.hangover / BLOCK_MS) * BLOCK_MS
            self.confirmation = result, floor, quiet_start, remaining, min_floor
            return None
        return result

    def _advance(self, block):
        self.dequeued = time.perf_counter()
        held = self.mode == "ptt"
        if self.prefix and block.end > self.expires:
            self.prefix = None
            self.prefix_count = 0
            self.previous_texts = ()
        if held and not block.pressed:
            if self.decoder and self.held:
                return self.complete(block)
            if self.held:
                self.reset()
            return None
        self.held = held
        if self.pressed_since is None and held:
            self.pressed_since = block.end - BLOCK_MS / 1000
        first = self.pressed_since if held else self.since
        if first is not None and block.end - first > MAX_SECS:
            self.reset()
            raise UserError("The command exceeded ten seconds. Please repeat a shorter command.")
        level = rms_dbfs(block.pcm)
        # Require 160 ms of quiet just before speech. Expire on the capture
        # clock. Hold the selected floor through the utterance so the onset,
        # fast-interrupt probes and end timestamp agree. Keep the SNR margin.
        if self.quiet_mic and self.decoder is None:
            self.quiet_run = self.quiet_run + BLOCK_MS if level <= -65 else 0
            if self.quiet_run >= 160:
                self.quiet_until = block.end + 0.5
            armed = self.quiet_until is not None and block.end <= self.quiet_until
            self.vad.min_db = QUIET_FLOOR if armed else DEFAULT_FLOOR
        self.ambient.append(level)
        # A steady fan can already be above the absolute gate at startup.
        # Learn it only from a stable, low-level run and keep the floor across turns.
        # Once speech has started, let the steady-noise endpoint finish its
        # measurement. Relearning the floor mid-run would erase the speech clock.
        if (
            len(self.ambient) == self.ambient.maxlen
            and self.hands
            and not (self.before_noise is not None and self.vad._steady_samples)
        ):
            lo, hi = min(self.ambient), max(self.ambient)
            if self.vad.min_db - 1 < hi < -30 and hi - lo < 3.8 and self.vad.noise_db + 8 < hi:
                self.vad.noise_db = hi
                if self.decoder and self.since and block.end - self.since <= 0.36:
                    self.reset()
                    return None
        voiced = level > max(self.vad.min_db, self.vad.noise_db + self.vad.margin_db)
        prior = self.last
        if voiced:
            self.peak = max(self.peak, level)
            self.last = block
            self.last_burst = None
            self.burst_offset = 0
            # Keep an early hypothesis only while the final vowel is
            # continuously fading. Any rise, new syllable or pause invalidates
            # it. Process all samples on the normal decoder if it cannot be used.
            if (
                self.future
                and self.decay_ms is not None
                and self.decay_ms < 60
                and not self.silence
                and self.levels
                and level < self.levels[-1] - 0.1
            ):
                self.decay_ms += BLOCK_MS
            elif self.future:
                self.drop_guess()
            self.silence = 0
            self.fast_delay = FAST_END_MS
        else:
            self.silence += BLOCK_MS
            # Require 60 ms since the last audible millisecond. A single
            # consonant can be diluted below the 20 ms VAD floor.
            if self.decoder and self.lookahead and self.mode != "ptt":
                floor = max(self.vad.min_db, self.vad.noise_db + self.vad.margin_db)
                # Treat a sharp loss of loud speech as a possible dropout.
                if (
                    self.silence == BLOCK_MS
                    and self.levels
                    and self.levels[-1] > floor + 15
                    and level < floor - 14
                ):
                    self.fast_delay += BLOCK_MS
                # A 1 ms burst is diluted about 13 dB over 20 ms.
                elif level > floor - 14 and audible_bin(block.pcm, self.rate, floor):
                    self.last_burst = block
                    self.burst_offset = self.silence
                    self.fast_delay = self.silence + FAST_END_MS
                    self.early_at = None
                elif self.levels and level > floor - 6 and level >= self.levels[-1] - 1:
                    # Flat or rising energy near threshold may be an
                    # unvoiced consonant. Require one more block.
                    self.fast_delay = max(self.fast_delay, self.silence + BLOCK_MS)
                    self.early_at = None
        self.levels.append(level)
        events = self.vad.feed(block.pcm, emit_speech=False)
        # Upstream VAD only knows a fan was noise at the end of its steady
        # run. Keep the original last speech frame, including its ADC delay.
        # Count every intervening block in the end-of-speech latency.
        steady = self.vad._steady_samples
        if voiced and steady == len(block.pcm) // 2:
            self.before_noise = prior
        if (
            events
            and events[-1].kind == "end"
            and self.before_noise is not None
            and self.vad.noise_escape_ms > 0
            and steady * 1000 >= self.vad.noise_escape_ms * self.rate
        ):
            self.last = self.before_noise
        if events and events[0].kind == "start":
            self.joined = self.prefix is not None
            # A joined phrase is one command even if there was a pause.
            # Preserve the original target and start time for confirmation.
            self.origin = self.prefix_origin if self.joined else self.stamp()
            self.since = self.prefix_began if self.joined else (self.since or block.end - 0.06)
            self.decoder = self.prefix or Decoder(self.streaming, self.pool)
            self.prefix = None
            if not self.joined and self.vad.min_db == QUIET_FLOOR and self.peak < -36:
                self.decoder.gain = 8.0
            self.decoder.add(self.vad.utterance(), self.rate, start=not self.joined)
        elif self.decoder:
            if events and events[-1].kind == "end":
                return self.complete(block, tail=True)
            if self.future:
                self.deferred.append(block.pcm)
                # A guess made during a fade can omit the last syllable.
                # Retry once with that syllable, while still waiting for quiet.
                if self.decay_ms is not None and self.silence and self.future.done():
                    predicted, _, _ = choose(self.future.result(), self.hands, self.word)
                    if not predicted or predicted.kind not in self.fast_kinds:
                        self.retry_fade()
                ready = self.silence >= self.fast_delay and self.quiet_enough(block)
                if ready and self.early_at is None:
                    self.early_at = block, self.dequeued
                if ready and not self.future.done():
                    # A decoder can finish between audio callbacks. Use only the
                    # remainder of this frame, never wait over the next one or
                    # hold up already queued audio. Always recheck on new sound.
                    spare = block.arrived + (BLOCK_MS - 2) / 1000 - time.perf_counter()
                    if spare > 0:
                        try:
                            self.future.result(timeout=spare)
                        except TimeoutError:
                            pass
                if ready and self.future.done():
                    texts = self.future.result()
                    candidate, _, _ = choose(texts, self.hands, self.word)
                    # A fading tail can only accelerate a fully parsed, reversible
                    # command. Never anticipate a confirmation or an edit.
                    if candidate and candidate.kind in self.fast_kinds:
                        return self.complete(block, early=True)
                    if self.decay_ms is not None:
                        self.retry_fade()
                    elif not candidate and not self.drafts:
                        self.drop_guess()
                return None
            self.decoder.add(block.pcm, self.rate)
            if self.lookahead and self.mode != "ptt":
                falling = (
                    voiced
                    and self.since is not None
                    and block.end - self.since >= 0.32
                    and len(self.levels) == 4
                    and level <= min(-15, self.peak - 3.5)
                    and all(a > b + 0.1 for a, b in zip(self.levels, list(self.levels)[1:], strict=False))
                    and self.levels[0] - level >= 2
                )
                if falling or self.silence == LOOKAHEAD_MS:
                    self.decay_ms = 0 if falling else None
                    self.begin_guess()
        return None

    def quiet_enough(self, block):
        """Check sample count and clock, including partial callbacks and short bursts."""
        audible = self.last_burst or self.last
        if audible is None:
            return False
        after = len(audible.pcm) / (2 * self.rate) - replay_reference(
            audible.pcm, self.rate, floor=self.vad.min_db
        )
        partial = len(block.pcm) / (2 * self.rate) if block.partial else 0
        count = (self.silence - self.burst_offset) / 1000 + partial
        return min(count, block.end - audible.end) + after >= QUIET_MS / 1000 - 1e-8

    def probe(self, block):
        """Observe a partial callback without feeding it to VAD or ASR."""
        if not (
            self.hands
            and self.last
            and self.future
            and self.future.done()
            and len(self.levels) >= 3
            and self.fast_delay <= self.silence + BLOCK_MS <= self.fast_delay + BLOCK_MS
            and not block.estimated
            and not block.interrupt_only
        ):
            return None
        dequeued = time.perf_counter()
        audible = self.last_burst or self.last
        # Keep the ordinary endpoint for missing audio or unknown timing.
        if audible.estimated:
            return None
        if not self.quiet_enough(block):
            return None
        # Only accelerate a fading release. A clean cut to the noise floor
        # can be a lost block or a gate closing between words. Preserve the
        # ordinary endpoint unless residual energy was 6 dB over the noise
        # floor and the edge has since lost at least half that power.
        residual = self.levels[-2 if self.silence < self.fast_delay else -3]
        if residual <= max(self.vad.noise_db + 6, self.vad.min_db - 20):
            return None
        if rms_dbfs(block.pcm) > min(self.vad.min_db - 6, residual - 3) or audible_bin(
            block.pcm, self.rate, self.vad.min_db
        ):
            return None
        candidate, _, _ = choose(self.future.result(), self.hands, self.word)
        if not candidate or candidate.kind not in self.fast_kinds:
            return None
        self.early_at = block, dequeued
        return self.complete(block, early=True)

    def begin_guess(self):
        self.future = self.lookahead.submit(self.decoder.fork().finish, max(0, PAD_MS - self.silence))
        if not self.hands:
            return
        model = self.local_model
        if model is None and self.suggest:
            from .matching import loaded

            model = loaded()
        if model is not None:
            # Same serial worker, queued strictly after the decoder. Ordinary
            # direct desktop commands never run a model just for timing.
            self.prediction = self.lookahead.submit(
                _predict_local, self.future, model, self.word, self.local_model is not None
            )

    def discard_prediction(self):
        if self.prediction is not None:
            self.prediction.cancel()
            self.prediction = None

    def retry_fade(self):
        self.drop_guess()
        self.begin_guess()

    def drop_guess(self):
        self.discard_prediction()
        self.future.cancel()
        self.future = None
        self.decay_ms = None
        self.early_at = None
        if self.deferred:
            self.decoder.add(b"".join(self.deferred), self.rate)
            self.deferred.clear()

    def complete(self, block, tail=False, *, early=False):
        last = self.last
        if last is None or self.decoder is None:
            self.reset()
            return None
        mode = self.mode
        language = "Auto" if len(self.streaming) > 1 else self.streaming[0].lang.upper()
        # Only surface an utterance to diagnostics when it is a command attempt.
        # A syllable can end anywhere inside the last 20 ms ADC block.
        # Count the rest of that block against the budget. Replays use
        # their independent whole-file reference after the VAD check.
        reference = last.end
        if mode != "sample":
            audible = self.last_burst or last
            reference = (
                audible.end
                - len(audible.pcm) / (2 * self.rate)
                + replay_reference(audible.pcm, self.rate, floor=self.vad.min_db)
            )
        meter = Timeline(mode, "end" if mode == "sample" else "buffer", at=reference, language=language)
        if self.warm is not None:
            meter.note("warm", self.warm)
        meter.note("talk", ms(reference - self.since))
        endpoint, dequeued = self.early_at if early and self.early_at is not None else (block, self.dequeued)
        # Attribute device buffering to the block needed to make the decision,
        # independent of prior scheduling jitter. Never count finishing the
        # speculative decoder as a backlog of microphone samples.
        if mode != "sample":
            lag = max(0.0, endpoint.arrived - endpoint.end)
            if last.estimated or endpoint.estimated:
                meter.note("clock_unknown", ms(lag))
            meter.enter("end", reference + lag)
        meter.enter("queue", endpoint.arrived)
        meter.note("overlap", max(s.busy for s in self.decoder.streams) * 1000)
        meter.enter("speech", dequeued)
        prefix = None
        try:
            # Restore the full audio if the fast path never confirmed a
            # terminal command. A late speculative answer is never an edit.
            if (
                not early
                and self.future
                and (self.decay_ms or any(any(frame) for frame in self.deferred) or (tail and any(block.pcm)))
            ):
                # A busy decoder may have missed the previous 20 ms poll. A valid
                # terminal prediction is still usable. Never decode the same
                # tail twice solely because the CPU ran past the short endpoint.
                final, _, _ = choose(self.future.result(), self.hands, self.word)
                if not final or final.kind not in self.fast_kinds:
                    self.drop_guess()
            if tail and not self.future:
                self.decoder.add(block.pcm, self.rate)
            can_join = self.hands and self.prefix_count < 2
            if can_join:
                prefix = self.decoder.fork()
            trailing = round((block.end - last.end) * 1000)
            texts = (
                self.future.result()
                if self.future
                else self.decoder.finish(max(0, PAD_MS - trailing + (0 if tail else BLOCK_MS)))
            )
            meter.enter("route")
            if (
                can_join
                and any(incomplete(t, self.word) for t in texts)
                and not any(parse(t, True, self.word) for t in texts)
            ):
                return None
            prefix = None
            # A language model can emit the other alphabet. Neither alphabet
            # nor decoder order authorizes us to discard a conflicting command.
            command, awake, text = choose(texts, self.hands, self.word)
            if self.joined:
                # “Nova, type” <pause> “stop” is an interrupt. “Nova, type stop”
                # in one utterance remains literal. Compare within a decoder.
                for first, combined in zip(self.previous_texts, texts, strict=True):
                    start = first.strip(" ,.!?").casefold() + " "
                    if not incomplete(first, self.word) or not combined.casefold().startswith(start):
                        continue
                    tail_action = parse(combined[len(start) :], True, self.word)
                    if tail_action and tail_action.kind in ("stop", "cancel"):
                        if not command or command.kind != "stop":
                            command, awake, text = tail_action, True, combined
            implicit = command is None
            if self.drafts and awake and (mode == "ptt" or self.hands):
                from .mixed import draft_command

                command = draft_command(command, texts, self.hands, self.word, self.terms)
            if (
                self.prediction is not None
                and command
                and (
                    (self.local_model is not None and command.kind == "scroll")
                    or (self.suggest and command.kind == "suggest")
                )
            ):
                # Active hypothesis only. New sound, a retry or a generation
                # change discards all work attached to a previous hypothesis.
                meter.prediction, self.prediction = self.prediction, None
            if mode == "hands" and command and command.kind == "scroll" and "scroll" in self.fast_kinds:
                meter.profile = "hands_fast"
            if command or awake:
                meter.post = self.post
                self.warm = None
            return Heard(
                command,
                self.origin,
                meter,
                awake,
                block.generation,
                text,
                self.since,
                implicit and command is not None,
                command is None
                and (
                    withdrawal(texts, self.word)
                    or any(
                        (candidate := parse(t, self.hands, self.word)) and candidate.kind == "confirm"
                        for t in texts
                    )
                ),
            )
        except Exception:
            prefix = None
            meter.finish("failed")
            raise
        finally:
            origin, began, count = self.origin, self.since, self.prefix_count
            self.reset()
            if prefix is not None:
                self.prefix_count = count + 1
                self.previous_texts = tuple(texts)
                self.prefix = prefix
                self.prefix_origin, self.prefix_began = origin, began
                self.expires = block.end + 1.5


def replay_reference(pcm, rate, *, floor=DEFAULT_FLOOR):
    """End of the last 1 ms bin above floor (default −45 dBFS), in seconds from PCM start.

    Measure before padding or chunking. This is an energy proxy, not a
    phonetic boundary. Include partial bins and non-integral samples per ms.
    """
    samples = len(pcm) // 2
    for i in reversed(range(math.ceil(samples * 1000 / rate))):
        lo = i * rate // 1000
        hi = min(samples, (i + 1) * rate // 1000)
        if rms_dbfs(pcm[2 * lo : 2 * hi]) > floor:
            return hi / rate
    raise UserError("No audible phrase in test data.")


@dataclass
class ReplayWorkers:
    pool: ThreadPoolExecutor
    ahead: ThreadPoolExecutor
    trial: int = 0

    def __iter__(self):
        return iter((self.pool, self.ahead))

    def next_phase(self):
        # Coprime stride visits every integer offset within a 20 ms callback.
        phase = self.trial * 7 % BLOCK_MS
        self.trial += 1
        return phase


@contextmanager
def replay_pool():
    with ThreadPoolExecutor(max_workers=1) as pool, ThreadPoolExecutor(max_workers=1) as ahead:
        yield ReplayWorkers(pool, ahead)


def capture_frames(rate):
    """Use a divisor of the 20 ms analysis block at this device rate."""
    return next(rate // hz for hz in (200, 100, 50) if hz == 50 or rate % hz == 0)


def replay(
    cancel,
    post,
    status,
    *,
    source=None,
    action=False,
    inference=False,
    language="",
    workers=None,
    wake=False,
    profile=None,
    sample="",
    local_model=None,
    fast_scroll=True,
):
    """Pace one speech file. Vary frame alignment within a series, never the speech."""
    if action and not fast_scroll:
        if not wake or inference or profile not in (None, "standard_scroll"):
            raise UserError("Standard replay needs a direct hands-free scroll.")
        profile = "standard_scroll"
    elif profile == "standard_scroll":
        raise UserError("Standard replay cannot use Fast scroll.")
    t = time.perf_counter()
    status(
        "Preparing English and Hebrew…"
        if action and not language
        else "Preparing the Hebrew recognizer…"
        if action and language == "he"
        else "Preparing the English recognizer…"
    )
    streaming = models(language if action else "en")
    pcm, rate = read_wav(source or RUNTIME / "scroll.wav")
    warm = ms(time.perf_counter() - t)
    phase = workers.next_phase() if isinstance(workers, ReplayWorkers) else 0
    status(f"Replaying one recording locally · {phase} ms offset · 1 ms energy reference")
    size = 2 * (rate // 50)
    lead = size * 12 + 2 * round(phase * rate / 1000)
    reference = lead / (2 * rate) + replay_reference(pcm, rate)
    data = bytes(lead) + pcm + bytes(size * 22)
    # Keep the original frame-level consistency check separate from scoring.
    last = max(
        (off + size for off in range(0, len(data) - size + 1, size) if rms_dbfs(data[off : off + size]) > -45),
        default=0,
    )
    with nullcontext(workers) if workers else replay_pool() as (pool, ahead):
        segment = Segmenter(
            streaming,
            rate,
            pool,
            post,
            mode="sample",
            warm=warm,
            lookahead=ahead,
            sample_wake=wake,
            fast_scroll=fast_scroll,
            drafts=wake,
            local_model=local_model,
        )
        t = time.perf_counter()
        chunk = 2 * capture_frames(rate) if wake else size
        for off in range(0, len(data) - chunk + 1, chunk):
            end = t + (off + chunk) / (2 * rate)
            if cancel.wait(max(0, end - time.perf_counter())):
                raise UserError("Cancelled.")
            width = off % size + chunk
            block = Frame(data[off + chunk - width : off + chunk], end, end, partial=width < size)
            result = segment.probe(block) if block.partial else segment.feed(block)
            if result:
                if action:
                    result.meter.profile = profile or ("model_scroll" if inference else "scroll_test")
                    result.meter.sample = sample
                meter = result.meter
                decision = meter.start + meter.stages["end"] / 1000
                if not last or abs(meter.start - (t + last / (2 * rate))) > 0.0001 or decision < t + reference:
                    meter.finish("failed")
                    raise UserError(
                        "The end of the recording did not match the speech timer. No score recorded."
                    )
                # The sample timeline has not yet been published. Only its
                # first interval changes. Preserve queueing and all later work.
                meter.start = t + reference
                meter.stages["end"] = ms(decision - meter.start)
                if result.command != Command("scroll", "down"):
                    result.meter.finish("miss")
                    raise UserError("The bundled command was not recognized. Run Offline check.")
                if not inference:
                    result.meter.enter("check" if action else "paint")
                return result.meter
    raise UserError("No speech detected in the bundled recording.")


class PressWindow:
    """Clip input to sampled F8 edges on the recording clock, including a late driver."""

    def __init__(self):
        self.lock = threading.Lock()
        self.events = deque(maxlen=128)
        self.generation = None
        self.down = False
        self.last_hold = None

    def sample(self, generation, down, now, *, after=0):
        with self.lock:
            if generation != self.generation:
                self.events.clear()
                self.generation = generation
                # A held key across startup, a mode switch or a spoken
                # prompt is not a new press. Never authorize the suffix of
                # “don't confirm seven” or “אל תאשר שבע”.
                self.down = down
            if now < after:
                self.events.clear()
                self.down = down
            if self.down != down:
                self.events.append((now, down))
                self.down = down
            return down and not self.events

    def slice(self, data, n, rate, end, generation):
        import math

        with self.lock:
            if generation != self.generation or not self.events:
                self.last_hold = None
                return b"", False
            start = end - n / rate
            while len(self.events) > 1 and self.events[1][0] <= start:
                self.events.popleft()
            events = tuple(self.events)
        parts = None
        previous, self.last_hold = self.last_hold, None
        if previous is not None and previous[0] != generation:
            previous = None
        for i, (at, down) in enumerate(events):
            if not down or at >= end:
                continue
            release = events[i + 1][0] if i + 1 < len(events) else end
            # Exclude samples which straddle either estimated key edge.
            lo = max(0, math.ceil((at - start) * rate - 1e-5))
            hi = min(n, math.floor((release - start) * rate + 1e-5))
            if hi <= lo:
                continue
            # Never splice two presses together, even across adjacent blocks.
            # Send a release block and discard the boundary audio.
            hold = (generation, at)
            if parts is not None or (previous is not None and hold != previous):
                self.last_hold = None
                return b"", False
            self.last_hold = hold
            if lo == 0 and hi == n:
                return bytes(data), True
            if parts is None:
                parts = bytearray(n * 2)
            parts[lo * 2 : hi * 2] = data[lo * 2 : hi * 2]
        return (bytes(parts), True) if parts else (b"", False)

    @contextmanager
    def watch(self, control, win):
        stopping = threading.Event()

        def poll():
            while not stopping.is_set() and not control.stop.is_set():
                mode, generation = control.setting
                blocked = self.sample(
                    generation,
                    mode == "ptt" and win.held(119),
                    time.perf_counter(),
                    after=getattr(control, "listen_after", 0),
                )
                control.needs_release = blocked
                stopping.wait(0.003 if mode == "ptt" else 0.025)

        thread = threading.Thread(target=poll, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stopping.set()
            thread.join(0.2)


@microphones.audio_session
def listen(control, language, notify, post, win, *, device=None):
    """All expensive work stays on this thread. Callback discards unarmed PTT audio."""
    start = time.perf_counter()
    streaming = models(language)
    if control.stop.is_set():
        return
    warm = ms(time.perf_counter() - start)
    if device is None:
        device = microphones.backend()
    gate = PressWindow()
    frames = queue.Queue(maxsize=45)
    # A stream may stay "active" yet never deliver a usable block.
    # Bound the fault record and check it even when the queue is empty.
    lost = threading.Event()
    first_drop = [None]
    live_drops = deque(maxlen=1)

    def drop(at, generation):
        if first_drop[0] is None:
            first_drop[0] = at
        if generation is not None:
            live_drops.append(generation)
        lost.set()

    try:
        selected = getattr(control, "microphone", None)
        options = {}
        if selected is not None:
            # Honor the reviewed physical device even if the Windows default
            # changes during model load. Never retry on a different input.
            device, selected = microphones.resolve(selected, device)
            if selected.index < 0:
                raise UserError(microphones.CHANGED)
            rate = selected.rate
            options = {"device": selected.index}
        else:
            info = device.query_devices(kind="input")
            rate = int(info["default_samplerate"])
            if not 8000 <= rate <= 192000 or not info["max_input_channels"]:
                raise UserError(_MIC_ERROR)

        # Keep activation on the capture clock. A device callback can arrive
        # after a mode change carrying samples from the preceding mode.
        epoch = [control.setting, start]

        last_callback = [start]
        delay_hint = 0.0

        # Smaller transport callbacks where the sample rate permits.
        # Keep the full 20 ms VAD, ASR, PTT and interruption frames unchanged.
        chunk = capture_frames(rate)
        pending = bytearray()
        prior = None
        uncertain = False
        adc_end = None
        regular_ticks = 0

        def read(data, n, clock, status):
            nonlocal prior, uncertain, adc_end, regular_ticks
            arrived = time.perf_counter()
            last_callback[0] = arrived
            if hasattr(control, "capture"):
                mode, generation, armed = control.capture
            else:
                mode, generation = control.setting
                if epoch[0] != (mode, generation):
                    epoch[:] = [(mode, generation), arrived]
                armed = epoch[1]
            if control.stop.is_set():
                return
            # Missing device timestamps occur on some Windows drivers. Use
            # their latency hint to protect the playback gate and F8 onset.
            # These runs are explicitly ineligible for a speed verdict.
            adc = getattr(clock, "inputBufferAdcTime", None)
            now = getattr(clock, "currentTime", None)
            valid = all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in (adc, now))
            lag = now - adc - n / rate if valid else -1
            if lag >= 2:
                pending.clear()
                drop(arrived, generation if arrived >= getattr(control, "listen_after", 0) else None)
                return
            estimated = lag < -1e-8
            if estimated:
                lag = delay_hint
            end = arrived - max(0, lag)
            if end - n / rate < armed:
                pending.clear()
                return
            after = getattr(control, "listen_after", 0)
            if estimated and after and after != float("inf"):
                # A missing ADC timestamp may conceal buffered loudspeaker
                # audio. Never score this path. Allow extra time to drain.
                after += 0.76
            interrupt_only = end - n / rate < after
            if interrupt_only and not (mode == "hands" and getattr(control, "interrupt_playback", False)):
                pending.clear()
                return
            live = None if interrupt_only else generation
            if status or n <= 0 or len(data) != 2 * n:
                pending.clear()
                adc_end, regular_ticks = None, 0
                drop(arrived, live)
                return
            scope = mode, generation, interrupt_only
            if prior != scope:
                pending.clear()
                prior = scope
                adc_end, regular_ticks = None, 0
            # A jump of an entire 20 ms capture frame can be hidden when
            # currentTime and inputBufferAdcTime jump together. Require an
            # established sample clock first. Some devices have no clock or
            # supply a coarse timestamp shared by several callbacks.
            if estimated:
                adc_end, regular_ticks = None, 0
            else:
                skew = abs(adc - adc_end) if adc_end is not None else 0
                if regular_ticks >= 4 and skew >= 0.015:
                    pending.clear()
                    adc_end, regular_ticks = None, 0
                    drop(arrived, live)
                    return
                regular_ticks = min(4, regular_ticks + 1) if skew < 0.001 else 0
                adc_end = adc + n / rate
            if not pending:
                uncertain = False
            uncertain |= estimated
            pending.extend(bytes(data))
            n = len(pending) // 2
            if n > rate // 50:
                pending.clear()
                drop(arrived, live)
                return
            try:
                if n < rate // 50:
                    if mode == "hands" and not interrupt_only and not uncertain and frames.empty():
                        frames.put_nowait(
                            Frame(bytes(pending), end, arrived, generation=generation, partial=True)
                        )
                    return
                data = bytes(pending)
                pending.clear()
                estimated = uncertain
                if mode == "hands":
                    pcm, pressed = bytes(data), True
                else:
                    pcm, pressed = gate.slice(data, n, rate, end, generation)
                frames.put_nowait(Frame(pcm, end, arrived, pressed, generation, estimated, interrupt_only))
                first_drop[0] = None
            except queue.Full:
                drop(arrived, live)

        stream = device.RawInputStream(
            samplerate=rate, channels=1, dtype="int16", blocksize=chunk, latency="low", callback=read, **options
        )
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            ThreadPoolExecutor(max_workers=1) as ahead,
            gate.watch(control, win),
            stream as opened,
        ):
            hint = getattr(opened if opened is not None else stream, "latency", None)
            if isinstance(hint, (int, float)) and math.isfinite(hint) and 0 < hint < 2:
                delay_hint = hint
            if control.stop.is_set():
                return
            last_callback[0] = time.perf_counter()
            # Model warm-up does not mean ordinary microphone audio is usable.
            # Publish the capture generation only once its normal path runs.
            control.ready_generation = None
            notify("ready", warm)
            segment = monitor = None
            generation = None
            closed_until = 0
            release = False

            def check_loss():
                nonlocal closed_until, release, monitor
                dropped_at = first_drop[0]
                if dropped_at is not None and time.perf_counter() - dropped_at >= 0.8:
                    raise UserError(
                        "No usable microphone audio. Reconnect the microphone, check Windows sound settings and try again."
                    )
                if not lost.is_set():
                    return
                if getattr(control, "count_all", False):
                    # Lost audio can hide an unknown number of attempts.
                    raise UserError("Microphone audio dropped. No complete speed score. Restart the test.")
                lost.clear()
                affected = live_drops.popleft() if live_drops else None
                control.ready_generation = None
                monitor = None
                if segment:
                    segment.reset()
                now = time.perf_counter()
                warning = (
                    "Audio dropped. Release F8 and repeat the command."
                    if control.setting[0] == "ptt"
                    else "Audio dropped. Repeat the command."
                )
                if getattr(control, "review_veto", False):
                    # Never throttle revocation or attribute a dropped reply
                    # monitor frame to a later, live approval.
                    if affected is not None:
                        notify("capture_lost", (affected, warning))
                elif now >= closed_until:
                    notify("warning", warning)
                closed_until = now + 0.25
                release = control.setting[0] == "ptt"

            while not control.stop.is_set():
                try:
                    block = frames.get(timeout=0.12)
                except queue.Empty:
                    check_loss()
                    if control.stop.is_set():
                        break
                    if (
                        not getattr(opened if opened is not None else stream, "active", False)
                        or time.perf_counter() - last_callback[0] > 1.4
                    ):
                        raise UserError(_MIC_ERROR) from None
                    continue
                mode, current = control.setting
                if block.generation != current:
                    continue
                if not block.interrupt_only and block.end - BLOCK_MS / 1000 < getattr(
                    control, "listen_after", 0
                ):
                    continue
                if block.partial and (monitor or generation != current or not frames.empty()):
                    continue
                if generation != current:
                    segment = Segmenter(
                        streaming,
                        rate,
                        pool,
                        post,
                        mode=mode,
                        stamp=win.stamp,
                        warm=warm,
                        word=control.word,
                        lookahead=ahead,
                        drafts=getattr(control, "drafts", False),
                        terms=getattr(control, "terms", ()),
                        local_model=getattr(control, "local_model", None),
                        suggest=getattr(control, "suggest", False),
                        fast_scroll=getattr(control, "fast_scroll", True),
                        quiet_mic=getattr(control, "quiet_mic", False),
                    )
                    warm = None
                    generation = current
                    if mode != "hands":
                        monitor = None
                    release = False
                check_loss()
                if not block.pressed:
                    release = False
                if block.arrived < closed_until:
                    continue
                if release and block.pressed:
                    continue
                release = False
                # Hands-free playback uses a separate recognizer stream
                # which can never create an approval, draft, model request
                # or desktop action. An utterance crossing the end of the
                # echo guard stays in that stream until it finishes.
                if (
                    monitor
                    and not block.interrupt_only
                    and not monitor.decoder
                    and monitor.silence >= FAST_END_MS
                ):
                    monitor = None
                if block.interrupt_only or monitor:
                    control.ready_generation = None
                    if monitor is None:
                        segment.reset()
                        monitor = Segmenter(
                            streaming,
                            rate,
                            pool,
                            lambda _: None,
                            word=control.word,
                            lookahead=ahead,
                            quiet_mic=getattr(control, "quiet_mic", False),
                        )
                    try:
                        interrupted = monitor.feed(block)
                    except UserError:
                        monitor.reset()
                        continue
                    if interrupted:
                        monitor = None
                        if interrupted.command and interrupted.command.kind in ("stop", "cancel"):
                            notify("heard", interrupted)
                        elif interrupted.rejected and getattr(control, "review_veto", False):
                            notify("declined", interrupted)
                        elif not block.interrupt_only and interrupted.awake:
                            notify("warning", "Speech overlapped the reply. Please repeat after Nova finishes.")
                    continue
                try:
                    released_quiet = (
                        mode == "ptt" and segment.held and not block.pressed and not segment.decoder
                    )
                    result = segment.probe(block) if block.partial else segment.feed(block)
                    if not block.partial:
                        # A released F8 still gives us a full capture period,
                        # even though the press gate omits its PCM payload.
                        control.ready_generation = current
                    if released_quiet:
                        notify("warning", "I couldn’t hear you. Hold F8 while speaking, then release it.")
                except UserError as exc:
                    if getattr(control, "count_all", False):
                        raise UserError(
                            "Speech decoding interrupted. No complete speed score. Restart the test."
                        ) from exc
                    control.ready_generation = None
                    notify("warning", str(exc))
                    closed_until = time.perf_counter() + 0.35
                    release = mode == "ptt"
                    continue
                if result is None:
                    continue
                if getattr(control, "count_all", False):
                    # Retain late attempts even without a wake word. Only timing
                    # metadata leaves the explicit mic test.
                    result.meter.post = post
                if result.command and result.command.kind in ("stop", "cancel"):
                    notify("heard", result)
                elif result.rejected and getattr(control, "review_veto", False):
                    notify("declined", result)
                elif block.arrived < time.perf_counter() - 2:
                    result.meter.finish("late")
                    notify("warning", "Audio too far behind. Repeat the command.")
                elif result.command is None:
                    result.meter.finish("miss")
                    if result.awake:
                        en, he = WAKE_NAMES[control.word]
                        notify(
                            "warning",
                            f"I missed that. Try “{en}, help” or “{he}, עזרה”."
                            if mode == "hands"
                            else "I missed that. Hold F8 and say “help” or “עזרה”.",
                        )
                else:
                    notify("heard", result)
    except UserError:
        raise
    except Exception as exc:
        raise UserError(_MIC_ERROR + f" ({type(exc).__name__})") from None
