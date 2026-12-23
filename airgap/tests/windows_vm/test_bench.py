"""Bench lifecycle with temporary files, simulated process exits and no VM, QMP or bridge."""

import io
import json
import os
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bench
from test_audit import PIN, RUN, Simulation

UUID = "11111111-2222-4333-8444-555555555555"


class BenchTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.parent = Path(temp.name).resolve()
        self.base = self.parent / "base"
        self.base.mkdir(mode=0o700)
        self.root = self.parent / "run"
        self.package = self.parent / "package.zip"
        self.package.write_bytes(b"fixture")
        self.commands = {}
        self.procs = {}
        self.serial = b"NOVA_DESKTOP_READY\r\n"
        self.trial_code = 0
        self.media_code = 0
        self.passed = True
        self.kvm = {"present": False, "enabled": False}
        self.log_profile = None
        self.malformed = False
        self.shutdown_failure = False
        self.enterContext(patch.object(bench.lab, "binary", return_value="/tools/qemu-system-x86_64"))
        self.probe = self.enterContext(
            patch.object(bench.lab, "probe", side_effect=lambda *cmd: [str(self.procs["lab"].pid)])
        )
        self.select = self.enterContext(
            patch.object(
                bench.lab,
                "acceleration",
                side_effect=lambda request, exe: "tcg" if request == "auto" else request,
            )
        )
        self.report_uuid = UUID
        self.report_accel = None
        self.clock = 0
        self.vm = Mock()
        self.vm.call.side_effect = self.qmp
        self.enterContext(patch.object(bench, "Lab", return_value=self.vm))
        self.enterContext(patch.object(bench, "socket_ready", return_value=True))
        self.control = self.enterContext(patch.object(bench, "control", side_effect=self.audio))
        self.enterContext(patch.object(bench, "print"))
        self.enterContext(patch.object(bench.time, "sleep", self.sleep))
        self.enterContext(patch.object(bench.time, "monotonic", lambda: self.clock))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=self.start))
        self.enterContext(patch.object(os, "killpg", side_effect=self.kill))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.cold = ["--base", self.base, "--run", self.root]
        self.attach = ["--attach", self.root, "--desktop-ready"]

    def sleep(self, delta):
        self.clock += delta

    def qmp(self, command):
        if command == "query-uuid":
            return {"UUID": UUID}
        if command == "query-kvm":
            if self.kvm is None:
                raise RuntimeError("QMP refused query-kvm.")
            return self.kvm
        self.assertIn(command, ("system_powerdown", "quit"))
        if self.shutdown_failure:
            raise RuntimeError("Shutdown failed")
        self.procs["lab"].returncode = 0

    def audio(self, command):
        self.assertIn(command, ("!peer", "!status"))
        return ["uuid=" + UUID] if command == "!peer" else ["idle pos=0 total=0 mic=0 speaker=0"]

    def kill(self, pid, sig):
        self.assertIn(sig, (signal.SIGINT, signal.SIGTERM))
        next(p for p in self.procs.values() if p.pid == pid).returncode = -sig

    def prepare(self):
        self.root.mkdir(mode=0o700)
        (self.root / "guest.log").write_bytes(self.serial)

    def start(self, argv, cwd, stdin, stdout, stderr, start_new_session, env):
        self.assertTrue(start_new_session)
        self.assertEqual(stdin, subprocess.DEVNULL)
        self.assertEqual(stderr, subprocess.STDOUT)
        name = Path(stdout.name).stem
        self.commands[name] = argv
        proc = Mock(pid=100 + len(self.procs), returncode=None)
        self.procs[name] = proc
        proc.poll.side_effect = lambda: proc.returncode
        proc.wait.side_effect = lambda **kwargs: proc.returncode
        if name == "lab":
            self.assertIn("media", self.procs)
            selected = argv[argv.index("--accel") + 1]
            actual = self.log_profile or selected
            stdout.write(f"QEMU profile: {actual} (requested {selected})\n".encode())
            stdout.flush()
            self.prepare()
            (self.root / "win.pid").write_bytes(b"12345\n")
        elif name == "media":
            dest = argv[argv.index("--output") + 1]
            dest.write_bytes(b"test")
            mode = argv[argv.index("--matrix") + 1] if "--matrix" in argv else None
            dest.with_suffix(".json").write_text(json.dumps(dict(run=RUN, zip=PIN, matrix=mode)))
            proc.returncode = self.media_code
        elif name == "test":
            self.assertTrue((cwd / argv[3]).is_file())
            folder = cwd / ("run-" + RUN)
            self.assertEqual(env["NOVA_BENCH_UUID"], UUID)
            self.child_accel = env["NOVA_BENCH_ACCEL"]
            mode = argv[argv.index("--matrix") + 1] if "--matrix" in argv else None
            sim = Simulation(folder, argv[argv.index("--scenario") + 1], mode)
            folder.chmod(0o700)
            for row in (sim.trace[0], sim.report):
                row.update(guest_uuid=self.report_uuid, emulated="--emulated" in argv)
            accel = self.report_accel or self.child_accel
            sim.report["accel"] = accel
            if "accel" in sim.trace[0]:
                sim.trace[0]["accel"] = accel
            sim.report["passed"] = self.passed
            if self.malformed:
                # Simulate a false success with the correct hash over an incomplete Stop.
                sim.trace.pop()
            sim.save()
            proc.returncode = self.trial_code
        else:
            self.assertEqual(name, "bridge")
            self.assertEqual(cwd, self.root)
        return proc

    def cli(self, *opts):
        args = bench.parse(list(map(str, [self.package, "--sha256", PIN, *opts])))
        self.job = bench.Bench(args)
        self.job.execute()

    def report(self):
        for child in self.procs.values():
            child.wait.assert_called()
        return json.loads((self.job.logs / "bench.json").read_text())

    def test_cold_sequence_and_cleanup(self):
        self.cli(
            *self.cold,
            "--serial-ready",
            "--accel",
            "icount",
            "--scenario",
            "buttons",
            "--matrix",
            "clean",
            "--emulated",
            "--film",
        )
        self.assertEqual(list(self.commands), ["media", "lab", "bridge", "test"])
        self.assertEqual(self.commands["lab"][-2:], ["--accel", "icount"])
        self.assertEqual(
            self.commands["bridge"][-4:], ["qmp.sock", bench.HERE.parent / "vm_audio", "-", "mic.sock"]
        )
        self.assertEqual(self.commands["media"][-2:], ["--matrix", "clean"])
        self.assertEqual(
            self.commands["test"][4:],
            [
                "--desktop-ready",
                "--scenario",
                "buttons",
                "--matrix",
                "clean",
                "--film",
                "--emulated",
            ],
        )
        self.vm.call.assert_called_with("system_powerdown")
        report = self.report()
        self.assertTrue(report["passed"])
        self.assertIn("serial_ready", report["elapsed_ms"])
        self.assertIn("lab_stopped", report["elapsed_ms"])

    def test_operator_screen_required(self):
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", side_effect=["retry", "stop"]),
        ):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                self.cli(*self.cold, "--speaker")
        self.assertEqual(self.vm.screenshot.call_count, 2)
        self.assertEqual(self.commands["bridge"][-2], "speaker.raw")
        self.assertNotIn("test", self.commands)
        self.assertFalse(self.report()["passed"])

    def test_unready_timeout_never_sends_keys(self):
        self.serial = b"old NOVA_DESKTOP_READY\nNOVA_DESKTOP_READY"
        with self.assertRaisesRegex(RuntimeError, "Timeout"):
            self.cli(*self.cold, "--serial-ready", "--boot-timeout", "1")
        self.assertNotIn("test", self.commands)
        self.assertFalse(self.report()["passed"])
        self.vm.call.assert_called_with("system_powerdown")

    def test_fresh_invocation_required(self):
        for opts in (
            self.cold + ["--desktop-ready"],
            self.attach[:-1],
            self.attach + ["--accel", "tcg"],
            self.attach + ["--serial-ready"],
            self.attach + ["--speaker"],
            self.attach + ["--discard"],
        ):
            with self.assertRaises(SystemExit):
                self.cli(*opts)
        self.prepare()
        with self.assertRaisesRegex(RuntimeError, "fresh run"):
            self.cli(*self.cold, "--serial-ready")
        self.assertFalse(self.commands)

    def test_attach_never_controls_lifecycle(self):
        self.prepare()
        self.cli(*self.attach)
        self.assertEqual(list(self.commands), ["media", "test"])
        self.assertTrue(self.report()["passed"])
        self.assertTrue(all(c.args[0] in ("query-uuid", "query-kvm") for c in self.vm.call.call_args_list))

    def test_attach_refuses_peer_mismatch(self):
        self.prepare()
        self.control.side_effect = lambda command: ["uuid=wrong"]
        with self.assertRaisesRegex(RuntimeError, "different VM"):
            self.cli(*self.attach)
        self.assertFalse(self.commands)
        self.assertFalse(self.report()["passed"])
        self.vm.call.assert_called_once_with("query-uuid")

    def test_failed_test_report_overrides_zero_exit(self):
        self.prepare()
        self.passed = False
        with self.assertRaisesRegex(RuntimeError, "mismatched"):
            self.cli(*self.attach)
        self.assertFalse(self.report()["passed"])
        self.vm.call.assert_called_with("query-kvm")

    def test_nonzero_test_exit_requires_shutdown(self):
        self.trial_code = 2
        with self.assertRaisesRegex(RuntimeError, "test exited"):
            self.cli(*self.cold, "--serial-ready")
        self.assertFalse(self.report()["passed"])
        self.vm.call.assert_called_with("system_powerdown")

    def test_uuid_mismatch_fails_even_if_trial_passes(self):
        self.prepare()
        self.report_uuid = "different"
        with self.assertRaisesRegex(RuntimeError, "mismatched"):
            self.cli(*self.attach)
        self.assertFalse(self.report()["passed"])

    def test_test_deadline_interrupts_controller_only_on_attachment(self):
        self.prepare()
        self.trial_code = None
        with self.assertRaisesRegex(RuntimeError, "Timeout"):
            self.cli(*self.attach, "--test-timeout", "1")
        self.assertEqual(self.procs["test"].returncode, -signal.SIGINT)
        self.assertFalse(self.report()["passed"])
        self.vm.call.assert_called_with("query-kvm")

    def test_change_of_vm_during_shutdown_prevents_powerdown(self):
        calls = iter([UUID, UUID, UUID, "91111111-2222-4333-8444-555555555555"])
        self.vm.call.side_effect = lambda command: {"UUID": next(calls)}
        with self.assertRaisesRegex(RuntimeError, "Changed VM at shutdown"):
            self.cli(*self.cold, "--serial-ready")
        self.assertFalse(self.report()["passed"])
        self.assertTrue(all(c.args[0] in ("query-uuid", "query-kvm") for c in self.vm.call.call_args_list))

    def test_failed_media_reaps_lab(self):
        self.media_code = 3
        with self.assertRaisesRegex(RuntimeError, "media exited"):
            self.cli(*self.cold, "--serial-ready")
        self.assertNotIn("test", self.commands)
        self.assertFalse(self.report()["passed"])
        self.assertEqual(self.procs["lab"].returncode, -signal.SIGTERM)

    def test_auto_fallback_pins_tcg(self):
        self.cli(*self.cold, "--serial-ready")
        self.select.assert_called_once_with("auto", "/tools/qemu-system-x86_64")
        self.assertEqual(self.commands["lab"][-2:], ["--accel", "tcg"])
        self.assertEqual(self.child_accel, "tcg")
        report = self.report()
        self.assertEqual(report["requested_accel"], "auto")
        self.assertEqual(report["accel"], "tcg")
        self.assertIn("audit_verified", report["elapsed_ms"])

    def test_false_success_with_rehashed_incomplete_stop_fails(self):
        self.prepare()
        self.malformed = True
        with self.assertRaisesRegex(RuntimeError, "Expected passed"):
            self.cli(*self.attach)
        self.assertFalse(self.report()["passed"])
        self.assertNotIn("audit_verified", self.report()["elapsed_ms"])

    def test_attach_kvm_requires_present_and_enabled(self):
        self.prepare()
        self.kvm = dict(present=True, enabled=True)
        self.cli(*self.attach)
        self.assertEqual(self.child_accel, "kvm")
        self.assertEqual(self.report()["accel"], "kvm")
        self.select.assert_not_called()

    def test_required_latency_rejects_emulation_after_functional_pass(self):
        with self.assertRaisesRegex(RuntimeError, "Required visible feedback"):
            self.cli(*self.cold, "--serial-ready", "--accel", "icount", "--require-latency")
        report = self.report()
        self.assertTrue(report["passed"])
        self.assertTrue(report["require_latency"])
        self.assertIsNone(report["latency_passed"])
        self.assertTrue((self.job.logs / "junit.xml").is_file())

    def test_attach_unsupported_unverified(self):
        self.prepare()
        self.kvm = None
        self.cli(*self.attach)
        self.assertEqual(self.report()["accel"], "unverified")
        self.assertEqual(self.child_accel, "unverified")

    def test_claimed_hardware_cannot_override_emulation(self):
        self.report_accel = "kvm"
        with self.assertRaisesRegex(RuntimeError, "mismatched trial"):
            self.cli(*self.cold, "--serial-ready", "--accel", "icount")
        self.assertEqual(self.child_accel, "icount")
        self.assertEqual(self.report()["accel"], "icount")
        self.assertFalse(self.report()["passed"])

    def test_kvm_proof_rejects_coercion(self):
        for value in (
            {"present": True, "enabled": 1},
            {"enabled": True},
            {"present": False, "enabled": True},
            {},
        ):
            self.kvm = value
            self.assertFalse(bench.kvm_active(self.vm))

    def test_hardware_preflight_cannot_override_guest(self):
        with self.assertRaisesRegex(RuntimeError, "KVM not confirmed"):
            self.cli(*self.cold, "--serial-ready", "--accel", "kvm")
        self.assertNotIn("test", self.commands)
        self.assertEqual(self.report()["accel"], "unverified")
        self.assertFalse(self.report()["passed"])

    def test_profile_mismatch_stops_before_keys(self):
        self.log_profile = "hvf"
        with self.assertRaisesRegex(RuntimeError, "inconsistent launcher profile"):
            self.cli(*self.cold, "--serial-ready")
        self.assertNotIn("test", self.commands)
        self.assertFalse(self.report()["passed"])

    def test_discard_refuses_unrelated_process(self):
        self.probe.side_effect = lambda *args: ["42"]
        with self.assertRaisesRegex(RuntimeError, "not owned"):
            self.cli(*self.cold, "--serial-ready", "--discard")
        self.assertFalse(self.report()["passed"])
        self.vm.call.assert_not_called()

    def test_owned_guest_must_still_be_owned_at_quit(self):
        self.probe.side_effect = [["101"], ["101"], ["101"], ["42"]]
        with self.assertRaisesRegex(RuntimeError, "not owned"):
            self.cli(*self.cold, "--serial-ready", "--discard")
        self.assertFalse(self.report()["passed"])
        self.assertTrue(all(c.args[0] == "query-uuid" for c in self.vm.call.call_args_list))

    def test_discard_only_quits_owned_guest(self):
        self.cli(*self.cold, "--serial-ready", "--discard")
        self.vm.call.assert_called_with("quit")
        report = self.report()
        self.assertIn("quit_requested", report["elapsed_ms"])
        self.assertNotIn("powerdown_requested", report["elapsed_ms"])
        self.assertTrue(report["discard"])
        self.probe.assert_called_with("/bin/ps", "-p", "12345", "-o", "ppid=")
        self.assertTrue(report["passed"])

    def test_primary_failure_survives_cleanup_failure(self):
        self.shutdown_failure = True
        self.trial_code = 1
        with self.assertRaisesRegex(RuntimeError, "test exited") as raised:
            self.cli(*self.cold, "--serial-ready")
        report = self.report()
        self.assertIn("test exited", report["failure"])
        self.assertIn("Shutdown failed", report["cleanup_errors"][0])
        self.assertIn("Shutdown failed", raised.exception.__notes__[0])

    def test_serial_partial_lines(self):
        stream = io.BytesIO(b"a\nNOVA_DESKTOP_")
        self.assertFalse(bench.beacon(stream))
        self.assertEqual(stream.tell(), 2)
        stream.seek(0, 2)
        stream.write(b"READY\n")
        stream.seek(2)
        self.assertTrue(bench.beacon(stream))
        with self.assertRaisesRegex(RuntimeError, "Oversized"):
            bench.beacon(io.BytesIO(b"x" * 65537))


if __name__ == "__main__":
    unittest.main()
