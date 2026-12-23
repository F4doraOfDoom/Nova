"""Local meeting inputs. Enumerating endpoints never opens a stream."""

from __future__ import annotations

import math
import queue
import sys
import threading
import time
from concurrent.futures import Future
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from . import UserError

UNAVAILABLE = "No microphone is available. Check Windows sound settings and try again."
CHANGED = "The microphone changed or disconnected. Refresh the list and select it again."
INTERRUPTED = "Microphone input was interrupted. Check the device and any partial recording."
OPEN_FAILED = "Can't open this microphone. Check Windows microphone privacy settings and close apps using it."
CLOSING = "The microphone driver is still closing. Wait before trying again."
BUSY = "Audio is in use. Stop voice and playback, then try again."
OPEN_TIMEOUT = 4.0
READ_TIMEOUT = 2.0
CLOSE_TIMEOUT = 3.0
WASAPI = "Windows WASAPI"
WINDOWS = (WASAPI, "Windows DirectSound", "MME")
MAPPERS = ("microsoft sound mapper - input", "primary sound capture driver")

_lock = threading.Lock()
_users = 0
_exclusive = False
_native = threading.Event()
_output_guards = ()
_jobs = queue.SimpleQueue()
_owner = None


@contextmanager
def _lease(exclusive):
    """A listener and spoken replies can coexist. Discovery and meetings need sole use."""
    global _users, _exclusive
    with _lock:
        if _exclusive or (exclusive and _users):
            raise UserError(BUSY)
        if still_closing():
            raise UserError(CLOSING)
        _exclusive = exclusive
        _users += 1
    try:
        yield
    finally:
        with _lock:
            _users -= 1
            _exclusive = False


audio_session = _lease(False)
meeting_session = _lease(True)


def quarantine_output(release):
    """Block fresh audio sessions until native close and its echo delay are confirmed.

    The output owner completes this Future with the earliest safe monotonic
    time. A driver that never confirms close stays blocked until restart.
    """
    global _output_guards
    with _lock:
        _output_guards = tuple(f for f in _output_guards if _pending(f)) + (release,)


def _pending(release):
    return not release.done() or time.monotonic() < release.result()


def still_closing():
    return _native.is_set() or any(_pending(f) for f in _output_guards)


def _driver_loop():
    # Keep Pa_Initialize and Pa_Terminate on the same thread (Windows COM).
    while True:
        future, fn = _jobs.get()
        if future.set_running_or_notify_cancel():
            try:
                future.set_result(fn())
            except Exception as exc:
                future.set_exception(exc)
        del future, fn


def _driver_call(fn):
    global _owner
    with _lock:
        if _owner is None:
            thread = threading.Thread(target=_driver_loop, name="nova-audio-devices", daemon=True)
            thread.start()
            _owner = thread
    future = Future()
    _jobs.put((future, fn))
    try:
        return future.result(timeout=OPEN_TIMEOUT)
    except TimeoutError:
        future.cancel()
        raise UserError("Audio driver is not responding. Check Windows sound settings.") from None


def _module():
    import sounddevice

    return sounddevice


def backend():
    """Load the shared backend once, lazily, from an audio session."""
    return _driver_call(_module)


class Level(float):
    """DC-corrected dBFS, retaining a separate raw sample clipping flag."""

    clipped: bool


def level(pcm):
    samples = memoryview(pcm).cast("h")
    mean = sum(samples) / len(samples)
    power = sum(v * v for v in samples) / len(samples) - mean * mean
    db = Level(10 * math.log10(max(power / (32768**2), 1e-12)))
    db.clipped = max(samples) >= 32760 or min(samples) <= -32760
    return db


@dataclass(frozen=True)
class Microphone:
    index: int
    name: str
    hostapi: int
    rate: int
    default: bool = field(default=False, compare=False)
    label: str = field(default="", compare=False)
    ambiguous: bool = field(default=False, compare=False)


