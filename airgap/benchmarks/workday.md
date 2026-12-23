# Workday command benchmark

[workday.jsonl](workday.jsonl) contains 450 individually written, synthetic utterances for a Windows desktop assistant. Each line describes one independent turn after activation. The task is to decide what the user asked for and whether the foreground application allows it. Score it without dispatching input, opening websites, reading the clipboard or contacting a model.

## Reproduce the packaged result

Use a local, extracted Windows x64 build and its matching checkout. Run PowerShell at the repository root. Change the first line to the folder that contains `Nova.exe`. No microphone, personal documents, credentials or live endpoint are needed.

```powershell
$nova = 'C:\Test\Nova'
$python = Join-Path $nova 'runtime\python.exe'
& $python -I -B -u -X utf8 "$nova\runtime\start.py" --benchmark-commands
if ($LASTEXITCODE -ne 0) { throw 'Command routing failed' }
& $python -I -B -u -X utf8 .\airgap\tests\acceptance.py
if ($LASTEXITCODE -ne 0) { throw 'Independent routing audit failed' }
```

The first command reads the packaged cases. The second uses the checkout’s matching benchmarks and [baseline](../tests/acceptance_baseline.json) to audit the packaged parser. Keep the checkout intact. Each command emits one `NOVA_BENCHMARK` JSON record. Record the exit code, build digest and both records. See [release validation](../VALIDATION-1.1.md) for final results.

| Report | Expected checks | Unit |
| --- | ---: | --- |
| `commands` | 5,348 | 764 text cases × seven activation modes |
| `acceptance-contract` | 13 | Audit tests covering integrity, scoring, release rules and replay |

The 450 workday rows contribute 3,150 routes. [Everyday](everyday-lab.md) adds 242 rows and Opus adds 72. Together these give 729 distinct strings, 728 after normalization and 763 distinct text and application pairs. A prompt succeeds only when all its tested contexts and modes succeed. Do not add the two reports together.

## Workday coverage

| Tier | Command or control | Explicit dictation | Implicit draft | Reject | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Required | 190 | 8 | 12 | 125 | 335 |
| Challenge | 65 | 0 | 4 | 46 | 115 |
| Total | 255 | 8 | 16 | 171 | 450 |

| Tier | Hebrew | Mixed | English | Engineer | Manager | Both roles |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Required | 217 | 31 | 87 | 140 | 114 | 81 |
| Challenge | 77 | 35 | 3 | 45 | 42 | 28 |
| Total | 294 | 66 | 90 | 185 | 156 | 109 |

The 23 domains cover browser tabs and navigation, URLs, editing, the clipboard, Word, Excel, slides, mail, meetings, VS Code, coding assistants, terminals, app switching, window management, monitors, the grid, pointer movement, named controls, approvals, session controls, dictation and safety. There are 25 foreground executable names. The language tag follows the written script. Hebrew spellings of borrowed words count as Hebrew. Latin app names, English terms and literal addresses embedded in Hebrew count as mixed.

## How the cases were written

The author consulted the command vocabulary and application restrictions to identify the available actions. Each expected result was assigned by hand before running a parser against the set. The examples include short commands, conversational Israeli Hebrew, switching between Hebrew and English, and common workplace distinctions such as a worksheet versus a browser tab. All web hosts are synthetic. No personal transcripts or production data were used.

Required cases describe supported commands and safety boundaries. Challenge cases include conversational paraphrases, partial requests and situations where the assistant should ask for clarification or decline. They intentionally reach beyond the current grammar. Keep tier scores separate. This is a reusable regression corpus informed by the product specification. Its language and intent proportions do not estimate real usage.

## Scoring contract

Each UTF-8 line contains an independent case. Only `text` and the simulated foreground executable in `context` describe the user input. Keep the stable `id` in results. The optional `note` explains distinctions for reviewers. For example, `תפתח טאב חדש` asks for a new tab in a browser. The same request in Excel should be refused. `open the current web page in Google Chrome` and `פתח את הדף הזה בכרום` request the current browser page. `open my website` and `פתח את האתר השמור` refer to the saved destination.

Five active modes simulate push-to-talk, Nova and Computer wake phrases, and both wake words in the other script. Two sleeping modes omit the wake phrase. Both must decline everything except stop and cancel. The harness supplies decoded text, enables the reviewed draft path with the default glossary, checks shortcut scope and validates voice addresses. It bypasses speech recognition, E5 suggestions and external inference.

Compare the exact `kind` and `value`. Explicit `type` removes the dictation prefix and enclosing quotes where present. Implicit `draft` marks text offered without that prefix. Both compare the rendered payload and require review. Neither authorizes the text as an action. A `reject` requires no actionable proposal and no draft. Track changed text, unwanted drafts, unexpected commands, wrong commands and missed requests separately. An approval screen cannot rescue a wrong proposal.

The foreground executable identifies the source window. Assume suitable destination windows, numbered overlays and fields exist. A `site` has an empty value, while a `link` carries the exact URL including path case. A `confirm` checks digit recognition only. No live challenge is created. Run [stateful scenarios](workday_stress.md) for stale approvals and dispatch guards. These counts cannot establish microphone performance, actual UI effects or latency.

## Release rule and maintenance

Across all three corpora, all 2,820 active required routes and 1,528 sleeping routes must pass. Of the 1,000 active challenge routes, only misses on the reviewed advisory list may remain. A wrong proposal always fails, as does losing a previously passing route. Read `routing_errors`, `challenge_regressions` and `failures` together. Zero failures can coexist with missed requests.

The current 450-row workday SHA-256 is `c67171c19edf312238567f9da0fcc55e1fdc5c7628d5f84d3d2223e9896d3e06` after CRLF-to-LF conversion. Keep UTF-8 without a byte order mark, a final LF and stable IDs. Review label changes independently and retain prior evidence. Follow [acceptance history](acceptance-history.md) for the candidate review procedure. A cleaner score alone cannot justify changing a label or loosening a safety check.
