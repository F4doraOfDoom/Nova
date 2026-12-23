"""Check pin consistency and verify the four release files. Offline except for --fetch-schemas."""

from __future__ import annotations

import argparse
import ast
import filecmp
import hashlib
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from zipfile import ZipFile

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
WORK = APP / ".work"
SCHEMA_REV = "52dc6af1178c975df9b4e880ed34fee682daa7de"
SCHEMAS = {
    "bom-1.6.schema.json": "18f57f7482593bad9f21b4feed09084640cbeff419d62ad5090c5ceccca5b37d",
    "jsf-0.82.schema.json": "8bae002c25e723db7ee1f26afde680ae1a2b1a8f6b4b4b0fd65dc3becb090aae",
    "spdx.schema.json": "4b345e2329f209f34e960ae2a8e7cb46a166907e6a45e94978565925dc47b359",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pin(file, key):
    for node in ast.parse((APP / file).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(getattr(n, "id", "") == key for n in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError(f"Review missing {file} pin {key}")


def builder():
    sys.path.insert(0, str(APP))
    try:
        import stage

        return stage
    finally:
        sys.path.pop(0)


def release_tag(version):
    tag = pin("inventory.py", "RELEASE_TAG")
    require(re.fullmatch("airgap-" + re.escape(version) + r"(?:-rc\.[1-9][0-9]*)?", tag), "Check release tag")
    return tag


def source():
    sys.path.insert(0, str(APP))
    try:
        from offline.matching import SAMPLES, signature

        vectors = (APP / "assets/commands.bin").read_bytes()
        require(
            vectors[:32] == signature() and len(vectors) == 32 + 384 * 4 * len(SAMPLES),
            "Catalog and E5 vector index differ. Verify with maintenance.command_index before packaging.",
        )
    finally:
        sys.path.pop(0)
    version = pin("offline/__init__.py", "VERSION")
    upstream = pin("stage.py", "VERSION")
    require(re.fullmatch(r"\d+\.\d+\.\d+", version), "Use a three-part on-prem version")
    require(re.fullmatch("[0-9a-f]{40}", upstream), "Pin the full upstream commit in stage.py")
    data = (APP / "inputs.py").read_text()
    tag = re.search(r"walidboulanouar/freefall/releases/download/(v[\d.]+)/", data)
    require(tag, "Review native release location")
    native = tag[1]
    paths = ["clients/core", "clients/windows", "clients/protocol", "clients/Cargo.toml", "clients/Cargo.lock"]
    subprocess.run(["git", "merge-base", "--is-ancestor", upstream, "HEAD"], cwd=ROOT, check=True)
    for a, b, items in [
        (native, upstream, paths),
        (
            upstream,
            None,
            [
                *paths,
                "src/freefall",
                "pyproject.toml",
                "scripts/brain-lock*.txt",
                "scripts/ci/check_msi.py",
                "app/Resources/AppIcon.icns",
                "tests/fixtures/voice-bench",
            ],
        ),
    ]:
        cmd = ["git", "diff", "--exit-code", "--stat", a] + ([b] if b else []) + ["--", *items]
        require(
            subprocess.run(cmd, cwd=ROOT).returncode == 0,
            "Source drift. Fetch tags and compare the reviewed upstream SHA, native MSI tag and local inputs.",
        )
    # git diff alone does not cover untracked or ignored inputs. Reconstruct
    # the code directly from the checked-out upstream files and checked edits.
    stage = builder()
    for _ in stage.application_files():
        pass
    for _ in stage.local_files():
        pass
    rc = (APP / "launcher/app.rc").read_text()
    for key in ("FileVersion", "ProductVersion"):
        require(
            f'"{key}", "{version}"' in rc and f"{key.upper()} {version.replace('.', ',')},0" in rc,
            f"Review app.rc {key}",
        )
    require(f'version="{version}.0"' in (APP / "launcher/app.manifest").read_text(), "Review app.manifest")
    landing = (ROOT / ".github/README.md").read_text(encoding="utf-8")
    require(
        f"/releases/download/{release_tag(version)}/Nova-{version}-Windows-x64.zip" in landing,
        "Check the Windows download link on the fork landing page",
    )
    for path in sorted((APP / "docs").glob("*.txt")):
        require(version in path.read_text(), f"Missing release version in {path.name}")
    print(f"Source   {release_tag(version)}   upstream {upstream}   native {native}")
    return version, upstream, native


def schemas(folder, fetch):
    result = []
    for name, expected in SCHEMAS.items():
        path = folder / name
        if fetch and not path.exists():
            folder.mkdir(parents=True, exist_ok=True)
            url = f"https://raw.githubusercontent.com/CycloneDX/specification/{SCHEMA_REV}/schema/{name}"
            with urllib.request.urlopen(url, timeout=30) as response:
                raw = response.read(2**20)
            require(hashlib.sha256(raw).hexdigest() == expected, f"Unexpected schema {name}")
            path.write_bytes(raw)
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == expected, f"Unexpected schema {name}")
        result.append(json.loads(raw))
    return result


def verify_sbom(doc, version, folder):
    from jsonschema import Draft7Validator
    from referencing import Registry, Resource

    documents = schemas(folder, False)
    registry = Registry().with_resources((d["$id"], Resource.from_contents(d)) for d in documents)
    schema = Draft7Validator(documents[0], registry=registry)
    first = next(schema.iter_errors(doc), None)
    require(first is None, f"Invalid CycloneDX inventory at {first.json_path}" if first else "")
    require(doc["metadata"]["component"]["version"] == version, "Inventory version mismatch")
    print(f"Inventory   {len(doc['components'])} components   CycloneDX {doc['specVersion']}")


def manifest(data):
    found = {}
    for line in data.decode("utf-8").splitlines():
        item = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        require(item and item[2] not in found, "Invalid checksum line or duplicate entry")
        found[item[2]] = item[1]
    return found


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_model(payload, inventory, spec, stream=()):
    directory, _, revision, expected = spec
    paths = {f"runtime/models/{directory}/{name}" for name in expected}
    streamed = {r["name"]: r for r in inventory if r["name"].startswith("Stream/")}
    require(
        len(streamed) == len(stream) == sum(r["name"].startswith("Stream/") for r in inventory),
        "Streaming speech inventory count",
    )
    for item in stream:
        path = "runtime/models/stream/" + item["name"]
        paths.add(path)
        rec = streamed.get("Stream/" + item["name"], {})
        require(
            payload.get(path) == (item["size"], item["sha256"])
            and rec.get("type") == "file"
            and rec.get("version") == item["url"].split("/resolve/")[1].split("/")[0]
            and rec.get("hashes") == [{"alg": "SHA-256", "content": item["sha256"]}],
            f"Streaming speech file differs: {path}",
        )
    require({p for p in payload if p.startswith("runtime/models/")} == paths, "Unexpected speech model files")
    rows = [c for c in inventory if c["name"].startswith("Whisper/")]
    files = {c["name"].removeprefix("Whisper/"): c for c in rows}
    require(len(rows) == len(expected) and files.keys() == expected.keys(), "Speech inventory file list")
    for name, (_, size, digest) in expected.items():
        record = files[name]
        require(
            payload[f"runtime/models/{directory}/{name}"] == (size, digest)
            and record["type"] == "file"
            and record["version"] == revision
            and record["hashes"] == [{"alg": "SHA-256", "content": digest}],
            f"Speech model differs from the reviewed source or inventory: {name}",
        )


# These are verified separately against asset pins, the SBOM or native checks.
SEPARATE = {
    "Nova.png",
    "galaxy.jpg",
    "stream-lock.json",
    "InstrumentSans.ttf",
    "Newsreader.ttf",
    "JetBrainsMono.ttf",
    "Heebo.ttf",
    "FreefallControls.exe",
    "FreefallTestPad.exe",
    "freefall-windows.exe",
}


def check_runtime(sums, collections):
    """Reconstruct the expected bytes, irrespective of checksums supplied by the ZIP."""
    actual = {
        name.removeprefix("runtime/"): sha
        for name, sha in sums.items()
        if name.startswith("runtime/") and not name.startswith(("runtime/models/", "runtime/brain/"))
    }
    for name in SEPARATE:
        actual.pop(name, None)
    for files in collections:
        for name, data in files:
            require(
                actual.pop(name, None) == hashlib.sha256(data).hexdigest(),
                f"Missing, duplicate or changed runtime input: {name}",
            )
    require(not actual, f"Unexpected runtime inputs: {sorted(actual)[:3]}")


def brain_files(pins):
    models = {
        "e5.onnx": ("matching", "MODEL_SHA"),
        "tokenizer.json": ("matching", "TOKEN_SHA"),
        "detect.onnx": ("sight", "DET"),
        "read.onnx": ("sight", "REC"),
        "read-he.onnx": ("sight", "HE_REC"),
        "alphabet-he.txt": ("sight", "HE_CHARS"),
    }
    brain = {}
    for name, (module, constant) in models.items():
        digest = pins["local/" + name]["sha256"]
        require(digest == pin(f"offline/{module}.py", constant), f"Runtime model pin mismatch: {name}")
        brain["runtime/brain/" + name] = digest
    for item in ("commands.bin", "alphabet.txt"):
        brain["runtime/brain/" + item] = hash_file(APP / "assets" / item)
    require(brain["runtime/brain/alphabet.txt"] == pin("offline/sight.py", "LETTERS"), "OCR alphabet mismatch")
    return brain


def check_inputs(z, base, sums, doc):
    # Load the builder's local pins only after checking the upstream commit.
    sys.path.insert(0, str(APP))
    try:
        from inputs import ARTIFACTS, model, streaming
    finally:
        sys.path.pop(0)

    pins = {name: {"url": url, "sha256": sha} for name, (url, sha) in ARTIFACTS.items()}
    require(json.loads(z.read(base + "Info/build-inputs.json")) == pins, "Build input record differs")
    entries = doc["components"]
    for name in ("InstrumentSans", "Newsreader", "JetBrainsMono", "Heebo"):
        sha = pins["fonts/" + name + ".ttf"]["sha256"]
        matches = [r for r in entries if r["name"] == "Font/" + name]
        require(
            sums.get("runtime/" + name + ".ttf") == sha
            and len(matches) == 1
            and matches[0]["hashes"] == [{"alg": "SHA-256", "content": sha}],
            "Font pin mismatch",
        )
    payload = {path: (z.getinfo(base + path).file_size, sha) for path, sha in sums.items()}
    check_model(payload, entries, model(), streaming())
    brain = brain_files(pins)
    require(
        {k: v for k, v in sums.items() if k.startswith("runtime/brain/")} == brain,
        "Local inference inputs changed",
    )
    brain_records = [c for c in entries if c["name"].startswith("runtime/brain/")]
    require(len(brain_records) == len(brain), "Missing or duplicate brain inventory records")
    for name, digest in brain.items():
        require(
            any(
                c["name"] == name
                and c["type"] == "file"
                and c["hashes"] == [{"alg": "SHA-256", "content": digest}]
                for c in brain_records
            ),
            f"Model missing from inventory: {name}",
        )
    stage = builder()
    check_runtime(sums, (stage.package_files(), stage.application_files(), stage.local_files()))
    for name, rec in pins.items():
        if name.startswith("notices/"):
            require(sums.get("Info/Licenses/" + name.split("/")[1]) == rec["sha256"], f"Notice changed: {name}")
    require(sums.get("Info/Freefall-LICENSE.txt") == hash_file(ROOT / "LICENSE"), "Freefall license changed")
    for component, archive in (
        ("CPython Windows embeddable", stage.PY),
        ("Qt Base", pin("inputs.py", "QT")),
        ("Qt for Python", pin("inputs.py", "PYSIDE")),
    ):
        records = [c for c in entries if c["name"] == component]
        require(
            len(records) == 1
            and records[0]["hashes"] == [{"alg": "SHA-256", "content": pins[archive]["sha256"]}],
            f"Unpinned source inventory: {component}",
        )
    require(not any("ggml-rpc" in n or "llama-server" in n for n in sums), "Unexpected network backend")
    require(
        z.read(base + "runtime/stream-lock.json") == (APP / "stream-lock.json").read_bytes(),
        "Streaming speech lock differs",
    )
    for src, out in (("Nova-128.png", "Nova.png"), ("galaxy.jpg", "galaxy.jpg")):
        require(
            z.read(base + "runtime/" + out) == (APP / "assets" / src).read_bytes(),
            "Artwork differs from source",
        )
    wheels = json.loads((APP / "win-lock.json").read_bytes())
    records = [c for c in entries if c.get("purl", "").startswith("pkg:pypi/")]
    expected = {f"pkg:pypi/{w['name']}@{w['version']}": w for w in wheels}
    require(len(records) == len(expected) == len(wheels), "Wheel count differs from the lock")
    require({c["purl"] for c in records} == expected.keys(), "Wheel inventory differs from the lock")
    for record in records:
        wheel = expected[record["purl"]]
        require(
            record["version"] == wheel["version"]
            and record["name"] == wheel["name"]
            and record["hashes"] == [{"alg": "SHA-256", "content": wheel["sha256"]}],
            f"Wheel inventory mismatch for {wheel['name']}",
        )
    require(
        z.read(base + "Info/Windows practice.html") == (APP / "docs/Windows practice.html").read_bytes(),
        "Windows practice page differs from source",
    )
    for source_file in sorted((APP / "docs").glob("*.txt")):
        dest = source_file.name if source_file.name == "START HERE.txt" else "Info/" + source_file.name
        require(z.read(base + dest) == source_file.read_bytes(), f"Packaged instructions differ: {dest}")
    batch = (APP / "docs/Check offline.cmd").read_text(encoding="ascii").replace("\n", "\r\n")
    require(z.read(base + "Check offline.cmd") == batch.encode("ascii"), "Offline check launcher differs")


def verify_package(path, doc, raw_sbom, version, upstream, native):
    base = "Nova/"
    index = "Info/files.sha256"
    with ZipFile(path) as z:
        names = z.namelist()
        require(len({n.casefold() for n in names}) == len(names), "Duplicate Windows filename")
        sums = manifest(z.read(base + index))
        require(
            index not in sums and set(names) == {base + n for n in [*sums, index]},
            "Incomplete payload manifest",
        )
        for name, expected in sums.items():
            require(not re.search(r"(^|/)(\.{0,2})(/|$)|[:\\]", name), "Unsafe file path in payload")
            if name == "runtime/packages/certifi/cacert.pem":
                data = z.read(base + name)
                labels = set(re.findall(rb"-----BEGIN (.*?)-----", data))
                require(labels == {b"CERTIFICATE"}, "Unexpected data in the CA bundle")
            else:
                require(
                    not name.lower().endswith((".key", ".pfx", ".log", ".pem", ".env", ".pyc")),
                    f"Review unexpected file {name}",
                )
            with z.open(base + name) as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == expected, f"Payload changed: {name}")
        require(
            z.read(base + "Info/components.cdx.json") == raw_sbom, "External and embedded inventories differ"
        )
        require(
            z.read(base + "Info/windows-wheels.json") == (APP / "win-lock.json").read_bytes(),
            "Wheel lock mismatch",
        )
        check_inputs(z, base, sums, doc)
        text = z.read(base + "Info/Version.txt").decode()
        for token in (
            f"Nova {version}\n",
            f"Upstream commit {upstream}\n",
            f"/download/{native}/",
            f"/tree/{release_tag(version)}/",
        ):
            require(token in text, "Check the embedded version record")
        require(
            sums["runtime/freefall-windows.exe"] != pin("stage.py", "EXE_SHA"),
            "Unmodified reference client packaged instead of the Nova build",
        )
        files = {c["name"]: c for c in doc["components"] if c["type"] == "file"}
        for name in (
            "Nova.exe",
            "runtime/FreefallControls.exe",
            "runtime/FreefallTestPad.exe",
            "runtime/freefall-windows.exe",
        ):
            require(
                {"alg": "SHA-256", "content": sums[name]} in files[name]["hashes"],
                f"Inventory mismatch for {name}",
            )
        require(
            files["runtime/freefall-windows.exe"]["version"] == version, "Inventory native version mismatch"
        )
        for name in ("FreefallControls.exe", "freefall-windows.exe"):
            binary = z.read(base + "runtime/" + name)
            for marker in (b"nova_focus_changed", b"nova-checked-button", b"NOVA_FOREGROUND"):
                require(marker in binary, "Missing guarded client input in " + name)
        print(f"Payload   {len(sums)} verified files")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=WORK / "out")
    parser.add_argument("--schema-dir", type=Path, default=WORK / "schemas")
    parser.add_argument(
        "--compare", type=Path, help="Also compare all four assets to a second directory byte for byte"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--fetch-schemas", action="store_true", help="Connected builder only. Cache schema files and exit."
    )
    group.add_argument(
        "--source-only", action="store_true", help="Check pins and native source alignment before assembly"
    )
    args = parser.parse_args()
    if args.fetch_schemas:
        schemas(args.schema_dir, True)
        print("Schema hashes verified.")
        return
    version, upstream, native = source()
    if args.source_only:
        return
    folder = args.directory
    program, qt, sbom = [
        f"Nova-{version}-{part}" for part in ("Windows-x64.zip", "Qt-Sources.zip", "SBOM.cdx.json")
    ]
    sums = manifest((folder / "SHA256SUMS.txt").read_bytes())
    require(set(sums) == {program, qt, sbom}, "Expected exactly three versioned entries in SHA256SUMS.txt")
    for name, expected in sums.items():
        require(hash_file(folder / name) == expected, f"Incorrect digest for {name}")
        print(expected, name)
    doc = (folder / sbom).read_bytes()
    inventory = json.loads(doc)
    verify_sbom(inventory, version, args.schema_dir)
    verify_package(folder / program, inventory, doc, version, upstream, native)
    with ZipFile(folder / qt) as z:
        archives = [pin("inputs.py", k) for k in ("QT", "PYSIDE")]
        require(sorted(z.namelist()) == sorted(archives), "Review Qt source contents")
        components = {c["name"]: c for c in inventory["components"]}
        for source_name, component in zip(archives, ("Qt Base", "Qt for Python"), strict=True):
            with z.open(source_name) as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            require(
                {"alg": "SHA-256", "content": digest} in components[component]["hashes"], "Qt source mismatch"
            )
    if args.compare:
        for name in [*sums, "SHA256SUMS.txt"]:
            require(
                filecmp.cmp(folder / name, args.compare / name, shallow=False),
                f"Downloaded file differs: {name}",
            )
        print("All four assets are byte-for-byte identical.")
    print("PASS   Release assets verified. Run the independent desktop and network checks next.")


if __name__ == "__main__":
    main()
