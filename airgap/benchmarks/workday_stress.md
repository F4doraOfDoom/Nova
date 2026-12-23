# Desktop voice workday benchmark

[workday_stress.py](../tests/workday_stress.py) replays **3,648 stateful scenarios** on a synthetic Windows desktop. It checks what Nova proposes, where the action goes and what the user would have to approve. The [workday command corpus](workday.md) separately measures interpretation of individual phrases.

## Run the benchmark

Use an extracted Nova x64 build and its matching checkout. In PowerShell at the repository root, point `$nova` at the folder containing `Nova.exe`.

```powershell
$nova = 'C:\Test\Nova'
& "$nova\runtime\python.exe" -I -B -u -X utf8 .\airgap\tests\workday_stress.py
if ($LASTEXITCODE -ne 0) { throw 'Desktop voice workday benchmark failed' }
```

Expect a zero exit code and a final `NOVA_BENCHMARK` JSON record with `suite` set to `workday-state`, `checks` equal to 3648 and `failures` equal to zero. Each check counts one scenario, regardless of its number of turns or assertions. An expected refusal passes only when Nova refuses without the prohibited input. A scenario that fails multiple expectations contributes one failure. The record also gives turn counts and totals by scenario family. On failure, the log shows the first two failing examples per family with their scenario numbers, inputs and tracebacks. Rerun the same revision and runtime to reproduce the order.

## Coverage

| Scenarios | What the checks exercise |
| ---: | --- |
| 4 | Handwritten journeys through Office, coding tools, browser navigation and recovery from refused Windows input. Checks include slide, sheet and tab positions, focus, minimize and restore, launch arguments, rejected addresses and partial key releases. |
| 980 | 35 browser and workplace shortcuts across 14 foreground windows with instant switching on and off. A misleading title cannot give another process permission to handle a shortcut. Classic Outlook can compose with `כתוב מייל חדש`. Quoting the dictated words keeps them literal. |
| 108 | Numbered choices with duplicate apps, stale titles, recycled handles, unknown permissions, hidden windows and elevated processes. |
| 64 | Bind Claude, Claude Code, OpenCode or Terminal to either terminal window. Cancel, change focus or permissions, or replace the window, then retry and verify the destination. |
| 910 | Cancelled, expired, early, incorrect or repeated confirmations. Move the pointer, switch windows, change a field or revoke permission between approval and dispatch. |
| 294 | Bilingual drafts at 16, 48 and 160 characters, with malformed field data, password fields, cancellation, focus changes and replacement controls in the same window. Check the exact prefix accepted before interruption and the subsequent retry. |
| 112 | Opt-in mixed language drafts with built-in and custom vocabulary. Decline, retry and verify the reviewed Unicode text. Command words inside drafts stay literal. No draft appends Enter or sends a message. |
| 126 | Nine editing keys across 14 foreground windows. Check blocked password fields, changed field identity, verified retry and application restrictions on new lines. |
| 729 | Every first and second grid cell on three displays, with left, right and double clicks. Check negative coordinates, odd screen sizes, swapped buttons and wheel direction. |
| 36 | Switch windows with the pointer still over the previous app. Check all monitor pairs, both wheel directions, instant and approved switching, and a child window that changes owners before dispatch. |
| 9 | Test one, three and four pixels of pointer drift per axis. Only small shifts during typing are allowed. A click at the pointer or a scroll requires the original coordinates. |
| 228 | English and Hebrew named controls. Check opt-in access, ambiguous matches, covered targets, moved labels, low-confidence recognition and changed pixels before dispatch. |
| 1 | Fresh settings with no saved site or model. Unavailable actions must stay inactive, and canceling previews must leave no input. |
| 20 | Interrupt an instant action before its worker runs by changing focus or holding a mouse button, Ctrl or the Windows key. |
| 2 | Choose between two windows sharing a process and title but having different handles. A change of active window invalidates approval. |
| 15 | Change the target, resize a display or remove it during pointer actions on each of three displays. Include successful controls. |
| 5 | Delay painting an approval. Exercise early, canceled, superseded and stale-audio responses plus a timely confirmation. |
| 5 | Interrupt a field verification stream during bilingual typing. Check timeout, changed field and malformed responses, cleanup and retry. |

## What the result establishes

The fixed seed `0xD35C2026` varies scenario order, activation mode, wake word, phrasing, approval digits, interruption positions and targets. Each scenario starts with fresh state. Turns within it share window identities, aliases, approvals, focus, pointer position and draft buffers.

The test starts with decoded phrases. It uses Nova’s command selection, draft rendering, desktop controller, approval checks, app restrictions, control verification, input planning and Win32 input encoding. An independent recorder checks the resulting key presses and releases, UTF-16 units, mouse events and browser arguments. It checks the resulting state of the simulated desktop.

The clock and worker queue advance deterministically. Qt paint acknowledgements, window data, field identities, accessibility responses, pixel samples and OCR predictions are synthetic. The test intercepts native input, browser launch and helper subprocess calls. It requires no microphone, connection, installed Office apps, model or real desktop input. Use separate Windows integration, speech and timing tests for native application behavior, hardware, recognition quality, thread scheduling and latency.


## Reviewing a failure

For example, `switch to Chrome` followed by `window two` must bind to the chosen handle even if both windows have the same title. A later `close tab` approval must fail if focus moves to the first window. In the draft tests `בבקשה סכם קוד ריוויו 27` should produce the reviewed text `בבקשה סכם code review 27`. Compare the recorded destination, text and events, including any partial input before cancellation.

Use a disposable test account and the unmodified harness. Keep the input, browser and helper interceptors enabled. Stop on a missing report, nonzero exit, missing family or unexpected native side effect. Save the build digest, seed, scenario number, family parameters, traceback and final report. A scripted turn count cannot be interpreted as unique human utterances or successful live journeys.

The original 3,600 scenarios keep their seeded order. The final 48 cases were appended after that shuffle. Append future families in a way that preserves earlier replay identities, then review the per-family counts and release verifier together. See [release validation](../VALIDATION-1.1.md) for the measured results.
