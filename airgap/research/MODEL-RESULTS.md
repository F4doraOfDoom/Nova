# Historical model and timing results

Recomputed from 45 files in [intent](results/intent), [grounding](results/grounding), [latency](results/latency) and [game](results/game). [Model metadata](models.json) identifies candidate repositories. This report covers archived diagnostics and synthetic tasks. None of these files proves end-to-end success on a native Windows desktop.

Times are milliseconds. Best is the minimum. Raw trial medians average the two middle samples for even counts. Raw p95 uses nearest rank, rounded up. Failed classifications and incorrect points stay in both timing and score denominators. A dash indicates no applicable sample. Each configuration stands alone.

## Text intent classification

The archived runs agree with the language and expected-letter sequence in [the retained fixture](fixtures/requests.pydata). They omit the requests themselves, fixture digests and thread settings. Identical wording across models and the original runtime configuration cannot be verified. Model names below follow the file names and manifest. One labelled warm-up per run is excluded. Exact letter matches count, including A for refusal. Action and refusal columns split the same cases as the language columns.

| Model and file stem | All | EN | HE | Action | Refusal | Best | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| intfloat/multilingual-e5-small (e5.onnx) | 22/48 | 11/24 | 11/24 | 22/30 | 0/18 | 3.152 | 5.868 | 9.992 | 12.668 |
| ggml-org/Laya-GGUF (lg) | 13/48 | 13/24 | 0/24 | 12/30 | 1/18 | 157.539 | 200.954 | 261.173 | 343.358 |
| Xenova/multilingual-e5-small (model_int8.onnx) | 23/48 | 11/24 | 12/24 | 23/30 | 0/18 | 3.933 | 7.636 | 31.195 | 46.998 |
| Legacy Nova matcher (nova) | 44/48 | 23/24 | 21/24 | 26/30 | 18/18 | 0.002 | 2.147 | 3.873 | 4.174 |
| Qwen/Qwen3-1.7B-GGUF (q17) | 35/48 | 17/24 | 18/24 | 22/30 | 13/18 | 72.230 | 113.834 | 789.746 | 1,101.774 |
| Qwen/Qwen3-0.6B-GGUF (q3) | 19/48 | 9/24 | 10/24 | 2/30 | 17/18 | 34.337 | 53.194 | 96.649 | 109.074 |
| ggml-org/Qwen3.5-0.8B-GGUF (q35) | 32/48 | 15/24 | 17/24 | 17/30 | 15/18 | 43.816 | 57.050 | 104.431 | 173.364 |

The retained [server runner](runners/study.py) requests four CPU threads each for decoding and batching, a 2,048-token context and seed 42. Qwen uses prompt caching and a one-letter grammar. Laya uses a choice API with English criteria. The [embedding runner](runners/find.py) requests two ONNX intra-op threads and one inter-op thread. [Legacy Nova](runners/historical.py) requests three and one respectively and adds a phrase catalogue, filters, similarity and margin thresholds. The replay timer covers the classifier call. These settings describe the retained code only. Historical drawing commands are outside current support.

## Replayed request sets

Scores compare the entire expected and returned action pair, including a correct refusal when both are null. Missed means an expected action was declined. Wrong means a different action was proposed. False accepts count proposals on requests that required refusal. All recorded requests are included, even those marked earlier.

| Run | All | EN | HE | Action | Refusal | Missed | Wrong | False accepts | Timed | Best | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| historical-holdout | 34/60 | 18/30 | 16/30 | 16/30 | 18/30 | 13 | 1 | 12 | 0 | — | — | — | — |
| holdout-before | 58/60 | 29/30 | 29/30 | 21/22 | 37/38 | 1 | 0 | 1 | 60 | 0.001 | 0.026 | 3.335 | 5.620 |
| holdout-after | 58/60 | 29/30 | 29/30 | 21/22 | 37/38 | 1 | 0 | 1 | 60 | 0.001 | 0.030 | 4.601 | 5.107 |
| fresh-before | 89/120 | 49/60 | 40/60 | 35/60 | 54/60 | 24 | 1 | 6 | 120 | 0.001 | 0.041 | 4.120 | 8.018 |
| fresh-after | 95/120 | 50/60 | 45/60 | 35/60 | 60/60 | 25 | 0 | 0 | 120 | 0.002 | 0.080 | 12.181 | 24.135 |

historical-holdout → holdout-before. Excluded 8 relabelled rows from this comparison only (IDs 12, 13, 14, 15, 42, 43, 44, 45). On 52 unchanged labels, 26 outputs changed. Exact scores were 26/52 and 50/52.

