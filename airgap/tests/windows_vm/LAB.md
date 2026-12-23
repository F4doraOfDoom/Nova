# Disposable Windows x64 lab

Use a trusted macOS or Linux host with Python 3.11+, QEMU x86_64 (TCG, q35, TPM, VNC, D-Bus display and audio), qemu-img, swtpm and a VNC viewer that supports Unix sockets. Put the trusted tools on PATH using absolute directories. Run as an ordinary user. Allow 5.5 GiB of guest RAM plus host overhead, disk space for a growing 96 GiB virtual drive and additional space for overlays.

Supply matching raw x86_64 Secure Boot UEFI code and fresh variable-store template files, an official Windows 11 x64 ISO and a license that permits this VM. Choose an edition and deployment method that support local accounts and offline setup. Verify the media independently. No user data, existing VM disks, host devices, shared folders, NICs or physical microphones are needed.

After sealing, use the [regression bench](BENCH.md) for ordinary cold runs. It overlaps media preparation with startup and manages the synthetic bridge, desktop readiness, evidence checks and shutdown. The manual start instructions below support warm repeats.

## Choose a CPU profile

Both `setup` and `run` accept `--accel`. The launcher prints the requested and selected profiles. Use the same profile for installation and testing to keep the CPU presented to Windows consistent.

| Profile | Selection |
| --- | --- |
| `auto` (default) | Uses KVM on Linux x86_64 when the current user can open the KVM device, its API responds and QEMU advertises KVM. Otherwise selects TCG, including on Apple Silicon. |
| `kvm` | Requires those Linux x86_64 checks. Prefer this on a compatible x64 host when real-time throughput matters. |
| `tcg` | Forces the original software-emulated x64 CPU even on a hardware-capable host. |
| `icount` | Uses single-threaded TCG with `-icount shift=0,align=off,sleep=on -rtc clock=vm`. Try this on a slow host to study guest timer behavior. It can slow execution and host deadlines still apply. Keep results separate from real-time measurements. |
| `hvf` | Experimental, explicit only. Requires Intel macOS, a positive host virtualization check and QEMU advertising HVF. QEMU may still reject required SMM or firmware settings. |

Hardware profiles request the host CPU. Explicit hardware requests fail if a probe fails. Backend probes cannot establish that a particular VM will boot. The launcher retains q35, SMM, protected flash, TPM, the local-only control channels and disabled networking across profiles. A QEMU startup failure ends the attempt without retrying on another backend.

