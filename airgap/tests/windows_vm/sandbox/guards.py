"""Static checks for the Sandbox templates. No Windows features are started."""

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BASE = Path(__file__).resolve().parent
HOST = (BASE / "Start-NovaSandbox.ps1").read_text("ascii")
GUEST = " ".join((BASE / "Guest.txt").read_text("ascii").splitlines())
STAGE = r"C:\Temp\Dev & Test\NovaSandbox-0123\Input"


def render(self_test):
    config = ET.parse(BASE / "Sandbox.xml").getroot()
    config.find("./MappedFolders/MappedFolder/HostFolder").text = STAGE
    prefix = re.search(r"LogonCommand.Command = '([^']+)'", HOST).group(1)
    body = GUEST.replace("HASH_VALUE", "a" * 64).replace("RUN_TEST", f"${self_test}")
    config.find("LogonCommand/Command").text = prefix + body + '"'
    return ET.fromstring(ET.tostring(config))


class SandboxGuards(unittest.TestCase):
    def test_isolation(self):
        config = render(False)
        self.assertEqual(config.tag, "Configuration")
        for option in (
            "Networking",
            "AudioInput",
            "VideoInput",
            "PrinterRedirection",
            "ClipboardRedirection",
            "VGpu",
        ):
            self.assertEqual([item.text for item in config.findall(option)], ["Disable"])
        mappings = config.findall(".//MappedFolder")
        self.assertEqual(len(mappings), 1)
        self.assertEqual(
            [(item.tag, item.text) for item in mappings[0]],
            [("HostFolder", STAGE), ("SandboxFolder", r"C:\NovaInput"), ("ReadOnly", "true")],
        )
        self.assertIn("MappedFolder.HostFolder = $stage", HOST)
        self.assertIn("Join-Path $stage 'Nova.zip'", HOST)

    def test_guest_only(self):
        for enabled in (False, True):
            command = render(enabled).findtext("LogonCommand/Command")
            self.assertIn(f"if (${enabled})", command)
            self.assertNotIn(STAGE, command)
            self.assertEqual(command.count('"'), 2)
            self.assertNotIn("%", command)
            self.assertLess(len(command), 8000)
            self.assertLess(command.index("Get-FileHash"), command.index("ExtractToDirectory"))
            self.assertLess(command.index("ExtractToDirectory"), command.index("Start-Process"))
            self.assertIn(r"Nova\Nova.exe", command)
            self.assertIn(r"Nova\runtime\pythonw.exe", command)
            self.assertIn("$_.MainWindowTitle -ceq $title", command)
            self.assertIn("$_.Responding", command)
        self.assertNotIn("ExtractToDirectory", HOST)
        self.assertNotIn("Nova.exe", HOST)
        self.assertEqual(HOST.count("Get-FileHash"), 2)
        self.assertIn("if (!$PrepareOnly)", HOST)
        self.assertNotRegex(
            HOST + GUEST, r"(?i)executionpolicy|unblock-file|windowsoptionalfeature|\w+-service\b"
        )


if __name__ == "__main__":
    unittest.main()
