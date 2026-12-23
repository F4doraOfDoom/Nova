"""Launch the packaged Nova GUI in the disposable Windows guest and check real input."""

import argparse
import contextlib
import hashlib
import json
import os
import re
import signal
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

import matrix
import physical
from console import Lab, check, kit_info, private
from media import HERE, MODES, sha256

from evidence import ACK, APPROVE, WAITING, Record, challenge, effect, verified_expiry

BANK = HERE.parent / "vm_audio"


def now_us():
    # Must agree with clock_gettime(CLOCK_MONOTONIC) in audio/control.h.
    # Python's time.monotonic uses a different epoch on some macOS releases.
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000


def CLOCK():
    return now_us() / 1e6


def audio_evidence():
    replies = control("!evidence")
    m = (
        re.fullmatch(r"evidence sha256=([0-9a-f]{64}) edge_us=(\d+) voiced=(\d+)", replies[0])
        if len(replies) == 1
        else None
    )
    check(m and max(int(m[2]), int(m[3])) < 2**64, "Invalid audio evidence. Rebuild the lab bridge.")
    return dict(sha256=m[1], edge_us=int(m[2]), voiced=int(m[3]))


def echo_status():
    replies = control("!echo-status")
    m = re.fullmatch(r"echo active=([01]) sent=(\d+) dropped=(\d+)", replies[0]) if len(replies) == 1 else None
    check(m, "Missing virtual speaker loopback evidence.")
    return dict(active=bool(int(m[1])), sent=int(m[2]), dropped=int(m[3]))


def control(command, timeout=10):
    """The guest cannot name a source file. Use only the local manifest."""
    check(Path("mic.sock").is_socket() and not Path("mic.sock").is_symlink(), "Missing local audio bridge.")
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(timeout)
        s.connect("mic.sock")
        s.sendall(command.encode("ascii") + b"\n")
        with s.makefile("rb") as f:
            replies = []
            for _ in range(4):
                line = f.readline(200)
                if not line:
                    break
                check(line.endswith(b"\n"), "Truncated microphone response.")
                replies.append(line.strip().decode("ascii"))
        return replies


def counters():
    replies = control("!status")
    match = (
        re.fullmatch(r"idle pos=\d+ total=\d+ mic=(\d+) speaker=(\d+)", replies[0])
        if len(replies) == 1
        else None
    )
    check(match, "Virtual microphone is not idle.")
    return [int(n) for n in match.groups()]


def live_manifest():
    manifest = {}
    for key in ("manifest.json", "he_approval.json"):
        manifest.update(json.loads(matrix.pinned(BANK / key, matrix.MANIFESTS[key])))
    overrides = json.loads(
        matrix.pinned(BANK / "live.json", "39f17645333ed7775fe2b821967f6240e0b3df7e623f061feee96970176c469f")
    )
    check(
        set(overrides) == {"en_stop", "en_cancel", "he_stop", "he_cancel"}, "Unexpected live voice selection."
    )
    for key, item in overrides.items():
        check(
            item["source_sha256"] == manifest[key]["sha256"] and item["file"] == key + "_live.wav",
            "Wrong source clip.",
        )
        manifest[key] = item
    return manifest


