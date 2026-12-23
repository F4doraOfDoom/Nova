"""Run a pinned Windows QA kit on a fresh cold boot or an explicitly trusted live lab."""

import argparse
import fcntl
import json
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import time
from contextlib import ExitStack, chdir, closing
from pathlib import Path
from uuid import UUID

import audit
import lab
from console import Lab, check
from media import HERE, sha256
from run import control


def parse(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("zip", type=Path)
    parser.add_argument("--sha256", required=True, type=str.lower)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--base", type=Path, help="Sealed base for a cold boot")
    mode.add_argument("--attach", type=Path, help="Existing private run directory with a paired bridge")
    parser.add_argument("--run", type=Path, help="Fresh private run path for a cold boot")
    parser.add_argument("--accel", choices=lab.ACCELS)
    parser.add_argument(
        "--discard", action="store_true", help="Quit only this new disposable guest without ACPI"
    )
    parser.add_argument("--bridge-python", type=Path, help="Absolute Python executable for audio/bridge.py")
    parser.add_argument(
        "--speaker", action="store_true", help="Opt in to recording virtual output on cold boot"
    )
    parser.add_argument("--serial-ready", action="store_true", help="Require the provisioned cold boot beacon")
    parser.add_argument("--desktop-ready", action="store_true", help="I verified this attached test desktop")
    parser.add_argument(
        "--scenario", choices=("smoke", "scroll", "edit", "buttons", "refusals", "full"), default="smoke"
    )
    parser.add_argument("--matrix", choices=("smoke", "clean", "full"))
    parser.add_argument("--film", action="store_true")
    parser.add_argument("--emulated", action="store_true")
    parser.add_argument(
        "--require-latency",
        action="store_true",
        help="Fail on missing, ineligible or ≥500 ms direct, review-prompt or post-confirmation feedback",
    )
    parser.add_argument("--boot-timeout", type=int, default=1800, help="Cold startup deadline in seconds")
    parser.add_argument("--test-timeout", type=int, default=7200, help="Controller deadline in seconds")
    args = parser.parse_args(argv)
    if not re.fullmatch("[a-f0-9]{64}", args.sha256):
        parser.error("Supply the expected ZIP SHA-256.")
    if min(args.boot_timeout, args.test_timeout) < 1:
        parser.error("Use positive timeouts.")
    if args.attach:
        if not args.desktop_ready:
            parser.error("--attach requires explicit --desktop-ready confirmation for this run.")
        if args.run or args.accel or args.serial_ready or args.bridge_python or args.speaker or args.discard:
            parser.error("Boot and bridge settings cannot be used with --attach.")
    elif not args.run or args.desktop_ready:
        parser.error("Cold boot requires --run and a fresh readiness check. Omit --desktop-ready.")
    return args


def kvm_active(vm):
    try:
        status = vm.call("query-kvm")
    except RuntimeError as exc:
        if str(exc) == "QMP refused query-kvm.":
            return False
        raise
    return isinstance(status, dict) and status.get("present") is True and status.get("enabled") is True


def socket_ready(path):
    if not os.path.lexists(path):
        return False
    info = path.lstat()
    check(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), f"Unsafe socket {path.name}")
    return True


def beacon(stream):
    # Only complete lines from this cold boot count. Retain partial lines for the next poll.
    for _ in range(512):
        pos = stream.tell()
        line = stream.readline(65537)
        check(len(line) <= 65536, "Oversized guest serial line")
        if not line.endswith(b"\n"):
            stream.seek(pos)
            break
        if line in (b"NOVA_DESKTOP_READY\n", b"NOVA_DESKTOP_READY\r\n"):
            return True
    return False


def stop(proc, interrupt=False):
    if proc.poll() is None:
        # lab.py handles SIGTERM and reaps its own QEMU and TPM sessions.
        try:
            os.killpg(proc.pid, signal.SIGINT if interrupt else signal.SIGTERM)
            proc.wait(timeout=40)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait()


