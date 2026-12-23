import argparse
import json
import math
import os
import socket
import statistics
import subprocess
import time
import urllib.error
import urllib.request

from paths import REQUESTS_SHA, fixtures, local_http, output, pinned_text, provenance, verify
from paths import cache as base

spec, tests = pinned_text(fixtures / "requests.pydata", REQUESTS_SHA).strip().split("\n\n")
spec = [r.split("|") for r in spec.splitlines()]
tests = [r.split("|") for r in tests.splitlines()]
labels = "".join(row[0] for row in spec)
criteria = {r[0]: r[1] for r in spec}
system = (
    "Choose exactly one letter A through P matching the user request. Unsupported, ambiguous, negated or multiple actions = A. Reply with only the letter.\n"
    + "\n".join(f"{i}: {en} / {he}" for i, en, he in spec)
)
samples = [("warm", "C", "scroll up")] + [
    (lang[0], row[0], row[j]) for j, lang in enumerate(["english", "hebrew"], 1) for row in tests
]


def score(name, fn, *, threads):
    out = []
    path = output(name + ".jsonl")
    with path.open("w", encoding="utf-8", newline="\n") as f:
        for trial, (lang, expected, question) in enumerate(samples, 1):
            begin = time.perf_counter_ns()
            result, info = fn(question)
            ms = (time.perf_counter_ns() - begin) / 1e6
            d = dict(lang=lang, want=expected, got=result, ms=round(ms, 3), detail=info, ok=result == expected)
            d.update(trial=trial, **provenance(name, question, REQUESTS_SHA, threads))
            out.append(d)
            print(json.dumps(d, ensure_ascii=False), file=f, flush=True)
    print(name, "warm", out[0]["ms"], out[0]["got"], flush=True)
    for lang in ["e", "h"]:
        v = [r for r in out if r["lang"] == lang]
        t = sorted(r["ms"] for r in v)
        print(
            lang,
            "correct",
            sum(r["ok"] for r in v),
            "of",
            len(v),
            "valid",
            sum(r["ok"] for r in v if r["want"] != "A"),
            "of 15, reject",
            sum(r["ok"] for r in v if r["want"] == "A"),
            "of 9, ms",
            t[0],
            statistics.median(t),
            t[math.ceil(len(t) * 0.95) - 1],
            t[-1],
            flush=True,
        )


def run(name):
    verify(name)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    file = base / (name + ".gguf")
    from paths import engine

    exe = engine()
    threads = {"decode": 4, "batch": 4}
    cmd = [
        str(exe),
        "-m",
        str(file),
        "-c",
        "2048",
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
        str(threads["decode"]),
        "-tb",
        str(threads["batch"]),
        "--device",
        "none",
        "-ngl",
        "0",
    ]
    if name != "lg":
        cmd += ["--reasoning", "off", "--temp", "0"]
    baseurl = f"http://127.0.0.1:{port}"
    http = local_http()
    with (
        output(name + ".log").open("wb") as f,
        subprocess.Popen(
            cmd,
            env={k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR") if k in os.environ},
            stdout=f,
            stderr=subprocess.STDOUT,
        ) as proc,
    ):
        try:
            for _ in range(320):
                if proc.poll() is not None:
                    raise RuntimeError("exited early")
                try:
                    if http.open(baseurl + "/health", timeout=1).status == 200:
                        break
                except Exception:
                    time.sleep(0.2)
            else:
                raise RuntimeError("startup")

            def call(question):
                if name == "lg":
                    uri = "/v1/systemone"
                    cfg = dict(
                        state=question,
                        questions={
                            "route": dict(
                                type="choice",
                                instructions="Which single action is requested? Choose A if unsupported, denied or more than one.",
                                criteria=criteria,
                            )
                        },
                    )
                else:
                    uri = "/v1/chat/completions"
                    cfg = dict(
                        model=name,
                        messages=[dict(role="system", content=system), dict(role="user", content=question)],
                        max_tokens=1,
                        temperature=0,
                        cache_prompt=True,
                        grammar="root ::= [A-P]",
                        chat_template_kwargs={"enable_thinking": False},
                    )
                try:
                    r = json.load(
                        http.open(
                            urllib.request.Request(
                                baseurl + uri, json.dumps(cfg).encode(), {"Content-Type": "application/json"}
                            ),
                            timeout=20,
                        )
                    )
                except urllib.error.HTTPError as e:
                    print(e.read()[:200])
                    raise
                if name == "lg":
                    ans = r["answers"]["route"]
                    return ans["choice"], ans["confidence"]
                return r["choices"][0]["message"]["content"].strip(), r.get("timings", {}).get("prompt_n")

            score(name, call, threads=threads)
        finally:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+", choices=("q3", "q17", "q35", "lg"))
    for name in parser.parse_args().models:
        run(name)
