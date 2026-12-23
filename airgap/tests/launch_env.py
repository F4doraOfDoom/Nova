"""Synthetic Windows startup and browser handoff. All process launches are mocked."""

import json
import ntpath
import subprocess
import threading
import unittest
from pathlib import PureWindowsPath
from types import SimpleNamespace
from unittest.mock import Mock, patch

import start
from offline import UserError, launch

RUNTIME = r"C:\Portable Nova\runtime"
BROWSER = PureWindowsPath(r"C:\Program Files\Chrome\chrome.exe")
SITE_PATH = r'C:\Windows\System32;"D:\Site Tools";\\intranet.invalid\apps;C:\Portable Nova Extra'
URL = "https://portal.invalid/news"


def windows():
    return {
        "SystemRoot": r"C:\Windows",
        "USERNAME": "Test",
        "USERPROFILE": r"C:\Users\משתמש",
        "APPDATA": r"C:\Test\Roaming",
        "LOCALAPPDATA": r"C:\Test\Local",
        "TEMP": r"C:\Test\Temp",
        "USERDOMAIN": "EXAMPLE",
        "PATH": SITE_PATH,
        "HTTPS_PROXY": "http://proxy.invalid:3128",
        "NO_PROXY": ".intranet.invalid",
        "SSL_CERT_FILE": r"C:\Example\enterprise.pem",
        "NOVA_BEARER": "synthetic",
        "NOVA_ENDPOINT": "https://model.invalid/v1",
        "FREEFALL_OWNER_TOKEN": "synthetic",
        "PYTHONHOME": RUNTIME,
        "HF_HUB_OFFLINE": "0",
        "SSLKEYLOGFILE": "debug.log",
        "QT_PLUGIN_PATH": RUNTIME,
        "OPENAI_API_KEY": "synthetic",
        "DEEPSEEK_BASE_URL": "https://model.invalid",
        "NOVA_TEST": "on",
        "QML2_IMPORT_PATH": "private",
        "PYTEST_CURRENT_TEST": "mock",
        "SECRET": "synthetic",
    }


class BrowserEnvironment(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(launch, "_browser_environment", None))
        self.enterContext(patch.object(launch, "program", return_value=BROWSER))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen"))

    def test_startup_keeps_site_settings_without_nova_overrides(self):
        env = windows()
        fake = SimpleNamespace(name="nt", path=ntpath, environ=env, pathsep=";", chdir=Mock())
        with patch.object(start, "os", fake), patch.object(start, "__file__", RUNTIME + r"\start.py"):
            self.assertEqual(start.prepare(), ("https://model.invalid/v1", "synthetic"))
            self.assertEqual(env["NO_PROXY"], "*")
            self.assertTrue(env["PATH"].startswith(RUNTIME + ";"))
            self.assertNotIn("NOVA_BEARER", env)
            self.assertNotIn("NOVA_ENDPOINT", env)
            self.assertNotIn("HTTPS_PROXY", env)
            env.update(QT_QPA_PLATFORM="offscreen", USERNAME="Changed", NOVA_BEARER="later")
            start.prepare()  # A second preparation cannot overwrite the original snapshot.
        launch.chrome(URL)
        self.spawn.assert_called_once()
        args, options = self.spawn.call_args
        self.assertEqual(args, ([str(BROWSER), URL],))
        self.assertEqual(options["cwd"], BROWSER.parent)
        self.assertIs(options["shell"], False)
        self.assertIs(options["close_fds"], True)
        for key in ("stdin", "stdout", "stderr"):
            self.assertEqual(options[key], subprocess.DEVNULL)
        child = options["env"]
        expected = {
            k.upper(): v
            for k, v in windows().items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "USERNAME",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "TEMP",
                "USERDOMAIN",
                "PATH",
                "HTTPS_PROXY",
                "NO_PROXY",
                "SSL_CERT_FILE",
            }
        }
        self.assertEqual(child, expected)
        child.clear()
        launch.blank()
        self.assertEqual(self.spawn.call_args.args, ([str(BROWSER), "about:blank"],))
        self.assertEqual(self.spawn.call_args.kwargs["env"], expected)

    def test_path_is_case_insensitive_and_lexical(self):
        extra = r';;.;..\runtime;C:runtime;\relative;C:\%NOVA_HOME%\runtime;C:\Portable Nova;"c:/PORTABLE NOVA/RUNTIME";C:\Portable Nova\tools;C:\X\..\Portable Nova\runtime\bin;\\?\C:\Portable Nova\runtime'
        launch.remember_environment(
            {"Path": SITE_PATH + extra, "Nova_Bearer": "x", "freefall_owner_brain": "x"}, RUNTIME
        )
        launch.start(BROWSER, URL)
        self.assertEqual(self.spawn.call_args.kwargs["env"], {"PATH": SITE_PATH})

    def test_no_snapshot_or_cancel_or_invalid_url_never_launches(self):
        with self.assertRaises(UserError):
            launch.chrome(URL)
        launch.remember_environment(windows(), RUNTIME)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(UserError):
            launch.blank(cancel)
        for address in ("file:///test", "https://user:secret@portal.invalid/", "--profile-directory=other"):
            with self.assertRaises(UserError):
                launch.chrome(address)
        self.spawn.assert_not_called()

    def test_failure_does_not_retry_or_reveal_details(self):
        launch.remember_environment(windows(), RUNTIME)
        self.spawn.side_effect = OSError("synthetic private data")
        with self.assertRaises(UserError) as error:
            launch.chrome(URL)
        self.assertNotIn("synthetic", str(error.exception))
        self.spawn.assert_called_once()


if __name__ == "__main__":
    result = unittest.main(exit=False).result
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            {
                "suite": "launch-env",
                "checks": result.testsRun,
                "failures": len(result.failures) + len(result.errors),
            }
        )
    )
    raise SystemExit(0 if result.wasSuccessful() else 1)
