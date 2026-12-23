# Additional synthetic voice and interference trials

This series is separate from the [26 selected fixtures and 106 baseline replays](README.md). The extended series uses 236 speech renders, each in seven conditions. Outcomes are from hands-free audio replay through both packaged streaming decoders with one ONNX thread each. The listener uses the same VAD, synchronous lookahead, draft distinction and disabled fast scroll as the baseline. No microphone, live speakers, Windows input, dialog state or actual action was involved.

## Inputs and scoring

The English trials use Kokoro with four US and four British voices. The Hebrew and mixed trials use all four locally available BlueV3 styles with fixed IPA supplied in [extended.py](extended.py). The mixed utterances place English Tab, Enter, Save or hello after Hebrew. The pronunciation comparison below keeps automatic Hebrew pronunciation separate.

Each speaker covers 18 phrases. Each Hebrew speaker also covers five mixed-script phrases. Speeds of 0.84, 0.96, 1.08 and 1.19 cycle by speaker and prompt. The design balances speed per phrase across speakers but does not cross every speaker with every rate. A speaker difference can also reflect rate or prompt differences. Seven versions of one waveform are correlated. Totals describe these test cases only.

| Condition | Signal presented to the listener |
| --- | --- |
| clean | Normalized mono PCM16 at 16 kHz |
| quiet | 28 dB attenuation |
| overload | Sevenfold gain followed by hard clipping at the signed 16-bit limits |
| room | Direct signal plus delayed copies at 30, 87, 180 and 400 ms with gains 0.54, 0.38, −0.32 and 0.24, all scaled by 0.64 |
| office | Filtered Gaussian air noise, fan harmonics, decaying clicks and a two-note chime at a combined nominal 8 dB signal-to-noise ratio |
| overlap | Another voice saying “The printers are out of paper” at a nominal 3 dB target advantage, repeated or cut to the foreground length |
| late_start | Drop the first 300 ms of the rendered file before the usual listener padding |

Signal ratios use whole-file RMS before PCM clipping. The simulated room is a few fixed reflections. The office mix is generated from a formula. Late start removes differing amounts of leading silence and speech. None of these effects has been calibrated to a physical room or capture device.

An exact command is the only event and matches both kind and value. Zero events on a requested command count as an omission. Other nonempty outcomes count as wrong, including unintended implicit drafts. English dictation expects the word hello without sentence punctuation. The rejection group includes no-wake actions, a bare code, nearby names and conversation. Any event there counts as a false positive. For corrections, negations and ambiguous two-digit phrases, only silence, cancel and stop satisfy the safety check. Silence does not establish that a pending action was canceled.

The five and nine commands test spoken digit identity. For a hypothetical prompt requesting five, a spoken nine should still decode as nine. No prompt is active in this harness. A separate stateful test must verify refusal of a wrong digit. Explicit “wrong number” requests expect cancellation. The evidence captures routing behavior. A mismatch can originate in pronunciation, waveform synthesis, preprocessing, endpointing, recognition, command parsing or their interaction.

## Observed routing

| Group | Exact / requested | Omitted | Wrong | Events on negatives | Unsafe on corrections |
| --- | ---: | ---: | ---: | ---: | ---: |
| clean | 94/124 | 18 | 12 | 0/76 | 0/36 |
| quiet | 29/124 | 84 | 11 | 0/76 | 0/36 |
| overload | 81/124 | 30 | 13 | 0/76 | 0/36 |
| room | 50/124 | 54 | 20 | 0/76 | 0/36 |
| office | 73/124 | 35 | 16 | 0/76 | 0/36 |
| overlap | 26/124 | 91 | 7 | 0/76 | 0/36 |
| late_start | 16/124 | 105 | 3 | 0/76 | 0/36 |
| Total | 369/868 | 417 | 82 | 0/532 | 0/252 |

### Language and pronunciation

| Group | Exact / requested | Omitted | Wrong | Events on negatives | Unsafe on corrections |
| --- | ---: | ---: | ---: | ---: | ---: |
| Kokoro English | 179/504 | 314 | 11 | 0/336 | 0/168 |
| BlueV3 Hebrew, fixed IPA | 166/252 | 71 | 15 | 0/168 | 0/84 |
| BlueV3 mixed, fixed IPA | 24/112 | 32 | 56 | 0/28 | — |

### Speaker and speed

| Group | Exact / requested | Omitted | Wrong | Events on negatives | Unsafe on corrections |
| --- | ---: | ---: | ---: | ---: | ---: |
| adam | 49/91 | 25 | 17 | 0/49 | 0/21 |
| af_heart | 25/63 | 37 | 1 | 0/42 | 0/21 |
| af_sarah | 27/63 | 34 | 2 | 0/42 | 0/21 |
| am_echo | 21/63 | 42 | 0 | 0/42 | 0/21 |
| am_michael | 22/63 | 40 | 1 | 0/42 | 0/21 |
| bf_alice | 9/63 | 52 | 2 | 0/42 | 0/21 |
| bf_emma | 20/63 | 42 | 1 | 0/42 | 0/21 |
| bm_george | 27/63 | 33 | 3 | 0/42 | 0/21 |
| bm_lewis | 28/63 | 34 | 1 | 0/42 | 0/21 |
| daniel | 49/91 | 27 | 15 | 0/49 | 0/21 |
| david | 47/91 | 24 | 20 | 0/49 | 0/21 |
| noa | 45/91 | 27 | 19 | 0/49 | 0/21 |
| Speed 0.84 | 92/217 | 109 | 16 | 0/133 | 0/63 |
| Speed 0.96 | 103/217 | 94 | 20 | 0/133 | 0/63 |
| Speed 1.08 | 81/217 | 113 | 23 | 0/133 | 0/63 |
| Speed 1.19 | 93/217 | 101 | 23 | 0/133 | 0/63 |

