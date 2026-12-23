"""Summarize private Windows bench evidence without exporting guest text, paths or frames."""

import math
import re
import signal
import statistics
from pathlib import Path
from xml.etree import ElementTree as ET

import audit
import matrix
from console import check


def complete(bench, times):
    """A successful trial cannot substitute for the launcher and its cleanup."""
    if bench.get("passed") is not True or "failure" in bench or bench.get("simulation"):
        return False
    if bench.get("cleanup_errors") or type(bench.get("discard")) is not bool:
        return False
    codes = bench.get("exit_codes", {})
    required = ["media", "test"]
    sequence = [
        "media_started",
        "media_finished",
        "kit_ready",
        "test_started",
        "test_finished",
        "trial_complete",
        "audit_verified",
    ]
    if bench.get("mode") == "cold":
        ready = "serial_ready" if "serial_ready" in times else "operator_ready"
        startup = ["lab_started", "qmp_ready", "bridge_started", "bridge_ready", ready, "test_started"]
        shutdown = "quit_requested" if bench["discard"] else "powerdown_requested"
        if ({"quit_requested", "powerdown_requested"} & set(times)) != {shutdown}:
            return False
        sequence.extend([shutdown, "lab_stopped"])
        required.append("lab")
        if type(codes.get("bridge")) is not int or codes["bridge"] not in (0, -signal.SIGTERM):
            return False
    elif bench.get("mode") == "attach":
        if bench["discard"] or {"powerdown_requested", "quit_requested", "lab_stopped"} & set(times):
            return False
        startup = ["attached", "media_started"]
    else:
        return False
    sequence.append("finished")
    for steps in (startup, sequence):
        if any(key not in times for key in steps):
            return False
        if [times[k] for k in steps] != sorted(times[k] for k in steps):
            return False
    return all(type(codes.get(k)) is int and codes[k] == 0 for k in required)


def evidence(bench):
    path = Path(bench["result"])
    check(
        path.is_absolute()
        and path == path.resolve()
        and path.name == "result.json"
        and path.parent.parent == Path(bench["run_dir"])
        and re.fullmatch("run-[a-f0-9]{16}", path.parent.name),
        "Invalid trial folder",
    )
    result = audit.parse(audit.read(path, 128 << 10))
    check(
        all(result[k] == bench[k] for k in ("guest_uuid", "scenario", "zip", "accel"))
        and bench["accel"] in ("kvm", "hvf", "tcg", "icount", "unverified")
        and result["emulated"] is bench["emulated"]
        and result["run"] == path.parent.name[4:]
        and result["scenario"] in audit.SCENARIOS
        and audit.is_digest(result["zip"]),
        "Mismatched trial",
    )
    events = list(audit.lines(path.parent / "trace.jsonl", result["trace"]))
    previous = 0
    for event in events:
        check(type(event["host_ms"]) is int and previous <= event["host_ms"] <= 10**12, "Invalid trace time")
        previous = event["host_ms"]
    return path.parent, result, events


def replay(folder, result, events, mode):
    if mode is None:
        check("matrix" not in result, "Unexpected replay")
        return []
    check(mode in matrix.MODES, "Unknown matrix")
    (end,) = [e for e in events if e["kind"] == "matrix_finished"]
    rows = list(audit.lines(folder / "matrix.jsonl", end["sha256"]))
    summary = matrix.verify(rows, result["run"], mode)
    check(
        matrix.encode(summary) == matrix.encode(result["matrix"])
        and end["status"] == summary["status"]
        and end["name"] == mode,
        "Replay mismatch",
    )
    return rows


