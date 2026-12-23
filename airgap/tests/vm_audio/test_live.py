"""Host checks for the synthetic live timing derivatives. Standard library only."""

import hashlib
import io
import json
import struct
import unittest
import wave

if __package__:
    from . import generate_live as live
else:
    import generate_live as live


def read(data):
    with wave.open(io.BytesIO(data), "rb") as f:
        return f.getparams(), f.readframes(f.getnframes())


class LiveTimingTests(unittest.TestCase):
    def test_pinned_hashes_and_exact_prefix(self):
        source = json.loads((live.BANK / "manifest.json").read_bytes())
        manifest = (live.BANK / "live.json").read_bytes()
        self.assertEqual(
            hashlib.sha256(manifest).hexdigest(),
            "39f17645333ed7775fe2b821967f6240e0b3df7e623f061feee96970176c469f",
        )
        rows = json.loads(manifest)
        trims = {"he_cancel": 410, "en_cancel": 75, "he_stop": 410, "en_stop": 60}
        self.assertEqual(set(rows), set(trims))
        for name, ms in trims.items():
            with self.subTest(name=name):
                original = (live.BANK / (name + ".wav")).read_bytes()
                file = name + "_live.wav"
                variant = (live.BANK / file).read_bytes()
                self.assertEqual(source[name]["expected"], [name.split("_")[1], ""])
                self.assertEqual(hashlib.sha256(original).hexdigest(), source[name]["sha256"])
                self.assertEqual(
                    rows[name],
                    dict(
                        file=file,
                        source_sha256=source[name]["sha256"],
                        trim_ms=ms,
                        sha256=hashlib.sha256(variant).hexdigest(),
                    ),
                )
                before, raw = read(original)
                after, kept = read(variant)
                self.assertEqual(before[:3], (1, 2, 16000))
                self.assertEqual(before.comptype, "NONE")
                self.assertEqual(after, before._replace(nframes=before.nframes - ms * 16))
                self.assertEqual(kept, raw[: -ms * 32])
                removed = raw[len(kept) :]
                self.assertLessEqual(max(abs(v) for (v,) in struct.iter_unpack("<h", removed)), 64)

    def test_byte_reproducibility(self):
        products = live.products(live.BANK)
        self.assertEqual(len(products), 5)
        for file, data in products.items():
            self.assertEqual((live.BANK / file).read_bytes(), data)

    def test_refuses_audible_or_invalid_trim(self):
        original = (live.BANK / "he_stop.wav").read_bytes()
        for ms in (0, -1, 2000):
            with self.assertRaises(ValueError):
                live.trim(original, ms)
        for sample in (65, -65):
            changed = original[:-2] + struct.pack("<h", sample)
            with self.assertRaisesRegex(ValueError, "audible"):
                live.trim(changed, 410)
        with self.assertRaises(ValueError):
            live.trim(original[:-2], 410)


if __name__ == "__main__":
    unittest.main()
