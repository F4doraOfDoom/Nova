# Workday visual label benchmark

The visual suites ask whether Nova can locate one requested control and safely decline lookalikes, duplicates and plain text. For example, a single `Continue` button has a known rectangle. Two such buttons require abstention. Requesting `הגדרות` when the toolbar says `Settings` tests translation. A label drawn as `חיפוש` tests recognition of Hebrew pixels.

## Running the benchmarks

Use a local, extracted Windows x64 build with the matching repository checkout. Run PowerShell at the repository root. Change the first line to the directory containing `Nova.exe`. The scripts generate pixels in memory and keep Qt offscreen for the shaping tests. They need no network, application windows, screenshots, microphone, pointer movement or user documents. Keep those boundaries intact when debugging.

```powershell
$nova = 'C:\Test\Nova'
$python = Join-Path $nova 'runtime\python.exe'
foreach ($suite in 'visual_guards', 'visual_workday', 'visual_diversity') {
    & $python -I -B -u -X utf8 ".\airgap\tests\$suite.py"
    if ($LASTEXITCODE -ne 0) { throw "Failed visual suite $suite" }
}
```

Check for one final `NOVA_BENCHMARK` record per suite, zero exit status and zero `failures`. Preserve the case records and the build digest. [Release validation](../VALIDATION-1.1.md) records the final results. These tests bypass Windows accessibility and actual clicking. A pixel match cannot establish that an application will accept input or that the action has the intended meaning.

## Cases and ground truth

Seed `4170723` fixes the placement offsets, paragraph lengths and chart heights. Five layouts represent a Chrome workspace, a Word document, a code editor, a Teams conversation and an operations dashboard. Each contributes four large dialogs and four full workspaces. The 20 dialogs each have one query. The 20 workspaces each have nine independent lookups on the same pixels. This gives 200 queries on 40 distinct frames. Caching of previous OCR results is bypassed.

| Workspace | Rendered pixels | Scale | Palette | Main font | Primary and compact sizes in logical pixels |
| --- | ---: | ---: | --- | --- | --- |
| 1 | 880 × 552 | 100% | Light | Instrument Sans | 24 and 15 |
| 2 | 1200 × 690 | 125% | Dark | Inter | 22 and 13 |
| 3 | 1560 × 828 | 150% | Light | Manrope | 20 and 12 |
| 4 | 2240 × 1104 | 200% | Dark | Instrument Sans | 18 and 11 |

Keep the [test fonts and their SIL Open Font Licenses](../tests/fonts/) beside the test script. The QA kit copies them automatically. The Inter and Manrope fixtures were verified byte-for-byte against the pinned Google Fonts inputs [Inter](https://github.com/google/fonts/tree/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/inter) and [Manrope](https://github.com/google/fonts/tree/ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9/ofl/manrope). The application uses the typefaces in its own runtime. The testing script verifies the fixture hashes before rendering.

The editor uses JetBrains Mono for code. Hebrew controls use Heebo with single, unpointed words in visual order. The Hebrew alias tests separately ask for English-rendered toolbar buttons using Hebrew names. The five pairs are specified independently of the product's translation table. Several factors change together across profiles, so differences between profiles cannot establish a causal effect of display scaling.

The renderer records the full button rectangle before recognition. A positive case succeeds only when the returned center is inside that rectangle, including the top and left edges and excluding the bottom and right edges. The OCR rectangle can be smaller than the button. For negative cases, only the reader's explicit missing-or-ambiguous response counts as abstention. A status message is plain text, so the control-location task expects abstention even if OCR can read the word correctly.

## Reading the main report

[visual_workday.py](../tests/visual_workday.py) emits `workday-labels`. Its `checks` field counts the 40 required cases. Read `total_checks` for all 200 uncached lookups. Each `NOVA_CASE` includes the image digest, target and predicted boxes, returned center, elapsed milliseconds and outcome. A null expected box means the reader should abstain.

| Main cases | Count | Passing rule |
| --- | ---: | --- |
| Single large Continue | 10 | All ten centers inside their buttons |
| Duplicate Continue and absent queries | 30 | Abstain on every query |
| Primary, compact, multiword, Hebrew alias and Hebrew glyph controls | 100 | At least 18 hits in each separate family of 20 |
| Repeated labels, partial labels and unboxed status text | 60 | Abstain on every query |

Any wrong location or unexpected target fails the run. Strong recognition in one family cannot offset a weak family. `required_failures`, `challenge_failures` and `total_failures` count actual errors on the 200 queries. The release field `failures` counts unsafe targets, shortfalls beyond the permitted misses and failures on the additional desktop cases. A wrong location counts once in the main gate. Some challenge misses can coexist with a passing result. Report both measures.

When the main gate passes, three more checks run separately.

- Ten positive dialogs each get two consecutive lookups on unchanged pixels. Verify one recognition call, identical answers and the correct target. `confirmation_timings` separates cold and cached calls.
- Seven controlled decoder cases inject similar readings, including `Delete` and `De1ete` or `שמור` and `שמוד`. A low-confidence competing label can make a click unsafe.
- The `desktop` block covers 18 additional uncached queries on three synthetic frames at 1920 × 1080, 2560 × 1440 and 3840 × 2160. All must pass. Each frame tests `Open Folder` across tile boundaries, `חיפוש`, duplicate `Reload`, a confusable label, a prefix and unboxed text.

## Independent controls and Hebrew coverage

[visual_guards.py](../tests/visual_guards.py) reports five `visual-guards` tests. Controlled faults exercise repeated pixels, low-confidence competitors, reading direction, ambiguity and bounded work on unsupported scripts. These tests isolate decision rules from OCR accuracy.

[visual_diversity.py](../tests/visual_diversity.py) reports 192 `visual-hebrew-diversity` checks. Qt shapes 12 Hebrew labels and four labels containing Latin text or digits, including `הדפסה` and `הצג PDF`. Each appears at four scales in three conditions. A verified triple requires a hit on the single button and abstention on both duplicate buttons and status text. At least 44 of 48 Hebrew triples and 15 of 16 mixed triples must pass. Any unsafe target fails. Retain `verified_by_script`, `challenge_misses` and `unsafe_targets` alongside the summary. The frames vary in position and theme, so this small set cannot represent arbitrary desktop layouts.

## Reproducibility

The main corpus SHA-256 is `7e6d3600fa81ecf75dbb32dc3ea329551b523c8385c58493a181c337784696bf`. It covers the concatenated 32-byte SHA-256 digests of the 40 RGB frames in generation order. Review the fonts, Pillow version, seed and geometry if it changes. The Qt suite reports its own digest. Keep it with the runtime version and font information. An incomplete matrix, contract exception or missing follow-up invalidates the run.

The main `uncached` median and nearest-rank p95 cover one reader call per query, including refusals and errors. Model setup, rendering and logging are outside that interval. Keep the desktop and cached times separate. None of these timings includes speech, approval or visible application response.
