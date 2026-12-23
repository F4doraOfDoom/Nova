from measure import run
from paths import cache as base

from offline.sight import Reader, UserError


def main():
    net = Reader(base / "ocrdata", include_hebrew=False)
    for limit in [640, 480, 512, 416, 384]:

        def query(im, q, limit=limit):
            try:
                x, y = net.find(im, q, limit=limit).center
                return [x / im.width, y / im.height], ""
            except UserError:
                return None, ""

        run("ocr" + str(limit), query)


if __name__ == "__main__":
    main()
