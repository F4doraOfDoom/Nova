"""Check an extracted Windows ZIP with its isolated interpreter.

Run from this repository or place tests/*.py, tests/fonts/, tests/acceptance_baseline.json,
diagnostics/check_model.py,
benchmarks/meeting_content.jsonl, benchmarks/meeting_review.jsonl and docs/Windows practice.html together in
the same relative layout outside Nova. Use --desktop or --windows only on
an isolated test desktop. The model simulator has a separate trace.
"""

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Explicit allowlist. Never auto-run new scripts, optional external game
# adapters, live-server modes, or tests requiring private audio.
BASIC = (
    "test_airgap",
    "protocol",
    "test_display_guard",
    "test_mixed_usage",
    "meeting_recovery",
    "meeting_journey",
    "prediction",
    "speaker",
    "observations",
    "performance",
    "ui",
    "voice_desktop",
    "ui_stress",
    "flow_stress",
    "local_flows",
    "navigation",
    "input_guard",
    "integrity",
    "voice",
    "quiet_speech",
    "stop_stress",
)
REPORTS = {
    "launch_env": "launch-env",
    "gateway_edges": "gateway-edges",
    "acceptance": "acceptance-contract",
    "utterance_safety": "utterance-safety",
    "voice_boundary": "voice-boundary",
    "latency_clocks": "latency-clocks",
    "bilingual_guards": "bilingual-guards",
    "capture_guards": "capture-guards",
    "general_guardrails": "general-guardrails",
    "replies": "spoken-replies",
    "workday_stress": "workday-state",
    "everyday": "everyday-guards",
    "destinations": "destinations",
    "windows_journeys": "windows-journeys",
    "microphones": "microphones",
    "meeting_devices": "meeting-devices",
    "meetings": "meeting-backend",
    "meeting_stress": "meeting-ui",
    "meeting_content": "meeting-content",
    "executive_flow": "executive-flow",
    "recorder_voice": "recorder-voice",
    "visual_guards": "visual-guards",
    "visual_workday": "workday-labels",
    "visual_diversity": "visual-hebrew-diversity",
    "gate_mutants": "gate-mutants",
    "resources": "resources",
}
# Counts are intentionally independent of the test reports. Change only when
# adding cases or deliberately revising a versioned corpus.
UNIT_COUNTS = {
    "test_airgap": 45,
    "protocol": 17,
    "test_display_guard": 11,
    "test_mixed_usage": 12,
    "meeting_recovery": 14,
    "meeting_journey": 3,
    "prediction": 10,
    "speaker": 13,
    "observations": 17,
    "performance": 26,
    "ui": 8,
    "voice_desktop": 26,
    "ui_stress": 46,
    "flow_stress": 31,
    "local_flows": 10,
    "navigation": 24,
    "input_guard": 23,
    "integrity": 10,
    "voice": 2,
    "quiet_speech": 10,
    "stop_stress": 3,
    "desktop": 6,
    "strokes": 3,  # One additional native-only case with --windows
    "inference_path": 15,
}
EXPECTED = {
    **{"unit-" + name: count for name, count in UNIT_COUNTS.items()},
    "launcher": 9,
    "launch-env": 4,
    "commands": 6538,
    "gateway-edges": 18,
    "acceptance-contract": 13,
    "utterance-safety": 6,
    "voice-boundary": 305,
    "latency-clocks": 16,
    "bilingual-guards": 10,
    "capture-guards": 15,
    "general-guardrails": 198,
    "spoken-replies": 1369,
    "workday-state": 3696,
    "everyday-guards": 22,
    "destinations": 20,
    "windows-journeys": 61,
    "microphones": 18,
    "meeting-devices": 259,
    "meeting-backend": 1834,
    "meeting-ui": 111,
    "meeting-content": 924,
    "executive-flow": 125,
    "recorder-voice": 4817,
    "visual-guards": 5,
    "workday-labels": 40,
    "visual-hebrew-diversity": 192,
    "gate-mutants": 14,
    "resources": 8,
    "everyday-desktop": 22,
    "native-journey-guards": 10,
    "native-journeys": 10,
}
DESKTOP = ("desktop", "strokes", "launcher", "inference_path", "everyday_desktop")
FIXTURES = (
    "benchmarks/meeting_content.jsonl",
    "benchmarks/meeting_review.jsonl",
    "tests/acceptance_baseline.json",
    "docs/Windows practice.html",
    "tests/fonts/Inter.ttf",
    "tests/fonts/Inter-OFL.txt",
    "tests/fonts/Manrope.ttf",
    "tests/fonts/Manrope-OFL.txt",
    "diagnostics/check_model.py",
)


