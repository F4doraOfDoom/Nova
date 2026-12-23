# Check your on-prem model

This optional diagnostic sends generated English and Hebrew prompts to the connection saved in Nova. It never executes replies, records audio, reads live app controls or captures your screen. Your inference service may log requests.

## Start in Windows

1. Copy the complete `diagnostics` folder from the same [fork](https://github.com/F4doraOfDoom/Nova) release beside the extracted `Nova` folder. Keep both folders intact.
2. In Nova, use **Connection → Test and save** with the approved endpoint, model ID and any internal CA. Use HTTPS for credentials.
3. Double-click **Check model.cmd**. Verify the destination, model and request count. Press Enter to cancel or type `TEST` to continue. Enter an optional key only at the hidden prompt. A site launcher can supply `NOVA_BEARER` with `NOVA_ENDPOINT` matching the saved URL.

## Choose a profile

| Options | Generated requests |
| --- | --- |
| Default | Three numbered-control tasks per language. With **Send app images** enabled, three additional JPEG tasks per language. Each task takes one or two requests, for 6–12 text requests or 12–24 requests with images enabled. |
| `--controls-only` | Skip image tasks even when enabled. |
| `--rounds 1` through `--rounds 5` | Set preview rounds per language and task type. Defaults to three. |
| `--intents-only` | Send only 56 fixed text classification requests. |
| `--with-intents` | Add those 56 requests once to the selected previews. |

For example, run either command from the parent folder in PowerShell.

```powershell
& '.\diagnostics\Check model.cmd' --intents-only
& '.\diagnostics\Check model.cmd' --controls-only --rounds 1 --with-intents
```

## Read the result

A preview requires one press on the requested randomized fruit control or one left click near the center of the blue square. A nonempty `done` summary must follow in the same reply or on the next turn with the simulated action confirmed. A repeated action fails.

The image task places an 80 × 80 blue square in an 800 × 480 JPEG. Nova converts the model’s normalized coordinates to image pixels. Each axis must be within **8 pixels of center**, inclusive. A 9-pixel error on either axis fails the trial even when the click lands inside the square. A single failed trial fails the check.

The connection test checks whether the model can read a sequence of colors when images are enabled. This diagnostic also checks aim. Neither establishes accuracy on small controls or scaled displays.

The classifier checks all 24 desktop commands per language. Four additional prompts per language cover negation, ambiguity, multiple actions and an unsupported request. Only `0` counts as refusal. Each reply must contain one number.

Exit code 0 means every selected check passed. Code 1 indicates failure. Code 2 indicates cancellation or invalid options. A transport or format error can stop the run early. Check the model ID, chat template and image settings on failure. Passing these generated checks leaves real Windows behavior and microphone performance unverified.
