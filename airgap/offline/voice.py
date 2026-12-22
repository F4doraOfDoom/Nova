"""Microphone capture and multilingual CPU Whisper, with an explicit review step in the UI."""

from __future__ import annotations

import ctypes
import hashlib
import os
import time

from freefall.audio import local_speech
from freefall.audio.sources import read_wav
from freefall.audio.utterance import clean_transcript, heard_speech

from . import RUNTIME, UserError
from .policy import LANGUAGES

SPEC = "whisper:small"
DURATION = 25
_verified = False
_MIC_ERROR = (
    "Windows could not open the default microphone. Check your input device and allow "
    "desktop apps to use the microphone in Windows Settings. You can still type."
)


def audio_backend_check():
    """Load the bundled PortAudio DLL without initializing or opening a device."""
    if os.name == "nt":
        import _sounddevice

        path = RUNTIME / "packages" / "_sounddevice_data" / "portaudio-binaries" / "libportaudio64bit.dll"
        try:
            lib = ctypes.CDLL(str(path))
            if lib.Pa_GetVersion() <= 0 or not _sounddevice.ffi:
                raise OSError
        except OSError:
            raise UserError("The microphone library is missing. Extract the whole package again.") from None


def check_weights():
    global _verified
    if _verified:
        return
    try:
        folder = local_speech.model_dir(SPEC)
        for name, (_, size, digest) in local_speech.MODELS[SPEC].files.items():
            p = folder / name
            with p.open("rb") as f:
                if p.stat().st_size != size or hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError
    except (OSError, ValueError):
        raise UserError(
            "The bundled voice model is incomplete or damaged. Re-extract the original ZIP."
        ) from None
    _verified = True


def transcribe(pcm, rate, language=""):
    if language not in LANGUAGES:
        raise UserError("Select a supported voice language.")
    if rate < 8000 or rate > 192000 or len(pcm) > 2 * rate * (DURATION + 1) or len(pcm) % 2:
        raise UserError("Use up to 25 seconds of 16-bit PCM audio.")
    if len(pcm) < rate // 2 or not heard_speech(pcm, rate):
        raise UserError("No speech detected. Check the microphone and speak after recording starts.")
    check_weights()
    try:
        import onnxruntime

        onnxruntime.disable_telemetry_events()
        raw = local_speech._run(SPEC, pcm, rate, language)
    except Exception:
        raise UserError(
            "Local Whisper could not start. Run Offline check and verify that the CPU supports the bundled runtime."
        ) from None
    text = clean_transcript(raw)
    if not text:
        raise UserError("No words recognized. Try a quieter location or select the voice language.")
    return text


def sample(name, language="en"):
    if name not in ("scroll", "click"):
        raise ValueError("Unknown test sound")
    return transcribe(*read_wav(RUNTIME / (name + ".wav")), language)


def record(finish, cancel, status, language="", *, device=None):
    """Record only while requested, to RAM. No application task is started here."""
    try:
        if device is None:
            import sounddevice as device
        if cancel.is_set() or finish.is_set():
            return ""
        info = device.query_devices(kind="input")
        rate = int(info["default_samplerate"])
        block = rate // 20
        if not 8000 <= rate <= 192000 or not info["max_input_channels"]:
            raise UserError(_MIC_ERROR)
        with device.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=block) as stream:
            pcm = bytearray()
            end = time.monotonic() + DURATION
            seconds = -1
            while len(pcm) < rate * 2 * DURATION and not finish.is_set() and not cancel.is_set():
                left = end - time.monotonic()
                if left <= 0:
                    break
                if int(left) != seconds:
                    seconds = int(left)
                    status(f"Recording locally   ·   {seconds + 1} seconds left. Select Finish when done.")
                data, overflow = stream.read(block)
                if overflow:
                    raise UserError("The microphone dropped audio. Close other audio apps and try again.")
                pcm.extend(data)
    except UserError:
        raise
    except Exception:
        raise UserError(_MIC_ERROR) from None
    if cancel.is_set():
        return ""
    status("Transcribing on this PC. Your audio stays here.")
    result = transcribe(bytes(pcm), rate, language)
    return "" if cancel.is_set() else result
