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
import runpy
import shutil
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from functools import cache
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
PROGRAMS = CLIENTS | {"nova.exe", "python.exe", "pythonw.exe", "freefalltestpad.exe"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


@cache
def validation_kit():
    # Keep the same allowlist as the runner staged at the beginning of this process.
    return runpy.run_path(str(APP / "tests" / "verify_release.py"))


def release_counts(log):
    marker = "NOVA_RELEASE "
    require(log.count(marker) == 1, "Expected one complete release report")
    counts, _ = json.JSONDecoder().raw_decode(log.split(marker, 1)[1])
    suites = {"commands", "native-journey-guards"}
    suites.update(report for _, _, report in validation_kit()["plan"](desktop=True) if report)
    require(isinstance(counts, dict) and set(counts) == suites, "Unexpected or incomplete release suites")
    expected = validation_kit()["EXPECTED"].copy()
    if counts.get("everyday-desktop") == 21:
        found = [
            line
            for line in log.splitlines()
            if line.startswith("NOVA_BENCHMARK ") and '"everyday-desktop"' in line
        ]
        require(len(found) == 1, "Missing Wine activation evidence")
        expected["everyday-desktop"] = validation_kit()["summary"](found[0], "everyday-desktop")
    require(all(type(n) is int and n == expected[k] for k, n in counts.items()), "Missing benchmark checks")
    return counts


def separate_processes(log):
    """Wine reuses small PIDs. Scope each trace event to a single executable lifetime.

    A new image in an existing PID is ambiguous unless the loader for that
    thread immediately initializes ntdll. Do not let a later process inherit
    a previous process's socket bindings, known names or connection records.
    """
    prefix = re.compile(r"([0-9a-f]+):([0-9a-f]+):trace:")
    generations = Counter()
    pending = {}
    lines = []
    for line in log.splitlines(keepends=True):
        event = prefix.search(line)
        if event:
            pid, tid = event.groups()
            if pid in pending:
                require(
                    pending.pop(pid) == tid
                    and ":loaddll:build_ntdll_module " in line
                    and "ntdll.dll" in line.lower(),
                    "Review unverified Wine PID reuse",
                )
            image = EXE.search(line)
            if image and image[2].lower() != "ntoskrnl.exe":
                if generations[pid]:
                    pending[pid] = tid
                generations[pid] += 1
            # Make an unambiguous hexadecimal key compatible with the trace parsers.
            key = f"{generations[pid]:08x}{pid}"
            line = line[: event.start(1)] + key + line[event.end(1) :]
        lines.append(line)
    require(not pending, "Incomplete loader trace after Wine PID reuse")
    return "".join(lines)


def launcher_evidence(log):
    rows = [
        line.removeprefix("NOVA_BENCHMARK ") for line in log.splitlines() if line.startswith("NOVA_BENCHMARK ")
    ]
    require(len(rows) == 1, "Missing or duplicate saved-idle result")
    record = json.loads(rows[0])
    require(
        record.get("suite") == "launcher"
        and record.get("idle") is True
        and record.get("flags") == []
        and record.get("checks") == 5
        and record.get("failures") == 0
        and record.get("window_checks") == ["opened", "stable", "post-close", "exit", "gone"],
        "Expected the saved configuration and 30-second launch check",
    )


def offline_evidence(log, met):
    # Both runs contain a single --self-test. The launcher run is independent
    # of the Python verification kit, so also check all its phase results here.
    phase = log.split("NOVA_TIMING_EXIT self-test ", 1)[0]
    validation_kit()["offline_summary"](phase)
    verdict = "Speed target met." if met else "Speed target missed."
    require(
        any(
            line.startswith("Offline check passed in ") and line.endswith(verdict + " Saved server not tested.")
            for line in phase.splitlines()
        ),
        "Offline verdict disagrees with the repaint measurements",
    )


def inspect_trace(label, log):
    """Count attempted connects including failures. Never infer 'none' from a missing trace."""
    log = separate_processes(log)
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
        "idle-saved": {"nova.exe", "pythonw.exe", "python.exe"},
        "self-test": CLIENTS | {"nova.exe", "python.exe", "freefalltestpad.exe"},
        "suite": PROGRAMS,
        "model-simulator": {"python.exe"},
    }[label]
    require(expected <= processes, f"{label}: incomplete process trace, missing {expected - processes}")
    require(not processes - PROGRAMS - WINE_HELPERS, f"{label}: review unexpected executable in private log")
    require(":trace:winsock:" in log, f"{label}: no Winsock events")
    require(
        not re.search(
            r"winsock:(?:WSAConnect\w*|WS2_WSAConnect\w*|ConnectEx|connectby\w*|GetNameInfo\w*|"
            r"WSALookupService\w*|GetAddrInfoW|GetAddrInfoA)\b",
            log,
            re.I,
        ),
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
        require(port not in (1, 2, 3), f"{label}: use of seeded configuration or proxy")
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
        launcher_evidence(log)
    else:
        require(rows, f"{label}: expected loopback protocol traffic")
        if label in {"self-test", "suite"}:
            require(CLIENTS <= {row[1] for row in rows}, "Both native clients must appear in the trace")
    speed_evidence = {}
    if label in ("self-test", "suite"):
        require("Saved server not tested." in log and "Offline check passed" in log, "Missing local check")
        require("English and Hebrew wake words and scroll commands matched." in log, "Missing speech checks")
        # Each top-level timing invocation publishes its raw paint records, report
        # and independently observed exit status. An ordinary speed miss must never
        # be mistaken for success or suppress the rest of the isolation evidence.
        evidence = []
        for line in log.splitlines():
            if line.startswith('{"trial":') or line.startswith("NOVA_SPEED "):
                evidence.append(line)
            elif line.startswith("NOVA_TIMING_EXIT "):
                kind, code = line.split()[1:]
                require(kind not in speed_evidence, "Duplicate speed evidence")
                speed_evidence[kind] = validation_kit()["speed_summary"]("\n".join(evidence), int(code))
                evidence = []
        expected_series = {"self-test", "desktop"} if label == "suite" else {"self-test"}
        require(not evidence and set(speed_evidence) == expected_series, "Incomplete timing evidence")
        offline_evidence(log, speed_evidence["self-test"]["met"])
    if label == "suite":
        require("Selected functional checks complete." in log, "Missing checks")
        require(log.count("NOVA_ENV ") == 1, "Missing runtime metadata")
    if label in {"suite", "model-simulator"}:
        require(not re.search(r"skipped=|^FAILED\b", log, re.M), "Skipped or failed tests")
        require(re.search(r"^OK\s*$", log, re.M), "Missing test outcome")
    # A Windows ConnectEx client can bind 0.0.0.0:0 before connecting.
    # Match each listening socket to its own PID and most recent bind.
    bindings = {}
    listeners = binds = closes = 0
    operations = re.finditer(
        OWNER + r"winsock:(bind socket|listen socket|closesocket) (0x[0-9a-f]+)([^\n]*)", log
    )
    for event in operations:
        pid, op, handle, detail = event.groups()
        key = pid, handle
        require(pid in procs, f"{label}: socket operation without a process owner")
        if op == "bind socket":
            binds += 1
            endpoint = DEST.search(detail)
            require(endpoint, f"{label}: unrecognized bind")
            bound = ipaddress.ip_address(endpoint[1])
            require(
                bound.is_loopback or (bound.is_unspecified and endpoint[2] == "0"),
                f"{label}: unexpected interface or fixed non-loopback port",
            )
            bindings[key] = bound
        elif op == "listen socket":
            require(key in bindings and bindings[key].is_loopback, f"{label}: verify listening interface")
            listeners += 1
        else:
            closes += 1
            bindings.pop(key, None)
    require(binds == log.count("winsock:bind socket "), f"{label}: unattributed bind")
    require(closes == log.count("winsock:closesocket "), f"{label}: unattributed close")
    require(listeners == log.count("winsock:listen socket "), f"{label}: unattributed listener")
    if label == "idle-saved":
        require(listeners == 0, "Unexpected startup listener")
    else:
        require(listeners > 0, f"{label}: expected loopback server")
    # Connected sends have no new destination. Anything else requires investigation.
    sends = re.findall(OWNER + r"winsock:WS2_sendto socket ([^\n]*)", log)
    require(
        len(sends) == log.count("winsock:WS2_sendto socket ") and all(pid in procs for pid, _ in sends),
        f"{label}: unattributed send",
    )
    datagrams = [(pid, detail) for pid, detail in sends if "addr_len 0," not in detail]
    if label == "negative-control":
        require(
            len(datagrams) == 1
            and procs[datagrams[0][0]] == "python.exe"
            and "addr_len 16," in datagrams[0][1]
            and "PASS non-loopback UDP blocked with WinError 10013" in log,
            "Missing blocked UDP control",
        )
    else:
        require(not datagrams, f"{label}: explicit sendto destination")
    require(not re.search(r"winsock:(?:sendto|WSASendTo|WSASendMsg) ", log, re.I), "Review send event")

    # Wine sometimes resolves its own computer name when starting its helper services.
    # Restrict this exception to the observed wineboot hostname and loopback results.
    local_names = set(re.findall(OWNER + r'winsock:gethostname <- "([^"]+)"', log))
    lookup = r"(?:dnsapi:DnsQuery\w*|winsock:(?:getaddrinfo node|gethostbyname|gethostbyaddr|GetAddrInfoEx\w*))"
    lookups = re.findall(OWNER + lookup + r" ([^\n]*)", log, re.I)
    require(len(lookups) == len(re.findall(lookup, log, re.I)), f"{label}: unattributed resolver call")
    own_name = False
    rejected_lookup = 0
    for pid, detail in lookups:
        require(pid in procs, f"{label}: resolver call without a process owner")
        name = re.search(r'"([^"]+)"', detail)
        if name and name[1] in {"127.0.0.1", "::1"}:
            continue
        if (
            label == "negative-control"
            and procs.get(pid) == "python.exe"
            and name
            and name[1] == "nova-probe.invalid"
        ):
            rejected_lookup += 1
            continue
        require(procs.get(pid) == BOOT and name and (pid, name[1]) in local_names, f"{label}: review DNS event")
        own_name = True
    results = re.findall(r"winsock:getaddrinfo => .*?address ([^, }]+)", log)
    if label == "negative-control":
        require(
            rejected_lookup == 1 and "PASS numeric-only lookup rejected the reserved name" in log,
            "Missing resolver control",
        )
    require(len(lookups) == rejected_lookup or results, f"{label}: unverified name lookup")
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
    # Every unittest-only suite runs in --desktop mode. Some benchmark
    # reports also print unittest summaries, so this is only a lower bound.
    # release_counts independently verifies the exact count of each suite.
    minimum = {"model-simulator": 12}.get(label, 0)
    if label == "suite":
        minimum = sum(validation_kit()["UNIT_COUNTS"].values())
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
    if speed_evidence:
        totals["replay_speed"] = speed_evidence
        totals["all_replays_under_500_ms"] = all(r["met"] for r in speed_evidence.values())
    if label == "suite":
        totals["environment"] = json.JSONDecoder().raw_decode(log.split("NOVA_ENV ", 1)[1])[0]
        totals["benchmark_checks"] = release_counts(log)
    if label == "negative-control":
        totals["non_loopback_blocked_winerror"] = 10013
        totals["udp_control_blocked_winerror"] = 10013
        totals["numeric_only_resolver_control_detected"] = True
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
                    timeout=5400 if label == "suite" else 600,
                )
            if label == "self-test":
                with log.open("ab") as file:
                    file.write(f"\nNOVA_TIMING_EXIT self-test {proc.returncode}\n".encode())
            require(
                proc.returncode == 0 or (label == "self-test" and proc.returncode == 3),
                f"Failed {label} (exit {proc.returncode}). See private log {log}",
            )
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
        validation_kit()["stage_kit"](APP, stage)
        subprocess.run([sys.executable, str(APP / "tests/certificates.py"), str(stage / "tls")], check=True)
        with zipfile.ZipFile(opt.zip) as bundle:
            for name in bundle.namelist():
                require(
                    name.startswith("Nova/")
                    and ".." not in name.split("/")
                    and "\\" not in name
                    and ":" not in name,
                    "Unexpected archive path",
                )
            bundle.extractall(stage)
        win = "C:\\" + directory + "\\"
        py = [win + r"Nova\runtime\python.exe", "-I", "-B", "-u", "-X", "utf8"]
        run("negative-control", *py, win + "isolation_probe.py", "--under-wine-sandbox")
        run("idle-saved", *py, win + r"tests\launcher.py", "--saved-idle")
        run("self-test", win + r"Nova\Nova.exe", "--self-test")
        run(
            "suite",
            *py,
            win + r"tests\verify_release.py",
            "--cert-dir",
            win + "tls",
            "--desktop",
            "--record-speed",
        )
        run("model-simulator", *py, win + r"tests\model_probe.py")
        with (out / "manifest.log").open("wb") as log:
            subprocess.run(
                ["/usr/bin/shasum", "-a", "256", "-c", "Info/files.sha256"],
                cwd=stage / "Nova",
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
        "field_validation": {
            "windows_10": "not run",
            "windows_11": "not run",
            "live_model": "not run",
            "microphone": "not run",
        },
        "all_replays_under_500_ms": all(r["all_replays_under_500_ms"] for r in reports if "replay_speed" in r),
    }
    (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n")
    print("Isolation trace complete. The TCP, UDP and resolver controls are separate from the app.")
    print("500 ms replay target " + ("met." if result["all_replays_under_500_ms"] else "MISSED."))


if __name__ == "__main__":
    main()
