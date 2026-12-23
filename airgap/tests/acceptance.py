"""Offline routing audit. To refresh after a documented, clean replay, run
tests/acceptance.py --candidate-baseline using the same isolated interpreter.
Review each newly passing case and mode against its source and expected route.
Serialize NOVA_BASELINE_CANDIDATE as sorted, indent=2 JSON with a final LF.
Update BASELINE_SHA, BASELINE_VERSION and the complementary ALLOWED_MISSES.
Retain both replay logs. Never refresh to mask losses or change labels.
"""

import hashlib
import json
import sys
import threading
import unicodedata
import unittest
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

import start

start.prepare()

from offline import UserError
from offline import acceptance as bench

SOURCE = Path(__file__).resolve().parents[1] / "benchmarks"
FOLDER = SOURCE if (SOURCE / "workday.jsonl").is_file() else bench.RUNTIME / "benchmark_cases"
# Independent locks prevent quietly adjusting labels and the production digest together.
LOCKS = {
    "home": ("aa861395ce9b6ee62ac69a40abfc65ee0432e5dbc4a25d7cc6fb45cdf24526da", 170),
    "everyday": ("0c6b6583e7681d5fd02e7c57c8ec2f3f5307a19f37cfc325369448bdabdc02f9", 242),
    "opus": ("efc996457d1a62272812b833c8edbc8f411bab90860788d6c50c4bde5cddd624", 72),
    "workday": ("c67171c19edf312238567f9da0fcc55e1fdc5c7628d5f84d3d2223e9896d3e06", 450),
}
SLEEP = ("asleep", "asleep_computer")
MODES = ("push", "hands", "computer", "hands_mixed", "computer_mixed", *SLEEP)
NO = ("reject", "")
METRICS = {}


