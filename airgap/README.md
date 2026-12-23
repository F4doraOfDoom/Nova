# Building Nova for Windows

For desktop use, follow the [Nova README](../README.md) and [first-use guide](docs/START%20HERE.txt). The [release candidate](https://github.com/F4doraOfDoom/Nova/releases/tag/airgap-1.1.0-rc.3) is for testing. See [What’s next](../WHATS-NEXT.md) for the current test results and production blockers. The [RC2 checklist](VALIDATION-RC2.md) preserves the original acceptance criteria.

## How the fork works

Nova keeps upstream Freefall under its original paths. The downstream distribution lives here. The inherited install commands and CI produce upstream Freefall. For this distribution follow [UPDATE.md](UPDATE.md) and [AGENTS.md](../AGENTS.md).

- [stage.py](stage.py) assembles the embeddable Windows runtime and pinned packages. [build_models.py](build_models.py) installs the local models. [Research](research/README.md) documents comparisons and limitations.
- [start.py](start.py) isolates settings and starts the [desktop UI](offline/ui.py). [Desktop control](offline/desktop_voice.py) handles the whole interactive desktop. [Input dispatch](offline/voice_win.py) verifies the approved target again. Avoid real documents during testing.
- [Streaming speech](offline/listener.py), [command parsing](offline/voice_commands.py), [local suggestions](offline/matching.py), [screen reading](offline/locator.py) and [transcription](offline/meeting_audio.py) work locally. The numbered grid does not depend on image inference.
- [Network policy](offline/policy.py) validates explicitly configured HTTP or HTTPS endpoints without restricting them to a subnet. The [gateway](offline/gateway.py) handles Chat Completions. [Meeting minutes](offline/meeting_notes.py) require a configured server. Test network isolation outside the program.
- [build_controls.py](build_controls.py) builds both native clients from isolated copies of the pinned source. [build_launcher.py](build_launcher.py) builds Nova.exe and a disposable test editor. [inventory.py](inventory.py) records licenses, source tag and components.

Nova 1.1.0 uses [Freefall 67d3757](https://github.com/walidboulanouar/freefall/commit/67d375713405aab12cea4bc5eadab121d822af71). The native sources match upstream v0.3.0 before downstream patches.

## Build on a connected staging machine

The release was cross-compiled on Apple silicon macOS. Start from a clean checkout of this fork. [Fetch the upstream history and native tags](UPDATE.md#1-choose-the-upstream-revision) before the source check. Commands below run from the repository root. The target PC never runs these commands.

1. Install Python 3.12, Git, the Apple command line tools, Rustup, LLVM with `llvm-rc` and 7-Zip with `7zz` on the builder. The release used Python 3.12.13, LLVM 22.1.6 and 7-Zip 26.06. Set `LLVM_RC` and `SEVENZIP` to absolute executable paths if needed.
2. Use a fresh private copy of [LLVM-MinGW UCRT 20261215 for macOS](https://github.com/mstorsjo/llvm-mingw/releases/download/20261215/llvm-mingw-20261215-ucrt-macos-universal.tar.xz). Verify SHA-256 `b4351e7d29b9b0a706802a29e9006b0c617e06608d8d781d521d463c783bf46c`. Extract it and set `MINGW` to its top-level directory. In this toolchain, Rust's GNU target requests two archive names for LLVM's unwind and builtins libraries. Create the aliases once inside that private copy.

```sh
export PATH="$MINGW/bin:$PATH"
lib="$MINGW/x86_64-w64-mingw32/lib"
ln -s libunwind.a "$lib/libgcc_eh.a"
ln -s "$(x86_64-w64-mingw32-gcc --print-libgcc-file-name)" "$lib/libgcc.a"
```

3. Prepare the toolchain, fetch the locked build inputs and generate short-lived, disposable certificates for the test server.

```sh
rustup toolchain install 1.98.1 --profile minimal --target x86_64-pc-windows-gnu
export RUSTUP_TOOLCHAIN=1.98.1
python3.12 -m venv airgap/.venv
. airgap/.venv/bin/activate
python -m pip install -r airgap/build-requirements.txt
python airgap/fetch.py
python airgap/maintenance/check_release.py --fetch-schemas
python airgap/tests/certificates.py airgap/.work/tls
```

[fetch.py](fetch.py) populates `airgap/.work/cache` and the Cargo cache. [win-lock.json](win-lock.json) pins wheel names and digests. [inputs.py](inputs.py) pins additional inputs and checks the upstream speech model revision. Verify each change to these files against its publisher. If a download has changed, investigate before changing the lock. Keep the disposable TLS material separate from the program. Never import the test CA into a computer's trust store.

## Assemble and validate offline

Use the same prepared toolchain and caches. Outside network access can now be blocked. The build verifies SHA-256 before assembly and uses locked offline Rust builds.

```sh
python airgap/maintenance/check_release.py --source-only
python airgap/build.py
python airgap/maintenance/check_release.py
ruff check airgap
ruff format --check airgap
(cd airgap/.work/out && shasum -a 256 -c SHA256SUMS.txt)
```

The four outputs in `airgap/.work/out` are the Windows ZIP, corresponding Qt and PySide sources, CycloneDX JSON and `SHA256SUMS.txt`. Verify the **extracted ZIP** with the [release test procedure](UPDATE.md#5-exercise-the-zip-with-connection-tracing). Keep the Qt source archive available alongside the binaries. Do not upload caches, keys, test certificates, local profiles or machine logs. Compiler and archiver versions can affect hashes. Verify the files produced by each build.

## Bring in a new upstream version

Use [the step-by-step release procedure](UPDATE.md). It includes the source checks that require fetching the upstream native tag first, the offline sandbox command and the exact output files to publish. A release refresh should preserve prior tags and local rollback folders. On-prem desktops never query GitHub.