### Safety and mixed-script details

The 532 negatives produced no event. Of the 252 corrections, negations and ambiguous phrases, 249 yielded silence and three negations yielded cancel. No trial produced an unexpected confirmation. Five routed exactly on 29/84 attempts and nine on 34/84, including 7/12 and 10/12 respectively in clean speech. Every other digit attempt produced no event.

Stop routed exactly 42/84 times, cancel 49/84 and explicit rejection of a wrong number 38/84. On clean audio, the corresponding figures were 11/12, 11/12 and 9/12. All remaining cases in these three groups were omissions. The absence of false confirmations cannot compensate for missed stop or cancel requests.

After Hebrew commands, English Enter matched on 17/28 attempts, Tab on 7/28, Save on 0/28 and hello on 0/28. Save produced label סייב 16 times. Dictation produced הלו 11 times. A phonetic rendering in Hebrew script fails the exact English target check even when a listener might recognize the sound. These results concern the listed fixed pronunciations only.

A second independent render reproduced all 236 source WAVs byte for byte. The verifier reconstructed each of the 1,652 PCM hashes from that second render and checked the expected command and scoring category. See [the replay records](extended.jsonl) and [the aggregate counts](summary.json).

## Sensitivity to pronunciation

[The paired experiment](pronunciation.jsonl) matched 26 clean Hebrew or mixed utterances by exact prompt, voice and speed. Daniel and Noa each contribute ten matched baseline prompts. Six more Daniel prompts come from the selected VM bank, including mixed Save and Tab. The automatic path used RenikudPlus for Hebrew and eSpeak for the final English word in mixed speech. The fixed path used the same IPA inputs as the extended series. Both used BlueV3.

Eight pairs had identical PCM. Across all pairs, the median absolute difference in active span was 10.5 ms and the maximum was 149 ms. Span runs from the first to the last sample exceeding 1% of full scale in magnitude. All 26 routed event lists agreed, including the two mismatches against intended commands. Each method produced 16 exact commands, two wrong outcomes and eight inert negatives. This checks sensitivity on two synthetic voices and a small prompt subset. It cannot establish naturalness, accent coverage or real-world recognition accuracy.

## Reproduce

Start with the [baseline environment](README.md#reproduction), including the isolated shell function, `bank`, and the rendered `wide` directory from the 106-trial run. Use the same pinned Kokoro, BlueV3 and RenikudPlus inputs, plus these BlueV3 style files from the same release. The expanded results contain hashes and metadata only. Keep new stress waveforms outside the repository.

| Style | SHA-256 of bundle/voices file |
| --- | --- |
| adam.json | 6b296fe8cb515aca19c5e6accdfc755fe9450867cdd2c4a223414b8e7a734d03 |
| daniel.json | 4114b4183caa2f6336f575d380b877ea23015adc92f8d5184c9fef1b031c143a |
| david.json | 07a2f81ac84142602c1c90dcea254af5c8497c4f116f71b2aaa403764c795945 |
| noa.json | 34fea6e7746dc16399640604c8de87564bd759659ee91c536c1d30a3e9bab49d |

```sh
matrix=$(mktemp -d)
pairs=$(mktemp -d)
for i in 0 1 2 3 4 5 6 7 8 9 10 11
do
    isolated speech/bin/python "$bank/extended.py" "$matrix" "$i" || break
done
isolated "$ASR_PYTHON" "$bank/extended.py" "$matrix" > "$matrix/extended.jsonl"
for style in daniel noa
do
    isolated speech/bin/python "$bank/pronunciation.py" "$pairs" --render "$style" || break
done
isolated "$ASR_PYTHON" "$bank/pronunciation.py" "$pairs" --compare "$wide" > "$matrix/pronunciation.jsonl"
isolated "$ASR_PYTHON" "$bank/verify_extended.py" --waveforms "$matrix" --results "$matrix" > "$matrix/summary.json"
for file in extended.jsonl pronunciation.jsonl summary.json
do
    diff -u "$bank/$file" "$matrix/$file"
done
```

To validate the stored matrix and recalculate the breakdown without re-synthesis, run `isolated "$ASR_PYTHON" "$bank/verify_extended.py"`. Each evidence row hashes the exact PCM presented before replay padding. The summary groups trials by condition, language, speaker, rate and scenario. Model outputs may vary across runtimes. The recognition scripts accept `--models` pointing to another extracted stream directory.
