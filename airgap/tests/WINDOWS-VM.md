# Windows VM tests for Nova

Use the [Windows regression bench](windows_vm/BENCH.md) to exercise a pinned release ZIP on an isolated Windows 11 x64 desktop. It boots a disposable QEMU guest or attaches to a trusted running lab. Synthetic English and Hebrew speech goes through the virtual microphone. A practice window records the actual input and its effects. Keep the guest offline and free of personal data. Some clips can approve actions.

## Start here

1. Prepare and seal a [Windows lab](windows_vm/LAB.md) on a trusted Linux or macOS host. Build the [audio bridge](windows_vm/audio/README.md) from the same checkout. Keep builds, disks and evidence outside Git.
2. Set `NOVA_AUDIO_BIN` to the bridge build directory. Set `ZIP` to the release path, `PIN` to its independently obtained SHA-256, `BASE` to the sealed base and `LAB` to a private working directory. Use absolute physical paths and a new run name. From `airgap` run a cold smoke test.

```sh
umask 077
python3 -B tests/windows_vm/bench.py "$ZIP" --sha256 "$PIN" \
  --base "$BASE" --run "$LAB/run-001" --scenario smoke
```

3. Inspect the private startup screenshot and confirm readiness only on the unlocked test desktop. Smoke covers one English scroll and spoken Stop. Read `report.md` beside the printed `bench.json` path. Keep the underlying trial folder for [offline verification](windows_vm/AUDIT.md).

For fast iteration, [attach to a running lab](windows_vm/BENCH.md#repeat-on-a-trusted-running-lab) and select a focused scenario. For broader coverage, use a new cold run with `--scenario full --matrix full`. The optional [speech matrix](windows_vm/MATRIX.md) checks recognition separately before the live desktop trial. It uses the original clips and a synthetic clock.

## What counts as a timing result

Read the functional verdict and [end-to-end timing](windows_vm/BENCH.md#measure-visible-feedback) separately. Add `--require-latency` to require verified feedback **under 500 ms** for every measured direct action, review prompt and post-confirmation effect. The clock runs from the final audible millisecond delivered through the virtual microphone to the first verified QEMU screenshot of the response. Human-inclusive approval totals appear separately. The deliberate 760 ms quiet period for withdrawing a spoken approval already exceeds the target.

TCG, instruction counting, `--emulated` and unverified backends receive no timing score. A functional pass gives no assurance of physical microphone or display latency. The [Windows Sandbox check](windows_vm/sandbox/README.md) is an optional startup test on a Windows host. It disables the microphone and supplies no voice, desktop-action or response-time evidence.
