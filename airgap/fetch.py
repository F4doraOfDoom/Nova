"""Connected build station only. Fetch and validate all inputs for disconnected assembly."""

import concurrent.futures
import json
import re
import subprocess
import sys
import time
import tomllib
import urllib.request

from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from inputs import artifacts
from stage import CACHE, ROOT, SRC, digest, verified

WHEELS = CACHE / "wheels"
WHEELS.mkdir(parents=True, exist_ok=True)
LOCK = SRC / "win-lock.json"
TAGS = list(cpython_tags((3, 13), abis=["cp313"], platforms=["win_amd64"])) + list(
    compatible_tags((3, 13), "cp313", ["win_amd64"])
)


def download(item):
    dest = CACHE / item["filename"]
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.is_file():
        tmp = dest.with_suffix(".part")
        for attempt in range(3):
            try:
                with urllib.request.urlopen(item["url"], timeout=120) as inp, tmp.open("wb") as out:
                    if not inp.geturl().startswith("https://"):
                        raise ValueError("Unexpected insecure download")
                    while chunk := inp.read(1 << 20):
                        out.write(chunk)
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        if digest(tmp) != item["sha256"]:
            tmp.unlink()
            raise ValueError("checksum mismatch for " + dest.name)
        tmp.replace(dest)
    verified(dest, item["sha256"])
    print(dest.name, flush=True)


def lock_one(spec):
    name, version = spec.split("==")
    name = canonicalize_name(name)
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30) as inp:
        data = json.load(inp)
    candidates = []
    for file in data["urls"]:
        if file["packagetype"] != "bdist_wheel" or file.get("yanked"):
            continue
        ts = parse_wheel_filename(file["filename"])[3]
        best = min([TAGS.index(tag) for tag in ts if tag in TAGS], default=1000000)
        if best < 1000000:
            candidates.append((best, file))
    if not candidates:
        raise RuntimeError("missing wheel for " + spec)
    file = min(candidates, key=lambda a: a[0])[1]
    digest = file["digests"]["sha256"]
    if name in winlock and digest not in winlock[name]:
        raise ValueError("upstream windows checksum error " + name)
    if name in other and digest not in other[name]:
        raise ValueError("upstream checksum error " + name)
    item = dict(
        name=name,
        version=version,
        url=file["url"],
        filename=file["filename"],
        sha256=digest,
        provenance="Freefall Windows lock"
        if name in winlock
        else ("Freefall speech lock" if name in other else "PyPI metadata"),
    )
    return item


def readlock(file):
    return {
        k: re.findall(r"sha256:([a-f0-9]{64})", rest)
        for k, rest in re.findall(
            r"^([a-zA-Z0-9-]+)==(.+?(?=^[a-zA-Z0-9-]+==|\Z))", file.read_text(), re.S | re.M
        )
    }


if __name__ == "__main__":
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        if "--lock" in sys.argv:
            project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
            winlock = readlock(ROOT / "scripts/brain-lock-windows.txt")
            other = readlock(ROOT / "scripts/brain-lock.txt")
            include = set(
                "httpx anyio certifi h11 httpcore idna typing-extensions websockets pillow cffi pycparser msgpack".split()
            )
            specs = (
                [s for s in project["dependencies"] if s.split("==")[0] in include]
                + project["optional-dependencies"]["voice"]
                + [s.split(";")[0] for s in project["optional-dependencies"]["local-stt"]]
            )
            specs += ["pyreadline3==3.5.4", "pyside6-essentials==6.12.1", "shiboken6==6.12.1"]
            items = sorted(pool.map(lock_one, specs), key=lambda i: i["name"])
            LOCK.write_text(json.dumps(items, indent=2) + "\n")
        else:
            items = json.loads(LOCK.read_text())
        inputs = [dict(i, filename="wheels/" + i["filename"]) for i in items]
        inputs.extend(dict(filename=p, url=u, sha256=h) for p, (u, h) in artifacts())
        list(pool.map(download, inputs))
    subprocess.run(
        ["cargo", "fetch", "--locked", "--manifest-path", str(ROOT / "clients/Cargo.toml")], check=True
    )
