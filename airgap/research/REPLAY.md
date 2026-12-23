# Replay the archived experiments

Run commands from `airgap/` in a developer checkout with Python 3.11 or later.
To verify [the tables](MODEL-RESULTS.md) without loading a model, run
`python3 -B research/summarize.py --check`. That check needs only the standard library.

## Prepare a local cache

1. Select only the required keys in [models.json](models.json). On an approved staging machine, review each repository and license. Download each listed `source` from the entry’s exact `id` and `revision` using the pinned tree link. Save it under `.work/research/` using the corresponding **file key** as the relative path. For example, the intfloat quantized ONNX file becomes `.work/research/e5.onnx`. Empty file maps are metadata only.
2. Transfer the cache and trusted dependencies offline. Run `python3 -B research/runners/paths.py e5` with the desired model keys. It checks byte lengths and SHA-256 digests. E5 and tokenizer links into `.work/cache/local/` are also supported. The runners do not download weights.
3. Use an isolated Python environment with the repository source available. The ONNX paths need NumPy and ONNX Runtime, embedding and pointing models need tokenizers, and image tests need Pillow. Keep network access disabled. Only the GGUF experiments need loopback. For those, set `LLAMA_SERVER` to the absolute path of a trusted local llama-server b13638. The runner starts one CPU process on 127.0.0.1, disables proxy use and refuses HTTP redirects. A path check alone cannot authenticate the binary.

## Select a replay

These are individual examples. Run only the rows with prepared assets. Output paths below are relative to `.work/research/new-results/`. Repeating a command replaces its scratch files. Keep [archived results](results) read-only.

| Command after `python3 -B research/runners/` | Required keys | Output |
| --- | --- | --- |
| `historical.py` | e5 | `nova.jsonl` and `historical-holdout.jsonl` |
| `find.py e5.onnx model_int8.onnx` | e5 and e5q | One JSONL per filename |
| `study.py q3 q17 q35 lg` | Same keys as arguments | One JSONL and engine log per key |
| `onvision.py pp go` | pp, flor and go | `pp-screens.jsonl` and `go2-screens.jsonl` |
| `vlm.py mai smol visp q35` | Same keys as arguments | One screens JSONL and engine log per key |
| `ocrtest.py` | Prepared OCR files below | Five `ocr*-screens.jsonl` files |
| `paddle.py` | Same OCR files | Detection and reading diagnostics on stdout |

For OCR, copy `det/inference.onnx` and `rec/inference.onnx` from the verified PP-OCRv6 tiny cache to `.work/research/ocrdata/detect.onnx` and `read.onnx` respectively. Copy `assets/alphabet.txt` to the same directory. The reader verifies those three digests. Both runners use the Latin recognizer. The Hebrew Cancel query targets an English button.

The language study excludes the first warm-up. Screen runs exclude ID 0 and use the original [panels and rectangles](fixtures/Screens). The historical holdout replay reads only the published request, ID, language and original expected pair. Eight expected labels changed in a later catalogue. Keep the comparisons separate.

## Limits and optional prototypes

- `screen_cases.py` renders fresh offscreen Qt panels into the scratch `Screens/` directory. It requires a compatible Windows Python environment with PySide6 and the app dependencies. Font, scaling and Qt differences can change geometry. The scorer always uses the archived panels.
- `speech.py workplace-single-155 --limit 1` reads synthetic 16 kHz WAV files in `.work/research/speech/workplace-single-155/` and four-column [workplace prompts](fixtures/workplace.txt). Prepare local audio with the matching synthesis runner and use verified build caches for streaming or Whisper. Output goes to stdout. Speech engines, system voices and host conditions can change the results.
- The original GoClick `go` decoder, before/after classifier builds, historical server endpoints and timing environments are not reconstructed. The archived Hebrew OCR and Ivrit prototypes require additional separately verified assets and dependencies outside the candidate manifest. Their full execution environments are unavailable.
- The three `play*.py` experiments need ViZDoom and its bundled basic scenario. They print summaries for a hidden game loop using direct frame buffers and actions. The logs omit some seeds and raw frame timings. They cannot establish native desktop control or reproduce exact timings.

The cache excludes personal audio, user windows and service credentials. Do not substitute private recordings, screenshots or live services for synthetic inputs. Replays use current helper code and cannot guarantee the historical scores or speed.
