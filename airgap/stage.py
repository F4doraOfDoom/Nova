"""Assemble a self-contained x64 runtime from a local verified cache, offline."""

from __future__ import annotations

import ast
import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
BASE = SRC / ".work"
CACHE = BASE / "cache"
TARGET = BASE / "build/Nova"
RT = TARGET / "runtime"
PKG = RT / "packages"
APP = RT / "app"
UP = ROOT / "src/freefall"
OUT = APP / "freefall"
VERSION = "67d375713405aab12cea4bc5eadab121d822af71"
PY = "python-3.13.17-embed-amd64.zip"
PY_SHA = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"
EXE_SHA = "b1505a9db8569e5c6e1aba9f542b2ee6a3ed99a486b2d28cbab2e93aaf421c2b"


def digest(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verified(p, sha):
    if digest(p) != sha:
        raise RuntimeError(f"Unexpected SHA256 of {p.name}")
    return p


def write(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(data, encoding="utf-8")


def keep(name):
    bits = name.split("/")
    leaf = bits[-1]
    if ".." in bits or name.startswith("/") or "\\" in name or ":" in name:
        raise ValueError("Invalid wheel member")
    if not leaf or any(
        t in bits
        for t in ("tests", "test", "__pycache__", "benchmarks", "demos", "examples", "sboms", ".github")
    ):
        return False
    if leaf in ("entry_points.txt", "RECORD", "direct_url.json") or leaf.endswith(
        (".pyc", ".exe", ".lib", ".pdb", ".h", ".hpp", ".pyi", ".bat", ".ps1", ".cmd", ".pth")
    ):
        return False
    if name == "PySide6/plugins/imageformats/qjpeg.dll":
        return True
    if bits[0] == "PySide6":
        return name in {
            "PySide6/plugins/platforms/" + n for n in ("qwindows.dll", "qoffscreen.dll", "qminimal.dll")
        } or (
            len(bits) == 2
            and leaf
            in {
                "__init__.py",
                "_config.py",
                "_git_pyside_version.py",
                "pyside6.abi3.dll",
                "QtCore.pyd",
                "QtGui.pyd",
                "QtWidgets.pyd",
                "Qt6Core.dll",
                "Qt6Gui.dll",
                "Qt6Widgets.dll",
            }
        )
    if bits[0] == "shiboken6" and leaf.endswith(".dll") and leaf != "shiboken6.abi3.dll":
        return False
    if name.startswith(
        (
            "onnxruntime/tools/",
            "onnxruntime/transformers/",
            "onnxruntime/quantization/",
            "onnxruntime/datasets/",
            "numpy/f2py/",
            "numpy/_core/include/",
        )
    ):
        return False
    if name.startswith("_sounddevice_data/") and leaf not in (
        "__init__.py",
        "libportaudio64bit.dll",
        "README.md",
    ):
        return False
    return ".data/" not in name or ".data/purelib/" in name or ".data/platlib/" in name


# CPython 3.13.17 supplies both vcruntime140 DLLs at 14.51.36247.0.
# PySide's older 14.44 pair must never replace one or both of them.
QT_RUNTIME = {
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_codecvt_ids.dll",
    "concrt140.dll",
    "vcomp140.dll",
}


def package_files():
    """Reconstruct all embedded interpreter and wheel bytes without writing to the build tree."""
    with zipfile.ZipFile(verified(CACHE / PY, PY_SHA)) as z:
        for name in z.namelist():
            if name not in ("python.cat", "python313._pth"):
                yield name, z.read(name)
    yield "python313._pth", b"python313.zip\n.\npackages\napp\nmathlib.zip\n"
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", compression=zipfile.ZIP_DEFLATED) as mathlib:
        for item in json.loads((SRC / "win-lock.json").read_text()):
            wheel = verified(CACHE / "wheels" / item["filename"], item["sha256"])
            with zipfile.ZipFile(wheel) as z:
                for n in z.namelist():
                    if n.startswith("PySide6/") and n[8:] in QT_RUNTIME:
                        yield n[8:], z.read(n)
                    if not keep(n):
                        continue
                    if n.split("/")[0] in {"sympy", "mpmath"}:
                        info = zipfile.ZipInfo(n, (2026, 12, 18, 0, 0, 0))
                        info.compress_type = zipfile.ZIP_DEFLATED
                        mathlib.writestr(info, z.read(n))
                        continue
                    target = "packages/" + re.sub("^[^/]+[.]data/(purelib|platlib)/", "", n)
                    data = z.read(n)
                    if n == "sounddevice.py":
                        code = data.decode("utf-8").replace("\r\n", "\n")
                        code = trim(
                            code,
                            "try:\n    for _libname in (",
                            "_sampleformats: ... = {",
                            """# Freefall On-Prem loads only the packaged x64 PortAudio DLL.
import _sounddevice_data
_libname = _os.path.join(next(iter(_sounddevice_data.__path__)), 'portaudio-binaries', 'libportaudio64bit.dll')
_lib = _ffi.dlopen(_libname)

""",
                        )
                        data = code.encode("utf-8")
                    if n == "onnx_asr/resolver.py":
                        code = data.decode("utf-8").replace("\r\n", "\n")
                        code = trim(
                            code,
                            "        from huggingface_hub import snapshot_download",
                            "    @staticmethod\n    def _find_file",
                            """        # Freefall On-Prem has only the pinned local model.
        raise FileNotFoundError("Speech downloads are disabled in the on-prem edition.")

""",
                        )
                        data = code.encode("utf-8")
                    yield target, data
                    if n.endswith(".dist-info/METADATA"):
                        yield target.rsplit("/", 1)[0] + "/INSTALLER", b"freefall-offline\n"
    yield "mathlib.zip", packed.getvalue()


def literal(file, key):
    assignments = [
        node
        for node in ast.parse((SRC / file).read_text(encoding="utf-8")).body
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == key for t in node.targets)
    ]
    if len(assignments) != 1:
        raise ValueError(f"Missing or duplicate input definition {key}")
    return ast.literal_eval(assignments[0].value)


SYNTHETIC_SAMPLES = {
    "minutes-en.wav": "6fa8df0dab85190df6c76f4b725697b9e25073b4fb1b1e5cc948de236ba303cd",
    "minutes-he.wav": "f00d05555d1b04c4fdfcd97c3d7144d31ec453492a2ea791c747afcb9b8f0b09",
    "minutes-mixed.wav": "9359191c1f72054f22c4e0ac22680606d9640b6bc3af26c042b306d149433f50",
    "scroll-en.wav": "6bf911720219f3e74ba547af32c379b75492ef6960f22e84323eb3e10570d188",
    "scroll-he-2.wav": "d02f10d46145542ead2185e2775562a50da15f2dcd0d06943c547e4d2e66b2d2",
    "scroll-he.wav": "84d0480ed6051c438f1ab84535653469c252b522b47e0736f61ac3d91e9d7694",
}


def reply_files():
    prompts = literal("offline/spoken_text.py", "PROMPTS")
    root = SRC / "assets/replies"
    files = [root / lang / (key + ".wav") for lang in ("en", "he") for key in sorted(prompts)]
    if not prompts or any(p.is_symlink() for p in root.rglob("*")) or set(root.rglob("*.wav")) != set(files):
        raise ValueError("Reply clips must exactly cover the approved English and Hebrew prompts")
    # Bind the text, ordered keys and both recordings. After a reviewed voice
    # re-render, run python -B stage.py --reply-digest and commit the new
    # assets/replies.sha256 only after checking both languages.
    sha = hashlib.sha256(json.dumps(prompts, sort_keys=True).encode())
    data = {}
    for path in files:
        clip = path.read_bytes()
        sha.update(hashlib.sha256(clip).digest())
        data["replies/" + path.relative_to(root).as_posix()] = clip
    return sha.hexdigest(), data


def local_files():
    digest, clips = reply_files()
    if digest != (SRC / "assets/replies.sha256").read_text(encoding="ascii").strip():
        raise ValueError("Review the changed voice assets with stage.py --reply-digest")
    yield from clips.items()
    sets = literal("offline/acceptance.py", "SETS")
    if set(sets) != {"opus", "workday", "everyday", "home"}:
        raise ValueError("Review missing or added benchmark sets")
    for name, (expected, count) in sets.items():
        src = SRC / "benchmarks" / (name + ".jsonl")
        data = src.read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(data).hexdigest() != expected or len(data.splitlines()) != count:
            raise ValueError(f"Unexpected benchmark corpus {name}")
        yield "benchmark_cases/" + src.name, data
    samples = SRC / "assets/samples"
    if set(p.name for p in samples.iterdir()) != set(SYNTHETIC_SAMPLES):
        raise ValueError("Unexpected or missing synthetic speech sample")
    for name, expected in SYNTHETIC_SAMPLES.items():
        file = samples / name
        if file.is_symlink() or not file.is_file():
            raise ValueError("Speech samples must be regular WAV files")
        data = file.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Speech sample changed: " + name)
        yield "samples/" + name, data
    for sample in ("scroll.wav", "click.wav"):
        yield sample, (ROOT / "tests/fixtures/voice-bench" / sample).read_bytes()


def stage_packages():
    if TARGET.exists():
        shutil.rmtree(TARGET)
    RT.mkdir(parents=True)
    for collection in (package_files(), local_files()):
        for name, data in collection:
            path = RT / name
            path.parent.mkdir(exist_ok=True, parents=True)
            with path.open("xb") as output:
                output.write(data)
    from inputs import ARTIFACTS, streaming
    from inputs import model as get_model

    for name in ("InstrumentSans.ttf", "Newsreader.ttf", "JetBrainsMono.ttf", "Heebo.ttf"):
        path = "fonts/" + name
        shutil.copyfile(verified(CACHE / path, ARTIFACTS[path][1]), RT / name)

    for item in streaming():
        name = item["name"]
        src = verified(CACHE / "stream" / name, item["sha256"])
        if src.stat().st_size != item["size"]:
            raise ValueError(name)
        dest = RT / "models" / "stream" / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(src, dest)
    shutil.copyfile(SRC / "stream-lock.json", RT / "stream-lock.json")
    model, _, _, metadata = get_model()
    for name, (_, size, sha) in metadata.items():
        p = verified(CACHE / "models" / model / name, sha)
        if p.stat().st_size != size:
            raise ValueError(name)
        dest = RT / "models" / model / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(p, dest)
    (TARGET / "Info").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "LICENSE", TARGET / "Info/Freefall-LICENSE.txt")
    shutil.copyfile(SRC / "win-lock.json", TARGET / "Info/windows-wheels.json")


