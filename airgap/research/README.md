# Nova model research

For English and Hebrew desktop control on a disconnected Windows PC, Nova uses local speech recognition, a command grammar and a small set of optional CPU models. A separate server can suggest actions and draft meeting notes. The search records, historical comparisons and packaging files answer different questions.

## What went into the build

| Task | Selected path | Practical boundary |
| --- | --- | --- |
| Desktop speech | [Streaming recognizers](../offline/stream_asr.py) use INT8 ONNX transducers from `csukuangfj/sherpa-onnx-streaming-zipformer-en-2023-06-21` and `thewh1teagle/zipformer2-66m-streaming-he`. | Desktop can run both decoders as the speaker talks. The [listener](../offline/listener.py) can decline conflicting interpretations. Mixed technical terms still need review. |
| Transcription | Quantized ONNX `onnx-community/whisper-small` handles recorded speech. The [meeting recorder](../offline/meeting_audio.py) offers English streaming, Hebrew streaming with English vocabulary rendering, or Whisper with a Hebrew hint. | The [Ivrit comparison](runners/ivrit.py) uses `ivrit-ai/whisper-large-v3-turbo-ct2` on the first 20 synthetic workplace prompts. This limited sample cannot establish an advantage for natural bilingual meetings. |
| Commands | [Direct parsing](../offline/voice_commands.py) handles known commands. Local suggestions use [intfloat/multilingual-e5-small](../offline/matching.py), the quantized `model_qint8_avx512_vnni.onnx`, tokenizer and derived `commands.bin` phrase index. | A paraphrase can produce a fixed proposal. Similarity alone cannot approve an action. |
| Named controls | [Windows UI Automation](../offline/locator.py) comes first. On eligible misses, [local OCR](../offline/sight.py) uses PaddlePaddle PP-OCRv6 tiny detection and recognition plus `Rivok/paddleocr-hebrew` mobile-word recognition and its alphabet. | The user can ask for a label such as “Save” or “שמור”. A readable word may be status text. For an unlabeled icon, the numbered grid lets the user choose the position. |
| Spoken feedback | [Static recordings](../assets/README.md) cover 67 prompts per language. English uses Kokoro-82M with `bm_george`. Hebrew uses BlueV3 ONNX with Daniel style and RenikudPlus. | Playback needs no generator weights. The [generation inputs](reply-inputs.json) are needed to recreate the clips. Fixed clips cannot read arbitrary documents or generated notes aloud. |

Check [input pins](../inputs.py), the [speech lock](../stream-lock.json), [staging](../stage.py) and [model installation](../build_models.py) for the exact build inputs. [Deployment](../docs/Deployment.txt) describes the optional OpenAI-compatible Chat Completions connection. The default alias `deepseek-v4.1-flash-1214` can be changed to match the deployment. The ZIP supplies no inference server. [Ask](../offline/intent.py) uses a fixed choice list. [Meeting summaries](../offline/meeting_notes.py) require the approved transcript and may send intermediate notes to that server. A text-only endpoint has no live view of the desktop.

## What the comparisons support

The [historical tables](MODEL-RESULTS.md) give the denominators, timings and caveats. The following observations explain the design tradeoffs.

- **Refusal matters.** Both raw E5 variants missed all 18 expected refusals in the archived letter task. The legacy matcher with filters and thresholds correctly declined 18 of 18. Qwen3-1.7B scored 35 of 48 overall. Laya scored 0 of 24 Hebrew requests. The logs lack original prompts and thread settings, so they cannot establish a controlled ranking or predict current command coverage.
- **Text and icons behave differently.** On three synthetic panels, OCR at a 416-pixel limit located 12 of 12 text targets and 0 of 9 icons. MAI-UI-2B located 8 of 9 icons with a median lookup around 28 seconds across all 27 queries. These results give little support for immediate general icon control. The Hebrew query targeted English text. The archived OCR logs lack exact checkpoint IDs. The [current visual tests](../benchmarks/visual_workday.md) separately check Hebrew pixels, ambiguity and abstention.
- **Game evidence is narrow.** The [ViZDoom prototype](runners/play3.py) uses a calibrated pixel heuristic, a hidden frame buffer and direct game actions in one basic scenario. Positive rewards provide no evidence of controlling arbitrary visible games through Windows. Search results for NitroGen and GameNGen establish no supported game integration.

## Search and replay map

[Repository searches](searches.json) preserve 50 query keys and 992 distinct result strings. [Engineering searches](engineering-searches.json) group questions and references about speech, OCR, voices and Windows behavior. The [candidate manifest](models.json) lists 24 repositories. Fifteen entries specify one or more files. Other entries contain metadata only. A listed file may be a tokenizer or configuration alone. Search hits, license metadata and cache entries cannot establish redistribution rights, tested compatibility or release inclusion. Consult the [distribution notices](../docs/Third-party.txt) before changing assets.

Use [the offline replay guide](REPLAY.md) for prerequisites and per-model commands. From `airgap/`, the following checks require only Python and the retained files.

```sh
python3 -B research/test_summary.py
python3 -B research/summarize.py --check
```

Keep archived files unchanged. New intent replays record prompt text, hashes and requested threads. Verify the scratch files with `research/summarize.py --verify-replay`. Synthetic speech, individual model timings, application paint events and Wine runs cannot establish physical microphone-to-display latency or native Windows reliability.
