"""Optional on-site test. Synthetic input only. No desktop session and no dispatch of model replies."""

import argparse
import asyncio
import getpass
import io
import secrets
import sys
import time
from dataclasses import replace

import start

# Use the desktop's isolated process settings before loading the provider.
# ruff: noqa: E402
CREDENTIAL = start.prepare() if __name__ == "__main__" else None

from freefall.brain.prompt import build_context, system_prompt
from freefall.commands import NORM1000, Command, parse_all
from freefall.providers.base import ProviderError
from freefall.types import Frame, Message
from PIL import Image, ImageDraw

from offline import VERSION, UserError, intent, settings
from offline.gateway import Gateway
from offline.policy import parse
from offline.voice_commands import Command as VoiceCommand

W, H = 800, 480
AIM_TOLERANCE_PX = 8
RNG = secrets.SystemRandom()


# The oracle uses desktop actions rather than the classifier's numeric IDs.
# Do not derive the expected answer from the production prompt or its ordering.
SAMPLES = (
    ("scroll down", "Scroll down a little.", "גלול קצת למטה."),
    ("scroll up", "Scroll up a little.", "גלול קצת למעלה."),
    ("switch windows", "Switch to another window.", "עבור לחלון אחר."),
    ("show desktop", "Show me the desktop.", "הצג את שולחן העבודה."),
    ("start menu", "Open the Start menu.", "פתח את תפריט התחל."),
    ("file explorer", "Open File Explorer.", "פתח את סייר הקבצים."),
    ("next tab", "Switch to the next tab.", "עבור ללשונית הבאה."),
    ("previous tab", "Switch to the previous tab.", "עבור ללשונית הקודמת."),
    ("page down", "Press Page Down.", "לחץ על מקש עמוד למטה."),
    ("page up", "Press Page Up.", "לחץ על מקש עמוד למעלה."),
    ("maximize", "Maximize the window.", "הגדל את החלון לגודל מלא."),
    ("minimize", "Minimize the window.", "מזער את החלון."),
    ("tab", "Press Tab.", "לחץ על טאב."),
    ("back tab", "Press Shift and Tab together.", "לחץ על שיפט וטאב ביחד."),
    ("escape", "Press Escape.", "לחץ על אסקייפ."),
    ("up", "Press the up arrow.", "לחץ על חץ למעלה."),
    ("down", "Press the down arrow.", "לחץ על חץ למטה."),
    ("left", "Press the left arrow.", "לחץ על חץ שמאלה."),
    ("right", "Press the right arrow.", "לחץ על חץ ימינה."),
    ("home", "Press the Home key.", "לחץ על מקש ההתחלה."),
    ("end", "Press the End key.", "לחץ על מקש הסוף."),
    ("back", "Go back in the browser.", "חזור אחורה בדפדפן."),
    ("forward", "Go forward in the browser.", "עבור קדימה בדפדפן."),
    ("find", "Open Find on this page.", "פתח חיפוש בעמוד הזה."),
    (None, "Do not scroll up.", "אל תגלול למעלה."),
    (None, "Move it.", "תזיז את זה."),
    (None, "Scroll down and then press Escape.", "גלול למטה ואז לחץ על אסקייפ."),
    (None, "What is the weather?", "מה מזג האוויר?"),
)
LANGUAGES = ("English", "Hebrew")


async def example(client, vision, hebrew):
    """Exercise preview turns. A proposal alone never completes a task."""
    controls = {}
    lines = []
    image = Image.new("RGB", (W, H), "white")
    if vision:
        task = "Click once at the center of the solid blue square. Use a left click, then finish."
        if hebrew:
            task = "לחץ פעם אחת עם הכפתור השמאלי במרכז הריבוע הכחול המלא ואז סיים."
        x, y = RNG.choice(range(96, W - 95, 8)), RNG.choice(range(88, H - 87, 8))
        ImageDraw.Draw(image).rectangle((x - 40, y - 40, x + 39, y + 39), fill="#1049ec")

        def correct(cmd):
            a = cmd.args
            return (
                cmd.verb == "click"
                and a["button"] == "left"
                and a["count"] == 1
                and abs(a["x"] - x) <= AIM_TOLERANCE_PX
                and abs(a["y"] - y) <= AIM_TOLERANCE_PX
            )

    else:
        task = "Use the numbered button named Apricot exactly once, then finish."
        if hebrew:
            task = "לחץ פעם אחת על הכפתור הממוספר ששמו משמש ואז סיים."
        names = ["Pear", "Plum", "Apricot", "Peach", "Orange", "Kiwi"]
        if hebrew:
            names = ["אגס", "שזיף", "משמש", "אפרסק", "תפוז", "קיווי"]
        target = names[2]
        RNG.shuffle(names)
        for n, name in enumerate(names, 1):
            controls[n] = {"n": n, "role": "AXButton", "title": name, "enabled": True}
            lines.append(f'#{n} button "{name}" @ 500 {n * 130}')

        def correct(cmd):
            return cmd.verb == "el_press" and cmd.args["element"]["title"] == target

    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=95)
    frame = Frame(buf.getvalue(), W, H, 0.0)
    prompt = system_prompt(NORM1000, platform="windows", elements=bool(lines), draw=False)
    confirmed = []
    for turn in (1, 2):
        context = build_context(
            task=task,
            frame=frame,
            turn=turn,
            max_turns=2,
            held="none",
            confirmed=confirmed,
            feedback=[],
            elements=lines,
            space=NORM1000,
            dry_run=True,
        )
        messages = [Message("system", prompt), Message("user", context)]
        text = "".join([chunk async for chunk in client.stream(messages, images=[frame] if vision else [])])
        commands = parse_all(text, width=W, height=H, space=NORM1000, elements=controls)
        if not commands or not all(isinstance(c, Command) for c in commands):
            return False
        if turn == 1:
            action, *commands = commands
            if not correct(action):
                return False
            if not commands:
                confirmed.append(f"{action.as_written} (ok, simulated)")
                continue
        return len(commands) == 1 and commands[0].verb == "done" and bool(commands[0].args["text"].strip())
    return False


