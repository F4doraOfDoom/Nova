import os
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import vizdoom as v


def game(seed):
    g = v.DoomGame()
    g.load_config(str(Path(v.scenarios_path) / "basic.cfg"))
    g.set_window_visible(False)
    g.set_sound_enabled(False)
    g.set_screen_format(v.ScreenFormat.RGB24)
    g.set_seed(seed)
    g.set_labels_buffer_enabled(False)
    g.set_render_weapon(False)
    g.init()
    return g


def train(g):
    frames = []
    for _i in range(11):
        g.new_episode()
        frames.append(g.get_state().screen_buffer.copy())
    data = np.stack(frames)[:, 87:155, :, :]
    unique = (data != np.median(data, axis=0)).any(3)
    print("vary", unique.sum((1, 2)), flush=True)
    codes = code(data)
    pos = np.bincount(codes[unique], minlength=32768)
    neg = np.bincount(codes[~unique], minlength=32768)
    keep = (pos > 1) & (pos * 3 > neg)
    print("kept", keep.sum(), np.sort(pos[keep])[-10:], flush=True)
    return keep


def code(image):
    r, g, b = np.moveaxis(image.astype(np.uint16), -1, 0)
    return (r >> 3) * 1024 + (g >> 3) * 32 + (b >> 3)


def decide(img, bg):
    h, w = img.shape[:2]
    roi = slice(h // 3, 2 * h // 3)
    changed = bg[code(img[roi])].sum(0)
    mask = changed.clip(0, 32)
    peak = np.convolve(mask, np.ones(20), mode="same")
    if peak.max() < 12:
        return None
    return float(np.flatnonzero(peak >= 0.94 * peak.max()).mean()) - w / 2


def run(n=100, seed=471):
    old = os.getcwd()
    with tempfile.TemporaryDirectory(dir=".") as new:
        os.chdir(new)
        g = game(seed)
        try:
            bg = train(g)
            results = []
            speed = []
            loop = []
            for _i in range(n):
                g.new_episode()
                last = None
                cooldown = 0
                fire = 0
                for j in range(300):
                    t = time.perf_counter_ns()
                    image = g.get_state().screen_buffer
                    delta = decide(image, bg)
                    if delta is None:
                        action = [False, False, False]
                    else:
                        velocity = 0 if last is None else delta - last
                        planned = delta + velocity * 6
                        last = delta
                        shoot = abs(delta) < 7 and cooldown <= 0
                        brake = abs(delta) < 5 and abs(velocity) < 0.8
                        action = [
                            bool(not brake and planned < -1),
                            bool(not brake and planned > 1),
                            bool(shoot),
                        ]
                        if shoot:
                            cooldown = 16
                            fire += 1
                    if j > 296:
                        print(j, delta, action, flush=True)
                    cooldown -= 1
                    speed.append((time.perf_counter_ns() - t) / 1e6)
                    g.make_action(action, 1)
                    loop.append((time.perf_counter_ns() - t) / 1e6)
                    if g.is_episode_finished():
                        break
                results.append((g.get_total_reward(), j + 1, fire))
            print(
                "count",
                n,
                "positive",
                sum(r[0] > 0 for r in results),
                "mean",
                np.mean(results, axis=0),
                "min",
                min(results),
                "max",
                max(results),
                "examples",
                results[:7],
                flush=True,
            )
            print(
                "steps",
                len(speed),
                "sense",
                np.percentile(speed, [0, 50, 95, 100]),
                "loop",
                np.percentile(loop, [0, 50, 95, 100]),
            )
        finally:
            g.close()
            os.chdir(old)


if __name__ == "__main__":
    run(int(sys.argv[1]), int(sys.argv[2]))
