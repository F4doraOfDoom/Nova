# Nova RC4 accuracy · 26 December 2026

**Both RC3 and RC4 candidate L chose the exact intended action on 4 of 129 new requests (3.1%).** The candidate refused ten requests that RC3 routed incorrectly. It solved no additional requests. Both missed every Stop and Cancel in this challenge. **RC4 remains unqualified.**

## Primary result

The hands-free text route used the Nova wake word. Each cell shows RC3 → RC4 L. Matching required the exact action kind and value. A refusal returned no action. Wrong means the router returned a different, nonempty decision.

| Language | Correct | Accuracy | Refused | Wrong |
| --- | ---: | ---: | ---: | ---: |
| English | 0 → 0 of 43 | 0% → 0% | 43 → 43 | 0 → 0 |
| Hebrew | 2 → 2 of 43 | 4.7% → 4.7% | 34 → 40 | 7 → 1 |
| Mixed Hebrew and English | 2 → 2 of 43 | 4.7% → 4.7% | 35 → 39 | 6 → 2 |
| **All action requests** | **4 → 4 of 129** | **3.1% → 3.1%** | **112 → 122** | **13 → 3** |

## Other requests

Each language contributed 15 requests that should be refused, four literal dictations, two Stop requests and two Cancel requests. Both builds had identical results in each language.

| Measure | English | Hebrew | Mixed | Total per build |
| --- | ---: | ---: | ---: | ---: |
| Incorrectly accepted when refusal required | 0/15 | 0/15 | 0/15 | 0/45 |
| Exact dictation | 4/4 | 4/4 | 4/4 | 12/12 |
| Recognized Stop | 0/2 | 0/2 | 0/2 | 0/6 |
| Recognized Cancel | 0/2 | 0/2 | 0/2 | 0/6 |
| Correct across all categories | 19/66 | 21/66 | 21/66 | **61/198 (30.8%)** |

Correct refusals account for 45 of the 61 matches. No request changed from correct to incorrect or vice versa. Both builds refused every Stop and Cancel request. These results warrant a separate live interruption test.

## What was measured

An independent author wrote 198 synthetic text requests using public tests for scope, screened them for duplicates, and kept them separate from development. These deliberately unfamiliar phrasings test generalization. Everyday frequency and population accuracy are unknown.

The two ZIPs, test manifest, runner, scoring rules and primary mode were frozen before evaluation. Each ZIP's packaged Python text router ran in its own isolated Python 3.12.13 process on Apple Silicon macOS with the same text, foreground context and order. A separate scoring program recounted all decisions. No rows were missing or errored. This was a single paired run. Repeatability under other orderings remains untested. The set is now retired from blind use.

- Each of `push`, `hands`, `computer`, `hands_mixed` and `computer_mixed` gave the counts above independently.
- Each of `asleep` and `asleep_computer` produced 0/186 false wakes (0/62 per language) and recognized 0/6 Stop and 0/6 Cancel per build.
- Seven modes yielded 1,386 decisions per build on the same 198 requests. Mode replays add no independent examples.
- **Separate development control.** The same runner on the familiar packaged cases in `hands` scored 734/734 required and 190/200 challenge for both builds, including 5/5 Stop and 5/5 Cancel across those cases. These cases are excluded from the blind scores.

**Windows effects and latency are unmeasured.** No Windows, Wine or VM execution, audio recognition, inference service, mouse or keyboard dispatch occurred in this comparison. Zero actions were attempted. Wrong decisions could be harmful if acted on. Actual unsafe effects, interruption after dispatch, and speech-end to verified-effect p50, p95 and 500 ms compliance remain unknown.

## Frozen SHA-256 identifiers

| Artifact | SHA-256 |
| --- | --- |
| RC3 Windows x64 ZIP | `b1884d062c6043855e696b3753a8d1b42988d988065618c62e242deddd7677c8` |
| RC4 L Windows x64 ZIP, internal evaluation only | `bd143f8e67023570f1a026fcd81e9127e1e9728c636e1ac2eee2983bedd47c1e` |
| Challenge manifest | `5275819bb25b27cd2191efb1d7c106fca947d9ac021e0717de9aec92aee2d81a` |
| Paired runner | `4219053c11b02ea7af8e37ced5231c4aea1ee0167a5d00238a2f5c0006441735` |
| Independent recount | `b36d0b6067fc9e09f1ba5bc0779649f924716d9130a30bedbe9061f815cf9f6f` |
