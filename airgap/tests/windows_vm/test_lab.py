"""Host-only lifecycle tests with no QEMU, subprocesses or real Windows state."""

import fcntl
import hashlib
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __package__:
    from . import lab
else:
    import lab


class LabTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.base = self.root / "base"
        self.run_dir = self.root / "run 1"
        self.code, self.template, self.iso = (self.root / name for name in ("c.fd", "v.fd", "Windows 11.iso"))
        for file in (self.code, self.template, self.iso):
            file.write_text(file.name)
        self.enterContext(patch.object(lab, "binary", side_effect=lambda name: "/tools/" + name))
        self.spawn = self.enterContext(
            patch.object(subprocess, "Popen", side_effect=AssertionError("real launch"))
        )

        def fake_image(argv, cwd, check):
            self.assertEqual(argv[:4], ["/tools/qemu-img", "create", "-f", "qcow2"])
            self.assertTrue(check)
            (cwd / lab.DISK).write_text("base" if cwd == self.base else "overlay")

        self.img = self.enterContext(patch.object(subprocess, "run", side_effect=fake_image))
        self.launch = self.enterContext(patch.object(lab, "launch"))
        self.output = self.enterContext(patch.object(lab, "print"))
        self.host = self.enterContext(patch.object(os, "uname"))
        self.host.return_value = SimpleNamespace(sysname="Darwin", machine="arm64")
        self.kvm = self.enterContext(patch.object(lab, "kvm_available", return_value=False))
        self.probe = self.enterContext(patch.object(lab, "probe", return_value=[]))
        self.install = ["--iso", self.iso]

    def cli(self, command, *args):
        lab.execute(lab.parse([command, "--base", str(self.base), *map(str, args)]))

    def init(self):
        self.cli("init", "--code", self.code, "--vars", self.template)

    def sealed(self):
        self.init()
        self.cli("setup", *self.install)
        (self.base / "tpm/tpm2-00.permall").write_text("persistent")
        self.cli("seal")

    def test_cold_run(self):
        self.sealed()
        self.assertEqual(self.base.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.img.call_args_list[0].args[0][-2:], [lab.DISK, "96G"])
        self.cli("run", "--run", self.run_dir)
        self.assertEqual(self.run_dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.img.call_args.kwargs["cwd"], self.run_dir)
        self.assertEqual(
            self.img.call_args.args[0][4:], ["-F", "qcow2", "-b", str(self.base / lab.DISK), lab.DISK]
        )
        self.assertEqual((self.run_dir / lab.DISK).read_text(), "overlay")
        self.assertEqual((self.base / lab.DISK).read_text(), "base")
        for name in ("code.fd", "vars.fd", "tpm/tpm2-00.permall"):
            original, new = self.base / name, self.run_dir / name
            self.assertEqual(original.stat().st_mode & 0o777, 0o400)
            self.assertEqual(original.read_bytes(), new.read_bytes())
            self.assertFalse(original.samefile(new))
            new.write_text("modified guest state")
        self.cli("run", "--run", self.root / "run 2")
        self.assertEqual((self.root / "run 2/vars.fd").read_text(), "v.fd")
        with self.assertRaises(ValueError):
            self.cli("run", "--run", self.run_dir)
        self.assertEqual(self.launch.call_count, 3)

    def test_device_contract(self):
        setup, run = lab.qemu(True, self.iso), lab.qemu(False)
        for cmd in (setup, run):
            self.assertEqual(cmd[cmd.index("-name") + 1], "Nova-Win11-Eval")
            self.assertIn("-nodefaults", cmd)
            self.assertIn("-no-user-config", cmd)
            self.assertEqual(cmd[cmd.index("-nic") + 1], "none")
            self.assertFalse(set(cmd) & {"-net", "-netdev", "-virtfs", "-fsdev", "-incoming", "-loadvm"})
            self.assertIn("ide-cd,id=kitdev,drive=kit,bus=ide.3", cmd)
            self.assertIn("media=cdrom,id=kit,if=none,readonly=on", cmd)
            self.assertEqual(sum(item.startswith("ide-cd,") for item in cmd), 3)
            self.assertIn("hda-duplex,audiodev=aud", cmd)
        self.assertEqual(setup[setup.index("-vnc") + 1], "unix:setup.sock")
        self.assertIn("none,id=aud", setup)
        self.assertIn(f"format=raw,file={self.iso}", " ".join(setup))
        self.assertNotIn("-qmp", setup)
        self.assertNotIn("-vnc", run)
        self.assertNotIn(str(self.iso), " ".join(run))
        self.assertIn("dbus,p2p=on,audiodev=aud", run)
        self.assertIn("dbus,id=aud,in.frequency=48000,out.frequency=48000", run)
        self.assertIn("file,id=out,path=guest.log,append=on", run)
        self.assertEqual(
            [run[i + 1] for i, v in enumerate(run) if v == "-qmp"],
            ["unix:qmp.sock,server=on,wait=off", "unix:vm.sock,server=on,wait=off"],
        )
        with self.assertRaises(ValueError):
            lab.qemu(False, self.iso)

    def test_auto_hardware_and_explicit_cli(self):
        self.host.return_value = SimpleNamespace(sysname="Linux", machine="x86_64")
        self.kvm.return_value = True
        self.probe.return_value = ["Accelerators supported in QEMU binary:", "tcg", "kvm"]
        self.sealed()
        setup = self.launch.call_args.args[1]
        self.assertEqual(setup[setup.index("-accel") + 1], "kvm")
        self.output.assert_any_call("QEMU profile: kvm (requested auto)", flush=True)
        self.cli("run", "--run", self.run_dir, "--accel", "kvm")
        run = self.launch.call_args.args[1]
        self.assertEqual(run[run.index("-accel") + 1], "kvm")
        self.assertEqual(run[run.index("-cpu") + 1], "host")
        self.assertNotIn("-icount", run)
        self.assertIn("q35,smm=on", run)
        self.assertEqual(run[run.index("-nic") + 1], "none")
        self.probe.assert_called_with("/tools/qemu-system-x86_64", "-accel", "help")

    def test_unavailable_or_unrecognized_accel(self):
        for system, machine in (("Darwin", "arm64"), ("Linux", "aarch64"), ("Other", "x86_64")):
            self.host.return_value = SimpleNamespace(sysname=system, machine=machine)
            self.assertIn("tcg", lab.qemu(False))
            for bad in ("kvm", "hvf", "kvm:tcg", "tcg,thread=multi"):
                with self.assertRaises(ValueError):
                    lab.qemu(False, accel=bad)
        self.kvm.assert_not_called()
        self.probe.assert_not_called()
        self.host.return_value = SimpleNamespace(sysname="Linux", machine="x86_64")
        self.init()
        for usable in (False, True):
            self.kvm.return_value = usable
            self.probe.return_value = ["tcg", "kvm-other"]
            self.assertIn("tcg", lab.qemu(False))
            with self.assertRaisesRegex(ValueError, "Cannot verify"):
                self.cli("setup", *self.install, "--accel", "kvm")
        self.assertEqual((self.base / lab.MARKER).read_text(), "new")
        self.launch.assert_not_called()
        with patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
            self.cli("setup", *self.install, "--accel", "unsupported")

    def test_hvf_requires_intel_and_os_and_build(self):
        self.host.return_value = SimpleNamespace(sysname="Darwin", machine="x86_64")
        self.assertIn("tcg", lab.qemu(True))
        for cpu in ([], ["Apple M1", "1"], ["Intel(R) Core", "0"]):
            self.probe.return_value = cpu
            with self.assertRaises(ValueError):
                lab.qemu(True, accel="hvf")
        self.probe.side_effect = [["Intel(R) Core", "1"], ["tcg"], ["Intel(R) Core", "1"], ["hvf"]]
        with self.assertRaises(ValueError):
            lab.qemu(True, accel="hvf")
        args = lab.qemu(True, accel="hvf")
        self.assertEqual(args[args.index("-accel") + 1], "hvf")
        self.assertIn("host", args)
        self.assertIn("q35,smm=on", args)

    def test_explicit_icount_and_tcg_on_kvm_host(self):
        self.host.return_value = SimpleNamespace(sysname="Linux", machine="x86_64")
        self.init()
        self.cli("setup", *self.install, "--accel", "icount")
        for args in (self.launch.call_args.args[1], lab.qemu(False, accel="icount")):
            self.assertEqual(args[args.index("-accel") + 1], "tcg,thread=single")
            self.assertEqual(args[args.index("-icount") + 1], "shift=0,align=off,sleep=on")
            self.assertEqual(args[args.index("-rtc") + 1], "clock=vm")
            self.assertEqual(args[args.index("-cpu") + 1], "max")
        normal = lab.qemu(False, accel="tcg")
        self.assertNotIn("-icount", normal)
        self.assertNotIn("-rtc", normal)
        self.kvm.assert_not_called()
        self.probe.assert_not_called()

    def test_manual_setup_only(self):
        self.init()
        with self.assertRaises(FileExistsError):
            self.init()
        for command in ("setup", "seal"):
            with self.assertRaises(ValueError):
                self.cli(command)
        with self.assertRaises(ValueError):
            self.cli("run", "--run", self.run_dir)
        self.launch.assert_not_called()
        self.cli("setup", *self.install)
        self.cli("setup")
        self.assertNotIn(str(self.iso), " ".join(self.launch.call_args.args[1]))
        with self.assertRaises(OSError):
            self.cli("seal")
        (self.base / "tpm/tpm2-00.permall").write_text("ready")
        self.cli("seal")
        with self.assertRaises(ValueError):
            self.cli("setup")

    def test_setup_in_progress_or_interrupted(self):
        self.init()
        with (self.base / lab.MARKER).open() as marker:
            fcntl.flock(marker, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.cli("setup", *self.install)
        self.launch.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.cli("setup", *self.install)
        with self.assertRaises(ValueError):
            self.cli("seal")
        with self.assertRaises(ValueError):
            self.cli("setup", *self.install)
        self.launch.assert_called_once()

    def test_unsafe_paths(self):
        self.init()
        injection = self.root / "win,media=disk.iso"
        injection.write_text("unsafe")
        link = self.root / "linked.iso"
        link.symlink_to(self.iso)
        for bad in (injection, link, self.root, self.template, self.base / ".." / self.iso.name):
            with self.assertRaises(ValueError):
                self.cli("setup", "--iso", bad)
        (self.base / "setup.sock").symlink_to(self.template)
        with self.assertRaises(ValueError):
            self.cli("setup", *self.install)
        self.launch.assert_not_called()

    def test_new_private_destination(self):
        self.sealed()
        public = self.root / "public"
        public.mkdir()
        public.chmod(0o755)
        alias = self.root / "alias"
        alias.symlink_to(self.root)
        for bad in (public / "run", self.base / "run", alias / "run", Path("relative"), self.root / "a,b"):
            with self.assertRaises(ValueError):
                self.cli("run", "--run", bad)
        self.launch.assert_called_once()

    def test_changed_or_linked_base(self):
        self.sealed()
        disk = self.base / lab.DISK
        disk.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "writable"):
            self.cli("run", "--run", self.run_dir)
        disk.write_text("changed")
        disk.chmod(0o400)
        with self.assertRaisesRegex(ValueError, "Sealed base changed"):
            self.cli("run", "--run", self.run_dir)
        disk.chmod(0o600)
        disk.write_text("base")
        disk.chmod(0o400)
        (self.base / "tpm/link").symlink_to(self.iso)
        with self.assertRaises(ValueError):
            self.cli("run", "--run", self.run_dir)
        (self.base / "tpm/link").unlink()
        os.link(disk, self.root / "hardlink")
        with self.assertRaises(ValueError):
            self.cli("run", "--run", self.run_dir)
        self.assertFalse(self.run_dir.exists())
        self.launch.assert_called_once()

    def test_hash_order_and_tail_across_worker_counts(self):
        chunks = [bytes([i]) * 13 for i in range(9)] + [b"tail"]
        data = b"".join(chunks)
        expected = hashlib.sha256(b"".join(hashlib.sha256(c).digest() for c in chunks))
        for workers in (None, 1, 2, 128):
            with patch.object(lab, "CHUNK", 13), patch.object(os, "cpu_count", return_value=workers):
                self.assertEqual(lab.disk_digest(io.BytesIO(data)), lab.CHUNK_HASH + expected.hexdigest())

    def test_old_and_new_seals_reject_same_size_edits_with_restored_time(self):
        self.sealed()
        marker = self.base / lab.MARKER
        disk = self.base / lab.DISK
        original = marker.read_text()
        self.assertTrue(json.loads(original)[lab.DISK].startswith(lab.CHUNK_HASH))
        legacy = lab.fingerprint(self.base, lab.files(self.base, True), chunked=False)
        self.assertEqual(json.loads(legacy)[lab.DISK], hashlib.sha256(b"base").hexdigest())
        marker.write_text(legacy)
        self.cli("run", "--run", self.root / "legacy")
        stamp = disk.stat()
        disk.chmod(0o600)
        disk.write_text("bAse")
        os.utime(disk, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        disk.chmod(0o400)
        for seal in (legacy, original):
            marker.write_text(seal)
            with self.assertRaisesRegex(ValueError, "Sealed base changed"):
                self.cli("run", "--run", self.run_dir)
        self.assertFalse(self.run_dir.exists())

    def test_replacement_during_hashing(self):
        self.sealed()
        disk = self.base / lab.DISK
        digest = lab.disk_digest

        def replace(stream):
            result = digest(stream)
            disk.rename(self.root / "old")
            disk.write_text("base")
            disk.chmod(0o400)
            return result

        with patch.object(lab, "disk_digest", replace), self.assertRaisesRegex(ValueError, "changed"):
            self.cli("run", "--run", self.run_dir)
        self.assertFalse(self.run_dir.exists())
        self.launch.assert_called_once()

    def test_replacement_during_overlay_creation(self):
        self.sealed()
        disk = self.base / lab.DISK

        def replace(*args, **kwargs):
            (self.run_dir / lab.DISK).write_text("overlay")
            disk.rename(self.root / "old")
            disk.symlink_to(self.root / "old")

        self.img.side_effect = replace
        with self.assertRaisesRegex(ValueError, "regular file"):
            self.cli("run", "--run", self.run_dir)
        self.launch.assert_called_once()

    def test_setup_preflight_checks_media(self):
        self.init()
        self.cli("setup", *self.install)
        check = self.launch.call_args.kwargs["preflight"]
        check()
        self.iso.rename(self.root / "other.iso")
        self.iso.symlink_to(self.root / "other.iso")
        with self.assertRaises(ValueError):
            check()

    def test_run_copy_replaced_before_launch(self):
        self.sealed()
        image = self.img.side_effect

        def replace(*args, **kwargs):
            image(*args, **kwargs)
            (self.run_dir / "code.fd").write_text("new firmware")

        self.img.side_effect = replace
        with self.assertRaisesRegex(ValueError, "firmware changed"):
            self.cli("run", "--run", self.run_dir)
        self.launch.assert_called_once()

    def test_last_preflight_rejects_symlinks(self):
        self.sealed()
        self.cli("run", "--run", self.run_dir)
        check = self.launch.call_args.kwargs["preflight"]
        check()
        for path in (self.run_dir / "vars.fd", self.base / lab.DISK):
            path.rename(self.root / "original")
            path.symlink_to(self.root / "original")
            with self.assertRaises(ValueError):
                check()
            path.unlink()
            (self.root / "original").rename(path)

    def test_failed_overlay_does_not_boot(self):
        self.sealed()
        self.img.side_effect = subprocess.CalledProcessError(1, ["qemu-img"])
        with self.assertRaises(subprocess.CalledProcessError):
            self.cli("run", "--run", self.run_dir)
        self.launch.assert_called_once()
        self.assertEqual((self.base / lab.DISK).read_text(), "base")


class ProbeTest(unittest.TestCase):
    def test_kvm_checks_device_api_and_closes(self):
        with (
            patch.object(os, "open", return_value=42) as opened,
            patch.object(os, "close") as close,
            patch.object(os, "fstat") as info,
            patch.object(fcntl, "ioctl") as ioctl,
        ):
            info.return_value = SimpleNamespace(st_mode=stat.S_IFREG)
            self.assertFalse(lab.kvm_available())
            ioctl.assert_not_called()
            info.return_value = SimpleNamespace(st_mode=stat.S_IFCHR)
            ioctl.side_effect = [12, 11, OSError()]
            self.assertTrue(lab.kvm_available())
            self.assertFalse(lab.kvm_available())
            self.assertFalse(lab.kvm_available())
            self.assertEqual(close.call_count, 4)
            opened.side_effect = PermissionError()
            self.assertFalse(lab.kvm_available())
            self.assertEqual(close.call_count, 4)

    def test_probe_fails_closed(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("probe", 5)):
            self.assertEqual(lab.probe("probe"), [])


class ChildTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(lab, "binary", return_value="/tools/swtpm"))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen"))
        self.socket = self.enterContext(patch.object(Path, "is_socket", return_value=False))
        self.temp = Path("/unused")

    def test_tpm_failure_prevents_boot(self):
        self.spawn.return_value.poll.return_value = 1
        with self.assertRaisesRegex(ValueError, "TPM did not start"):
            lab.launch(self.temp, ["qemu"])
        self.spawn.assert_called_once()
        self.spawn.return_value.terminate.assert_not_called()

    def test_last_preflight_prevents_qemu(self):
        self.socket.return_value = True
        self.spawn.return_value.poll.return_value = None
        with self.assertRaisesRegex(ValueError, "changed"):
            lab.launch(self.temp, ["qemu"], preflight=Mock(side_effect=ValueError("changed")))
        self.spawn.assert_called_once()
        self.spawn.return_value.terminate.assert_called_once()

    def test_interruption_reaps_both_children(self):
        tpm, vm = Mock(), Mock()
        self.spawn.side_effect = [tpm, vm]
        self.socket.return_value = True
        vm.poll.return_value = tpm.poll.return_value = None
        vm.wait.side_effect = [KeyboardInterrupt, subprocess.TimeoutExpired("vm", 10), 1]
        with self.assertRaises(KeyboardInterrupt):
            lab.launch(self.temp, ["qemu"])
        vm.terminate.assert_called_once()
        vm.kill.assert_called_once()
        tpm.terminate.assert_called_once()
        tpm.wait.assert_called_once()
        self.assertIn("type=unixio,path=tpm.sock", self.spawn.call_args_list[0].args[0])
        for call in self.spawn.call_args_list:
            self.assertEqual(call.kwargs["cwd"], self.temp)
            self.assertTrue(call.kwargs["start_new_session"])
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
