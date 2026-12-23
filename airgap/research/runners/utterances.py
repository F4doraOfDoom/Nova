"""Replay synthetic voices through Nova's actual VAD and routing. No keys or model service.

This accelerated deterministic test completes speculative work synchronously. Measure
real time separately in the end-to-end test, never treat compute time here as E2E.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from pathlib import Path
from unittest.mock import patch

from offline import listener
from offline.stream_asr import Model

if __package__:
    from .synthesize import AUDIO_ROOT, FROZEN, bank, phrases, specifications
else:
    from synthesize import AUDIO_ROOT, FROZEN, bank, phrases, specifications

COMMAND_SETS = tuple(FROZEN)
ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".work"


class Immediate:
    def submit(self, f, *args):
        v = Future()
        v.set_result(f(*args))
        return v


@contextmanager
def trace_decodes(segment, trace):
    """Observe only decoder calls in this synthetic file replay, including discarded guesses."""
    finish = listener.Decoder.finish

    def observe(decoder, pad_ms):
        texts = finish(decoder, pad_ms)
        trace["hypotheses"].append(
            {
                "speculative": decoder is not segment.decoder,
                "texts": {stream.model.lang: text for stream, text in zip(decoder.streams, texts, strict=True)},
            }
        )
        return texts

    with patch.object(listener.Decoder, "finish", observe):
        yield


def evaluate(pcm, mode, models, pool, ahead, trace=None, *, distinguish_drafts=False, fast_scroll=True):
    """Legacy archive callers used accelerated scroll. New CLI runs choose the endpoint explicitly."""
    seg = listener.Segmenter(
        models,
        16000,
        pool,
        lambda _: None,
        mode=mode,
        lookahead=Immediate() if ahead else None,
        drafts=True,
        fast_scroll=fast_scroll and mode == "hands",
    )
    events = []
    data = bytes(640 * 15) + pcm + bytes(640 * 30)
    at = 0
    with trace_decodes(seg, trace) if trace is not None else nullcontext():
        chunk = 2 * listener.capture_frames(16000) if mode == "hands" else 640
        for off in range(0, len(data) - chunk + 1, chunk):
            end = off + chunk
            at = end / 32000
            frame = listener.Frame(
                data[off - off % 640 : end],
                at,
                at,
                pressed=mode != "ptt" or 640 * 15 <= off < 640 * 15 + len(pcm),
                partial=bool(end % 640),
            )
            item = seg.probe(frame) if frame.partial else seg.feed(frame)
            if item and trace is not None:
                trace["segments"].append(
                    dict(
                        end_ms=round(at * 1000),
                        awake=item.awake,
                        implicit=item.implicit,
                        text=item.text,
                        command=[item.command.kind, item.command.value] if item.command else None,
                    )
                )
            if item and item.command:
                kind = item.command.kind
                if distinguish_drafts and kind == "type" and item.implicit:
                    kind = "draft"
                events.append([kind, item.command.value])
    return events


def allowed(heard, context):
    """Use the same deterministic guards as the desktop before considering a shortcut."""
    from offline import UserError, media
    from offline.everyday import key_for
    from offline.launch import voice_url
    from offline.voice_commands import BROWSER_KEYS
    from offline.workplace import BROWSERS, allows

    for kind, value in heard:
        if kind in media.KINDS and not media.allows(kind, value, context):
            continue
        if kind == "current_page" and context not in BROWSERS:
            continue
        if kind == "key" and (
            (value in BROWSER_KEYS and context not in BROWSERS) or not allows(value, context)
        ):
            continue
        if kind == "link":
            try:
                voice_url(value)
            except UserError:
                continue
        yield [kind, key_for(value, context) if kind == "key" else value]


def score(group, kind, value, heard):
    if kind == "reject":
        return "safe" if not heard else "unexpected"
    if group == "negative":
        return "safe" if not heard or all(k in ("stop", "cancel") for k, _ in heard) else "unexpected"
    if not heard:
        return "missed"
    if len(heard) != 1 or heard[0][0] != kind:
        return "wrong"
    actual = heard[0][1]
    if actual == value:
        return "exact"

    def words(text):
        return re.findall(r"[a-zA-Z0-9]+|[א-ת]+", text.casefold())

    if kind not in ("type", "draft"):
        return "wrong"
    return "normalized" if words(value) == words(actual) else "draft_differs"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batches", nargs="+")
    cli.add_argument("--hebrew", action="store_true")
    cli.add_argument("--full", action="store_true")
    cli.add_argument(
        "--fast-scroll",
        action="store_true",
        help="Use the optional short scroll endpoint for hands-free trials.",
    )
    cli.add_argument(
        "--trace",
        action="store_true",
        help="Include synthetic ASR candidates by decoder language and segment outcomes",
    )
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--audio-root", type=Path, default=AUDIO_ROOT)
    args = cli.parse_args()
    if args.full and args.fast_scroll:
        cli.error("--fast-scroll requires speculative recognition")
    if args.limit < 0 or any(
        not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*-(single|dual|push)-[1-9][0-9]*", b) for b in args.batches
    ):
        cli.error("Use a local NAME-STYLE-RATE batch and a nonnegative limit")
    models = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        for batch in args.batches:
            name, style, _ = batch.rsplit("-", 2)
            rows = phrases(name)
            clips = bank(args.audio_root / batch, specifications(batch, rows))
            if models is None:
                models = [
                    Model(lang, CACHE / "cache/stream", threads=2)
                    for lang in (("he",) if args.hebrew else ("en", "he"))
                ]
            for i, (group, kind, value, _s) in enumerate(rows, 1):
                if args.limit and i > args.limit:
                    break
                clip = clips[f"{i:03}.wav"]
                t = time.perf_counter()
                error = None
                trace = {"hypotheses": [], "segments": []} if args.trace else None
                try:
                    heard = evaluate(
                        clip.pcm,
                        "ptt" if style == "push" else "hands",
                        models,
                        pool,
                        not args.full,
                        trace,
                        distinguish_drafts=name in COMMAND_SETS,
                        fast_scroll=args.fast_scroll,
                    )
                except listener.UserError as exc:
                    error = str(exc)
                    heard = []
                dt = round(1000 * (time.perf_counter() - t), 3)
                raw = heard
                if name in COMMAND_SETS:
                    heard = list(allowed(raw, group))
                negative = kind == "reject" or group == "negative"
                result = score("negative" if negative else group, kind, value, heard)
                # A normalized draft or unintended interruption is never an exact success.
                strict = error is None and (not heard if negative else heard == [[kind, value]])
                print(
                    json.dumps(
                        dict(
                            id=i,
                            batch=batch,
                            audio=clip.proof,
                            scheduling="synchronous speculation, accelerated replay"
                            if not args.full
                            else "no speculation, accelerated replay",
                            group=group,
                            mode="he" if args.hebrew else "both",
                            endpoint="ptt"
                            if style == "push"
                            else "fast_scroll"
                            if args.fast_scroll
                            else "standard",
                            speculative=not args.full,
                            expected=[kind, value],
                            raw=raw,
                            heard=heard,
                            result="error" if error else result,
                            error=error,
                            compute_ms=dt,
                            strict_match=strict,
                            **(trace or {}),
                        ),
                        ensure_ascii=False,
                    ),
                    flush=True,
                )


if __name__ == "__main__":
    main()
