"""Translate a frozen independent test vocabulary into Nova's public command names offline."""

import argparse
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
MAPPING = {
    "PREV_TAB": "previous tab",
    "PREV_SHEET": "previous sheet",
    "PREV_SLIDE": "previous slide",
    "PRESENT": "start slides",
    "REFRESH": "reload page",
    "QUICK_OPEN": "file picker",
    "COMPOSE": "new email",
}
DIRECT = {
    "GRID": ("grid", ""),
    "SHOW_WINDOWS": ("windows", ""),
    "MONITOR_2": ("screen", "2"),
    "REJECT": ("reject", ""),
    "SCROLL_DOWN": ("scroll", "down"),
    "SCROLL_UP": ("scroll", "up"),
}
DOMAINS = {
    "browser": "NEW_TAB NEXT_TAB PREV_TAB ADDRESS_BAR REFRESH BACK FORWARD",
    "editing": "BOLD ITALIC FIND COPY PASTE UNDO",
    "slides": "PREV_SLIDE NEXT_SLIDE PRESENT",
    "email": "COMPOSE REPLY",
    "spreadsheets": "NEXT_SHEET PREV_SHEET",
    "development": "PALETTE PROJECT_SEARCH QUICK_OPEN DRAFT",
    "desktop": "SCROLL_UP SCROLL_DOWN SHOW_WINDOWS GRID MONITOR_2",
    "applications": "SWITCH_CHROME SWITCH_WORD SWITCH_EXCEL SWITCH_CLAUDE_CODE SWITCH_OPENCODE",
    "negative": "REJECT",
}
SOURCE = {key: name for name, items in DOMAINS.items() for key in items.split()}


def parse(data, group):
    for i, line in enumerate(data.splitlines(), 1):
        intent, context, text = line.split("|")
        if intent not in SOURCE or not re.fullmatch("[a-z0-9.-]+\\.exe", context) or not text.isprintable():
            raise ValueError(f"Bad row {i}")
        if intent in DIRECT:
            kind, value = DIRECT[intent]
        elif intent == "DRAFT":
            kind, value = "draft", text
        elif intent.startswith("SWITCH_"):
            kind, value = "app", intent[7:].lower().replace("_", " ")
        else:
            kind, value = "key", MAPPING.get(intent, intent.lower().replace("_", " "))
        lang = "en" if not re.search("[א-ת]", text) else "mixed" if re.search("[A-Za-z]", text) else "he"
        # Independent examples remain challenges. Negative and no-wake cases may never dispatch.
        yield dict(
            id=f"{group}-{i:04d}",
            domain=SOURCE[intent],
            persona="both",
            language=lang,
            text=text,
            context=context,
            kind=kind,
            value=value,
            tier="required" if kind == "reject" else "challenge",
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("group", choices=["opus", "pairs"])
    g = cli.parse_args().group
    rows = list(parse((HERE / "research/fixtures" / (g + "-commands.txt")).read_text(encoding="utf-8"), g))
    raw = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows).encode()
    print(g, len(rows), hashlib.sha256(raw).hexdigest())
    (HERE / "benchmarks" / (g + ".jsonl")).write_bytes(raw)
