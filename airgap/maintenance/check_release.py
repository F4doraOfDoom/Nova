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


def source():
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
    rc = (APP / "launcher/app.rc").read_text()
    for key in ("FileVersion", "ProductVersion"):
        require(
            f'"{key}", "{version}"' in rc and f"{key.upper()} {version.replace('.', ',')},0" in rc,
            f"Review app.rc {key}",
        )
    require(f'version="{version}.0"' in (APP / "launcher/app.manifest").read_text(), "Review app.manifest")
    landing = (ROOT / ".github/README.md").read_text(encoding="utf-8")
    require(
        f"/releases/download/airgap-{version}/Freefall-Airgap-{version}-Windows-x64.zip" in landing,
        "Check the Windows download link on the fork landing page",
    )
    for path in sorted((APP / "docs").glob("*.txt")):
        require(version in path.read_text(), f"Missing release version in {path.name}")
    print(f"Source   airgap-{version}   upstream {upstream}   native {native}")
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


def check_model(payload, inventory, spec):
    directory, _, revision, expected = spec
    paths = {f"runtime/models/{directory}/{name}" for name in expected}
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


def check_inputs(z, base, sums, doc):
    # Load the builder's local pins only after checking the upstream commit.
    sys.path.insert(0, str(APP))
    try:
        from inputs import ARTIFACTS, model
    finally:
        sys.path.pop(0)

    pins = {name: {"url": url, "sha256": sha} for name, (url, sha) in ARTIFACTS.items()}
    require(json.loads(z.read(base + "Info/build-inputs.json")) == pins, "Build input record differs")
    entries = doc["components"]
    payload = {path: (z.getinfo(base + path).file_size, sha) for path, sha in sums.items()}
    check_model(payload, entries, model())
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
    for source_file in sorted((APP / "docs").glob("*.txt")):
        dest = source_file.name if source_file.name == "START HERE.txt" else "Info/" + source_file.name
        require(z.read(base + dest) == source_file.read_bytes(), f"Packaged instructions differ: {dest}")
    batch = (APP / "docs/Check offline.cmd").read_text(encoding="ascii").replace("\n", "\r\n")
    require(z.read(base + "Check offline.cmd") == batch.encode("ascii"), "Offline check launcher differs")


def verify_package(path, doc, raw_sbom, version, upstream, native):
    base = "Freefall/"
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
            f"On-Prem {version}\n",
            f"Upstream commit {upstream}\n",
            f"/download/{native}/",
            f"/tree/airgap-{version}/",
        ):
            require(token in text, "Check the embedded version record")
        require(
            sums["runtime/freefall-windows.exe"] == pin("stage.py", "EXE_SHA"), "Native client digest mismatch"
        )
        files = {c["name"]: c for c in doc["components"] if c["type"] == "file"}
        for name in (
            "Freefall.exe",
            "runtime/FreefallControls.exe",
            "runtime/FreefallTestPad.exe",
            "runtime/freefall-windows.exe",
        ):
            require(
                {"alg": "SHA-256", "content": sums[name]} in files[name]["hashes"],
                f"Inventory mismatch for {name}",
            )
        require(
            files["runtime/freefall-windows.exe"]["version"] == native[1:], "Inventory native version mismatch"
        )
        for file in (APP / "offline").glob("*.py"):
            require(
                z.read(base + "runtime/app/offline/" + file.name) == file.read_bytes(),
                f"Packaged {file.name} differs",
            )
        require(
            z.read(base + "runtime/start.py") == (APP / "start.py").read_bytes(), "Packaged start.py differs"
        )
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
        f"Freefall-Airgap-{version}-{part}" for part in ("Windows-x64.zip", "Qt-Sources.zip", "SBOM.cdx.json")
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
