# Freefall On-Prem 1.0.0 release checks

**Follow-up on 2026-12-22.** See the [connection trace from the public ZIP](evidence/1.0.0/README.md), [repeatable release procedure](UPDATE.md) and [optional internal model diagnostic](diagnostics/README.md). The published application is unchanged.

Tested on 2026-12-22 against the extracted **Windows x64 ZIP**. SHA-256 of the 231,653,817-byte archive is `24c37fdb764a3fb704cf8e0f56289672754a27dd1957143bf8f91526732deb9e`.

## What passed

Tests ran on macOS with Wine Devel 11.23, using the packaged Windows x64 interpreter and native Windows executables. A host sandbox denied outbound IP traffic and IP binds except on loopback. A separate Windows socket probe reached loopback, then failed with `WinError 10013` when it tried a non-loopback documentation address. No production credentials, inference endpoint, microphone or user documents were used.

| Test | Result | Coverage |
| --- | --- | --- |
| Assembly and inventory | Passed | Built with outside traffic blocked after fetching the pinned inputs. Verified archive CRCs, all three release digests, 1,171 payload files and the x64 architecture and dependencies of 89 EXE, DLL and PYD files. Validated the 86-component CycloneDX 1.6 document against its JSON schema. |
| Offline check | Passed | Executed through the embedded interpreter, `Freefall.exe --self-test` and `Check offline.cmd`. Loaded PortAudio. Transcribed both provided WAVs with packaged CPU Whisper. Sent a simulated click through the native client. A local Chat Completions simulator tested streaming, JSON, image and text-only payloads, redirects and invalid authentication. |
| `test_airgap.py` | 36 passed | Address filtering, mixed DNS, hostname and SNI handling, TLS with temporary PEM and DER roots, wrong names, untrusted server, proxies, bad replies, endpoint failure, consent, key handling, dictation and saved settings. |
| `protocol.py` | 5 passed | Real loopback protocol with test client, app control references and mock model. Rejects target or mode changes, injected requests, invalid session proof and replay. |
| `ui.py` | 7 passed | Windows Qt interface, settings, key removal, image fallback, dictation review, confirmation, cancellation and layout. |
| `integrity.py` | 6 passed | Verified a matching copy, removed and corrupted components, a missing model, an extra DLL and cancellation. |
| `voice.py` | 2 passed | In-memory recording stream at 44.1 and 48 kHz through the recording loop and real transcription. Explicit English and automatic detection. |
| `desktop.py` | 5 passed | Real Windows client sends text to a disposable Win32 edit control under Wine. Correct final text, preview without input, refusal without approval, explicit decline and one approved step. |
| `launcher.py` | Passed | Opened the actual GUI from a different working directory, checked the owning executable and closed it cleanly. |

The 61 test cases, offline check and launcher smoke test all passed. The extraction path contained spaces and Hebrew characters. The tests also supplied invalid proxy, provider, plugin and model paths. The package worked without pip, setuptools, a hosted model SDK, Hugging Face Hub or a preinstalled speech cache.

During the offline check the Python audit hook recorded zero DNS lookups and zero non-loopback socket attempts. All four direct Winsock `connect` destinations recorded for that check were `127.0.0.1`. A separate trace across the entire release suite recorded 40 Winsock `connect` and 55 `ConnectEx` calls with destinations, all `127.0.0.1`. Wine also resolved the host computer’s own name to loopback. The isolation test verifies operation with outside IP traffic denied. These observations cover the exercised paths. They are not a guarantee about all OS services, application behavior, server-side logging or future updates. Keep the network boundary in place.

### Additional context

The separate upstream Python suite passed 5,211 tests with 45 skips on macOS. The upstream [Windows native client job](https://github.com/walidboulanouar/freefall/actions/runs/50245912192/job/154969391810) passed its own capture and UI Automation checks. In the same upstream run the [Windows Python job](https://github.com/walidboulanouar/freefall/actions/runs/50245912192/job/154969391870) reported two failures in a Safari-switching benchmark and its aggregate result. These upstream jobs did not test the packaged fork.

## Verify on your own Windows PC

**Still to validate on site** — The build environment had no native Windows 10/11 desktop, physical Windows microphone, or access to an organization's DeepSeek deployment. Wine lacks the Windows Graphics Capture and UI Automation functionality needed for the two additional real-window tests. The local simulation uses generated data and a mock server. It cannot establish whether a particular model follows instructions, accepts images, or sees useful controls in a specific application.

1. Compare the archive digest with an independently approved copy of the release record. Extract into a new local directory. Keep your outbound firewall policy active. Start with the network disconnected and loopback available.
2. Open **Freefall.exe → Offline check → Run offline check**. Require all checks to pass. Run **Test a real window** for **Local typing** and **App controls**, and for **App images** if you plan to use screenshots. Keep the test editor visible. The editor closes after receiving exactly `OfflineOK`.
3. In **Task**, click **Dictate**, wait for recording, speak, then choose **Finish**. Verify the editable transcript. Check that no action ran automatically.
4. Restore access only to the internal gateway and any approved internal name resolver. In **Connection**, confirm the URL, deployed model ID and trust settings. Select **Test and save**. Check which image mode was selected. A text-only deployment needs accessible Windows controls for model-driven actions.
5. Use a blank document. Preview a small task and verify the app stays unchanged. Run a safe typing command and confirm the result. Check **Stop** and a declined step. Trial your real internal model with non-sensitive controls or a test image before approving wider use.
6. Inspect egress logs for the process tree. Expect loopback for the client and check server, and the approved inference destination during model requests. Check internal DNS separately if using names. Review any other destinations before deployment. Verify the model service has no external dependencies of its own.

## Repeat the developer tests

Use a checkout of the release tag alongside the extracted program. Close Freefall and any prior test window. In PowerShell at the repository root, point `$ff` at the directory containing `Freefall.exe`.

```powershell
$ff = 'C:\Test\Freefall'
& "$ff\runtime\python.exe" -I -B -u -X utf8 .\airgap\tests\verify_release.py --desktop
if ($LASTEXITCODE -ne 0) { throw 'Release verification failed' }
```

The default checks run without a microphone and without changing your apps. `--desktop` additionally opens and closes the GUI and a dedicated test window. **Replace `--desktop` with `--windows`** on a signed-in Windows test desktop to include the additional UI Automation and Windows Graphics Capture checks. They require a working display driver and Windows capture permissions.

The two TLS integration tests require fresh, temporary fixtures. On the build station generate them with `python airgap/tests/certificates.py airgap/.work/tls` as described in the [build guide](README.md). Provide that directory separately to the tester and append `--cert-dir C:\Test\tls` to the invocation. Without those files the two tests are explicitly skipped. Delete the fixtures after testing. Do not install the test root or distribute the test keys with a release.
