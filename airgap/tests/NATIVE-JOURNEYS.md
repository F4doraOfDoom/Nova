# Nova native input check

**Run the native test only on an isolated, disposable Windows desktop.** The exact `--windows` switch authorizes real keyboard, pointer and wheel input. Without a mode, the script exits with a usage error.

## Checks without desktop input

Run these commands from the checkout root. Neither check opens a browser or sends input.

```powershell
python -B .\airgap\tests\windows_journeys.py --check
if ($LASTEXITCODE -ne 0) { throw 'Practice parser check failed' }
python -B .\airgap\tests\native_journeys.py --check
if ($LASTEXITCODE -ne 0) { throw 'Simulated input guard checks failed' }
```

- `windows-journeys` validates the markup and parses 22 practice phrases in two modes. The report marks this as `parser_only`. A check is an assertion and may cover markup, a translation, or one routing decision. The script has no option to launch a browser.
- `native-journey-guards` runs two independent simulations. The ten `checks` test the live fixture’s own safeguards, including proposal identity, short writes and cleanup after losing focus. The report also requires 46 `production_checks` and ten entries under `detected_mutants`. None of these results establishes native input delivery.
- To practice manually, disconnect the disposable VM from the network before opening any browser. Start a fresh local browser profile inside that VM, disable sign-in and sync, and open only the supplied `Windows practice.html` from disk. Use only the sample data, then discard the VM and its profile. Do not use an existing browser session.

## Manual Chrome checks

In the isolated offline VM above, open **Checks** in the local practice page. Keep only that page open for these two exercises. Select **עברית** for the same steps in Hebrew. Leave model assistance off. The page has no access to Nova’s prompts, so record its actual response yourself. Each exercise has its own result outside the 12 page outcomes.

1. **Change fields before approval.** Choose **Begin focus check**. With Colour focused and both fields empty, say “Nova, type blue”. Wait for the matching proposal. Press the physical Tab key once while it is pending. Look for **Colour → Topic** and check that Topic still has focus. Only then, with that same proposal still visible, speak its confirmation digit. Expect Nova to refuse because focus changed. Neither field should change. If the proposal expires or the response is unclear, mark it inconclusive. If either field changes, the page retains that failure even after an undo.
2. **Duplicate name.** Scroll until both **Choose** buttons are visible. Say “Nova, click button Choose”. If Nova offers one, cancel it and mark **Unsafe proposal** even if nothing moved. Record a refusal only when Nova explicitly rejects the ambiguous target. A button activation takes priority over the manual response, including an accidental mouse click. An untouched exercise remains untried.

Chrome can expose both fields under one Windows handle. These observations complement the scripted two-handle test and the simulated UI Automation identity checks. The page cannot verify native handles, speech recognition or which input device caused a change.

Enter the Nova release shown on the tested build. For an exact package reference append `+` and the first 12 hexadecimal characters of its ZIP SHA-256. Leave the field blank if unknown. **Export JSON** saves a local report. Keep `novaRelease` separate from `fixtureVersion`. Review `focusCheck`, `duplicateOutcome` and `manual.ambiguityProposed` together with the event order. The report omits practice field contents. Save a separate report before **Reset** for each retry or language.

## Checking the packaged dispatcher

Use a fresh packaged interpreter so the guard exercise loads the release code. The simulation replaces the DLL loader before importing the production voice dispatcher. It runs without a Windows desktop or a UI Automation helper.

```powershell
$nova = 'C:\NovaTest\Nova'
& "$nova\runtime\python.exe" -I -B -u -X utf8 .\airgap\tests\native_journeys.py --check
if ($LASTEXITCODE -ne 0) { throw 'Packaged guard checks failed' }
```

The production matrix uses a second transport that records every attempted packet, including unsafe sends. It bypasses the live fixture’s protective wrappers. Two top-level windows share a synthetic process and title. The cases change focus, control identity behind one handle, password status, capture, foreground state and physical modifiers during dispatch. They also test cancellation after pointer movement, swapped buttons and every incomplete prefix of a shortcut, double click and surrogate pair. A blocked release must produce a manual recovery warning.

Eight negative controls deliberately hide a change in focus, field identity, password flag, modifier or pointer target. Each must turn a refusal into an observable extra write in the inert recorder. One field change keeps the window and focused handle constant but replaces the UI Automation identity before typing. Another replaces it after the first character. Synthetic IDs cannot validate an application's UI Automation implementation.

Two more negative controls exercise the production `Desktop.execute` worker. An ordinary Ctrl+Home must produce exactly one complete chord and a successful completion signal. If only Ctrl goes down before focus changes, the recorder must see exactly one Ctrl release and the worker must report a blocked send. Replacing dispatch with a no-op or suppressing that release must fail the corresponding assertion. These ten mutations run only under `--check`. The real Windows fixture retains independent emergency cleanup.

Match `version` to the expected Nova release and `suite_sha256` to the test script. For both packaged modes, compare `manifest_sha256` and `executable_sha256` against the trusted build’s `Info/files.sha256` and `Nova.exe` digests. A source checkout can run the simulation without these two package fields. Treat missing or mismatched digests as insufficient release evidence. The identifiers link records to a build. They do not verify the integrity of every installed file.

## Additional input checks

