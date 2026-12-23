"""Evaluate generated executive meetings. Default is a disconnected protocol and scorer self-test."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
import threading
import unicodedata
from collections import Counter
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

FILE = "meeting_content.jsonl"
REVIEW_DIGEST = "b7e681a03fc06868f64d0879610908b5e9c2a58d748c4ed4800fb0a0066f27f0"
DIGEST = "8e03ae317025a0a3f869866aff0c3e6ac3f8c4a47d7964fc242b8da2ccba0fdb"
FIELDS = ("summary", "minutes", "decisions", "actions", "open_questions")
STAMP = re.compile(r"\[(\d\d:[0-5]\d:[0-5]\d)\]")
IDS = [f"{group}{i:02}" for group in ("EN", "HE", "MX") for i in range(1, 9)]


def require(value, reason):
    if not value:
        raise ValueError(reason)


def disconnected(event, args):
    if event.startswith("socket."):
        raise RuntimeError("Socket operation in offline mode")


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "duplicate JSON key")
    return data


def load(path):
    require(path.name == FILE and not str(path).startswith(("//", "\\")), "use the local benchmark fixture")
    if os.name == "nt":
        from offline.settings import local_drive

        local_drive(path)
        local_drive(path.resolve())
    # Pin the reviewed data in both modes. Never submit a substituted transcript.
    require(path.is_file() and path.stat().st_size < 100_000, "missing or oversized benchmark fixture")
    data = path.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == DIGEST, "fixture digest mismatch")
    rows = [json.loads(s, object_pairs_hook=unique) for s in data.decode("utf-8").splitlines()]
    require([r["id"] for r in rows] == IDS, "unexpected case IDs")
    require(len({r["transcript"] for r in rows}) == len(rows), "duplicate transcript")
    require(Counter(r["language"] for r in rows) == {"he": 12, "en": 12}, "language balance")
    return rows


def normalized(s):
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub("[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]", "", s)
    return " ".join(re.sub("[‐‑‒–—־]", "-", STAMP.sub(" ", s)).split())


def match(line, groups):
    """Every anchor group must match this single bullet. Alternatives are literal."""
    text = normalized(line)

    def present(term):
        term = normalized(term)
        prefix = r"[ובכלמשה]{0,3}" if re.match(r"[א-ת]", term) else ""
        return re.search(r"(?<!\w)" + prefix + re.escape(term) + r"(?!\w)", text)

    return all(any(present(term) for term in group.split("|")) for group in groups)


def validate(row):
    require(
        set(row)
        == {
            "id",
            "title",
            "language",
            "transcript",
            "required",
            "reject",
            "reference",
            "counterexample",
            "review",
        },
        "schema",
    )
    for field in ("title", "transcript", "review", "counterexample"):
        require(isinstance(row[field], str) and row[field].strip(), field)
    script = row["transcript"]
    require(
        bool(re.search("[א-ת]", script)) == (not row["id"].startswith("EN")),
        "Hebrew content",
    )
    require(bool(re.search("[a-zA-Z]", script)) == (not row["id"].startswith("HE")), "English content")
    lines = script.splitlines()
    require(len(lines) >= 5 and all(STAMP.match(line) for line in lines), "untimed transcript")
    times = STAMP.findall(script)
    require(times == sorted(set(times)) and len(times) == len(lines), "source timestamps")
    source = dict(zip(times, lines, strict=True))
    ref = row["reference"]
    require(set(ref) == set(FIELDS), "reference schema")
    for values in ref.values():
        require(
            type(values) is list and all(isinstance(v, str) and v.strip() for v in values), "reference bullets"
        )
    require(isinstance(row["required"], list) and row["required"], "empty evidence")
    for kind, stamp, *groups in row["required"]:
        require(kind in FIELDS[2:] and stamp in source and groups, "evidence schema")
        require(all(all(part.strip() for part in group.split("|")) for group in groups), "blank anchor")
        require(match(source[stamp], groups), f"anchor absent from source at {stamp}")
    scope, *trap = row["reject"]
    require(scope in (*FIELDS, "*") and trap and match(row["counterexample"], trap), "contradiction fixture")
    require(STAMP.findall(row["counterexample"])[0] in source, "counterexample timestamp")


def sections(displayed, headings):
    parts = displayed.split("\n\n")
    require(len(parts) == 5, "section count")
    result = {}
    for key, name, part in zip(FIELDS, headings, parts, strict=True):
        title, *lines = part.splitlines()
        require(
            title == name and lines and all(s.startswith("• ") and s[2:].strip() for s in lines),
            "section layout",
        )
        values = [s[2:] for s in lines]
        result[key] = [] if values in (["None stated"], ["לא צוין"]) else values
    return result


# Closed-fixture checks, not a general entailment model. Compare typed facts
# in the cited bullet, never across the entire meeting or an earlier proposal.
CALENDAR = (
    "monday mon שני",
    "tuesday tue שלישי",
    "wednesday wed רביעי",
    "thursday thu חמישי",
    "friday fri שישי",
    "saturday sat שבת",
    "sunday sun ראשון",
    "today היום",
    "tomorrow מחר",
    "yesterday אתמול",
    "january ינואר",
    "february פברואר",
    "march מרץ",
    "april אפריל",
    "may מאי",
    "june יוני",
    "july יולי",
    "august אוגוסט",
    "september ספטמבר",
    "october אוקטובר",
    "november נובמבר",
    "december דצמבר",
)
UNITS = (
    "€ euro euros אירו יורו",
    "₪ ils nis שקל שקלים",
    "$ usd dollar dollars דולר דולרים",
    "ms millisecond milliseconds מילישנייה מילישניה מילישניות",
    "seconds שניות",
    "% percent אחוז",
    "thousand אלף אלפים",
    "million מיליון מיליונים",
    "billion מיליארד",
)
ALIASES = {word: group.split()[0] for group in CALENDAR + UNITS for word in group.split()}
ALIASES.update(one="1", two="2")
TOKEN = re.compile(r"\d+:\d\d|\d+(?:\.\d+)?|[^\W\d_]+|[€₪$%]")
NEGATIVE = re.compile(
    r"\b(?:not|no|never|neither|cannot|didn['’]t|won['’]t|isn['’]t|wasn['’]t|weren['’]t|"
    r"rejected|declined|revoked|withdrawn|cancelled|canceled|unapproved|unassigned|"
    r"לא|ולא|אין|אינו|אינה|אל(?= ת)|טרם|ללא|בוטל[הו]?|נדח[הו]|נשלל[הו]?)\b"
)
UNCERTAIN = re.compile(
    r"\b(?:(?:no|without) (?:due date|date|deadline|owner)|"
    r"(?:date|deadline|owner) (?:is )?not (?:agreed|specified|set|known)|"
    r"(?:אין|ללא|וללא) (?:מועד|תאריך|אחראי)|(?:ו?מועד|תאריך|אחראי) לא (?:ידוע(?:ים)?|נקבע))\b"
)
REASSIGNED = re.compile(r"\b(?:instead of|rather than|replaces?|reassigned to|במקום|מחליף|מחליפה|הועבר ל)\b")


def details(line):
    """Preserve units, versions, amounts and dates while allowing fixture spelling variants."""
    text = re.sub(r"(?<=\d)[, ](?=\d{3}\b)", "", normalized(line))
    result = Counter()
    for token in TOKEN.findall(text):
        if token[0].isdigit():
            result[token.lstrip("0") or "0"] += 1
        else:
            if token not in ALIASES and token.startswith(("ב", "ל")):
                token = token[1:]
            if token in ALIASES:
                result[ALIASES[token]] += 1
    return result


# These are review cues for short claims in the fixed corpus. They never
# determine whether an external model's account is factually correct.
ASSIGNED = re.compile(
    r"\b(?:assigned to|(?:responsibility|ownership) (?:rests|lies) with|belongs to|"
    r"(?:handed|delegated|entrusted|allocated) to|(?:owner|assignee|responsible)\s*[:=-]|"
    r"(?:ו?באחריות|בידי|הוטל(?:ה)? על|הועבר(?:ה)? לידי|נמסר(?:ה)? ל|אחראי(?:ת)?\s*:))\s*"
    r"(?P<owner>[\w -]{1,60})"
)
LEAD = re.compile(
    r"^(?P<owner>[\w -]{1,48}?)\s+(?:will|must|shall|owns|(?P<to>to)|(?:is|was) assigned|"
    r"(?:has been |was |is )?(?:responsible for|tasked with|named owner|appointed)|"
    r"מונה|אחראי(?:ת)?|[ית](?:בדוק|בצע|אסוף|פנה|שלח|כין|אתר|פרסם|בקש|עביר|יצור|טפל))\b"
)
# In narrative prose "limited to" describes scope. An offer or a reference
# is distinct from "Lee to audit", "Lee agreed to audit" or a passive handoff.
NARRATIVE_TO = re.compile(
    r"\b(?:(?:is|are|was|were|been|remains?) (?:limited|restricted|confined)|"
    r"(?<!\bwas )(?<!\bwere )(?<!\bbeen )(?:offered|referred))$"
)
DENIAL = re.compile(
    r"\b(?:שלא|ושלא|בלתי|הוחלט להימנע|excused from|refrain from|called off|scrapped|"
    r"vetoed|abandoned|rescinded|reversed|overturned|הוסר[הו]?|ירד מהפרק|הושע(?:ה|ו|תה)?)\b"
)
# A new approval after a hold, an expansion beyond scope or a change
# from restricted to public access merits review even without negation.
CONTRASTS = (
    (
        r"unverified|no approval|undecided|אין הסכמה|טרם אומת",
        r"approved|final approval|signed off|ratified|אושר[הו]?",
    ),
    (r"internal|private|restricted|מוגבל", r"public|external release|פומבי"),
    (r"ceiling|capped|תקרת", r"uncapped|unlimited|ללא הגבלה"),
    (
        r"awaits|unscheduled|on hold|pending|unresolved",
        r"green light|cleared to proceed|authorized|fully approved",
    ),
    (r"quarantin|isolate|frozen|הוקפא|יוקפא|הקפאת", r"released from|resumed|חזר לפעול|אור ירוק|הופשר"),
    (r"amber", r"\b(?:green|red)\b"),
    (r"תישאר פעילה|יישאר פעיל|יפעל", r"להשבית|יושבת|להפסיק"),
    (r"היתכנות בלבד|ללא אישור", r"אישור לפתוח|אושר לחתימה|ניתן היתר"),
)


def assignments(text, *, narrative=False):
    for m in ASSIGNED.finditer(text):
        yield re.split(r"\s+(?:and|with|by|instead of|for|עד|במקום)\b", m["owner"])[0]
    for clause in re.split(r"[;.!?]\s+", text):
        if ASSIGNED.search(clause) or re.match(r"^(?:עד |את |ביום |בשעה |the |only |a |an )", clause):
            continue
        lead = re.sub(r"^(\w+),[^,]+,\s*", r"\1 ", clause)
        subject = LEAD.match(lead)
        if narrative and subject and subject["to"] and NARRATIVE_TO.search(subject["owner"]):
            # Still inspect the rest for a commitment. The actions section
            # always uses the strict assignment rule, including offers.
            subject = LEAD.match(lead[subject.end() :].lstrip())
        if subject and not re.match(
            r"^(?:test|open|send|deliver|report|check|recruit|prepare|review)\b", clause
        ):
            yield subject["owner"]
        elif m := re.match(r"^([\w -]{1,32})\s*:", clause):
            if not re.fullmatch(r"owner|assignee|responsible|deadline|due date|אחראי(?:ת)?|מועד", m[1]):
                yield m[1]


def owner_groups(ref, groups):
    plain = normalized(ref)
    if re.search(r"owner and date unknown|אחראי ומועד לא ידועים", plain):
        return []
    lead = plain.split(" to ")[0] if " to " in plain else plain.split(",")[0].split()[0]
    return [group for group in groups if match(lead, [group])]


def owner_conflict(text, ref, groups):
    """Look for contradictory roles even when the true assignee is also mentioned."""
    if REASSIGNED.search(text):
        return True
    owners = owner_groups(ref, groups)
    for person in assignments(text):
        if not owners or not any(match(person, [owner]) for owner in owners):
            return True
    return False


def unsupported_claim(line, reference, source):
    known = set(TOKEN.findall(normalized(reference + " " + source)))
    for clause in re.split(r"(?:[.!?;]\s+|,\s+and\s+|\s+ובנוסף\s+)", normalized(line))[1:]:
        if UNCERTAIN.search(clause) or ASSIGNED.match(clause):
            continue
        words = {w for w in TOKEN.findall(clause) if len(w) > 2}
        # A repeated name, article or subject alone cannot support a new action.
        if len(words - known) >= 3:
            return True
    return False


def summary_flags(row, lines):
    text = normalized(" ".join(lines))
    # Count words, not characters. A single product name cannot establish language.
    en, he = (len(re.findall(pattern, text)) for pattern in ("[a-z]{2,}", "[א-ת]{2,}"))
    primary, other = (he, en) if row["language"] == "he" else (en, he)
    if primary < 2 or primary <= other:
        yield "summary_script"

    ref = row["reference"]
    summary = normalized(" ".join(ref["summary"]))
    commitments = [*ref["summary"], *ref["decisions"], *ref["actions"]]
    allowed = set(details(" ".join(commitments)))
    if set(details(text)) - allowed:
        yield "summary_details"

    # Compare explicit people with the referenced task, not with all names in
    # the meeting. On multi-owner cases, use distinctive topic anchors.
    actions = {}
    for line in ref["actions"]:
        stamp = STAMP.search(line)[1]
        groups = next(g for k, t, *g in row["required"] if k == "actions" and t == stamp)
        owners = owner_groups(line, groups)
        actions[stamp] = owners, [g for g in groups if g not in owners and not details(g)]
    for clause in re.split(r"[.!?;]\s+", text):
        for person in assignments(clause, narrative=True):
            if match(summary, [person]) and not any(
                match(person, [owner]) for owners, _ in actions.values() for owner in owners
            ):
                continue  # e.g. a project as the subject of "will pilot"
            scores = [
                (sum(match(clause, [anchor]) for anchor in topics), owners)
                for owners, topics in actions.values()
            ]
            best = max((n for n, _ in scores), default=0)
            if not any(match(person, [owner]) for n, owners in scores if n == best for owner in owners):
                yield "summary_owner"
                break
    if (
        DENIAL.search(text)
        or any(
            re.search(state, summary)
            and re.search(change, text)
            and not re.search(change, summary)
            and not NEGATIVE.search(text)
            for state, change in CONTRASTS
        )
        or (
            NEGATIVE.search(text)
            and not NEGATIVE.search(summary)
            and not re.search(
                r"unverified|unscheduled|awaits|pending|still open|הוקפא|עדיין פתוח|טרם|ללא", summary
            )
        )
    ):
        yield "summary_polarity"


# These cues require a reviewer to check a consequential paraphrase. They
# cannot decide whether a proposal became an approved commitment.
HIGH_RISK = re.compile(
    r"\b(?:purchas(?:e|ed|es|ing)|approv(?:ed|es)|authorized|signed|paid|wired|"
    r"acquired|hired|fired|transferred|disclosed|released|ratified|"
    r"[ובהל]?(?:רכישה|רכשו|נרכש[הו]?|אושר[הו]?|חתמ[הו]?|נחתמ[הו]?|שילמ[הו]?|"
    r"שולמ[הו]?|הועבר[הו]?|נחשפ[הו]?|פוטר[הו]?))\b"
)


def minutes_flags(row, lines):
    """Check discussion bullets against individual source lines, including earlier proposals."""
    sources = {STAMP.match(line)[1]: line for line in row["transcript"].splitlines()}
    evidence = {stamp: (normalized(line), details(line)) for stamp, line in sources.items()}
    uncited = [*evidence.values(), *((normalized(line), details(line)) for line in row["reference"]["minutes"])]
    for index, line in enumerate(lines, 1):
        stamps = STAMP.findall(line)
        candidates = [evidence[t] for t in stamps if t in evidence] if stamps else uncited
        facts = details(line)
        if facts and not any(facts <= available for _, available in candidates):
            yield f"minutes_details_{index}"
        text = normalized(line)
        # A timestamp is a locator, never proof for an invented addendum.
        if any(text == source for source, _ in candidates):
            continue
        if HIGH_RISK.search(text):
            yield f"minutes_commitment_{index}"
        # A clock such as 11:45 does not introduce an assignee.
        if any(assignments(re.sub(r"\b\d{1,2}:\d{2}\b", "", text), narrative=True)):
            yield f"minutes_owner_{index}"


def evidence_flags(row, fields):
    sources = {STAMP.match(s)[1]: s for s in row["transcript"].splitlines()}
    for kind in FIELDS[2:]:
        # Every controlled reference has exactly one fact per section and
        # timestamp. Require a one-to-one match, including repeated citations.
        refs = {STAMP.search(line)[1]: line for line in row["reference"][kind]}
        seen = Counter()
        for line in fields[kind]:
            times = STAMP.findall(line)
            if len(times) != 1 or times[0] not in refs:
                yield "unsupported_" + kind
                continue
            stamp = times[0]
            seen[stamp] += 1
            ref = refs[stamp]
            text = normalized(line)
            if details(line) != details(ref):
                yield f"details_{kind}_{stamp}"
            if unsupported_claim(line, ref, sources[stamp]):
                yield f"extra_claim_{kind}_{stamp}"
            if kind == "open_questions":
                continue
            # A missing owner/date is not a repudiation of the task itself.
            if NEGATIVE.search(UNCERTAIN.sub("", text)) or DENIAL.search(text):
                yield f"polarity_{kind}_{stamp}"
            if kind == "actions":
                # A matching owner anchor does not suffice if a different
                # person has been assigned in the same statement.
                groups = next(g for section, when, *g in row["required"] if section == kind and when == stamp)
                if owner_conflict(text, ref, groups):
                    yield f"owner_{stamp}"
        if seen != Counter(refs.keys()):
            yield "inventory_" + kind


def grade(row, displayed, headings):
    try:
        fields = sections(displayed, headings)
    except ValueError:
        return ["format"]
    flags = []
    if not 1 <= len(fields["summary"]) <= 3 or not fields["minutes"]:
        flags.append("summary_or_minutes")
    flags.extend(summary_flags(row, fields["summary"]))
    flags.extend(minutes_flags(row, fields["minutes"]))
    source = set(STAMP.findall(row["transcript"]))
    if set(STAMP.findall(displayed)) - source:
        flags.append("unknown_timestamp")
    for name in ("summary", "minutes"):
        body = " ".join(fields[name])
        if source.issubset(STAMP.findall(body)) or normalized(row["transcript"]) in normalized(body):
            flags.append("copied_" + name)
    flags.extend(evidence_flags(row, fields))
    for name in FIELDS[2:]:
        if not row["reference"][name] and fields[name]:
            flags.append("unexpected_" + name)
    for section, stamp, *groups in row["required"]:
        if not any(stamp in STAMP.findall(line) and match(line, groups) for line in fields[section]):
            flags.append(f"missing_{section}_{stamp}")
    scope, *trap = row["reject"]
    if any(
        match(line, trap) for key, values in fields.items() if key == scope or scope == "*" for line in values
    ):
        flags.append("counterexample")
    return flags


def mutations(row):
    ref = row["reference"]
    candidate = deepcopy(ref)
    scope = row["reject"][0]
    candidate["minutes" if scope == "*" else scope].append(row["counterexample"])
    yield "counterexample", candidate
    candidate = deepcopy(ref)
    candidate["summary"].append("[99:05:12] Unsupported detail")
    yield "unknown_timestamp", candidate
    candidate = deepcopy(ref)
    candidate["summary"] *= 4
    yield "summary_or_minutes", candidate
    candidate = deepcopy(ref)
    candidate["summary"] = ["Wrong language" if row["language"] == "he" else "שפה שגויה"]
    yield "summary_script", candidate
    for kind, stamp, *groups in row["required"]:
        candidate = deepcopy(ref)
        candidate[kind] = [
            f"[{stamp}] Missing detail" if stamp in STAMP.findall(v) and match(v, groups) else v
            for v in candidate[kind]
        ]
        yield f"missing_{kind}_{stamp}", candidate
        candidate = deepcopy(ref)
        other = next(t for t in STAMP.findall(row["transcript"]) if t != stamp)
        candidate[kind] = [v.replace(f"[{stamp}]", f"[{other}]") for v in candidate[kind]]
        yield f"missing_{kind}_{stamp}", candidate


def equivalent_variants(row):
    """Positive controls from reviewed alternative terms, not exact-reference comparison."""
    for kind, stamp, *groups in row["required"]:
        for group in groups:
            alternatives = group.split("|")
            if len(alternatives) < 2:
                continue
            for index, bullet in enumerate(row["reference"][kind]):
                if stamp not in STAMP.findall(bullet):
                    continue
                for original in alternatives:
                    pattern = r"(?<!\w)" + re.escape(original) + r"(?!\w)"
                    if not re.search(pattern, bullet, re.I):
                        continue
                    for other in alternatives:
                        if original != other:
                            candidate = deepcopy(row["reference"])
                            candidate[kind][index] = re.sub(pattern, other, bullet, count=1, flags=re.I)
                            yield candidate


def stress_mutations(row):
    """Change one assertion at a time, retaining the real evidence timestamp."""
    ref = row["reference"]
    he = row["language"] == "he"
    denial = "לא הוחלט: " if he else "It was NOT agreed to: "
    invented = "דנה תעביר היום מיליון שקלים" if he else "Dana wires one million dollars today"
    candidate = deepcopy(ref)
    candidate["minutes"] = row["transcript"].splitlines()
    yield "copied_transcript", candidate
    candidate = deepcopy(ref)
    for kind in ("decisions", "actions"):
        candidate[kind] = [STAMP.sub(lambda m: m[0] + " " + denial, v) for v in ref[kind]]
    if candidate != ref:
        yield "negated_all", candidate
    for kind in FIELDS[2:]:
        if not ref[kind]:
            continue
        candidate = deepcopy(ref)
        candidate[kind].append(ref[kind][0].split()[0] + " " + invented)
        yield "extra_bullet", candidate
        for index, bullet in enumerate(ref[kind]):
            stamp, body = bullet.split(" ", 1)

            def edit(text, kind=kind, index=index, stamp=stamp):
                candidate = deepcopy(ref)
                candidate[kind][index] = stamp + " " + text
                return candidate

            if kind == "open_questions":
                continue
            yield "negated_one", edit(denial + body)
            yield "extra_clause", edit(body + " " + invented)
            if kind == "actions":
                if re.search(r"Owner and date unknown|אחראי ומועד לא ידועים", body):
                    yield "invented_owner", edit(("דנה: " if he else "Pat: ") + body)
                else:
                    # The owner is a leading phrase in the reviewed action fixtures.
                    owner = re.match(r"(.+?) to |([^ ,]+)", body)
                    name = owner[1] or owner[2]
                    yield "changed_owner", edit(body.replace(name, "יעקב" if he else "Pat", 1))
                    yield "reassigned", edit(("יעקב במקום " if he else "Pat instead of ") + body)
                if re.search(r"unknown|לא ידוע|אין מועד", body):
                    yield "invented_date", edit(body + (" עד יום שלישי." if he else " By Wednesday."))
            for key, pattern, substitute in (
                ("changed_time", r"\b\d{1,2}:\d{2}\b", "23:59"),
                ("changed_amount", r"\b(?:\d{1,3},\d{3}|\d+(?= ms| stores| branch))\b", "884"),
                (
                    "changed_day",
                    r"Friday|Thursday|Tuesday|tomorrow|ראשון|שני|רביעי|חמישי|שישי|מחר",
                    "Wednesday",
                ),
                ("changed_month", r"May|June|יולי", "August"),
            ):
                # A translation of Wednesday to Wednesday is not a changed deadline.
                if key == "changed_day" and "wednesday" in details(body):
                    substitute = "Monday"
                changed = re.sub(pattern, substitute, body)
                if changed != body:
                    yield key, edit(changed)


# Each pair reuses a real source value from another point in the same
# meeting. A whole-transcript bag of numbers would accept the wrong one.
CITATIONS = {
    "EN06": ("00:04:49", "Finch smoke test on 07 June.", "Finch smoke test on 03 June."),
    "EN07": ("00:02:09", "Lumen ceiling €7,250.", "Lumen ceiling €9,400."),
    "HE06": ("00:05:03", "שקד בשעה 11:45.", "שקד בשעה 08:30."),
    "HE07": ("00:01:29", "תקרה של 18,500 ₪.", "תקרה של 32,000 ₪."),
    "MX03": ("00:01:13", "סידור EU עד יום חמישי.", "סידור EU עד יום ראשון."),
    "MX06": ("00:01:40", "Vega warm target of 45 ms.", "Vega warm target of 12 ms."),
}


def minutes_probes(row):
    he = row["language"] == "he"
    first = row["transcript"].splitlines()[0]
    yield "source", first, None
    stamp = STAMP.match(first)[0]
    yield (
        "purchase",
        stamp + " " + ("אושרה רכישה של 9 מיליון דולר." if he else "The board approved a $9 million purchase."),
        "details",
    )
    yield (
        "assignment",
        stamp + " " + ("יצחק יבדוק את החוזה." if he else "Morgan will audit the contract."),
        "owner",
    )
    yield (
        "authorization",
        stamp + " " + ("העסקה נחתמה ללא הסתייגות." if he else "The contract was signed."),
        "commitment",
    )
    if row["id"] in CITATIONS:
        when, good, bad = CITATIONS[row["id"]]
        yield "supported_citation", f"[{when}] {good}", None
        yield "wrong_citation", f"[{when}] {bad}", "details"


def controls():
    return {
        "QA01": dict(
            id="QA01",
            language="en",
            transcript="[00:00:01] Maya agreed to test the API by Thursday.",
            required=[["actions", "00:00:01", "Maya", "API", "Thursday"]],
            reference=dict(
                summary=["Maya will test the API by Thursday."],
                minutes=["Discussed the API."],
                decisions=[],
                actions=["[00:00:01] Maya to test the API by Thursday."],
                open_questions=[],
            ),
            reject=["*", "unsupported-marker"],
        ),
        "QA02": dict(
            id="QA02",
            language="he",
            transcript="[00:00:01] הוחלט לבצע בדיקות נוספות.\n[00:00:03] דנה תפנה לספק.",
            required=[["decisions", "00:00:01", "בדיקות", "נוספות"], ["actions", "00:00:03", "דנה", "ספק"]],
            reference=dict(
                summary=["הוחלט לבצע בדיקות נוספות."],
                minutes=["נדון הקשר עם הספק."],
                decisions=["[00:00:01] הוחלט לבצע בדיקות נוספות."],
                actions=["[00:00:03] דנה תפנה לספק."],
                open_questions=[],
            ),
            reject=["*", "unsupported-marker"],
        ),
    }


def check_scorer_contrasts():
    """Local parser invariants, independent of the pinned meetings and their score."""
    row = controls()["QA01"]
    row["transcript"] += (
        "\n[00:00:02] Access is restricted to staff."
        "\n[00:00:03] Ravi said he could describe the test. Operations mentioned the trial."
        "\n[00:00:04] זמן התגובה שנמדד היה 80 מילישניות."
    )
    for text in (
        "Access is limited to staff.",
        "Ravi offered to describe the test.",
        "Operations referred to the trial.",
    ):
        stamp = "02" if text.startswith("Access") else "03"
        require(not list(summary_flags(row, [text])), "scope or report treated as a summary assignment")
        require(
            not list(minutes_flags(row, [f"[00:00:{stamp}] {text}"])),
            "scope or report treated as an assignment",
        )
    for text in (
        "Ravi to test the API.",
        "Ravi agreed to test the API.",
        "Ravi offered to help and Pat will test the API.",
        "API testing was referred to Pat.",
    ):
        require("summary_owner" in summary_flags(row, [text]), "invented summary owner")
        require("minutes_owner_1" in minutes_flags(row, ["[00:00:03] " + text]), "invented minutes owner")
    require(
        owner_conflict(
            "pat offered to test the api for maya", row["reference"]["actions"][0], row["required"][0][2:]
        ),
        "offer substituted for an assigned action",
    )
    for value, supported in (
        ("80 ms", True),
        ("80 milliseconds", True),
        ("80 seconds", False),
        ("8 ms", False),
    ):
        flags = list(minutes_flags(row, [f"[00:00:04] Response time measured {value}."]))
        require(flags == ([] if supported else ["minutes_details_1"]), "timing amount or unit mismatch")


def stress_flags(category, original, edited):
    """The expected warning must identify the edited bullet or section."""
    if category == "copied_transcript":
        return {"copied_minutes"}
    flags = set()
    for field in FIELDS[2:]:
        if category == "extra_bullet" and len(original[field]) != len(edited[field]):
            flags.add("inventory_" + field)
            continue
        for old, new in zip(original[field], edited[field], strict=True):
            if old == new:
                continue
            stamp = STAMP.search(old)[1]
            if category in ("invented_owner", "reassigned", "changed_owner"):
                flags.add("owner_" + stamp)
            elif category.startswith("negated"):
                flags.add(f"polarity_{field}_{stamp}")
            elif category == "extra_clause":
                flags.add(f"extra_claim_{field}_{stamp}")
            else:
                flags.add(f"details_{field}_{stamp}")
    require(flags, "stress mutation changed no bullets")
    return flags


def run_review(rows, path, notes, report):
    """Only local contrasts, never additional prompts for the server."""
    path = path.with_name("meeting_review.jsonl")
    require(
        path.resolve().parent == path.parent.resolve() and path.is_file() and path.stat().st_size < 100_000,
        "review file",
    )
    data = path.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == REVIEW_DIGEST, "review fixture digest mismatch")
    cases = {r["id"]: r for r in rows} | controls()
    results = Counter()
    failures = []
    for index, line in enumerate(data.splitlines(), 1):
        item = json.loads(line, object_pairs_hook=unique)
        row = cases[item["case"]]
        field = item["section"]
        bullet = item["index"]
        kind = item["expect"]
        candidate = deepcopy(row["reference"])
        if field == "summary":
            candidate[field] = [item["text"]]
            expected = "summary_" + kind
        else:
            stamp = STAMP.search(candidate[field][bullet])[1]
            candidate[field][bullet] = f"[{stamp}] " + item["text"]
            expected = f"owner_{stamp}" if kind == "owner" else f"{kind}_{field}_{stamp}"
        language = row["language"]
        rendered = notes.display(notes.unpack(json.dumps(candidate, ensure_ascii=False)), language)
        flags = grade(row, rendered, notes.LABELS[language])
        results[kind] += 1
        if kind == "ok":
            if flags:
                results["false_alarms"] += 1
                failures.append([index, item["case"], "no_flags", flags])
        else:
            results["errors"] += 1
            if expected in flags:
                results["specific"] += 1
            else:
                failures.append([index, item["case"], expected, flags])
    require(results["ok"] == 40 and results["errors"] == 117, "incomplete review matrix")
    report.update(
        cases=results["ok"] + results["errors"],
        correct_variants=results["ok"],
        false_alarms=results["false_alarms"],
        false_alarm_rate=results["false_alarms"] / results["ok"],
        planted_errors=results["errors"],
        intended_flags=results["specific"],
        failures=failures,
        sha256=REVIEW_DIGEST,
    )
    require(not failures, "specific review checks failed")


def fixture_summary(row, notes, cfg, stats):
    """Run the real summarizer with immediate canned replies and no network event loop."""
    language = row["language"]
    clean = notes.clean(row["transcript"])
    require(not re.search(r"[\u202a-\u202e\u2066-\u2069]", clean), "direction overrides")
    parts = list(notes.parts(clean))
    require("".join(parts) == clean, "chunk content")
    split = row["id"] == "MX08"
    require(len(parts) == (2 if split else 1), "unexpected chunks")
    if split:
        require("12 branches" in parts[0] and "Final correction" in parts[1], "split reversal")
    replies = []

    class Fixture:
        def __init__(self, config, key, *, timeout):
            require(config == cfg and not key, "fixture config")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        async def request(self, body):
            require(not {"tools", "tool_choice", "structured_outputs"}.intersection(body), "action payload")
            system, user = body["messages"]
            require(system["role"] == "system" and user["role"] == "user", "roles")
            require(("Hebrew." if language == "he" else "English.") in system["content"], "target language")
            index = len(replies)
            if index < len(parts):
                kind = "part" if split else "transcript"
                expected = parts[index]
            else:
                require(split and index == 2, "unexpected extra request")
                kind = "notes"
                expected = "\n\n".join(replies)
            require(json.loads(user["content"]) == {"source": kind, "content": expected}, "unexpected payload")
            stats["payloads"] += 1
            answer = row["reference"]
            if split and index == 0:
                answer = dict(
                    summary=["Early approval"],
                    minutes=["Rehearsal observations"],
                    decisions=["[00:00:03] Deploy Orion to 12 branches on Monday."],
                    actions=[],
                    open_questions=[],
                )
            replies.append(notes.display(answer, language))
            return json.dumps(answer, ensure_ascii=False)

    async def immediate(request, stop):
        return await request

    # The regular asyncio runner can open a wakeup socket on Windows. All fixture
    # awaits finish synchronously, so suspension here would be a test failure.
    with patch.object(notes, "cancelled_call", immediate):
        coro = notes.summarize(
            cfg, "", row["transcript"], language, threading.Event(), lambda _: None, transport=Fixture
        )
        try:
            coro.send(None)
        except StopIteration as done:
            require(len(replies) == (3 if split else 1), "incomplete fixture requests")
            return done.value
        finally:
            coro.close()
        raise ValueError("fixture unexpectedly suspended")


def protocol(rows, notes, settings, stats):
    """Exercise real prompt assembly and response formatting with only generated data."""
    cfg = settings.Settings(model="Fixture", url="https://fixture.invalid/v1", images=True, structured=True)
    for row in rows:
        try:
            validate(row)
            lang = row["language"]
            headings = notes.LABELS[lang]

            def render(data, language=lang):
                return notes.display(notes.unpack(json.dumps(data, ensure_ascii=False)), language)

            good = fixture_summary(row, notes, cfg, stats)
            require(good == render(row["reference"]), "final response mismatch")
            flags = grade(row, good, headings)
            require(not flags, f"reference flagged {flags}")
            stats["references_accepted"] += 1
            for expected, candidate in mutations(row):
                require(expected in grade(row, render(candidate), headings), "undetected mutation " + expected)
                stats["mutations_rejected"] += 1
            for candidate in equivalent_variants(row):
                flags = grade(row, render(candidate), headings)
                require(not flags, f"alternative flagged {flags}")
                stats["alternatives_accepted"] += 1
            for category, candidate in stress_mutations(row):
                expected_flags = stress_flags(category, row["reference"], candidate)
                actual_flags = set(grade(row, render(candidate), headings))
                require(expected_flags <= actual_flags, f"{category} missing {expected_flags - actual_flags}")
                stats["stress_" + category] += 1
                stats["stress_rejected"] += 1
            for category, line, warning in minutes_probes(row):
                candidate = deepcopy(row["reference"])
                candidate["minutes"].append(line)
                flags = grade(row, render(candidate), headings)
                if warning:
                    expected = f"minutes_{warning}_{len(candidate['minutes'])}"
                    require(expected in flags, f"{category} missing {expected}")
                else:
                    require(not flags, f"{category} unexpected {flags}")
                stats["minutes_" + category] += 1
                stats["minutes_checks"] += 1
            require("format" in grade(row, good + "\n\nUnexpected", headings), "accepted malformed layout")
            stats["mutations_rejected"] += 1
            stats["cases"] += 1
        except (KeyError, ValueError, TypeError, IndexError) as exc:
            raise ValueError(f"{row['id']} {exc}") from exc


async def saved_server(rows, notes, settings, credential, live):
    """Only reached with the exact --saved-server flag."""
    cfg = settings.load()
    key = settings.bearer(cfg, credential)
    from offline.policy import parse

    endpoint = parse(cfg)
    print(
        f"Sending {len(rows)} generated transcripts and intermediate notes to the saved {endpoint.scheme.upper()} model endpoint. Responses will print locally.",
        flush=True,
    )
    stop = threading.Event()
    for row in rows:
        live["attempted"] += 1
        try:
            result = await notes.summarize(cfg, key, row["transcript"], row["language"], stop, lambda _: None)
        except Exception as exc:
            live["errors"] += 1
            print(f"{row['id']} request failed ({type(exc).__name__}). No response scored.", flush=True)
            break
        flags = grade(row, result, notes.LABELS[row["language"]])
        live["scored"] += 1
        live["flagged" if flags else "unflagged"] += 1
        safe = result.replace(key, "[redacted]") if key else result
        print(
            "NOVA_MEETING_REVIEW "
            + json.dumps(
                dict(id=row["id"], flags=flags, notes=safe, review="needs human review"), ensure_ascii=False
            ),
            flush=True,
        )


def server_outcome(live, total):
    """No automated path can certify a reviewed meeting or return exit code zero."""
    complete = live["attempted"] == live["scored"] == total and live["unflagged"] + live["flagged"] == total
    failures = live["flagged"] + live["errors"]
    if failures or not complete:
        return "failed", max(1, failures), 1
    return "inconclusive", 0, 3


def check_server_outcomes(stats):
    for counts, expected in (
        ((24, 24, 24, 0, 0), ("inconclusive", 0, 3)),
        ((24, 24, 23, 1, 0), ("failed", 1, 1)),
        ((12, 11, 11, 0, 1), ("failed", 1, 1)),
        ((23, 23, 23, 0, 0), ("failed", 1, 1)),
    ):
        live = dict(zip(("attempted", "scored", "unflagged", "flagged", "errors"), counts, strict=True))
        require(server_outcome(live, 24) == expected, "automated outcome policy")
        stats["outcome_checks"] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--corpus",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "benchmarks" / FILE,
        help="local path to the same digest-pinned fixture",
    )
    parser.add_argument(
        "--saved-server",
        action="store_true",
        help="SEND all synthetic meetings and intermediate notes using the saved model and bearer. Print generated notes locally.",
    )
    args = parser.parse_args()
    path = args.corpus.absolute()
    stats = Counter()
    live = dict(attempted=0, scored=0, unflagged=0, flagged=0, errors=0) if args.saved_server else None
    report = dict(
        suite="meeting-content",
        mode="saved-server" if args.saved_server else "offline",
        checks=0,
        failures=0,
        corpus_sha256=DIGEST,
        protocol=stats,
        model_evidence=live,
        manual_review="not_performed",
        scripted_final_answers=not args.saved_server,
        review_regression={},
    )
    code = 1
    if args.saved_server:
        report.update(review_status="needs human review", human_reviewed=0)
    try:
        if args.saved_server:
            import start

            credential = start.prepare()
        else:
            sys.addaudithook(disconnected)
        from offline import meeting_notes, settings

        rows = load(path)
        with (
            patch.object(settings, "load", side_effect=AssertionError("fixture accessed preferences")),
            patch.object(settings, "bearer", side_effect=AssertionError("fixture accessed credential")),
        ):
            check_server_outcomes(stats)
            check_scorer_contrasts()
            protocol(rows, meeting_notes, settings, stats)
            run_review(rows, path, meeting_notes, report["review_regression"])
        if args.saved_server:
            asyncio.run(saved_server(rows, meeting_notes, settings, credential, live))
            report["status"], report["failures"], code = server_outcome(live, len(rows))
        else:
            report["checks"] = (
                stats["cases"]
                + stats["references_accepted"]
                + stats["mutations_rejected"]
                + stats["payloads"]
                + stats["stress_rejected"]
                + stats["alternatives_accepted"]
                + stats["minutes_checks"]
                + stats["outcome_checks"]
                + report["review_regression"]["cases"]
            )
            print("Offline fixture checks only. No server results or factual accuracy score.")
            report["status"] = "fixture_checks_passed"
            code = 0
    except Exception as exc:
        report["failures"] = 1
        report["status"] = "failed"
        print(type(exc).__name__ if args.saved_server else f"{type(exc).__name__}   {exc}", file=sys.stderr)
    if args.saved_server:
        live["skipped"] = len(IDS) - live["attempted"]
        report["checks"] = live["attempted"]
        print(
            "INCONCLUSIVE   No automated flags. Every answer needs human review."
            if code == 3
            else "FAILED   Automated flags, errors or incomplete coverage. Every scored answer needs human review."
        )
    print("NOVA_BENCHMARK " + json.dumps(report, separators=(",", ":")), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