holdout-before → holdout-after. On 60 unchanged labels, 0 outputs changed. Exact scores were 58/60 and 58/60.

fresh-before → fresh-after. On 120 unchanged labels, 7 outputs changed. Exact scores were 89/120 and 95/120.

### Separating earlier requests

The two files labelled fresh each include earlier requests. The split follows the saved earlier flag. An unflagged row has no independent guarantee of novelty. The table above retains the complete file totals.

| Run | Earlier flag | Exact | Actions | Refusals |
| --- | --- | --- | --- | --- |
| fresh-before | false | 87/118 | 34/59 | 53/59 |
| fresh-after | false | 93/118 | 34/59 | 59/59 |
| fresh-before | true | 2/2 | 1/1 | 1/1 |
| fresh-after | true | 2/2 | 1/1 | 1/1 |

The historical holdout has no timings. A [frozen matcher replay](runners/historical.py) is available. 8 drawing targets became refusals in the later set. Before and after are file labels, with no independent evidence here of blind evaluation or a particular build.

## Screen targets

Each run uses three synthetic Qt panels. [The scorer](runners/measure.py) discards ID 0, a repeat of the first query. A point must land inside the target rectangle. An absent target requires explicit null. Empty coordinate lists count as failures even for absent controls. Invalid counts those empty lists. Times cover inference on an already loaded image. These probes did not operate a desktop.

| Model and run | All | Icons | Text | HE query | Absent | Invalid | Best | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ThreeLucky/Goclick-Ondevice (go) | 0/27 | 0/9 | 0/12 | 0/3 | 0/3 | 27 | 808.571 | 902.241 | 2,250.356 | 2,748.393 |
| ThreeLucky/Goclick-Ondevice (go2) | 8/27 | 1/9 | 7/12 | 0/3 | 0/3 | 19 | 803.947 | 881.011 | 1,455.047 | 1,559.863 |
| mradermacher/MAI-UI-2B-GGUF (mai) | 20/27 | 8/9 | 9/12 | 0/3 | 3/3 | 0 | 9,407.352 | 28,390.804 | 51,617.795 | 55,819.877 |
| OCR (ocr384) | 17/27 | 0/9 | 11/12 | 3/3 | 3/3 | 0 | 54.117 | 57.061 | 98.939 | 116.725 |
| OCR (ocr416) | 18/27 | 0/9 | 12/12 | 3/3 | 3/3 | 0 | 58.127 | 63.269 | 104.968 | 126.392 |
| OCR (ocr480) | 18/27 | 0/9 | 12/12 | 3/3 | 3/3 | 0 | 63.548 | 72.483 | 115.244 | 115.804 |
| OCR (ocr512) | 18/27 | 0/9 | 12/12 | 3/3 | 3/3 | 0 | 63.876 | 69.024 | 97.689 | 100.440 |
| OCR (ocr640) | 18/27 | 0/9 | 12/12 | 3/3 | 3/3 | 0 | 73.603 | 89.224 | 124.795 | 134.951 |
| mistyeye2088/PinPoint-175M (pp) | 14/27 | 2/9 | 12/12 | 0/3 | 0/3 | 0 | 794.500 | 1,007.606 | 2,385.185 | 2,548.392 |
| ggml-org/Qwen3.5-0.8B-GGUF (q35) | 16/27 | 6/9 | 9/12 | 1/3 | 0/3 | 0 | 2,267.821 | 8,038.387 | 18,791.311 | 19,505.869 |
| ggml-org/SmolVLM-256M-Instruct-GGUF (smol) | 0/27 | 0/9 | 0/12 | 0/3 | 0/3 | 0 | 1,969.268 | 5,755.881 | 7,485.917 | 7,852.524 |
| qvac/VisionPsy2-490M-GGUF (visp) | 0/27 | 0/9 | 0/12 | 0/3 | 0/3 | 0 | 2,531.357 | 11,446.664 | 20,073.858 | 23,220.800 |

The Hebrew query asks for the English Cancel button on each panel. It tests label mapping. The OCR records do not specify exact detector and recognizer checkpoints. OCR numbers denote the image size limit. [The OCR runner](runners/ocrtest.py) disables Hebrew recognition and maps lookup errors to null, which earns credit on absent targets. The two GoClick files are separate attempts. The [ONNX runner](runners/onvision.py) emits go2. The [VLM runner](runners/vlm.py) includes PNG encoding and loopback HTTP, disables prompt caching and constrains output to a point or NONE. Different model interfaces make direct speed comparisons approximate.

### OCR diagnostics

