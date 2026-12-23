# Update and release Nova

**Goal** — Deliver a portable Windows 10/11 x64 ZIP that starts disconnected, dictates locally, controls the whole desktop with a per-action target check and uses only the configured OpenAI-compatible Chat Completions service for optional planning and meeting summaries. The desktop never runs the build scripts. A connected staging machine collects build inputs. Assembly and the first acceptance tests can then run with external IP traffic denied.

Use [the maintainer README](README.md) for architecture and exact toolchain setup, [the 1.0.0 report](TESTING.md) for historical results, and [the deployment guide](docs/Deployment.txt) for desktop instructions. The original root README, install commands and `v*` release workflow describe the upstream distribution.

| Phase | Required evidence |
| --- | --- |
| [Select source](#1-choose-the-upstream-revision) and [review pins](#2-refresh-pins-and-versions) | Upstream SHA, compatible native tag and reviewed dependency hashes |
| [Prepare](#3-prepare-the-builder-and-collect-inputs) and [build offline](#4-assemble-and-verify-with-outside-ip-traffic-blocked) | Four files, SHA-256, inventory, upstream tests and packaging checks |
| [Trace the ZIP](#5-exercise-the-zip-with-connection-tracing) and [check Windows](#6-verify-on-an-isolated-windows-test-desktop) | Separate the simulator results from native Windows and site evidence |
| [Publish](#7-review-merge-and-publish) and [download again](#8-verify-public-copies-and-retain-rollback) | Immutable tag, tested commit, public file comparison and rollback copy |

Run the Bash examples one block at a time in the same shell. Inspect each result before continuing. Replace example versions and paths. Use a fresh working directory. If starting from scratch, first run

```bash
git clone https://github.com/F4doraOfDoom/Nova.git
cd Nova
```

For preview builds keep the three-part product version and set the exact release tag in `inventory.py`, the download and checksum links in both READMEs and `docs/Third-party.txt`. Use GitHub’s pre-release checkbox or the CLI flag `--prerelease` for an RC. Never reuse an existing tag. For upstream README changes, keep the Nova user guide and compare upstream documentation separately. Refresh the relative links in `.github/README.md` when copying from the repository root.

## 1. Choose the upstream revision

Work from the repository root on a connected builder. Use a clean clone or separate worktree with full history. Keep local changes and previous releases intact. Review `git remote -v` first.

```bash
git status --short --branch
git remote -v
git remote get-url upstream >/dev/null 2>&1 || git remote add upstream https://github.com/walidboulanouar/freefall.git
git fetch origin main
git fetch upstream --tags
git log --oneline origin/main..upstream/main
git tag --list 'airgap-*' --sort=-version:refname
```

The push destination is `F4doraOfDoom/Nova`. The read-only upstream for this workflow is `walidboulanouar/freefall`. Read the previous release's `Info/Version.txt` or `airgap/stage.py`. Review the upstream changes, release notes, dependency locks and CI results. The version numbers below are examples. Select an unused on-prem version and a native release that matches the chosen source.

```bash
SLUG=F4doraOfDoom/Nova
VERSION=1.1.0
TAG="airgap-$VERSION-rc.1"
NATIVE=v0.3.0
BASE=$(git rev-parse 'upstream/main^{commit}')
git ls-remote origin "refs/tags/$TAG"
git diff --exit-code --stat "$NATIVE" "$BASE" -- clients/core clients/windows clients/protocol clients/Cargo.toml clients/Cargo.lock
```

Expect an empty remote tag result and no native diff. A native change returns status 1. See the [rehearsal against a real upstream change](evidence/1.0.0/README.md#update-rehearsal). Recheck the dependencies in the Windows, core and protocol Cargo manifests. If the Windows client starts linking another local crate, add its source to this comparison and the check in `maintenance/check_release.py`. The 1.0.0 client does not link the separate Rust brain crates. If native files changed, use a matching newer upstream MSI and tag or choose a reviewed compatible upstream commit. A recent upstream branch may have no matching MSI yet. Report that gap. Do not pair changed protocol sources with an old binary simply because the build succeeds. If no upstream changes are available, distinguish a packaging-only update from an upstream refresh.

```bash
git switch --no-track -c "update/$TAG" origin/main
git merge --no-ff --no-edit "$BASE"
git diff --stat origin/main...HEAD
```

Review conflicts individually. Preserve the on-prem packaging layer and upstream ancestry. Check `src/freefall`, `clients`, `pyproject.toml`, `scripts/brain-lock*.txt`, fixtures and workflows. Examine new network clients, telemetry, downloads, logging, provider defaults and untrusted action paths. Preserve private app binding, owner verification, refusal of unapproved actions, Stop, the restricted model transport, no screenshots in controls mode and local CPU transcription.

## 2. Refresh pins and versions

Paths in this table are relative to `airgap/` unless they start with `src/`.

| Check | Files and action |
| --- | --- |
| Upstream commit | `stage.py` uses `VERSION` for the 40-character **upstream** commit. Set it to `$BASE`. Inspect the staging transformations after every upstream change. Review the assembled Python copy as well as the source. |
| Native image client | In `inputs.py` review the Windows MSI URL, filename, `MSI_SHA` and `MSI_MEMBER`. Verify the extracted `EXE_SHA` in `stage.py`. Update the Windows client version checks in `inventory.py`. |
| Native controls client | Review `build_controls.py` and `launcher/controls.rs` against the new Rust capture, input, accessibility and safety backends. Keep real pixel acquisition out of the controls client. Check the locked target, compiler and notices. |
| Python and GUI | Check the embedded Python version and hash, `win-lock.json`, wheel selection, `stage.py` package filters, platform plugins, Qt source archives, resource versions and SBOM. Match Qt and PySide source versions to the shipped libraries. |
| Voice | Compare `src/freefall/audio/local_speech.py` model file names, sizes, upstream revision and SHA-256 values with `inputs.py`. Confirm that the packaged resolver is local only. Test missing and damaged weights. |
| Public version | Update `offline/__init__.py`, the numeric and string versions in `launcher/app.rc`, `launcher/app.manifest`, `docs/*.txt`, `README.md`, `../.github/README.md`, applicable links and the new test record. Preserve dated historical results. Archive entry dates in `build.py` and `stage.py` are fixed ZIP metadata. |
| Validation | Review `maintenance/check_release.py`, test fixtures and coverage expectations if paths, names, protocol or schemas change. Investigate a failed check before changing the check. |

To validate a new native artifact, download it and its publisher checksums from the [upstream release](https://github.com/walidboulanouar/freefall/releases). On a connected builder with `SEVENZIP` set to the actual executable, use a fresh input directory.

```bash
INPUTS=$(mktemp -d)
URL="https://github.com/walidboulanouar/freefall/releases/download/$NATIVE"
MSI=Freefall-windows-x64.msi
curl --proto '=https' -fLsS --retry 3 "$URL/$MSI" -o "$INPUTS/$MSI"
curl --proto '=https' -fLsS --retry 3 "$URL/SHA256SUMS" -o "$INPUTS/SHA256SUMS"
(cd "$INPUTS" && grep -F "  $MSI" SHA256SUMS | shasum -a 256 -c -)
"$SEVENZIP" l -ba "$INPUTS/$MSI"
```

Identify the member mapped to `bin\freefall-windows.exe` from the MSI File table. For 1.0.0 it was `flsTNdVHQ3kLXMyLjucJ3OUrcrNe.E`. Check the new MSI independently, using an MSI table viewer or `msiinfo export "$INPUTS/$MSI" File` if available. Never run the MSI to build this package. With `MEMBER` set to the reviewed member, run

```bash
"$SEVENZIP" e -so "$INPUTS/$MSI" "$MEMBER" > "$INPUTS/freefall-windows.exe"
shasum -a 256 "$INPUTS/$MSI" "$INPUTS/freefall-windows.exe"
python3.12 scripts/ci/check_msi.py imports "$INPUTS/freefall-windows.exe"
```

Check the full upstream digest, file identity and available publisher attestations before pinning. If asset names or checksums are missing, investigate the upstream release. The build extracts the verified member again.

**Review open dependency advisories on the connected builder.** Check the current SBOM, the new locks and any newly inherited audit exclusions against the organization's approved advisory sources. Record the applicable version, affected use, available remedy and the disposition. Compare the completed SBOM again before transfer. Upstream CI can intentionally ignore a specific advisory while a fix is pending. Do not inherit such an exception as a site approval. [The 1.0.0 Pillow review](evidence/1.0.0/README.md#dependency-review) is an example. Keep any private scans, infrastructure details and local decisions out of the public repo.

## 3. Prepare the builder and collect inputs

Follow [Build on a connected staging machine](README.md#build-on-a-connected-staging-machine) through the virtual environment and pinned prerequisites. Use the reviewed Rust toolchain with `x86_64-pc-windows-gnu`, LLVM-MinGW UCRT, `llvm-rc`, 7-Zip and Zig. On a Mac with standalone Apple command line tools, `export DEVELOPER_DIR=/Library/Developer/CommandLineTools` can select those tools for the current shell. Run from a fresh checkout so old build caches cannot mask missing inputs.

```bash
. airgap/.venv/bin/activate
python --version
rustc --version
rustup target list --installed
command -v x86_64-w64-mingw32-gcc
python -m ziglang version
python airgap/maintenance/check_release.py --source-only
python airgap/fetch.py
python airgap/maintenance/check_release.py --fetch-schemas
```

`fetch.py` downloads and checks the locked wheels, Python, MSI, speech weights, Qt sources, notices and Cargo dependencies. `--fetch-schemas` caches three pinned CycloneDX validation schemas. For intentional dependency updates run `python airgap/fetch.py --lock` on the connected builder, review the lock diff against upstream and publisher metadata, then repeat the normal fetch. A cached file with the same name and a changed digest is an error. Investigate its origin in a fresh work directory before accepting a new digest. If a dependency or toolchain version changes, also review `fetch.py`, `build.py`, `build_launcher.py`, the platform tags and filters in `stage.py`, and the metadata in `inventory.py`.

For the upstream Python suite use a separate developer environment in a short path with no spaces. Some test helpers use a shebang. A path containing spaces caused spurious failures on the original macOS builder.

```bash
UNIT=$(mktemp -d /tmp/freefall-unit.XXXXXXXX)
python3.12 -m venv "$UNIT/env"
"$UNIT/env/bin/python" -m pip install -e '.[dev]'
```

## 4. Assemble and verify with outside IP traffic blocked

On the macOS builder use the supplied process-scoped sandbox. It preserves loopback. It does not change the host firewall. On other builders use an equivalently isolated test environment. In a Bash shell with the same prepared caches, use

```bash
SB="$PWD/airgap/maintenance/loopback.sb"
PY="$VIRTUAL_ENV/bin/python"
export CARGO_NET_OFFLINE=true
sandbox-exec -f "$SB" "$PY" -B airgap/build.py
sandbox-exec -f "$SB" "$PY" -B airgap/maintenance/check_release.py
sandbox-exec -f "$SB" "$PY" -B -m unittest discover -s airgap/maintenance -p 'test_*.py' -v
sandbox-exec -f "$SB" "$UNIT/env/bin/python" -B -m pytest -ra -p no:cacheprovider --basetemp "$UNIT/tests"
ruff check airgap
ruff format --check airgap
git diff --check
OUT="$PWD/airgap/.work/out"
ZIP="Nova-$VERSION-Windows-x64.zip"
(cd "$OUT" && shasum -a 256 -c SHA256SUMS.txt)
SHA=$(shasum -a 256 "$OUT/$ZIP" | awk '{print $1}')
```

Stop and diagnose any nonzero exit. Review the reasons for skips and record counts. The 1.0.0 upstream test run on the Mac had 5,211 passes and 45 skips. The Windows ZIP checks below use a separate suite. Keep the ZIP from the tested build. `build.py` checks PE architecture and native imports, the executable set, required licenses, package exclusions and ZIP CRCs. `check_release.py` compares native sources and versions, verifies the three digests, the complete inner file manifest, packaged launcher code, model and wheel inventory, corresponding Qt sources and the CycloneDX schema. Review new dependencies and changes in the staged tree. Scan the resulting files under the organization's normal policy.

A rebuild can change the PE linker timestamp, which changes the binary hash, inventory, manifest and ZIP. Compare actual differing files and sections. Never waive a digest mismatch on transferred or publicly downloaded files. Those must be byte-identical to the tested copy.

## 5. Exercise the ZIP, with connection tracing

This check uses a fresh Wine prefix on macOS. It needs a logged-in graphical session and the Windows x64 compatibility tools. Wine Devel 11.23 was used on Apple silicon with Rosetta. The [macOS x64 archive](https://github.com/Gcenx/macOS_Wine_builds/releases/download/11.23/wine-devel-11.23-macos-x64.tar.xz) had SHA-256 `65b8b5c9a3efce2c9048e3f1210d2e16800266fd641b4ed608a74332fad23a40`. Verify and extract it on the connected builder. Keep the test tools off the deployed desktop. Set `WINE` to the extracted `Wine Devel.app/Contents/Resources/wine/bin/wine` executable.

```bash
TRACE="$PWD/airgap/.work/trace-$TAG"
python -B airgap/maintenance/trace_wine.py --wine "$WINE" \
  --zip "$OUT/$ZIP" --sha256 "$SHA" --output "$TRACE"
cat "$TRACE/summary.json"
```

Use a new output directory for each run. The harness blocks non-loopback IP traffic for the Wine process tree, generates disposable TLS fixtures, passes invalid proxy/provider/model settings, and extracts the ZIP into a path containing spaces and Hebrew characters. It reads process, Winsock, DNS, WinHTTP and WinINet traces. It also rechecks the extracted manifest at the end. Read [the baseline evidence](evidence/1.0.0/README.md).

| Scenario | Acceptance |
| --- | --- |
| `negative-control` | The **separate probe** reaches loopback, records the test destination `192.0.2.1:42424` and gets WinError 10013. A timeout or missing trace cannot prove enforcement. |
| `idle-saved` | With a saved test server the native GUI stays open for 30 seconds without an app lookup or connection. |
| `self-test` | The actual `Nova.exe --self-test` exits 0 for a speed pass or 3 for a recorded speed miss, the runtime and both clients appear in the trace, and all connections and listeners use loopback. |
| `suite` | Every test in the current tests/verify_release.py plan including TLS, both speech paths, tampering, protocol authentication, application binding, preview, refusal and approved typing. No skips. Verify the launcher and manifest. |
| `model-simulator` | Twelve additional tests exercise the diagnostic with correct and incorrect responses, streaming, JSON and cancellation. This uses a simulator. |

Investigate any outside destination, app name resolution, unrecognized process or missing signal. A wildcard source bind on port 0 before ConnectEx is distinct from a listening socket. The trace pairs `listen` with its process and bind. Windows emulation can resolve its own machine name at bootstrap. The checker accepts a matching Wine bootstrap lookup only with loopback results. Host DNS services, late or unexercised code paths and the actual Windows desktop need separate validation. Keep raw logs private. Retain reviewed `summary.json` and `connections.csv` under `airgap/evidence/<version>/` with the archive digest and testing context.

## 6. Verify on an isolated Windows test desktop

**Use a disposable Windows 10/11 x64 desktop.** The native tests send real keyboard, pointer and wheel input. Read [the native precautions](tests/NATIVE-JOURNEYS.md#native-desktop-precautions) first. Start disconnected except for loopback, with a new standard-user profile, no private files, clipboard sharing or unrelated applications. Use one display at 100% scale, at least 900 × 640, an English keyboard without an active IME and a visible, unlocked session. Run from a foreground, non-elevated PowerShell window and leave the keyboard and mouse alone during verification.

On the builder, stage the **Windows QA kit** from the exact reviewed checkout used for the ZIP. Use the verifier’s file list so the scripts see the packaged runtime and all required fixtures. From the repository root run

```bash
QA=$(mktemp -d)
python -B - "$QA" <<'PYTHON'
import runpy
import sys
from pathlib import Path

source = Path("airgap")
kit = runpy.run_path(str(source / "tests/verify_release.py"))
kit["stage_kit"](source, Path(sys.argv[1]))
PYTHON
python -B airgap/tests/certificates.py "$QA/tls"
```

Stop if either command fails. Transfer the complete contents of `$QA` to a fresh local folder on the isolated test machine. Use your approved integrity checks for the kit and verify the ZIP’s SHA-256 against the approved builder digest before and after transfer. Choose **Extract All** for the ZIP in that same folder. For example, the layout includes

```text
C:\Test\Nova\Nova.exe
C:\Test\tests\*.py
C:\Test\tests\acceptance_baseline.json
C:\Test\tests\fonts\Inter.ttf, Inter-OFL.txt, Manrope.ttf, Manrope-OFL.txt
C:\Test\diagnostics\check_model.py
C:\Test\benchmarks\meeting_content.jsonl
C:\Test\benchmarks\meeting_review.jsonl
C:\Test\docs\Windows practice.html
C:\Test\tls\ca.pem, ca.cer, chain.pem, tls.key
```

Keep everything except the app outside `Nova`. The verifier compares the practice page byte for byte with the one in `Nova\Info`. The disposable server certificate expires one day after generation. Generate a fresh set for a delayed test. Never install the test CA or put these keys into the release or optional site kit.

```powershell
Set-Location C:\Test
$py = '.\Nova\runtime\python.exe'
& $py -I -B -u -X utf8 .\tests\verify_release.py --windows --cert-dir .\tls
if ($LASTEXITCODE -ne 0) { throw 'Windows verification failed' }
& $py -I -B -u -X utf8 .\tests\model_probe.py
if ($LASTEXITCODE -ne 0) { throw 'Diagnostic tests failed' }
```

Inspect each result. A completed validation with exit code 3 reports a missed 500 ms replay target. Record the miss and investigate. Keep incomplete runs separate from completed results. The application paths in this example include no spaces. Also extract a second time to a path containing a space and non-ASCII characters, and repeat startup and the offline check. `--windows` adds real UI Automation and Windows Graphics Capture to the disposable input tests. Use **Offline check → Test in Nova’s sample window** and verify the text in the test editor. Test the microphone in **Desktop** and **Meetings**. Verify a hands-free command, an F8 command, a typed preview, a correct approval, a stale approval, a cancellation and an emergency stop. Use [native journeys](tests/NATIVE-JOURNEYS.md) and [bilingual latency](tests/BILINGUAL-LATENCY.md). Confirm the package opens without a system Python or external model cache. Check **Check offline.cmd** separately. Delete disposable keys after the run.

**Verify outbound attempts at the Windows boundary.** Use your organization's existing process-aware egress and DNS logs for the test window. With Windows Filtering Platform auditing enabled, inspect Security events [5156 for allowed connections](https://learn.microsoft.com/en-us/windows/security/threat-protection/auditing/event-5156) and [5157 for blocked attempts](https://learn.microsoft.com/en-us/windows/security/threat-protection/auditing/event-5157). If [Sysmon](https://learn.microsoft.com/en-us/sysinternals/downloads/sysmon) is already configured, events 3 and 22 add process network and DNS context. Missing events with auditing disabled give no evidence. Confirm logging coverage with IT. Correlate app paths, process IDs, time and destinations across `Nova.exe`, `NovaModel.exe`, legacy `Freefall.exe`, embedded `python.exe` and `pythonw.exe`, `FreefallControls.exe`, `freefall-windows.exe` and `FreefallTestPad.exe`. Include the controlled application and model server in the site's own review.

For an optional read-only query, transfer [Read-FreefallNetwork.ps1](maintenance/Read-FreefallNetwork.ps1) to `C:\Test` separately. Use a PowerShell session already authorized to read the relevant logs. Keep Nova itself running as a regular user. If script policy prevents this check, use the same event IDs in Event Viewer or the approved monitoring system. The script never changes audit or firewall settings.

```powershell
Set-Location C:\Test
$from = Get-Date
# Run the selected checks in a separate window. Leave time for audit delivery.
$until = Get-Date
.\Read-FreefallNetwork.ps1 -StartTime $from -EndTime $until | Format-List *
# Only for a site that already collects Sysmon 3 and 22
.\Read-FreefallNetwork.ps1 -StartTime $from -EndTime $until -Sysmon | Format-List *
```

Run this in phases. Set `$from` just before testing and `$until` after each phase. [Get-WinEvent](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.diagnostics/get-winevent?view=powershell-5.1) reads existing records. Check program paths and process IDs for unrelated Python processes. Security records can use device paths. Review the direction in Event Viewer and correlate other processes separately. The reader filters by executable name, without following child processes. No matching rows, denied log access or no audit data is **inconclusive**. Keep the results inside the organization.

| Phase | Expected traffic |
| --- | --- |
| Start with a saved endpoint, then stay idle | No model request or lookup. Repeat with no saved settings. |
| Local commands, voice, offline checks and the test editor | Loopback client and simulator traffic only. No external attempt, even one blocked by policy. |
| Test and save, diagnostic, server timing and Ask | Only loopback and the approved internal endpoint on its configured port. Verify any system DNS traffic against the approved internal resolver. |
| Inference server unavailable | The request may try the configured server. No alternate destination or provider. Local tasks still work. |

Review any unexpected connection or DNS name before deployment. Check coverage using known events from your monitoring team. The separate Wine negative control is for the sandboxed builder only. For a maintenance check of the reader itself, run `.\airgap\maintenance\Test-FreefallNetworkReader.ps1` from the repo root in PowerShell. It uses synthetic records without accessing logs.

**Test the actual deployment.** Restore access only to the approved inference host and port and any required internal resolver. Keep internet egress blocked for the workstation and inference server. Enter the exact internal model alias and private `/v1/chat/completions` URL. Check the CA and use **Test and save**. It checks a generated text challenge and, if selected, three color bands. Run [the optional model diagnostic](diagnostics/README.md) for randomized target selection. Compare the generated controls and image tests where supported. On **Desktop → More settings**, enable **Send “ask” or “שאל” requests to my server**. Type `ask scroll down` in Desktop, choose **Preview** and review the destination and text before choosing **Send request**. Check the proposal and target before **Run**. Repeat with **Cancel**. Measure accuracy and visible response time separately. Disconnect the internal service again. Ask should fail without contacting another provider. Direct commands and local typing should continue working.

Keep the release record precise. Distinguish checks on the tested ZIP, upstream CI, Wine, native Windows and the real model. If a desktop, microphone, model or audit source is unavailable, mark that check unverified and describe how to complete it. Do not silently treat a simulator as on-site acceptance.

## 7. Review, merge and publish

Write a dated record for this version with the upstream SHA and native tag, changes, toolchain, exact Windows ZIP digest, file and test counts, any skipped or failed checks, and remaining site checks. Update the fork README download links and size. Preserve earlier evidence. Inspect `git diff --check` and `git diff --cached --stat`. Stage only reviewed source, tests, docs and sanitized evidence. Keep `.work`, archives, usernames, machine paths, URLs from the organization, tokens, raw logs, internal CAs and test private keys out of Git.

Commit only the reviewed changes on the update branch and make sure `git status --short` is empty. When publication is in scope, push the review branch to the fork and merge through its usual process. Verify that the release commit contains the tested inputs. After the merge, compare the final tree to the tested tree. Rebuild and retest if any packaged input changed.

```bash
git status --short --branch
test -z "$(git status --porcelain)" || exit 1
TESTED=$(git rev-parse HEAD)
git push -u origin "update/$TAG"
# After the reviewed branch has been merged into the fork
git fetch origin main
COMMIT=$(git rev-parse origin/main)
git diff --exit-code "$TESTED" "$COMMIT" --
git ls-remote origin "refs/tags/$TAG"
```

The last command should still return nothing. Confirm the full SHA and the fork owner. Prepare `airgap/.work/release-notes.md` with the Windows filename, SHA-256, extraction steps, test scope, limitations, model configuration, software approval status and links to the tagged docs. Publish only the exact tested artifacts. Do not overwrite a previous release.

**GitHub UI.** Open the fork's [Releases](https://github.com/F4doraOfDoom/Nova/releases), choose Draft a new release, create the unused `airgap-X.Y.Z` tag on the tested commit and enter notes. Use **Attach binaries** to upload the Windows ZIP, Qt source ZIP, SBOM and checksum list. Wait for four complete file entries. Check the title, target, visibility and preview before publishing. GitHub adds its own two source downloads.

**GitHub CLI alternative.** With an authenticated CLI for the fork, [create the draft](https://cli.github.com/manual/gh_release_create), review it, and [publish](https://cli.github.com/manual/gh_release_edit) when ready.

```bash
QT="Nova-$VERSION-Qt-Sources.zip"
BOM="Nova-$VERSION-SBOM.cdx.json"
gh release create "$TAG" --prerelease --repo "$SLUG" --target "$COMMIT" --draft \
  --title "Nova $VERSION for Windows x64" --notes-file airgap/.work/release-notes.md \
  "$OUT/$ZIP" "$OUT/$QT" "$OUT/$BOM" "$OUT/SHA256SUMS.txt"
gh release view "$TAG" --repo "$SLUG"
# After checking the draft
gh release edit "$TAG" --repo "$SLUG" --draft=false --latest
```

## 8. Verify public copies and retain rollback

Download over HTTPS from a connected station without relying on the signed-in browser. Ensure the tag resolves to the tested commit, each public file matches the original bytes and the release links work. These shell variables are shared with the steps above. Set `QT` and `BOM` as above even if publishing via the UI.

```bash
git fetch origin tag "$TAG"
test "$(git rev-parse "$TAG^{commit}")" = "$COMMIT"
PUBLIC=$(mktemp -d)
for file in "$ZIP" "$QT" "$BOM" SHA256SUMS.txt; do
  curl --proto '=https' -fLsS --retry 3 "https://github.com/$SLUG/releases/download/$TAG/$file" -o "$PUBLIC/$file" || exit 1
done
(cd "$PUBLIC" && shasum -a 256 -c SHA256SUMS.txt)
python airgap/maintenance/check_release.py --directory "$OUT" --compare "$PUBLIC"
python airgap/maintenance/trace_wine.py --wine "$WINE" --zip "$PUBLIC/$ZIP" \
  --sha256 "$SHA" --output "$PWD/airgap/.work/public-$TAG"
```

Record the published URL, tag, commit and test results. If the download differs or fails validation, stop distribution, preserve the originals, document the incident and issue a corrected version. Transfer only the approved Windows ZIP through the organization's normal process, and keep its digest in an independently approved record. The optional diagnostics and corresponding sources can travel separately.

**Optional site kit.** For an easier handoff to a disconnected tester, make a separate small ZIP from the verified maintainer commit containing [the operator steps](SITE-CHECKS.txt), model check and log reader. This is separate from the four release assets. It contains no certificates or test credentials. For 1.0.0 the tools were added to the fork after the release. Use the reviewed fork revision that contains them. For future tags use the release commit when it includes these tools. Record the full commit and digest with the transfer.

```bash
TOOLS=$(git rev-parse HEAD)
KIT="$PWD/airgap/.work/Nova-Site-Checks-$VERSION.zip"
mkdir -p airgap/.work
STAMP=$(git show -s --format=%cI "$TOOLS")
TZ=UTC git archive --format=zip --mtime="$STAMP" --output="$KIT" "${TOOLS}:airgap" SITE-CHECKS.txt diagnostics maintenance/Read-FreefallNetwork.ps1
unzip -t "$KIT"
shasum -a 256 "$KIT"
```

Extract the kit and Windows ZIP into the same parent directory. The kit does not add files under `Nova/`. The full developer suite and disposable TLS fixtures in step 6 remain separate.

For an upgrade, close the prior copy, extract to a new folder, and run the same disconnected and internal checks. Keep the old folder and release. For rollback, close the new copy and reopen the old one. Both versions may share `%LOCALAPPDATA%\Freefall On-Prem\settings.json`. Recheck the destination before running tasks and re-enter the session key if needed. No installer, background updater or automatic GitHub access is required.