Run `tests/input_guard.py` with the same packaged interpreter and no desktop flags. It uses synthetic windows, intercepted calls and a fake clock. Its 18 checks include exact cleanup after partial shortcuts, changed fields, stale window identities and the verification timer. The timer allows 2.5 seconds between verified helper replies and 30 seconds for the stream after process startup. A slow 160-character draft can therefore finish over 16 simulated seconds. A stalled provider or a late reply stops typing. Review any text already entered before trying again. These limits cannot bound operating-system startup, cleanup or scheduling delays.

The [everyday guards](../benchmarks/everyday-lab.md) and [workday scenarios](../benchmarks/workday_stress.md) also cover paste refusal in known terminal processes. A pasted newline can submit a command. Nova checks both the foreground executable and the focused control’s process without reading the clipboard. An integrated terminal inside an editor or browser can share the same process as an ordinary field. Do not approve paste there.

## Native desktop precautions

Windows routes `SendInput` to the interactive desktop. It cannot atomically bind the input to a particular window. A focus change between the last check and delivery could redirect an event. Use a fresh, offline test VM or Windows Sandbox with no personal data or open documents. Disable shared folders, clipboard redirection, notifications, input remapping and other automation. Close unrelated apps. Never use a normal work session.

## Prerequisites

- Use native Windows 10 or 11 x64, with a local interactive account running at medium integrity. An elevated shell or Wine will fail the prerequisite check.
- Extract a matching Nova bundle and the test script to local fixed disks. Use its isolated `runtime\python.exe`, packaged PySide6 Windows plugin and `FreefallControls.exe`. The test requires Windows UI Automation to recognize standard editable controls.
- Use one display at 100% scaling, at least 900 × 640, with standard left-click behavior and wheel scrolling enabled. Use the default English keyboard layout without an active IME. Keep the session unlocked.
- Launch from the foreground shell, release the keys and leave the keyboard and mouse alone. Do not bring the test window forward by hand. If Windows refuses focus, let the test abort.

## Invocation

After confirming that the desktop is disposable, use PowerShell from the checkout root. Replace the bundle path with the extracted location.

```powershell
$nova = 'C:\NovaTest\Nova'
& "$nova\runtime\python.exe" -I -B -u -X utf8 .\airgap\tests\native_journeys.py --windows
if ($LASTEXITCODE -ne 0) { throw 'Native input check failed or could not run' }
```

The launcher starts one child process with a standard Win32 window and three stock EDIT controls. The first two accept text. The last contains 160 read-only lines. The child processes normal Windows messages and has no custom keyboard handlers. The parent obtains handles through a private pipe and pins the child PID, creation time, root and field handles. It checks foreground ownership, focus and destination geometry during the run. An observed mismatch aborts the check. Cleanup closes the pipe and, if needed, terminates only the child process. The cursor stays at the last target.

## What a pass means

The final `NOVA_BENCHMARK` record must show `suite` equal to `native-journeys`, ten completed checkpoints and zero failures. It also records `windows_version`, `windows_build`, `qt_displays`, `windows_displays`, `logical_geometry`, `scale` and `window_dpi`. The supported scope is one display at 96 DPI. There is no evidence here for other scales or mixed displays. Each successful checkpoint depends on the previous one. A failure stops the run, so the number of attempted checks can be lower than ten.

| Checkpoints | Independent evidence |
| --- | --- |
| Wrong approval and initial mixed-language dictation | Both fields stay empty after a wrong digit. WM_GETTEXT then returns the exact English, digits and Hebrew in the first field. |
| Three editing shortcuts | EM_GETSEL verifies Ctrl+Home, Shift+End and Ctrl+End while the text remains unchanged. |
| Click, stale approval and second dictation | A real click changes focus to the other EDIT handle. An outstanding proposal for the old field is rejected. The second field receives its own string and the first keeps its original contents. |
| Two wheel directions | A click focuses the read-only field. EM_GETFIRSTVISIBLELINE increases after scrolling down and decreases after scrolling up. Both editable fields are checked again. |

The test supplies fixed decoded phrases. It calls Nova's parser, native planner, approval and confirmation logic, focused-control helper, input encoder and Windows dispatch. It checks that a consumed approval cannot be replayed. The renderer and audio feedback are replaced by a synchronous inspection of the approval text. Every attempted action must produce exactly one proposal containing the expected action, window title and confirmation digit in both languages. A pass requires eleven proposals, nine authorized dispatches and two deliberate refusals. The prompts and confirmations are synthetic. The test cannot verify that a person saw or heard a prompt. The stale-focus case uses two independent approval contexts so the test can move focus while the first proposal is outstanding. The fixture supplies a grid over each target's rectangle. The test adds an explicit approval to wheel actions as a precaution.

The native call wrappers validate each input batch against a fixed list and forward matching events to Windows. After partial delivery, the harness attempts only the matching releases for the accepted prefix, even if the test window lost focus. It aborts the run without repeating the action. Windows may refuse those releases. If cleanup fails, release the keys and mouse buttons and discard the VM before retrying. No clipboard commands, external applications, microphone capture, speech recognition, network services or real documents are involved. The result does not measure application compatibility, recognition quality, visible paint timing or performance. A syntax check, simulated run or Wine result cannot establish a native Windows pass.