Hebrew glyph recognition produced an exact string inside the annotated box in **20/20** probes, without a confidence cutoff. This derived metric tests text recognition only. The analysis excludes model metadata (1 row). The archive contains no server-SVTRv2 probe or failure row. The Paddle panel log contains timings and example strings without reference scores. Totals sum the two saved stages per image.

| Run | Images | Median detect | Median read | Best | Median | p95 | Max |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Hebrew mobile-word | 20 | 14.433 | 187.913 | 145.112 | 209.017 | 263.906 | 284.682 |
| Paddle 640 | 3 | 86.700 | 202.400 | 268.500 | 272.400 | 289.100 | 289.100 |
| Paddle 480 | 3 | 35.300 | 267.300 | 178.400 | 294.900 | 330.800 | 330.800 |
| Paddle 800 | 3 | 70.800 | 151.600 | 203.600 | 217.200 | 348.700 | 348.700 |

## Scroll and paint traces

Attempts include failed trials and missing or invalid paint measurements. A recorded response-only warm-up in the first slot appears separately. The threshold uses every non-warm-up attempt in that series. Only valid paints contribute to the timing distribution. Other ms preserves recorded full times for warm-ups and unsuccessful attempts. Bilingual files have no outcome flag and use paint_ms with a recorded paint stage. Other rows require a painted outcome, full_ms and a paint stage.

| Trace | Series | Attempts | Paints | Failed | Missing | <100 ms | Best | Median | p95 | Max | Other ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| bilingual-dev | buffered en | 6 | 6 | 0 | 0 | 3/6 | 78.008 | 100.810 | 133.089 | 133.089 | — |
| bilingual-dev | buffered he | 6 | 6 | 0 | 0 | 0/6 | 117.983 | 145.124 | 280.951 | 280.951 | — |
| bilingual-start | buffered en | 7 | 7 | 0 | 0 | 6/7 | 77.541 | 80.339 | 122.888 | 122.888 | — |
| bilingual-start | buffered he | 7 | 7 | 0 | 0 | 0/7 | 116.663 | 118.766 | 156.159 | 156.159 | — |
| bilingual-tail | buffered en | 7 | 7 | 0 | 0 | 3/7 | 70.784 | 107.700 | 203.043 | 203.043 | — |
| bilingual-tail | buffered he | 7 | 7 | 0 | 0 | 7/7 | 60.158 | 77.380 | 96.505 | 96.505 | — |
| e5-20-auto-1-2 | e5_scroll | 20 | 20 | 0 | 0 | 18/20 | 48.005 | 56.975 | 131.257 | 132.520 | — |
| e5-20-auto-1-2 | warm_e5 warm-up | — | — | — | — | — | — | — | — | — | 1,006.402 |
| e5-20-auto-2-3 | e5_scroll | 20 | 20 | 0 | 0 | 17/20 | 47.831 | 65.074 | 110.649 | 185.882 | — |
| e5-20-auto-2-3 | warm_e5 warm-up | — | — | — | — | — | — | — | — | — | 992.179 |
| e5-20-auto-2-4 | e5_scroll | 20 | 20 | 0 | 0 | 18/20 | 47.282 | 51.680 | 171.434 | 396.200 | — |
| e5-20-auto-2-4 | warm_e5 warm-up | — | — | — | — | — | — | — | — | — | 1,014.829 |
| fast1 | HTTP | 1 | 0 | 1 | 0 | 0/1 | — | — | — | — | 493.179 |
| fast2 | HTTP | 20 | 20 | 0 | 0 | 0/20 | 116.428 | 182.879 | 454.515 | 668.700 | — |
| fast2 | HTTP warm-up | — | — | — | — | — | — | — | — | — | 401.139 |
| fast3 | HTTP | 20 | 20 | 0 | 0 | 7/20 | 70.781 | 121.744 | 519.394 | 725.972 | — |
| fast3 | HTTP warm-up | — | — | — | — | — | — | — | — | — | 1,841.882 |
| first-english | e5_scroll | 20 | 20 | 0 | 0 | 20/20 | 50.245 | 52.176 | 73.735 | 92.670 | — |
| first-english | warm_e5 warm-up | — | — | — | — | — | — | — | — | — | 4,507.714 |
| mono | HTTP | 12 | 12 | 0 | 0 | 5/12 | 88.073 | 114.389 | 151.607 | 151.607 | — |
| mono | HTTP warm-up | — | — | — | — | — | — | — | — | — | 398.782 |
| qwen-5-auto-2-3 | qwen_scroll | 5 | 5 | 0 | 0 | 0/5 | 327.278 | 356.035 | 402.002 | 402.002 | — |
| qwen-5-auto-2-3 | warm_qwen warm-up | — | — | — | — | — | — | — | — | — | 3,665.245 |
| steady_auto_json | HTTP | 20 | 20 | 0 | 0 | 0/20 | 101.815 | 498.115 | 1,047.430 | 1,253.502 | — |
| steady_auto_json | HTTP warm-up | — | — | — | — | — | — | — | — | — | 1,036.881 |
| steady_auto_sse | HTTP | 20 | 20 | 0 | 0 | 8/20 | 71.447 | 109.693 | 361.740 | 538.497 | — |
| steady_auto_sse | HTTP warm-up | — | — | — | — | — | — | — | — | — | 685.567 |
| steady_en_json | HTTP | 20 | 20 | 0 | 0 | 14/20 | 69.751 | 76.514 | 138.136 | 169.555 | — |
| steady_en_json | HTTP warm-up | — | — | — | — | — | — | — | — | — | 570.167 |

