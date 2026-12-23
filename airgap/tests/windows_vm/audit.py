"""Independently replay evidence from one completed Nova Windows VM trial."""

import argparse
import hashlib
import json
import re
import struct
import zlib
from pathlib import Path
from typing import NamedTuple
from uuid import UUID

import matrix
import media
import physical
import pixels
from console import check

from evidence import ACK, IDS, WAITING, Record, challenge, coordinates, effect, verified_expiry


class Case(NamedTuple):
    clip: str
    kind: str
    value: str | None = None
    reply: str | None = None
    language: str = "en"

    @property
    def label(self):
        return f"{self.reply}-{self.clip}" if self.reply else self.clip


# Keep this contract separate from run.py so skipping a case there cannot certify a partial run.
SCROLL = (
    Case("en_scroll_down", "scroll", "down"),
    Case("en_no_wake", "none"),
    Case("he_scroll_up", "scroll", "up"),
)
EDIT = (
    Case("en_type_hello", "first", "hello", "approve"),
    Case("mixed_tab", "tab", reply="approve"),
    Case("he_type_hello", "second", "שלום", "approve", "he"),
)
REFUSALS = (
    Case("en_click_save", "none", reply="wrong"),
    Case("en_click_new_chat", "none", reply="stale"),
    Case("he_click_new_chat", "none", reply="expiry"),
    Case("he_click_save", "none", reply="cancel", language="he"),
)
BUTTONS = (
    Case("en_click_new_chat", "none", reply="cancel"),
    Case("he_click_save", "save", reply="approve", language="he"),
    Case("en_click_new_chat", "new_chat", reply="approve"),
)
SCENARIOS = {
    "smoke": SCROLL[:1],
    "scroll": SCROLL,
    "edit": EDIT,
    "buttons": BUTTONS,
    "refusals": REFUSALS,
    "full": SCROLL + EDIT + REFUSALS + BUTTONS,
}


GUEST_FIELDS = {
    "boot": (),
    "system": ("screen", "build", *media.KEYS),
    "fixture": ("state",),
    "input": ("raw",),
    "launched": ("nova_pid", "window_pid", "fixture_pid"),
    "main_visible": ("hwnd",),
    "setup": ("action",),
    "ready": ("cursor",),
    "panel": ("positioned", "panel", "front"),
    "bar_closed": ("main", "stopped", "launcher_alive"),
    "finished": (),
}


