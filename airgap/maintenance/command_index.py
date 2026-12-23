"""Build/verify Nova's command vectors offline. Run from airgap with python -m maintenance.command_index."""

import argparse
import hashlib
from pathlib import Path

from offline.matching import SAMPLES, Matcher, clean, signature


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--write", action="store_true", help="Replace assets/commands.bin after checking model hashes"
    )
    cli.add_argument(
        "--parity",
        action="store_true",
        help="Also compare with the upstream tokenizer using the maintenance-only tokenizers package",
    )
    cli.add_argument("--root", type=Path, default=Path(".work/cache/local"))
    args = cli.parse_args()
    m = Matcher(args.root, build=True)
    if args.parity:
        from tokenizers import Tokenizer

        tk = Tokenizer.from_file(str(args.root / "tokenizer.json"))
        for i, (_, phrase) in enumerate(SAMPLES):
            s = clean(phrase)
            if tk.encode("query: " + s).ids != m.tokenizer.encode(s):
                raise ValueError(f"Unigram segmentation differs in sample {i}")
    data = signature() + m.vectors.astype("<f4").tobytes()
    output = Path(__file__).resolve().parents[1] / "assets/commands.bin"
    if args.write:
        output.write_bytes(data)
    else:
        import numpy as np

        reference = output.read_bytes()
        if (
            reference[:32] != signature()
            or len(reference) != len(data)
            or not np.allclose(
                np.frombuffer(reference[32:], "<f4"), m.vectors.reshape(-1), atol=1e-5, rtol=1e-5
            )
        ):
            raise SystemExit(
                "The bundled command vectors have changed. Review the model, catalog, runtime and architecture."
            )
    print(len(SAMPLES), "vectors verified. Packaged SHA-256", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
