"""Component inventory and redistributable notices for the exact staged application."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tarfile
import tomllib
from html.parser import HTMLParser
from pathlib import Path

from inputs import ARTIFACTS, MSI, PYSIDE, QT, model, streaming
from offline import VERSION as RELEASE
from stage import CACHE, PY, ROOT, SRC, TARGET, VERSION, digest, verified, write

INFO = TARGET / "Info"
LICENSES = INFO / "Licenses"
FORK = "https://github.com/F4doraOfDoom/Nova"
RELEASE_TAG = "airgap-1.1.0-rc.1"
SOURCE = "https://github.com/walidboulanouar/freefall"
TRIPLE = "x86_64-pc-windows-gnu"


class Plain(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out = []

    def handle_data(self, text):
        self.out.append(text)

    def handle_endtag(self, tag):
        if tag in {"h1", "h2", "h3", "p", "pre", "div", "li", "br", "tr"}:
            self.out.append("\n")


def component(kind, name, version, source="", sha="", purl=""):
    data = {"type": kind, "name": name, "version": str(version)}
    if source:
        data["externalReferences"] = [{"type": "distribution", "url": source}]
    if sha:
        data["hashes"] = [{"alg": "SHA-256", "content": sha}]
    if purl:
        data["purl"] = purl
    return data


def rust_parts():
    cmd = ["--manifest-path", str(ROOT / "clients/Cargo.toml"), "--locked", "--offline"]
    meta = json.loads(
        subprocess.check_output(
            ["cargo", "metadata", *cmd, "--format-version", "1", "--filter-platform", TRIPLE]
        )
    )
    packages = {(p["name"], p["version"]): p for p in meta["packages"]}
    lock = tomllib.loads((ROOT / "clients/Cargo.lock").read_text(encoding="utf-8"))
    sources = {(p["name"], p["version"]): p.get("checksum") for p in lock["package"]}
    tree = subprocess.check_output(
        [
            "cargo",
            "tree",
            *cmd,
            "-p",
            "freefall-windows",
            "--target",
            TRIPLE,
            "--edges",
            "normal,build",
            "--prefix",
            "none",
            "--format",
            "{p}",
        ],
        text=True,
    )
    ids = sorted(set(re.findall(r"^([A-Za-z0-9_-]+) v([^\s]+)", tree, flags=re.M)))
    if not ids or ("freefall-windows", "0.3.0") not in ids:
        raise RuntimeError("Review the updated Windows client and its matching release.")
    for name, v in ids:
        p = packages[(name, v)]
        if not p["source"]:
            yield component("library", name, v, SOURCE + "/tree/" + VERSION + "/clients")
            continue
        base = Path(p["manifest_path"]).parent
        files = [
            f
            for f in base.iterdir()
            if f.is_file() and f.name.upper().startswith(("COPYING", "LICENSE", "UNLICENSE", "NOTICE"))
        ]
        if not files:
            raise ValueError("Missing Rust notices for " + name)
        yield component(
            "library",
            name,
            v,
            "https://crates.io/crates/" + name + "/" + v,
            sources[(name, v)],
            f"pkg:cargo/{name}@{v}",
        )
        for f in sorted(files):
            dest = LICENSES / "Rust" / (name + "-" + v) / f.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(f, dest)
    rust = Path(subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()) / "share/doc/rust"
    plain = Plain()
    plain.feed((rust / "COPYRIGHT-library.html").read_text(encoding="utf-8"))
    write(LICENSES / "Rust-library.txt", "".join(plain.out))
    for name in ("Apache-2.0.txt", "MIT.txt", "LLVM-exception.txt"):
        shutil.copyfile(rust / "licenses" / name, LICENSES / ("Rust-" + name))


def prepare():
    LICENSES.mkdir(parents=True, exist_ok=True)
    for key, (_url, sha) in ARTIFACTS.items():
        path = verified(CACHE / key, sha)
        if key.startswith("notices/"):
            shutil.copyfile(path, LICENSES / path.name)
    with tarfile.open(CACHE / QT, "r:xz") as src:
        for name in ("LGPL-3.0-only.txt", "GPL-3.0-only.txt"):
            data = src.extractfile(QT.removesuffix(".tar.xz") + "/LICENSES/" + name)
            (LICENSES / name).write_bytes(data.read())
    entries = [
        component("application", "Freefall", VERSION, SOURCE + "/tree/" + VERSION),
        component("application", "CPython Windows embeddable", "3.13.17", *ARTIFACTS[PY]),
        component("framework", "Qt Base", "6.12.1", *ARTIFACTS[QT]),
        component("framework", "Qt for Python", "6.12.1", *ARTIFACTS[PYSIDE]),
    ]
    wheel_list = json.loads((SRC / "win-lock.json").read_text(encoding="utf-8"))
    for wheel in wheel_list:
        n, v = wheel["name"], wheel["version"]
        entries.append(component("library", n, v, wheel["url"], wheel["sha256"], f"pkg:pypi/{n}@{v}"))
    entries.extend(rust_parts())
    for font in ("InstrumentSans", "Newsreader", "JetBrainsMono", "Heebo"):
        url, sha = ARTIFACTS["fonts/" + font + ".ttf"]
        entries.append(component("file", "Font/" + font, url.split("/fonts/")[1].split("/")[0], url, sha))
    for item in ("e5.onnx", "tokenizer.json", "detect.onnx", "read.onnx", "read-he.onnx", "alphabet-he.txt"):
        url, sha = ARTIFACTS["local/" + item]
        entries.append(
            component("file", "runtime/brain/" + item, url.split("/resolve/")[1].split("/")[0], url, sha)
        )
    for item in ("commands.bin", "alphabet.txt"):
        entries.append(
            component("file", "runtime/brain/" + item, RELEASE, "", digest(TARGET / "runtime/brain" / item))
        )
    for item in streaming():
        entries.append(
            component(
                "file",
                "Stream/" + item["name"],
                item["url"].split("/resolve/")[1].split("/")[0],
                item["url"],
                item["sha256"],
            )
        )
    name, repo, revision, files = model()
    for local, (remote, _size, sha) in sorted(files.items()):
        entries.append(
            component(
                "file",
                "Whisper/" + local,
                revision,
                f"https://huggingface.co/{repo}/resolve/{revision}/{remote}",
                sha,
            )
        )
    for file, version in (
        ("Nova.exe", RELEASE),
        ("runtime/freefall-windows.exe", RELEASE),
        ("runtime/FreefallControls.exe", RELEASE),
        ("runtime/FreefallTestPad.exe", RELEASE),
    ):
        entries.append(component("file", file, version, "", digest(TARGET / file)))
    doc = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {
            "component": component("application", "Nova", RELEASE, FORK + "/releases/tag/" + RELEASE_TAG)
        },
        "components": entries,
    }
    write(INFO / "components.cdx.json", json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    records = {key: {"url": url, "sha256": sha} for key, (url, sha) in ARTIFACTS.items()}
    write(INFO / "build-inputs.json", json.dumps(records, indent=2) + "\n")
    (INFO / "Windows practice.html").write_bytes((SRC / "docs/Windows practice.html").read_bytes())
    for path in sorted((SRC / "docs").glob("*.txt")):
        dest = TARGET / path.name if path.name == "START HERE.txt" else INFO / path.name
        write(dest, path.read_text(encoding="utf-8"))
    (TARGET / "Check offline.cmd").write_bytes(
        (SRC / "docs/Check offline.cmd").read_text(encoding="ascii").replace("\n", "\r\n").encode("ascii")
    )
    write(
        INFO / "Version.txt",
        f"Nova {RELEASE}\nUpstream commit {VERSION}\nBoth Windows clients rebuilt with the Nova input patch\nReference MSI {ARTIFACTS[MSI][0]}\n{FORK}/tree/{RELEASE_TAG}/airgap\n",
    )
