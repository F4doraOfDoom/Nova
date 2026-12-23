"""Local Windows practice kit. No automation and no access to the user's browser state.

Run with the packaged Python. --check (default) validates the supplied fixture
and Nova's parser. No browser is opened. For manual practice use a fresh,
unsynced profile on a disposable offline desktop with only practice windows.
"""

import argparse
import json
import os
import sys
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

PAGE = "Windows practice.html"
stats = dict(suite="windows-journeys", checks=0, failures=0, opened=False)


def require(result, description):
    stats["checks"] += 1
    if not result:
        raise RuntimeError(description)


def local_file():
    folder = Path(__file__).resolve().parent
    for parent in (folder, folder.parent / "docs", folder.parent / "Info", folder / "Info"):
        page = parent / PAGE
        if os.name == "nt":
            import ctypes

            if str(page).startswith("\\\\") or ctypes.windll.kernel32.GetDriveTypeW(page.anchor) not in (2, 3):
                continue
        if page.is_file() and not page.is_symlink() and page.resolve().parent == parent:
            return page
    raise RuntimeError("Extract the whole kit to a local folder alongside its practice HTML.")


class Practice(HTMLParser):
    def __init__(self):
        super().__init__()
        self.nodes = {}
        self.prompts = []
        self.english = Counter()
        self.hebrew = Counter()
        self.current = ""
        self.attrs = {}
        self.policy = ""

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        self.current, self.attrs = tag, data
        if "id" in data:
            if data["id"] in self.nodes:
                raise ValueError("Duplicate control ID")
            self.nodes[data["id"]] = data
        if tag == "meta" and data.get("http-equiv") == "Content-Security-Policy":
            self.policy = data["content"]
        if (
            tag in {"iframe", "object", "embed", "base"}
            or {"src", "href", "action", "formaction"} & data.keys()
        ):
            raise ValueError("Unexpected external resource or navigation target")
        if tag == "input" and data["type"] not in ("checkbox", "radio", "text"):
            raise ValueError("Unexpected field type")

    def handle_endtag(self, tag):
        self.current = ""

    def handle_data(self, content):
        if self.current == "kbd":
            self.prompts.append((content, self.attrs["data-he"]))
        if self.current == "button" and "data-he" in self.attrs:
            self.english[content.casefold()] += 1
            self.hebrew[self.attrs["data-he"]] += 1


def check(page):
    # The unpackaged source tree keeps offline/ alongside tests/. Installed
    # Windows Python already has the bundled app in its isolated module path.
    root = Path(__file__).resolve().parents[1]
    if (root / "offline" / "voice_commands.py").is_file():
        sys.path.insert(0, str(root))
    from offline.voice_commands import Command, parse

    fixture = Practice()
    fixture.feed(page.read_text(encoding="utf8"))
    fixture.close()
    for rule in ("default-src 'none'", "connect-src 'none'", "form-action 'none'", "base-uri 'none'"):
        require(rule in fixture.policy.split("; ") or fixture.policy.startswith(rule + ";"), rule)
    for name in ("desk", "read", "week", "guard"):
        tab, panel = fixture.nodes[name + "Tab"], fixture.nodes[name]
        require(
            tab["role"] == "tab" and tab["aria-controls"] == name and panel["aria-labelledby"] == name + "Tab",
            "Missing practice panel",
        )
    for name in ("colour", "topic"):
        field = fixture.nodes[name]
        require(field["autocomplete"] == "off" and "name" not in field, "Unexpected form transport")
    expected = [
        ("label", "start", "התחלה"),
        ("type", "blue", "כחול"),
        ("key", "tab", "tab"),
        ("type", "sky", "שמיים"),
        ("scroll", "down", "down"),
        ("scroll", "up", "up"),
        ("grid", "", ""),
        ("label", "route", "מסלול"),
        ("label", "choose", "בחירה"),
        ("key", "next tab", "next tab"),
        ("key", "previous tab", "previous tab"),
    ]
    require(len(fixture.prompts) == len(expected), "Review changes to the practice commands")
    for prompts, (kind, en, he) in zip(fixture.prompts, expected, strict=True):
        for phrase, wake, value, labels in zip(
            prompts, ("Nova", "נובה"), (en, he), (fixture.english, fixture.hebrew), strict=True
        ):
            command = Command(kind, value, role="button" if kind == "label" else "")
            require(parse(phrase) == command, "Unexpected push-to-talk command: " + phrase)
            require(
                parse(f"{wake}, {phrase}", hands_free=True) == command, "Unexpected wake command: " + phrase
            )
            if kind == "label":
                require(labels[value] == (2 if en == "choose" else 1), "Unexpected label count")
    stats.update(prompts=len(fixture.prompts) * 2, modes=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", help="validate local HTML and parser only (default)")
    parser.parse_args()
    # Help and usage errors never emit a benchmark. An interrupted or
    # incomplete invocation cannot leave a successful final marker.
    stats.update(
        scope="markup-and-parser-only",
        parser_only=True,
        browser_launched=False,
        windows_input=False,
        speech=False,
    )
    try:
        page = local_file()
        check(page)
        print("Validated local markup and command parsing only. No browser, speech or Windows input.")
        print(
            "For manual practice, open the local page on a disposable offline desktop in a fresh, unsynced profile."
        )
    except BaseException:
        stats["failures"] += 1
        raise
    finally:
        print("NOVA_BENCHMARK " + json.dumps(stats, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
