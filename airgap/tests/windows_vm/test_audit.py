"""Exercise saved-run verification with a synthetic guest. No VM, device or subprocess."""

import contextlib
import hashlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zlib
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import audit
import matrix
import media
import run
from test_evidence import APPROVE, FILES, HANDLES, MIC, RUN, WAIT, change, opening, panel, statement
from test_matrix import report as matrix_report
from test_pixels import paint

from evidence import PROPOSALS, Record

PIN = "d" * 64


def sha(data):
    return hashlib.sha256(data).hexdigest()


def png(width=1280, height=800):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    head = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = zlib.compress(bytes((width * 3 + 1) * height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", data) + chunk(b"IEND", b"")


IMAGE = png()


class Simulation(run.Trial):
    """Drive the production scenario runner with synthetic speech responses and clocks."""

    def __init__(self, folder, scenario, mode):
        folder.mkdir()
        kit = dict(run=RUN, zip=PIN, iso="e" * 64, files=FILES, verifiers=media.verifiers(RUN, PIN, mode))
        if mode:
            kit["matrix"] = mode
        self.folder = folder
        self.record = Record(kit)
        self.trace, self.cases = [], []
        self.images = self.mic = self.at = 0
        self.guard = self.previous_code = None
        self.manifest = run.live_manifest()
        self.voiced = 0
        self.echo = False
        self.emulated = False
        self.event(
            "started",
            kit=kit,
            clock_us=1_000_000,
            accel="unverified",
            scenario=scenario,
            emulated=False,
            guest_uuid="00000000-0000-4000-8000-000000000001",
        )
        self.report = dict(
            run=RUN,
            zip=PIN,
            scenario=scenario,
            completed=self.cases,
            accel="unverified",
            passed=True,
            emulated=False,
            guest_uuid=self.trace[0]["guest_uuid"],
        )
        with (
            patch("run.counters", side_effect=lambda: [self.mic, 0]),
            patch("run.time.sleep"),
            patch("run.control", side_effect=self.bridge),
            patch("run.audio_evidence", side_effect=lambda: dict(sha256=self.digest, voiced=self.voiced)),
        ):
            self.run(scenario)
        self.save()

    def bridge(self, name):
        if name == "!active":
            return ["active mic=0" if self.record.closed else "active mic=1"]
        if name in ("!echo-on", "!echo-off"):
            self.echo = name == "!echo-on"
            return ["echo on" if self.echo else "echo off"]
        if name == "!echo-status":
            return [f"echo active={int(self.echo)} sent={4800 if self.echo else 0} dropped=0"]
        raise AssertionError(name)

    def save(self):
        log = b"".join(json.dumps(row).encode() + b"\n" for row in self.trace)
        (self.folder / "trace.jsonl").write_bytes(log)
        self.report["trace"] = sha(log)
        (self.folder / "result.json").write_text(json.dumps(self.report))

    def event(self, kind, **data):
        host = self.trace[-1]["host_ms"] if self.trace else 0
        self.trace.append(dict(kind=kind, host_ms=host + (1000 if kind == "microphone_off" else 100), **data))

    def capture(self, label):
        self.images += 1
        name = f"{self.images:05d}-{label}.png"
        data = paint(label, self.record.state, self.record.frame)
        (self.folder / name).write_bytes(data)
        self.event("frame", name=name, sha256=sha(data))

    def observe(self, kind, **fields):
        self.at += 0.025
        if kind == "input":
            fields["observed"] = self.at
        if kind == "fixture":
            fields["state"]["t"] = self.at
        msg = dict(kind=kind, run=RUN, sequence=self.record.sequence + 1, at=self.at, **fields)
        self.event("observation", guest=msg)
        self.record.observe(msg)
        if kind == "panel":
            self.last_panel_at = run.CLOCK()

    def begin(self):
        self.capture("before")
        for stage in ("checking", "extracting", "launching"):
            self.event("cd", name=stage)
        self.capture("movie")
        for kind, fields in opening():
            self.observe(kind, **deepcopy(fields))
            if kind == "system" and (mode := self.record.kit.get("matrix")):
                self.event("matrix_started", name=mode)
                rows = matrix_report(mode, misses=True)
                log = "".join(matrix.encode(row) + "\n" for row in rows).encode()
                (self.folder / "matrix.jsonl").write_bytes(log)
                self.event("matrix_finished", name=mode, sha256=sha(log), status=rows[-1]["status"])
                self.report["matrix"] = rows[-1]
            if kind == "main_visible":
                self.capture("desktop")
            if fields.get("action") == "Hands-free":
                self.capture("hands")
        self.observe("panel", **panel(MIC))
        self.capture("listening")
        self.quiet(1.6)
        self.checkpoint()
        self.event("ready", mic=True)

    def pump(self):
        pass

    def wait(self, test, message, timeout=50):
        if test():
            return
        if self.record.closed:
            self.at += 2.8
            self.observe("stopped_alive")
            self.observe("finished")
        elif self.record.proposal():
            text = self.record.panel[-1]
            if (
                self.command == "he_type_hello"
                and self.record.state["second"] == "שלום"
                and not self.record.retarget
            ):
                self.observe("retarget")
                self.update("focus", focus=HANDLES["first"])
            self.observe("panel", **panel(WAIT, APPROVE, "Cancel", text))
            if test():
                return
            for n in range(14, 0, -1):
                self.at += 0.975
                self.observe(
                    "panel",
                    **panel(
                        WAIT, APPROVE, "Cancel", text.replace("15 s.", f"{n} s.").replace("תוך 15", f"תוך {n}")
                    ),
                )
            self.at += 0.975
            self.observe("panel", **panel(MIC, run.ACK["expiry"]))
        else:
            for _ in range(10):
                self.at += 0.475
                self.observe("panel", **panel(*self.record.panel))
                if test():
                    return
        if not test():
            raise AssertionError(message)

    def raw_event(self, key, target):
        self.observe("input", raw=dict(n=len(self.record.inputs) + 1, kind=key, target=target))

    def update(self, event, **changes):
        self.observe("fixture", state=change(self.record.state, event, **changes))

    def apply(self):
        field = self.target
        if field in ("save", "new_chat"):
            self.raw_event("left_down", field)
            self.update("focus", focus=HANDLES[field])
            self.raw_event("left_up", field)
            self.update(field, **{field: 1})
        elif self.command == "mixed_tab":
            self.raw_event("tab_down", "first")
            self.update("focus", focus=HANDLES["second"])
            self.raw_event("tab_up", "second")
        else:
            for char in "hello" if field == "first" else "שלום":
                for packet in ("packet_down", "packet_up", "char"):
                    self.raw_event(packet, field)
                self.update(field, **{field: self.record.state[field] + char})

    def play(self, name):
        wav = (matrix.BANK / self.manifest[name].get("file", name + ".wav")).read_bytes()
        self.digest = sha(wav)
        self.clip_voiced = self.voiced
        self.event("voice", name=name, before=[self.mic, 0], sha256=self.digest, voiced=self.voiced)
        self.mic += (len(wav) - 44) * 6
        edge = 1_000_000 + self.trace[-1]["host_ms"] * 1000 + 50000
        self.event(
            "played", name=name, after=[self.mic, 0], sha256=self.digest, edge_us=edge, voiced=self.voiced
        )
        if name in PROPOSALS:
            self.voiced += 20000
            self.command = name
            action, self.target = PROPOSALS[name]
            action += " · python.exe"
            if self.target in ("save", "new_chat"):
                center = 170 if self.target == "save" else 390
                action += f" · Windows · Display 1 · {center}, 640"
            self.code = "7" if self.previous_code != "7" else "5"
            text = statement(action + " · Nova Practice?", self.code)
            self.observe("panel", **panel("Speaking · Stop only", APPROVE, "Cancel", text))
            self.observe("panel", **panel(WAIT, APPROVE, "Cancel", text))
        elif name.endswith("_stop"):
            self.observe("bar_closed", launcher_alive=True, main=True, stopped=True)
            self.capture("microphone-off")
        elif name.endswith("_cancel"):
            self.observe(
                "panel", **panel(MIC, "Cancelled. Say “Nova, help” or “נובה, עזרה”. · Ctrl+Alt+F10 stops.")
            )
        elif "_confirm_" in name:
            if run.ACK["expiry"] in self.record.panel:
                self.observe("panel", **panel(MIC, run.ACK["expired"]))
            elif self.command == "he_type_hello" and self.record.retarget and name.endswith(self.code):
                self.observe("panel", **panel(MIC, run.ACK["retarget"]))
            elif name.endswith(self.code):
                self.apply()
                self.observe("panel", **panel(MIC))
            else:
                self.observe(
                    "panel",
                    **panel(
                        MIC,
                        "Approval cancelled. Repeat the original command. האישור בוטל. חזרו על הפקודה המקורית.",
                    ),
                )
        else:
            if name != "en_no_wake":
                down = name.endswith("_down")
                self.raw_event("wheel_down" if down else "wheel_up", "scroll")
                self.update("scroll", scroll=3 if down else 0)
            self.observe("panel", **panel(MIC))


class Audit(unittest.TestCase):
    def simulate(self, scenario="smoke", mode=None):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / ("run-" + RUN)
        return Simulation(folder, scenario, mode)

    def reject(self, sim):
        with self.assertRaises((ValueError, RuntimeError)):
            audit.verify(sim.folder, PIN)

    def test_real_case_schedule(self):
        for name, count in (
            ("smoke", 2),
            ("scroll", 4),
            ("edit", 6),
            ("buttons", 4),
            ("refusals", 6),
            ("full", 17),
        ):
            with self.subTest(name=name):
                sim = self.simulate(name)
                result = audit.verify(sim.folder, PIN)
                self.assertEqual(result["cases"], count)
                self.assertEqual(result["frames"], sim.images)
                self.assertEqual(result["inputs"], len(sim.record.inputs))
                self.assertIs(json.loads(json.dumps(result))["passed"], True)

    def test_result_and_cli(self):
        sim = self.simulate()
        stdout, stderr = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "argv", ["audit.py", str(sim.folder), "--sha256", PIN.upper()]),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            audit.main()
            self.assertTrue(json.loads(stdout.getvalue())["passed"])
            (sim.folder / "trace.jsonl").write_bytes(b"{}\n")
            with self.assertRaises(SystemExit) as error:
                audit.main()
            self.assertEqual(error.exception.code, 1)
        sim.save()
        with self.assertRaises(RuntimeError):
            audit.verify(sim.folder, "f" * 64)
        original = sim.report
        for mutation in (
            dict(run="0" * 16),
            dict(passed=1),
            dict(passed=False),
            dict(failure="interrupted"),
            dict(completed=sim.cases[:1]),
            dict(completed=sim.cases[::-1]),
            dict(completed=sim.cases + ["extra"]),
            dict(emulated=True),
            dict(guest_uuid="00000000-0000-4000-8000-000000000002"),
            dict(scenario="full"),
        ):
            with self.subTest(mutation=mutation):
                sim.report = original | mutation
                sim.save()
                self.reject(sim)
        (sim.folder / "result.json").write_text('{"passed":false,' + json.dumps(original)[1:])
        self.reject(sim)

    def test_rehashed_omitted_and_extra_phases(self):
        sim = self.simulate()
        original = sim.trace
        for i, row in enumerate(original):
            if row["kind"] == "observation":
                continue
            with self.subTest(omit=i):
                sim.trace = original[:i] + original[i + 1 :]
                sim.save()
                self.reject(sim)
        for row in ({}, original[-1], dict(kind="unknown", host_ms=8000)):
            with self.subTest(extra=row):
                sim.trace = original + [row]
                sim.save()
                self.reject(sim)

    def test_rehashed_bad_audio_state_and_shutdown(self):
        sim = self.simulate()
        original = sim.trace
        for event, fields in (
            ("started", dict(guest_uuid="00000000-0000-0000-0000-000000000000")),
            ("cd", dict(name="extracting")),
            ("voice", dict(sha256="0" * 64)),
            ("voice", dict(name="he_scroll_up")),
            ("voice", dict(before=[True, 0])),
            ("played", dict(after=[1, 0])),
            ("played", dict(name="en_stop")),
            ("played", dict(host_ms=0)),
            ("microphone_off", dict(after=sim.mic + 1)),
            ("microphone_off", dict(after=0, before=0)),
            ("passed", dict(name="other")),
            ("frame", dict(name="../attempt.png")),
            ("system", dict(nova="0" * 64)),
            ("system", dict(build=[10, 0, float("inf")])),
            ("main_visible", dict(hwnd=True)),
            ("boot", dict(extra=True)),
            ("input", dict(raw=dict(n=1, kind="wheel_down", target="second"))),
            ("input", dict(sequence=2)),
            ("input", dict(run="0" * 16)),
            ("bar_closed", dict(stopped=False)),
        ):
            with self.subTest(event=event, fields=fields):
                sim.trace = deepcopy(original)
                row = next(r.get("guest", r) for r in sim.trace if r.get("guest", r)["kind"] == event)
                row.update(fields)
                sim.save()
                self.reject(sim)
        sim.trace = deepcopy(original)
        state = next(
            r["guest"]["state"] for r in sim.trace if r.get("guest", {}).get("state", {}).get("scroll")
        )
        state["scroll"] = 0
        sim.save()
        self.reject(sim)

    def test_unchanged_pixels_cannot_pass_even_when_counters_change(self):
        sim = self.simulate("smoke")
        for row in sim.trace:
            if row["kind"] == "frame":
                row["sha256"] = sha(IMAGE)
                (sim.folder / row["name"]).write_bytes(IMAGE)
        sim.save()
        self.reject(sim)

    def test_frames_need_valid_structure_and_no_symlinks(self):
        sim = self.simulate()
        entry = next(r for r in sim.trace if r.get("name", "").endswith("-desktop.png"))
        path = sim.folder / entry["name"]
        for data in (IMAGE[:-12], IMAGE + b"x", IMAGE[:70] + b"changed" + IMAGE[77:], png(1024, 720)):
            with self.subTest(size=len(data)):
                entry["sha256"] = sha(data)
                path.write_bytes(data)
                sim.save()
                self.reject(sim)
        entry["sha256"] = sha(IMAGE)
        sim.save()
        path.unlink()
        self.reject(sim)
        alternate = sim.folder / "other"
        alternate.write_bytes(IMAGE)
        path.symlink_to(alternate)
        self.reject(sim)
        path.unlink()
        path.write_bytes(IMAGE)
        (sim.folder / "extra.png").write_bytes(IMAGE)
        self.reject(sim)

    def test_typing_before_approval_speech_ends_is_rejected_even_after_rehash(self):
        sim = self.simulate("edit")
        rows = sim.trace
        idx = next(i for i, r in enumerate(rows) if r.get("name") == "en_confirm_5" and r["kind"] == "played")
        played = rows.pop(idx)
        last = next(
            i for i, r in enumerate(rows) if r.get("guest", {}).get("state", {}).get("first") == "hello"
        )
        played["host_ms"] = rows[last]["host_ms"]
        played["edge_us"] = rows[0]["clock_us"] + 1000 * played["host_ms"] - 1000
        rows.insert(last + 1, played)
        sim.save()
        with self.assertRaisesRegex(RuntimeError, "before the final audible sample"):
            audit.verify(sim.folder, PIN)

    def test_prompt_mutations_are_rejected_even_with_matching_trace_hash(self):
        sim = self.simulate("edit")
        original = sim.trace
        for mutation in ("hebrew-code", "offscreen", "stale", "wrong-response", "early-input", "other-editor"):
            with self.subTest(mutation=mutation):
                sim.trace = deepcopy(original)
                rows = sim.trace
                first = next(i for i, r in enumerate(rows) if r.get("name") == "he_confirm_5")
                challenge = next(
                    r["guest"]["panel"][-1] for r in reversed(rows[:first]) if "panel" in r.get("guest", {})
                )
                if mutation == "hebrew-code":
                    challenge[0] = challenge[0].replace("אשר 5", "אשר 3")
                if mutation == "offscreen":
                    challenge[1] = -1
                if mutation == "stale":
                    for r in rows[first:]:
                        r["host_ms"] += 5000
                if mutation == "wrong-response":
                    for r in rows[first : first + 2]:
                        r["name"] = "he_confirm_7"
                if mutation == "early-input":
                    item = rows.pop(first + 2)
                    item["host_ms"] = rows[first]["host_ms"]
                    rows.insert(first, item)
                if mutation == "other-editor":
                    next(r["guest"]["state"] for r in rows[first:] if "state" in r.get("guest", {}))[
                        "first"
                    ] = "extra"
                sim.save()
                self.reject(sim)

    def test_refusals_require_explicit_matching_status(self):
        sim = self.simulate("refusals")
        original = sim.trace
        for prefix in ("Cancelled.", "Approval cancelled.", "Approval expired."):
            with self.subTest(prefix=prefix):
                sim.trace = deepcopy(original)
                text = next(
                    row
                    for r in sim.trace
                    for row in r.get("guest", {}).get("panel", [])
                    if row[0].startswith(prefix)
                )
                text[0] = "Listening again."
                sim.save()
                self.reject(sim)

    def test_interleaved_audio_and_shutdown_timing(self):
        sim = self.simulate()
        rows = sim.trace
        index = next(i for i, r in enumerate(rows) if r["kind"] == "played")
        # Guest can start processing before the bridge reports completion.
        played = rows.pop(index)
        played["host_ms"] = rows[index + 1]["host_ms"]
        rows.insert(index + 2, played)
        sim.save()
        self.assertTrue(audit.verify(sim.folder, PIN)["passed"])
        off = next(r for r in rows if r["kind"] == "microphone_off")
        off["host_ms"] -= 800
        sim.save()
        self.reject(sim)

    def test_regression_rejected_even_with_consistent_summary(self):
        sim = self.simulate(mode="smoke")
        self.assertEqual(audit.verify(sim.folder, PIN)["matrix"]["status"], "pass")
        path = sim.folder / "matrix.jsonl"
        rows = [json.loads(s) for s in path.read_bytes().splitlines()]
        case = next(matrix.trials(matrix.BANK, "smoke"))
        rows[0] = matrix.record(RUN, "smoke", 0, case, [["confirm", "7"]], 0.125)
        rows[-1] = matrix.summary(RUN, "smoke", rows[:-1], 1.25)
        self.assertEqual(rows[-1]["status"], "regression")
        sim.report["matrix"] = rows[-1]
        corrupt = "".join(matrix.encode(r) + "\n" for r in rows).encode()
        path.write_bytes(corrupt)
        end = next(r for r in sim.trace if r["kind"] == "matrix_finished")
        end.update(sha256=sha(corrupt), status="regression")
        sim.save()
        self.reject(sim)

    def test_matrix_rows_and_independent_summary(self):
        sim = self.simulate(mode="clean")
        result = audit.verify(sim.folder, PIN)
        self.assertEqual(result["matrix"]["status"], "known_misses")
        path = sim.folder / "matrix.jsonl"
        raw = path.read_bytes()
        path.write_bytes(raw[:-1])
        self.reject(sim)
        path.write_bytes(raw)
        sim.report["matrix"]["status"] = "pass"
        sim.save()
        self.reject(sim)
        sim.report["matrix"]["status"] = "known_misses"
        rows = [json.loads(s) for s in raw.splitlines()]
        rows[0]["heard"] = [["confirm", "7"]]
        corrupt = "".join(matrix.encode(r) + "\n" for r in rows).encode()
        path.write_bytes(corrupt)
        end = next(r for r in sim.trace if r["kind"] == "matrix_finished")
        end["sha256"] = sha(corrupt)
        sim.save()
        self.reject(sim)


if __name__ == "__main__":
    unittest.main()
