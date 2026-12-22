"""Negative checks on throwaway copies. Never mutate the running installation."""

import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from offline import ROOT, RUNTIME, UserError, voice
from offline.checks import check_files
from offline.policy import POLICY

POLICY.install()


class Damage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.path = Path(cls.temp.name) / "copy"
        shutil.copytree(ROOT, cls.path)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def setUp(self):
        self.stop = threading.Event()
        self.counts = POLICY.denied, POLICY.lookups, POLICY.external_attempts
        self.target = self.path / "runtime" / "models" / "whisper-small-quantized" / "added_tokens.json"

    def tearDown(self):
        self.assertEqual(self.counts, (POLICY.denied, POLICY.lookups, POLICY.external_attempts))

    def damage(self):
        original = self.target.read_bytes()
        self.addCleanup(self.target.write_bytes, original)
        self.target.write_bytes(bytes([original[0] ^ 1]) + original[1:])

    def test_copy_matches_the_manifest(self):
        self.assertGreater(check_files(self.stop, self.path), 1000)

    def test_missing_weight_never_fetches(self):
        self.addCleanup(self.target.write_bytes, self.target.read_bytes())
        self.target.unlink()
        with (
            patch.object(voice.local_speech, "model_dir", return_value=self.target.parent),
            patch.object(voice, "_verified", False),
        ):
            with self.assertRaisesRegex(UserError, "damaged"):
                voice.check_weights()
        with self.assertRaisesRegex(UserError, "Missing file"):
            check_files(self.stop, self.path)

    def test_same_size_weight_corruption(self):
        self.damage()
        with (
            patch.object(voice.local_speech, "model_dir", return_value=self.target.parent),
            patch.object(voice, "_verified", False),
        ):
            with self.assertRaisesRegex(UserError, "damaged"):
                voice.check_weights()
        with self.assertRaisesRegex(UserError, "Changed file"):
            check_files(self.stop, self.path)

    def test_unexpected_native_library(self):
        extra = self.path / "runtime" / "unexpected.dll"
        extra.write_bytes(b"not executable")
        self.addCleanup(extra.unlink)
        with self.assertRaisesRegex(UserError, "Unexpected program"):
            check_files(self.stop, self.path)

    def test_removed_client(self):
        name = self.path / "runtime" / "freefall-windows.exe"
        name.unlink()
        self.addCleanup(shutil.copyfile, RUNTIME / name.name, name)
        with self.assertRaisesRegex(UserError, "Missing file"):
            check_files(self.stop, self.path)

    def test_cancelled_scan(self):
        self.stop.set()
        with self.assertRaisesRegex(UserError, "cancelled"):
            check_files(self.stop, self.path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
