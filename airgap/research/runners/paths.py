"""Local resources for developer replays. No downloading or writes to published results."""

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

research = Path(__file__).resolve().parents[1]
app = research.parent
fixtures = research / "fixtures"
cache = app / ".work" / "research"
results = cache / "new-results"
for root in (app, app.parent / "src"):
    if root.is_dir() and str(root) not in sys.path:
        sys.path.append(str(root))
os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
models = json.loads((research / "models.json").read_text(encoding="utf-8"))


REQUESTS_SHA = "ab0fc263a9f82842606d10d411183bafd612feed55504564ddad58ac58e92eac"
HISTORICAL_SHA = "b45cc8bf347e40929a71f4edd5c1fce8054e7bc4b03d7bd83f5219487d80479a"
MATCHER_SHA = "df55132a1956c98b0a553826f12beb85aeef19fc552f6563f431750de5fcd271"


def pinned_text(path, digest):
    data = path.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Review changed replay input " + path.name)
    return data.decode("utf-8")


def provenance(name, question, fixture, threads):
    return dict(
        replay=name,
        prompt=question,
        prompt_sha256=hashlib.sha256(question.encode("utf-8")).hexdigest(),
        fixture_sha256=fixture,
        threads=threads,
    )


def output(name):
    """Only write directly under the developer output folder."""
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("Expected an output filename")
    target = results / name
    if target.resolve() != target:
        raise ValueError("Use a local output folder without links")
    results.mkdir(parents=True, exist_ok=True)
    return target


def verify(*keys):
    """Check the exact declared files and return their paths in manifest order."""
    verified = []
    for key in keys:
        files = models[key]["files"]
        if not files:
            raise ValueError(f"{key} has metadata only")
        for name, item in files.items():
            path = cache / name
            roots = (cache.resolve(), (app / ".work/cache/local").resolve())
            if not any(path.resolve().is_relative_to(root) for root in roots) or not path.is_file():
                raise FileNotFoundError(f"Missing local research asset {name}")
            if path.stat().st_size != item["bytes"]:
                raise ValueError(f"Unexpected byte count for {name}")
            with path.open("rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != item["sha256"]:
                    raise ValueError(f"Unexpected digest for {name}")
            verified.append(path)
    return verified


def engine():
    engine_path = Path(os.environ.get("LLAMA_SERVER", ""))
    if not engine_path.is_absolute() or not engine_path.is_file():
        raise ValueError("Set LLAMA_SERVER to the absolute path to llama-server b13638")
    return engine_path


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def local_http():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirects())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", choices=sorted(models))
    for item in verify(*parser.parse_args().models):
        print(item.relative_to(cache))
