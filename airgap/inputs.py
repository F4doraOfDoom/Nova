"""Other release inputs. Wheels have a separate lockfile. Rust crates are fixed by clients/Cargo.lock."""

import ast

from stage import PY, PY_SHA, UP

MSI = "Freefall-windows-x64.msi"
MSI_SHA = "3d8e58fe9de50db96f83176f8855cac56ed002b3a0c885660820832f03c96da9"
MSI_MEMBER = "flsTNdVHQ3kLXMyLjucJ3OUrcrNe.E"
QT = "qtbase-everywhere-src-6.12.1.tar.xz"
PYSIDE = "pyside-setup-everywhere-src-6.12.1.tar.xz"
ARTIFACTS = {
    MSI: (f"https://github.com/walidboulanouar/freefall/releases/download/v0.3.0/{MSI}", MSI_SHA),
    PY: (f"https://www.python.org/ftp/python/3.13.17/{PY}", PY_SHA),
    QT: (
        f"https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/{QT}",
        "cd837bb9fd631e20439a04eaa0c2f252f19ad92fdf5adf10229d0fbc2fab2d53",
    ),
    PYSIDE: (
        f"https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/{PYSIDE}",
        "0aa1cc6fccad1a3d326c01a793597d2c7cc9c81a9da2c2dd37e5d0bab04f2300",
    ),
    "notices/LLVM-LICENSE.txt": (
        "https://raw.githubusercontent.com/llvm/llvm-project/llvmorg-23.1.8/llvm/LICENSE.TXT",
        "8d85c1057d742e597985c7d4e6320b015a9139385cff4cbae06ffc0ebe89afee",
    ),
    "notices/MinGW-runtime-LICENSE.txt": (
        "https://raw.githubusercontent.com/mingw-w64/mingw-w64/6163d8d39cb3b36e6fd4e2dd95cd80745140f0af/COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt",
        "1db8da07b436c68833c0673ffee3d9fcb2526047f3820b81661865dfedc79a1f",
    ),
    "notices/PortAudio-LICENSE.txt": (
        "https://raw.githubusercontent.com/PortAudio/portaudio/master/LICENSE.txt",
        "ec52a1952d701f94e5135719a47376da4ee0b4a0201f1cafb49f61db6480ac3d",
    ),
    "notices/Whisper-LICENSE.txt": (
        "https://raw.githubusercontent.com/openai/whisper/main/LICENSE",
        "b5d65a59060e68c4ff940e1eddfa6f94b2d68fdf58ed7f4dd57721c997e35e9d",
    ),
    "notices/openssl-LICENSE.txt": (
        "https://raw.githubusercontent.com/openssl/openssl/openssl-3.0/LICENSE.txt",
        "7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a",
    ),
}


def model():
    m = "whisper-small-quantized"
    node = next(
        n
        for n in ast.walk(ast.parse((UP / "audio/local_speech.py").read_text(encoding="utf-8")))
        if isinstance(n, ast.Call) and n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == m
    )
    _, repo, revision, files = map(ast.literal_eval, node.args[:4])
    if repo != "onnx-community/whisper-small" or revision != "36050c46d777d46dc4b5f43f6d90574fc38f8732":
        raise ValueError("Review the new upstream model revision before packaging it.")
    return m, repo, revision, files


def artifacts():
    yield from ARTIFACTS.items()
    name, repo, rev, files = model()
    for local, (remote, _size, sha) in files.items():
        yield f"models/{name}/{local}", (f"https://huggingface.co/{repo}/resolve/{rev}/{remote}", sha)
