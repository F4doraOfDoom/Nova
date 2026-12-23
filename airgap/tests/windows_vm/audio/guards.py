"""Offline local socket and fixture checks. Requires only the host build."""

import contextlib
import hashlib
import io
import json
import os
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import MagicMock, patch

import bridge

BASE = Path(__file__).resolve().parent
SERVER = Path(os.environ.get("NOVA_AUDIO_BIN", ".")).resolve() / "guard_server"


def command(data):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(3)
        sock.connect("control.sock")
        sock.sendall(data)
        return sock.makefile("rb")


class Guards(unittest.TestCase):
    def setUp(self):
        scratch = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(scratch))
        Path("clips").mkdir()
        with wave.open("clips/tone.wav", "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(struct.pack("<4h", 0, 300, 600, 900))
        self.clip = Path("clips/tone.wav").read_bytes()

    def start(self, root="clips", capture="-", *, simulate=False):
        args = [SERVER, root, capture, "control.sock"]
        if simulate:
            args.append("--simulate")
        pipe = subprocess.PIPE if simulate else None
        server = subprocess.Popen(args, stdin=pipe, stdout=pipe)
        if simulate:
            self.addCleanup(server.stdin.close)
            self.addCleanup(server.stdout.close)
            self.device = server
        self.addCleanup(self.stop, server)
        for _ in range(100):
            if Path("control.sock").is_socket():
                return server
            if server.poll() is not None:
                break
            time.sleep(0.025)
        self.fail("control server failed to start")

    def stop(self, server):
        if server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
                raise
            self.assertEqual(server.returncode, 0)

    def reply(self, data):
        with command(data) as stream:
            result = stream.readline(256)
            self.assertTrue(result.endswith(b"\n"))
            self.assertLessEqual(len(result), 180)
            return result

    def invalid(self, root, capture, control="control.sock"):
        result = subprocess.run([SERVER, root, capture, control], timeout=2, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(Path("control.sock").exists())

    def block(self, n, left=0, right=0):
        before = time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000
        self.device.stdin.write(struct.pack("<Ihh", n, left, right))
        self.device.stdin.flush()
        self.assertTrue(select.select([self.device.stdout], [], [], 2)[0])
        self.assertEqual(self.device.stdout.read(1), b"K")
        return before, time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000

    def evidence(self, digest, voiced=0):
        line = self.reply(b"!evidence\n").decode("ascii")
        self.assertRegex(line, rf"^evidence sha256={digest} edge_us=[0-9]+ voiced={voiced}\n\Z")
        return int(line.split()[2].split("=")[1])

    def fixture(self, samples, channels=1, rate=16000):
        with wave.open("clips/check.wav", "wb") as wav:
            wav.setparams((channels, 2, rate, 0, "NONE", ""))
            wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        return hashlib.sha256(Path("clips/check.wav").read_bytes()).hexdigest()

    def test_original_bin_boundary_and_immutable_timestamp(self):
        self.start(simulate=True)
        self.assertEqual(self.evidence("0" * 64), 0)
        # A single 738 sample just clears the floor in a 16-sample bin.
        # 737 in the next bin does not. The final seven quiet samples
        # also test alignment of the last partial bin to PCM start.
        samples = [-32768] * 16 + [0] * 16 + [738] + [0] * 15 + [737] + [0] * 15 + [184] * 7
        digest = self.fixture(samples)
        with command((digest + " check.wav\n").encode()) as playing:
            self.assertEqual(playing.readline(), b"queued\n")
            Path("clips/check.wav").write_bytes(b"replaced")
            self.assertEqual(self.evidence(digest), 0)
            self.block(48 * 12 - 4)
            self.assertEqual(playing.readline(), b"started\n")
            self.assertEqual(self.evidence(digest), 0)
            start, end = self.block(4)
            edge = self.evidence(digest)
            self.assertLessEqual(start, edge)
            self.assertLessEqual(edge, end)
            self.assertEqual(self.reply(b"tone.wav\n"), b"busy\n")
            self.block(4096)
            self.assertEqual(playing.readline(), b"finished\n")
            self.assertEqual(self.evidence(digest), edge)
        result = subprocess.check_output(
            [sys.executable, BASE / "send.py", "control.sock", "!evidence"], timeout=3
        )
        self.assertEqual(result, self.reply(b"!evidence\n"))
        self.assertTrue(self.reply(b"0" * 64 + b" tone.wav\n").startswith(b"error"))
        self.assertEqual(self.evidence(digest), 0)

    def test_cancel_after_voice_and_untimed_clips(self):
        self.start(simulate=True)
        digest = self.fixture([185] * 16 + [0] * 16)
        with command(b"check.wav\n") as playing:
            self.assertEqual(playing.readline(), b"queued\n")
            self.block(192)
            self.assertEqual(playing.readline(), b"started\n")
            self.assertGreater(self.evidence(digest), 0)
            self.assertEqual(self.reply(b"!cancel\n"), b"idle\n")
            self.assertEqual(playing.readline(), b"cancelled\n")
            self.assertEqual(self.evidence(digest), 0)
        previous = 0
        for samples, channels, rate, audible in (
            ([-185], 1, 16000, True),
            ([-184] * 25, 1, 16000, False),
            ([0] * 16 + [-32768], 1, 16000, True),
            ([0] * 16, 1, 16000, False),
            ([32767] * 32, 2, 16000, False),
            ([32767] * 48, 1, 48000, False),
        ):
            with (
                self.subTest(channels=channels, rate=rate, audible=audible),
                self.playing(samples, channels, rate) as digest,
            ):
                self.assertEqual(self.evidence(digest), 0)
                start, end = self.block(4096)
                edge = self.evidence(digest)
                if audible:
                    self.assertTrue(start <= edge <= end and previous < edge)
                    previous = edge
                else:
                    self.assertEqual(edge, 0)

    @contextlib.contextmanager
    def playing(self, samples, channels, rate):
        digest = self.fixture(samples, channels, rate)
        with command(b"check.wav\n") as playing:
            self.assertEqual(playing.readline(), b"queued\n")
            yield digest
            self.assertEqual(playing.read(), b"started\nfinished\n")

    def test_speaker_frames_without_recording(self):
        self.start(simulate=True)
        self.block(384)
        self.assertEqual(self.evidence("0" * 64), 0)
        count = 0
        frames = [(0, 0), (184, -184), (0, -185), (185, 0), (-32768, 32767), (32767, -32768)]
        for left, right in frames:
            self.block(0, left, right)
            count += max(abs(left), abs(right)) > 184
            self.assertEqual(self.evidence("0" * 64, count), 0)
        self.assertEqual(self.reply(b"!status\n"), b"idle pos=0 total=0 mic=384 speaker=24\n")
        self.assertEqual(list(Path(".").glob("*.raw")), [])

    def test_bank_edges_match_independent_pcm_energy(self):
        root = BASE.parents[1] / "vm_audio"
        self.start(str(root), simulate=True)
        for path in sorted(root.glob("*.wav")):
            with self.subTest(name=path.name):
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                with wave.open(str(path), "rb") as wav:
                    self.assertEqual(wav.getparams()[:3], (1, 2, 16000))
                    samples = struct.unpack(f"<{wav.getnframes()}h", wav.readframes(wav.getnframes()))
                end = 0
                for i in range(0, len(samples), 16):
                    block = samples[i : i + 16]
                    rms = (sum(v * v for v in block) / len(block)) ** 0.5 / 32768
                    if rms > 10 ** (-45 / 20):
                        end = i + len(block)
                self.assertGreater(end, 0)
                with command(f"{digest} {path.name}\n".encode()) as client:
                    self.assertEqual(client.readline(), b"queued\n")
                    self.block(end * 12 - 4)
                    self.assertEqual(self.evidence(digest), 0)
                    before, after = self.block(4)
                    edge = self.evidence(digest)
                    self.assertTrue(before <= edge <= after)
                    self.block(len(samples) * 12)
                    self.assertEqual(client.read(), b"started\nfinished\n")
                    self.assertEqual(self.evidence(digest), edge)

    def test_counters_with_recording(self):
        self.start(capture="speaker.raw", simulate=True)
        self.block(0, -185, 184)
        self.assertEqual(self.evidence("0" * 64, 1), 0)
        with self.playing([32500] * 16, 1, 16000) as digest:
            self.block(512)
            self.assertGreater(self.evidence(digest, 1), 0)
        self.block(0, 0, 32767)
        self.assertGreater(self.evidence(digest, 2), 0)
        self.assertEqual(Path("speaker.raw").read_bytes(), struct.pack("<hhhh", -185, 184, 0, 32767))

    def test_input_activation_tracks_each_stream_until_disabled_or_finalized(self):
        self.start(simulate=True)
        self.assertEqual(self.reply(b"!active\n"), b"active mic=0\n")
        for action, stream, expected in (
            (5, 1, 0),  # speaker enable
            (1, 1, 1),  # mic enable
            (1, 1, 1),  # duplicate
            (6, 1, 1),  # speaker Fini, same id
            (0, 2, 1),  # unrelated mic disable
            (1, 2, 1),  # second live mic
            (2, 1, 1),  # first mic Fini
            (0, 2, 0),  # remaining mic disabled
            (1, 2, 1),
            (2, 2, 0),  # Fini without a preceding disable
        ):
            with self.subTest(action=action, stream=stream):
                self.block(0xFFFFFFFD, action, stream)
                self.assertEqual(self.reply(b"!active\n"), f"active mic={expected}\n".encode())
        self.block(1024)
        self.assertEqual(self.reply(b"!active\n"), b"active mic=0\n")

    def sample(self):
        self.block(0xFFFFFFFF)
        return struct.unpack("<hh", self.device.stdout.read(4))

    def burst(self, frames, left=900, right=-1001):
        self.block(0x80000000 | frames, left, right)

    def echo_status(self, active, sent=0, dropped=0):
        expected = f"echo active={int(active)} sent={sent} dropped={dropped}\n".encode()
        self.assertEqual(self.reply(b"!echo-status\n"), expected)

    def arm(self):
        self.assertEqual(self.reply(b"!echo-on\n"), b"echo on\n")
        with self.playing([1000], 1, 16000):
            self.block(12)

    def test_echo_delay_gain_and_isolation(self):
        self.start(simulate=True)
        self.echo_status(False)
        self.burst(4800)
        self.assertEqual(self.sample(), (0, 0))
        self.assertEqual(self.reply(b"!echo-on\n"), b"echo on\n")
        self.burst(4800)
        self.block(4800 * 4)
        self.assertEqual(self.sample(), (0, 0))
        self.echo_status(True)
        # A speaker response can start inside trailing WAV silence. No
        # part of the queued clip may contain substituted speaker data.
        with self.playing([1000] * 16 + [0] * 2000, 1, 16000):
            self.burst(800, -1800, 32000)
            self.assertEqual(self.sample(), (1000, 1000))
            self.block(16 * 12 - 4)
            self.block(0, 1001, -1001)
            self.block(0, -32768, 32767)
            self.block(0, -369, 369)
            self.block(0, 370, -370)
            self.block(2000 * 12 - 4)
            self.assertEqual(self.sample(), (0, 0))
            self.echo_status(True)
        self.block(4800 * 4)
        self.echo_status(True)
        for expected in ((500, -500), (-16384, 16383), (-184, 184), (185, -185), (0, 0)):
            self.assertEqual(self.sample(), expected)
        self.echo_status(True, 3)
        self.block(24000 * 4)
        self.echo_status(True, 3)
        self.assertEqual(self.reply(b"!echo-off\n"), b"echo off\n")
        self.echo_status(False, 3)
        self.assertFalse(any(Path(".").glob("*.raw")))

    def test_echo_discard_and_expiration(self):
        self.start(simulate=True)
        for reason in ("off", "cancel", "failure", "replace", "timeout"):
            with self.subTest(reason=reason):
                self.arm()
                self.burst(4800)
                if reason == "off":
                    self.assertEqual(self.reply(b"!echo-off\n"), b"echo off\n")
                elif reason == "cancel":
                    self.assertEqual(self.reply(b"!cancel\n"), b"idle\n")
                elif reason == "failure":
                    self.assertTrue(self.reply(b"missing.wav\n").startswith(b"error"))
                elif reason == "replace":
                    with self.playing([2000], 1, 16000):
                        self.assertEqual(self.sample(), (2000, 2000))
                        self.block(8)
                else:
                    self.block(0xFFFFFFFE)
                self.echo_status(False)
                self.block(10000 * 4)
                self.echo_status(False)
        self.arm()
        self.burst(1)
        self.block(10000 * 4)
        self.echo_status(True, 1)

    def test_echo_ring_overflow_and_wrap(self):
        self.start(simulate=True)
        self.arm()
        self.burst(19200)
        self.burst(32, 2300, 2300)
        self.echo_status(True, 0, 32)
        self.block(4800 * 4)
        self.assertEqual(self.sample(), (450, -500))
        self.block(19199 * 4)
        self.echo_status(True, 19200, 32)
        self.burst(50)
        self.block(4800 * 4)
        self.echo_status(True, 19200, 32)
        self.block(50 * 4)
        self.echo_status(True, 19250, 32)

    def test_echo_hard_limit_on_continuous_output(self):
        self.start(simulate=True)
        self.arm()
        for _ in range(99):
            self.burst(4800)
            self.block(4800 * 4)
        self.assertEqual(self.reply(b"!echo-on\n"), b"echo on\n")
        self.echo_status(True, 98 * 4800)
        self.burst(4800)
        self.block(4799 * 4)
        self.echo_status(True, 99 * 4800 - 1)
        self.assertEqual(self.sample(), (450, -500))
        self.echo_status(False, 99 * 4800)
        self.burst(4800)
        self.block(10000 * 4)
        self.echo_status(False, 99 * 4800)

    def test_echo_client(self):
        self.start(simulate=True)
        for cmd, answer in (
            ("!active", b"active mic=0\n"),
            ("!echo-on", b"echo on\n"),
            ("!echo-status", b"echo active=1 sent=0 dropped=0\n"),
            ("!echo-off", b"echo off\n"),
        ):
            with self.subTest(cmd=cmd):
                line = subprocess.check_output(
                    [sys.executable, BASE / "send.py", "control.sock", cmd], timeout=3
                )
                self.assertEqual(line, answer)

    def test_pinned_snapshot(self):
        self.start()
        self.assertTrue(self.reply(b"!peer\n").startswith(b"error"))
        digest = hashlib.sha256(self.clip).hexdigest().encode()
        line = digest + b" tone.wav\n"
        for malformed in [
            digest.upper(),
            digest[:-1],
            digest + b"0",
            b"z" * 64,
            b"0" * 64,
            digest + b" ",
            b"",
        ]:
            with self.subTest(pin=malformed):
                self.assertTrue(self.reply(malformed + b" tone.wav\n").startswith(b"error"))
        for name in [
            b"../outside.wav",
            b"tone.wav ",
            b"tone.wav\x00",
            b"/tone.wav",
            b"",
        ]:
            self.assertTrue(self.reply(digest + b" " + name + b"\n").startswith(b"error"))
        self.assertTrue(
            self.reply(hashlib.sha256(self.clip[44:]).hexdigest().encode() + b" tone.wav\n").startswith(
                b"error"
            )
        )
        # Same inode and size, valid WAV, different payload. A previous pin cannot authorize it.
        path = Path("clips/tone.wav")
        with command(line) as first:
            self.assertEqual(first.readline(), b"queued\n")
            self.assertEqual(self.reply(line), b"busy\n")
            self.assertEqual(self.reply(b"!cancel\n"), b"idle\n")
            self.assertEqual(first.readline(), b"cancelled\n")
        path.write_bytes(self.clip[:-1] + bytes([self.clip[-1] ^ 1]))
        self.assertTrue(self.reply(line).startswith(b"error"))
        self.assertTrue(self.reply(b"!status\n").startswith(b"idle pos=0 total=0 "))
        new_digest = hashlib.sha256(path.read_bytes()).hexdigest().encode()
        with command(new_digest + b" tone.wav\n") as retry:
            self.assertEqual(retry.readline(), b"queued\n")
            self.assertEqual(self.reply(b"!cancel\n"), b"idle\n")

    def test_mock_bridge(self):
        # Exercise the protocol without opening a real QMP socket.
        value = "abcde012-3456-4abc-8123-0123456789ab"
        for uuid, expected in [
            (value.upper(), value),
            ("00000000-0000-0000-0000-000000000000", None),
        ]:
            replies = [
                {"QMP": {}},
                {"id": "qmp_capabilities", "return": {}},
                {"event": "STOP"},
                {"id": "query-uuid", "return": {"UUID": uuid}},
                {"id": "getfd", "return": {}},
                {"id": "add_client", "return": {}},
            ]
            sock = MagicMock()
            sock.makefile.return_value = io.BytesIO(b"".join(json.dumps(x).encode() + b"\n" for x in replies))
            sock.sendmsg.return_value = 999
            with (
                patch.object(bridge.socket, "socket") as conn,
                patch.object(bridge.socket, "socketpair") as pair,
            ):
                conn.return_value.__enter__.return_value = sock
                client, peer = MagicMock(), MagicMock()
                peer.fileno.return_value = 99
                pair.return_value = (client, peer)
                self.assertEqual(bridge.attach("fake.sock"), (client, expected))
                self.assertEqual(
                    [json.loads(c.args[0][0])["execute"] for c in sock.sendmsg.call_args_list],
                    ["qmp_capabilities", "query-uuid", "getfd", "add_client"],
                )

    def test_no_fd_for_invalid_qmp(self):
        for reply in [
            {"id": "query-uuid", "error": {}},
            {"id": "other", "return": {}},
            *(
                {"id": "query-uuid", "return": v}
                for v in ({}, None, {"UUID": 12}, {"UUID": "0" * 32}, {"UUID": "bad"})
            ),
        ]:
            replies = [{"QMP": {}}, {"id": "qmp_capabilities", "return": {}}, reply]
            with (
                patch.object(bridge.socket, "socket") as conn,
                patch.object(bridge.socket, "socketpair") as pair,
            ):
                sock = conn.return_value.__enter__.return_value
                sock.makefile.return_value = io.BytesIO(
                    b"".join(json.dumps(x).encode() + b"\n" for x in replies)
                )
                sock.sendmsg.return_value = 999
                with self.assertRaises(SystemExit):
                    bridge.attach("fake.sock")
                pair.assert_not_called()

    def test_boundaries(self):
        Path("outside.wav").write_bytes(self.clip)
        Path("clips/link.wav").symlink_to("../outside.wav")
        os.link("outside.wav", "clips/hard.wav")
        os.mkfifo("clips/pipe.wav")
        Path("clips/folder.wav").mkdir()
        with Path("clips/long.wav").open("wb") as f:
            f.truncate(8 * 1024 * 1024 + 1)
        self.start()
        for name in [
            b"../outside.wav",
            b"/outside.wav",
            b"link.wav",
            b"hard.wav",
            b"pipe.wav",
            b"folder.wav",
            b"long.wav",
            b"tone.wav\0",
            b"tone.wav\r",
            b".wav",
            b"x" * 256,
            b"too\\deep.wav",
            b"!unknown",
        ]:
            with self.subTest(name=name):
                self.assertTrue(self.reply(name + b"\n").startswith(b"error"))
        Path("clips").rename("moved")
        Path("clips").mkdir()
        Path("clips/replaced.wav").write_bytes(self.clip)
        self.assertTrue(self.reply(b"replaced.wav\n").startswith(b"error"))

    def test_invalid_pcm(self):
        self.start()
        damaged = [self.clip[:n] for n in range(len(self.clip))]
        damaged.extend([self.clip + b"extra", self.clip[:44] + b"\x00"])
        for offset in (0, 4, 8, 12, 16, 20, 22, 24, 28, 32, 34, 36, 40):
            damaged.append(self.clip[:offset] + b"\xff" + self.clip[offset + 1 :])
        for i, clip in enumerate(damaged):
            with self.subTest(index=i):
                Path("clips/bad.wav").write_bytes(clip)
                self.assertTrue(self.reply(b"bad.wav\n").startswith(b"error"))

    def test_synthetic_bank(self):
        root = BASE.parents[1] / "vm_audio"
        bank = sorted(root.glob("*.wav"))
        self.assertTrue(bank)
        self.start(str(root))
        for clip in bank:
            with (
                self.subTest(name=clip.name),
                command(clip.name.encode() + b"\n") as stream,
            ):
                self.assertEqual(stream.readline(), b"queued\n")
                self.assertEqual(self.reply(b"!cancel\n"), b"idle\n")
                self.assertEqual(stream.readline(), b"cancelled\n")

    def test_split_request_and_client(self):
        server = self.start(capture="audio.raw")
        self.assertEqual(Path("audio.raw").stat().st_mode & 0o777, 0o600)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(3)
            sock.connect("control.sock")
            sock.sendall(b"ton")
            time.sleep(0.03)
            sock.sendall(b"e.wav\n")
            self.assertEqual(sock.recv(64), b"queued\n")
            self.assertEqual(self.reply(b"tone.wav\n"), b"busy\n")
            for cmd, expected in [
                ("!status", b"busy pos=0 total=48"),
                ("!cancel", b"idle"),
            ]:
                result = subprocess.check_output(
                    [sys.executable, BASE / "send.py", "control.sock", cmd], timeout=3
                )
                self.assertTrue(result.startswith(expected))
            self.assertEqual(sock.recv(64), b"cancelled\n")
        self.stop(server)
        self.assertFalse(Path("control.sock").exists())

    def test_limit_replies(self):
        with socket.socket(socket.AF_UNIX) as fake:
            fake.bind("control.sock")
            fake.listen(1)
            fake.settimeout(3)
            for payload in (
                b"x" * 300 + b"\n",
                b"queued\nstarted\nfinished\nextra\n",
                b"unknown\n",
            ):
                with subprocess.Popen(
                    [sys.executable, BASE / "send.py", "control.sock", "tone.wav"],
                    stderr=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                ) as client:
                    conn, _ = fake.accept()
                    with conn:
                        conn.recv(256)
                        conn.sendall(payload)
                    self.assertNotEqual(client.wait(timeout=3), 0)

    def test_refuse_overwrite(self):
        Path("existing.raw").write_bytes(b"keep")
        Path("link.raw").symlink_to("existing.raw")
        Path("other").symlink_to("clips")
        for root, capture in [
            ("clips", "existing.raw"),
            ("clips", "link.raw"),
            ("clips", "../outside.raw"),
            ("other", "-"),
            ("other/.", "-"),
            ("clips/..", "-"),
        ]:
            self.invalid(root, capture)
        self.invalid("clips", "-", "existing.raw")
        self.assertEqual(Path("existing.raw").read_bytes(), b"keep")

    def test_cleanup_preserves_replacement(self):
        server = self.start()
        Path("control.sock").rename("old.sock")
        Path("control.sock").write_bytes(b"keep")
        self.stop(server)
        self.assertEqual(Path("control.sock").read_bytes(), b"keep")


if __name__ == "__main__":
    unittest.main()
