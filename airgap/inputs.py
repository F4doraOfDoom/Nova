"""Other release inputs. Wheels have a separate lockfile. Rust crates are fixed by clients/Cargo.lock."""

import ast
import json
import re
from pathlib import Path

from stage import PY, PY_SHA, UP

MSI = "Freefall-windows-x64.msi"
MSI_SHA = "3d8e58fe9de50db96f83176f8855cac56ed002b3a0c885660820832f03c96da9"
MSI_MEMBER = "flsTNdVHQ3kLXMyLjucJ3OUrcrNe.E"
QT = "qtbase-everywhere-src-6.12.1.tar.xz"
PYSIDE = "pyside-setup-everywhere-src-6.12.1.tar.xz"
E5 = "https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3"
ARTIFACTS = {
    "local/read-he.onnx": (
        "https://huggingface.co/Rivok/paddleocr-hebrew/resolve/7643e3905750e310867252bc7c176c72b9895804/mobile-word/rec.onnx",
        "f4018b7f6d1a87cd09ef7184286898186036c06dd9c90edb3971dda0f0aba4f9",
    ),
    "local/alphabet-he.txt": (
        "https://huggingface.co/Rivok/paddleocr-hebrew/resolve/7643e3905750e310867252bc7c176c72b9895804/charset_v2f.txt",
        "1bdb9e6baaf155ba0661c1a0687bd84ad2bb140a912e0a7c8e5c10eb496b4766",
    ),
    "notices/PaddleHebrew-NOTICE.txt": (
        "https://huggingface.co/Rivok/paddleocr-hebrew/resolve/7643e3905750e310867252bc7c176c72b9895804/NOTICE",
        "92004ed532567128b5e574f2d032a2eb91a8c3b1df11b22661b1849d14491132",
    ),
    "notices/PaddleHebrew-LICENSE.txt": (
        "https://huggingface.co/Rivok/paddleocr-hebrew/resolve/7643e3905750e310867252bc7c176c72b9895804/LICENSE",
        "da0d7089f8a95029e024c7f09e7172220b7525244d9076dfea0b309be661fb62",
    ),
    "local/detect.onnx": (
        "https://huggingface.co/PaddlePaddle/PP-OCRv6_tiny_det_onnx/resolve/2ba1506c0380b8f0b03dd142459aac66d4421f6c/inference.onnx",
        "193bab7a04fca699a6c82e6abb5b81bdb28177f0abd4062552b04908dafb19f8",
    ),
    "local/read.onnx": (
        "https://huggingface.co/PaddlePaddle/PP-OCRv6_tiny_rec_onnx/resolve/2612ab37152ae0a677521bae4e1e3d4fb4cf7c30/inference.onnx",
        "9ef676d6ed3c88256a2d92c640c44f25b0c40947e111b14b8be8f594091563e6",
    ),
    "local/e5.onnx": (
        E5 + "/onnx/model_qint8_avx512_vnni.onnx",
        "dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88",
    ),
    "local/tokenizer.json": (
        E5 + "/tokenizer.json",
        "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39",
    ),
    "notices/E5-MIT.txt": (
        "https://raw.githubusercontent.com/microsoft/unilm/ffe664034755ad65fdc2942f78caaf4635ce5ac2/LICENSE",
        "904dc4d8749877f1dba1cda48200d2462dccbeb7c134d5e4ef6fa75e0198c8fe",
    ),
    "notices/InstrumentSans-OFL.txt": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/instrumentsans/OFL.txt",
        "9e27a72ed30eb49a08678f6a5d6ed98ec7ba5368f541637ee0683ec9134ef966",
    ),
    "fonts/InstrumentSans.ttf": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/instrumentsans/InstrumentSans%5Bwdth,wght%5D.ttf",
        "b24f1812584816958afcf22e22d08e44318c5e51651e25d2438efdde389b33b1",
    ),
    "notices/JetBrainsMono-OFL.txt": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/jetbrainsmono/OFL.txt",
        "b2fe5e8987594e9ffd1d2ca52a2f5d73eb8335243893c5d6254b5ad69269591d",
    ),
    "fonts/JetBrainsMono.ttf": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/jetbrainsmono/JetBrainsMono%5Bwght%5D.ttf",
        "48715a42ec242c21e9f02692891e147d022299a52e48d5e413e1a942193ffeda",
    ),
    "notices/Newsreader-OFL.txt": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/newsreader/OFL.txt",
        "fdfad38143ec470553cae82a1e45320bdd1b9ec70415d37bd0171051d8a4ded8",
    ),
    "fonts/Newsreader.ttf": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/newsreader/Newsreader%5Bopsz,wght%5D.ttf",
        "8a08d13f8a6c0d51be379a60af84f945f65369a67e509ee3c3bdcc421254d7c1",
    ),
    "fonts/Heebo.ttf": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/heebo/Heebo%5Bwght%5D.ttf",
        "18f930b583fa8fe6b40b2f8263b7ac6afbac07adc91a12467874e7467d3ace30",
    ),
    "notices/Heebo-OFL.txt": (
        "https://raw.githubusercontent.com/google/fonts/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/heebo/OFL.txt",
        "866747cbccae229433e946b90fcfc457b81c33ac89e593855770851354f9e6c3",
    ),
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
    "notices/Apache-2.0.txt": (
        "https://www.apache.org/licenses/LICENSE-2.0.txt",
        "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30",
    ),
    "notices/CC-BY-4.0.txt": (
        "https://creativecommons.org/licenses/by/4.0/legalcode.txt",
        "9ba9550ad48438d0836ddab3da480b3b69ffa0aac7b7878b5a0039e7ab429411",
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


def streaming():
    pins = {
        "en": "csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-21/resolve/9a65b6ea94c311ca770c2bf895b30f456a22d703",
        "he": "thewh1teagle/zipformer2-66m-streaming-he/resolve/6c07526ebfdfc71d12ed4ce6aaebe32774a2613a",
    }
    expected = {
        f"{lang}/{name}"
        for lang in pins
        for name in ("README.md", "tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx")
    }
    items = json.loads(Path(__file__).with_name("stream-lock.json").read_bytes())
    if len(items) != len(expected) or {item["name"] for item in items} != expected:
        raise ValueError("Check the local streaming speech inventory")
    for item in items:
        repo = pins[item["name"].split("/")[0]]
        if (
            not item["url"].startswith(f"https://huggingface.co/{repo}/")
            or not re.fullmatch("[0-9a-f]{64}", item["sha256"])
            or item["size"] < 1
        ):
            raise ValueError("Review the streaming model pins before building")
    return items


def artifacts():
    for item in streaming():
        yield "stream/" + item["name"], (item["url"], item["sha256"])
    yield from ARTIFACTS.items()
    name, repo, rev, files = model()
    for local, (remote, _size, sha) in files.items():
        yield f"models/{name}/{local}", (f"https://huggingface.co/{repo}/resolve/{rev}/{remote}", sha)
