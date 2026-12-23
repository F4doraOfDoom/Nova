"""Install the CPU command matcher and screen text reader. Neither requires a model server."""

import shutil

from inputs import ARTIFACTS
from stage import CACHE, RT, SRC, verified


def build():
    brain = RT / "brain"
    brain.mkdir(exist_ok=True)

    def item(name):
        return verified(CACHE / "local" / name, ARTIFACTS["local/" + name][1])

    for name in ("e5.onnx", "tokenizer.json", "detect.onnx", "read.onnx", "read-he.onnx", "alphabet-he.txt"):
        shutil.copyfile(item(name), brain / name)
    for asset in ("commands.bin", "alphabet.txt"):
        shutil.copyfile(SRC / "assets" / asset, brain / asset)