def trim(text, begin, end, replacement=""):
    if text.count(begin) != 1:
        raise ValueError(f"Review missing or duplicate staging anchor: {begin!r}")
    a = text.index(begin)
    if text.count(end, a + len(begin)) != 1:
        raise ValueError(f"Review missing or duplicate staging boundary: {end!r}")
    b = text.index(end, a + len(begin))
    return text[:a] + replacement + text[b:]


def check_upstream(root=ROOT, version=VERSION):
    """Compare on-disk inputs including ignored/untracked additions with the pinned Git tree."""
    roots = ("clients", "src/freefall", "tests/fixtures/voice-bench")
    raw = subprocess.check_output(["git", "ls-tree", "-rz", "--full-tree", version, "--", *roots], cwd=root)
    expected = {}
    for record in raw.rstrip(b"\0").split(b"\0"):
        header, rel = record.split(b"\t", 1)
        mode, kind, oid = header.split()
        if kind != b"blob" or mode not in (b"100644", b"100755"):
            raise ValueError("Unexpected source link or submodule")
        expected[rel.decode()] = oid.decode()
    for folder in roots:
        base = root / folder
        if base.is_symlink():
            raise ValueError(f"Unexpected source link {folder}")
        for path in base.rglob("*"):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise ValueError(f"Unexpected source link {rel}")
            if path.is_dir() or (path.suffix == ".pyc" and path.parent.name == "__pycache__"):
                continue
            if rel not in expected or not path.is_file():
                raise ValueError(f"Unreviewed upstream input {rel}")
            data = path.read_bytes()
            oid = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()
            if oid != expected.pop(rel):
                raise ValueError(f"Changed upstream input {rel}")
    if expected:
        raise ValueError(f"Missing upstream input {min(expected)}")


