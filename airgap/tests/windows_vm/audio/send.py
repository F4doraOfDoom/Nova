"""Submit one clip or inspect/cancel the current clip."""

import os
import re
import socket
import stat
import sys
from uuid import UUID


def send(path, command):
    line = command.encode() + b"\n"
    if len(line) > 256 or b"\n" in line[:-1]:
        raise ValueError("Expected one line of at most 255 bytes")
    if os.path.basename(path) != path or not stat.S_ISSOCK(os.lstat(path).st_mode):
        raise ValueError("Expected a local control socket basename")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
        peer.connect(path)
        peer.sendall(line)
        with peer.makefile("rb") as replies:
            lines = []
            for index in range(4):
                reply = replies.readline(256)
                if not reply:
                    break
                if len(reply) > 180 or not reply.endswith(b"\n") or index == 3:
                    raise ValueError("Invalid or excessive server reply")
                lines.append(reply[:-1].decode())
                print(lines[-1], flush=True)
            last = lines[-1] if lines else ""
            if command == "!peer":
                if len(lines) != 1 or not last.startswith("uuid="):
                    return 1
                try:
                    identity = UUID(last[5:])
                except ValueError:
                    return 1
                return int(not identity.int or last != f"uuid={identity}")
            if command == "!active":
                return int(lines not in (["active mic=0"], ["active mic=1"]))
            if command == "!evidence":
                fields = r"evidence sha256=[0-9a-f]{64} edge_us=[0-9]{1,20} voiced=[0-9]{1,20}"
                return int(len(lines) != 1 or not re.fullmatch(fields, last))
            if command in ("!echo-on", "!echo-off"):
                return int(lines != ["echo " + command.removeprefix("!echo-")])
            if command == "!echo-status":
                fields = r"echo active=[01] sent=[0-9]{1,20} dropped=[0-9]{1,20}"
                return int(len(lines) != 1 or not re.fullmatch(fields, last))
            if command == "!status":
                return int(not last.startswith(("idle pos=", "busy pos=")))
            if command == "!cancel":
                return int(last != "idle")
            return int(lines != ["queued", "started", "finished"])


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(
            "Usage: send.py control.sock CLIP.wav|'SHA256 CLIP.wav'|!peer|!status|!active|!evidence|!cancel|!echo-on|!echo-status|!echo-off"
        )
    sys.exit(send(*sys.argv[1:]))
