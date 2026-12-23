"""Exercise release, verifier and lab checks with synthetic files and mocked devices."""

import contextlib
import hashlib
import io
import json
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import console
import guest
import media

RELEASE = {
    "Nova/runtime/python.exe": b"console",
    "Nova/runtime/pythonw.exe": b"window",
    "Nova/Nova.exe": b"launcher",
    "Nova/Info/files.sha256": b"manifest",
}
VERIFIERS = {"guest.py", "observer.py", "fixture.py", "physical.py", "nova.cmd"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Kit(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(contextlib.chdir(root))
        self.writer = self.enterContext(patch.object(subprocess, "run", side_effect=self.fake_writer))
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("real subprocess")))
        self.package = Path("tiny.zip")
        self.image, self.report = Path("kit.iso"), Path("kit.json")
        self.pin = self.bundle(RELEASE)

    def bundle(self, entries):
        with zipfile.ZipFile(self.package, "w") as z:
            for entry, data in entries.items():
                z.writestr(entry, data)
        return digest(self.package.read_bytes())

    def fake_writer(self, argv, *, check, timeout):
        self.assertTrue(check)
        self.assertGreater(timeout, 0)
        self.assertIn("NOVAKIT", argv)
        stage = Path(argv[-1])
        self.staged = {p.relative_to(stage).as_posix(): p.read_bytes() for p in stage.rglob("*") if p.is_file()}
        Path(argv[argv.index("-o") + 1]).write_bytes(b"dummy output")

    def test_build_and_validate_both_hosts(self):
        files = dict(nova=digest(b"launcher"), interpreter=digest(b"window"), manifest=digest(b"manifest"))
        for platform, writer in (("darwin", "hdiutil"), ("linux", "xorriso")):
            with self.subTest(platform=platform), patch.object(media.sys, "platform", platform):
                image = Path(platform + ".iso")
                kit = media.build(self.package, self.pin, image)
                self.assertEqual(Path(self.writer.call_args.args[0][0]).name, writer)
                self.assertEqual(set(self.staged), VERIFIERS | {"payload.zip"})
                self.assertEqual(self.staged["payload.zip"], self.package.read_bytes())
                self.assertEqual(kit["zip"], self.pin)
                self.assertEqual(kit["iso"], digest(b"dummy output"))
                self.assertEqual(kit["files"], files)
                self.assertEqual(kit["verifiers"], {k: digest(self.staged[k]) for k in VERIFIERS})
                self.assertRegex(kit["run"], "^[0-9a-f]{16}$")
                self.assertEqual(console.kit_info(image.name), kit)

    def test_replay_kit_matches_requested_bank_and_binds_mode(self):
        import matrix

        kit = media.build(self.package, self.pin, self.image, "full")
        self.assertEqual(kit["matrix"], "full")
        self.assertEqual(
            set(self.staged),
            VERIFIERS | {"matrix.py", "payload.zip"} | {"bank/" + p.as_posix() for p in matrix.files()},
        )
        self.assertIn(("--guest " + kit["run"] + " full\r\n").encode(), self.staged["nova.cmd"])
        self.assertEqual(console.kit_info(self.image.name), kit)
        for edit in (
            dict(matrix="clean"),
            dict(matrix="bogus"),
            dict(verifiers={}),
            dict(verifiers=kit["verifiers"] | {"bank/en_stop.wav": "0" * 64}),
        ):
            with self.subTest(edit=edit), self.assertRaises((RuntimeError, ValueError)):
                self.report.write_text(json.dumps(kit | edit))
                console.kit_info(self.image.name)

    def test_bad_pin_or_incomplete_package_cannot_reach_writer(self):
        for pin in ("0" * 64, self.pin[:-1], self.pin + "\n", self.pin.upper()):
            with self.subTest(pin=pin), self.assertRaises(ValueError):
                media.build(self.package, pin, self.image)
        for missing in RELEASE:
            pin = self.bundle({k: v for k, v in RELEASE.items() if k != missing})
            with self.subTest(missing=missing), self.assertRaises((KeyError, ValueError)):
                media.build(self.package, pin, self.image)
        self.writer.assert_not_called()
        self.assertEqual(list(Path().iterdir()), [self.package])

    def test_ambiguous_or_unsafe_windows_members(self):
        link = zipfile.ZipInfo("Nova/link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for entry in (
            link,
            "Elsewhere/Nova.exe",
            "Nova/../file",
            "Nova/./file",
            "Nova//file",
            "Nova/dir/",
            r"Nova/..\file",
            "Nova/data:stream",
            "Nova/CON",
            "Nova/lpt2.txt",
            "Nova/file ",
            "Nova/file.",
            "Nova/a\nb",
            "Nova/שלום",
            "Nova/NOVA.EXE",
            "Nova/Runtime",
            "Nova/Nova.exe/child",
        ):
            pin = self.bundle(RELEASE | {entry: b"x"})
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                media.inspect_package(self.package, pin)

    def test_bad_bootstrap_parameters(self):
        run = "a" * 16
        for bad_run, pin in (
            (run + "\n", self.pin),
            (run[1:], self.pin),
            (run, self.pin + " & echo"),
            (run, "g" * 64),
        ):
            with self.subTest(run=bad_run, pin=pin), self.assertRaises(ValueError):
                media.bootstrap(bad_run, pin)

    def test_output_is_fresh_and_cleaned_on_failure(self):
        for name in ("bad name.iso", "my.kit.iso", "kit.img", "a" * 49 + ".iso"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                media.build(self.package, self.pin, Path(name))
        for reserved in (self.image, self.report):
            reserved.symlink_to("absent")
            with self.subTest(reserved=reserved), self.assertRaises(FileExistsError):
                media.build(self.package, self.pin, self.image)
            self.assertTrue(reserved.is_symlink())
            reserved.unlink()
        self.writer.assert_not_called()
        self.writer.side_effect = subprocess.TimeoutExpired("mock", 1)
        with self.assertRaises(subprocess.TimeoutExpired):
            media.build(self.package, self.pin, self.image)
        self.assertEqual(list(Path().iterdir()), [self.package])

    def test_descriptor_mutations_and_image_replacement(self):
        kit = media.build(self.package, self.pin, self.image)
        for delta in (
            dict(files={}),
            dict(files=dict(kit["files"], nova="invalid")),
            dict(verifiers=kit["verifiers"] | {"observer.py": "0" * 64}),
            dict(verifiers={k: v for k, v in kit["verifiers"].items() if k != "fixture.py"}),
            dict(zip="0" * 64),
            dict(run="0" * 16),
        ):
            self.report.write_text(json.dumps(kit | delta))
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                console.kit_info(self.image.name)
        self.report.write_text(json.dumps(kit))
        for path in (self.image, self.report):
            target = path.rename("saved")
            path.symlink_to(target)
            with self.subTest(path=path), self.assertRaises(RuntimeError):
                console.kit_info(self.image.name)
            path.unlink()
            target.rename(path)
        self.image.write_bytes(b"replacement")
        with self.assertRaises(RuntimeError):
            console.kit_info(self.image.name)


class Guest(unittest.TestCase):
    def staged_app(self, missing=None):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path, data in RELEASE.items():
            if path != missing:
                target = root / path
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_bytes(data)
        return root / "Nova"

    def check_lab(
        self,
        *,
        isolated=True,
        system="win32",
        bits=64,
        machine="AMD64",
        wine=False,
        computer="NOVA-LAB",
        user="NovaQA",
        vendor="QEMU",
        source=5,
        destination=3,
        missing=None,
    ):
        app = self.staged_app(missing)
        registry = MagicMock()
        registry.QueryValueEx.return_value = (vendor, 1)
        kernel = Mock()
        kernel.GetDriveTypeW.side_effect = [source, destination]
        dll = SimpleNamespace(wine_get_version=True) if wine else object()
        ctypes = Mock()
        ctypes.sizeof.return_value = bits // 8
        ctypes.WinDLL.return_value = dll
        ctypes.windll.kernel32 = kernel
        with (
            patch.dict(sys.modules, winreg=registry),
            patch.multiple(
                guest,
                APP=app,
                RUNTIME=app / "runtime",
                HERE=app.parent / "cd",
                sys=SimpleNamespace(flags=SimpleNamespace(isolated=isolated), platform=system),
                platform=SimpleNamespace(machine=lambda: machine),
                os=SimpleNamespace(environ=dict(COMPUTERNAME=computer, USERNAME=user)),
                c=ctypes,
            ),
        ):
            guest.check_lab()

    def test_guest_identity_and_media_are_required(self):
        self.check_lab()
        for delta in (
            dict(isolated=False),
            dict(system="linux"),
            dict(bits=32),
            dict(machine="ARM64"),
            dict(wine=True),
            dict(computer="desktop"),
            dict(user="other"),
            dict(vendor="other"),
            dict(source=3),
            dict(destination=4),
            dict(missing="Nova/Nova.exe"),
            dict(missing="Nova/runtime/pythonw.exe"),
            dict(missing="Nova/Info/files.sha256"),
        ):
            with self.subTest(delta=delta), self.assertRaises(RuntimeError):
                self.check_lab(**delta)

    def test_serial_short_write_aborts(self):
        serial = Mock()
        serial.write.return_value = 2
        with patch.multiple(guest, SERIAL=serial, LOG=io.BytesIO(), SEQ=0, RUN="0" * 16):
            with self.assertRaises(RuntimeError):
                guest.send("boot")
            self.assertEqual(guest.SEQ, 0)

    def test_standard_user_and_desktop_required_before_launch(self):
        # Stop at the first attempted fixture launch. Never load native modules or start children.
        class LaunchAttempt(Exception):
            pass

        for delta in (
            {},
            dict(integrity=0x3000),
            dict(elevation=3),
            dict(admin=True),
            dict(token_ok=False),
            dict(product_type=3),
            dict(build=21999),
            dict(count=2),
            dict(width=1023),
            dict(height=719),
            dict(dpi=False),
        ):
            app = self.staged_app()
            win = Mock()
            win.own_integrity.return_value = delta.get("integrity", 0x2000)
            win.token_of.return_value = True

            def token_info(token, kind, output, size, used, config=delta):
                self.assertEqual(kind, 18)
                output._obj.value = config.get("elevation", 1)
                return config.get("token_ok", True)

            win.token_info.side_effect = token_info
            win.metrics.side_effect = {
                80: delta.get("count", 1),
                0: delta.get("width", 1024),
                1: delta.get("height", 720),
            }.__getitem__
            system = Mock(path=[])
            system.getwindowsversion.return_value = SimpleNamespace(
                platform_version=(10, 0, 22631),
                build=delta.get("build", 22631),
                product_type=delta.get("product_type", 1),
            )
            dlls = Mock()
            dlls.shell32.IsUserAnAdmin.return_value = delta.get("admin", False)
            dlls.user32.SetProcessDpiAwarenessContext.return_value = delta.get("dpi", True)
            launch = Mock(side_effect=LaunchAttempt)
            sent = Mock()
            with (
                self.subTest(delta=delta),
                patch.dict(
                    sys.modules,
                    start=Mock(),
                    offline=SimpleNamespace(voice_win=win),
                    observer=Mock(windows=Mock(return_value=[])),
                ),
                patch.object(guest.c, "windll", dlls, create=True),
                patch.multiple(
                    guest,
                    APP=app,
                    RUNTIME=app / "runtime",
                    os=SimpleNamespace(environ={}),
                    sys=system,
                    send=sent,
                    subprocess=Mock(Popen=launch),
                ),
            ):
                with self.assertRaises(RuntimeError if delta else LaunchAttempt):
                    guest.run()
                self.assertEqual(win.close.call_count, win.token_of.call_count)
                if delta:
                    launch.assert_not_called()
                    sent.assert_not_called()
                else:
                    launch.assert_called_once()
                    self.assertEqual(sent.call_args.kwargs["screen"], [1024, 720])
                    env = launch.call_args.kwargs["env"]
                    self.assertEqual(env["LOCALAPPDATA"], env["APPDATA"])
                    self.assertEqual(Path(env["APPDATA"]), app.parent / "profile")


class Controller(unittest.TestCase):
    def setUp(self):
        self.lab = console.Lab.__new__(console.Lab)
        self.lab.sequence = 0
        self.lab.sock = Mock()
        self.enterContext(patch.object(console.socket, "socket", side_effect=AssertionError("real socket")))
        self.enterContext(patch.object(console.time, "sleep"))
        self.enterContext(contextlib.chdir(self.enterContext(tempfile.TemporaryDirectory())))

    def test_qmp_correlates_replies_and_bounds_event_streams(self):
        for bad in (
            b'{"id":1,"return":{}}',
            b'{"id":2,"return":{}}\n',
            b'{"id":1,"error":{"class":"GenericError"}}\n',
            b'{"event":"RESET"}\n' * 64 + b'{"id":1,"return":{}}\n',
        ):
            self.lab.sequence = 0
            self.lab.reader = io.BytesIO(bad)
            with self.subTest(bad=bad[:50]), self.assertRaises(RuntimeError):
                self.lab.call("query-status")
        self.lab.sequence = 0
        self.lab.reader = io.BytesIO(b'{"event":"RESUME"}\n{"id":1,"return":{"running":true}}\n')
        self.assertEqual(self.lab.call("query-status"), dict(running=True))

    def stub(self, **changes):
        replies = {
            "query-name": {"name": "Nova-Win11-Eval"},
            "query-status": {"running": True},
            "query-display-options": dict(type="dbus", p2p=True, audiodev="aud"),
            "human-monitor-command": "",
            "query-block": [dict(device="kit", qdev="kitdev", inserted=dict(ro=True, file="kit.iso"))],
            "blockdev-change-medium": {},
            "send-key": {},
        } | changes
        self.lab.call = Mock(side_effect=lambda cmd, **kw: replies[cmd])

    def test_unsafe_vm_receives_no_input(self):
        for method, value in (
            ("query-name", dict(name="other")),
            ("query-status", dict(running=False)),
            ("query-display-options", dict(type="dbus", p2p=False, audiodev="aud")),
            ("query-display-options", dict(type="vnc", p2p=True, audiodev="aud")),
            ("query-display-options", dict(type="dbus", p2p=True, audiodev="other")),
            ("human-monitor-command", "nic0\n"),
            ("query-block", [dict(device="kit", qdev="other")]),
        ):
            with self.subTest(method=method, value=value):
                self.stub(**{method: value})
                with self.assertRaises(RuntimeError):
                    self.lab.start()
                with self.assertRaises(RuntimeError):
                    self.lab.insert("kit.iso")
                methods = {call.args[0] for call in self.lab.call.call_args_list}
                self.assertFalse(methods & {"send-key", "blockdev-change-medium"})

    def test_read_only_medium_and_fixed_startup(self):
        self.stub()
        self.lab.insert("kit.iso")
        self.lab.call.assert_any_call(
            "blockdev-change-medium",
            id="kitdev",
            filename="kit.iso",
            format="raw",
            **{"read-only-mode": "read-only"},
        )
        self.lab.start()
        self.lab.call.assert_any_call("human-monitor-command", **{"command-line": "info network"})
        keys = [
            [key["data"] for key in call.kwargs["keys"]]
            for call in self.lab.call.call_args_list
            if call.args[0] == "send-key"
        ]
        self.assertEqual(
            keys,
            [
                ["meta_l", "r"],
                ["f"],
                ["shift", "semicolon"],
                ["backslash"],
                ["n"],
                ["o"],
                ["v"],
                ["a"],
                ["dot"],
                ["c"],
                ["m"],
                ["d"],
                ["ret"],
            ],
        )
        for inserted in (dict(ro=False, file="kit.iso"), dict(ro=True, file="other.iso")):
            self.stub(**{"query-block": [dict(device="kit", qdev="kitdev", inserted=inserted)]})
            with self.subTest(inserted=inserted), self.assertRaises(RuntimeError):
                self.lab.insert("kit.iso")


if __name__ == "__main__":
    unittest.main()
