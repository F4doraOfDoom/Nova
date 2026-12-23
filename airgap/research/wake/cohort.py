"""Three immutable synthetic input lists. No personal audio or remote dependencies."""

import hashlib
import json
from pathlib import Path

LOCK = {
    "main": "df9722eb7a5f32f4313ddc2b4a4010b6b322464b158c3ffb7f5f2e96d9c13049",
    "ipa": "192ef85c70dceabd33990a4f1157e5e39000cab452a2c042eff108ec3f8e740b",
    "wording": "dadaf64e1b0846a1c26b0bf6a9e7b8f145c909720a81ea3eee1831142862bb0e",
}


def cases(name):
    data = Path(__file__).with_name(name + ".jsonl").read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(data).hexdigest() != LOCK[name]:
        raise ValueError("Unexpected manifest digest")
    return [json.loads(line) for line in data.splitlines()]
