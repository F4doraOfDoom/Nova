import time

from paths import cache as base
from paths import fixtures
from PIL import Image

from offline.sight import Reader


def main():
    net = Reader(base / "ocrdata", include_hebrew=False)
    for limit in (640, 480, 800):
        for i in (0, 1, 2):
            im = Image.open(fixtures / "Screens" / f"panel{i}.png").convert("RGB")
            t = time.perf_counter()
            boxes = net.detect(im, limit)
            t2 = time.perf_counter()
            names = list(net.read(im, boxes))
            t3 = time.perf_counter()
            print(
                i,
                limit,
                len(boxes),
                round((t2 - t) * 1000, 1),
                round((t3 - t2) * 1000, 1),
                [
                    (a, round(b, 2))
                    for a, b, c in names
                    if c.top > im.size[1] * 0.8 or c.top < im.size[1] * 0.21
                ],
                flush=True,
            )


if __name__ == "__main__":
    main()
