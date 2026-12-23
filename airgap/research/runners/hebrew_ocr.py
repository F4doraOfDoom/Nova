"""Compare candidates against the same text boxes. Run offline, from airgap/ with the verified research cache."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

import onnxruntime as ort
from paths import app as ROOT

from offline.sight import Reader  # noqa: E402


def main():

    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(ROOT / "tests"))
    import visual_workday as ui

    ui.RUNTIME = ROOT / ".work/cache/fonts"
    ort.disable_telemetry_events()
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 3
    opts.inter_op_num_threads = 1
    opts.log_severity_level = 3
    for key in ("inter", "intra"):
        opts.add_session_config_entry("session." + key + "_op.allow_spinning", "0")

    net = Reader(ROOT / ".work/cache/local", include_hebrew=False)
    letters = [""] + (args.path / "charset_v2f.txt").read_text(encoding="utf-8").splitlines() + [" "]
    for path in ("mobile-word/rec.onnx", "server-svtrv2/ctc.int8.onnx"):
        try:
            net.rec = ort.InferenceSession(str(args.path / path), opts, providers=["CPUExecutionProvider"])
        except Exception as exc:
            print(
                json.dumps(
                    dict(
                        model=path,
                        load_error=type(exc).__name__,
                        node="Conv.0_quant" if "Conv.0_quant" in str(exc) else None,
                    )
                )
            )
            continue
        net.letters = letters
        print(
            json.dumps(
                dict(
                    model=path,
                    input=[(i.name, i.shape) for i in net.rec.get_inputs()],
                    output=[i.shape for i in net.rec.get_outputs()],
                )
            ),
            flush=True,
        )
        for batch, _app, s, probes in ui.scenes():
            if "workspace" not in batch:
                continue
            needle = next(p.query for p in probes if p.name == "hebrew-glyphs")
            left, top, right, bottom = s.boxes["native"]
            start = time.perf_counter()
            boxes = net.detect_all(s.image, 512)
            after = time.perf_counter()
            targets = []
            for text, conf, box in net.read(s.image, boxes):
                x, y = box.center
                if left <= x < right and top <= y < bottom:
                    targets.append([text, round(float(conf), 4)])
            end = time.perf_counter()
            print(
                json.dumps(
                    dict(
                        batch=batch,
                        model=path,
                        query=needle,
                        targets=targets,
                        n=len(boxes),
                        detect_ms=round((after - start) * 1000, 3),
                        rec_ms=round((end - after) * 1000, 3),
                    ),
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