def read(path, limit):
    check(not path.is_symlink() and path.is_file(), f"Missing or unsafe {path.name}.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    check(0 < len(data) <= limit, f"Invalid {path.name} size.")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def is_digest(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)


def unique(items):
    obj = dict(items)
    check(len(items) == len(obj), "Duplicate JSON key.")
    return obj


def parse(line):
    check(len(line) <= 128 * 1024, "Oversized evidence row.")
    row = json.loads(line, object_pairs_hook=unique)
    check(isinstance(row, dict) and row, "Expected JSON object.")
    return row


def lines(path, pin):
    data = read(path, 64 << 20)
    check(data.endswith(b"\n") and digest(data) == pin, f"Truncated or changed {path.name}.")
    return (parse(line) for line in data.splitlines())


def validate_png(data, screen):
    """QEMU screendumps use non-interlaced, 8-bit RGB or RGBA."""
    check(data.startswith(b"\x89PNG\r\n\x1a\n"), "Bad PNG signature.")
    pos = 8
    chunks = []
    while pos + 12 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + 8 + size
        check(end + 4 <= len(data), "Truncated PNG chunk.")
        crc = struct.unpack_from(">I", data, end)[0]
        check(zlib.crc32(data[pos + 4 : end]) == crc, "Bad PNG checksum.")
        payload = data[pos + 8 : end]
        if pos == 8:
            check(kind == b"IHDR" and size == 13, "Missing PNG header.")
            width, height, depth, color, compression, filters, interlace = struct.unpack(">IIBBBBB", payload)
            check(
                width
                and height
                and width * height <= 32_000_000
                and (not screen or [width, height] == screen)
                and depth == 8
                and color in (2, 6)
                and compression == filters == interlace == 0,
                "Unexpected frame format or dimensions.",
            )
            stride = width * (3 if color == 2 else 4) + 1
        elif kind == b"IDAT":
            chunks.append(payload)
        elif kind == b"IEND":
            check(size == 0 and end + 4 == len(data) and chunks, "Invalid end of PNG.")
            decoder = zlib.decompressobj()
            raw = decoder.decompress(b"".join(chunks), height * stride + 1)
            check(
                decoder.eof
                and not decoder.unused_data
                and len(raw) == height * stride
                and max(raw[::stride]) <= 4,
                "Invalid PNG pixels.",
            )
            return
        else:
            check(kind[0] & 32, "Unknown critical PNG chunk.")
        pos = end + 4
    raise ValueError("Missing PNG end marker.")


def counters(values, prior):
    check(
        isinstance(values, list)
        and len(values) == 2
        and all(type(n) is int and n >= prior[i] for i, n in enumerate(values)),
        "Missing or decreasing audio counters.",
    )


class Replay:
    def __init__(self, folder, report):
        self.folder = folder
        self.report = report
        self.events = list(lines(folder / "trace.jsonl", report["trace"]))
        self.stream = iter(self.events)
        self.host = 0
        self.next = next(self.stream, {})
        self.frames = set()
        self.voices = 0
        self.audio = [0, 0]
        self.previous = None
        self.matrix = None
        self.manifest = {}
        for name in ("manifest.json", "he_approval.json"):
            data = matrix.pinned(matrix.BANK / name, matrix.MANIFESTS[name])
            self.manifest.update(json.loads(data))

    def take(self, kind, *fields, **matches):
        row = self.next
        check(
            row.get("kind") == kind
            and set(row) == {"kind", "host_ms", *fields, *matches}
            and all(row[k] == v for k, v in matches.items()),
            f"Missing, unexpected or malformed event. Expected {kind} at or after {self.host} ms.",
        )
        check(type(row["host_ms"]) is int and row["host_ms"] >= self.host, "Host time went backwards.")
        self.host = row["host_ms"]
        self.next = next(self.stream, {})
        return row

    def frame(self, label):
        name = f"{len(self.frames) + 1:05d}-{label}.png"
        pin = self.take("frame", "sha256", name=name)["sha256"]
        data = read(self.folder / name, 64 << 20)
        check(digest(data) == pin, f"Frame digest mismatch in {name}.")
        validate_png(data, self.r.frame)
        self.frames.add(name)

    def movies(self):
        while self.next.get("kind") == "frame" and self.next["name"].endswith("-movie.png"):
            self.frame("movie")

    def matrix_results(self, mode):
        self.movies()
        self.take("matrix_started", name=mode)
        self.movies()
        end = self.take("matrix_finished", "status", "sha256", name=mode)
        rows = list(lines(self.folder / "matrix.jsonl", end["sha256"]))
        self.matrix = matrix.verify(rows, self.report["run"], mode)
        check(
            self.matrix["status"] == end["status"]
            and end["status"] in ("pass", "known_misses")
            and matrix.encode(self.report["matrix"]) == matrix.encode(self.matrix),
            "Matrix regression or incorrect summary.",
        )

    def observations(self):
        """Consume one uninterrupted stream, including frames triggered by specific guest messages."""
        self.movies()
        while self.next.get("kind") == "observation":
            msg = self.take("observation", "guest")["guest"]
            kind = msg["kind"]
            check(
                set(msg) == {"kind", "run", "sequence", "at", *GUEST_FIELDS[kind]},
                "Unexpected guest message fields.",
            )
            if kind == "system":
                check(coordinates(msg["build"], 3), "Malformed Windows build.")
            if kind in ("launched", "main_visible"):
                check(
                    all(type(msg[key]) is int and msg[key] > 0 for key in GUEST_FIELDS[kind]),
                    "Invalid process or window identifier.",
                )
            self.r.observe(msg)
            if kind == "system" and self.r.kit.get("matrix"):
                self.matrix_results(self.r.kit["matrix"])
            if kind == "main_visible":
                self.frame("desktop")
            if kind == "setup" and msg["action"] == "Hands-free":
                self.frame("hands")
            if kind == "bar_closed":
                check(msg["main"] is True and msg["launcher_alive"] is True, "Missing launcher at Stop.")
                self.frame("microphone-off")
            if kind == "panel":
                check(type(msg["positioned"]) is bool, "Invalid voice bar state.")
                self.panel_host = self.host
            if kind == "fixture":
                s = self.r.state
                check(
                    all(
                        type(s[k]) is int and s[k] >= 0
                        for k in ("focus", "foreground", "scroll", "save", "new_chat")
                    )
                    and isinstance(s["first"], str)
                    and isinstance(s["second"], str),
                    "Malformed practice state.",
                )
            yield kind
            self.movies()

    def stable(self):
        panel = self.r.panel
        for kind in self.observations():
            check(kind == "panel" and self.r.panel == panel, "Late action or changed voice response.")

    def begin(self):
        run, pin = self.report["run"], self.report["zip"]
        first = self.take("started", "kit", "guest_uuid", "emulated", scenario=self.report["scenario"])
        kit = first["kit"]
        mode = kit.get("matrix")
        check(
            UUID(first["guest_uuid"]).int
            and first["guest_uuid"] == self.report["guest_uuid"]
            and first["emulated"] is self.report["emulated"]
            and set(kit) - {"matrix"} == {"run", "zip", "iso", "files", "verifiers"}
            and kit["run"] == run
            and kit["zip"] == pin
            and is_digest(kit["iso"])
            and set(kit["files"]) == set(media.KEYS)
            and all(is_digest(p) for p in kit["files"].values())
            and ("matrix" not in kit or mode in matrix.MODES)
            and kit["verifiers"] == media.verifiers(run, pin, mode),
            "Wrong run, release, verifier or VM identity.",
        )
        check(
            ("matrix" in kit) == ("matrix" in self.report) == (self.folder / "matrix.jsonl").exists(),
            "Matrix selection and evidence do not agree.",
        )
        self.r = r = Record(kit)
        self.frame("before")
        for step in ("checking", "extracting", "launching"):
            self.movies()
            self.take("cd", name=step)
        for kind in self.observations():
            check(
                kind not in ("input", "bar_closed", "finished") and not r.proposal(),
                "Unexpected action during setup.",
            )
            if kind == "fixture":
                check(
                    r.state["event"] in ("ready", "foreground", "focus") and not any(r.state[k] for k in IDS),
                    "Practice document changed before speech.",
                )
        check(r.listening() and r.state["focus"] == r.state["handles"]["first"], "Missing ready desktop.")
        r.require_focus()
        self.frame("listening")
        start = r.at
        for kind in self.observations():
            check(kind == "panel" and not r.proposal(), "Unexpected activity before first clip.")
        check(r.listening() and r.at - start >= 1.6, "Missing initial settling interval.")
        self.take("ready")

    def voice(self, clip):
        self.r.require_focus()
        row = self.take("voice", "before", "sha256", name=clip)
        pin = self.manifest[clip]["sha256"]
        check(row["sha256"] == pin, "Wrong voice clip digest.")
        data = matrix.pinned(matrix.BANK / (clip + ".wav"), pin)
        counters(row["before"], self.audio)
        yield from self.observations()
        self.audio = self.take("played", "after", name=clip)["after"]
        counters(self.audio, row["before"])
        check(self.audio[0] - row["before"][0] >= (len(data) - 44) * 6, "Incomplete microphone playback.")
        self.voices += 1
        self.played_at = self.r.at
        yield from self.observations()

    def proposal(self, case):
        r = self.r
        digit = None
        first = None
        for kind in self.voice(case.clip):
            check(kind == "panel", "Input or effect before approval.")
            # During Nova's spoken prompt the microphone can still be paused.
            if digit or WAITING in r.panel:
                if first is None:
                    first = len(r.panels) - 1
                seen = challenge(r.panel, r.state, case.clip)
                check(not digit or seen == digit, "Challenge changed.")
                digit = seen
        check(digit and digit != self.previous, "Missing or repeated challenge code.")
        self.frame("proposal-" + case.clip)
        if case.reply != "expiry":
            for kind in self.observations():
                check(
                    kind == "panel" and challenge(r.panel, r.state, case.clip) == digit,
                    "Proposal changed before reply.",
                )
            check(self.next["host_ms"] - self.panel_host <= 2801, "Stale approval frame.")
        reply = digit
        if case.reply == "stale":
            check(self.previous, "Missing earlier challenge.")
            reply = self.previous
        if case.reply == "wrong":
            reply = next(d for d in "35679" if d != digit)
        self.previous = digit
        if case.reply == "expiry":
            return self.expiring(first)
        return self.voice(case.language + ("_cancel" if case.reply == "cancel" else "_confirm_" + reply))

    def expiring(self, first):
        # The initially verified statement may count down below the five-second
        # reply threshold. Only the two displays of remaining time may change.
        def countdown(panel):
            text = " ".join(panel)
            match = re.search(r"Expires in ([1-9]|1[0-5]) s\.", text)
            check(match and "תוך " + match[1] + " שניות" in text, "Invalid expiry countdown.")
            return text.replace("Expires in " + match[1], "Expires in #").replace(
                "תוך " + match[1], "תוך #"
            ), int(match[1])

        original, remaining = countdown(self.r.panel)
        for kind in self.observations():
            if kind == "panel" and self.r.proposal():
                current, seconds = countdown(self.r.panel)
                check(current == original and seconds <= remaining, "Changed or restarted expiry prompt.")
                remaining = seconds
            else:
                remaining = 0
            yield kind
        verified_expiry(self.r.panels[first:], self.r.panel_times[first:])

    def case(self, case):
        r = self.r
        self.stable()
        check(r.listening(), "Nova was not listening at the start of a case.")
        base, panel = r.state, r.panel
        i, n = len(r.inputs), len(r.fixture)
        events = self.proposal(case) if case.reply else self.voice(case.clip)
        ack = ACK.get(case.reply)
        acknowledged = False
        settled = r.at if case.clip == "en_no_wake" else None
        changed = r.at
        for kind in events:
            check(kind in ("input", "fixture", "panel"), "Unexpected transition during speech.")
            if kind == "panel":
                if not case.reply:
                    check(not r.proposal(), "Unexpected approval prompt.")
                elif case.reply != "expiry" and r.proposal():
                    check(
                        challenge(r.panel, r.state, case.clip) == self.previous,
                        "Changed challenge during reply.",
                    )
                if case.clip == "en_no_wake":
                    check(r.panel == panel, "Voice response without wake word.")
                if ack and ack in r.panel:
                    acknowledged = True
                if not r.listening():
                    settled = None
                elif settled is None and (not ack or acknowledged):
                    settled = r.at
            else:
                check(len(r.inputs) > i and case.kind != "none", "Uncommanded effect or action before input.")
                changed = r.at
        physical.validate(r.inputs[i:], case.kind, case.value, final=True)
        reached = effect(base, r.fixture[n:], case.kind, case.value)
        check(reached or case.kind == "none", "No matching desktop effect.")
        check(not ack or acknowledged, "Missing explicit refusal.")
        seconds = 4 if case.clip == "en_no_wake" else 1.6 if case.reply else 1.5
        check(
            r.listening() and settled is not None and r.at - max(changed, settled, self.played_at) >= seconds,
            "Missing settled listening evidence.",
        )
        self.complete(case.label)

    def complete(self, label):
        self.frame("after-" + label)
        self.stable()
        self.take("passed", name=label)

    def stop(self, clip):
        self.stable()
        r = self.r
        base = r.state
        check(r.listening(), "Stop did not start from listening.")
        for kind in self.voice(clip):
            check(
                kind in ("panel", "fixture", "bar_closed", "finished") and not r.proposal(),
                "Unexpected activity during Stop.",
            )
            if kind == "fixture":
                check(
                    r.state["event"] in ("focus", "foreground") and all(r.state[k] == base[k] for k in IDS),
                    "Practice document changed during Stop.",
                )
        check(r.finished and r.closed, "Missing guest shutdown evidence.")
        finished_at = self.host
        off = self.take("microphone_off", "before", "after")
        check(self.host - finished_at >= 999, "Missing one-second microphone shutdown interval.")
        check(
            type(off["before"]) is type(off["after"]) is int and off["before"] == off["after"] >= self.audio[0],
            "Missing proof of microphone shutdown.",
        )
        self.complete(clip)
        check(
            not self.next and {p.name for p in self.folder.glob("*.png")} == self.frames,
            "Unexpected evidence after Stop or untracked frames.",
        )


def verify(folder: Path, pin: str):
    """Return a JSON-safe summary only after verifying all required evidence."""
    try:
        check(
            folder.is_dir() and not folder.is_symlink() and re.fullmatch("run-[0-9a-f]{16}", folder.name),
            "Expected the original run-<nonce> folder.",
        )
        report = parse(read(folder / "result.json", 128 << 10))
        check(
            is_digest(pin)
            and report["zip"] == pin
            and report["run"] == folder.name[4:]
            and report["passed"] is True
            and type(report["emulated"]) is bool
            and set(report) - {"matrix"}
            == {"run", "trace", "zip", "scenario", "passed", "completed", "emulated", "guest_uuid"},
            "Incomplete run or mismatched release.",
        )
        scenario = report["scenario"]
        cases = SCENARIOS[scenario]
        stop = "he_stop" if scenario in ("refusals", "full") else "en_stop"
        check(report["completed"] == [c.label for c in cases] + [stop], "Missing or extra cases.")
        replay = Replay(folder, report)
        replay.begin()
        for case in cases:
            replay.case(case)
        replay.stop(stop)
        return dict(
            run=report["run"],
            zip=pin,
            trace=report["trace"],
            scenario=scenario,
            emulated=report["emulated"],
            guest_uuid=report["guest_uuid"],
            cases=len(cases) + 1,
            voices=replay.voices,
            frames=len(replay.frames),
            inputs=len(replay.r.inputs),
            pixels=pixels.verify(folder, replay.events),
            matrix=replay.matrix,
            passed=True,
        )
    except (
        OSError,
        KeyError,
        TypeError,
        AttributeError,
        IndexError,
        OverflowError,
        RecursionError,
        struct.error,
        zlib.error,
    ) as exc:
        raise ValueError("Malformed or missing run evidence.") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--sha256", required=True, help="Independent expected Nova release ZIP SHA-256")
    args = parser.parse_args()
    try:
        summary = verify(args.folder, args.sha256.lower())
    except (ValueError, RuntimeError) as exc:
        parser.exit(1, f"Audit failed: {exc}\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
