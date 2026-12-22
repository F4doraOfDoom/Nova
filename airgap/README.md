# Maintaining Freefall On-Prem

**Running on a desktop?** Get the [Windows x64 release](https://github.com/F4doraOfDoom/freefall-airgap/releases/latest) and follow [START HERE](docs/START%20HERE.txt). Only the Windows ZIP goes on the target PC. There is no developer environment to install there.

**Updating a release?** Start with [UPDATE.md](UPDATE.md). It is the complete checklist for source review, build, tests, egress tracing, Windows and model checks, publication, post-download verification and rollback. [AGENTS.md](../AGENTS.md) is the entry point for a fresh agent session.

This directory holds the on-prem edition. The rest of the upstream application is preserved so the fork can absorb new upstream commits. Upstream install scripts and CI workflows build the original Freefall distribution. They do not produce this ZIP.

## What gets packaged

- [stage.py](stage.py) assembles a fresh runtime from the upstream source, Windows embeddable CPython, pinned wheels and the bundled CPU speech model. It trims providers and replaces the online speech resolver with a local directory lookup. The staging step edits a copy.
- [start.py](start.py) clears inherited provider, proxy and plugin settings in the child process. [offline/ui.py](offline/ui.py) is the desktop interface. [offline/voice.py](offline/voice.py) records in memory only after the user requests dictation.
- [offline/session.py](offline/session.py) starts Freefall's Hub and one authenticated native client on an ephemeral loopback socket. Each request is bound to a single app. The upstream risk gate is kept. An interactive GUI decision is required for a confirmation, with refusal by default.
- [offline/policy.py](offline/policy.py) checks the configured destination and [offline/gateway.py](offline/gateway.py) implements direct Chat Completions requests. The gateway refuses redirects, pins the validated IP for each connection, keeps TLS hostname checks and ignores environment proxies.
- The image client is extracted from the verified upstream v0.3.0 Windows MSI. [build_controls.py](build_controls.py) builds a second client from a copy of the pinned Rust workspace. It preserves window geometry and supplies blank pixels without capturing screenshots. Built-in direct commands also skip reading control text. Model-assisted controls mode requires numbered UI Automation targets.
- [build_launcher.py](build_launcher.py) builds the GUI entry point and a disposable editor for local desktop tests. [inventory.py](inventory.py) prepares notices and the component inventory. [build.py](build.py) verifies inputs and native dependencies, creates the file manifest, tests ZIP CRCs and writes release hashes.

Version 1.0.0 uses [upstream 67d3757](https://github.com/walidboulanouar/freefall/commit/67d375713405aab12cea4bc5eadab121d822af71). The Windows, core and protocol client sources and Cargo lock match upstream tag `v0.3.0`. See [deployment and privacy](docs/Deployment.txt) for limitations.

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
