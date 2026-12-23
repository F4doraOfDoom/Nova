# Check a saved Windows trial

Use the same trusted bench revision and pinned synthetic WAVs. Keep the original private `run-<16 lowercase hexadecimal digits>` directory intact. Set `TRIAL` to that directory and `PIN` to the expected Nova ZIP SHA-256 obtained independently. From `airgap/tests/windows_vm` run the following with Python 3.11 or newer.

```sh
python3 -B audit.py "$TRIAL" --sha256 "$PIN"
```

The checker reads local files only. It needs no running VM, microphone, model, network or image library. It prints one JSON summary on success and exits nonzero for missing, changed or inconsistent evidence. Python callers can use `audit.verify(Path(folder), pin)` with a lowercase digest and handle `ValueError` or `RuntimeError`.

The controller stages `pending.json` after closing the trace. A proposed pass must survive the audit before the controller atomically renames the file to `result.json`. A pending file alone cannot establish success. A published result can also record failure. The [bench](BENCH.md) independently rechecks a reported pass against its requested trial and records cleanup and latency separately.

## Reading a result

Check the scenario, release digest, boot UUID, accelerator, emulation setting and optional matrix against the intended trial. The case count includes spoken Stop. A command and its spoken reply can involve multiple clips in one case.

| Scenario | Cases | Coverage |
| --- | ---: | --- |
| smoke | 2 | English scroll down and Stop |
| scroll | 4 | Scroll down, no wake word, Hebrew scroll up and Stop |
| edit | 6 | Cancel Tab, type in English, approve mixed-language Tab, type in Hebrew, reject approval after a same-window focus change, Stop |
| refusals | 6 | Wrong digit, previous digit, expiry during echo, replay of the expired code, Hebrew cancellation, Stop during review |
| buttons | 4 | Cancel a click, approve Hebrew Save and English New Chat, Stop |
| full | 17 | Scroll, edit, refusals and buttons, ending with one Stop during review |

`passed` means the recorded desktop cases met the functional evidence checks and the optional [recognition matrix](MATRIX.md) had zero regressions. A matrix status of `known_misses` means some clips failed in an explicitly expected way. Keep those misses in any report. A null matrix means this run included no accelerated replay.

## What the evidence must show

- **Identity and order.** The directory nonce, release pin, verifier hashes, trace digest, boot identity, startup sequence and complete case schedule must agree. Matrix runs also need the original `matrix.jsonl` digest and a reconstructed per-case score and summary.
- **Speech and prompts.** Check each WAV against its pinned digest and virtual capture counters. Live English and Hebrew Stop and Cancel use [trimmed derivatives](../vm_audio/live.json). Replay uses the originals. Review requires a fresh prompt with the expected action, target and digit, plus audible virtual speaker output. Speaker frame counts cannot identify the words spoken.
- **Effects.** Match the foreground window and controls, raw input records, focus, scroll direction, text and click counters. A refusal requires explicit feedback and no action. In the changed-target case the fixture deliberately moves focus between two fields in the same window after typing review. The subsequent confirmation must leave both fields untouched. A cancelled Tab must leave focus unchanged.
- **Expiry and Stop.** The expiry test must deliver audible [speaker echo](audio/README.md#optional-echo-during-the-expiry-test) to virtual microphone reads without dropping frames. Check explicit expiry and rejection of the replayed digit. Stop must leave the practice targets untouched, including when a review is pending. Require a visible return to the main window, disabled virtual input and a stationary microphone byte counter while the launcher is still alive, then clean exit.
- **Screenshots.** Required frames and optional movie frames must have consecutive names and matching hashes. The checker validates PNG chunks, checksums, dimensions and decompressed rows. It accepts non-interlaced 8-bit RGB or RGBA screendumps up to 32 million pixels. Per-file limits are 64 MiB for frames and JSONL and 128 KiB for a JSON record.
- **Visible changes.** [Pixel checks](pixels.py) compare desktop milestones and the practice window's measured screen regions. Scrolling, typed text and clicked button counters need convincing repaints. Caret blink alone cannot establish typing. The no-wake case checks for unchanged regions with a small caret allowance. Movie samples do not substitute for required evidence.

## Check the 500 ms target separately

The [timing report](BENCH.md#measure-visible-feedback) uses the same host `CLOCK_MONOTONIC` for the bridge and controller. Start just before the virtual HDA block containing the last audible millisecond is delivered. End at the first independently verified QMP screenshot of the expected visible response. This gives a conservative upper bound that includes capture overhead. Do not time from clip start, playback completion, a guest log line or a movie frame.

Check each direct effect, request-to-review prompt and post-confirmation effect against **strictly under 500 ms**. Spoken approval deliberately waits for 760 ms of quiet to permit withdrawal. This delay counts. Always report the original request through the approved effect as well, including the wait and spoken reply. The strict check includes that human-inclusive total. Report it separately alongside latency for each stage.

Use `bench.py --require-latency` with the [normal bench arguments](BENCH.md#measure-visible-feedback) to fail on missing or ineligible evidence or any gated interval of 500 ms or longer. TCG, icount, `--emulated` and unverified backends are unscored. A successful standalone evidence audit does not enforce this performance requirement.

## Limits

These files are unsigned. A coordinated rewrite can fabricate a consistent run. Retain the originals and record the trace digest separately. The checker compares recorded release and extracted-file hashes and cannot reconstruct the ZIP or CD from the trial folder. Keep the original media checks.

Inspect the images for rendering quality. Pixel changes cannot establish text meaning. Input evidence covers the practice window's own queue. The audit cannot establish physical microphone or display latency, internal-model quality, the actual host accelerator from files alone or host VM shutdown.

Run `python3 -B -m unittest test_audit test_pixels` for offline checks with synthetic guest responses, images and counters. The tests also alter saved evidence and recompute hashes to exercise semantic rejection.