def timings(events, scenario):
    stamps = {}
    costs = []
    cases = list(audit.SCENARIOS[scenario])
    stop = "he_stop" if scenario in ("refusals", "full") else "en_stop"
    cases.append(audit.Case(stop, "stop"))
    start = first = last = played = reply = None
    for row in events:
        kind, at = row["kind"], row["host_ms"]
        if kind == "cd":
            stamps["cd_" + row["name"]] = at
        elif kind in ("started", "matrix_started", "matrix_finished", "ready", "microphone_off"):
            stamps[kind] = at
        elif kind == "voice":
            if start is None:
                start = at
            else:
                reply = at
        elif kind == "played":
            played = at
        elif kind == "observation":
            msg = row["guest"]
            stamps.setdefault("guest_" + msg["kind"], at)
            if start is None:
                continue
            target = cases[len(costs)].kind
            match = (
                msg["kind"] == "fixture"
                and target not in ("none", "stop")
                and msg["state"]["event"] == ("focus" if target == "tab" else target)
            )
            if match or (target == "stop" and msg["kind"] == "bar_closed"):
                if first is None:
                    first = at
                last = at
        elif kind == "passed":
            case = cases[len(costs)]
            check(case.label == row["name"] and played is not None and start is not None, "Missing command")
            check((first is None) == (case.kind == "none"), "Missing desktop effect")
            costs.append(
                (
                    case.label,
                    at - start,
                    first - start if first is not None else None,
                    first - reply if first is not None and reply is not None else None,
                    at - max(last or 0, played),
                )
            )
            start = first = last = played = reply = None
    return stamps, costs


def diagnostic(bench, t):
    if bench.get("simulation"):
        return "Simulation only. Run the isolated Windows bench before accepting this result."
    if "trial_complete" in t:
        if bench.get("mode") == "cold" and "lab_stopped" not in t:
            return "Check shutdown in lab.log. Discard the interrupted overlay."
        return "Verify the pinned ZIP, complete trial evidence and process exits before rerunning."
    if "test_started" in t:
        return "Inspect test.log and the last private frame for the first missing action or failed check."
    if bench.get("mode") == "attach" and "attached" not in t:
        return "Verify the running lab, private sockets and matching microphone boot UUID."
    if bench.get("exit_codes", {}).get("media") not in (None, 0, -signal.SIGTERM):
        return "Inspect media.log for ZIP verification and ISO creation errors."
    if "qmp_ready" not in t and bench.get("mode") == "cold":
        return "Inspect lab.log for seal, disk, accelerator or startup errors."
    return "Check bridge.log, desktop readiness and media.log before starting a new trial."


STAGES = {
    "direct": "Speech end to visible effect",
    "request": "Request end to review prompt",
    "approval": "Confirmation end to visible effect",
    "total": "Request end to effect, including approval",
}


def duration(value):
    if value is None:
        return "Unavailable"
    check(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 10**12, "Bad duration")
    if 499.9995 <= value < 500:
        return "<500 ms"
    return f"{value:,.3f} ms"