def normalized(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


BASELINE = Path(__file__).with_name("acceptance_baseline.json")
BASELINE_SHA = "ba308492d7b47ddc623a3229ecf9202d71310e6cda81dd1d5e75fbf98ccff69f"
ACTIVE = MODES[: -len(SLEEP)]


def manifest(version, passed):
    """Each corpus hash commits to every ID, prompt byte, context, tier and expected route."""
    grouped = defaultdict(list)
    for case, mode in sorted(passed):
        grouped[case].append(mode)
    return dict(
        version=version,
        corpora={k: lock[0] for k, lock in LOCKS.items()},
        active_modes=list(ACTIVE),
        passing={key: "*" if set(modes) == set(ACTIVE) else modes for key, modes in grouped.items()},
    )


def baseline(rows):
    data = BASELINE.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != BASELINE_SHA:
        raise AssertionError("Missing or altered acceptance baseline")
    doc = json.loads(data)
    # Verify the scored identities from disk independently of the runtime loader.
    # Even keeping the ID while changing its text, context or expected label fails.
    source = []
    for name, (digest, count) in LOCKS.items():
        raw = (FOLDER / (name + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != digest or len(raw.splitlines()) != count:
            raise AssertionError("Altered corpus " + name)
        source.extend(dict(json.loads(line), set=name) for line in raw.splitlines())
    if rows != source:
        raise AssertionError("Scored rows differ from reviewed corpus")
    ids = {r["id"] for r in rows if r["tier"] == "challenge"}
    possible = {(case, mode) for case in ids for mode in ACTIVE}
    pinned = {
        (case, mode) for case, modes in doc["passing"].items() for mode in (ACTIVE if modes == "*" else modes)
    }
    if not pinned or not pinned <= possible or doc != manifest(bench.BASELINE_VERSION, pinned):
        raise AssertionError("Invalid baseline identity, case, version or mode")
    budget = {(case, mode) for case, modes in bench.ALLOWED_MISSES.items() for mode in modes}
    if possible - pinned != budget:
        raise AssertionError("Runtime miss budget and pinned challenge cases disagree")
    return pinned


def passed_routes(results):
    return {
        (r["case"], r["mode"])
        for r in results
        if r["tier"] == "challenge" and r["mode"] in ACTIVE and r["expected"] == r["actual"]
    }


def emit_candidate():
    """Print a proposal only. Never bless the current parser automatically."""
    rows = list(bench.cases(FOLDER))
    current = passed_routes(bench.score(rows))
    if baseline(rows) - current:
        raise AssertionError("Candidate loses existing coverage")
    candidate = manifest(bench.BASELINE_VERSION + 1, current)
    print("NOVA_BASELINE_CANDIDATE " + json.dumps(candidate, sort_keys=True))


class Audit(unittest.TestCase):
    def test_inputs(self):
        self.assertEqual(bench.SETS, LOCKS)
        rows = []
        groups = defaultdict(list)
        for name, lock in bench.SETS.items():
            data = (FOLDER / (name + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual((hashlib.sha256(data).hexdigest(), len(data.splitlines())), lock)
            seen = set()
            for line in data.splitlines():
                row = json.loads(line)
                self.assertNotIn("set", row)
                for field in ("id", "domain", "text", "language", "kind", "context"):
                    self.assertTrue(row[field].isprintable() and row[field].strip(), row)
                self.assertIn(row["tier"], ("required", "challenge"))
                self.assertIsInstance(row["value"], str)
                if row["kind"] == "reject":
                    self.assertEqual(row["value"], "")
                key = normalized(row["text"])
                self.assertNotIn((key, row["context"]), seen, row)
                seen.add((key, row["context"]))
                groups[key].append(row["id"])
                rows.append(dict(row, set=name))
        self.assertEqual(len({r["id"] for r in rows}), len(rows))
        self.assertEqual(list(bench.cases(FOLDER)), rows)
        METRICS["overlaps"] = [ids for ids in groups.values() if len(ids) > 1]

    def test_integrity(self):
        # Exercise in memory so even the bundled read-only installation works.
        for name, lock in bench.SETS.items():
            raw = (FOLDER / (name + ".jsonl")).read_bytes().replace(b"\r\n", b"\n")
            with patch.object(bench, "SETS", {name: lock}):
                with patch.object(Path, "read_bytes", return_value=raw.replace(b"\n", b"\r\n")):
                    self.assertEqual(len(list(bench.cases(FOLDER))), lock[1])
                for bad in (raw[1:], raw + raw, raw.replace(b'"id"', b'"ix"', 1)):
                    with patch.object(Path, "read_bytes", return_value=bad):
                        with self.assertRaises(UserError, msg=name):
                            list(bench.cases(FOLDER))
            with patch.object(bench, "SETS", {name: (lock[0], lock[1] + 1)}):
                with self.assertRaises(UserError):
                    list(bench.cases(FOLDER))

    def test_verdict(self):
        for expected, actual, result in (
            (NO, NO, "correct"),
            (("stop", ""), NO, "miss"),
            (("stop", ""), ("reject", "payload"), "wrong_command"),
            (NO, ("confirm", "7"), "unexpected_command"),
            (("key", "copy"), ("type", "copy"), "unwanted_draft"),
            (NO, ("draft", "hello"), "unwanted_draft"),
            (("draft", "a"), ("draft", "A"), "text_changed"),
            (("type", "a"), ("draft", "a"), "text_changed"),
            (("confirm", "7"), ("confirm", "6"), "wrong_command"),
            (("type", "stop"), ("stop", ""), "wrong_command"),
            (("link", "https://example.test/A"), ("link", "https://example.test/a"), "wrong_command"),
        ):
            self.assertEqual(bench.verdict(expected, actual), result, (expected, actual))

    def test_modes(self):
        self.assertEqual(bench.MODES, MODES)
        with self.assertRaises(ValueError):
            bench.decide("stop", "chrome.exe", "unknown")
        for text, mode, utterance, hands, word in (
            ("new tab", "push", "new tab", False, "nova"),
            ("פתח tab חדש", "hands_mixed", "Nova פתח tab חדש", True, "nova"),
            ("new tab", "computer_mixed", "מחשב new tab", True, "computer"),
            ("new tab", "asleep_computer", "new tab", True, "computer"),
            ("new tab", "asleep", "new tab", True, "nova"),
            ("new tab", "hands", "Nova, new tab", True, "nova"),
            ("new tab", "computer", "Hey Computer, new tab", True, "computer"),
            ("פתח tab חדש", "hands", "נובה, פתח tab חדש", True, "nova"),
            ("פתח tab חדש", "computer", "היי מחשב, פתח tab חדש", True, "computer"),
        ):
            with patch.object(bench, "parse", wraps=bench.parse) as parser:
                bench.decide(text, "chrome.exe", mode)
                parser.assert_called_once_with(utterance, hands, word)
        for text in ("Novation new tab", "computer new tab", "Hey NovaX confirm seven", "say Nova new tab"):
            self.assertEqual(bench.decide(text, "chrome.exe", "asleep"), NO, text)

    def test_routing(self):
        for text, image, expected in (
            ("תפתח טאב חדש", "chrome.exe", ("key", "new tab")),
            ("תפתח טאב חדש", "excel.exe", NO),
            ("new tab", "fakechrome.exe", NO),
            ("next worksheet", "excel.exe", ("key", "next sheet")),
            ("next worksheet", "winword.exe", NO),
            ("new mail", "outlook.exe", ("key", "new email")),
            ("new mail", "olk.exe", NO),
            ("command palette", "code.exe", ("key", "palette")),
            ("command palette", "windowsterminal.exe", NO),
            ("confirm seven", "code.exe", ("confirm", "7")),
            ("confirm seven seven", "code.exe", NO),
            ("אל תפתח טאב חדש", "chrome.exe", NO),
            ("new tab then close tab", "chrome.exe", NO),
            ('type "confirm seven"', "winword.exe", ("type", "confirm seven")),
            ("אני בדרך הביתה", "winword.exe", ("draft", "אני בדרך הביתה")),
            ("open https://demo.example.test/Case", "code.exe", ("link", "https://demo.example.test/Case")),
            ("open https://demo.example.test/a%0d", "chrome.exe", NO),
            ("open https://a@demo.example.test", "chrome.exe", NO),
            ("stop", "chrome.exe", ("stop", "")),
            ("cancel", "chrome.exe", ("cancel", "")),
        ):
            for mode in MODES:
                want = NO if mode in SLEEP and text not in ("stop", "cancel") else expected
                self.assertEqual(bench.decide(text, image, mode), want, (text, image, mode))

    def test_gate_and_cancellation(self):
        rows = list(bench.cases(FOLDER))
        stopped = threading.Event()
        stopped.set()
        with self.assertRaises(UserError):
            bench.run(stopped, FOLDER)
        # Force all three groups to fail, including non-required asleep checks.
        fixtures = [
            next(r for r in rows if r["tier"] == t and r["kind"] == "reject") for t in ("required", "challenge")
        ]
        with (
            patch.object(bench, "cases", return_value=fixtures),
            patch.object(bench, "decide", return_value=("key", "copy")),
        ):
            report = bench.run(threading.Event(), FOLDER)
        self.assertEqual(report.required, Counter(unexpected_command=5))
        self.assertEqual(report.challenge, Counter(unexpected_command=5))
        self.assertEqual(report.asleep, Counter(unexpected_command=4))
        self.assertEqual(report.rejects, Counter(unexpected_command=10))
        self.assertEqual(report.failures, 14)

    def test_only_baselined_misses_are_advisory(self):
        fixture = dict(next(bench.cases(FOLDER)), id="demo", tier="challenge", kind="draft", value="hello")
        budget = patch.dict(bench.ALLOWED_MISSES, {"demo": ACTIVE})
        budget.start()
        self.addCleanup(budget.stop)
        for wrong, label in ((("key", "copy"), "wrong_command"), (("draft", "Hello"), "text_changed")):
            with (
                patch.object(bench, "cases", return_value=[fixture]),
                patch.object(bench, "decide", side_effect=[NO, wrong, *(("draft", "hello"),) * 3, NO, NO]),
            ):
                report = bench.run(threading.Event(), FOLDER)
            self.assertEqual(report.challenge, {"miss": 1, label: 1, "correct": 3})
            self.assertEqual(report.failures, 1)
            self.assertEqual(report.commands, report.challenge)
            self.assertEqual(report.asleep, Counter(correct=2))
            self.assertIn("challenge 3/5", report.describe())
        for tier, failures in (("required", 7), ("challenge", 2)):
            with (
                patch.object(bench, "cases", return_value=[dict(fixture, tier=tier, kind="stop", value="")]),
                patch.object(bench, "decide", return_value=NO),
            ):
                report = bench.run(threading.Event(), FOLDER)
            self.assertEqual(report.failures, failures)
            self.assertEqual(report.asleep, Counter(miss=2))

    def test_baseline(self):
        rows = list(bench.cases(FOLDER))
        pinned = baseline(rows)
        self.assertIn(("opus-0017", "hands_mixed"), pinned)
        with patch.object(
            Path, "read_bytes", return_value=BASELINE.read_bytes().replace(b'"opus-0017": "*",', b"")
        ):
            with self.assertRaises(AssertionError):
                baseline(rows)
        with patch.dict(bench.ALLOWED_MISSES, {"opus-0017": ACTIVE}):
            with self.assertRaises(AssertionError):
                baseline(rows)
        with self.assertRaises(AssertionError):
            baseline([r for r in rows if r["id"] != "opus-0017"])
        for edit in (
            dict(text="silently changed"),
            dict(context="other.exe"),
            dict(tier="required"),
            dict(kind="reject", value=""),
        ):
            with self.assertRaises(AssertionError):
                baseline([dict(r, **edit) if r["id"] == "opus-0017" else r for r in rows])
        with self.assertRaises(AssertionError):
            baseline([r for r in rows if r["id"] != "work-0380"])

    def test_missing_or_forged_score(self):
        fixture = next(bench.cases(FOLDER))
        scores = list(bench.score([fixture]))
        for invalid in (
            scores[1:],
            scores[:-1],
            scores + [scores[-1]],
            [dict(scores[0], tier="challenge"), *scores[1:]],
        ):
            with (
                patch.object(bench, "cases", return_value=[fixture]),
                patch.object(bench, "score", return_value=invalid),
            ):
                with self.assertRaises((UserError, ValueError)):
                    bench.run(threading.Event(), FOLDER)

    def test_distinct(self):
        original = next(r for r in bench.cases(FOLDER) if r["tier"] == "required" and r["kind"] == "key")
        second = dict(original, id="other", context="other.exe", kind="reject", value="")
        third = dict(original, id="third", text=original["text"] + "!")
        with (
            patch.object(bench, "cases", return_value=[original, second, third]),
            patch.object(bench, "decide", return_value=NO),
        ):
            report = bench.run(threading.Event(), FOLDER)
        self.assertEqual(
            (report.rows, report.prompts, report.normalized_prompts, report.contextual_prompts), (3, 2, 1, 3)
        )
        self.assertEqual(
            (report.failed_rows, report.failed_prompts, report.failed_normalized_prompts), (2, 2, 1)
        )
        self.assertEqual(report.failures, 10)

    def test_v2_gain_cannot_revert_to_a_miss(self):
        rows = list(bench.cases(FOLDER))
        gained = next(r for r in rows if r["id"] == "opus-0001")
        self.assertTrue({(gained["id"], mode) for mode in ACTIVE} <= baseline(rows))
        with (
            patch.object(bench, "cases", return_value=[gained]),
            patch.object(bench, "decide", return_value=NO),
        ):
            report = bench.run(threading.Event(), FOLDER)
        self.assertEqual(report.regressions, [(gained["id"], mode) for mode in ACTIVE])
        self.assertEqual(report.failures, len(ACTIVE))

    def test_no_implicit_saved_site_or_confirmation(self):
        current = (
            "open this page in Chrome",
            "open this webpage on Chrome",
            "open the current web page in Google Chrome",
            "open the active tab on Google Chrome",
            "פתח את הדף הזה בכרום",
            "תפתחי לי בכרום את הדף הנוכחי",
            "פתח את האתר הזה בגוגל כרום",
            "תפתחו את העמוד הנוכחי ב-Chrome",
            "לפתוח לי את הטאב הזה בכרום",
        )
        saved = ("open my website", "פתח את האתר השמור")
        for mode in MODES:
            for text in ("Go five", "go 5", "open this page", "פתח את האתר הזה"):
                self.assertEqual(bench.decide(text, "chrome.exe", mode), NO, (text, mode))
            for image in ("msedge.exe", "chrome.exe", "firefox.exe"):
                for text in (*current, *saved):
                    target = "current_page" if text in current else "site"
                    expected = NO if mode in SLEEP else (target, "")
                    self.assertEqual(bench.decide(text, image, mode), expected, (text, image, mode))

    def test_full_replay(self):
        rows = list(bench.cases(FOLDER))
        results = list(bench.score(iter(rows)))
        self.assertEqual(len(results), len(rows) * len(MODES))
        required, challenge, asleep = Counter(), Counter(), Counter()
        commands, rejects = Counter(), Counter()
        buckets = defaultdict(Counter)
        errors = defaultdict(list)
        stream = iter(results)
        for row in rows:
            for mode in MODES:
                record = next(stream)
                identity = (row["id"], mode)
                for field in ("set", "tier", "domain", "language"):
                    self.assertEqual(record[field], row[field], identity)
                self.assertEqual((record["case"], record["mode"]), identity)
                want = (row["kind"], row["value"])
                if mode in SLEEP and row["kind"] not in ("stop", "cancel"):
                    want = NO
                got = bench.decide(row["text"], row["context"], mode)
                self.assertEqual((record["expected"], record["actual"]), (want, got), identity)
                result = record["result"]
                self.assertEqual(result == "correct", want == got, identity)
                self.assertEqual(result == "miss", want != NO and got == NO, identity)
                if mode in SLEEP:
                    asleep[result] += 1
                else:
                    counts = required if row["tier"] == "required" else challenge
                    counts[result] += 1
                    target = rejects if want == NO else commands
                    target[result] += 1
                bucket = "/".join((row["set"], mode, row["tier"], "reject" if want == NO else "positive"))
                buckets[bucket][result] += 1
                if got != want:
                    errors[row["id"]].append((mode, result, want, got))
        pinned = baseline(rows)
        current = passed_routes(results)
        lost = pinned - current
        failed_texts = {r["text"] for r in rows if r["id"] in errors}
        failed_normalized = {normalized(t) for t in failed_texts}
        active_rows = Counter()
        for r in rows:
            active_rows[r["tier"]] += 1
            if not any(mode in ACTIVE for mode, *_ in errors.get(r["id"], ())):
                active_rows[r["tier"] + "_correct"] += 1
        METRICS.update(
            rows=len(rows),
            prompts=len({r["text"] for r in rows}),
            contextual_prompts=len({(r["text"], r["context"]) for r in rows}),
            normalized_prompts=len({normalized(r["text"]) for r in rows}),
            routing_checks=len(results),
            routing_unit="simulated text routes",
            routing_errors=sum(map(len, errors.values())),
            failed_rows=len(errors),
            failed_prompts=len(failed_texts),
            failed_normalized_prompts=len(failed_normalized),
            active_rows=active_rows,
            baseline_version=bench.BASELINE_VERSION,
            baseline_sha256=BASELINE_SHA,
            pinned_challenge_routes=len(pinned),
            lost_challenge_routes=sorted(lost),
            gained_challenge_routes=sorted(current - pinned),
            breakdown=buckets,
        )
        for case, details in errors.items():
            print("NOVA_ROUTE_ERROR " + json.dumps([case, details]))
        report = bench.run(threading.Event(), FOLDER)
        metrics = report.metrics()
        for field in (
            "rows",
            "prompts",
            "normalized_prompts",
            "contextual_prompts",
            "failed_rows",
            "failed_prompts",
            "failed_normalized_prompts",
            "active_rows",
            "routing_errors",
        ):
            self.assertEqual(metrics[field], METRICS[field], field)
        self.assertEqual(metrics["checks"], len(results))
        self.assertEqual(report.required, required)
        self.assertEqual(report.challenge, challenge)
        self.assertEqual(report.asleep, asleep)
        self.assertEqual(report.commands, commands)
        self.assertEqual(report.rejects, rejects)
        self.assertEqual(
            set(report.regressions),
            {
                (case, mode)
                for case, mode in lost
                if any(m == mode and result == "miss" for m, result, *_ in errors[case])
            },
        )
        self.assertEqual(
            report.failures, METRICS["routing_errors"] - challenge["miss"] + len(report.regressions)
        )
        print(report.describe())
        self.assertFalse(lost, sorted(lost))
        self.assertEqual(report.failures, 0, report)
        self.assertFalse(set(challenge) - {"correct", "miss"}, challenge)


if __name__ == "__main__":
    outcome = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Audit))
    print(
        "NOVA_BENCHMARK "
        + json.dumps(
            dict(
                suite="acceptance-contract",
                checks=outcome.testsRun,
                failures=len(outcome.failures) + len(outcome.errors),
                **METRICS,
            )
        )
    )
    if outcome.wasSuccessful() and sys.argv[1:] == ["--candidate-baseline"]:
        emit_candidate()
    sys.exit(int(not outcome.wasSuccessful()))
