"""Exercise real QEMU HDA capture/playback with an inert CPU and no guest OS."""

import hashlib
import math
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from uuid import uuid4

BASE = Path(__file__).resolve().parent
QEMU = os.environ.get("QEMU", "qemu-system-x86_64")


def wait_socket(path, process):
    for _ in range(100):
        if process.poll() is not None:
            raise RuntimeError(f"{process.args[0]} stopped")
        if Path(path).is_socket():
            return
        time.sleep(0.05)
    raise TimeoutError(path)


def command(text):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect("mic.sock")
        sock.sendall(text.encode() + b"\n")
        return sock.makefile("rb")


def configure_loopback(*, echo=False):
    # Configure the HDA controller at PCI slot 5. Both stream descriptors
    # point at the same 32 KiB buffer, so speakers read captured samples.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect("qa.sock")
        with sock.makefile("rb") as replies:

            def send(line):
                sock.sendall((line + "\n").encode())
                reply = replies.readline()
                assert reply.startswith(b"OK"), reply

            def write(offset, value, kind="l"):
                send(f"write{kind} {0xE0000000 + offset:#x} {value:#x}")

            for reg, value in [(16, 0xE0000000), (4, 6)]:
                send(f"outl 0xcf8 {0x80002800 + reg:#x}")
                send(f"outl 0xcfc {value:#x}")
            write(8, 1)
            if echo:
                # Independent speaker buffer. Repeat a short signed stereo
                # pattern every 8192 frames, even after the mic clip ends.
                for i in range(64):
                    value = 0x1000F000 if i % 2 else 0xF0001000
                    send(f"writel {0x30000 + i * 4:#x} {value:#x}")
            for offset, descriptor in [(0x80, 0x10000), (0x100, 0x10100)]:
                address = 0x30000 if echo and offset == 0x100 else 0x20000
                send(f"writel {descriptor} {address:#x}")
                send(f"writel {descriptor + 8} 32768")
                write(offset + 24, descriptor)
                write(offset + 8, 32768)
                write(offset + 12, 0, "w")
                write(offset + 18, 17, "w")
                write(offset, 2)


def observed_echo():
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        status = command("!echo-status").read()
        match = re.fullmatch(rb"echo active=1 sent=([0-9]+) dropped=0\n", status)
        assert match, status
        if int(match[1]):
            break
        time.sleep(0.05)
    else:
        raise AssertionError("No audible speaker frames reached the virtual microphone.")
    assert command("!echo-off").read() == b"echo off\n"
    off = command("!echo-status").read()
    assert re.fullmatch(rb"echo active=0 sent=[1-9][0-9]* dropped=0\n", off), off
    time.sleep(0.3)
    assert command("!echo-status").read() == off
    assert not Path("output.raw").exists()
    print("Echo loopback passed,", off.decode().strip())


def run_loopback(identity, *, echo=False):
    with wave.open("test.wav", "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(
            b"".join(struct.pack("<h", int(4800 * math.sin(i * 440 * math.tau / 16000))) for i in range(16000))
        )
    # CLI, HLT, JMP to HLT at the reset vector. No OS or disk is loaded.
    Path("halt.bin").write_bytes(bytes(65520) + b"\xfa\xf4\xeb\xfd" + bytes(12))
    qemu = subprocess.Popen(
        [
            QEMU,
            *(["-uuid", identity] if identity else []),
            *(
                "-machine q35 -cpu max -bios halt.bin -nic none "
                "-qtest unix:qa.sock,server=on,wait=off -qtest-log /dev/null "
                "-qmp unix:test.sock,server=on,wait=off -display dbus,p2p=on,audiodev=aud "
                "-audiodev dbus,id=aud,in.frequency=48000,out.frequency=48000 "
                "-device intel-hda,addr=05.0 -device hda-duplex,audiodev=aud"
            ).split(),
        ]
    )
    bridge = None
    try:
        wait_socket("test.sock", qemu)
        bridge = subprocess.Popen(
            [
                sys.executable,
                BASE / "bridge.py",
                "test.sock",
                ".",
                "-" if echo else "output.raw",
                "mic.sock",
            ]
        )
        wait_socket("mic.sock", bridge)
        time.sleep(0.6)
        expected = f"uuid={identity}\n".encode() if identity else b"error no peer UUID\n"
        with command("!peer") as reply:
            assert reply.read() == expected
        result = subprocess.run(
            [sys.executable, BASE / "send.py", "mic.sock", "!peer"], timeout=5, capture_output=True, check=False
        )
        assert result.stdout == expected and result.returncode == (0 if identity else 1)
        digest = hashlib.sha256(Path("test.wav").read_bytes()).hexdigest()
        assert command("0" * 64 + " test.wav").readline().startswith(b"error")
        assert command("../bad.wav").readline().startswith(b"error")
        with command("test.wav") as first:
            assert first.readline() == b"queued\n"
            assert command("!cancel").readline() == b"idle\n"
            assert first.readline() == b"cancelled\n"
        if echo:
            assert command("!echo-status").read() == b"echo active=0 sent=0 dropped=0\n"
            assert command("!echo-on").read() == b"echo on\n"
        before = time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000
        with command(digest + " test.wav") as playing:
            assert playing.readline() == b"queued\n"
            assert command("test.wav").readline() == b"busy\n"
            assert b"pos=0 total=192000" in command("!status").readline()
            # The listener must play the verified snapshot even after replacement.
            Path("test.wav").write_bytes(b"replaced")
            assert command("!peer").readline() == expected
            configure_loopback(echo=echo)
            assert playing.readline() == b"started\n"
            assert command("!active").read() == b"active mic=1\n"
            assert playing.readline() == b"finished\n"
        after = time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000
        if echo:
            observed_echo()
        else:
            time.sleep(0.55)
        evidence = command("!evidence").read().decode()
        parsed = re.fullmatch(rf"evidence sha256={digest} edge_us=([0-9]+) voiced=([0-9]+)\n", evidence)
        assert parsed and before <= int(parsed[1]) <= after and int(parsed[2]) > 0, evidence
        assert command("!status").readline().startswith(b"idle ")
        if echo:
            return
        audio = Path("output.raw").read_bytes()
        assert any(audio) and not any(audio[-2048:])
        print(f"Loopback passed, captured {len(audio)} bytes including trailing silence")
    finally:
        for proc in (qemu, bridge):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    start = Path.cwd()
    for identity, echo in ((str(uuid4()), False), (None, False), (str(uuid4()), True)):
        with tempfile.TemporaryDirectory(prefix="audio-") as scratch:
            os.chdir(scratch)
            try:
                run_loopback(identity, echo=echo)
            finally:
                os.chdir(start)
