"""Offline input verification tests. Reads the repository, writes only temporary synthetic fixtures."""

import ast
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import check_release as release

stage = release.builder()
sys.path.insert(0, str(release.APP))
try:
    from inputs import ARTIFACTS
finally:
    sys.path.pop(0)


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Inputs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_untracked_unignored_missing_modified_and_linked_inputs(self):
        source = self.root / "src/freefall"
        source.mkdir(parents=True)
        tracked = source / "main.py"
        tracked.write_bytes(b"")
        tree = b"100644 blob e69de29bb2d1d6434b8b29ae775ad8c2e48c5391\tsrc/freefall/main.py\0"
        with patch.object(stage.subprocess, "check_output", return_value=tree):
            stage.check_upstream(self.root)
            for relative in ("src/freefall/extra.py", "clients/windows/build.rs", "clients/.cargo/config.toml"):
                added = self.root / relative
                added.parent.mkdir(parents=True, exist_ok=True)
                added.write_bytes(b"")
                with self.subTest(relative=relative), self.assertRaises(ValueError):
                    stage.check_upstream(self.root)
                added.unlink()
            tracked.write_bytes(b"replacement")
            with self.assertRaisesRegex(ValueError, "Changed upstream"):
                stage.check_upstream(self.root)
            tracked.unlink()
            with self.assertRaisesRegex(ValueError, "Missing upstream"):
                stage.check_upstream(self.root)
            tracked.symlink_to("missing.py")
            with self.assertRaisesRegex(ValueError, "link"):
                stage.check_upstream(self.root)

    def test_rewrites_must_have_exactly_one_anchor(self):
        for old in ('provider: str = "service"', '"en": "English",'):
            for bad in ("", old + old):
                with self.assertRaises(ValueError):
                    stage.replace_once(bad, old, "replacement")
            self.assertEqual(stage.replace_once(old, old, "replacement"), "replacement")
        for bad in ("end", "begin", "begin begin end", "begin end end"):
            with self.assertRaises(ValueError):
                stage.trim(bad, "begin", "end")

    def test_actual_staged_defaults_and_languages(self):
        code = dict(stage.application_files())
        tree = ast.parse(code["app/freefall/config.py"])
        defaults = {
            node.target.id: node.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and isinstance(node.value, ast.Constant)
        }
        for name, expected in dict(
            provider="", decider="local", stt="off", grounder="", live_provider=""
        ).items():
            self.assertEqual(defaults[name], expected)
        self.assertIn(b'"he": "Hebrew"', code["app/freefall/audio/stt.py"])
        self.assertIn(b'self.spec == "whisper:small"', code["app/freefall/audio/local_speech.py"])
        self.assertIn(b"return config.onprem", code["app/freefall/providers/__init__.py"])

    def test_hebrew_recognizer_and_charset_are_pinned(self):
        pins = {key: dict(sha256=item[1]) for key, item in ARTIFACTS.items()}
        files = release.brain_files(pins)
        self.assertEqual(len(files), 8)
        for name in ("read-he.onnx", "alphabet-he.txt"):
            item = pins["local/" + name]
            self.assertEqual(files["runtime/brain/" + name], item["sha256"])
            with patch.dict(item, sha256="0" * 64), self.assertRaises(ValueError):
                release.brain_files(pins)

    def test_manifest_rewritten_to_match_changed_runtime_fails(self):
        files = dict(stage.local_files())
        self.assertEqual(
            set(k for k in files if k.startswith("benchmark_cases/")),
            {"benchmark_cases/" + key + ".jsonl" for key in ("workday", "everyday", "opus", "home")},
        )
        prompts = stage.literal("offline/spoken_text.py", "PROMPTS")
        self.assertEqual(len([k for k in files if k.startswith("replies/")]), 2 * len(prompts))
        files.update(
            {"app/freefall/config.py": b"source", "packages/test.py": b"wheel", "python.exe": b"interpreter"}
        )
        manifest = {"runtime/" + name: digest(value) for name, value in files.items()}
        release.check_runtime(manifest, [files.items()])
        for name in (
            "benchmark_cases/opus.jsonl",
            "replies/he/ready.wav",
            "replies/en/code3.wav",
            "app/freefall/config.py",
            "packages/test.py",
            "python.exe",
            "app/extra.py",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                release.check_runtime(manifest | {"runtime/" + name: digest(b"changed")}, [files.items()])
        del manifest["runtime/benchmark_cases/everyday.jsonl"]
        with self.assertRaises(ValueError):
            release.check_runtime(manifest, [files.items()])

    def test_changed_voice_rendering_requires_deliberate_lock_update(self):
        voice = self.root / "assets/replies"
        for lang in ("en", "he"):
            (voice / lang).mkdir(parents=True)
            (voice / lang / "hello.wav").write_bytes(lang.encode())
        with (
            patch.object(stage, "SRC", self.root),
            patch.object(stage, "literal", return_value={"hello": ("Hi", "שלום")}),
        ):
            sha, _ = stage.reply_files()
            (voice.parent / "replies.sha256").write_text(sha)
            (voice / "he/hello.wav").write_bytes(b"different")
            with self.assertRaisesRegex(ValueError, "reply-digest"):
                list(stage.local_files())
            (voice / "he/other.wav").write_bytes(b"extra")
            with self.assertRaisesRegex(ValueError, "exactly cover"):
                stage.reply_files()

    def test_wheels_cannot_downgrade_either_runtime(self):
        runtimes = ("vcruntime140.dll", "vcruntime140_1.dll")
        with ZipFile(self.root / stage.PY, "w") as py:
            for name in runtimes:
                py.writestr(name, b"new")
        (self.root / "wheels").mkdir()
        wheel = self.root / "wheels/test.whl"
        with ZipFile(wheel, "w") as qt:
            for name in (*runtimes, *stage.QT_RUNTIME, "msvcp140_surprise.dll"):
                qt.writestr("PySide6/" + name, b"old")
            qt.writestr("module.py", b"one")
        lock = [{"filename": wheel.name, "sha256": stage.digest(wheel)}]
        (self.root / "win-lock.json").write_text(json.dumps(lock))
        with patch.multiple(stage, CACHE=self.root, SRC=self.root, PY_SHA=stage.digest(self.root / stage.PY)):
            files = dict(stage.package_files())
            for name in runtimes:
                self.assertEqual(files[name], b"new")
            self.assertNotIn("msvcp140_surprise.dll", files)
            self.assertEqual(files["packages/module.py"], b"one")
            for name in stage.QT_RUNTIME:
                self.assertEqual(files[name], b"old")
            wheel.write_bytes(b"changed archive")
            with self.assertRaisesRegex(RuntimeError, "SHA256"):
                list(stage.package_files())


if __name__ == "__main__":
    unittest.main()
