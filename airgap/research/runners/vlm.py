"""CPU-only, fixed point-output tests with a fresh image pass for each case."""

import argparse
import base64
import io
import json
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request

from measure import run
from paths import cache as base
from paths import local_http, output, verify


def evaluate(name):
    assets = verify(name)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    if name == "q35":
        file = base / "q35.gguf"
        mm = base / "q35-vision.gguf"
    else:
        (file,) = [p for p in assets if "mmproj" not in p.name]
        (mm,) = [p for p in assets if "mmproj" in p.name]
    from paths import engine

    exe = engine()
    cmd = [
        str(exe),
        "-m",
        str(file),
        "--mmproj",
        str(mm),
        "-c",
        "4096",
        "--offline",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-np",
        "1",
        "--no-webui",
        "--no-agent",
        "--cors-origins",
        "localhost",
        "--alias",
        name,
        "--seed",
        "42",
        "-t",
        "4",
        "-tb",
        "4",
        "--device",
        "none",
        "-ngl",
        "0",
        "--no-mmproj-offload",
        "--temp",
        "0",
        "--reasoning",
        "off",
        "--cache-ram",
        "0",
        "--no-cache-prompt",
    ]
    baseurl = f"http://127.0.0.1:{port}"
    http = local_http()
    with (
        output(name + "-engine.log").open("wb") as f,
        subprocess.Popen(
            cmd,
            env={k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR") if k in os.environ},
            stdout=f,
            stderr=subprocess.STDOUT,
        ) as proc,
    ):
        try:
            for _ in range(420):
                if proc.poll() is not None:
                    raise RuntimeError("exited early")
                try:
                    if http.open(baseurl + "/health", timeout=1).status == 200:
                        break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("startup")

            def call(image, q):
                b = io.BytesIO()
                image.save(b, format="PNG", compress_level=1)
                data = "data:image/png;base64," + base64.b64encode(b.getvalue()).decode()
                prompt = f'Point to the center of the "{q}" control in this screenshot. Return [x,y], each in 0 to 1000 from top left, or NONE if it is missing. Return only the point or NONE.'
                content = [{"type": "image_url", "image_url": {"url": data}}, {"type": "text", "text": prompt}]
                cfg = dict(
                    model=name,
                    messages=[dict(role="user", content=content)],
                    max_tokens=12,
                    temperature=0,
                    cache_prompt=False,
                    grammar='root ::= "NONE" | "[" number "," number "]"\nnumber ::= [0-9] [0-9]? [0-9]?',
                    chat_template_kwargs={"enable_thinking": False},
                )
                try:
                    r = json.load(
                        http.open(
                            urllib.request.Request(
                                baseurl + "/v1/chat/completions",
                                json.dumps(cfg).encode(),
                                {"Content-Type": "application/json"},
                            ),
                            timeout=120,
                        )
                    )
                except urllib.error.HTTPError as e:
                    print(e.read()[:240])
                    raise
                answer = r["choices"][0]["message"]["content"].strip()
                result = None if answer == "NONE" else [int(n) / 1000 for n in re.findall(r"\d+", answer)]
                if result is not None and len(result) != 2:
                    result = []
                return result, [answer[:30], r.get("timings", {}).get("prompt_n")]

            run(name, call)
        finally:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+", choices=("q35", "mai", "smol", "visp"))
    for name in parser.parse_args().models:
        evaluate(name)
