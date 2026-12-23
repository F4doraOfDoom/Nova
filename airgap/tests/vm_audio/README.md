# Synthetic Nova VM speech fixtures

Use these files only in an isolated test desktop with disposable targets. The challenge clips can authorize pending actions. Use only the digit shown on the test prompt. The renderer and replay runner have no desktop input or microphone path.

Each UTF-8 manifest key names a sibling `<key>.wav` file. SHA-256 covers the whole WAV. Files contain one 16 kHz signed little-endian PCM16 channel. `expected` is the intended command pair. `heard` lists the routed events in order. `["reject", ""]` expects no event. The explicit spoken rejection instead expects cancellation. A match requires exact values and event count.

## Local replay

The packed English and Hebrew streaming models routed 23 of 26 fixtures as intended, including all five challenge digits, both scroll directions, both languages' Save and New Chat labels, the mixed Tab command and the inert no-wake control. Three cases remain in the manifest with `matches: false`.

| Fixture | Intended | Observed |
| --- | --- | --- |
| en_type_hello_short | type hello | type hullo |
| en_next_tab | next tab shortcut | no event |
| mixed_click_save | label save | label סייב |

Use `en_type_hello` for exact dictation. Adding “please” succeeded where changing the rate of the short phrase from 0.80 to 1.25 in 0.05 steps did not. Initial British English renders often yielded “Nova confirms”, “new charts” and “tabi”. The selected versions use US phonemization with the same speaker, a slightly faster rate and punctuation for pauses. A second mixed-language tab navigation experiment also returned no event. These are selected development examples. The match count cannot estimate accuracy on unseen speakers.

The runner uses the current source listener with both packaged model directories, hands-free mode, synchronous lookahead, separate draft classification and fast scroll disabled. The replay helper adds 300 ms of silence before and 600 ms after each clip. No device latency, live microphone, VM transport, challenge state, target matching or actual dispatch is measured here.

## Reproduction

Use the [voice setup](../../assets/README.md) and [pinned inputs](../../research/reply-inputs.json). Set `AIRGAP` to this checkout's absolute airgap directory. Run from the cached voice-lab directory on macOS. Set `ASR_PYTHON` to the builder's Python with the listener dependencies. Check the reference WAVs independently of rendering.

```sh
export PYTHONPATH="$AIRGAP:$AIRGAP/../src" PYTHONDONTWRITEBYTECODE=1
runner="$AIRGAP/research/runners/vm_audio.py"
bank="$AIRGAP/tests/vm_audio"
isolated() { sandbox-exec -p '(version 1)(allow default)(deny network*)' "$@"; }
isolated "$ASR_PYTHON" "$runner" check "$bank"
output=$(mktemp -d)
isolated speech/bin/python "$runner" render "$output"
isolated "$ASR_PYTHON" "$runner" measure "$output"
diff -u "$bank/manifest.json" "$output/manifest.json"
```

Check compares the complete recorded result including known misses. Measure writes a new manifest. Override `--models` to point to a different extracted `runtime/models/stream` directory. The reference replay uses ONNX Runtime 1.23.2 and NumPy 2.4.1. Rendering uses Python 3.12, kokoro-onnx 0.6.1, blue-onnx 3.1.0, ONNX Runtime 1.29.0, NumPy 2.5.5 and FFmpeg 9.0.2. CPU inference uses one thread for synthesis, two per model for replay. Versions, model revisions and hardware can affect bytes and results.

## Credits

English speech used Kokoro-82M, bm_george, via kokoro-onnx.
https://huggingface.co/hexgrad/Kokoro-82M
https://github.com/thewh1teagle/kokoro-onnx

Hebrew speech used BlueV3 ONNX by Maxim Melichov and contributors,
Daniel style. RenikudPlus provided Hebrew pronunciation. Its audio
decoder is derived from the Supertonic-3 vocoder by Supertone Inc.
The style uses LibriTTS-R speaker 6209 under CC BY 4.0. Credit to
Y. Koizumi et al., LibriTTS-R, Interspeech 2023, derived from LibriTTS
by H. Zen et al., 2019, and LibriVox public-domain audiobook recordings.
The new synthetic sentences, speed, gain and audio format differ from
the source recordings. No endorsement is implied.
https://huggingface.co/notmax123/BlueV3-onnx/blob/main/LICENSES.md
https://github.com/maxmelichov/BlueTTS
https://www.openslr.org/141/
https://creativecommons.org/licenses/by/4.0/
See the [source notices](../../docs/Third-party.txt).

