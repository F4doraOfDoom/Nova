import argparse
import re

import numpy as np
import onnxruntime as ort
from measure import run
from paths import cache as base
from paths import verify
from PIL import Image
from tokenizers import Tokenizer

ort.disable_telemetry_events()
opt = ort.SessionOptions()
opt.intra_op_num_threads = 4
opt.inter_op_num_threads = 1
opt.log_severity_level = 3
opt.add_session_config_entry("session.intra_op.allow_spinning", "0")


def session(dirname, key):
    return ort.InferenceSession(
        str(base / dirname / (key + ".onnx")),
        sess_options=opt,
        providers=["CPUExecutionProvider"],
    )


def px(im):
    x = np.asarray(im.resize((768, 768), Image.Resampling.BICUBIC), np.float32) / 255
    x -= np.array([0.485, 0.456, 0.406], np.float32)
    x /= np.array([0.229, 0.224, 0.225], np.float32)
    return np.ascontiguousarray(x.transpose(2, 0, 1)[None])


def pp(im, q):
    tok = np.array([t.encode(q).ids], dtype=np.int64)
    b, p, s = net.run(None, dict(pixel_values=px(im), input_ids=tok, attention_mask=np.ones_like(tok)))
    x, y, a, b = map(float, b[0])
    return ([x, y] if p[0] > 0.5 else None), [x, y, a, b, float(p[0]), int(s[0].argmax())]


def go(im, q):
    v = vis.run(None, dict(pixel_values=px(im)))[0]
    tok = np.array(
        [t.encode(f"Where is the {q} element? (Output the center coordinates of the target)").ids],
        dtype=np.int64,
    )
    e = enc.run(None, dict(input_ids=tok, image_features=v))[0]
    ids = [2, 0]
    for _ in range(10):
        val = dec.run(None, dict(decoder_input_ids=np.asarray([ids], np.int64), encoder_hidden_states=e))[0]
        ids.append(int(val[0, -1].argmax()))
        if ids[-1] == 2:
            break
    msg = "".join(f"<loc_{n - 50269}>" if 50269 <= n <= 51268 else t.id_to_token(n) or "" for n in ids)
    m = re.findall(r"<loc_(\d+)>", msg)
    return ([float(n) / 1000 for n in m[:2]] if len(m) == 2 else []), msg[:90]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+", choices=("pp", "go"))
    for name in parser.parse_args().models:
        if name == "pp":
            verify("pp", "flor")
            t = Tokenizer.from_file(str(base / "flor/tokenizer.json"))
            net = session("pp", "pinpoint_175m_v2_int8")
            run("pp", pp)
            del net
        if name == "go":
            verify("go")
            t = Tokenizer.from_file(str(base / "go/tokenizer.json"))
            vis = session("go", "vision_encoder_int8")
            enc = session("go", "encoder_model_int8")
            dec = session("go", "decoder_model_int8")
            run("go2", go)