Complete recorded series with at least 20 attempts and every attempt strictly under 100 ms include first-english / e5_scroll (20/20). A gap in trial numbering or an unattributed failure prevents a clean claim for the affected trace. Missing counts include gaps against the retained trace lengths. Unassigned gaps appear once. The logs cannot establish whether additional trials were planned but never recorded.

A paint is an application timing boundary. These traces cannot establish physical microphone-to-display latency. The HTTP files contain network stages without a model identifier. The Qwen profile does not specify a checkpoint. Filename suffixes are preserved without inferring hardware or thread settings. Small samples can put p95 at the maximum.

## Hidden game diagnostic

The [prototype](runners/play3.py) calibrates a pixel heuristic on ViZDoom’s basic scenario, then acts through the game API for up to 300 steps per episode. Positive means total reward above zero. The step counts are the timing denominators. The controller reads the frame buffer directly. These hidden runs establish neither general gameplay nor visible desktop control.

| Run | Positive | Mean reward | Steps | Decide Best | Decide Median | Decide p95 | Decide Max | Loop Best | Loop Median | Loop p95 | Loop Max |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| playbench #1 | 11/75 | -284.47 | 19336 | 0.120 | 0.306 | 0.500 | 14.274 | 0.259 | 0.649 | 1.596 | 25.590 |
| v2 #1 | 57/60 | 55.85 | 2406 | 0.085 | 0.224 | 0.520 | 12.229 | 0.223 | 0.577 | 2.511 | 25.678 |
| v3 #1 | 75/75 | 77.03 | 1798 | 0.087 | 0.178 | 0.601 | 4.411 | 0.232 | 0.680 | 4.458 | 19.789 |
| v3 #2 | 75/75 | 75.91 | 1882 | 0.087 | 0.141 | 0.516 | 5.166 | 0.231 | 0.541 | 2.292 | 12.793 |
| v3 #3 | 75/75 | 75.87 | 1885 | 0.088 | 0.318 | 0.763 | 6.518 | 0.235 | 1.046 | 10.899 | 83.522 |
| v3 #4 | 75/75 | 77.71 | 1747 | 0.087 | 0.310 | 0.714 | 28.538 | 0.228 | 0.913 | 9.308 | 62.606 |
| Wine dev (71613) | 100/100 | 75.58 | 2542 | 0.203 | 0.653 | 2.136 | 73.366 | 0.493 | 1.483 | 7.137 | 85.193 |

Decide covers reading and choosing an action. Loop includes the game step. The text reports preserve NumPy percentiles and only selected reward examples. Run numbers follow file order, with seeds unavailable for those logs. Calibration, debug output and illustrative examples are excluded. Wine dev supplies all episode rewards and precomputed timing summaries.

## Reproduction

Run `python3 research/summarize.py` from the airgap folder. Add `--check` to verify the saved report. Only the standard library is required. The generator reads saved outputs and synthetic screen geometry, checks score consistency and runs no models. Hardware, cache state and precise software versions are incomplete in the raw logs. The archived measurements cannot predict speed on another machine.

For a new intent replay follow [the offline guide](REPLAY.md). Each scratch row records the exact user prompt and UTF-8 SHA-256, the LF-normalized source fixture digest, replay name and configured thread counts. Use `python3 -B research/summarize.py --verify-replay .work/research/new-results/e5.onnx.jsonl` with the corresponding scratch filenames. The check independently verifies schedule, labels, recorded configuration and scoring where present. It cannot authenticate model execution or retroactively verify the old logs. Run `python3 -B research/test_summary.py` for model-free regression tests.
