"""Render test-only synthetic evidence. No live guest, audio or credentials."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

import matrix
import report
from test_audit import PIN, RUN, Simulation, sha


class ReportTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.logs = self.root / "logs"
        self.logs.mkdir()
        self.folder = self.root / ("run-" + RUN)
        self.bench = dict(
            run_dir=str(self.root),
            mode="cold",
            scenario="smoke",
            passed=False,
            matrix=None,
            emulated=False,
            accel="unverified",
            discard=False,
            zip=PIN,
            elapsed_ms=dict(media_started=0, finished=100),
            exit_codes={},
        )

    def simulate(self, scenario="smoke", mode=None):
        sim = Simulation(self.folder, scenario, mode)
        self.bench.update(
            scenario=scenario,
            matrix=mode,
            result=str(self.folder / "result.json"),
            guest_uuid=sim.report["guest_uuid"],
            accel=sim.report["accel"],
            elapsed_ms=dict(
                media_started=0,
                lab_started=10,
                qmp_ready=1200,
                media_finished=1500,
                bridge_started=2000,
                bridge_ready=2100,
                serial_ready=3000,
                kit_ready=3020,
                test_started=3200,
                test_finished=99000,
                trial_complete=99001,
                audit_verified=99100,
                powerdown_requested=99500,
                lab_stopped=99800,
                finished=100000,
            ),
            exit_codes=dict(media=0, lab=0, test=0, bridge=-15),
            passed=True,
        )
        return sim

    def render(self):
        report.write(self.logs, self.bench)
        md = (self.logs / "report.md").read_text(encoding="utf-8")
        xml = ET.parse(self.logs / "junit.xml").getroot()
        self.assertEqual(int(xml.get("failures")), len(xml.findall("testcase/failure")))
        self.assertEqual(int(xml.get("tests")), len(xml))
        return md, xml

    def test_early_failure_is_red_without_raw_exception(self):
        self.bench.update(failure="password=secret /Users/private/name <tag>", scenario="secret")
        self.bench["exit_codes"] = dict(media=1)
        md, xml = self.render()
        self.assertIn("media.log", md)
        self.assertIn("FAILED OR INCOMPLETE", md)
        self.assertEqual(xml.get("failures"), "1")
        for fragment in ["password", "secret", "private/name", "tag", str(self.root)]:
            self.assertNotIn(fragment, md + ET.tostring(xml, encoding="unicode"))

    def test_cold_metrics_and_stop(self):
        self.simulate("full")
        md, xml = self.render()
        self.assertIn("Verify base and boot to QMP | 1,190", md)
        self.assertIn("Guest ZIP check | 100", md)
        self.assertIn("Extract release | 100", md)
        self.assertIn("ACPI shutdown | 300", md)
        self.assertIn("approve-mixed_tab", md)
        self.assertIn("he_stop", md)
        self.assertIn("Live microphone latency", md)
        self.assertNotIn("Nova, confirm", md)
        self.assertEqual(xml.get("failures"), "0")
        self.assertEqual(xml.get("time"), "100.000")
        self.assertEqual(len(xml.findall("testcase[@classname='desktop']")), 17)

    def test_attached_pass_and_first_effect(self):
        self.simulate()
        self.bench["mode"] = "attach"
        self.bench["elapsed_ms"] = dict(
            attached=5,
            media_started=10,
            media_finished=20,
            kit_ready=25,
            test_started=30,
            test_finished=20000,
            trial_complete=20001,
            audit_verified=20010,
            finished=20100,
        )
        self.bench["exit_codes"] = dict(media=0, test=0)
        md, xml = self.render()
        self.assertIn("Existing Windows VM", md)
        self.assertNotIn("ACPI shutdown", md)
        self.assertIn("`en_scroll_down` | 1,100 | 300 | — | 800", md)
        self.assertEqual(xml.get("failures"), "0")

    def test_declared_simulation_cannot_certify_a_run(self):
        self.simulate()
        self.bench["simulation"] = True
        md, xml = self.render()
        self.assertIn("Simulation only", md)
        self.assertEqual(xml.get("failures"), "1")
        self.assertEqual(xml.get("skipped"), "2")

    def test_known_misses_fail_individually_without_mutating_bench(self):
        self.simulate(mode="clean")
        md, xml = self.render()
        self.assertIn("UNMET EXPECTATIONS", md)
        self.assertIn("8 known misses", md)
        self.assertIn("1.250 guest ms", md)
        self.assertIn("6.375 guest ms", md)
        self.assertEqual(xml.get("failures"), "8")
        self.assertEqual(len(xml.findall("testcase[@classname='replay']")), 51)
        self.assertTrue(self.bench["passed"])
        self.assertNotIn("hullo", md)
        self.assertNotIn("hullo", ET.tostring(xml, encoding="unicode"))

    def test_failing_matrix_still_reports_regressions_without_guest_strings(self):
        sim = self.simulate(mode="smoke")
        self.bench["passed"] = sim.report["passed"] = False
        rows = []
        for i, item in enumerate(matrix.trials(matrix.BANK, "smoke")):
            heard = [] if item[2][0] == "reject" else [item[2]]
            if i == 0:
                heard = [["confirm", "do-not-publish"]]
            rows.append(matrix.record(RUN, "smoke", i, item, heard, 0.1))
        sim.report["matrix"] = summary = matrix.summary(RUN, "smoke", rows, 2)
        log = "".join(matrix.encode(row) + "\n" for row in [*rows, summary]).encode()
        (sim.folder / "matrix.jsonl").write_bytes(log)
        finish = next(row for row in sim.trace if row["kind"] == "matrix_finished")
        finish.update(sha256=sha(log), status=summary["status"])
        sim.save()
        md, xml = self.render()
        self.assertIn("false approval", md)
        self.assertEqual(xml.get("failures"), "2")
        self.assertNotIn("do-not-publish", md + ET.tostring(xml, encoding="unicode"))

    def test_rehashed_incomplete_stop_is_red(self):
        sim = self.simulate()
        sim.trace = sim.trace[:-1]
        sim.save()
        md, xml = self.render()
        self.assertNotIn("— PASS", md)
        self.assertGreater(int(xml.get("failures")), 0)

    def test_incomplete_shutdown_is_red(self):
        self.simulate()
        self.bench["elapsed_ms"].pop("lab_stopped")
        md, xml = self.render()
        self.assertIn("Check shutdown", md)
        self.assertEqual(xml.get("failures"), "1")

    def test_failed_child_cannot_be_green_with_valid_trace(self):
        self.simulate()
        self.bench["exit_codes"]["test"] = 2
        md, xml = self.render()
        self.assertNotIn("— PASS", md)
        self.assertEqual(xml.get("failures"), "1")

    def test_wrong_release_cannot_be_green(self):
        self.simulate()
        self.bench["zip"] = "0" * 64
        md, xml = self.render()
        self.assertNotIn("— PASS", md)
        self.assertEqual(xml.get("failures"), "1")

    def test_changed_replay_is_red(self):
        self.simulate(mode="smoke")
        (self.folder / "matrix.jsonl").write_text("{}\n")
        md, xml = self.render()
        self.assertIn("missing or invalid", md)
        self.assertEqual(xml.get("failures"), "1")

    def test_discard_phase_excludes_acpi(self):
        self.simulate()
        self.bench["discard"] = True
        times = self.bench["elapsed_ms"]
        times["quit_requested"] = times.pop("powerdown_requested")
        md, xml = self.render()
        self.assertIn("Disposable VM quit | 300", md)
        self.assertIn("Independent evidence audit | 99", md)
        self.assertNotIn("ACPI shutdown", md)
        self.assertEqual(xml.get("failures"), "0")

    def test_cleanup_errors_prevent_pass(self):
        self.simulate()
        self.bench["cleanup_errors"] = ["private transcript"]
        md, xml = self.render()
        self.assertIn("Cleanup also failed", md)
        self.assertNotIn("private transcript", md)
        self.assertEqual(xml.get("failures"), "1")

    def test_report_paths_are_exclusive(self):
        (self.logs / "report.md").write_text("original")
        with self.assertRaises(FileExistsError):
            report.write(self.logs, self.bench)
        self.assertEqual((self.logs / "report.md").read_text(), "original")


class LatencyTest(unittest.TestCase):
    def setUp(self):
        self.bench = dict(accel="kvm", scenario="full", emulated=False)
        self.data = dict(
            eligible=True,
            goal_ms=500,
            passes=True,
            reason="never publish private reasons",
            median_ms=200,
            p95_ms=None,
            rows=[
                dict(name="en_scroll_down", stage="direct", ms=100, passes=True),
                dict(name="approve-en_type_hello", stage="request", ms=410, passes=True),
                dict(name="approve-en_type_hello", stage="approval", ms=300, passes=True),
                dict(name="approve-en_type_hello", stage="total", ms=2134, passes=False),
            ],
        )

    def test_total_is_visible_and_required_for_end_to_end(self):
        status, lines, met = report.latency_verdict(self.bench, self.data)
        self.assertIs(met, False)
        self.assertEqual("LATENCY MISSED", status)
        self.assertIn("including approval | 0/1 | 1 | 2,134.000 ms", "\n".join(lines))
        text = "\n".join(lines)
        self.assertIn("2,134.000 ms", text)
        self.assertIn("2 samples", text)
        self.assertIn("Median **200.000 ms**", text)
        self.assertIn("P95 **Unavailable**", text)
        self.assertNotIn("private", text)

    def test_all_segments_and_total_must_strictly_beat_500(self):
        self.data["rows"][-1].update(ms=480, passes=True)
        for index in range(4):
            with self.subTest(index=index):
                row = self.data["rows"][index]
                previous = row["ms"]
                row["ms"] = 500
                self.assertIs(report.latency_verdict(self.bench, self.data)[2], False)
                row["ms"] = 499.999999
                self.assertIs(report.latency_verdict(self.bench, self.data)[2], True)
                row["ms"] = previous

    def test_emulation_and_no_evidence_never_score(self):
        for backend in ("unverified", "tcg", "icount"):
            self.bench["accel"] = backend
            status, lines, met = report.latency_verdict(self.bench, self.data)
            self.assertIsNone(met)
            self.assertIn("UNSCORED", status)
            self.assertNotIn("Under 500 ms", "\n".join(lines))
        self.bench["accel"] = "kvm"
        for bad in (None, {}, self.data | {"rows": []}, self.data | {"goal_ms": 501}):
            self.assertIsNone(report.latency_verdict(self.bench, bad)[2])

    def test_strict_gate_writes_failure_then_raises(self):
        self.data["rows"][1].update(ms=701, passes=False)
        bench = self.bench | dict(passed=True, require_latency=True, matrix=None, guest_uuid="demo", zip=PIN)
        proof = self.bench | dict(
            passed=True, cases=0, matrix=None, guest_uuid="demo", trace="0", latency=self.data
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(report, "complete", return_value=True),
            patch.object(
                report, "evidence", return_value=(Path(directory), dict(scenario="full", trace="0"), [])
            ),
            patch.object(report.audit, "verify", return_value=proof),
        ):
            with self.assertRaisesRegex(RuntimeError, "Required visible"):
                report.write(Path(directory), bench)
            text = (Path(directory) / "report.md").read_text(encoding="utf-8")
            self.assertIn("FUNCTIONAL PASS · LATENCY MISSED", text)
            xml = ET.parse(Path(directory) / "junit.xml").getroot()
            self.assertIsNotNone(xml.find("testcase[@classname='latency']/failure"))


if __name__ == "__main__":
    unittest.main()
