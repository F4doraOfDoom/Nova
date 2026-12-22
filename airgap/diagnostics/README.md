# Check your on-prem model without sharing a screen

Use this **optional** test after the normal **Connection → Test and save** step. Freefall works without this diagnostic. All Python dependencies come from the extracted Windows ZIP.

## Start in Windows

1. Take the whole `diagnostics` folder from `airgap/diagnostics` in the [fork](https://github.com/F4doraOfDoom/freefall-airgap). Transfer it through the same approved process as the ZIP. Keep it beside the extracted `Freefall` folder. Do not place extra scripts inside the application folder.

```text
C:\Test\
    Freefall\
        Freefall.exe
        runtime\
    diagnostics\
        Check model.cmd
        check_model.py
        README.md
```

2. Open Freefall as the same Windows user who will run the check. Enter the private Chat Completions URL, exact local model ID and any required internal CA. Save a successful connection. If **App images** is turned off, the diagnostic sends only text. Close Freefall if you wish.
3. Double-click **Check model.cmd**. Review the displayed destination and model. To cancel, press Enter. To continue, type `TEST` and press Enter. Enter a session bearer key at the hidden prompt only if needed. Use a trusted HTTPS endpoint, especially with a key. Never put secrets on the command line.
4. Expect three numbered-control checks and, if enabled, three image checks. Each prints elapsed time and a result. Review the answers before using a real app. The test never executes a model response.

The test uses the saved connection, the same server restrictions and TLS checks, Freefall's prompt builder, transport and command parser. It sends a generated list of buttons with randomized numbers. In image mode it also sends an inline JPEG with a blue square in a randomized position. It does not open your apps, capture your screen, read live controls, record audio, store the key or change your settings. Your inference service may log requests. It requires the internal service and any internal DNS used by its name.

## Read the results

| Result | Next step |
| --- | --- |
| All selected examples matched | Try Preview on an empty, non-sensitive document. Check the proposed destination and controls before using Run in app. |
| Numbered controls matched but image targeting failed | Inspect the multimodal serving configuration, image template and coordinate handling. Try controls only while investigating. |
| Image targeting was skipped | Image support is unverified. Check whether Test and save switched to controls only or images were intentionally disabled. |
| Wrong target or unexpected format | Verify the exact deployed weights, model alias, chat template, response format and thinking settings. Repeat with more rounds. |
| The reply hit the output limit | If your server supports it, enable the request to disable thinking in Connection, save and retry. The package budgets 2,048 output tokens per turn. |
| HTTP, authentication or TLS error | Check the endpoint path, model ID, CA, clock, permissions and session key. If the gateway rejects streaming, turn off streaming in Connection and retest. Keep TLS verification enabled. |

A passing round requires a valid Freefall command for the correct numbered button or a single left click inside the square after coordinate conversion. A final `done` is allowed. Extra actions, incorrect clicks and missing proposals fail. This is a small compatibility check. It does not benchmark real applications, multi-step reliability, latency under load, microphone access or Windows capture permissions. Verify each intended application separately.

To test only text or change the round count, open PowerShell in the parent folder and run

```powershell
& '.\Freefall\runtime\python.exe' -I -B -u -X utf8 '.\diagnostics\check_model.py' --controls-only --rounds 5
```

Exit code 0 means all selected examples passed. Code 1 indicates a failed check. Code 2 indicates cancellation or invalid arguments. The diagnostic has no background service. Delete the `diagnostics` folder to remove it.
