"""Feed bundled speech into the microphone read loop without opening a physical input device."""

import threading
import unittest

import start

start.prepare()

import numpy as np
import sounddevice
from freefall.audio.sources import read_wav

from offline import RUNTIME
from offline.policy import POLICY
from offline.voice import record


class Recording:
    def __init__(self, sample, rate, finish):
        data, src = read_wav(RUNTIME / (sample + ".wav"))
        pcm = np.frombuffer(data, dtype=np.int16)
        points = np.arange(int(len(pcm) * rate / src)) * src / rate
        self.audio = np.interp(points, np.arange(len(pcm)), pcm).astype(np.int16).tobytes()
        self.rate = rate
        self.finish = finish
        self.closed = False

    def query_devices(self, *, kind):
        assert kind == "input"
        return {"default_samplerate": float(self.rate), "max_input_channels": 1}

    def RawInputStream(self, *, samplerate, channels, dtype, blocksize):
        assert (samplerate, channels, dtype, blocksize) == (self.rate, 1, "int16", self.rate // 20)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def read(self, block):
        n = 2 * block
        chunk, self.audio = self.audio[:n], self.audio[n:]
        if not self.audio:
            self.finish.set()
        return memoryview(chunk.ljust(n, b"\x00")), False


class Audio(unittest.TestCase):
    def run_sample(self, sample, rate, language, expected):
        self.assertGreater(sounddevice.get_portaudio_version()[0], 0)
        counts = (POLICY.lookups, POLICY.external_attempts, POLICY.denied)
        finish = threading.Event()
        device = Recording(sample, rate, finish)
        updates = []
        text = record(finish, threading.Event(), updates.append, language, device=device)
        self.assertIn(expected, text.casefold())
        self.assertTrue(device.closed and finish.is_set())
        self.assertIn("Recording", updates[0])
        self.assertIn("Transcribing", updates[-1])
        self.assertEqual(counts, (POLICY.lookups, POLICY.external_attempts, POLICY.denied))

    def test_48k_auto(self):
        self.run_sample("click", 48000, "", "click the search button")

    def test_44k1_english(self):
        self.run_sample("scroll", 44100, "en", "scroll down")


if __name__ == "__main__":
    unittest.main(verbosity=2)
