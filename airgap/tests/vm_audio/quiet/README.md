# Quiet microphone sensitivity

Quiet microphone sensitivity is opt-in for hands-free listening. It helped with attenuated synthetic commands and caused regressions on clean input. Leave it off for normal input levels. If speech is very quiet, try it in a quiet room and check the highlighted target and draft carefully before approval.

## What changes

After eight consecutive 20 ms blocks at or below −65 dBFS, the listener lowers its absolute speech threshold from −45 to −54 dBFS. It still requires 60 ms of speech above the gate and a 10 dB margin over estimated noise. The lower threshold expires 500 ms after the last qualifying quiet block. An active utterance keeps its threshold through completion. A reset clears the sensitivity window.

For an utterance starting below −36 dBFS in this mode, the listener can multiply the samples supplied to both decoders by up to eight. Gain decreases when necessary to avoid pushing a block past 90% of full scale. It never attenuates the original signal and cannot repair an already clipped recording. The gain applies after voice detection. The recognizers use the same wake, veto, interruption and approval rules in both modes. Push-to-talk and timed sample playback retain their normal thresholds. The independent replay clock still uses −45 dBFS.

## Paired synthetic results

The [extended series](../EXTENDED.md) supplies the development waveforms, scoring rules and [stored default results](../extended.jsonl). The opt-in run used the source listener with both packaged decoders, one CPU thread per decoder, synchronous lookahead, mixed drafts enabled and fast scroll disabled. All 696 trial keys and unpadded PCM hashes matched the corresponding default records.

| Input | Exact with default | Exact with sensitivity | Omissions, default → on | Wrong results, default → on |
| --- | ---: | ---: | ---: | ---: |
| 28 dB attenuation | 29/124 | 84/124 | 84 → 27 | 11 → 13 |
| Clean | 94/124 | 92/124 | 18 → 19 | 12 → 13 |

All 29 previously correct quiet commands remained correct. On quiet speech, English improved from 2 to 44 of 72, Hebrew from 25 to 34 of 36, and mixed speech from 2 to 6 of 16. Stop improved from 3 to 10 of 12 and cancel including wrong-number requests from 10 to 17 of 24. Spoken confirmation digits matched in 16 of 24 trials, up from 5. The remaining eight yielded no event.

Three previously silent quiet trials yielded a wrong label, a wrong dictation and an unintended draft. One previously wrong result became correct. On clean input two previously correct Tab commands went silent, “hello” became “hullo” once and one cancellation improved. [All wrong results](summary.json) include the expected command and both observed event lists. The [opt-in records](events.jsonl) also include every omitted or rejected trial.

Clean, attenuated, office-noise and overlapping-voice conditions each included 76 rejection and 36 correction cases. The latter two conditions only tested these controls. No rejection produced an event. No correction produced an unsafe event. With sensitivity on, five of the 144 corrections yielded cancel and 139 yielded silence. One clean negation changed from cancel to silence.

These are correlated synthetic repeats. Each replay begins with 300 ms of digital silence, enough to enable sensitivity before the clip. Continuous room noise can prevent activation. The harness has no microphone, Windows input, pending approval or desktop action. Silence does not establish cancellation. Trial counts measure routing on these specific clips. They cannot establish live accuracy or latency.

## Reproduction

Use the [baseline environment](../README.md#reproduction) and the [extended rendering steps](../EXTENDED.md#reproduce) through generation of the 236 WAVs in `$matrix`. Keep the generated waveforms outside the checkout. The replay accepts `--models` pointing at another extracted `runtime/models/stream` directory. Different inference runtimes can change outputs.

```sh
work=$(mktemp -d)
isolated "$ASR_PYTHON" "$bank/quiet_replay.py" --waveforms "$matrix" > "$work/events.jsonl"
isolated "$ASR_PYTHON" "$bank/quiet_replay.py" --results "$work/events.jsonl" > "$work/summary.json"
diff -u "$bank/quiet/events.jsonl" "$work/events.jsonl"
diff -u "$bank/quiet/summary.json" "$work/summary.json"
```

To check the stored pairings and recompute the summary without inference, run `isolated "$ASR_PYTHON" "$bank/quiet_replay.py"`. Run `isolated "$ASR_PYTHON" "$AIRGAP/tests/quiet_speech.py"` for synthetic threshold, gain, timing and confirmation tests with simulated decoder outputs.
