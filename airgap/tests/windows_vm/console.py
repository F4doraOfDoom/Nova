"""Small QMP client. Input is limited to starting a pinned lab CD in a networkless guest."""

import argparse
import contextlib
import json
import os
import re
import socket
import stat
import struct
import time
from pathlib import Path

from media import KEYS, sha256, verifiers


def check(ok, message):
    if not ok:
        raise RuntimeError(message)
    return ok


def private():
    root = Path.cwd()
    check(
        root.stat().st_uid == os.getuid() and not root.stat().st_mode & 0o077,
        "Run inside your own private disposable lab directory.",
    )
    sock = Path("vm.sock").lstat()
    check(sock.st_uid == os.getuid() and stat.S_ISSOCK(sock.st_mode), "Wrong QMP socket.")


def kit_info(iso):
    check(re.fullmatch(r"[a-z0-9_-]{1,48}\.iso", iso), "Use the local test CD basename.")
    cd = Path(iso)
    sidecar = cd.with_suffix(".json")
    check(all(p.is_file() and not p.is_symlink() for p in (cd, sidecar)), "Missing kit or descriptor.")
    kit = json.loads(sidecar.read_bytes())
    check(sha256(cd) == kit["iso"], "The CD changed. Rebuild it from the pinned release.")
    files = kit.get("files")
    check(
        isinstance(files, dict)
        and set(files) == set(KEYS)
        and all(isinstance(pin, str) and re.fullmatch("[0-9a-f]{64}", pin) for pin in files.values()),
        "Missing or invalid extracted-file checks.",
    )
    expected = verifiers(kit["run"], kit["zip"], kit.get("matrix"))
    check(kit["verifiers"] == expected, "Verifier changed. Generate a fresh CD.")
    return kit


class Lab:
    def __init__(self):
        private()
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(20)
        self.sock.connect("vm.sock")
        self.reader = self.sock.makefile("rb")
        self.sequence = 0
        check("QMP" in self.read(), "Missing QMP greeting.")
        self.call("qmp_capabilities")
        self.verify()

    def read(self):
        line = self.reader.readline(1024 * 1024)
        check(line.endswith(b"\n"), "Truncated QMP reply.")
        return json.loads(line)

    def call(self, method, **args):
        self.sequence += 1
        req = dict(id=self.sequence, execute=method, arguments=args)
        self.sock.sendall(json.dumps(req).encode() + b"\r\n")
        for _ in range(64):
            msg = self.read()
            if "event" in msg:
                continue
            check(msg.get("id") == self.sequence and "return" in msg, f"QMP refused {method}.")
            return msg["return"]
        raise RuntimeError("No QMP response.")

    def verify(self):
        check(self.call("query-name") == {"name": "Nova-Win11-Eval"}, "Wrong virtual machine.")
        check(self.call("query-status")["running"], "The guest is stopped.")
        opts = self.call("query-display-options")
        check(
            opts.get("type") == "dbus" and opts.get("p2p") and opts.get("audiodev") == "aud",
            "Expected private D-Bus display and audio.",
        )
        check(
            not self.call("human-monitor-command", **{"command-line": "info network"}).strip(),
            "Guest has networking. Do not run confirmation audio.",
        )
        check(
            any(x["device"] == "kit" and x.get("qdev") == "kitdev" for x in self.call("query-block")),
            "Missing QA optical drive.",
        )

    def close(self):
        self.reader.close()
        self.sock.close()

    def screenshot(self, destination):
        p = Path(destination)
        check(
            re.fullmatch(r"(?:[a-z0-9_-]{1,48}/)?[a-z0-9_-]{1,64}\.png", str(p))
            and p.parent.is_dir()
            and not p.parent.is_symlink()
            and not os.path.lexists(p),
            "Choose a fresh, private capture path.",
        )
        self.call("screendump", filename=str(p), format="png")
        with p.open("rb") as capture:
            check(capture.read(16) == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "Bad QEMU image.")
            return struct.unpack(">II", capture.read(8))

    def insert(self, iso):
        check(re.fullmatch(r"[a-z0-9_-]{1,48}\.iso", iso), "Expected a local kit.")
        self.verify()
        self.call(
            "blockdev-change-medium", id="kitdev", filename=iso, format="raw", **{"read-only-mode": "read-only"}
        )
        disk = next(x for x in self.call("query-block") if x["device"] == "kit")
        check(
            disk["inserted"]["ro"] and Path(disk["inserted"]["file"]).resolve() == Path(iso).resolve(),
            "Wrong or writable CD.",
        )

    def start(self, *, emulated=False):
        # Local, isolated US-English lab only. No paste, no clipboard, no host input.
        self.verify()

        def press(codes):
            self.call(
                "send-key",
                keys=[{"type": "qcode", "data": k} for k in codes],
                **{"hold-time": 22 if emulated else 90},
            )

        press(["meta_l", "r"])
        time.sleep(22 if emulated else 1.5)
        for group in (
            ["f"],
            ["shift", "semicolon"],
            ["backslash"],
            ["n"],
            ["o"],
            ["v"],
            ["a"],
            ["dot"],
            ["c"],
            ["m"],
            ["d"],
            ["ret"],
        ):
            press(group)
            time.sleep(0.55 if emulated else 0.125)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--screen", help="Save a PNG in the current private lab")
    action.add_argument("--insert", help="Check and mount an evaluation CD without starting it")
    action.add_argument("--powerdown", action="store_true", help="Request a clean ACPI shutdown")
    args = parser.parse_args()
    with contextlib.closing(Lab()) as lab:
        if args.screen:
            print(lab.screenshot(args.screen))
        elif args.insert:
            kit = kit_info(args.insert)
            lab.insert(args.insert)
            print("Inserted lab kit", kit["run"])
        elif args.powerdown:
            lab.call("system_powerdown")


if __name__ == "__main__":
    main()
