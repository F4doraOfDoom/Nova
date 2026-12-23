import argparse

import numpy as np
import onnxruntime as ort
from paths import cache as base
from paths import verify
from study import score, spec
from tokenizers import Tokenizer


def vectorize(file, threads):
    ort.disable_telemetry_events()
    t = Tokenizer.from_file(str(base / "tokenizer.json"))
    so = ort.SessionOptions()
    so.intra_op_num_threads = threads["intra_op"]
    so.inter_op_num_threads = threads["inter_op"]
    so.add_session_config_entry("session.intra_op.allow_spinning", "0")
    ses = ort.InferenceSession(str(base / file), sess_options=so, providers=["CPUExecutionProvider"])

    def enc(query):
        data = np.asarray([t.encode("query: " + query).ids], dtype=np.int64)
        inp = {"input_ids": data, "attention_mask": np.ones_like(data), "token_type_ids": np.zeros_like(data)}
        a = ses.run(None, {i.name: inp[i.name] for i in ses.get_inputs()})[0][0].mean(axis=0)
        return a / np.linalg.norm(a)

    return enc


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+", choices=("e5.onnx", "model_int8.onnx"))
    names = parser.parse_args().models
    verify("e5")
    if "model_int8.onnx" in names:
        verify("e5q")
    for file in names:
        threads = {"intra_op": 2, "inter_op": 1}
        enc = vectorize(file, threads)
        entries = [enc(v) for _, en, he in spec for v in (en, he)]
        index = np.stack(entries)

        def match(question, enc=enc, index=index):
            v = enc(question)
            out = (index @ v).reshape(-1, 2).max(axis=1)
            best, second = out.argsort()[-2:][::-1]
            return spec[best][0], [
                round(float(out[best]), 4),
                round(float(out[best] - out[second]), 4),
                spec[second][0],
            ]

        score(file, match, threads=threads)
