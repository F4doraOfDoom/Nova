"""Assemble a self-contained x64 runtime from a local verified cache, offline."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import zipfile
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
BASE = SRC / ".work"
CACHE = BASE / "cache"
TARGET = BASE / "build/Freefall"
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


def stage_packages():
    if TARGET.exists():
        shutil.rmtree(TARGET)
    RT.mkdir(parents=True)
    with zipfile.ZipFile(verified(CACHE / PY, PY_SHA)) as z:
        z.extractall(RT)
    (RT / "python.cat").unlink(missing_ok=True)  # upstream catalog describes the original _pth only
    write(RT / "python313._pth", "python313.zip\n.\npackages\napp\nmathlib.zip\n")
    shutil.copyfile(verified(CACHE / "freefall-windows.exe", EXE_SHA), RT / "freefall-windows.exe")
    with zipfile.ZipFile(RT / "mathlib.zip", "w", compression=zipfile.ZIP_DEFLATED) as mathlib:
        for item in json.loads((SRC / "win-lock.json").read_text()):
            wheel = verified(CACHE / "wheels" / item["filename"], item["sha256"])
            with zipfile.ZipFile(wheel) as z:
                for n in z.namelist():
                    if (
                        n.startswith("PySide6/")
                        and "/" not in n[8:]
                        and re.fullmatch(r"(msvcp140[^/]*|concrt140|vcomp140|vcruntime140_1?)\.dll", n[8:])
                    ):
                        # App-local MSVC runtime used by Qt, NumPy and ONNX Runtime.
                        (RT / n[8:]).write_bytes(z.read(n))
                    if not keep(n):
                        continue
                    if n.split("/")[0] in {"sympy", "mpmath"}:
                        info = zipfile.ZipInfo(n, (2026, 12, 18, 0, 0, 0))
                        info.compress_type = zipfile.ZIP_DEFLATED
                        mathlib.writestr(info, z.read(n))
                        continue
                    target = PKG / re.sub("^[^/]+[.]data/(purelib|platlib)/", "", n)
                    target.parent.mkdir(exist_ok=True, parents=True)
                    data = z.read(n)
                    if n == "sounddevice.py":
                        code = data.decode("utf-8").replace("\r\n", "\n")
                        code = trim(
                            code,
                            "try:\n    for _libname in (",
                            "_sampleformats:",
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
                    target.write_bytes(data)
                    if n.endswith(".dist-info/METADATA"):
                        write(target.with_name("INSTALLER"), "freefall-offline\n")
    from inputs import model as get_model

    model, _, _, metadata = get_model()
    for name, (_, size, sha) in metadata.items():
        p = verified(CACHE / "models" / model / name, sha)
        if p.stat().st_size != size:
            raise ValueError(name)
        dest = RT / "models" / model / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(p, dest)
    for sample in ["scroll", "click"]:
        shutil.copyfile(ROOT / "tests/fixtures/voice-bench" / f"{sample}.wav", RT / f"{sample}.wav")
    (TARGET / "Info").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "LICENSE", TARGET / "Info/Freefall-LICENSE.txt")
    shutil.copyfile(SRC / "win-lock.json", TARGET / "Info/windows-wheels.json")


def trim(text, begin, end, replacement=""):
    a = text.index(begin)
    b = text.index(end, a + len(begin))
    return text[:a] + replacement + text[b:]


def stage_code():
    if APP.exists():
        shutil.rmtree(APP)
    OUT.mkdir(exist_ok=True, parents=True)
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
                data = (
                    data.replace(
                        'provider: str = "openrouter:anthropic/claude-haiku-5.5"', 'provider: str = ""'
                    )
                    .replace('decider: str = "openai:gpt-6-luna"', 'decider: str = "local"')
                    .replace('stt: str = "openai:gpt-4o-mini-transcribe"', 'stt: str = "off"')
                    .replace('live_provider: str = "gemini-live:gemini-live-1"', 'live_provider: str = ""')
                    .replace(
                        'grounder: str = "gemini-computer-use:gemini-3.5-flash-lite"', 'grounder: str = ""'
                    )
                )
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
                data = data.replace('"en": "English",', '"en": "English", "he": "Hebrew",')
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
                data = data.replace(
                    "if language_hint in MODELS[self.spec].languages else self.options",
                    'if language_hint and (self.spec == "whisper:small" or language_hint in MODELS[self.spec].languages) else self.options',
                )
                data = (
                    '"""Freefall CPU Whisper. Offline build with no model download functionality."""\n\n'
                    + data[data.index("from __future__") :]
                )
            case "providers/base.py":
                data = data.replace(
                    "Re-enter the key in Settings > Models (or check the key variable for the command line).",
                    "Re-enter your internal key in Connection.",
                )
                data = data.replace(
                    "Check your connection or proxy, then try again.",
                    "Check your internal server and local network.",
                )
            case "server/dispatch.py":
                # Preserve the verdict and ask the foreground GUI, with default refusal.
                # The native headless client never supplies the user's approval.
                data = trim(
                    data,
                    '        approved = await s.request(\n            key,\n            "confirm.request",',
                    '        await s.label("Working")',
                    """        summary = what + (" (held: " + ", ".join(sorted(self.held)) + ")" if self.held else "")
        approved = await s.cfg.onprem.review(summary, verdict.reason)
""",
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
        write(OUT / rel, data)
    shutil.copytree(SRC / "offline", APP / "offline", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    if (SRC / "start.py").exists():
        shutil.copyfile(SRC / "start.py", RT / "start.py")


if __name__ == "__main__":
    if "--code" not in sys.argv:
        stage_packages()
    stage_code()
    print("Staged", TARGET)
