"""Compare fetched upstream source with the Nova pin. Reads Git objects, never checks out or runs candidate code."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

from check_release import APP, ROOT, pin

NATIVE = ("clients/core/", "clients/windows/", "clients/protocol/", "clients/Cargo.lock", "clients/Cargo.toml")
PYTHON = (
    "src/freefall/",
    "scripts/brain-lock",
    "pyproject.toml",
    "scripts/ci/check_msi.py",
    "tests/fixtures/voice-bench/",
)
OWNED = (".github/README.md", "AGENTS.md", "CLAUDE.md", "airgap/")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def commit(ref):
    return git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()


def paths(a, b):
    return [
        s.decode("utf-8", "replace")
        for s in git("diff", "--name-only", "--no-renames", "-z", a, b, "--").split(b"\0")
        if s
    ]


def rehearsal(sha):
    """Apply just the reviewed local diffs in a disposable folder, without extracting an arbitrary tree."""
    patches = sorted((APP / "patches").glob("*.patch"))
    if not patches:
        raise ValueError("Nova Windows patches are missing")
    with tempfile.TemporaryDirectory() as temp:
        dest = Path(temp)
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(dest.parent))
        for patch in patches:
            for rel in re.findall(r"^--- a/(.+)$", patch.read_text(), re.M):
                if not re.fullmatch(r"(?:core|windows|protocol)/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.rs", rel):
                    raise ValueError(f"Review new patch path {rel!r}")
                path = dest / rel
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(git("show", f"{sha}:clients/{rel}"))
            p = subprocess.run(
                ["git", "apply", "--no-index", "--whitespace=error", str(patch)], env=env, cwd=dest
            )
            if p.returncode:
                print(
                    f"Conflict in {patch.name}. Rebase it on reviewed upstream sources and retest both clients."
                )
                return False
            print(f"Patch applies   {patch.name}")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "candidate", nargs="?", default="upstream/main", help="A locally available commit, branch or tag"
    )
    parser.add_argument("--native", help="Optional official MSI tag to compare with the candidate")
    args = parser.parse_args()
    base = commit(pin("stage.py", "VERSION"))
    head = commit(args.candidate)
    changes = paths(base, head)
    print(f"Nova pin     {base}\nCandidate    {head}\nChanged files    {len(changes)}")
    for title, prefix in [
        ("Native client", NATIVE),
        ("Runtime and dependencies", PYTHON),
        ("Fork paths", OWNED),
    ]:
        found = [p for p in changes if p.startswith(prefix)]
        print(title, len(found))
        for name in found:
            print("  ", name)
    drift = [p for p in paths(base, "HEAD") if not p.startswith(OWNED)]
    if drift:
        print("Review fork changes outside the overlay", *drift, sep="\n  ")
    matches = True
    if args.native:
        differing = [p for p in paths(commit(args.native), head) if p.startswith(NATIVE)]
        if differing:
            print(
                f"MSI tag {args.native} differs in {len(differing)} native files. Choose a matching tag or review this mismatch."
            )
            matches = False
        else:
            print("Native files match", args.native)
    applies = rehearsal(head)
    print(
        "Also review Python staging anchors, revised dependencies and release behavior. This comparison cannot certify a release."
    )
    return 0 if applies and matches and not drift else 1


if __name__ == "__main__":
    raise SystemExit(main())
