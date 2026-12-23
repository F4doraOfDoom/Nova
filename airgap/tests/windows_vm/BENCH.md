# Run the Windows regression bench

Use a trusted macOS or Linux host with Python 3.11+, a [sealed disposable Windows x64 base](LAB.md), the [audio bridge](audio/README.md) built from this checkout, and a pinned Nova release ZIP. Keep all working directories private and outside Git. Set `NOVA_AUDIO_BIN` to the bridge build folder, put the trusted QEMU and TPM tools on PATH, and configure the GLib loader environment as needed. ISO creation uses `hdiutil` on macOS or `xorriso` on Linux. The bridge uses the launcher's Python unless you pass `--bridge-python /absolute/path/to/python3`.

Run from `airgap/tests/windows_vm`. Set `ZIP`, `BASE` and `LAB` to absolute physical paths. Set `PIN` to the independently obtained 64-character SHA-256 of the release ZIP. Use an existing private directory for `LAB` and a new child name for every cold run.

## Cold smoke test

```sh
umask 077
python3 -B bench.py "$ZIP" --sha256 "$PIN" \
  --base "$BASE" --run "$LAB/run-001" --scenario smoke
```

The launcher checks CPU support, then builds a fresh read-only test CD while `lab.py` verifies the base and boots a disposable overlay. It checks QMP identity, disabled networking, display and optical drive, and pairs the synthetic microphone bridge with that boot's UUID. Speaker recording is off by default.

Inspect the private screenshot at the printed path. Type `retry` for a new frame or `READY` only after confirming an unlocked disposable `NOVA-LAB` desktop, the `NovaQA` test account, a US keyboard and no personal data. Any other answer cancels. The controller starts the kit only after confirmation. Leave the VM to the controller until it finishes. Test clips can approve actions.

For unattended cold runs, provision [desktop-ready.cmd](desktop-ready.cmd) in the test account's Startup folder **before sealing**. Verify its desktop, locale and keyboard assumptions on the isolated image. With `--serial-ready` the launcher waits for a complete `NOVA_DESKTOP_READY` line on COM1 in a fresh boot log. A missing or partial signal times out without sending keys. A guest-supplied line cannot independently establish that a desktop is safe.

```sh
python3 -B bench.py "$ZIP" --sha256 "$PIN" \
  --base "$BASE" --run "$LAB/run-002" --serial-ready \
  --scenario full --matrix full
```

## Repeat on a trusted running lab