def rematch(original, devices):
    """Only follow a changed index for a unique, unchanged endpoint description."""
    if original is None:
        return next((m for m in devices if m.default), None)
    matches = [m for m in devices if replace(original, index=m.index) == m]
    if original.ambiguous:
        return next((m for m in matches if m.ambiguous and m.index == original.index), None)
    if len(matches) == 1 and not matches[0].ambiguous:
        return matches[0]
    return None


def _info(row, index=-1):
    rate = int(row["default_samplerate"])
    if not 8000 <= rate <= 192000 or int(row["max_input_channels"]) < 1:
        raise ValueError
    return Microphone(int(row.get("index", index)), row.get("name", ""), int(row.get("hostapi", -1)), rate)


def _hosts(device):
    if not hasattr(device, "query_hostapis"):
        return []
    return list(device.query_hostapis())


def _api(mic, hosts):
    if 0 <= mic.hostapi < len(hosts):
        return hosts[mic.hostapi]["name"]
    return f"API {mic.hostapi}"


def _default(device, hosts):
    # Prefer the actual Windows shared-mode endpoint to floating MME aliases.
    for host in hosts:
        index = host.get("default_input_device", -1)
        if host.get("name") == WASAPI and index >= 0:
            return _info(device.query_devices(index, kind="input"), index)
    mic = _info(device.query_devices(kind="input"))
    if _api(mic, hosts) == "Windows WDM-KS" or mic.name.casefold() in MAPPERS:
        raise ValueError
    return mic


def enumerate_inputs(*, device=None):
    """Refresh PortAudio's cached device table while no Nova stream can be active."""

    def scan():
        with _lease(True):
            cold = device is None and "sounddevice" not in sys.modules
            driver = _module() if device is None else device
            # The pinned sounddevice has no public rescan entry point. Respect
            # its initialization count, including recovery from a failed restart.
            if not cold and hasattr(driver, "_initialized"):
                if driver._initialized not in (0, 1):
                    raise UserError(BUSY)
                if driver._initialized:
                    driver._terminate()
                driver._initialize()
            return _list_inputs(driver)

    try:
        return _driver_call(scan)
    except UserError:
        raise
    except Exception as exc:
        raise UserError(UNAVAILABLE) from exc


def _list_inputs(device):
    rows = list(device.query_devices())
    hosts = _hosts(device)
    try:
        default = _default(device, hosts)
    except Exception:
        default = None

    def api(mic):
        return _api(mic, hosts)

    def order(mic):
        host = api(mic)
        return (not mic.default, WINDOWS.index(host) if host in WINDOWS else len(WINDOWS), mic.index)

    groups = {}
    for i, row in enumerate(rows):
        try:
            mic = _info(row, i)
        except (TypeError, ValueError, KeyError, OverflowError):
            continue
        if not mic.name or mic.index < 0 or api(mic) == "Windows WDM-KS":
            continue
        key = mic.name.casefold().strip()
        if key in MAPPERS:
            continue
        groups.setdefault(key, []).append(replace(mic, default=mic == default))
    result = []
    for key, group in groups.items():
        # Legacy MME limits names to 31 characters. Suppress only a unique
        # truncation with exactly one longer WASAPI counterpart.
        if len(group) == 1 and api(group[0]) == "MME" and len(group[0].name) == 31 and not group[0].default:
            longer = [
                m
                for k, ms in groups.items()
                if k != key and k.startswith(group[0].name.casefold())
                for m in ms
                if api(m) == WASAPI
            ]
            if len(longer) == 1:
                continue
        if all(api(m) in WINDOWS for m in group) and len({m.hostapi for m in group}) == len(group):
            group = [min(group, key=order)]
        for mic in group:
            name = " ".join("".join(c for c in mic.name if c.isprintable()).split())
            label = f"{name} · {api(mic)}"
            if len(group) > 1:
                label += f" #{mic.index}"
            if mic.default:
                label += " · Default"
            ambiguous = sum(m.hostapi == mic.hostapi for m in group) > 1
            result.append(replace(mic, label=label, ambiguous=ambiguous))
    return sorted(result, key=order)


