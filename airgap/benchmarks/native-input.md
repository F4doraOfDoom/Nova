# Windows client input checks

## Which path runs

Nova’s everyday voice controls send desktop input through `offline/voice_win.py`. The controls executable also provides read-only focus, document and label helpers for that path. Meeting recording does not use the Rust client to control another application.

The separate **Test a real window** check uses the retained Freefall session client in background mode. It launches a disposable test pad, types `OfflineOK` and checks the pad’s own exit status. The routine offline protocol check uses simulated input. The retained Drive mode is exercised by the opt-in stroke tests. These client checks cannot establish that everyday voice commands work.

## Acting clients

`build_controls.py` applies the Windows patches to isolated upstream copies and inserts `launcher/target.rs` into both clients.

- A bound session identifies the selected root window by handle, process ID and process creation time. Capture and accessibility filter out sibling windows. Drive requires this exact foreground window. An owned dialog needs its own approval.
- Background keyboard messages require a real focused control in the approved window. Raw characters require an enabled, visible, writable native EDIT child without the password style. A missing or changed focus stops delivery. Explicit accessibility actions use their own control references and ancestry checks.
- Background pointer messages must stay on one visible destination for a stroke. An interrupted press requests `WM_CANCELMODE` on the original verified control. The client skips the remaining gesture and avoids posting a synthetic button-up to finish the click.
- Drive checks the foreground, pointer targets, button mapping, modifiers and input monitor before each new input batch. Raw typing also requires a focused, writable UI Automation Edit or Document with ValuePattern. The client rechecks that same element for every character. Some editors lack this evidence and will be refused.
- For swapped buttons, Drive tracks the physical button that went down. Partial cleanup credits only accepted releases. Pending key-up records survive a failed cleanup so the session can retry releases without replaying typed text or moving the pointer.

## Evidence and limits

Run the seven focused host regressions in a prepared, patched client copy with a disposable Cargo target directory.

```sh
cargo test --locked --offline -p freefall-windows --lib nova_tests
```

They simulate interrupted clicks, missing or changed focus, an interrupted Unicode pair, partial cleanup, swapped-button release, a modifier change between drag batches and a field change between characters. These tests inject no operating-system input. Cross-compilation checks Windows API signatures only.

On a disposable Windows desktop, use the packaged interpreter with [desktop.py](../tests/desktop.py) and [strokes.py](../tests/strokes.py). Review the scripts and their `--windows` options first. Record the Windows version, build, input settings, observed pad results and any skipped cases. Keep real work and sensitive data out of that desktop.

Windows can deliver messages already queued before cancellation. A custom control can ignore cancellation or act on button-down. A single SendInput batch can contain a complete drag. Checks run between batches and cannot retract accepted records. The low-level monitor counts user key presses, button presses and scrolling during dispatch. A programmatic stop sent through the session can wait behind a synchronous operation. A hung accessibility provider, abrupt process termination or Windows blocking a release can leave cleanup incomplete. Inspect the target and keyboard state after interruption before retrying.
