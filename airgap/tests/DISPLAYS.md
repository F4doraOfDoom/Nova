# Desktop control on multiple monitors and Remote Desktop

**Qualification is pending.** The synthetic tests below exercise decisions and intercepted input. No Windows machine, display scale, capture path or Remote Desktop client is certified by this document.

## What to expect

Keep the desktop visible and unlocked. Leave Nova’s bar uncovered. After a session or layout change, start control again and check the display numbers. Reissue the command and approve only a new, correct proposal. If the target moves or the crosshair is missing or wrong, cancel. Ctrl+Alt+F10 stops desktop control. It cannot undo delivered input.

Nova compares Windows monitor identities, primary status, physical bounds and scale against Qt’s display list. For reviewed pointer actions it also checks that the overlay painted the proposed point on the correct display at the expected DPI and that the target window stayed in place. Windows receives physical coordinates, including negative ones. The input worker checks the interactive desktop and native monitor map again during dispatch, including after a pointer move and between typed characters. Changes observed by Windows can invalidate a pending action even if the previous geometry returns.

For Remote Desktop, Nova requires active session information and notification registration. Before sending desktop input it checks a 4 × 4 pixel patch at the center of its own visible bar for a usable capture. The patch stays in memory and is discarded. Covered, missing or black samples can block input. This probe does not prove the target application can be captured or that the remote client is displaying current pixels.

**Minimized and hidden Remote Desktop clients are unsupported.** A client can stop presenting frames while the host keeps an active session and readable, stale pixels. Stop control before minimizing or disconnecting. Use the local console when the remote session, scale, capture or foreground cannot be verified. No Windows input method can eliminate the interval between the last check and delivery.

## Source and packaged regression checks

From the `airgap` directory with the source environment prepared, run

```bash
PYTHONPATH=.:../src python -B tests/test_display_guard.py
```

The Windows QA kit includes `tests/test_display_guard.py`. The packaged verifier runs all 11 synthetic tests. To isolate this suite against an extracted release, run from the parent of `Nova`

```powershell
& .\Nova\runtime\python.exe -I -B -u -X utf8 .\tests\test_display_guard.py
if ($LASTEXITCODE -ne 0) { throw 'Display regression checks failed' }
```

Run the [packaged verifier](../UPDATE.md#6-verify-on-an-isolated-windows-test-desktop) separately on its single 100% display. Do not change the native fixture’s prerequisites for these checks.

## Physical Windows matrix

Use a disposable standard-user profile and local sample data. Close unrelated applications. Disable clipboard and drive redirection. Keep Internet access blocked. For remote trials allow only the approved private RDP route. Use machines and clients authorized for the exercise. Keep private logs on site. Record the exact ZIP SHA-256, OS build, client version, connection type, each physical resolution, Windows scaling, primary monitor and relative layout.

Run each row on **both Windows 10 and Windows 11 x64**, first with typed Preview, then hands-free and F8 where audio is available. Record microphone failures separately. Use the same two disposable targets throughout, such as two local editors with distinct sample titles and a harmless button in a sample application. Choose a button whose activation has a visible, reversible effect. Count activations by inspecting the destination independently of Nova’s status.

| Trial | Procedure | Required evidence |
| --- | --- | --- |
| Console baseline | One display at 100%. Use Show screens, grid, a named button, scrolling and a short draft. Check each proposal and choose Run, then repeat with Cancel. | The crosshair covers the intended control, the correct destination changes once and cancellation causes no change. |
| Mixed scales | Extend the desktop to a second display at 125%, 150% and 200%. Place it left of the primary and then above it, with offset edges. Use each display by number. Try the first and last grid cells and named buttons near each screen edge. | No misplaced marker, action on the other display or input through a gap. Record the intended and actual display and target for each trial. |
| Move and resize | Drag the target window across displays between commands. Then move or resize it during a pending click, including a move that leaves the pointer inside the same control. | A fresh proposal follows the target. The previous click must be refused. Confirm no old action on either display. |
| Scale, primary and hot-plug | With an approval pending, change scale, change the primary or disconnect a display. Restore the old layout before another trial. | Control stops. Restoring geometry never revives the old approval. Restart and repeat the baseline with fresh numbering. |
| Lock and switch | Lock the workstation while a proposal is pending. Unlock and attempt the old approval. Repeat while the disposable editor is receiving a long draft. | No old approval works. Already delivered characters may remain. Check that no remaining text resumes after unlock and no modifier is stuck. |
| Active RDP | Repeat the baseline and mixed-scale trials in a visible, unlocked RDP session. Check microphone redirection, the local label reader and Offline check → App images independently. | Confirm the actual effect at the client and on the host. A successful text command cannot establish capture support. |
| RDP loss | In the disposable session, leave a proposal pending, disconnect, then reconnect with identical resolution. Repeat at another resolution. Test minimizing the client separately with **no approval or input while hidden**. | Disconnect invalidates the proposal. Record whether minimizing caused capture or session loss, whether control stopped and whether the bar remained readable. Treat a surviving session as unsupported for minimized use. Stop and restart before any new action. |

Stop the trial on any unintended input. Record each result as pass, failure, unsupported or unverified with the observed behavior and failure message. Keep latency and correctness separate. Report support only for the exact tested configurations. A stale approval, wrong target or dispatch after detected capture or session loss blocks qualification.

The Windows checks use [input desktop information](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getuserobjectinformationw), [session queries](https://learn.microsoft.com/en-us/windows/win32/api/wtsapi32/nf-wtsapi32-wtsquerysessioninformationw) and [session notifications](https://learn.microsoft.com/en-us/windows/win32/api/wtsapi32/nf-wtsapi32-wtsregistersessionnotification).
