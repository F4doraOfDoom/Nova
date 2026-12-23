"""Opt-in ViZDoom Basic adapter. No game data is part of Nova.

The controller receives RGB only. Each decision is a three-boolean tuple for
the current game instance. No Win32 input, hooks, connectors or model server.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import start

start.prepare()
from offline import ROOT, UserError

WHEEL = "vizdoom-1.3.3-cp313-cp313-win_amd64.whl"
SHA = "0428c581a5dd1034a918a597b0fa907026b167ffe28e049f925fa202ebb6e225"
PIECES = (
    "__init__.py",
    "vizdoom.cp313-win_amd64.pyd",
    "vizdoom.exe",
    "vizdoom.pk3",
    "OpenAL32.dll",
    "libsndfile-1.dll",
    "libmpg123-0.dll",
    "freedoom2.wad",
    "bots.cfg",
    "scenarios/basic.cfg",
    "scenarios/basic.wad",
)


def colors(rgb):
    import numpy as np

    r, g, b = np.moveaxis(rgb.astype(np.uint16), -1, 0)
    return (r >> 3) * 1024 + (g >> 3) * 32 + (b >> 3)


def calibrate(frames):
    """Estimate per-color foreground likelihood across eleven different spawns."""
    import numpy as np

    data = np.stack(frames)[:, 87:155, :, :]
    varying = (data != np.median(data, axis=0)).any(3)
    indices = colors(data)
    moving = np.bincount(indices[varying], minlength=32768)
    still = np.bincount(indices[~varying], minlength=32768)
    return (moving > 1) & (moving * 3 > still)


class Pilot:
    def __init__(self, mask):
        self.mask = mask
        self.previous = None
        self.cooldown = 0

    def move(self, rgb):
        import numpy as np

        if rgb.shape != (240, 320, 3) or rgb.dtype != np.uint8:
            raise UserError("The game did not deliver a 320 × 240 RGB frame.")
        weights = self.mask[colors(rgb[80:160])].sum(0).clip(0, 32)
        scores = np.convolve(weights, np.ones(20), mode="same")
        self.cooldown -= 1
        peak = float(scores.max())
        if peak < 12:
            self.previous = None
            return [False, False, False]
        offset = float(np.flatnonzero(scores >= 0.94 * peak).mean()) - 160
        velocity = 0 if self.previous is None else offset - self.previous
        self.previous = offset
        aim = offset + velocity * 6
        brake = abs(offset) < 5 and abs(velocity) < 0.8
        fire = abs(offset) < 7 and self.cooldown <= 0
        if fire:
            self.cooldown = 16
        return [not brake and aim < -1, not brake and aim > 1, fire]


def play(module, seed, count, visible=False, stop=None, report=print):
    import numpy as np

    if not 1 <= count <= 500:
        raise UserError("Use 1 to 500 rounds.")
    game = module.DoomGame()
    game.load_config(str(Path(module.scenarios_path) / "basic.cfg"))
    game.set_doom_game_path(str(Path(module.__file__).parent / "freedoom2.wad"))
    game.set_window_visible(visible)
    game.set_sound_enabled(False)
    game.set_screen_format(module.ScreenFormat.RGB24)
    game.set_seed(seed)
    game.set_labels_buffer_enabled(False)
    game.set_render_weapon(False)
    game.set_objects_info_enabled(False)
    game.set_depth_buffer_enabled(False)
    game.set_automap_buffer_enabled(False)
    scores = []
    step = []
    full = []

    def check():
        if stop and stop():
            raise UserError("Game stopped.")

    try:
        game.init()
        if list(game.get_available_buttons()) != [
            module.Button.MOVE_LEFT,
            module.Button.MOVE_RIGHT,
            module.Button.ATTACK,
        ]:
            raise UserError("Unsupported game controls. Use the pinned Basic scenario.")
        frames = []
        for _ in range(11):
            check()
            game.new_episode()
            frames.append(game.get_state().screen_buffer.copy())
        mask = calibrate(frames)
        del frames
        for episode in range(count):
            game.new_episode()
            agent = Pilot(mask)
            start = time.perf_counter()
            for tick in range(300):
                check()
                began = time.perf_counter_ns()
                action = agent.move(game.get_state().screen_buffer)
                step.append((time.perf_counter_ns() - began) / 1e6)
                game.make_action(action, 1)
                full.append((time.perf_counter_ns() - began) / 1e6)
                if game.is_episode_finished():
                    break
                if visible:
                    time.sleep(max(0, start + (tick + 1) / 35 - time.perf_counter()))
            scores.append(game.get_total_reward())
            if visible:
                report(f"Round {episode + 1} of {count}   ·   Reward {scores[-1]:.0f}")
    finally:
        game.close()

    def times(seq):
        return {
            k: round(float(x), 4)
            for k, x in zip(
                ("best", "median", "p95", "max"),
                np.percentile(seq, [0, 50, 95, 100], method="higher"),
                strict=True,
            )
        }

    return dict(
        scenario="basic",
        seed=seed,
        visible=visible,
        frames=len(step),
        rounds=count,
        positive_reward=sum(x > 0 for x in scores),
        mean_reward=round(sum(scores) / len(scores), 4),
        read_and_decide_ms=times(step),
        include_game_step_ms=times(full),
        rewards=scores,
    )


def unpack(file, dest):
    if not file.is_file():
        raise UserError(
            "Optional game missing. Place the official "
            + WHEEL
            + " in Games beside the Nova folder. See MODELS.md."
        )
    with file.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA:
            raise UserError("Different or damaged ViZDoom file. No code loaded.")
        src.seek(0)
        with zipfile.ZipFile(src) as z:
            for name in PIECES:
                z.extract("vizdoom/" + name, dest)


def main(visible):
    from offline.settings import local_drive

    file = local_drive(ROOT.parent / "Games" / WHEEL)
    # This CLI is a disposable process. The wrapper removes the temporary
    # files after Windows unloads the game's native extension.
    import subprocess

    from offline import RUNTIME

    with tempfile.TemporaryDirectory(prefix="NovaLab-", dir=local_drive(Path(tempfile.gettempdir()))) as root:
        unpack(file, root)
        result = subprocess.run(
            [
                str(RUNTIME / "python.exe"),
                "-I",
                "-B",
                "-u",
                "-X",
                "utf8",
                str(Path(__file__).resolve()),
                "--child",
                "show" if visible else "test",
            ],
            cwd=root,
            timeout=180,
        )
        if result.returncode:
            raise UserError("The optional game could not finish. Check your application policy.")


def worker():
    import ctypes

    from offline.settings import local_drive

    with local_drive(ROOT.parent / "Games" / WHEEL).open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != SHA:
            raise UserError("Game verification failed.")
        src.seek(0)
        with zipfile.ZipFile(src) as z:
            root = Path.cwd() / "vizdoom"
            if {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} != set(PIECES):
                raise UserError("Different game files.")
            for part in PIECES:
                if (root / part).read_bytes() != z.read("vizdoom/" + part):
                    raise UserError("Different game files.")
    sys.path.append(str(Path.cwd()))
    import vizdoom

    if vizdoom.__version__ != "1.3.3":
        raise UserError("Unexpected game version.")
    visible = sys.argv[2] == "show"

    def cancelled():
        return visible and bool(ctypes.windll.user32.GetAsyncKeyState(27) & 0x8000)

    print(
        "ViZDoom Basic   ·   Local RGB control   ·   Press Esc to exit"
        if visible
        else "ViZDoom Basic   ·   Running 100 rounds"
    )
    print(json.dumps(play(vizdoom, 71613, 10 if visible else 100, visible, cancelled)), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] in (["--child", "show"], ["--child", "test"]):
        worker()
    elif sys.argv[1:] in ([], ["--show"]):
        main(bool(sys.argv[1:]))
    else:
        raise SystemExit("Usage: game_lab.py [--show]")
