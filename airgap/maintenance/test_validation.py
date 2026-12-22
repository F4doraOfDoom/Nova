"""Small tests of the release checkers. No Windows, network, credentials or release directory needed."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from check_release import check_model, manifest, schemas
from trace_wine import inspect_trace

LOAD = r'000c:000d:trace:loaddll:build_module Loaded L"C:\\Test\\python.exe" at 0010: native' + "\n"
EVENT = "000c:000d:trace:winsock:"
CONNECT = EVENT + "connect socket 0x1, addr { family AF_INET, address 127.0.0.1, port 53201 }, len 16\n"
BLOCKED = CONNECT.replace("127.0.0.1", "192.0.2.1").replace("53201", "42424")
SERVER = (
    EVENT
    + "bind socket 0x61, addr { family AF_INET, address 127.0.0.1, port 0 }, len 16\n"
    + EVENT
    + "listen socket 0x61, backlog 100\n"
)
SIM = LOAD + SERVER + CONNECT + "Ran 4 tests in 1s\nOK\n"
PROBE = (
    LOAD
    + SERVER
    + CONNECT
    + BLOCKED
    + "PASS loopback reachable\nPASS non-loopback blocked with WinError 10013\n"
)


class Trace(unittest.TestCase):
    def check(self, text):
        return inspect_trace("model-simulator", text)

    def test_loopback(self):
        records, summary = self.check(SIM)
        self.assertEqual(records[0][1:], ("python.exe", "connect", "127.0.0.1", 53201))
        self.assertEqual(summary["tests"], 4)

    def test_wine_device_helper_cannot_take_over_attribution(self):
        service = LOAD.replace("000c", "00ff").replace("python.exe", "winedevice.exe")
        module = service.replace("winedevice.exe", "ntoskrnl.exe")
        self.assertEqual(self.check(service + module + SIM)[0][0][1], "python.exe")
        for ambiguous in (module, module + service, LOAD.replace("python.exe", "freefall.exe")):
            with self.assertRaises(ValueError):
                self.check(ambiguous + SIM)
        with self.assertRaises(ValueError):
            self.check(service + module + SIM + CONNECT.replace("000c", "00ff"))

    def test_blocked_probe_must_be_separate(self):
        self.assertEqual(len(inspect_trace("negative-control", PROBE)[0]), 2)
        with self.assertRaises(ValueError):
            self.check(SIM + BLOCKED)
        with self.assertRaises(ValueError):
            inspect_trace("negative-control", PROBE.replace("10013", "10060"))

    def test_reject_unexpected_connections_including_failed_calls(self):
        for ip in ("192.0.2.2", "10.0.0.8", "fc00::1", "2001:db8::123"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                self.check(
                    SIM
                    + CONNECT.replace("connect", "WS2_ConnectEx").replace("127.0.0.1", ip)
                    + EVENT
                    + "WS2_ConnectEx failed\n"
                )

    def test_reject_name_lookup_explicit_udp_and_http(self):
        for event in (
            EVENT + 'getaddrinfo node "unknown.invalid", service 0',
            EVENT + 'WSAConnectByNameW "unknown.invalid"',
            '000c:000d:trace:dnsapi:DnsQuery_A ("unknown.invalid", DNS_TYPE_A, 0)',
            EVENT + "WS2_sendto socket 0x14, addr_len 16, overlapped 0",
            "000c:000d:trace:winhttp:WinHttpConnect host",
        ):
            with self.subTest(event=event), self.assertRaises(ValueError):
                self.check(SIM + event)

    def test_wildcard_bind_is_not_a_listener_unless_listen_is_called(self):
        bind = EVENT + "bind socket 0x60, addr { family AF_INET, address 0.0.0.0, port 0 }, len 16\n"
        listen = EVENT + "listen socket 0x60, backlog 100\n"
        self.assertEqual(self.check(SIM + bind)[1]["loopback_listen_calls"], 1)
        self.assertEqual(
            self.check(SIM + bind.replace("0.0.0.0", "127.0.0.1") + listen)[1]["loopback_listen_calls"], 2
        )
        with self.assertRaises(ValueError):
            self.check(SIM + bind + listen)

    def test_reject_incomplete_or_unattributed_trace(self):
        for text in (
            "",
            SIM.replace(LOAD, ""),
            SIM.replace(CONNECT, ""),
            SIM.replace(SERVER, ""),
            SIM + LOAD.replace("000c", "00ff").replace("python.exe", "unknown.exe"),
            SIM.replace("Ran 4", "Ran 1"),
            SIM.replace("OK", "OK (skipped=1)"),
            SIM + CONNECT.replace("000c:", "00ac:"),
        ):
            with self.assertRaises(ValueError):
                self.check(text)


class Assets(unittest.TestCase):
    def test_checksum_records(self):
        data = b"1" * 64 + b"  Windows package.zip\n"
        self.assertEqual(manifest(data), {"Windows package.zip": "1" * 64})
        for raw in (data + data, b"bad-digest  file\n", data.replace(b"  ", b" ")):
            with self.assertRaises(ValueError):
                manifest(raw)

    def test_speech_files_must_match_source_and_inventory(self):
        sha = "e" * 64
        spec = ("tiny", "repo", "rev", {"test": ("test", 12, sha)})
        payload = {"runtime/models/tiny/test": (12, sha)}
        record = {
            "name": "Whisper/test",
            "type": "file",
            "version": "rev",
            "hashes": [{"alg": "SHA-256", "content": sha}],
        }
        check_model(payload, [record], spec)
        for changed in (
            {},
            {"runtime/models/tiny/test": (11, sha)},
            {**payload, "runtime/models/extra": (1, sha)},
        ):
            with self.assertRaises(ValueError):
                check_model(changed, [record], spec)
        for records in ([], [record, record], [dict(record, version="old")], [dict(record, hashes=[])]):
            with self.assertRaises(ValueError):
                check_model(payload, records, spec)

    def test_schema_tampering(self):
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "bom-1.6.schema.json").write_text("{}")
            with self.assertRaises(ValueError):
                schemas(Path(tmp), False)


if __name__ == "__main__":
    unittest.main()
