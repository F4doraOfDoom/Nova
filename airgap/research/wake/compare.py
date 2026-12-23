"""Check completeness and identical input audio, then list every changed event."""

import json
import sys
from pathlib import Path
from cohort import cases


def read(path, manifest):
    rows = [json.loads(s) for s in Path(path).read_text(encoding="utf8").splitlines()]
    if len(rows) != len(manifest):
        raise ValueError("Missing or extra trials")
    for row, spec in zip(rows, manifest, strict=True):
        if not all(row[k] == v for k, v in spec.items()):
            raise ValueError("Input labels changed")
        if row["meta"] != rows[0]["meta"]:
            raise ValueError("Mixed runner metadata")
    return rows


def main():
    cohort, before, after = sys.argv[1:]
    spec = cases(cohort)
    a, b = read(before, spec), read(after, spec)
    for x, y in zip(a, b, strict=True):
        if (x["pcm"], x["seconds"]) != (y["pcm"], y["seconds"]):
            raise ValueError(f"Waveform changed for {x['id']}")
    print(len(spec), "matching input hashes")
    for key in ("auto", "single"):
        changed = [x["id"] for x, y in zip(a, b, strict=True) if x[key] != y[key]]
        print(key, "changed", len(changed), "events at trial IDs", changed)


if __name__ == "__main__":
    main()
