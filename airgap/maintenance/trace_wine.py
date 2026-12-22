"""Exercise a verified Windows ZIP under a temporary, loopback-only Wine profile on macOS.

Use on a dedicated test builder with Wine Devel 11.23 and sandbox-exec. No admin,
firewall changes or live endpoint. Raw logs are private. See airgap/UPDATE.md.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
OWNER = r"([0-9a-f]+):[0-9a-f]+:trace:"
EXE = re.compile(OWNER + r'loaddll:\S+ Loaded L"[^"]*\\([^\\"]+\.exe)" at ', re.I)
SOCKET = re.compile(OWNER + r"winsock:(connect|WS2_ConnectEx) socket ([^\n]*)")
DEST = re.compile(r"\baddress ([^, ]+), port (\d+)")
BOOT = "wineboot.exe"
WINE_HELPERS = {
    BOOT,
    "explorer.exe",
    "conhost.exe",
    "services.exe",
    "winedevice.exe",
    "plugplay.exe",
    "svchost.exe",
    "rpcss.exe",
}
CONTROL = ("192.0.2.1", 42424)
CLIENTS = {"freefallcontrols.exe", "freefall-windows.exe"}
PROGRAMS = CLIENTS | {"freefall.exe", "python.exe", "pythonw.exe", "freefalltestpad.exe"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inspect_trace(label, log):
    """Count attempted connects including failures. Never infer 'none' from a missing trace."""
    # Wine can load ntoskrnl.exe as a module of its device service under
    # the same PID. Never let a secondary module replace the process owner.
    procs = {}
    for pid, name in EXE.findall(log):
        module = name.lower()
        owner = procs.setdefault(pid, module)
        require(
            module == owner or (owner, module) == ("winedevice.exe", "ntoskrnl.exe"),
            f"{label}: review conflicting executable names for one process",
        )
    processes = set(procs.values())
    expected = {
        "negative-control": {"python.exe"},
        "idle-saved": {"freefall.exe", "pythonw.exe", "python.exe"},
        "self-test": CLIENTS | {"freefall.exe", "python.exe"},
        "suite": PROGRAMS,
        "model-simulator": {"python.exe"},
    }[label]
    require(expected <= processes, f"{label}: incomplete process trace, missing {expected - processes}")
    require(not processes - PROGRAMS - WINE_HELPERS, f"{label}: review unexpected executable in private log")
    require(":trace:winsock:" in log, f"{label}: no Winsock events")
    require(
        not re.search(r"winsock:(?:WSAConnect\w*|WS2_WSAConnect\w*|ConnectEx|connectby\w+)\b", log, re.I),
        f"{label}: unparsed socket API in private log",
    )
    rows = []
    for pid, api, details in SOCKET.findall(log):
        proc = procs.get(pid)
        require(proc in PROGRAMS, f"{label}: review connection by {proc or 'unknown process'}")
        addr = DEST.search(details)
        require(addr, f"{label}: could not parse socket destination")
        ip, port = addr[1], int(addr[2])
        require(
            ipaddress.ip_address(ip).is_loopback or (label == "negative-control" and (ip, port) == CONTROL),
            f"{label}: connection outside loopback. Inspect the private log.",
        )
        rows.append((label, proc, api.removeprefix("WS2_"), ip, port))

    attempts = re.findall(r"winsock:(?:connect|WS2_ConnectEx) socket ", log)
    require(len(attempts) == len(rows), f"{label}: connection without process attribution")
    if label == "negative-control":
        require(
            len(rows) == 2
            and rows[0][3] == "127.0.0.1"
            and rows[1][3:] == CONTROL
            and "PASS non-loopback blocked with WinError 10013" in log
            and "PASS loopback reachable" in log,
            "Missing proof that the sandbox blocks and traces the separate outside attempt",
        )
    elif label == "idle-saved":
        require(not rows and "PASS   Native launcher" in log, "Unexpected startup traffic or GUI failure")
    else:
        require(rows, f"{label}: expected loopback protocol traffic")
        if label in {"self-test", "suite"}:
            require(CLIENTS <= {row[1] for row in rows}, "Both native clients must appear in the trace")
    if label == "suite":
        require("Passed the selected release checks" in log and "Offline check passed" in log, "Missing checks")
    if label in {"suite", "model-simulator"}:
        require(not re.search(r"skipped=|^FAILED\b", log, re.M), "Skipped or failed tests")
        require(re.search(r"^OK\s*$", log, re.M), "Missing test outcome")
    # A Windows ConnectEx client can bind 0.0.0.0:0 before connecting.
    # Match each listening socket to its own PID and most recent bind.
    bindings = {}
    listeners = 0
    operations = re.finditer(
        OWNER + r"winsock:(bind socket|listen socket|closesocket) (0x[0-9a-f]+)([^\n]*)", log
    )
    for event in operations:
        pid, op, handle, detail = event.groups()
        key = pid, handle
        if op == "bind socket":
            endpoint = DEST.search(detail)
            require(endpoint, f"{label}: unrecognized bind")
            bindings[key] = ipaddress.ip_address(endpoint[1])
        elif op == "listen socket":
            require(key in bindings and bindings[key].is_loopback, f"{label}: verify listening interface")
            listeners += 1
        else:
            bindings.pop(key, None)
    require(listeners == log.count("winsock:listen socket "), f"{label}: unattributed listener")
    if label == "idle-saved":
        require(listeners == 0, "Unexpected startup listener")
    else:
        require(listeners > 0, f"{label}: expected loopback server")
    # Connected sends have no new destination. Anything else requires investigation.
    sends = re.findall(r"winsock:WS2_sendto socket ([^\n]*)", log)
    require(all("addr_len 0," in s for s in sends), f"{label}: explicit sendto destination")
    require(not re.search(r"winsock:(?:sendto|WSASendTo|WSASendMsg) ", log, re.I), "Review send event")

    # Wine sometimes resolves its own computer name when starting its helper services.
    # Restrict this exception to the observed wineboot hostname and loopback results.
    local_names = set(re.findall(OWNER + r'winsock:gethostname <- "([^"]+)"', log))
    lookups = re.findall(
        OWNER
        + r"(?:dnsapi:DnsQuery\w*|winsock:(?:getaddrinfo node|gethostbyname|gethostbyaddr|GetAddrInfoEx\w*)) ([^\n]*)",
        log,
        re.I,
    )
    own_name = False
    for pid, detail in lookups:
        name = re.search(r'"([^"]+)"', detail)
        if name and name[1] in {"127.0.0.1", "::1"}:
            continue
        require(procs.get(pid) == BOOT and name and (pid, name[1]) in local_names, f"{label}: review DNS event")
        own_name = True
    results = re.findall(r"winsock:getaddrinfo => .*?address ([^, }]+)", log)
    require(not lookups or results, f"{label}: unverified name lookup")
    require(all(ipaddress.ip_address(ip).is_loopback for ip in results), "Non-loopback resolver result")
    require(
        not re.search(
            r":(?:wininet|winhttp):(?:InternetConnect|InternetOpenUrl|HttpSendRequest|WinHttpConnect|WinHttpSendRequest)",
            log,
            re.I,
        ),
        "Inspect WinINet or WinHTTP requests",
    )
    tests = sum(map(int, re.findall(r"Ran (\d+) tests? in ", log)))
    minimum = {"suite": 61, "model-simulator": 4}.get(label, 0)
    require(tests >= minimum, f"{label}: only {tests} tests ran, expected at least {minimum}")
    totals = {
        "scenario": label,
        "programs_seen": sorted(processes & PROGRAMS),
        "connect_calls": len(rows),
        "loopback_listen_calls": listeners,
        "by_program": dict(Counter(r[1] for r in rows)),
        "by_api": dict(Counter(r[2] for r in rows)),
        "destinations": dict(Counter(r[3] for r in rows)),
        "wineboot_local_lookup_seen": own_name,
        "tests": tests,
    }
    if label == "negative-control":
        totals["non_loopback_blocked_winerror"] = 10013
    return rows, totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wine", required=True, type=Path, help="path ending in Resources/wine/bin/wine")
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="approved Windows ZIP digest")
    parser.add_argument(
        "--output", required=True, type=Path, help="new directory for private logs and summaries"
    )
    opt = parser.parse_args()
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        parser.error("Use the documented macOS builder for this Wine-specific check.")
    with opt.zip.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
    require(digest == opt.sha256.lower(), "Archive digest mismatch. Stopped before extracting.")
    wine = opt.wine.absolute()
    require(wine.is_file() and wine.name == "wine", "Missing Wine binary")
    out = opt.output.resolve()
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    sandbox = ["/usr/bin/sandbox-exec", "-f", str(HERE / "loopback.sb")]
    records, reports = [], []
    with tempfile.TemporaryDirectory(dir=out, prefix="clean ") as folder:
        root = Path(folder)
        home = root / "home"
        home.mkdir()
        prefix = root / "wine"
        # Keep just the OS session fields needed by Wine. Deliberately supply stale configuration.
        env = {k: os.environ[k] for k in ("USER", "LOGNAME", "TMPDIR", "LANG", "DISPLAY") if k in os.environ}
        env.update(
            HOME=str(home),
            LC_ALL="en_US.UTF-8",
            PATH=f"{wine.parent}:/usr/bin:/bin:/usr/sbin:/sbin",
            WINEPREFIX=str(prefix),
            WINEDLLPATH=str(wine.parent.parent / "lib/wine"),
            WINEDLLOVERRIDES="winemenubuilder.exe=d;mscoree,mshtml=d",
            MVK_CONFIG_LOG_LEVEL="0",
            WINEDEBUG="-all,+pid,+winsock,+dnsapi,+wininet,+winhttp,+loaddll",
            HTTPS_PROXY="http://127.0.0.1:2",
            ALL_PROXY="http://127.0.0.1:3",
            OPENAI_API_KEY="dummy",
            FREEFALL_PROVIDER="ignored",
            FREEFALL_OPENAI_COMPATIBLE_BASE_URL="http://127.0.0.1:1/v1",
            HF_HOME=r"Z:\no-hub",
            PYTHONPATH=r"Z:\ignored",
            QT_PLUGIN_PATH=r"Z:\no-plugins",
            SD_ENABLE_ASIO="1",
        )

        def run(label, *args):
            log = out / f"{label}.log"
            with log.open("wb") as file:
                proc = subprocess.run(
                    [*sandbox, str(wine), *args],
                    cwd=home,
                    env=env,
                    stdout=file,
                    stderr=subprocess.STDOUT,
                    timeout=900,
                )
            require(proc.returncode == 0, f"Failed {label} (exit {proc.returncode}). See private log {log}")
            if label != "setup":
                rows, counts = inspect_trace(label, log.read_text(errors="replace"))
                reports.append(counts)
                records.extend(rows)
                print(json.dumps(counts), flush=True)

        run("setup", "cmd.exe", "/d", "/c", "ver")
        directory = "Test Files בדיקה"
        stage = prefix / "drive_c" / directory
        stage.mkdir()
        shutil.copyfile(HERE / "isolation_probe.py", stage / "isolation_probe.py")
        for name in ("tests", "diagnostics"):
            shutil.copytree(APP / name, stage / name, ignore=shutil.ignore_patterns("__pycache__"))
        subprocess.run([sys.executable, str(APP / "tests/certificates.py"), str(stage / "tls")], check=True)
        with zipfile.ZipFile(opt.zip) as bundle:
            for name in bundle.namelist():
                require(
                    name.startswith("Freefall/")
                    and ".." not in name.split("/")
                    and "\\" not in name
                    and ":" not in name,
                    "Unexpected archive path",
                )
            bundle.extractall(stage)
        win = "C:\\" + directory + "\\"
        py = [win + r"Freefall\runtime\python.exe", "-I", "-B", "-u", "-X", "utf8"]
        run("negative-control", *py, win + "isolation_probe.py", "--under-wine-sandbox")
        run("idle-saved", *py, win + r"tests\launcher.py", "--saved-idle")
        run("self-test", win + r"Freefall\Freefall.exe", "--self-test")
        run("suite", *py, win + r"tests\verify_release.py", "--cert-dir", win + "tls", "--desktop")
        run("model-simulator", *py, win + r"tests\model_probe.py")
        with (out / "manifest.log").open("wb") as log:
            subprocess.run(
                ["/usr/bin/shasum", "-a", "256", "-c", "Info/files.sha256"],
                cwd=stage / "Freefall",
                stdout=log,
                check=True,
            )
        # Wait for the isolated Wine server to flush its own prefix before removing it.
        subprocess.run([*sandbox, str(wine.with_name("wineserver")), "-w"], env=env, timeout=60, check=True)

    with (out / "connections.csv").open("w", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["scenario", "process", "api", "destination", "port"])
        writer.writerows(records)
    result = {
        "zip_sha256": digest,
        "test_environment": "Wine on macOS with loopback-only IP sandbox",
        "checks": reports,
        "post_test_manifest": "pass",
    }
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print("PASS   Inspect summary.json and connections.csv. The negative control is a separate probe.")


if __name__ == "__main__":
    main()