class Bench:
    def __init__(self, args):
        self.args = args
        self.root = args.attach or args.run
        self.token = secrets.token_hex(8)
        self.logs = (args.attach or self.root.parent) / ("bench-" + self.token)
        self.kit = "kit-" + self.token + ".iso"
        self.start = time.monotonic()
        self.processes = {}
        self.uuid = None
        self.selected = None
        self.qemu_pid = None
        self.stack = ExitStack()
        self.report = dict(
            passed=False,
            mode="attach" if args.attach else "cold",
            run_dir=str(self.root),
            zip=args.sha256,
            scenario=args.scenario,
            matrix=args.matrix,
            emulated=args.emulated,
            requested_accel=None if args.attach else args.accel or "auto",
            accel="unverified",
            discard=args.discard,
            require_latency=args.require_latency,
            latency_passed=None,
            elapsed_ms={},
        )

    def mark(self, phase):
        elapsed = round((time.monotonic() - self.start) * 1000)
        self.report["elapsed_ms"][phase] = elapsed
        print(f"{elapsed:>8} ms  {phase}", flush=True)

    def spawn(self, name, argv, cwd):
        env = None
        if name == "test":
            env = dict(os.environ, NOVA_BENCH_UUID=str(self.uuid), NOVA_BENCH_ACCEL=self.report["accel"])
        with (self.logs / (name + ".log")).open("xb") as log:
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
            )
        self.processes[name] = proc
        self.stack.callback(stop, proc)
        self.mark(name + "_started")
        return proc

    def healthy(self):
        for name, proc in self.processes.items():
            code = proc.poll()
            if code is None:
                continue
            check(name in ("media", "test") and code == 0, f"{name} exited with {code}. See {name}.log")
            if name + "_finished" not in self.report["elapsed_ms"]:
                self.mark(name + "_finished")

    def until(self, predicate, phase, deadline):
        while True:
            self.healthy()
            check(time.monotonic() < deadline, f"Timeout waiting for {phase}")
            if predicate():
                self.healthy()
                self.mark(phase)
                return
            time.sleep(0.2)

    def require_owned(self):
        # lab.py starts QEMU directly. A name or an untrusted pidfile alone
        # cannot authorize powerdown when two launches race for a fresh path.
        proc = self.processes["lab"]
        check(proc.poll() is None and not self.args.attach, "No owned disposable launcher")
        pidfile = self.root / "win.pid"
        lab.regular(pidfile)
        with lab.open_regular(pidfile) as stream:
            pid = stream.read(32).strip()
        check(re.fullmatch(rb"[1-9][0-9]{0,9}", pid), "Invalid QEMU pidfile")
        check(self.qemu_pid in (None, pid), "QEMU process changed")
        lines = lab.probe("/bin/ps", "-p", pid.decode("ascii"), "-o", "ppid=")
        check(len(lines) == 1 and lines[0].strip() == str(proc.pid), "QEMU is not owned by this launcher")
        self.qemu_pid = pid

    def backend(self, vm):
        if self.args.attach:
            return "kvm" if kvm_active(vm) else "unverified"
        # Preflight fixes one explicit backend. lab.py must have launched that
        # exact profile, with no QEMU fallback list. For KVM require QMP too.
        with lab.open_regular(self.logs / "lab.log") as log:
            markers = [line for line in log.read(65536).splitlines() if line.startswith(b"QEMU profile:")]
        expected = f"QEMU profile: {self.selected} (requested {self.selected})".encode("ascii")
        check(markers == [expected], "Missing or inconsistent launcher profile")
        if self.selected == "kvm":
            check(kvm_active(vm), "KVM not confirmed by the running VM")
        return self.selected

    def verify(self, paired=True):
        if not self.args.attach:
            self.require_owned()
        with chdir(self.root), closing(Lab()) as vm:
            peer = UUID(vm.call("query-uuid")["UUID"])
            check(peer.int and self.uuid in (None, peer), "Wrong or changed boot UUID")
            if paired:
                check(control("!peer") == [f"uuid={peer}"], "Audio bridge belongs to a different VM")
                status = control("!status")
                check(
                    len(status) == 1 and re.fullmatch(r"idle pos=\d+ total=\d+ mic=\d+ speaker=\d+", status[0]),
                    "Audio bridge busy or invalid status",
                )
            first = self.uuid is None
            self.uuid = peer
            self.report["guest_uuid"] = str(peer)
            accel = self.backend(vm)
            if first:
                self.report["accel"] = accel
                note = {
                    "tcg": "software emulation, non-real-time",
                    "icount": "instruction clock, non-real-time",
                    "unverified": "unknown backend, timing unscored",
                }.get(accel, "hardware acceleration, timing still requires evidence")
                print(f"VM backend {accel} ({note})", flush=True)
            else:
                check(accel == self.report["accel"], "Changed accelerator evidence")

    def reserve(self):
        lab.private(self.root)
        lab.regular(self.root / "guest.log")
        stream = self.stack.enter_context(lab.open_regular(self.root / "guest.log"))
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return stream

    def build(self):
        args = self.args
        command = [
            sys.executable,
            "-B",
            HERE / "media.py",
            args.zip,
            "--sha256",
            args.sha256,
            "--output",
            self.logs / self.kit,
        ]
        if args.matrix:
            command.extend(["--matrix", args.matrix])
        return self.spawn("media", command, self.logs)

    def boot(self, deadline):
        args = self.args
        self.spawn(
            "lab",
            [
                sys.executable,
                "-B",
                HERE / "lab.py",
                "run",
                "--base",
                args.base,
                "--run",
                self.root,
                "--accel",
                self.selected,
            ],
            self.logs,
        )
        self.until(
            lambda: (
                all(socket_ready(self.root / name) for name in ("qmp.sock", "vm.sock"))
                and (self.root / "guest.log").exists()
                and (self.root / "win.pid").exists()
            ),
            "qmp_ready",
            deadline,
        )
        serial = self.reserve()
        self.verify(paired=False)
        self.spawn(
            "bridge",
            [
                args.bridge_python or sys.executable,
                "-B",
                HERE / "audio/bridge.py",
                "qmp.sock",
                HERE.parent / "vm_audio",
                "speaker.raw" if args.speaker else "-",
                "mic.sock",
            ],
            self.root,
        )
        self.until(lambda: socket_ready(self.root / "mic.sock"), "bridge_ready", deadline)
        self.verify()
        if args.serial_ready:
            self.until(lambda: beacon(serial), "serial_ready", deadline)

    def confirm(self):
        for n in range(100):
            self.healthy()
            capture = f"ready-{self.token}-{n}.png"
            with chdir(self.root), closing(Lab()) as vm:
                check(UUID(vm.call("query-uuid")["UUID"]) == self.uuid, "Changed VM")
                vm.screenshot(capture)
            print(f"Inspect the private frame at {self.root / capture}", flush=True)
            answer = input(
                "Unlocked disposable NOVA-LAB, US keyboard, no personal data? READY / retry / stop: "
            )
            if answer == "READY":
                self.mark("operator_ready")
                return
            check(answer == "retry", "Desktop verification cancelled")
        raise RuntimeError("Desktop never confirmed")

    def publish(self):
        sidecar = Path(self.kit).with_suffix(".json")
        kit = json.loads((self.logs / sidecar).read_bytes())
        check(
            kit["zip"] == self.args.sha256
            and kit.get("matrix") == self.args.matrix
            and re.fullmatch("[0-9a-f]{16}", kit["run"]),
            "Unexpected media identity",
        )
        result = self.root / ("run-" + kit["run"]) / "result.json"
        check(not os.path.lexists(result.parent), "Reused trial ID")
        for name in (self.kit, sidecar):
            source = self.logs / name
            lab.regular(source)
            os.link(source, self.root / name)
            source.unlink()
        self.report["result"] = str(result)
        print(f"Trial result expected at {result}", flush=True)
        return result, kit["run"]

    def trial(self):
        args = self.args
        deadline = self.start + args.boot_timeout
        if args.attach:
            check(all(socket_ready(self.root / s) for s in ("vm.sock", "mic.sock")), "Missing lab sockets")
            self.reserve()
            self.verify()
            self.mark("attached")
        else:
            self.selected = lab.acceleration(args.accel or "auto", lab.binary("qemu-system-x86_64"))
            print(f"Preflight selected {self.selected} for {args.accel or 'auto'}", flush=True)
        media = self.build()
        if not args.attach:
            self.boot(deadline)
        self.until(lambda: media.poll() is not None, "kit_ready", deadline)
        result, run_id = self.publish()
        if not args.attach and not args.serial_ready:
            self.confirm()
        self.verify()
        self.healthy()
        command = [
            sys.executable,
            "-B",
            HERE / "run.py",
            self.kit,
            "--desktop-ready",
            "--scenario",
            args.scenario,
        ]
        if args.matrix:
            command.extend(["--matrix", args.matrix])
        if args.film:
            command.append("--film")
        if args.emulated:
            command.append("--emulated")
        test = self.spawn("test", command, self.root)
        self.until(lambda: test.poll() is not None, "trial_complete", time.monotonic() + args.test_timeout)
        lab.private(result.parent)
        lab.regular(result)
        lab.regular(result.parent / "trace.jsonl")
        report = audit.parse(audit.read(result, 128 << 10))
        check(
            report["passed"] is True
            and report["run"] == run_id
            and report["zip"] == args.sha256
            and report["scenario"] == args.scenario
            and report["emulated"] is args.emulated
            and report.get("accel") == self.report["accel"]
            and report["guest_uuid"] == str(self.uuid)
            and report.get("matrix", {}).get("mode") == args.matrix
            and report["trace"] == sha256(result.parent / "trace.jsonl"),
            "Failed or mismatched trial evidence",
        )

        proof = audit.verify(result.parent, args.sha256)
        check(
            proof["passed"] is True
            and proof["run"] == run_id
            and proof["zip"] == args.sha256
            and proof["guest_uuid"] == str(self.uuid)
            and proof["scenario"] == args.scenario
            and proof["emulated"] is args.emulated
            and proof.get("accel") == self.report["accel"]
            and proof["trace"] == report["trace"]
            and proof["matrix"] == report.get("matrix"),
            "Evidence audit does not match the requested trial",
        )
        from report import latency_verdict

        self.report["latency_passed"] = latency_verdict(self.report, proof.get("latency"))[2]
        self.mark("audit_verified")

    def shutdown(self):
        proc = self.processes.get("lab")
        if not proc or self.args.attach or not self.uuid:
            return
        self.require_owned()
        with chdir(self.root), closing(Lab()) as vm:
            check(UUID(vm.call("query-uuid")["UUID"]) == self.uuid, "Changed VM at shutdown")
            vm.call("quit" if self.args.discard else "system_powerdown")
        self.mark("quit_requested" if self.args.discard else "powerdown_requested")
        check(proc.wait(timeout=30 if self.args.discard else 120) == 0, "Lab shutdown failed")
        self.mark("lab_stopped")

    def execute(self):
        args = self.args
        lab.location(self.root)
        if args.attach:
            lab.private(self.root)
        else:
            lab.location(args.base)
            lab.private(args.base)
            check(not self.root.is_relative_to(args.base) and not os.path.lexists(self.root), "Use a fresh run")
            check(args.serial_ready or sys.stdin.isatty(), "Use a terminal for cold desktop confirmation")
            if args.bridge_python:
                check(
                    args.bridge_python.is_absolute() and os.access(args.bridge_python, os.X_OK),
                    "Expected an absolute Python executable",
                )
        args.zip = args.zip.absolute()
        lab.regular(args.zip, source=True)
        self.logs.mkdir(mode=0o700)
        path = self.logs / "bench.json"
        print(f"Private logs and bench report at {path}", flush=True)
        errors = []

        def attempt(fn, *args, **kwargs):
            try:
                fn(*args, **kwargs)
            except BaseException as exc:
                errors.append(exc)

        attempt(self.trial)
        if "test" in self.processes:
            # Give the controller a chance to cancel in-flight synthetic playback.
            attempt(stop, self.processes["test"], interrupt=True)
        attempt(self.shutdown)
        attempt(self.stack.close)
        self.mark("finished")
        self.report["exit_codes"] = {k: p.poll() for k, p in self.processes.items()}
        self.report["passed"] = not errors
        if errors:
            self.report["latency_passed"] = None
            self.report["failure"] = f"{type(errors[0]).__name__}: {errors[0]}"[:500]
            if len(errors) > 1:
                self.report["cleanup_errors"] = [f"{type(e).__name__}: {e}"[:500] for e in errors[1:]]

        def save():
            with path.open("x", encoding="ascii") as file:
                json.dump(self.report, file, indent=2)
                file.write("\n")
            from report import write

            write(self.logs, self.report)

        attempt(save)
        if errors:
            for extra in errors[1:]:
                note = f"Additional cleanup or reporting failure: {type(extra).__name__}: {extra}"[:500]
                errors[0].add_note(note)
                print(note, file=sys.stderr)
            raise errors[0]


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lab.interrupted)
    signal.signal(signal.SIGHUP, lab.interrupted)
    try:
        Bench(parse()).execute()
    except KeyboardInterrupt:
        sys.exit("Interrupted. The trial is incomplete.")
    except (OSError, ValueError, RuntimeError, KeyError, EOFError, subprocess.SubprocessError) as error:
        sys.exit(f"Bench failed: {error}")