def stage_kit(source, destination):
    """Copy only the QA kit. Keep source offline/ and runtime data out of the test path."""
    (destination / "tests").mkdir(parents=True)
    for script in (source / "tests").glob("*.py"):
        shutil.copyfile(script, destination / "tests" / script.name)
    for fixture in FIXTURES:
        path = destination / fixture
        path.parent.mkdir(exist_ok=True)
        shutil.copyfile(source / fixture, path)


def plan(cert_dir=None, *, desktop=False, windows=False):
    for name in (*BASIC, *REPORTS):
        flags = ()
        if name == "test_airgap" and cert_dir:
            flags = ("--cert-dir", str(cert_dir))
        elif name == "windows_journeys":
            flags = ("--check",)
        yield name, flags, REPORTS.get(name, "unit-" + name)
    if desktop or windows:
        for name in DESKTOP:
            if name == "everyday_desktop":
                yield name, ("--desktop",), "everyday-desktop"
            else:
                flags = ("--windows",) if windows and name in ("desktop", "strokes") else ()
                yield name, flags, name if name == "launcher" else "unit-" + name
    if windows:
        yield "native_journeys", ("--windows",), "native-journeys"


def unit_summary(output, expected, *, windows=False):
    """Reject an empty process, missing cases, duplicate tests and skipped or expected failures."""
    target = EXPECTED[expected] + int(windows and expected == "unit-strokes")
    text = output.replace("\r\n", "\n")
    runs = re.findall(r"(?m)^Ran (\d+) tests? in [0-9.]+s$", text)
    # Tracing child DLLs can append text to an in-progress verbose test
    # description. Require the full qualified ID, independent of trailing logs.
    cases = re.findall(r"\b(test_\w+) \(__main__\.([\w.]+)\.\1\)", text)
    if (
        runs != [str(target)]
        or len(cases) != target
        or len(set(cases)) != target
        or re.findall(r"(?m)^OK.*$", text) != ["OK"]
        or re.search(
            r"(?m)^(?:FAILED|ERROR:|FAIL:)|\.\.\. (?:skipped |expected failure|unexpected success)", text
        )
    ):
        raise ValueError(f"Missing, failed or duplicate tests in {expected}. Expected {target} distinct cases.")
    if windows and expected == "unit-desktop":
        # These two tests run outside unittest before the counted methods.
        for mode in ("controls", "images"):
            if (
                text.splitlines().count(
                    mode + " Desktop check passed. The temporary window verified the exact text."
                )
                != 1
            ):
                raise ValueError(f"Missing native {mode} desktop check")
    return target