def resolve(microphone, device=None):
    """Validate before creating a file. Recheck this exact identity at every open."""
    try:
        device = backend() if device is None else device
        hosts = _hosts(device)
        if microphone is None:
            return device, _default(device, hosts)
        index = microphone.index
        row = device.query_devices(index, kind="input") if index >= 0 else device.query_devices(kind="input")
        if _info(row, index) != microphone or _api(microphone, hosts) == "Windows WDM-KS":
            raise ValueError
        return device, microphone
    except Exception as exc:
        raise UserError(UNAVAILABLE if microphone is None else CHANGED) from exc


@contextmanager
def input_stream(mic, device, cancelled):
    """One owner for native open/read/close. Never wait indefinitely on a failed driver."""
    replies = queue.Queue()
    request = threading.Event()
    done = threading.Event()
    size = mic.rate // 10

    def check_selected():
        # Only the selected PortAudio row, never a device rescan. This runs
        # in the bounded meeting worker, outside desktop voice and callbacks.
        try:
            if mic.index >= 0:
                row = device.query_devices(mic.index, kind="input")
            else:
                row = device.query_devices(kind="input")
            if _info(row, mic.index) != mic:
                raise ValueError
        except Exception as exc:
            raise UserError(CHANGED) from exc

    def worker():
        opened = False
        try:
            resolve(mic, device)
            if done.is_set() or cancelled():
                return
            options = {"device": mic.index} if mic.index >= 0 else {}
            if _api(mic, _hosts(device)) == WASAPI and hasattr(device, "WasapiSettings"):
                options["extra_settings"] = device.WasapiSettings(auto_convert=True)
            with device.RawInputStream(
                samplerate=mic.rate, channels=1, dtype="int16", blocksize=size, **options
            ) as stream:
                opened = True
                check_selected()
                replies.put(True)
                while request.wait():
                    request.clear()
                    if done.is_set() or cancelled():
                        return
                    while getattr(stream, "read_available", size) <= 0:
                        if not getattr(stream, "active", True):
                            raise UserError(INTERRUPTED)
                        if done.wait(0.005) or cancelled():
                            return
                    if done.is_set() or cancelled():
                        return
                    data, overflow = stream.read(size)
                    check_selected()
                    if len(data) != size * 2:
                        raise UserError(INTERRUPTED)
                    replies.put((bytes(data), overflow))
        except UserError as exc:
            replies.put(exc)
        except Exception:
            replies.put(UserError(INTERRUPTED if opened else OPEN_FAILED))
        finally:
            _native.clear()

    def wait(timeout):
        until = time.monotonic() + timeout
        while not cancelled():
            try:
                value = replies.get(timeout=0.04)
            except queue.Empty:
                if time.monotonic() >= until:
                    raise UserError(INTERRUPTED) from None
                continue
            if cancelled():
                break
            if isinstance(value, UserError):
                raise value
            return value
        return None

    def read():
        request.set()
        return wait(READ_TIMEOUT)

    thread = threading.Thread(target=worker, name="meeting-input", daemon=True)
    _native.set()
    try:
        thread.start()
    except Exception:
        _native.clear()
        raise
    try:
        yield read if wait(OPEN_TIMEOUT) else None
    finally:
        done.set()
        request.set()
        thread.join(CLOSE_TIMEOUT)
        if thread.is_alive():
            raise UserError(CLOSING)


@meeting_session
def preview(microphone, cancel, publish, *, device=None):
    """Publish level only. No WAV, speech recognition, or retained audio."""
    if cancel.is_set():
        return
    deadline = time.monotonic() + 10
    device, mic = resolve(microphone, device)

    def cancelled():
        return cancel.is_set() or time.monotonic() >= deadline

    with input_stream(mic, device, cancelled) as read:
        if read is None:
            return
        for _ in range(100):
            if cancelled():
                break
            block = read()
            if block is None or cancelled():
                break
            data, overflow = block
            if overflow:
                raise UserError("Audio dropped during the test. Close busy apps and test again.")
            publish("level", level(data))