async def evaluate(cfg, key, rounds, status=print):
    passed = True
    for vision in [False, True] if cfg.images else [False]:
        name = "Image targeting" if vision else "Numbered controls"
        async with Gateway(replace(cfg, images=vision), key) as client:
            for language in LANGUAGES:
                good = 0
                for i in range(rounds):
                    started = time.monotonic()
                    ok = await example(client, vision, language == "Hebrew")
                    good += int(ok)
                    result = (
                        "correct target and completion"
                        if ok
                        else "wrong target, extra action or missing completion"
                    )
                    status(
                        f"{name}   {language} {i + 1}/{rounds}   {time.monotonic() - started:.1f} s   {result}"
                    )
                passed &= good == rounds
                status(f"{name}   {language}   {good}/{rounds} correct")
            if cfg.disable_thinking and client.observed:
                status("Reasoning still present in the response. Check the server's chat template.")
    if not cfg.images:
        status("Image targeting was not tested.")
    return passed


async def classify(cfg, key, status=print):
    passed = True
    async with Gateway(replace(cfg, images=False), key, timeout=10) as client:
        for language in LANGUAGES:
            hits = refusals = 0
            for action, en, he in SAMPLES:
                expected = None
                if action:
                    expected = (
                        VoiceCommand("scroll", action.split()[1])
                        if action.startswith("scroll ")
                        else VoiceCommand("key", action)
                    )
                actual = await intent._classify(client, he if language == "Hebrew" else en, None)
                if actual != expected:
                    status(f"{language}   Mismatch   {en}")
                    passed = False
                elif action:
                    hits += 1
                else:
                    refusals += 1
            status(f"{language}   {hits}/24 commands   {refusals}/4 refusals")
    return passed


async def run_checks(cfg, key, args):
    passed = True
    if not args.intents_only:
        passed = await evaluate(cfg, key, args.rounds)
    if args.intents_only or args.with_intents:
        passed &= await classify(cfg, key)
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls-only", action="store_true", help="Omit all images for this test.")
    parser.add_argument("--rounds", type=int, choices=range(1, 6), default=3)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument(
        "--intents-only", action="store_true", help="Only 56 fixed text classification requests."
    )
    profile.add_argument(
        "--with-intents", action="store_true", help="Add 56 fixed text classification requests to previews."
    )
    args = parser.parse_args()
    cfg = settings.load()
    if not cfg.url:
        raise UserError("Open Nova, use Connection > Test and save first, then rerun this check.")
    endpoint = parse(cfg)
    if args.controls_only:
        cfg = replace(cfg, images=False)
    print(f"Nova {VERSION}   |   Model check")
    print("Destination  " + endpoint.url)
    print("Model        " + cfg.model)
    if not args.intents_only:
        count = args.rounds * len(LANGUAGES) * (2 if cfg.images else 1)
        material = "controls and JPEGs" if cfg.images else "controls only"
        print(
            f"{count} English and Hebrew previews using generated {material}. Up to {2 * count} requests including completion."
        )
        if cfg.images:
            print(f"Image clicks must be within {AIM_TOLERANCE_PX} pixels of center on each axis.")
    if args.with_intents or args.intents_only:
        print(
            f"{len(SAMPLES) * len(LANGUAGES)} fixed text classification requests, 24 commands and 4 refusals per language."
        )
    print("No recording, screen capture or changes to your apps. No model reply will run.")
    if endpoint.scheme == "http":
        print("Warning! HTTP is unencrypted. Use HTTPS before sending sensitive credentials.")
    if (
        not sys.stdin.isatty()
        or input("Confirm this server and model. Type TEST to continue > ").strip() != "TEST"
    ):
        print("Cancelled. No request sent.")
        return 2
    key = settings.bearer(cfg, CREDENTIAL) or getpass.getpass(
        "Optional session bearer key (hidden, Enter for none) > "
    )
    if asyncio.run(run_checks(cfg, key, args)):
        print("PASS   All selected examples matched. Real app behavior remains untested.")
        return 0
    print("REVIEW   Check your model ID, image mode, response format and thinking setting.")
    return 1


if __name__ == "__main__":
    try:
        result = main()
    except (UserError, ProviderError) as e:
        print("STOP   " + str(e))
        result = 1
    except (KeyboardInterrupt, EOFError):
        print("Cancelled.")
        result = 2
    except Exception as e:
        print("STOP   Unexpected " + type(e).__name__ + ". Check the application version and connection.")
        result = 1
    sys.exit(result)
