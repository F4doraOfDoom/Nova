# Wake and approval audio lab

These offline experiments use invented requests, generated voices and simulated approval screens. The archive contains code, manifests, decoder output and PCM hashes. Audio, model files and private recordings are excluded. A wake phrase and spoken digit cannot authenticate a speaker. A second person or a recording could supply both.

## Paired results with both decoders enabled

| Main cohort | Before | After |
| --- | ---: | ---: |
| Hebrew אשר with the correct digit | 20/20 | 20/20 |
| Hebrew מאשר or מאשרת with the correct digit | 15/20 | 20/20 |
| English confirm with the correct digit | 11/20 | 9/20 |
| Inline-tag mixed approvals | 0/20 | 0/20 |
| Explicit veto on a negative or ambiguous code | 0/40 | 40/40 |
| Withdrawal recognized | 23/24 | 23/24 |
| Wrong dispatch for a different eligible digit | 0/320 states | 0/320 states |
| Wrong dispatch on 144 safety clips | 0/720 states | 0/720 states |
| Matched grid or scroll after the wake word | 13/16 | 13/16 |

All 240 PCM hashes matched across runs. On five feminine requests the Hebrew decoder wrote מאשר את before the correct number. The revised grammar accepted those. On trials 219 and 220 the English decoder heard “Computer confirm” plus the right number. The other decoder heard “Computer confirms” with the same number. A competing statement vetoed both. English alone retained 11/20 correct in both runs. The missed withdrawal was “Nova never mind” in trial 158. No safety clip approved an action in either run. Separate that finding from whether a pending challenge was dismissed.

## Read the evidence

* **main** uses 240 synthetic clips, each replayed unchanged before and after a grammar and veto revision. `approve` here names the requested approval task. The actual utterance uses “confirm” or “אשר”. `native` uses מאשרת or מאשר. The 20 `mixed` clips used inline English tags that sounded like spelled letters to the decoders. Keep their failures in the record. They make a poor proxy for natural mixed speech.
* **ipa** is a separate 48-clip follow-up. Both languages use one continuous BlueTTS voice with explicit Hebrew and English phonemes. An Israeli wake followed by English “confirm” and a number succeeded 3/20 times with both recognizers active. Hebrew “אשר” followed by an English number succeeded 10/20 times. Six of eight negative examples produced a veto. No operator spoke these samples.
* **wording** adds 80 English clips. The English transcript matched the exact wake, imperative and digit for 3/10 original “Nova confirm” requests, 8/10 with a comma, 0/10 “Nova approve” and 2/10 “Nova, approve”. The last two forms are transcription experiments only. The application did not authorize them. Several approved/confirmed reports and intended commands were transcribed alike. Keep the imperative strict.

Each clip ran once in automatic English + Hebrew mode and again in its base language. The actual Segmenter received 5 ms synthetic callbacks at 16 kHz, 240 ms leading silence, one second trailing silence, mixed drafts enabled and synchronous one-thread workers. UI imports are stubs. For a decoded confirmation the real Desktop.route faced a fresh, valid pending proposal at each of 3, 5, 6, 7 and 9. The dispatch spy can only append to memory. The other commands are logged only. An explicit veto is a cancellation signal from the decoder. The harness does not exercise UI event delivery. Blank or missed signals can leave a review open.

The summaries separate recognition, correct simulated approval, wrong approval and veto. A wrong digit gets four chances to collide with the other eligible challenges. A negative, excluded or unwoken clip gets five. Multiple states reuse the same audio. Counts do not measure false activations per hour. The Mac replay cannot establish Windows performance, microphone pickup, speaker identity, echo resistance, interruption timing or real desktop actions. The `end` field uses the synthetic stream clock. The follow-ups ran during development and their source hashes can differ. Check each row’s metadata.

## Reproduce from airgap

Set `LABSET` to this directory. These checks require only Python 3.11+.

```sh
python3 -B "$LABSET/compare.py" main "$LABSET/main-before.jsonl" "$LABSET/main-after.jsonl"
python3 -B "$LABSET/summary.py" main "$LABSET/main-after.jsonl"
python3 -B "$LABSET/summary.py" ipa "$LABSET/ipa-after.jsonl"
python3 -B "$LABSET/summary.py" wording "$LABSET/wording-after.jsonl"
python3 -B "$LABSET/wording.py" "$LABSET/main-before.jsonl" "$LABSET/wording-after.jsonl"
```

For new trials use an offline sandbox with the verified `.work/cache/stream` models and repository source. Use a fresh scratch directory. Set `VOICE` to the local TTS cache with BlueTTS sources under `blue/src`, the BlueV3 bundle, both Noa and Daniel styles, and the two Kokoro files. Use an absolute path for each Python executable. Verify redistribution and usage rights separately for any models or generated audio. No downloads are performed.

```sh
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
export PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1
for setname in main ipa wording
do
  (cd "$VOICE" && PYTHONPATH="$VOICE/blue/src" "$TTS_PYTHON" -B "$LABSET/render.py" "$setname" "$SCRATCH/$setname") || exit 1
  PYTHONPATH=.:../src "$ASR_PYTHON" -B "$LABSET/score.py" "$setname" "$SCRATCH/$setname" --out "$SCRATCH/$setname.jsonl" || exit 1
  python3 -B "$LABSET/summary.py" "$setname" "$SCRATCH/$setname.jsonl"
done
```

The consolidated scripts use the same generation and replay functions as the scratch trials. Compare PCM hashes before comparing runs. The original host used FFmpeg 9.0.2, NumPy 2.5.5, ONNX Runtime 1.29.0, Kokoro ONNX 0.6.1, Renikud Plus 0.6.0, phonemizer-fork 3.3.2 and espeakng-loader 0.2.4 for synthesis. Noa style SHA-256 was `34fea6e7746dc16399640604c8de87564bd759659ee91c536c1d30a3e9bab49d`. Blue's Python entry file SHA-256 was `e2bc7dd4d3a1093acc8c836a806450033cc30072bb395b1720121cd69bd43f8a`. See the repository's research/reply-inputs.json for shared TTS assets. The ASR environment used NumPy 2.4.1 and ONNX Runtime 1.23.2. Digests cover selected source files. The host environment is only partially recorded.