For the [under-500-ms response check](BENCH.md#measure-visible-feedback), use a verified KVM or HVF cold run or a KVM attachment confirmed by QMP. Other attachments are unverified. TCG and icount support functional testing only. The bench option `--emulated` extends controller timeouts and changes key pacing independently of the CPU profile. It disqualifies timing even on hardware acceleration. The host measures virtual microphone handoff through a verified screenshot. CPU selection alone cannot establish that the goal was met.

## Create a base once

From this directory set `CODE`, `VARS` and `ISO` to the absolute physical input paths. Use a new private local parent outside Git. Avoid symlinks, commas and `..` anywhere in the paths. Keep paths short for Unix sockets.

```sh
umask 077
LAB="$HOME/nova-win-lab"
mkdir -m 700 "$LAB"
BASE="$LAB/base"
python3 lab.py init --base "$BASE" --code "$CODE" --vars "$VARS"
python3 lab.py setup --base "$BASE" --iso "$ISO"
```

Setup runs in the foreground. Connect a local VNC viewer directly to `$BASE/setup.sock`. Keep this unauthenticated socket private. Boot the installation DVD, install on the empty virtual disk and complete Windows setup manually. No answer media, keystrokes or account credentials come from the launcher.

1. Set the machine name to `NOVA-LAB`. Create a separate local **standard** user `NovaQA`. Configure automatic sign-in to that disposable account inside this isolated guest. Use no personal or reused credentials.
2. Prepare a single unlocked desktop of at least 1024 × 720 with a US English keyboard. Check the virtual HDA default input and output and Windows microphone permissions for desktop apps. Keep unrelated audio off so speaker evidence and the bounded expiry echo come from the test. Verify optical slots D:, E: and F: in order, with the third reserved for the test kit.
3. For optional unattended cold starts, review [desktop-ready.cmd](desktop-ready.cmd) and install it only in the disposable account's Startup folder. Check its en-US system locale and default keyboard requirements before sealing. Use [serial readiness](BENCH.md#cold-smoke-test) only on a known, verified image.
4. Shut down Windows fully using `shutdown /s /t 0` inside the guest. Wait for the launcher to exit. Boot again using `python3 lab.py setup --base "$BASE"` without the ISO, inspect the unattended desktop via VNC, and repeat the full shutdown.

After confirming successful shutdown and sign-in behavior, seal the base.

```sh
python3 lab.py seal --base "$BASE"
```

Sealing marks the disk, firmware and TPM files read-only. New seals record the SHA-256 of the ordered, concatenated binary SHA-256 digests of successive 4 MiB disk chunks, including the final partial chunk. Up to four chunks are processed concurrently. Other files and disks sealed with the earlier launcher still use whole-file SHA-256. Existing seals need no changes. The operator confirms the guest was shut down cleanly. An exit code alone cannot establish this. An interrupted setup can leave the base blocked. Start fresh in that case.

## Start each test

```sh
RUN="$LAB/interactive-run"
python3 -B lab.py run --base "$BASE" --run "$RUN"
```

Always choose a **new** run path. Each cold boot rechecks the full base including the disk, creates a fresh qcow2 overlay and copies the private firmware and TPM state. Every byte is read on every launch. Timing depends on storage, filesystem cache and CPU speed. Keep the launcher open. From the run directory in another terminal, use `vm.sock` for the host controller and `qmp.sock` exclusively for the [synthetic audio bridge](audio/README.md). The empty `kitdev` accepts the test CD. Serial output goes to `guest.log`. Test mode has no VNC listener.

### Warm repeats

For each additional terminal set `AIRGAP` to the checkout's physical `airgap` directory and `RUN` to the same private VM directory above. In a second terminal set `NOVA_AUDIO_BIN` to the matching [bridge build](audio/README.md#build-and-check) and configure its loader environment. When `qmp.sock` is ready, start the bridge and leave it running.

```sh
cd "$RUN" || exit 1
python3 -B "$AIRGAP/tests/windows_vm/audio/bridge.py" qmp.sock "$AIRGAP/tests/vm_audio" - mic.sock
```

In a third terminal set `ZIP` and `PIN` as in the [bench guide](BENCH.md). Save a fresh screenshot in the private lab and inspect it locally. Choose a new capture basename ending in `.png` for each check.

```sh
cd "$RUN" || exit 1
python3 -B "$AIRGAP/tests/windows_vm/console.py" --screen ready-001.png
```

Only after confirming an idle, unlocked NovaQA desktop with no earlier trial still open, run the following in that terminal.

```sh
python3 -B "$AIRGAP/tests/windows_vm/bench.py" "$ZIP" --sha256 "$PIN" \
  --attach "$RUN" --desktop-ready --scenario smoke
```

Repeat the readiness check before every attachment. A warm run avoids boot and base verification but retains guest history. Use a new cold run to check a clean environment. After the last trial, with the controller idle, request ACPI shutdown from the private run directory and wait for the launcher to exit.

```sh
python3 -B "$AIRGAP/tests/windows_vm/console.py" --powerdown
```

The bench's optional `--discard` shortcut applies only when it owns a new disposable cold boot. It quits QEMU without a clean Windows shutdown. Never use that overlay again. The option is unavailable for warm attachments.

Treat QMP sockets as privileged control endpoints and all VM files as sensitive. Keep them private and outside Git. Checksums detect accidental changes. The launcher checks the sealed files and directory identities during startup, verifies the private copies and repeats path checks just before starting QEMU. These checks assume a trusted host user and private local storage. QEMU opens backing files by path, so a hostile process running as the same user could still race its open. Stop the guest through the controller or guest before disposing of that run. Never move or modify a base while overlays depend on it. Interrupted tests are incomplete.

## Check the launcher without a VM

Run `python3 -B test_lab.py -v`. These tests simulate disk creation and child processes. They exercise profile selection with simulated hosts, isolation, failed startup, interrupted setup, stale paths, old and new disk seals, file replacements and overlay reuse. They do not boot Windows, validate local tool compatibility or demonstrate speech recognition.
