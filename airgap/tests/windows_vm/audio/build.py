"""Build the host-only D-Bus listener and its standalone control test."""

import argparse
import os
import shlex
import subprocess
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--glib-prefix", type=Path, help="GLib prefix for builds without pkg-config")
    args = parser.parse_args()
    base = Path(__file__).resolve().parent
    cc = [os.environ.get("CC", "cc"), "-Wall", "-O2"]
    if args.glib_prefix:
        prefix = args.glib_prefix.resolve()
        flags = [
            f"-I{prefix}/include/glib-2.0",
            f"-I{prefix}/include/gio-unix-2.0",
            f"-I{prefix}/lib/glib-2.0/include",
            f"-L{prefix}/lib",
            "-lgio-2.0",
            "-lgobject-2.0",
            "-lglib-2.0",
        ]
    else:
        flags = shlex.split(
            subprocess.check_output(["pkg-config", "--cflags", "--libs", "gio-unix-2.0"], text=True)
        )
    args.output.mkdir(mode=0o700, parents=True, exist_ok=True)
    for name in ("listener", "guard_server"):
        subprocess.run([*cc, base / f"{name}.c", *flags, "-o", args.output / name], check=True)


if __name__ == "__main__":
    main()
