# Meetings UI stress benchmark

[meeting_stress.py](../tests/meeting_stress.py) drives Nova’s Windows Qt interface with generated Hebrew and English text. It exercises the real consent dialogs, event queue, background jobs, pause controls, note preparation and response validation. It runs Qt offscreen in a temporary profile. All microphone, WAV, export, model request and desktop input boundaries use test doubles. No personal recording, account or gateway is needed.

## Run

Use the extracted Windows build with the matching `tests` folder beside the program. From their parent folder in PowerShell, run the default suite.

```powershell
$py = '.\Freefall\runtime\python.exe'
& $py -I -B -u -X utf8 .\tests\meeting_stress.py
if ($LASTEXITCODE -ne 0) { throw 'Meetings benchmark failed' }
```

To run 1,080 simulated recorder sessions in one window, use 20 rounds. The complete suite then has 1,132 checks. Each round covers all 54 combinations. The seed sets the order of sessions, which pause control is used and how often the recording pauses and resumes. Reuse both arguments to repeat the sequence. Worker scheduling can vary.

```powershell
& $py -I -B -u -X utf8 .\tests\meeting_stress.py --record-rounds 20 --seed 0x4D454554
if ($LASTEXITCODE -ne 0) { throw 'Meetings soak run failed' }
```

For a single regression, append a test name such as `MeetingUI.test_quick_repause_with_queued_resume_ack`. Use the full suite when comparing builds.

## Read the results

The process returns a nonzero status on failure. The final line begins with `NOVA_BENCHMARK ` followed by a JSON object. Keep that line and the build identifier for comparisons.

| Field | Meaning |
| --- | --- |
| `checks` | One per independent scenario or matrix case. The default suite has 106 checks, including 54 recorder combinations. Each additional round adds 54. |
| `failures` | Failed assertions and errors. The detailed test output identifies the affected flow and parameters. |
| `seed`, `record_rounds` | Inputs for reproducing session order and the number of recorder rounds. |
| `recordings`, `imports` | Calls to the simulated recorder and WAV reader, including intentional failures. |
| `model_requests` | Intercepted requests, including error responses and multiple sections of a long transcript. |

The recorder matrix combines three recognition modes with startup, recording and paused states. It stops through the main button, the floating button, closing the floating bar, the footer, a simulated shortcut message or closing the main window. Additional cases exercise declined consent, tab changes, stale callbacks, final words after a normal stop, cancellation, 1,024 queued lines, edits and exports, a changed transcript during generation, malformed model replies, HTTP errors and retries. The privacy checks inspect the task editor, activity log, check output, footer and benchmark history for generated markers.

Mixed Hebrew and English cases exercise edits, headings, timestamps, technical identifiers and the text handed to the export function. Simulated audio loss must remain visible after a local retry, in the consent dialog, in the summary request and in both export calls. Changing the partial-recording status during review must block the request.

Use these results for UI regressions. No real microphone, live speech, native hotkey registration or saved model participates. The checks inspect export arguments without opening a saved file. They cannot establish transcript accuracy, real device timing, document rendering or model quality. See [meeting content review](meeting_content.md) for the separate synthetic transcript checks and bilingual human rubric.
