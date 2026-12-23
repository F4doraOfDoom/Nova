# Synthetic microphone input for QEMU

Use this host utility only on a disposable test desktop with harmless targets. It plays a single [synthetic WAV](../../vm_audio/README.md) into the guest's virtual HDA input over local Unix sockets. Some challenge clips can approve a pending action. Play only the digit requested on a test prompt. The bridge never opens the host microphone or speakers.

The [Windows bench](../BENCH.md) starts this bridge automatically on a cold boot. For warm attachment, [start it once](../LAB.md#warm-repeats) and leave it connected to the same VM. Rebuild from the controller's checkout when updating. Older listeners may lack timing, microphone activity or echo evidence. A hardware backend or a successful bridge self-test alone establishes no Windows response-time result.

## Build and check

Use Python 3.11 or newer on a Unix host, a C compiler, GLib 2.58 or newer with gio-unix-2.0 development files and pkg-config. For a nonstandard GLib install, pass `--glib-prefix /absolute/prefix` to build.py and configure the dynamic loader for that install. QEMU needs D-Bus display and audio support. The isolated loopback also requires qtest. The tested host used QEMU 11.2.0 on macOS.

Set `AIRGAP` to the checkout's absolute, physical airgap directory. Run from a trusted, private working directory outside the checkout. Use a fresh build directory and keep it private. These commands do not install software.

```sh
umask 077
src="$AIRGAP/tests/windows_vm/audio"
bank="$AIRGAP/tests/vm_audio"
export NOVA_AUDIO_BIN="$PWD/audio-build"
python3 "$src/build.py" "$NOVA_AUDIO_BIN"
python3 "$src/guards.py" -v
python3 "$src/test_audio.py"
```

The guards use mocked QMP replies and a standalone control server without QEMU. They exercise stale hashes, malformed pin requests and missing peer identity. They check the fixture bank, malformed files, path restrictions, exclusive creation, bounded replies and cleanup. A private test pipe simulates device blocks to compare the edge timestamp with independent host clock readings and verify speaker counts with recording on and off. Set `QEMU` to an absolute executable path if qemu-system-x86_64 is outside PATH. The loopback test runs an inert CPU with no OS, disk or network adapter. It tests boots with and without a UUID, checks pinned playback after the input file is replaced, connects virtual capture and playback through a shared HDA buffer and checks for nonzero output followed by silence. A third inert boot keeps the two HDA buffers separate, supplies a repeating synthetic speaker pattern and checks that the virtual microphone receives audible echo with speaker recording disabled. Neither test measures Windows recognition or physical microphone latency.

## Connect to an isolated VM

Use these options when launching the VM. Generate a fresh UUID for each boot (for example, set `boot_uuid=$(python3 -c "import uuid; print(uuid.uuid4())")` before launching QEMU). Keep the expected value with the controller. Keep QMP private because it controls the whole VM. Use another QMP socket for other clients. The peer-to-peer display accepts one connection.

```sh
-uuid "$boot_uuid" \
-display dbus,p2p=on,audiodev=aud \
-audiodev dbus,id=aud,in.frequency=48000,out.frequency=48000 \
-device intel-hda -device hda-duplex,audiodev=aud \
-qmp unix:qmp.sock,server=on,wait=off
```

After QMP is ready, run the following command from the directory containing qmp.sock. Use a directory path free of symlinks and parent traversal for the bank. Socket and output names must be local ASCII basenames up to 103 bytes.

```sh
python3 "$src/bridge.py" qmp.sock "$bank" - mic.sock
```

The controller uses `mic.sock` for audio control. The bridge queries `query-uuid` over the same QMP connection that transfers the display socket. A valid peer query returns exactly one line, `uuid=<lowercase hyphenated UUID>`. Compare it with the expected boot UUID before sending audio. Abort on any discrepancy or error. An unconfigured, all-zero UUID permits standalone playback but fails the peer query. A malformed QMP response aborts attachment. This check distinguishes test instances in a trusted private directory. Anyone who can replace the socket or control QEMU could impersonate the peer.

The dash disables saving speaker audio. The bridge still receives virtual speaker blocks to count bytes and audible frames. Replace it with a new filename such as `speaker.raw` to record **all** virtual speaker output in 48 kHz stereo signed 16-bit little-endian PCM. Keep this opt-in recording private and monitor disk space. Existing files are refused. The bridge exits on disconnect, SIGINT or SIGTERM and removes its control socket. A forced kill may leave a stale socket. Choose a fresh name after an interrupted test.

## Live and replay clips

The [live manifest](../../vm_audio/live.json) pins four alternate files for English and Hebrew Stop and Cancel. Their `*_live.wav` names distinguish them from the source clips. The [generator](../../vm_audio/generate_live.py) removes only quiet tail samples. English Stop loses 60 ms and Cancel loses 75 ms. Both Hebrew clips lose 410 ms. This limits trailing playback when capture can close quickly on an interrupt. The live controller verifies the original digest and the derivative pin. The [recognition matrix](../MATRIX.md) keeps the full originals and never sends them through this socket.

## Send a clip

From a second shell in the same private working directory, set `src` and `bank` as above. This manual example sends the original English Stop fixture. Keep manual playback separate from automated trials. For pinned playback, supply the expected boot UUID from the launch step and use a trusted fixture manifest. The digest covers the entire WAV including its header.

```sh
peer=$(python3 "$src/send.py" mic.sock '!peer') || exit 1
[ "$peer" = "uuid=$boot_uuid" ] || exit 1
digest=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8"))["en_stop"]["sha256"])' "$bank/manifest.json") || exit 1
python3 "$src/send.py" mic.sock "$digest en_stop.wav"
```

A pinned request has exactly 64 lowercase hexadecimal digits, one ASCII space and the clip basename. The server compares SHA-256 against the same in-memory byte snapshot used for conversion. Invalid pins fail before queueing. Changes on disk after queueing do not affect that playback. Bare clip names remain available for standalone tests without a digest check.

Use an additional connection to inspect or cancel a waiting clip.

```sh
python3 "$src/send.py" mic.sock en_stop.wav
python3 "$src/send.py" mic.sock '!status'
python3 "$src/send.py" mic.sock '!active'
python3 "$src/send.py" mic.sock '!evidence'
python3 "$src/send.py" mic.sock '!cancel'
```

Each Unix stream connection takes one LF-terminated line of at most 255 bytes before LF. A clip name starts with an ASCII letter or digit, uses only letters, digits, underscores, dots and hyphens, ends in lowercase .wav and fits in 128 bytes. Double dots, links and subdirectories are refused. Use canonical 44-byte RIFF PCM headers with one data chunk, 16-bit mono or stereo at 16 or 48 kHz, at most 8 MiB including the header. Mono is duplicated. A 16 kHz clip is linearly interpolated to 48 kHz.

The client receives `queued`, `started` and `finished` on separate lines. A second clip receives `busy`. Invalid requests receive an error. The bridge advances only when QEMU requests capture data. By default it supplies silence outside the clip. A queued clip can wait indefinitely. Finished means QEMU requested the final samples. Check the guest separately for recognition and effects. Disconnecting the client leaves playback active. Send `!cancel` on another connection to clear the clip. Status reports position, total size and cumulative microphone and speaker bytes in 48 kHz stereo PCM. Both byte counters include silence and keep running when speaker recording is disabled.

The read-only `!active` query returns `active mic=1` while any virtual input stream is enabled and `active mic=0` otherwise. It tracks QEMU input listener `SetEnabled` and `Fini` by stream ID. Speaker callbacks, clip state and sample contents cannot change this indicator. For Stop evidence, first observe an active input while listening. After spoken Stop, require inactive input, a stationary microphone byte counter and a live Nova desktop showing microphone teardown. The controller checks disabled input and unchanged capture bytes across a one-second observation while the Nova launcher is still alive. Zero alone can also mean the listener has seen no stream activation yet.

## Timing evidence

The read-only `!evidence` query returns one line in this format.

```text
evidence sha256=<64 lowercase hex digits> edge_us=<integer> voiced=<integer>
```

- `sha256` identifies the last successfully loaded WAV, including its header. It starts at 64 zeroes and covers the same in-memory snapshot used for playback.
- `edge_us` is the host time in microseconds immediately before the bridge copies the input block containing the end of the last audible millisecond. For a 16 kHz mono WAV, the bridge measures RMS on consecutive 16-sample bins of the original PCM, including any shorter final bin. The cutoff is strictly above −45 dBFS. The bridge maps the selected endpoint to 48 kHz stereo and timestamps its first crossing. Subsequent silence leaves the timestamp unchanged. Zero means no usable timing evidence. This includes an unreached endpoint, a silent file, another input format, cancellation, a failed load or a failed clock read.
- `voiced` accumulates guest **speaker** frames since bridge startup, even when recording is disabled. Each 48 kHz stereo frame counts once when either signed channel has magnitude at least 185. This includes any sufficiently loud guest sound and cannot identify who spoke.

For a timed case, require successful pinned playback, query before the next load, and verify the digest and nonzero timestamp. Compare with `time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000` on the same host. The starting reference includes delivery of the containing block and subsequent guest processing. It has block granularity. It provides no independent proof of physical microphone input, acoustic speech end or actual monitor refresh.

For the [500 ms bench target](../BENCH.md#measure-visible-feedback), measure from `edge_us` to the first independently verified QMP screenshot showing the visible effect or review prompt. Both timestamps use host `CLOCK_MONOTONIC`. Counting from the start of the containing block through screenshot completion gives a conservative upper bound. Waiting for `finished` before starting the clock would hide trailing audio and guest processing.

`--require-latency` needs each direct effect, review prompt and post-confirmation effect to take strictly less than 500 ms. The 760 ms quiet period that lets a speaker withdraw approval counts in the last interval and already exceeds the target. Show the human-inclusive total from the original request end through the approved effect separately. TCG, icount, `--emulated` and unverified backends receive no timing score.

## Optional echo during the expiry test

The bench runs this check in `refusals` and `full`. Echo starts disabled. Use it only on the isolated disposable practice desktop, for the explicit negative case where Nova must expire its own prompt without executing it. Keep all other guest audio silent. The only source is this VM's virtual speaker stream. The bridge needs no host audio device, shared folder or recording file. Commands and replies each occupy one line on the existing private socket.

| Command | Successful reply | Effect |
| --- | --- | --- |
| `!echo-on` | `echo on` | Arm the next successfully loaded command. Repeat requests leave the original limits unchanged. |
| `!echo-status` | `echo active=1 sent=1234 dropped=0` | Read current state and cumulative frame counts. The numbers shown are examples. |
| `!echo-off` | `echo off` | Disable and erase buffered speaker samples. Repeating this command is safe. |

1. Verify `!peer` and idle `!status`. Require `active=0` and save both counters. Send `!echo-on` **before** the pinned expiry command and check `active=1`. Send exactly one command and no spoken or UI approval.
2. Observe the prompt, explicit expiry and return to listening. Require the practice controls and input stream to remain unchanged. Disable in a cleanup block on every exit, including failure. Read `!echo-status` again and require `active=0`, an increase of at least 1,200 audible frames in `sent` and no increase in `dropped`. Automatic disarming may occur before expiry.
3. Keep the counters with the matching VM identity, clip digest and prompt evidence. A speaker write alone cannot establish loopback. An increase in `sent` records frames supplied to a virtual microphone read. It cannot identify the speaker or prove that Windows decoded the audio. After echo is off, the controller replays the expired digit and requires explicit rejection without an action. The later Stop test interrupts a separate pending review.

The bridge schedules half-amplitude stereo frames at least 4,800 virtual microphone frames (100 ms at 48 kHz) behind speaker output. It may queue a response starting after the WAV's audible edge, even during trailing silence. Every read containing synthetic command data, including its padding, remains untouched. Only subsequent, otherwise silent reads may carry echo. Independent callback timing and command duration can add delay.

The 24,000-frame ring has room for 400 ms of callback skew beyond the nominal delay. Overflow increments `dropped` and preserves earlier queued samples. `sent` counts each frame once when either channel has magnitude at least 185 **after** attenuation. Both counters are cumulative for the lifetime of the bridge. `!status` and `!evidence` retain their usual formats. An idle clip status can coexist with active echo.

Echo ends after at most 480,000 virtual microphone frames (10 seconds including delay and gaps) from the first audible response. A 240-second host deadline from arming also protects stalled or slow emulated trials. Cancellation, a failed load or the next clip clears the ring and disarms echo. A fresh arm is required for a later case. Rebuild the listener and control test with the supplied `echo.h`. Older bridges reject the echo commands. Treat missing echo support or missing evidence as an incomplete test.

The listener signatures follow the [QEMU D-Bus display protocol](https://www.qemu.org/docs/master/interop/dbus-display.html).
