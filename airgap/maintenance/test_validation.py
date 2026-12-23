"""Small tests of the release checkers. No Windows, network, credentials or release directory needed."""

import ast
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from check_release import check_model, manifest, schemas
from trace_wine import APP, inspect_trace, offline_evidence, release_counts, validation_kit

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
SIM = LOAD + SERVER + CONNECT + "Ran 12 tests in 1s\nOK\n"
PROBE = (
    LOAD
    + SERVER
    + CONNECT
    + BLOCKED
    + EVENT
    + 'getaddrinfo node "nova-probe.invalid", service (null), hints 0x1\n'
    + EVENT
    + "WS2_sendto socket 0x3, addr_len 16, flags 0\n"
    + "PASS numeric-only lookup rejected the reserved name\n"
    + "PASS non-loopback UDP blocked with WinError 10013\n"
    + "PASS loopback reachable\nPASS non-loopback blocked with WinError 10013\n"
)


class Trace(unittest.TestCase):
    def check(self, text):
        return inspect_trace("model-simulator", text)

    def test_loopback(self):
        records, summary = self.check(SIM)
        self.assertEqual(records[0][1:], ("python.exe", "connect", "127.0.0.1", 53201))
        self.assertEqual(summary["tests"], 12)

    def test_wine_device_helper_cannot_take_over_attribution(self):
        service = LOAD.replace("000c", "00ff").replace("python.exe", "winedevice.exe")
        module = service.replace("winedevice.exe", "ntoskrnl.exe")
        self.assertEqual(self.check(service + module + SIM)[0][0][1], "python.exe")
        for ambiguous in (module, module + service, LOAD.replace("python.exe", "freefall.exe")):
            with self.assertRaises(ValueError):
                self.check(ambiguous + SIM)
        with self.assertRaises(ValueError):
            self.check(service + module + SIM + CONNECT.replace("000c", "00ff"))

    def test_pid_reuse_is_ordered_and_does_not_inherit_listeners(self):
        second = LOAD.replace("python.exe", "Nova.exe").replace("000d", "0010")
        loader = '000c:0010:trace:loaddll:build_ntdll_module Loaded L"ntdll.dll" at 0001: builtin\n'
        records, _ = self.check(SIM + second + loader + CONNECT)
        self.assertEqual([r[1] for r in records], ["python.exe", "nova.exe"])
        for tail in (
            second,
            second + CONNECT,
            second + loader.replace("0010", "000d"),
            second + loader + EVENT + "listen socket 0x61, backlog 100\n",
            second + loader + BLOCKED,
        ):
            with self.assertRaises(ValueError):
                self.check(SIM + tail)
        with self.assertRaises(ValueError):
            self.check(CONNECT + SIM)

    def test_blocked_probe_must_be_separate(self):
        self.assertEqual(len(inspect_trace("negative-control", PROBE)[0]), 2)
        with self.assertRaises(ValueError):
            self.check(SIM + BLOCKED)
        with self.assertRaises(ValueError):
            inspect_trace("negative-control", PROBE.replace("10013", "10060"))

    def test_deliberate_traffic_is_only_allowed_in_controls(self):
        for broken in (
            PROBE.replace("nova-probe.invalid", "unexpected.invalid"),
            PROBE.replace("getaddrinfo node", "not-logged"),
            PROBE.replace("addr_len 16", "addr_len 0"),
            PROBE.replace("UDP blocked", "UDP allowed"),
            PROBE + EVENT + "WS2_sendto socket 0x4, addr_len 16, flags 0\n",
        ):
            with self.assertRaises(ValueError):
                inspect_trace("negative-control", broken)
        for port in (1, 2, 3):
            with self.assertRaises(ValueError):
                self.check(SIM.replace("port 53201", f"port {port}"))
        for ip in ("0.0.0.0", "::", "192.0.2.1"):
            with self.assertRaises(ValueError):
                self.check(SIM + EVENT + f"bind socket 0x92, addr {{ address {ip}, port 4050 }}\n")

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

    def test_unattributed_operations_and_unparsed_resolvers_are_inconclusive(self):
        for operation in (
            'getaddrinfo node "lost.invalid", service (null)',
            'getaddrinfo node "127.0.0.1", service (null)',
            "bind socket 0x42, addr { family AF_INET, address 0.0.0.0, port 443 }, len 16",
            "closesocket 0x42",
            "WS2_sendto socket 0x42, addr_len 0, overlapped 0",
        ):
            for prefix in ("winsock:", EVENT.replace("000c", "00ef")):
                with self.subTest(prefix=prefix, operation=operation), self.assertRaises(ValueError):
                    self.check(SIM + prefix + operation)
        for operation in ("GetAddrInfoW", "getnameinfo", "GetNameInfoW", "WSALookupServiceNextA"):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                self.check(SIM + EVENT + operation + ' "lost.invalid"')

    def test_saved_idle_cannot_be_replaced_with_a_short_launch(self):
        images = LOAD + LOAD.replace("000c", "00ef").replace("python.exe", "Nova.exe")
        images += LOAD.replace("000c", "00fd").replace("python.exe", "pythonw.exe")
        log = images + EVENT + "WSAStartup 2\nPASS   Native launcher opened\n"
        result = dict(
            suite="launcher",
            idle=True,
            flags=[],
            checks=5,
            failures=0,
            window_checks=["opened", "stable", "post-close", "exit", "gone"],
        )

        def evidence(**updates):
            return "NOVA_BENCHMARK " + json.dumps(result | updates) + "\n"

        self.assertEqual(inspect_trace("idle-saved", log + evidence())[0], [])
        for tail in (
            "",
            evidence() * 2,
            evidence(idle=False),
            evidence(failures=1),
            evidence(window_checks=[]),
        ):
            with self.assertRaises(ValueError):
                inspect_trace("idle-saved", log + tail)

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
            SIM.replace("Ran 12", "Ran 1"),
            SIM.replace("OK", "OK (skipped=1)"),
            SIM + CONNECT.replace("000c:", "00ac:"),
        ):
            with self.assertRaises(ValueError):
                self.check(text)


