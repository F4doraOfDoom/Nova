"""Generate or verify the separate synthetic Hebrew confirmation set."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

from research.runners import vm_audio

WORDS = {
    "3": ("שלוש", "ʃalˈoʃ"),
    "5": ("חמש", "xamˈeʃ"),
    "6": ("שש", "ʃˈeʃ"),
    "7": ("שבע", "ʃˈeva"),
    "9": ("תשע", "tˈeʃa"),
}
CASES = {f"he_confirm_{n}": (f"נובה מאשר {word}", "confirm", n) for n, (word, _) in WORDS.items()}
IPA = {f"he_confirm_{n}": f"nˈova meaʃˈeʁ {phones}" for n, (_, phones) in WORDS.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("render", "measure", "check"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--models", type=Path, default=vm_audio.ROOT / ".work/build/Nova/runtime/models/stream")
    args = parser.parse_args()
    if args.action == "render":
        args.folder.mkdir(parents=True, exist_ok=False)
        vm_audio.render(args.folder, cases=CASES, phonemes=IPA, style="daniel", rate=1.0)
        return
    manifest = args.folder / "he_approval.json"
    with patch.object(vm_audio, "CASES", CASES):
        results = vm_audio.replay(args.folder, args.models)
    if not all(row["matches"] for row in results.values()):
        raise SystemExit("At least one challenge failed strict replay")
    if args.action == "measure":
        with manifest.open("x", encoding="utf-8") as f:
            f.write(json.dumps(results, ensure_ascii=False, indent=2) + "\n")
    elif json.loads(manifest.read_text(encoding="utf-8")) != results:
        raise SystemExit("Fixture hashes or replay results changed")


if __name__ == "__main__":
    main()