JOURNEYS = {
    "native-journeys": [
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
    "native-journey-guards": [
        "missing-duplicate-or-replaced-proposal",
        "key-partial-0",
        "key-partial-1",
        "key-partial-2",
        "key-partial-3",
        "type-partial-0",
        "type-partial-1",
        "click-partial-0",
        "click-partial-1",
        "lost-focus-cleanup",
    ],
}


def native_display(report):
    build = report.get("windows_build")
    geometry = report.get("logical_geometry")
    return (
        type(build) is int
        and build >= 14393
        and report.get("windows_version") == f"10.0.{build}"
        and type(report.get("qt_displays")) is int
        and report["qt_displays"] == 1
        and type(report.get("windows_displays")) is int
        and report["windows_displays"] == 1
        and report.get("window_dpi") == 96
        and type(report.get("scale")) in (float, int)
        and report["scale"] == 1
        and isinstance(geometry, list)
        and len(geometry) == 4
        and all(type(v) is int for v in geometry)
        and geometry[2] >= 900
        and geometry[3] >= 640
    )


def routing_summary(report):
    """Verify the v3 route counts and retain advisory losses for comparison with the independent QA replay."""
    misses = report.get("routing_errors")
    rows = report.get("failed_rows")
    if (
        type(misses) is not int
        or type(rows) is not int
        or not 0 <= rows <= 12
        or not rows <= misses <= 5 * rows
        or report.get("baseline_version") != 3
        or report.get("rows") != 934
        or report.get("prompts") != 883
        or report.get("contextual_prompts") != 933
        or report.get("normalized_prompts") != 881
        or report.get("failed_prompts") != rows
        or report.get("failed_normalized_prompts") != rows
        or report.get("active_rows")
        != dict(required=734, required_correct=734, challenge=200, challenge_correct=200 - rows)
    ):
        raise ValueError("Inconsistent routing totals")
    if report["suite"] == "commands":
        loss = {"miss": misses} if misses else {}
        if (
            report.get("unit") != "simulated text routes"
            or report.get("challenge_regressions") != []
            or report.get("required") != {"correct": 3670}
            or report.get("asleep") != {"correct": 1868}
            or report.get("rejects") != {"correct": 1580}
            or report.get("commands") != {"correct": 3090 - misses, **loss}
            or report.get("challenge") != {"correct": 1000 - misses, **loss}
        ):
            raise ValueError("Missing or contradictory command outcomes")
    else:
        gains = report.get("gained_challenge_routes")
        if (
            report.get("routing_checks") != EXPECTED["commands"]
            or report.get("routing_unit") != "simulated text routes"
            or report.get("pinned_challenge_routes") != 940
            or report.get("lost_challenge_routes") != []
            or not isinstance(gains, list)
            or len(gains) + misses != 60
        ):
            raise ValueError("Missing or contradictory challenge outcomes")
    return rows, misses


def summary(output, expected, *, windows=False, build=None, routing=None):
    if expected.startswith("unit-"):
        return unit_summary(output, expected, windows=windows)
    marker = "NOVA_BENCHMARK "
    rows = [line[len(marker) :] for line in output.splitlines() if line.startswith(marker)]
    if len(rows) != 1:
        raise ValueError(f"{expected} requires exactly one NOVA_BENCHMARK report")
    report = json.loads(rows[0])
    target = EXPECTED.get(expected)
    if expected == "everyday-desktop" and isinstance(report, dict):
        native = report.get("native_switch")
        if native is False and report.get("wine") is True and report.get("wine_high_integrity_fixture") is True:
            target -= 1
        elif native is not True:
            raise ValueError("Activation evidence missing")
        if report.get("activation") != {
            "attempted": 1,
            "successful": int(native),
            "wine_fallback": int(not native),
        }:
            raise ValueError("Activation evidence inconsistent")
        if any(
            report.get(key) is not True for key in ("partial_cleanup", "nonbrowser_rejected", "blocked_send")
        ):
            raise ValueError("Dispatch guards untested")
    if (
        not isinstance(report, dict)
        or report.get("suite") != expected
        or type(report.get("checks")) is not int
        or report["checks"] != target
        or type(report.get("failures")) is not int
        or report["failures"] != 0
        or report.get("skipped", 0)
    ):
        raise ValueError(f"Failed or incomplete benchmark: {expected}")
    if expected in {"commands", "acceptance-contract"}:
        totals = routing_summary(report)
        if routing is not None and routing.setdefault("totals", totals) != totals:
            raise ValueError("CLI and independent routing replay disagree")
    if expected == "launcher" and (
        report.get("flags") != ["--help", "--version", "--check-settings", "--unknown"]
        or report.get("window_checks") != ["opened", "stable", "post-close", "exit", "gone"]
        or report.get("idle") is not False
    ):
        raise ValueError("Launcher evidence incomplete")
    if expected in ("native-journey-guards", "native-journeys"):
        if not build or any(
            report.get(k) != build[k]
            for k in ("version", "manifest_sha256", "executable_sha256", "suite_sha256")
        ):
            raise ValueError("Native journey results do not identify this build and test file")
        if report.get("planned") != 10 or report.get("completed") != JOURNEYS[expected]:
            raise ValueError("Incomplete journey results")
    if expected == "native-journey-guards":
        mutants = {
            "same-hwnd-new-uia-element",
            "mid-text-focus-196674",
            "mid-text-focus-None",
            "mid-text-field-b'42deaafe'",
            "mid-text-password-True",
            "focus-during-title",
            "late-held-16",
            "covered",
            "desktop-no-op",
            "omitted-ctrl-up",
        }
        names = report.get("detected_mutants", ())
        if (
            report.get("production_checks") != 46
            or len(names) != len(mutants)
            or set(names) != mutants
            or report.get("scope") != "portable-guards"
            or report.get("real_input_authorized") is not False
        ):
            raise ValueError("Missing native dispatch guard evidence")
    if expected == "native-journeys" and (
        not windows
        or not native_display(report)
        or report.get("scope") != "native-disposable-desktop"
        or report.get("real_input_authorized") is not True
        or report.get("synthetic_confirmation") is not True
        or report.get("proposals") != 11
        or report.get("authorized_dispatches") != 9
    ):
        raise ValueError("Incomplete consent and dispatch evidence")
    if expected == "workday-labels" and (
        report.get("total_checks") != 200
        or report.get("controlled_decoder_checks") != 7
        or report.get("desktop", {}).get("checks") != 18
        or report["desktop"].get("failures") != 0
    ):
        raise ValueError("Missing visual test cases")
    if expected == "windows-journeys" and (
        report.get("scope") != "markup-and-parser-only"
        or report.get("parser_only") is not True
        or report.get("prompts") != 22
        or report.get("modes") != 2
        or any(report.get(k) is not False for k in ("opened", "browser_launched", "windows_input", "speech"))
    ):
        raise ValueError("Only the static practice-page check is allowed here")
    # Do not aggregate incompatible denominators. Preserve challenge misses
    # and timing distributions separately in the original per-suite output.
    return report["checks"]


def e5_measurement(row):
    stages = row.get("stage_ms")
    details = row.get("detail_ms")
    expected = {"end", "queue", "speech", "route", "local_ai", "check", "dispatch", "paint"}
    if not isinstance(stages, dict) or not isinstance(details, dict) or set(stages) != expected:
        return False
    if not all(
        type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in (*stages.values(), *details.values())
    ):
        return False
    elapsed = details.get("inference_total", -1)
    overlap = details.get("inference_overlap", -1)
    return (
        "clock_unknown" not in details
        and elapsed > 0
        and 0 <= overlap <= elapsed
        and elapsed - overlap <= stages["local_ai"] + 0.00001
        and stages["paint"] > 0
        and stages["dispatch"] > 0
        and math.isclose(sum(stages.values()), row["full_ms"], abs_tol=0.00001)
    )


def offline_summary(output):
    # A successful --benchmark prints the same timing evidence as --self-test.
    # Require all local phases independently of the speed verdict.
    checkpoints = (
        "files verified by SHA-256.",
        "134 offline voice clips read.",
        "934 rows",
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
    )
    lines = output.splitlines()
    steps = [line for line in lines if line.startswith("PASS   ")]
    if (
        len(steps) != len(checkpoints)
        or any(expected not in line for expected, line in zip(checkpoints, steps, strict=True))
        or not re.match(r"^PASS   [1-9][0-9]*,[0-9]{3} files verified", steps[0])
        or " 0 failures, 0 newly missed challenge routes." not in steps[2]
        or len(
            [
                line
                for line in lines
                if line.startswith("Offline check passed in ") and line.endswith("Saved server not tested.")
            ]
        )
        != 1
        or any(line.startswith("FAIL") for line in lines)
    ):
        raise ValueError("Incomplete offline self-test evidence")


def speed_summary(output, code, profile="e5_scroll"):
    marker = "NOVA_SPEED "
    lines = [line[len(marker) :] for line in output.splitlines() if line.startswith(marker)]
    if len(lines) != 1:
        raise ValueError("Missing or duplicate speed evidence")
    record = json.loads(lines[0])
    if not isinstance(record, dict):
        raise ValueError("Not a speed report")
    values = record.get("elapsed_ms")
    if (
        record.get("profile") != profile
        or record.get("language") != "Auto"
        or record.get("input") != "synthetic_audio"
        or record.get("endpoint") != "test_window_repaint"
        or record.get("trials") != 20
        or record.get("goal_ms") != 500
        or not isinstance(values, list)
        or len(values) != 20
        or not all(type(v) in {int, float} and math.isfinite(v) and v > 0 for v in values)
    ):
        raise ValueError("Missing timing trials or incorrect profile")
    under = sum(v < 500 for v in values)
    if (
        type(record.get("under")) is not int
        or record["under"] != under
        or record.get("met") is not (under == 20)
        or code != (0 if under == 20 else 3)
    ):
        raise ValueError("Timing evidence contradicts pass/fail status")
    trials = [json.loads(line) for line in output.splitlines() if line.startswith('{"trial":')]
    if profile == "e5_scroll":
        warm = trials[0] if trials else {}
        duration = warm.get("full_ms")
        if (
            len(trials) != 21
            or warm.get("profile") != "warm_e5"
            or warm.get("outcome") != "response"
            or type(duration) not in (float, int)
            or not math.isfinite(duration)
            or duration <= 0
            or warm.get("stage_ms") != {"local_ai": duration}
            or any(type(row.get("trial")) is not int or row["trial"] <= 0 for row in trials)
            or any(a["trial"] >= b["trial"] for a, b in zip(trials[:-1], trials[1:], strict=True))
        ):
            raise ValueError("Missing warm-up or inconsistent timing sequence")
    paints = [row for row in trials if row.get("profile") == profile]
    if (
        len(paints) != 20
        or any(type(row.get("trial")) is not int for row in paints)
        or len({row["trial"] for row in paints}) != 20
        or any(
            row.get("sample") != ("HE" if i % 2 else "EN")
            or row.get("outcome") != "painted"
            or row.get("language") != "Auto"
            or row.get("full_ms") != values[i]
            or (profile == "e5_scroll" and not e5_measurement(row))
            for i, row in enumerate(paints)
        )
        or record.get("by_language_ms") != {"EN": values[::2], "HE": values[1::2]}
    ):
        raise ValueError("Repaint evidence, language split and timing series differ")
    return record


def contain_test_processes():
    """The test host owns the only handle. All descendants exit if the host times out."""
    import ctypes as c
    from ctypes import wintypes as w

    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [w.LPVOID, w.LPCWSTR]
    k.CreateJobObjectW.restype = w.HANDLE
    k.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, w.LPVOID, w.DWORD]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.GetCurrentProcess.restype = w.HANDLE
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION is 144 bytes on x64.
    info = (w.DWORD * 36)()
    info[4] = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    job = k.CreateJobObjectW(None, None)
    if (
        c.sizeof(c.c_void_p) != 8
        or not job
        or not k.SetInformationJobObject(job, 9, c.byref(info), c.sizeof(info))
        or not k.AssignProcessToJobObject(job, k.GetCurrentProcess())
    ):
        raise c.WinError(c.get_last_error())
    return job


