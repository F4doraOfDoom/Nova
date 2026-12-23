"""Pass a private socketpair to a running QEMU and start the audio listener."""

import json
import os
import re
import socket
import stat
import sys
from array import array
from pathlib import Path
from uuid import UUID


def peer_uuid(result):
    value = result.get("UUID") if isinstance(result, dict) else None
    if not isinstance(value, str):
        sys.exit("Expected UUID from QMP")
    try:
        parsed = UUID(value)
    except ValueError:
        sys.exit("Malformed QMP UUID")
    if value.lower() != str(parsed):
        sys.exit("Expected a hyphenated QMP UUID")
    # A QEMU without -uuid can still support the original standalone CLI.
    return str(parsed) if parsed.int else None


def attach(qmp_path):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(30)
        sock.connect(qmp_path)
        with sock.makefile("rb") as stream:
            if "QMP" not in json.loads(stream.readline(65536)):
                sys.exit("Expected QMP greeting")

            def send(cmd, args=None, fd=None):
                message = {"execute": cmd, "arguments": args or {}, "id": cmd}
                data = json.dumps(message).encode() + b"\r\n"
                ancillary = []
                if fd is not None:
                    ancillary.append((socket.SOL_SOCKET, socket.SCM_RIGHTS, array("i", [fd])))
                count = sock.sendmsg([data], ancillary)
                sock.sendall(data[count:])
                while True:
                    result = json.loads(stream.readline(65536))
                    if "event" in result:
                        continue
                    if result.get("id") != cmd or "error" in result or "return" not in result:
                        sys.exit(f"Invalid QMP reply for {cmd}")
                    return result["return"]

            send("qmp_capabilities")
            # Query and transfer the display fd over this same QMP session.
            identity = peer_uuid(send("query-uuid"))
            client, peer = socket.socketpair()
            with peer:
                send("getfd", {"fdname": "audio_peer"}, peer.fileno())
            send("add_client", {"protocol": "@dbus-display", "fdname": "audio_peer"})
            return client, identity


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit("Usage: bridge.py qmp.sock input_dir capture.s16le|- control.sock")
    base = Path(__file__).resolve().parent
    _, qmp_path, directory, capture, control = sys.argv
    if not os.environ.get("NOVA_AUDIO_BIN"):
        sys.exit("Set NOVA_AUDIO_BIN to the build directory")
    listener = Path(os.environ["NOVA_AUDIO_BIN"]) / "listener"
    if not listener.is_file() or not os.access(listener, os.X_OK):
        sys.exit("Set NOVA_AUDIO_BIN to the build directory")
    for name in [qmp_path, control] + ([] if capture == "-" else [capture]):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,102}", name) or ".." in name:
            sys.exit("Use short, local basenames for sockets and speaker capture")
    if not stat.S_ISSOCK(os.lstat(qmp_path).st_mode):
        sys.exit("Expected a local QMP socket")
    root = Path(directory)
    if ".." in root.parts or not root.is_dir() or any(p.is_symlink() for p in [root, *root.parents]):
        sys.exit("Use a directory path without symlinks or parent traversal")
    if os.path.lexists(control) or (capture != "-" and (control == capture or os.path.lexists(capture))):
        sys.exit("Use distinct, unused control and capture paths")
    client, identity = attach(qmp_path)
    client.set_inheritable(True)
    args = [
        "listener",
        str(client.fileno()),
        str(base / "listen.xml"),
        directory,
        capture,
        control,
    ]
    if identity:
        args.append(identity)
    os.execv(listener, args)