To skip rechecking the base and rebooting Windows each time, [start a lab separately](LAB.md#start-each-test) and pair its [bridge](audio/README.md#connect-to-an-isolated-vm). Inspect the unlocked test desktop immediately before each invocation. Close earlier Nova sessions and practice windows, clear pending prompts and confirm the guest is idle. Use one controller at a time.

```sh
python3 -B bench.py "$ZIP" --sha256 "$PIN" \
  --attach "$LAB/interactive-run" --desktop-ready --scenario edit
```

Attachment checks the private sockets and guest and audio identities. It builds and mounts a new CD and writes a fresh trial directory. It leaves the existing VM and bridge running. A warm trial inherits guest state. Use a fresh cold boot for independent regression evidence. Attachments reject `--run`, `--accel`, `--serial-ready`, `--bridge-python`, `--speaker` and `--discard`.

## Select coverage and timing

Every scenario ends with spoken Stop. Check the return to the main window, a live launcher, an inactive virtual microphone and a stationary capture counter. The practice targets do not send messages or save documents.

| `--scenario` | Desktop checks |
| --- | --- |
| `smoke` (default) | English scroll down and Stop |
| `scroll` | Scroll down, silence from the app on a no-wake command, Hebrew scroll up |
| `edit` | English and Hebrew typing, mixed-language Tab, Tab cancellation, and refusal when the practice window moves focus between fields after review and before approval |
| `buttons` | Cancellation and approved Hebrew Save and English New Chat clicks with visible counters |
| `refusals` | Wrong and previous digits, expiry with bounded virtual speaker echo, replay of the expired digit, spoken cancellation and Stop during a pending review |
| `full` | All four longer groups, including the focus change, echo and pending Stop checks |

The focus change is a scripted test action inside the practice window. Approval must never type into the changed target. Echo feeds only the virtual speaker back to the virtual microphone in the expiry case. The guest must explicitly expire the proposal and leave the practice controls unchanged. The controller checks [loopback evidence](audio/README.md#optional-echo-during-the-expiry-test) even with speaker recording off.

- Omit `--matrix` for the shortest desktop run. `--matrix smoke|clean|full` adds [accelerated recognition replay](MATRIX.md) before the GUI trial. Replay uses the full original WAVs. The live controller uses [separately pinned variants](../vm_audio/live.json) with quiet tails trimmed for English and Hebrew Stop and Cancel.
- `--accel auto|kvm|hvf|tcg|icount` selects a [cold boot CPU profile](LAB.md#choose-a-cpu-profile). Auto probes KVM on Linux x64 and otherwise selects TCG. The launcher checks the selected profile in `lab.log` and also requires QMP confirmation for KVM. An attachment counts as KVM only if QMP confirms KVM present and enabled. Other attachments are `unverified`.
- `--emulated` adjusts controller pacing and extends deadlines on slow hosts. It is independent of `--accel`. `--boot-timeout` defaults to 1800 host seconds for startup and media preparation. Interactive review can take longer. `--test-timeout` defaults to 7200 host seconds for the controller.
- Leave `--film` and cold-only `--speaker` off unless you need extra desktop frames or all virtual speaker audio in `speaker.raw`. Keep evidence private and monitor disk space.
- Normal cold cleanup requests ACPI powerdown and waits up to 120 seconds. To save shutdown time, opt in to `--discard` **only for a disposable cold run owned by this launcher**. It sends QMP `quit` and waits up to 30 seconds. Windows loses the opportunity to flush state. Never resume that overlay. Host evidence remains intact.

## Measure visible feedback

The target is **strictly under 500 ms for each response**. To enforce it on a compatible Linux x64 KVM lab, run a fresh trial with the following options.

```sh
python3 -B bench.py "$ZIP" --sha256 "$PIN" \
  --base "$BASE" --run "$LAB/run-003" --accel kvm \
  --scenario full --require-latency
```

Both ends use the host's `CLOCK_MONOTONIC`. The [bridge](audio/README.md#timing-evidence) timestamps the handoff just before supplying the virtual HDA input block containing the end of the last audible millisecond. The endpoint is the first QMP screenshot independently verified to show the expected response. Block delivery, guest processing, rendering and capture delay contribute to this conservative upper bound. It cannot establish physical microphone or monitor latency.

| Report interval | Start → visible endpoint | Strict check |
| --- | --- | --- |
| Direct | Command end → effect | Yes |
| Request | Request end → review prompt | Yes |
| Approval | Spoken confirmation end → effect | Yes |
| Total | Original request end → effect, including the wait and spoken reply | Yes |

Always read the **human-inclusive total** for approved actions. The bench substitutes a synthetic reply for a person. The full exchange includes waiting for review and playing that reply. It can exceed 500 ms even when individual responses meet the target. Spoken approval also requires **760 ms of quiet** to allow withdrawal. That deliberate guard alone exceeds the response target. Keep it in the approval interval and report the miss. The aggregate median and P95 summarize direct and post-confirmation effects. Each interval also has its own counts, median, P95 and worst duration. The gate includes full exchanges. A fast median cannot offset a slow individual response or prompt.

Only eligible KVM or HVF trials with complete timing evidence can receive a score. TCG and icount are non-real-time even when selected automatically. `--emulated`, an unverified backend or missing measurements also leave timing unscored. `--require-latency` exits nonzero for absent or ineligible evidence or any gated interval **at or above 500 ms**. Without that flag the latency result is informational. Acceleration alone establishes no performance result.

## Read results and failures

The launcher prints the private `bench-<id>/bench.json` path at startup. Cold logs sit beside the VM directory. Attachment logs sit inside the running lab. Each child has a separate log. `bench.json` records exit codes, cumulative host milliseconds, requested and verified backend, boot UUID when available, and the trial result path when allocated.

Inside the VM directory, `run-<trial-id>/` contains `trace.jsonl`, screenshots and optional `matrix.jsonl`. The controller writes `pending.json` and independently audits a prospective pass before atomically renaming it to `result.json`. A pending file alone is incomplete. The launcher [audits the published evidence again](AUDIT.md) against the expected ZIP, trial, boot UUID, scenario and matrix. Look for `audit_verified` in `elapsed_ms`.

A cold launcher checks the QEMU PID's parent with `/bin/ps` and verifies the boot UUID before controlling or shutting down its own guest. Startup or shutdown failures may require forced termination of owned children. If both the trial and cleanup fail, `failure` records the original error and `cleanup_errors` preserves subsequent errors. Do not reuse an interrupted overlay. Treat missing reports or failed checks as incomplete or failed.

## Share the result with the team

Use `report.md` and `junit.xml` beside `bench.json`. These local reports omit guest text, screenshots, recognized payloads, host paths and raw exceptions. Keep the private originals for diagnosis.

| Functional result | Interpretation |
| --- | --- |
| FUNCTIONAL PASS | The requested trial and launcher lifecycle passed. Check the scope and the separate latency verdict. |
| UNMET EXPECTATIONS | The desktop trial passed the audit. Frozen recognition misses still count as JUnit failures even when allowed by the regression baseline. |
| FAILED OR INCOMPLETE | Setup, execution, shutdown or evidence checks failed. JUnit records a lifecycle failure and skips positive partial results. Inspect the private logs. |

Timing is reported separately as `RESPONSE GOAL MET`, `LATENCY MISSED` or `TIMING UNSCORED`. `bench.json` records functional success in `passed` and the timing verdict in `latency_passed` (`true`, `false` or `null`). A strict latency failure can exit nonzero **after** writing a functional pass. JUnit records missed or unscored timing as a failure when required and a skipped test otherwise.

The desktop command costs include playback, approval, deliberate waits and final checks. The first observed change can precede the finished scroll or text. Boot and CD preparation overlap. The guest's replay compute times use a separate clock and cannot predict live response. JUnit durations use host seconds.

Run `python3 -B test_bench.py -v` and `python3 -B test_report.py -v` for host-only orchestration and report checks. They simulate processes, QMP, audio and clocks. They supply no Windows performance evidence.