def main():
    from offline import ROOT, RUNTIME, VERSION

    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--cert-dir", type=Path, help="disposable fixtures generated by certificates.py")
    parser.add_argument("--desktop", action="store_true", help="test GUI and input on an isolated desktop")
    parser.add_argument(
        "--windows", action="store_true", help="include --desktop plus native UI Automation and app capture"
    )
    parser.add_argument(
        "--record-speed",
        action="store_true",
        help="keep the isolation trace when speed misses. Does not certify performance",
    )
    args = parser.parse_args()
    if os.name != "nt" or Path(sys.executable) != RUNTIME / "python.exe":
        parser.error("Use Nova's runtime\\python.exe -I -B -X utf8 to run this test.")
    cert_dir = args.cert_dir.resolve() if args.cert_dir else None
    if not cert_dir or not cert_dir.is_dir():
        parser.error("Provide --cert-dir with the test TLS files generated by certificates.py")
    if VERSION != "1.1.0":
        parser.error("The extracted version and validation kit differ")
    contain_test_processes()
    meta = dict(
        version=VERSION,
        os_build=list(sys.getwindowsversion()[:3]),
        manifest_sha256=hashlib.sha256((ROOT / "Info" / "files.sha256").read_bytes()).hexdigest(),
        executable_sha256=hashlib.sha256((ROOT / "Nova.exe").read_bytes()).hexdigest(),
        scope="native" if args.windows else "desktop" if args.desktop else "core",
        live_model="not tested",
        physical_microphone="not tested",
        scripted_meeting_accuracy="human review required",
    )
    meta["suite_sha256"] = hashlib.sha256(
        Path(__file__).with_name("native_journeys.py").read_bytes()
    ).hexdigest()
    print("NOVA_ENV " + json.dumps(meta, separators=(",", ":")), flush=True)
    timings = {}
    python = [sys.executable, "-I", "-B", "-u", "-X", "utf8"]
    deadline = time.monotonic() + 5400
    reports = {}
    routing = {}
    env = os.environ.copy()
    for key in ("NOVA_ENDPOINT", "NOVA_BEARER"):
        env.pop(key, None)

    def run(command, label, report=None, *, speed=False):
        print(f"\n--- {label} ---", flush=True)
        timeout = min(600, deadline - time.monotonic())
        if timeout <= 0:
            raise TimeoutError("Release validation exceeded its total time budget")
        # A pipe held open by a hung grandchild can block subprocess cleanup forever.
        # A regular file lets the owning process enforce the deadline even then.
        with tempfile.TemporaryFile() as handle:
            child = subprocess.run(command, env=env, timeout=timeout, stdout=handle, stderr=handle)
            handle.seek(0)
            output = handle.read().decode("utf-8", errors="replace")
        print(output, end="", flush=True)
        if speed:
            if label == "self-test":
                offline_summary(output)
            timings[label] = speed_summary(output, child.returncode)
            print(f"NOVA_TIMING_EXIT {label.split()[0]} {child.returncode}", flush=True)
        else:
            child.check_returncode()
        if (
            "skipped=" in output
            or " ... skipped " in output
            or any(line.startswith("FAILED") for line in output.splitlines())
        ):
            raise ValueError("Skipped or failed test in " + label)
        if report:
            if report in reports:
                raise ValueError("Duplicate suite " + report)
            reports[report] = summary(output, report, windows=args.windows, build=meta, routing=routing)
        elif not speed:
            raise ValueError("No result rule for " + label)

    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="Nova QA ") as folder:
        # windows_journeys can import the adjacent source tree in developer
        # mode. The isolated copy ensures all scripts see only the ZIP's app.
        kit = Path(folder)
        stage_kit(source, kit)
        page = "Windows practice.html"
        if (kit / "docs" / page).read_bytes() != (ROOT / "Info" / page).read_bytes():
            raise ValueError("Practice page differs between the test kit and installed package")
        run([*python, str(RUNTIME / "start.py"), "--self-test"], "self-test", speed=True)
        run(
            [*python, str(kit / "tests" / "native_journeys.py"), "--check"],
            "native guards",
            "native-journey-guards",
        )
        run([*python, str(RUNTIME / "start.py"), "--benchmark-commands"], "routing", "commands")
        for name, flags, report in plan(cert_dir, desktop=args.desktop, windows=args.windows):
            script = kit / "tests" / (name + ".py")
            run([*python, str(script), *flags], script.name, report)
        if args.desktop or args.windows:
            run([str(ROOT / "Nova.exe"), "--benchmark"], "desktop benchmark", speed=True)
    required = {"native-journey-guards", "commands"} | {
        name for _, _, name in plan(cert_dir, desktop=args.desktop, windows=args.windows)
    }
    if reports.keys() != required:
        raise ValueError("Incomplete release validation")
    print("NOVA_RELEASE " + json.dumps(reports, separators=(",", ":")), flush=True)
    passed = all(record["met"] for record in timings.values())
    print(
        "NOVA_RELEASE_SPEED "
        + json.dumps({name: r["under"] for name, r in timings.items()}, separators=(",", ":")),
        flush=True,
    )
    print("Selected functional checks complete. See separate speed and field results.")
    print("500 ms replay target " + ("met." if passed else "MISSED."))
    print("No live service or physical microphone tested.")
    if not passed and not args.record_speed:
        raise SystemExit(3)


if __name__ == "__main__":
    main()