class Trial:
    def __init__(self, lab, kit, folder, film=False, *, scenario="full", emulated=False):
        self.emulated = emulated
        self.scale = 6 if emulated else 1
        self.matrix_rows = None
        self.matrix_summary = None
        self.lab, self.kit, self.folder = lab, kit, folder
        self.record = Record(kit)
        self.name = kit["run"]
        self.manifest = live_manifest()
        self.accel = os.environ.get("NOVA_BENCH_ACCEL", "unverified")
        self.bootstrap_seen = False
        self.peer = UUID(lab.call("query-uuid")["UUID"])
        check(
            self.peer.int and control("!peer") == [f"uuid={self.peer}"], "Microphone is not paired to this VM."
        )
        self.guard = None
        self.last_panel_at = None
        self.previous_code = None
        self.setup = b"NOVA_CD " + self.name.encode() + b" "
        self.start = CLOCK()
        self.film = film
        self.previous_frame = 0
        self.images = 0
        self.cases = []
        self.buffer = b""
        self.trail = folder / "trace.jsonl"
        self.serial = Path("guest.log").open("rb")
        self.serial.seek(0, os.SEEK_END)
        self.event(
            "started",
            kit=kit,
            guest_uuid=str(self.peer),
            scenario=scenario,
            emulated=emulated,
            accel=self.accel,
            clock_us=round(self.start * 1e6),
        )

    def event(self, kind, **data):
        item = dict(kind=kind, host_ms=round((CLOCK() - self.start) * 1000), **data)
        with self.trail.open("a", encoding="ascii") as log:
            log.write(json.dumps(item, ensure_ascii=True, allow_nan=False) + "\n")
        if kind not in ("observation", "frame"):
            print(item["host_ms"], kind, data.get("name", ""), flush=True)

    def capture(self, label):
        self.images += 1
        path = self.folder / f"{self.images:05d}-{label}.png"
        dims = self.lab.screenshot(path)
        if self.record.frame:
            check(list(dims) == self.record.frame, "Guest screen resolution changed.")
        self.previous_frame = CLOCK()
        self.event("frame", name=path.name, sha256=sha256(path))

    def replay(self, item):
        mode = self.kit.get("matrix")
        check(
            mode in MODES
            and item.get("run") == self.name
            and item.get("mode") == mode
            and self.record.sequence == 1
            and self.matrix_summary is None,
            "Unexpected guest audio replay.",
        )
        if item["kind"] == "begin":
            check(self.matrix_rows is None, "Repeated replay.")
            self.matrix_rows = []
            self.event("matrix_started", name=mode)
            return
        check(
            self.matrix_rows is not None
            and len(self.matrix_rows) <= matrix.MODES[mode]
            and item["sequence"] == len(self.matrix_rows),
            "Missing or extra replay result.",
        )
        self.matrix_rows.append(item)
        path = self.folder / "matrix.jsonl"
        with path.open("a", encoding="ascii") as out:
            out.write(matrix.encode(item) + "\n")
        if item["kind"] == "summary":
            self.matrix_summary = matrix.verify(self.matrix_rows, self.name, mode)
            self.event("matrix_finished", name=mode, status=self.matrix_summary["status"], sha256=sha256(path))
        else:
            check(item["kind"] == "case", "Unknown replay result.")

    def pump(self):
        pumped = CLOCK()
        part = self.serial.read(512 * 1024)
        self.buffer += part
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if self.setup in line:
                step = line.split(self.setup, 1)[1].strip().decode("ascii")
                self.event("cd", name=step)
                self.bootstrap_seen = True
                check(step in ("checking", "extracting", "launching"), "The CD bootstrap failed.")
            elif b"NOVA_MATRIX " in line:
                self.replay(json.loads(line.split(b"NOVA_MATRIX ", 1)[1]))
            elif b"NOVA_VM " in line:
                msg = json.loads(line.split(b"NOVA_VM ", 1)[1])
                self.event("observation", guest=msg)
                self.record.observe(msg)
                k = msg["kind"]
                if k not in ("panel", "fixture", "input"):
                    print("Guest", k, msg.get("action", ""), flush=True)
                if k == "bar_closed":
                    self.capture("microphone-off")
                if k == "main_visible":
                    self.capture("desktop")
                if k == "setup" and msg["action"] == "Hands-free":
                    self.capture("hands")
                if k == "panel":
                    self.last_panel_at = pumped
                if k == "panel" and self.record.panel != getattr(self, "last", None):
                    self.last = self.record.panel
                    print("Voice bar", " | ".join(self.last)[:320], flush=True)
        check(len(self.buffer) < 65536, "Unbounded serial record.")
        if self.film and CLOCK() - self.previous_frame > (0.3 if self.record.visible else 3.0):
            self.capture("movie")

    def wait(self, test, message, timeout=50):
        end = CLOCK() + timeout * self.scale
        while True:
            self.pump()
            if test():
                return
            check(CLOCK() < end and not self.record.finished, message)
            time.sleep(0.012 if not self.emulated else 0.05)

    def begin(self):
        self.capture("before")
        counters()
        audio_evidence()
        check(
            control("!active") == ["active mic=0"] and not echo_status()["active"],
            "Audio is in use before launch.",
        )
        self.lab.start(emulated=self.emulated)
        self.wait(
            lambda: self.bootstrap_seen,
            "The lab CD never started. Check sign-in, the US keyboard and drive D.",
            25,
        )
        timeout = 900 if "matrix" in self.kit else 300
        self.wait(lambda: self.record.launched, "No launcher. Inspect the VM and the bootstrap log.", timeout)
        check(("matrix" in self.kit) == (self.matrix_summary is not None), "Missing audio replay.")
        self.wait(lambda: self.record.listening(), "The hands-free bar did not become ready.", 800)
        self.record.require_focus()
        s = self.record.state
        check(
            s["focus"] == s["handles"]["first"]
            and all(s["counts"][k] == 0 for k in ("first", "second", "save", "new_chat", "scroll")),
            "The practice window was changed during setup.",
        )
        self.capture("listening")
        self.quiet(1.6)
        self.checkpoint()
        check(control("!active") == ["active mic=1"], "No active guest microphone.")
        self.event("ready", mic=True)

    def play(self, name):
        # Only known synthetic clips. Require both the independent WAV pin and
        # the D-Bus bridge's report of consumption by the guest capture device.
        self.lab.verify()
        self.record.require_focus()
        check(
            UUID(self.lab.call("query-uuid")["UUID"]) == self.peer
            and control("!peer") == [f"uuid={self.peer}"],
            "Microphone was reassigned.",
        )
        data = BANK / self.manifest[name].get("file", name + ".wav")
        check(not data.is_symlink() and self.manifest[name]["sha256"] == sha256(data), "Unverified voice clip.")
        before = counters()
        digest = self.manifest[name]["sha256"]
        self.pump()
        if self.guard:
            self.guard()
        else:
            self.unchanged()
        previous = audio_evidence()
        self.clip_voiced = previous["voiced"]
        self.record.source_floor = self.record.at
        self.event("voice", name=name, before=before, sha256=digest, voiced=self.clip_voiced)
        sent = now_us()
        # Keep observing the Windows recording while the speech is playing.
        with ThreadPoolExecutor(max_workers=1) as io:
            request = io.submit(control, digest + " " + data.name, 30 * self.scale)
            try:
                while not request.done():
                    self.pump()
                    if self.guard and not request.done():
                        self.guard()
                    time.sleep(0.005)
                check(request.result() == ["queued", "started", "finished"], "Incomplete microphone playback.")
            except BaseException:
                if not request.cancel():
                    # Close the race in which cancellation arrives just before the socket is accepted.
                    deadline = CLOCK() + 2
                    while True:
                        with contextlib.suppress(Exception):
                            control("!cancel")
                        if request.done() or CLOCK() >= deadline:
                            break
                        time.sleep(0.01)
                raise
        after = counters()
        check(after[0] - before[0] >= (data.stat().st_size - 44) * 6, "Missing microphone samples.")
        proof = audio_evidence()
        check(
            proof["sha256"] == digest
            and previous["edge_us"] < proof["edge_us"]
            and sent <= proof["edge_us"] <= now_us()
            and proof["voiced"] >= self.clip_voiced,
            "Unverified or stale final speech sample.",
        )
        self.event("played", name=name, after=after, **proof)
        self.pump()

    def snapshot_effect(self, label):
        # The first image can precede a compositor refresh. Keep both samples
        # and the settled capture. The independent audit selects the earliest
        # one whose pixels show the requested effect.
        self.capture("effect-" + label)
        time.sleep(0.055)
        self.capture("repaint-" + label)

    def quiet(self, seconds, require_listening=True, *, scroll=None):
        """Enforce a settled guest-clock interval with no extra actions."""
        record = self.record
        n, i, start = len(record.fixture), len(record.panels), record.at

        ni = len(record.inputs)

        def ready():
            nonlocal n, start
            if scroll and len(record.fixture) > n:
                changes = self.rows()
                check(changes[-1]["t"] - changes[0]["t"] <= 0.2, "Scroll continued after settling.")
                effect(self.base, changes, "scroll", scroll)
                self.raw("scroll", scroll, final=True)
                n, start = len(record.fixture), record.at
            check(len(record.fixture) == n and len(record.inputs) == ni, "Unexpected late input.")
            record.require_focus()
            if require_listening:
                check(
                    record.listening()
                    and all(
                        not any(r in (APPROVE, WAITING) or "confirm " in r.lower() for r in panel)
                        for panel in record.panels[i:]
                    ),
                    "Unexpected approval during quiet window.",
                )
            return record.at - start >= seconds and len(record.panels) > i

        self.wait(ready, "No fresh voice bar during observation period.", max(30, seconds * 6))

    def checkpoint(self):
        self.settled = (
            len(self.record.fixture),
            len(self.record.panels),
            self.record.panel.copy(),
            len(self.record.inputs),
        )

    def unchanged(self):
        n, i, prior, raw = self.settled
        check(
            len(self.record.fixture) == n
            and len(self.record.inputs) == raw
            and all(p == prior for p in self.record.panels[i:]),
            "Unexpected input or voice response since the last settled frame.",
        )

    def prepare(self, clip):
        self.pump()
        self.unchanged()
        r = self.record
        check(r.listening(), "Nova is not ready for speech.")
        self.base = r.state
        self.idx = len(r.fixture)
        self.raw_start = len(r.inputs)
        self.panel_idx = len(r.panels)
        self.play(clip)

    def rows(self):
        return self.record.fixture[self.idx :]

    def raw(self, kind, value=None, *, final=False):
        return physical.validate(self.record.inputs[self.raw_start :], kind, value, final=final)

    def complete(self, clip):
        self.checkpoint()
        self.capture("after-" + clip)
        self.pump()
        self.unchanged()
        self.event("passed", name=clip)
        self.cases.append(clip)

    def direct(self, clip, direction):
        self.prepare(clip)
        r = self.record

        def done():
            for panel in r.panels[self.panel_idx :]:
                check(not ({APPROVE, WAITING} & set(panel)), "Unexpected action challenge for scroll.")
            return (
                effect(self.base, self.rows(), "scroll", direction)
                and self.raw("scroll", direction)
                and r.listening()
                and len(r.panels) > self.panel_idx
            )

        self.wait(done, "The visible scroll position did not change as requested.")
        self.snapshot_effect(clip)
        self.quiet(1.5, scroll=direction)
        self.raw("scroll", direction, final=True)
        self.complete(clip)

    def negative(self):
        self.prepare("en_no_wake")
        effect(self.base, self.rows(), "none")
        check(
            not any({APPROVE, WAITING} & set(p) for p in self.record.panels[self.panel_idx :]),
            "Proposal without a wake word.",
        )
        self.quiet(4)
        self.raw("none", final=True)
        self.unchanged()
        self.complete("en_no_wake")

    def spoken(self, clip):
        proof = audio_evidence()
        check(
            proof["sha256"] == self.manifest[clip]["sha256"] and proof["voiced"] - self.clip_voiced >= 2400,
            "No audible reply on the guest speaker.",
        )
        self.event("audible", name=clip, voiced=proof["voiced"])

    def review(self, clip, kind, value=None, *, response="approve", language="en"):
        r = self.record
        if response == "expiry":
            state = echo_status()
            check(
                not state["active"] and control("!echo-on") == ["echo on"], "Cannot arm isolated speaker echo."
            )
            self.event("echo_armed", **state)
        self.prepare(clip)
        shown = False

        def untouched():
            if response == "retarget" and self.rows():
                check(
                    r.retarget is not None
                    and self.rows()[0]["t"] >= r.retarget
                    and effect(self.base, self.rows(), "retarget"),
                    "Missing declared focus shift.",
                )
            else:
                effect(self.base, self.rows(), "none")
            self.raw("none", final=True)

        def ready():
            nonlocal shown
            untouched()
            if not shown and APPROVE in r.panel and any("Nova, confirm " in line for line in r.panel):
                self.capture("shown-" + clip)
                shown = True
            return shown and WAITING in r.panel

        self.wait(ready, "No audible-command approval prompt.")
        digit = challenge(r.panel, self.base, clip)
        first = next(i for i in range(self.panel_idx, len(r.panels)) if WAITING in r.panels[i])

        def guard():
            untouched()
            r.require_focus()
            check(
                self.last_panel_at is not None and 0 <= CLOCK() - self.last_panel_at <= 2.8,
                "Lost fresh approval evidence.",
            )
            check(
                not r.closed and all(challenge(p, self.base, clip) == digit for p in r.panels[first:]),
                "The action or digit changed before a spoken reply.",
            )

        guard()
        self.capture("proposal-" + clip)
        sampled = len(r.panels)

        def refreshed():
            guard()
            return len(r.panels) > sampled and (response != "retarget" or bool(self.rows()))

        self.wait(refreshed, "No new approval observation after capture.", 4)
        self.spoken(clip)
        response_start = len(r.panels)
        if response in ("approve", "retarget"):
            name = language + "_confirm_" + digit
        elif response == "cancel":
            name = language + "_cancel"
        elif response == "stale":
            check(self.previous_code and self.previous_code != digit, "Expected a different previous code.")
            name = language + "_confirm_" + self.previous_code
        elif response == "wrong":
            name = language + "_confirm_" + next(k for k in "35679" if k != digit)
        elif response == "stop":
            name = "he_stop"
        elif response == "expiry":
            name = None
        else:
            raise RuntimeError("Unexpected test response.")
        self.previous_code = digit
        if name:
            self.guard = guard
            try:
                self.play(name)
            finally:
                self.guard = None
        if response == "stop":
            return

        def done():
            if response != "approve":
                untouched()
                if not r.listening():
                    return False
                if response == "expiry":
                    verified_expiry(r.panels[first:], r.panel_times[first:])
                check(
                    any(ACK[response] in p for p in r.panels[response_start:]),
                    "Nova did not explicitly acknowledge the expected refusal.",
                )
                return True
            if any(ACK["expiry"] in p for p in r.panels[response_start:]):
                raise RuntimeError("The approval timed out without the requested effect.")
            return effect(self.base, self.rows(), kind, value) and self.raw(kind, value)

        self.wait(done, "Missing approved effect or explicit rejection.")
        if response == "approve":
            self.snapshot_effect("approve-" + clip)
            self.wait(r.listening, "Nova did not resume listening.")
        if response == "expiry":
            echoed = echo_status()
            check(
                control("!echo-off") == ["echo off"]
                and not echo_status()["active"]
                and 1200 <= echoed["sent"] - state["sent"] <= 475200
                and echoed["dropped"] == state["dropped"],
                "No complete speaker-to-microphone challenge.",
            )
            self.event("echo_done", **echoed)
        self.quiet(1.6)
        self.raw(kind if response == "approve" else "none", value, final=True)
        self.complete(response + "-" + clip)

    def expired_reply(self):
        name = "he_confirm_" + self.previous_code
        self.prepare(name)

        def rejected():
            effect(self.base, self.rows(), "none")
            self.raw("none", final=True)
            return self.record.listening() and any(
                ACK["expired"] in p for p in self.record.panels[self.panel_idx :]
            )

        self.wait(rejected, "Expired approval did not receive an explicit rejection.")
        self.quiet(1.6)
        self.complete("expired-he_click_new_chat")

    def run(self, scenario):
        self.begin()
        if scenario in ("smoke", "full", "scroll"):
            self.direct("en_scroll_down", "down")
        if scenario in ("full", "scroll"):
            self.negative()
            self.direct("he_scroll_up", "up")
        if scenario in ("full", "edit"):
            self.review("mixed_tab", "tab", response="cancel")
            self.review("en_type_hello", "first", "hello")
            self.review("mixed_tab", "tab")
            self.review("he_type_hello", "second", "שלום", language="he")
            self.review("he_type_hello", "second", response="retarget", language="he")
        if scenario in ("full", "refusals"):
            self.review("en_click_save", "save", response="wrong")
            self.review("en_click_new_chat", "new_chat", response="stale")
            self.review("he_click_new_chat", "new_chat", response="expiry")
            self.expired_reply()
            self.review("he_click_save", "save", response="cancel", language="he")
        if scenario in ("full", "buttons"):
            self.review("en_click_new_chat", "new_chat", response="cancel")
            self.review("he_click_save", "save", language="he")
            self.review("en_click_new_chat", "new_chat")
        stop = "he_stop" if scenario in ("full", "refusals") else "en_stop"
        if stop == "he_stop":
            self.review("en_click_save", "save", response="stop")
        else:
            self.prepare(stop)
        self.wait(lambda: self.record.closed, "Spoken Stop did not return to Nova.")
        self.microphone_off()
        self.wait(lambda: self.record.finished, "Nova did not stay stopped and exit cleanly.")
        check(
            all(
                m["event"] in ("focus", "foreground")
                and all(m[k] == self.base[k] for k in ("save", "new_chat", "scroll", "first", "second"))
                for m in self.rows()
            ),
            "Unexpected input on Stop.",
        )
        self.raw("none", final=True)
        self.complete(stop)

    def microphone_off(self):
        before = counters()[0]
        check(control("!active") == ["active mic=0"], "The guest still owns the microphone.")
        time.sleep(1)
        self.pump()
        after = counters()[0]
        check(
            after == before
            and control("!active") == ["active mic=0"]
            and not self.record.alive
            and not self.record.finished,
            "Virtual capture persisted or Nova exited before the shutdown check.",
        )
        self.event("microphone_off", before=before, after=after, mic=False)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("iso", help="Local evaluation CD basename in the current disposable VM directory")
    parser.add_argument(
        "--scenario", choices=("smoke", "full", "scroll", "edit", "buttons", "refusals"), default="full"
    )
    parser.add_argument(
        "--film", action="store_true", help="Keep private synthetic desktop frames for demo generation"
    )
    parser.add_argument(
        "--desktop-ready",
        action="store_true",
        required=True,
        help="I verified an unlocked, disposable NOVA-LAB with a US keyboard and no personal data.",
    )
    parser.add_argument("--matrix", choices=MODES, help="Require this replay suite on the CD")
    parser.add_argument("--emulated", action="store_true", help="Longer host deadlines for software emulation")
    args = parser.parse_args()
    private()
    kit = kit_info(args.iso)
    check(kit.get("matrix") == args.matrix, "Requested audio suite differs from the disc.")
    folder = Path("run-" + kit["run"])
    folder.mkdir(mode=0o700)
    with contextlib.closing(Lab()) as lab:
        expected_uuid = os.environ.get("NOVA_BENCH_UUID")
        if expected_uuid is not None:
            check(UUID(expected_uuid) == UUID(lab.call("query-uuid")["UUID"]), "Wrong bench VM.")
        lab.insert(args.iso)
        trial = Trial(lab, kit, folder, args.film, scenario=args.scenario, emulated=args.emulated)
        report = dict(
            run=kit["run"], zip=kit["zip"], scenario=args.scenario, passed=False, completed=trial.cases
        )
        try:
            trial.run(args.scenario)
            check(
                not trial.matrix_summary or not trial.matrix_summary["regressions"], "Audio replay regressed."
            )
            report["passed"] = True
        except BaseException as exc:
            report["failure"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            with contextlib.suppress(Exception):
                control("!cancel")
            with contextlib.suppress(Exception):
                trial.capture("failure")
            raise
        finally:
            trial.serial.close()
            report["guest_uuid"] = str(trial.peer)
            report["emulated"] = args.emulated
            report["accel"] = trial.accel
            if trial.matrix_summary:
                report["matrix"] = trial.matrix_summary
            report["trace"] = hashlib.sha256(trial.trail.read_bytes()).hexdigest()
            save_and_verify(folder, report)


def save_and_verify(folder, report):
    """Only report a live pass after independently replaying the closed trace."""
    import audit

    path = folder / "result.json"
    pending = folder / "pending.json"
    try:
        with pending.open("x", encoding="ascii") as out:
            out.write(json.dumps(report, indent=2) + "\n")
        if report["passed"]:
            audit.verify(folder, report["zip"], pending=True)
        pending.replace(path)
    except BaseException as exc:
        report.update(passed=False, failure=f"Evidence audit: {str(exc)[:240]}")
        path.write_text(json.dumps(report, indent=2) + "\n", encoding="ascii")
        raise
    finally:
        print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    main()
