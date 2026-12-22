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

# Install the same process and socket policy as the desktop before loading the provider.
# ruff: noqa: E402
if __name__ == "__main__":
    start.prepare()

from freefall.brain.prompt import build_context, system_prompt
from freefall.commands import NORM1000, Command, parse_all
from freefall.providers.base import ProviderError
from freefall.types import Frame, Message
from PIL import Image, ImageDraw

from offline import VERSION, UserError, settings
from offline.gateway import Gateway
from offline.policy import parse

W, H = 800, 480
RNG = secrets.SystemRandom()


def example(vision):
    """Return synthetic model inputs and a checker for exactly one safe, unexecuted proposal."""
    controls = {}
    lines = []
    image = Image.new("RGB", (W, H), "white")
    if vision:
        task = "Click once at the center of the solid blue square. Use a left click, then finish."
        x, y = RNG.choice(range(96, W - 95, 8)), RNG.choice(range(88, H - 87, 8))
        ImageDraw.Draw(image).rectangle((x - 40, y - 40, x + 39, y + 39), fill="#1049ec")

        def correct(cmd):
            a = cmd.args
            return (
                cmd.verb == "click"
                and a["button"] == "left"
                and a["count"] == 1
                and x - 40 <= a["x"] < x + 40
                and y - 40 <= a["y"] < y + 40
            )

    else:
        task = "Use the numbered button named Apricot exactly once, then finish."
        names = ["Pear", "Plum", "Apricot", "Peach", "Orange", "Kiwi"]
        RNG.shuffle(names)
        for n, name in enumerate(names, 1):
            controls[n] = {"n": n, "role": "AXButton", "title": name, "enabled": True}
            lines.append(f'#{n} button "{name}" @ 500 {n * 130}')

        def correct(cmd):
            return cmd.verb == "el_press" and cmd.args["element"]["title"] == "Apricot"

    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=95)
    frame = Frame(buf.getvalue(), W, H, 0.0)
    prompt = system_prompt(NORM1000, platform="windows", elements=bool(lines), draw=False)
    context = build_context(
        task=task,
        frame=frame,
        turn=1,
        max_turns=1,
        held="none",
        confirmed=[],
        feedback=[],
        elements=lines,
        space=NORM1000,
        dry_run=True,
    )
    messages = [Message("system", prompt), Message("user", context)]

    def check(text):
        commands = parse_all(text, width=W, height=H, space=NORM1000, elements=controls)
        if not commands or not all(isinstance(c, Command) for c in commands):
            return False
        return (
            len(commands) in (1, 2)
            and correct(commands[0])
            and (len(commands) == 1 or commands[1].verb == "done")
        )

    return messages, [frame] if vision else [], check


async def evaluate(cfg, key, rounds, status=print):
    passed = True
    for vision in [False, True] if cfg.images else [False]:
        name = "Image targeting" if vision else "Numbered controls"
        client = Gateway(replace(cfg, images=vision), key)
        good = 0
        for i in range(rounds):
            messages, images, check = example(vision)
            started = time.monotonic()
            text = "".join([chunk async for chunk in client.stream(messages, images=images)])
            ok = check(text)
            good += int(ok)
            result = "matched target" if ok else "wrong target or unexpected command format"
            status(f"{name} {i + 1}/{rounds}   {time.monotonic() - started:.1f} s   {result}")
        passed &= good == rounds
        status(f"{name}   {good}/{rounds} correct")
    if not cfg.images:
        status("Image targeting was not tested. The selected connection uses controls only.")
    return passed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--controls-only", action="store_true", help="Omit all images for this test.")
    parser.add_argument("--rounds", type=int, choices=range(1, 6), default=3)
    args = parser.parse_args()
    cfg = settings.load()
    if not cfg.url:
        raise UserError("Open Freefall, use Connection > Test and save first, then rerun this check.")
    endpoint = parse(cfg)
    if args.controls_only:
        cfg = replace(cfg, images=False)
    print(f"Freefall On-Prem {VERSION}   |   Model check")
    print("Destination  " + endpoint.url)
    print("Model        " + cfg.model)
    print("Only generated controls" + (" and JPEGs" if cfg.images else "") + " will be submitted.")
    print("No recording, screen capture or changes to your apps. No model reply will run.")
    if endpoint.scheme == "http":
        print("Warning! HTTP is unencrypted. Use HTTPS before sending sensitive credentials.")
    if (
        not sys.stdin.isatty()
        or input("Confirm this server and model. Type TEST to continue > ").strip() != "TEST"
    ):
        print("Cancelled. No request sent.")
        return 2
    key = getpass.getpass("Optional session bearer key (hidden, Enter for none) > ")
    if asyncio.run(evaluate(cfg, key, args.rounds)):
        print("PASS   All selected examples matched. Next, try Preview in a blank test document.")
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