def replace_once(data, old, new):
    if data.count(old) != 1:
        raise ValueError(f"Review upstream substitution: {old!r}")
    return data.replace(old, new, 1)


def application_files():
    check_upstream()
    # Only Freefall components used by a local authenticated Windows session.
    omit = {"__main__", "accounts", "app_status", "bench_live", "catalog", "cli", "first_model", "update"}
    all_dirs = {"act", "audio", "brain", "capture", "safety", "server", "tasks"}
    limited = {"decide": {"__init__", "local", "base"}, "providers": {"__init__", "base", "openai_compatible"}}
    for f in sorted(UP.rglob("*.py")):
        rel = f.relative_to(UP)
        folder = rel.parts[0]
        if len(rel.parts) == 1:
            if f.stem in omit:
                continue
        elif folder not in all_dirs and f.stem not in limited.get(folder, set()):
            continue
        data = f.read_text(encoding="utf-8")
        match rel.as_posix():
            case "providers/__init__.py":
                data = trim(
                    data, "VENDORS:", "def instantiate", 'VENDORS = {"openai-compatible": "onprem"}\n\n'
                )
                data = (
                    data[: data.index("def get_provider(")]
                    + """def get_provider(spec,config=None):
    if config is None or spec != config.provider or not spec.startswith("openai-compatible:"):
        raise ConfigError("Only the selected on-prem model is available.")
    return config.onprem
"""
                )
            case "providers/openai_compatible.py":
                data = '''"""Freefall Chat Completions payload builder. Transport lives in offline.gateway."""
from __future__ import annotations
from typing import Sequence
from .base import Frame, Message

''' + data[data.index("def build_payload(") : data.index("class OpenAICompatibleProvider:")]
            case "decide/__init__.py":
                data = trim(data, "DECIDERS:", "def get_decider(", 'DECIDERS = {"local": "local"}\n\n')
            case "config.py":
                data = trim(
                    data,
                    "DEFAULT_KEY_ENVS:",
                    "FREEFALL_ENVS =",
                    "DEFAULT_KEY_ENVS = {}\nDEFAULT_BASE_URLS = {}\n\n",
                )
                for key, original, updated in (
                    ("provider", "openrouter:anthropic/claude-haiku-5.5", ""),
                    ("decider", "openai:gpt-6-luna", "local"),
                    ("stt", "openai:gpt-4o-mini-transcribe", "off"),
                    ("live_provider", "gemini-live:gemini-live-1", ""),
                    ("grounder", "gemini-computer-use:gemini-3.5-flash-lite", ""),
                ):
                    data = replace_once(data, f'    {key}: str = "{original}"', f'    {key}: str = "{updated}"')
                data = trim(data, "def _checked(", "def split_spec(", "class ConfigError(ValueError): pass\n\n")
            case "audio/stt.py":
                # Speech is transcribed and reviewed in the GUI, never sent over the wire.
                data = (
                    '''"""Only the GUI may open the local microphone."""
from __future__ import annotations
import re, math
from typing import Protocol
from ..config import Config, split_spec
from .local_speech import is_local
'''
                    + data[data.index("LOCAL_VENDOR =") : data.index("def pcm_to_wav(")]
                    + data[data.index("class AudioTooLong(") : data.index("class DeepSeekTranscription:")]
                    + data[data.index("class SpeechOff(") : data.index("def make_stt(")]
                    + """def make_stt(spec, config):
    if spec != "off":
        raise SpeechOff("Only the local voice button can record audio.")
    return OffSTT()
"""
                )
                data = replace_once(data, '"en": "English",', '"en": "English", "he": "Hebrew",')
            case "audio/local_speech.py":
                data = trim(data, "def install(", "def language(")
                data = trim(
                    data,
                    "UNSUPPORTED = (",
                    "class LocalSpeechError",
                    'UNSUPPORTED = NO_RUNTIME = "Missing local speech files. Extract the full ZIP again."\n\n',
                )
                data = trim(data, '    "parakeet:v3": LocalModel(', '    "whisper:small": LocalModel(')
                data = trim(
                    data,
                    '    "whisper:turbo": LocalModel(',
                    "def is_local(",
                    '}\nDEFAULT = "whisper:small"\n\n',
                )
                data = trim(
                    data,
                    "def models_root()",
                    "def model_dir(",
                    """def models_root():
    return Path(__file__).resolve().parents[3] / "models"

""",
                )
                data = trim(data, "def other_copies()", "def python_supported(")
                data = trim(
                    data,
                    '    fix = f"Download',
                    "    if not python_supported()",
                    '    fix = "Extract the full Windows package again."\n',
                )
                data = replace_once(
                    data,
                    "if language_hint in MODELS[self.spec].languages else self.options",
                    'if language_hint and (self.spec == "whisper:small" or language_hint in MODELS[self.spec].languages) else self.options',
                )
                data = (
                    '"""Freefall CPU Whisper. Offline build with no model download functionality."""\n\n'
                    + data[data.index("from __future__") :]
                )
            case "providers/base.py":
                data = replace_once(
                    data,
                    "Re-enter the key in Settings > Models (or check the key variable for the command line).",
                    "Re-enter your internal key in Connection.",
                )
                data = replace_once(
                    data,
                    "Check your connection or proxy, then try again.",
                    "Check your internal server and local network.",
                )
            case "server/dispatch.py":
                # Preserve the verdict and ask the foreground GUI, with default refusal.
                # The native headless client never supplies the user's approval.
                data = trim(
                    data,
                    '        approved = await s.request(\n            key,\n            "confirm.request",',
                    '        await s.label("Working")\n        return approved is True',
                    """        summary = what + (" (held: " + ", ".join(sorted(self.held)) + ")" if self.held else "")
        approved = await s.cfg.onprem.review(summary, verdict.reason)
""",
                )
                anchor = "        result = await super()._turn(turn)"
                if data.count(anchor) != 1:
                    raise ValueError(
                        "Review the Nova post-input observation hook before staging this upstream version"
                    )
                data = replace_once(
                    data, anchor, "        await self.executor.s.cfg.onprem.before_turn()\n" + anchor
                )
            case "server/session.py":
                data = trim(
                    data,
                    "        from ..cli import _key_vendor",
                    "    async def start(self, text,",
                    """        if spec != self.cfg.provider:
            raise ValueError("Only the configured on-prem model is available.")

""",
                )
            case "server/__init__.py":
                # Use only Hub.websocket. No control socket or remote control entry point.
                data = trim(data, "    async def control(", "class _ProbeFilter(")
                data = data[: data.index("async def serve(")]
        compile(data, str(rel), "exec")
        yield "app/freefall/" + rel.as_posix(), data.encode("utf-8")
    for path in sorted((SRC / "offline").glob("*.py")):
        if path.is_symlink():
            raise ValueError(f"Unexpected local module link {path.name}")
        yield "app/offline/" + path.name, path.read_bytes()
    yield "start.py", (SRC / "start.py").read_bytes()


def stage_code():
    # Validate the complete input and every substitution before replacing app files.
    modules = list(application_files())
    if APP.exists():
        shutil.rmtree(APP)
    for name, data in modules:
        path = RT / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)


if __name__ == "__main__":
    if sys.argv[1:] == ["--reply-digest"]:
        print(reply_files()[0])
        sys.exit(0)
    if "--code" not in sys.argv:
        stage_packages()
    stage_code()
    print("Staged", TARGET)