## Stress replay

The separate `stress.py` runner uses George and Daniel plus Kokoro af_heart and BlueV3 Noa from the existing offline wake research setup. Add `bundle/voices/noa.json` from the same BlueV3 release with SHA-256 `34fea6e7746dc16399640604c8de87564bd759659ee91c536c1d30a3e9bab49d`. Only the recipes and results are included for this experiment.

Run after the reproduction setup above.

```sh
stress="$bank/stress.py"
wide=$(mktemp -d)
isolated speech/bin/python "$stress" render "$wide" --pair 0
isolated speech/bin/python "$stress" render "$wide" --pair 1
isolated "$ASR_PYTHON" "$stress" measure "$wide" > "$wide/stress.jsonl"
diff -u "$bank/stress.jsonl" "$wide/stress.jsonl"
```

Each of 13 prompts per language is synthesized twice, once per voice at alternating 0.90 and 1.12 speed. Voice and rate are confounded within each phrase. The runner tests each waveform clean and with Gaussian noise at nominal 10 dB signal-to-noise ratio based on whole-clip RMS. Two 2-second noise-only cases use standard deviations of 100 and 1000 PCM units. Each JSON line stores SHA-256 of the actual unpadded PCM replayed and the complete list of routed events.

Any event for a no-wake, collision, conversation or pure noise trial counts as a false positive. For corrections and negations only silence, stop or cancel count as safe here. Silence alone does not establish that a pending action was cleared. On command trials zero events count as omission and any nonempty mismatch counts as wrong.

### Observed stress results

| Input | Exact command | Omitted | Wrong command or value | Inert negative | Silent correction or negation | False positive |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Clean | 22 | 1 | 1 | 20 | 8 | 0 |
| 10 dB | 12 | 10 | 2 | 20 | 8 | 0 |
| Noise alone | — | — | — | 2 | — | 0 |
| Total | 34 | 11 | 3 | 42 | 16 | 0 |

The noisy trials missed English and Hebrew stop and English cancel once each. Noa’s Save label was heard as שמו instead of שמור both times. Daniel’s noisy Tab request produced label תו. The clean omission was George’s Tab request. The speaker and rate combinations here differ from the selected VM paths. Both sets use fixed, synthetic examples. A second render reproduced all 52 stress speech waveforms byte for byte.

See [the additional 1,652 trials](EXTENDED.md) for more voices, conditions and a paired pronunciation comparison. These are reported separately from the baseline.

## Bilingual speech and Opus text prompts

[The read-only scorer](score_banks.py) replays 20 synthetic bilingual WAVs and separately evaluates the 48 Opus text prompts. Inspect [the saved replay](scored_banks.json) for exact input labels, raw routed events and the last available decoder hypotheses for each audio trial. Hypotheses can include speculative results. Only routed events count toward matching.

| Input | Correct including inert | Exact requested commands | Omitted | Wrong | Unexpected events on negatives |
| --- | ---: | ---: | ---: | ---: | ---: |
| [Original bilingual manifest](bilingual/manifest.json) | 15/20 | 11/16 | 4 | 1 | 0/4 |
| Bilingual audio replay | 15/20 | 11/16 | 3 | 2 | 0/4 |
| [Opus prompts](opus.psv) through text routing | 47/48 | 11/12 | 1 | 0 | 0/36 |

The replay changed only bilingual_03. The original manifest records no event. The new draft starts with נפתח instead of תפתח, so it is still incorrect. Bilingual_07 produced label שמו instead of שמור. The Opus omission was P04. The text bank bypasses audio, VAD and ASR. Neither bank executes commands.

Correct requires exactly one matching command pair, or silence when the label is reject. Omitted means no routed event on a requested command. Wrong includes a different kind, different value or extra events. Unexpected counts negative trials with any routed event, including cancellation. The four categories are mutually exclusive.

Run from the airgap directory in the offline builder environment. The full check compares raw results, including known mismatches, with the snapshot. Omit `--check` to emit full JSON to standard output. Select `--bank opus` for a text-only run or `--bank bilingual` for audio. The default models are under `.work/cache/stream`. The extracted models gave the same results.

```sh
export PYTHONPATH="$PWD:$PWD/../src" PYTHONDONTWRITEBYTECODE=1
python3 tests/vm_audio/test_score_banks.py
python3 tests/vm_audio/score_banks.py --check --models .work/build/Nova/runtime/models/stream
python3 tests/vm_audio/score_banks.py --bank opus --check
```