class ReleasePlan(unittest.TestCase):
    def setUp(self):
        self.kit = validation_kit()

    def test_all_packaged_suites_and_no_implicit_input(self):
        plan = self.kit["plan"]
        basic = {name: flags for name, flags, _ in plan()}
        self.assertEqual(basic["windows_journeys"], ("--check",))
        self.assertFalse(set(self.kit["DESKTOP"]).intersection(basic))
        private = {name: flags for name, flags, _ in plan("tls", desktop=True)}
        native = {name: flags for name, flags, _ in plan("tls", windows=True)}
        self.assertEqual(set(private) | {"native_journeys"}, native.keys())
        self.assertEqual(native["native_journeys"], ("--windows",))
        self.assertEqual(private["test_airgap"], ("--cert-dir", "tls"))
        self.assertEqual(private["everyday_desktop"], ("--desktop",))
        self.assertEqual(native["everyday_desktop"], ("--desktop",))
        for name in ("desktop", "strokes"):
            self.assertEqual(private[name], ())
            self.assertEqual(native[name], ("--windows",))
        for flags in native.values():
            self.assertFalse(set(flags).intersection({"--open", "--saved-server", "--show"}))
        separate = {
            "verify_release",
            "model_probe",
            "certificates",
            "game_lab",
            "bilingual_latency",
            "speech_manifest",
        }
        self.assertEqual({p.stem for p in (APP / "tests").glob("*.py")} - set(native), separate)
        self.assertEqual(len(private), len(list(plan(desktop=True))))

    def test_packaged_case_counts_match_source_without_importing_windows(self):
        # Guard against drift on a non-Windows builder. Keep the release
        # allowlist independent and require the actual output at run time.
        expected = self.kit["UNIT_COUNTS"].copy()
        expected["strokes"] += 1  # test_real_windows_only is removed without --windows
        # Only these benchmark reports count unittest methods as checks.
        for script in (
            "launch_env",
            "gateway_edges",
            "acceptance",
            "utterance_safety",
            "latency_clocks",
            "bilingual_guards",
            "capture_guards",
            "everyday",
            "destinations",
            "microphones",
            "visual_guards",
        ):
            expected[script] = self.kit["EXPECTED"][self.kit["REPORTS"][script]]
        for script, count in expected.items():
            with self.subTest(script=script):
                path = APP / "tests" / (script + ".py")
                module = ast.parse(path.read_bytes(), filename=str(path))
                if script in self.kit["BASIC"]:
                    # The release gate requires every fully qualified test ID.
                    # Dot-only unittest output is insufficient, even with exit 0.
                    self.assertTrue(
                        any(
                            isinstance(node, ast.Call)
                            and ast.unparse(node.func) == "unittest.main"
                            and any(
                                kw.arg == "verbosity" and ast.unparse(kw.value) == "2" for kw in node.keywords
                            )
                            for node in ast.walk(module)
                        ),
                        "Use unittest.main(verbosity=2) to report each case",
                    )
                cases = [
                    (cls.name, method.name)
                    for cls in module.body
                    if isinstance(cls, ast.ClassDef)
                    for method in cls.body
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and method.name.startswith("test_")
                ]
                self.assertEqual(len(cases), len(set(cases)), "Duplicate test definition")
                self.assertEqual(len(cases), count)

    def test_capture_guard_report_requires_all_cases(self):
        def grade(count):
            data = dict(suite="capture-guards", synthetic=True, checks=count, failures=0)
            return self.kit["summary"]("NOVA_BENCHMARK " + json.dumps(data), "capture-guards")

        self.assertEqual(grade(15), 15)
        for count in (11, 14, 16):
            with self.subTest(count=count), self.assertRaises(ValueError):
                grade(count)

    def test_empty_and_short_suites_cannot_pass_with_a_zero_exit_code(self):
        parse = self.kit["summary"]

        def report(count):
            cases = "".join(f"test_{i} (__main__.Cases.test_{i}) ... ok\r\n" for i in range(count))
            return cases + f"Ran {count} tests in 0.5s\r\n\r\nOK\r\n"

        self.assertEqual(parse(report(3), "unit-strokes"), 3)
        self.assertEqual(parse(report(4), "unit-strokes", windows=True), 4)
        with self.assertRaises(ValueError):
            parse(report(3), "unit-strokes", windows=True)
        for name, count in self.kit["UNIT_COUNTS"].items():
            suite = "unit-" + name
            data = report(count)
            self.assertEqual(parse(data, suite), count)
            for incorrect in (
                "",
                "OK",
                report(0),
                report(count - 1),
                data + data,
                data.replace("test_1 ", "test_0 ").replace(".test_1)", ".test_0)"),
                data.replace("OK", "OK (skipped=1)"),
                data.replace("OK", "FAILED"),
                data.replace("... ok", "... expected failure"),
                data.replace("... ok", "... skipped old OS"),
            ):
                with self.subTest(suite=suite, head=incorrect[:16]), self.assertRaises(ValueError):
                    parse(incorrect, suite)

    def test_launcher_reports_both_cli_and_gui(self):
        parse = self.kit["summary"]
        sample = dict(
            suite="launcher",
            checks=9,
            failures=0,
            idle=False,
            flags=["--help", "--version", "--check-settings", "--unknown"],
            window_checks=["opened", "stable", "post-close", "exit", "gone"],
        )

        def grade(**overrides):
            return parse("NOVA_BENCHMARK " + json.dumps(sample | overrides), "launcher")

        self.assertEqual(grade(), 9)
        for incomplete in (dict(flags=[]), dict(window_checks=["opened"]), dict(idle=True), dict(checks=0)):
            with self.assertRaises(ValueError):
                grade(**incomplete)

    def test_extracted_kit_keeps_fixtures_outside_application(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            self.kit["stage_kit"](APP, root)
            self.assertEqual({p.name for p in root.iterdir()}, {"tests", "diagnostics", "benchmarks", "docs"})
            for fixture in self.kit["FIXTURES"]:
                self.assertEqual((root / fixture).read_bytes(), (APP / fixture).read_bytes())
            for script in ("visual_workday", "meeting_content", "gate_mutants", "model_probe"):
                self.assertTrue((root / "tests" / (script + ".py")).is_file())
            self.assertEqual(
                set(root.rglob("*.jsonl")),
                {root / "benchmarks/meeting_content.jsonl", root / "benchmarks/meeting_review.jsonl"},
            )
            self.assertTrue((root / "tests/acceptance_baseline.json").is_file())
            self.assertEqual(
                (root / "docs/Windows practice.html").read_bytes(),
                (APP / "docs/Windows practice.html").read_bytes(),
            )
            # The Windows verifier stages the transferred kit a second time
            # before it runs. It must not depend on the builder checkout.
            with TemporaryDirectory() as scratch:
                copy = Path(scratch)
                self.kit["stage_kit"](root, copy)
                for name, _, _ in self.kit["plan"]("tls", windows=True):
                    self.assertTrue((copy / "tests" / (name + ".py")).is_file())

    def test_fail_closed_without_hiding_advisory_misses(self):
        parse = self.kit["summary"]
        good = dict(
            suite="workday-labels",
            checks=40,
            failures=0,
            challenge_failures=2,
            total_checks=200,
            controlled_decoder_checks=7,
            desktop=dict(checks=18, failures=0),
        )
        line = "NOVA_BENCHMARK " + json.dumps(good) + "\r\n"
        self.assertEqual(parse("NOVA_CASE {}\n" + line, good["suite"]), 40)
        for broken in ("", line * 2, "NOVA_BENCHMARK {", "NOVA_BENCHMARK {}"):
            with self.assertRaises(ValueError):
                parse(broken, good["suite"])
        for update in (
            dict(failures=1),
            dict(suite="other"),
            dict(skipped=1),
            dict(checks=0),
            dict(checks=True),
            dict(checks=1),
            dict(total_checks=199),
            dict(controlled_decoder_checks=0),
            dict(desktop=dict(checks=18, failures=1)),
        ):
            with self.assertRaises(ValueError):
                parse("NOVA_BENCHMARK " + json.dumps(good | update), good["suite"])

    def test_missed_target_and_timing_evidence_cannot_pass_as_fast(self):
        speed = self.kit["speed_summary"]
        for fast in (0, 3, 19, 20):
            values = [499.999999] * fast + [500.0] * (20 - fast)
            if fast < 20:
                values[-1] = 550.0
            record = dict(
                profile="e5_scroll",
                language="Auto",
                input="synthetic_audio",
                endpoint="test_window_repaint",
                trials=20,
                goal_ms=500,
                under=fast,
                met=fast == 20,
                elapsed_ms=values,
                by_language_ms={"EN": values[::2], "HE": values[1::2]},
            )
            warm = (
                json.dumps(
                    dict(trial=1, profile="warm_e5", outcome="response", full_ms=10, stage_ms={"local_ai": 10})
                )
                + "\n"
            )
            raw = warm + "".join(
                json.dumps(
                    dict(
                        trial=i + 2,
                        profile="e5_scroll",
                        outcome="painted",
                        full_ms=ms,
                        stage_ms=dict(
                            end=ms - 20, queue=1, speech=5, route=2, local_ai=3, check=4, dispatch=2, paint=3
                        ),
                        detail_ms=dict(inference_total=8.8, inference_overlap=6.0, warm=0.7),
                        language="Auto",
                        sample="HE" if i % 2 else "EN",
                    )
                )
                + "\n"
                for i, ms in enumerate(values)
            )
            marker = f"{fast}/20 under 500 ms\nNOVA_SPEED " + json.dumps(record)
            status = 0 if fast == 20 else 3
            self.assertEqual(speed(raw + marker, status), record)
            for broken, code in (
                (raw + marker, 3 - status),
                (raw + marker.replace('"goal_ms": 500', '"goal_ms": 100'), status),
                (raw.removeprefix(warm) + marker, status),
                (warm + raw + marker, status),
                (raw.replace('"response"', '"failed"', 1) + marker, status),
                (raw.replace('"trial": 2,', '"trial": 1,') + marker, status),
                (raw.replace('"HE"', '"EN"') + marker, status),
                (raw.replace('"painted"', '"sent"', 1) + marker, status),
                (raw.replace('"paint": 3', '"paint": 0', 1) + marker, status),
                (raw.replace('"inference_total": 8.8', '"inference_total": 0', 1) + marker, status),
                (raw.replace('"inference_overlap": 6.0', '"inference_overlap": 9', 1) + marker, status),
                (raw.replace('"local_ai": 3', '"local_ai": 1', 1) + marker, status),
                (raw.replace('"warm": 0.7', '"clock_unknown": 0', 1) + marker, status),
                (raw + "NOVA_SPEED " + json.dumps(record | dict(by_language_ms={"EN": values})), status),
                (raw + marker, 1),
                (marker, status),
                (raw + marker + "\n" + marker, status),
                (raw + marker.replace('"trials": 20', '"trials": 1'), status),
                (raw + "20/20 under 500 ms", status),
                (raw + "NOVA_SPEED " + json.dumps(record | dict(elapsed_ms=values[:-1])), status),
                (raw + "NOVA_SPEED " + json.dumps(record | dict(elapsed_ms=[float("nan")] * 20)), status),
                (raw + "NOVA_SPEED " + json.dumps(record | dict(under=20 - fast, met=fast != 20)), 3 - status),
            ):
                with self.assertRaises(ValueError):
                    speed(broken, code)

    def test_native_journeys_pin_order_and_supported_display(self):
        build = dict(
            version="1.1.0", manifest_sha256="a" * 64, executable_sha256="b" * 64, suite_sha256="c" * 64
        )
        record = dict(
            **build,
            suite="native-journeys",
            checks=10,
            planned=10,
            failures=0,
            completed=[
                "wrong-digit",
                "mixed-dictation",
                "start of text",
                "select to end of line",
                "end of text",
                "click-focus",
                "stale-approval",
                "second-field",
                "wheel-down",
                "wheel-up",
            ],
            scope="native-disposable-desktop",
            real_input_authorized=True,
            synthetic_confirmation=True,
            proposals=11,
            authorized_dispatches=9,
            windows_version="10.0.22631",
            windows_build=22631,
            qt_displays=1,
            windows_displays=1,
            logical_geometry=[0, 0, 1280, 800],
            scale=1.0,
            window_dpi=96,
        )

        def grade(**changes):
            line = "NOVA_BENCHMARK " + json.dumps(record | changes)
            return self.kit["summary"](line, record["suite"], windows=True, build=build)

        self.assertEqual(grade(), 10)
        for mutation in (
            dict(completed=list("0123456789")),
            dict(completed=record["completed"][::-1]),
            dict(completed=record["completed"] + ["wheel-up"]),
            dict(windows_build=888),
            dict(windows_displays=2),
            dict(qt_displays=True),
            dict(window_dpi=144),
            dict(logical_geometry=[0, 0, 500, 500]),
            dict(scale=1.25),
        ):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                grade(**mutation)

    def test_native_desktop_needs_both_capture_modes(self):
        count = self.kit["UNIT_COUNTS"]["desktop"]
        tests = "".join(f"test_{i} (__main__.Cases.test_{i}) ... ok\n" for i in range(count))
        tests += f"Ran {count} tests in 0.5s\n\nOK\n"
        evidence = " Desktop check passed. The temporary window verified the exact text.\n"
        self.assertEqual(
            self.kit["summary"](
                "controls" + evidence + "images" + evidence + tests, "unit-desktop", windows=True
            ),
            count,
        )
        for incomplete in ("", "controls" + evidence, "images" + evidence):
            with self.assertRaises(ValueError):
                self.kit["summary"](incomplete + tests, "unit-desktop", windows=True)

    def test_offline_evidence_cannot_be_replaced_with_timing_only(self):
        steps = [
            "1,230 files verified by SHA-256.",
            "134 offline voice clips read. Nothing was played.",
            "934 rows · 0 failures, 0 newly missed challenge routes.",
            "URL format and HTTP consent validated.",
            "Microphone library loaded and both local Whisper samples recognized.",
            "English and Hebrew wake words and scroll commands matched.",
            "Key words recognized in English, Hebrew and mixed meeting samples.",
            "Voice to preview, with zero model calls and a verified local client.",
            "Typed task, sample frame, streamed reply and simulated click.",
            "Controls-only task and JSON reply.",
            "Redirect and invalid authorization refused.",
            "Local screen reader found Continue and refused a missing label.",
            "Local phase: no external connections or name lookups observed by the Python diagnostic.",
        ]
        timing = "NOVA_SPEED {}"
        results = ["PASS   " + step for step in steps] + [
            "Offline check passed in 20.0 seconds. Speed target met. Saved server not tested."
        ]
        check = self.kit["offline_summary"]
        check("\n".join([*results, timing]))
        phase = "\n".join([*results, timing, "NOVA_TIMING_EXIT self-test 0"])
        offline_evidence(phase + "\nPASS   Later unrelated phase", True)
        offline_evidence(phase.replace("target met", "target missed"), False)
        for invalid in (
            phase.replace(results[0], ""),
            phase.replace("PASS   134", "FAIL   134"),
            phase.replace("target met", "target missed"),
        ):
            with self.assertRaises(ValueError):
                offline_evidence(invalid, True)
        for line in results:
            with self.subTest(omitted=line), self.assertRaises(ValueError):
                check("\n".join([item for item in results if item != line] + [timing]))
        with self.assertRaises(ValueError):
            check(timing)

    def test_activation_is_required_except_for_explicit_wine_fallback(self):
        def grade(**changes):
            row = dict(
                suite="everyday-desktop",
                checks=22,
                failures=0,
                native_switch=True,
                blocked_send=True,
                partial_cleanup=True,
                nonbrowser_rejected=True,
                activation=dict(attempted=1, successful=1, wine_fallback=0),
            )
            return self.kit["summary"]("NOVA_BENCHMARK " + json.dumps(row | changes), row["suite"])

        self.assertEqual(grade(), 22)
        fallback = dict(
            checks=21,
            wine=True,
            wine_high_integrity_fixture=True,
            native_switch=False,
            activation=dict(attempted=1, successful=0, wine_fallback=1),
        )
        self.assertEqual(grade(**fallback), 21)
        for bad in (
            dict(checks=21),
            dict(partial_cleanup=False),
            fallback | dict(wine=False),
            fallback | dict(checks=22),
            fallback | dict(activation={}),
        ):
            with self.assertRaises(ValueError):
                grade(**bad)

    def test_commands_reconcile_advisory_misses_with_independent_replay(self):
        common = dict(
            rows=934,
            prompts=883,
            contextual_prompts=933,
            normalized_prompts=881,
            failed_rows=12,
            failed_prompts=12,
            failed_normalized_prompts=12,
            baseline_version=3,
            routing_errors=60,
            failures=0,
            active_rows=dict(required=734, required_correct=734, challenge=200, challenge_correct=188),
        )
        cli = dict(
            **common,
            suite="commands",
            checks=6538,
            unit="simulated text routes",
            challenge_regressions=[],
            required=dict(correct=3670),
            asleep=dict(correct=1868),
            rejects=dict(correct=1580),
            commands=dict(correct=3030, miss=60),
            challenge=dict(correct=940, miss=60),
        )
        audit = dict(
            **common,
            suite="acceptance-contract",
            checks=13,
            routing_checks=6538,
            routing_unit="simulated text routes",
            pinned_challenge_routes=940,
            gained_challenge_routes=[],
            lost_challenge_routes=[],
        )
        routing = {}

        def grade(record):
            return self.kit["summary"]("NOVA_BENCHMARK " + json.dumps(record), record["suite"], routing=routing)

        self.assertEqual(grade(cli), 6538)
        self.assertEqual(grade(audit), 13)
        for bad in (
            dict(suite="commands", checks=6538, failures=0),
            dict(cli, challenge=dict(correct=1000)),
            dict(cli, required=dict(correct=3669, wrong_command=1)),
            dict(cli, challenge_regressions=[["example", "hands"]]),
            dict(audit, lost_challenge_routes=[["example", "hands"]]),
            dict(audit, routing_errors=59, gained_challenge_routes=[["example", "hands"]]),
        ):
            with self.assertRaises(ValueError):
                grade(bad)

    def test_release_summary_must_cover_each_benchmark(self):
        counts = {k: n for k, n in self.kit["EXPECTED"].items() if k != "native-journeys"}
        log = "NOVA_RELEASE " + json.dumps(counts)
        self.assertEqual(release_counts(log), counts)
        for suite, old in (
            ("unit-flow_stress", 29),
            ("capture-guards", 11),
            ("capture-guards", 14),
            ("voice-boundary", 299),
            ("voice-boundary", 304),
        ):
            with self.subTest(suite=suite), self.assertRaises(ValueError):
                release_counts("NOVA_RELEASE " + json.dumps(counts | {suite: old}))
        del counts["resources"]
        for broken in ("", log * 2, "NOVA_RELEASE " + json.dumps(counts), log.replace(": 6538", ": 1")):
            with self.assertRaises(ValueError):
                release_counts(broken)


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