def latency_section(bench, data):
    """The audit supplies intervals anchored to speech end. Never infer them from clip-start costs."""
    lines = ["## End-to-end visible feedback", ""]
    if data is None:
        return "TIMING UNSCORED", lines + ["No verified speech-end timing is available.", ""], None
    check(data["goal_ms"] == 500 and isinstance(data["rows"], list), "Unknown latency contract")
    hardware = bench["accel"] in ("kvm", "hvf") and not bench["emulated"]
    eligible = hardware and data["eligible"] is True
    aggregate = [row for row in data["rows"] if row["stage"] in ("direct", "approval")]
    gated = data["rows"]
    # Apply a second strict comparison. A rounded value at 500 cannot earn a pass.
    valid = eligible and bool(gated) and type(data["passes"]) is bool
    outputs = []
    totals_over = 0
    late = 0
    names = {s for c in audit.SCENARIOS[bench["scenario"]] for s in (c.clip, c.label)}
    names.update(("en_stop", "he_stop"))
    for n, row in enumerate(data["rows"], 1):
        stage, value = row["stage"], row["ms"]
        text = duration(value)
        check(value is not None and stage in STAGES, "Incomplete interval")
        name = row["name"] if row["name"] in names else f"case-{n}"
        if stage == "total" and eligible and value >= 500:
            totals_over += 1
        if not eligible:
            verdict = "Unscored"
        elif value >= 500 or row["passes"] is False:
            verdict = "🔴 Missed"
            late += 1
        elif row["passes"] is True:
            verdict = "Under 500 ms"
        else:
            verdict = "Unscored"
            valid = False
        outputs.append(f"| `{name}` | {STAGES[stage]} | {text} | {verdict} |")
    if not hardware:
        reason = (
            "Software emulation is non-real-time."
            if bench["accel"] in ("tcg", "icount")
            else "The backend is unverified or the controller used emulated timing."
        )
    else:
        reason = "The audit could not establish eligible speech-end timing."
    if not valid:
        status, met = "TIMING UNSCORED", None
        lines += [f"**Unscored.** {reason} Use a supported hardware run with complete timing evidence.", ""]
    elif late or not data["passes"]:
        status, met = "LATENCY MISSED", False
        lines += [
            f"🔴 **Latency goal missed.** {late} of {len(gated)} measured response intervals "
            "missed the strict under-500-ms target.",
            "",
        ]
    else:
        status, met = "RESPONSE GOAL MET", True
        lines += [f"**All {len(gated)} measured response intervals were under 500 ms.**", ""]
    if totals_over:
        lines += [
            f"**Full exchanges at or over 500 ms · {totals_over}.** "
            "These totals include the spoken approval exchange and human wait.",
            "",
        ]
    if valid:
        lines += [
            "| Interval | Under 500 ms | Misses | Median | P95 | Worst |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
        for stage, label in STAGES.items():
            group = [r for r in gated if r["stage"] == stage]
            values = sorted(r["ms"] for r in group)
            count = len(values)
            if count:
                fast = sum(r["passes"] is True and r["ms"] < 500 for r in group)
                lines.append(
                    f"| {label} | {fast}/{count} | {count - fast} | {duration(statistics.median(values))} | "
                    f"{duration(values[math.ceil(0.95 * count) - 1])} | {duration(values[-1])} |"
                )
        lines += ["", "P95 uses the nearest rank. With fewer than 20 samples it equals the worst result.", ""]
    if valid and aggregate:
        lines += [
            f"Direct actions and post-confirmation effects · {len(aggregate)} samples · "
            f"Median **{duration(data['median_ms'])}** · P95 **{duration(data['p95_ms'])}**.",
            "",
        ]
    if outputs:
        lines += [
            "| Command | Measured interval | Elapsed | Verdict |",
            "| --- | --- | ---: | --- |",
            *outputs,
            "",
        ]
    lines += [
        "The review prompt is measured before the spoken prompt. Post-confirmation time begins at the "
        "last spoken digit and includes the withdrawal safeguard. The full exchange is shown separately. "
        "Only direct and post-confirmation effects contribute to the median and P95. The strict timing "
        "check also requires timely review prompts and includes the complete spoken exchange.",
        "",
    ]
    return status, lines, met


def latency_verdict(bench, latency):
    try:
        return latency_section(bench, latency)
    except (KeyError, ValueError, RuntimeError, TypeError, AttributeError, OverflowError):
        return latency_section(bench, None)


def write(log_folder: Path, bench: dict):
    """Write local Markdown and JUnit. Invalid evidence is a failed report, never a silent success."""
    times = {k: v for k, v in bench.get("elapsed_ms", {}).items() if type(v) is int and 0 <= v <= 10**12}
    stamps, costs, rows = {}, [], []
    verified = False
    latency = None
    required = bench.get("require_latency") is True
    try:
        folder, result, events = evidence(bench)
        stamps, costs = timings(events, result["scenario"])
        rows = replay(folder, result, events, bench["matrix"])
        if complete(bench, times):
            proof = audit.verify(folder, bench["zip"])
            verified = (
                proof["passed"] is True
                and proof["trace"] == result["trace"]
                and proof["guest_uuid"] == bench["guest_uuid"]
                and proof["scenario"] == bench["scenario"]
                and proof["cases"] == len(costs)
                and proof["matrix"] == result.get("matrix")
                and proof["emulated"] is bench["emulated"]
                and proof["accel"] == bench["accel"]
            )
            if verified:
                latency = proof.get("latency")
    except (OSError, ValueError, RuntimeError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
        # Invalid or missing input is expected after interruption. Never echo raw exception or guest strings.
        verified = False

    suite = ET.Element("testsuite", name="Nova Windows bench", errors="0")
    if "finished" in times:
        suite.set("time", f"{times['finished'] / 1000:.3f}")

    def test(group, name, failure=None, duration=None, skipped=None):
        case = ET.SubElement(suite, "testcase", classname=group, name=name)
        if duration is not None:
            case.set("time", f"{duration / 1000:.3f}")
        if failure:
            ET.SubElement(case, "failure", message=failure).text = failure
        elif skipped or not verified:
            ET.SubElement(case, "skipped", message=skipped or "Incomplete run")

    misses = sum(row["outcome"] not in ("exact", "inert") for row in rows[:-1])
    speed, timing_lines, met = latency_verdict(bench, latency)
    if "latency_passed" in bench and met is not bench["latency_passed"]:
        speed, timing_lines, met = latency_verdict(bench, None)
    status = "FAILED OR INCOMPLETE" if not verified else "UNMET EXPECTATIONS" if misses else "FUNCTIONAL PASS"
    if verified:
        status += " · " + speed
    source = {"cold": "Fresh Windows VM", "attach": "Existing Windows VM"}.get(bench.get("mode"), "Unknown")
    backend = {
        "kvm": "KVM",
        "hvf": "HVF",
        "tcg": "TCG (non-real-time)",
        "icount": "icount (non-real-time)",
    }.get(bench.get("accel"), "unverified accelerator")
    source += " · " + backend
    if bench.get("simulation"):
        source = "Simulation only"
    lines = [f"# Nova regression report — {status}", "", f"**Run mode** · {source}", ""]
    if verified:
        lines += [
            f"Verified **{len(costs)}/{len(costs)} desktop cases** in **{bench['scenario']}** "
            f"for ZIP SHA-256 `{bench['zip']}`.",
            "",
        ]
        test("bench", "Lifecycle and evidence")
        title = "Visible feedback under 500 ms"
        if met:
            test("latency", title)
        elif required:
            test("latency", title, speed)
        else:
            test("latency", title, skipped=speed)
    else:
        advice = diagnostic(bench, times)
        lines += [
            f"**Evidence incomplete or rejected.** {advice}",
            "",
            "Any timings below are diagnostic only. No partial case is certified.",
            "",
        ]
        test("bench", "Lifecycle and evidence", advice)
        if bench.get("cleanup_errors"):
            lines += [
                "**Cleanup also failed.** Inspect the original failure and cleanup errors in bench.json.",
                "",
            ]
    if misses:
        lines += [f"🔴 **{misses} replay expectations unmet.** Each miss fails a JUnit case.", ""]
    lines += [
        "The desktop trial uses synthetic clips through a virtual microphone. It measures host observations "
        "and includes playback, approvals and checks. Live microphone latency and remote inference are untested.",
        "",
        *timing_lines,
        "## Host timings",
        "",
        "| Phase | Host ms |",
        "| --- | ---: |",
    ]

    def span(label, marks, start, end):
        if start in marks and end in marks and marks[end] >= marks[start]:
            lines.append(f"| {label} | {marks[end] - marks[start]:,} |")

    span("Total bench time", dict(times, origin=0), "origin", "finished")
    span("Build ISO and check ZIP", times, "media_started", "media_finished")
    span("Verify base and boot to QMP", times, "lab_started", "qmp_ready")
    span("Start audio bridge", times, "bridge_started", "bridge_ready")
    span("Boot to guest readiness beacon", times, "lab_started", "serial_ready")
    span("Kit ready to operator confirmation", times, "kit_ready", "operator_ready")
    span("Controller lifetime", times, "test_started", "test_finished")
    span("Trace start to CD bootstrap", stamps, "started", "cd_checking")
    span("Guest ZIP check", stamps, "cd_checking", "cd_extracting")
    span("Extract release", stamps, "cd_extracting", "cd_launching")
    span("Bootstrap and verify extracted files", stamps, "cd_launching", "guest_system")
    span("Guest replay observed by host", stamps, "matrix_started", "matrix_finished")
    launch = "matrix_finished" if "matrix_finished" in stamps else "guest_system"
    span("Start practice app and Nova", stamps, launch, "guest_launched")
    span("Launcher to visible UI", stamps, "guest_launched", "guest_main_visible")
    span("Visible UI to settled listening", stamps, "guest_main_visible", "ready")
    span("Controller trace start to ready", stamps, "started", "ready")
    span("Stop return to capture check", stamps, "guest_bar_closed", "microphone_off")
    span("Independent evidence audit", times, "trial_complete", "audit_verified")
    span("ACPI shutdown", times, "powerdown_requested", "lab_stopped")
    span("Disposable VM quit", times, "quit_requested", "lab_stopped")
    lines += ["", "Phases can overlap during boot. Host polling and operator waits can add time.", ""]
    if costs:
        lines += [
            "## Desktop commands",
            "",
            "| Command | Total ms | First effect ms | Reply to effect ms | Final checks ms |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for label, total, first, reply, tail in costs:
            test("desktop", label, duration=total)
            values = " | ".join("—" if n is None else f"{n:,}" for n in (total, first, reply, tail))
            lines.append(f"| `{label}` | {values} |")
        slow = max(costs, key=lambda item: item[1])
        lines += [
            "",
            "Total starts at the first clip request. First effect is the first matching desktop change "
            "or the voice bar closing for Stop. Refusals and silence should have no effect. Reply timing "
            "starts at the response clip request. Final checks include settling, screenshots and any "
            "remaining wait after the last effect or playback, whichever came later.",
            "",
            f"The longest observed case was `{slow[0]}` at {slow[1]:,} host ms. "
            "Check for deliberate expiry and settling waits before investigating recognition speed.",
            "",
        ]
    if rows:
        summary = rows[-1]
        lines += [
            "## Guest recognition replay",
            "",
            f"Model load **{summary['load_ms']:,.3f} guest ms** · Clip compute "
            f"**{summary['compute_ms']:,.3f} guest ms**. Replay bypasses audio devices and input dispatch.",
            "",
            f"**{misses - summary['regressions']} known misses** · "
            f"**{summary['regressions']} regressions** · **{summary['false_approvals']} false approvals**.",
            "",
            "| Fixture | Condition | Outcome | Guest compute ms |",
            "| --- | --- | --- | ---: |",
        ]
        for row in rows[:-1]:
            outcome = row["outcome"]
            failure = None
            if outcome not in ("exact", "inert"):
                failure = "Regression" if row["regression"] else "Known miss"
                if row["false_approval"]:
                    failure += " (false approval)"
                failure += " — " + outcome
            test("replay", row["condition"] + "." + row["name"], failure)
            text = "🔴 " + failure if failure else outcome
            lines.append(f"| `{row['name']}` | {row['condition']} | {text} | {row['compute_ms']:,.3f} |")
        if misses:
            lines += [
                "",
                "Review false approvals first. Known misses remain unmet even when the "
                "frozen regression baseline permits them.",
            ]
    elif bench.get("matrix"):
        lines += ["**Requested replay evidence is missing or invalid.**"]
    else:
        lines += ["No recognition matrix was requested."]
    suite.set("tests", str(len(suite)))
    suite.set("failures", str(len(suite.findall("testcase/failure"))))
    suite.set("skipped", str(len(suite.findall("testcase/skipped"))))
    ET.indent(suite)
    with (log_folder / "report.md").open("x", encoding="utf-8") as output:
        output.write("\n".join(lines) + "\n")
    with (log_folder / "junit.xml").open("xb") as output:
        ET.ElementTree(suite).write(output, encoding="utf-8", xml_declaration=True)
    if required and bench.get("passed") is True and not met:
        raise RuntimeError("Required visible feedback under 500 ms was missed or unverified. See report.md.")
