# Connection checks for Freefall On-Prem 1.0.0

On 2026-12-22 we downloaded the four assets from [airgap-1.0.0](https://github.com/F4doraOfDoom/freefall-airgap/releases/tag/airgap-1.0.0) again. All four were byte-identical to the tested originals. The public Windows archive was `Freefall-Airgap-1.0.0-Windows-x64.zip`, built from [fork commit 1866d5b](https://github.com/F4doraOfDoom/freefall-airgap/commit/1866d5b86c3501c4d40ddd0cbb4c1af916b74d37) with [upstream 67d3757](https://github.com/walidboulanouar/freefall/commit/67d375713405aab12cea4bc5eadab121d822af71) and the v0.3.0 Windows client.

**Windows ZIP SHA-256** `24c37fdb764a3fb704cf8e0f56289672754a27dd1957143bf8f91526732deb9e`

[Attempted connections by process, address and port](connections.csv) · [Counts and test environment](summary.json) · [Original release tests](../../TESTING.md) · [How to repeat the checks](../../UPDATE.md)

## What the binaries tried to connect to

We ran the extracted Windows binaries under Wine Devel 11.23 on Apple silicon macOS. The test sandbox allowed only loopback IP traffic for the process tree. The trace records Winsock `connect` and `ConnectEx` calls, including failed attempts. Each row counts an API call. The program, test harness and local simulators share this test environment.

| Run | Connection attempts | Listening calls | Result |
| --- | ---: | ---: | --- |
| `idle-saved` | 0 | 0 | GUI opened, stayed open 30 seconds with a saved dummy server name, then closed cleanly |
| `self-test` | 8 | 5 | `Freefall.exe --self-test` ran both native clients and passed |
| `suite` | 95 | 77 | All 61 selected package tests passed, including local speech, TLS, preview and typing in a disposable window |
| `model-simulator` | 17 | 8 | Four tests of the separate model diagnostic passed against a simulator |

**All 120 attempts in these four runs went to `127.0.0.1`.** All observed listening sockets used loopback. Some outbound sockets used a wildcard source bind on port zero before `ConnectEx`. The trace checks which sockets actually called `listen`. The suite's 95 attempts came from the embedded `python.exe` (82), `FreefallControls.exe` (12) and `freefall-windows.exe` (1). The packaged file manifest still passed after testing.

**The two `negative-control` rows are a separate test.** [A standalone probe](../../maintenance/isolation_probe.py) using the bundled interpreter reached loopback, then deliberately attempted `192.0.2.1:42424`, a documentation address. The trace captured the attempt and Windows reported access denied (`WinError 10013`). The probe sent no application data. This verifies that the sandbox blocked the attempted connection and the trace could see the failure. The probe is absent from the distributed ZIP.

## Limits of this evidence

No application hostname lookups, explicit datagram destinations or WinHTTP/WinINet requests were observed in these runs. During separate runs the Wine bootstrap service sometimes resolved the test host's own name to loopback. These are process-level API traces. They do not cover every path, host services, packets from other applications or a native Windows desktop.

The test server was a loopback simulator. A real model-assisted task sends the task and selected app data to the configured internal inference endpoint. A hostname can also require an internal resolver. Keep external egress denied on both desktop and server. Before rollout, repeat [the on-site Windows checks](../../UPDATE.md#6-verify-on-an-isolated-windows-test-desktop), including allowed and blocked connections, DNS, a physical microphone, Windows Graphics Capture and UI Automation. Verify the actual endpoint with **Test and save** and [the synthetic target check](../../diagnostics/README.md). No customer endpoint or credentials were used here.

## Verification tools

The separate upstream suite ran with external IP traffic blocked and finished with 5,211 passes and 45 skips. The release checker verified 1,171 hashed payload files and the 86-component CycloneDX inventory. The optional [Windows log reader](../../maintenance/Read-FreefallNetwork.ps1) was tested in PowerShell 7.7.1 against simulated Security and Sysmon XML events. Live event collection remains a site test.

## Update rehearsal

On 2026-12-22 a clean clone of the fork at [2357f3b](https://github.com/F4doraOfDoom/freefall-airgap/commit/2357f3b9646c6608465c1cdca4ef07830df410f7) passed source validation against upstream `67d3757` and MSI tag [v0.3.0](https://github.com/walidboulanouar/freefall/releases/tag/v0.3.0). In a disposable worktree we merged [the next upstream commit](https://github.com/walidboulanouar/freefall/commit/c26bf1704a3a969326e42ae3b0af01fd5c56168a) and advanced the upstream pin. The `--source-only` check correctly rejected that combination. The new `clients/core/src/runner.rs` differs from the client supplied by v0.3.0. The test merge stayed local. The release and the fork's packaged source remain on the reviewed pair.

For a future update, fetch fresh tags and repeat the comparison with the intended MSI. If changing to a source-built image client, review that build path, its dependencies, notices, version record, hashes and tests as a packaging change. Avoid mixing clients from different source revisions. Review the new speech resolver even if only the upstream download paths changed. The packaged decoder must still work with an empty user cache and a disconnected network.

## Dependency review

The [Pillow advisory for CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) covers the packaged Pillow 13.0.0. It concerns a process crash in specific ImageMath operations. As of 2026-12-22 the advisory listed no patched version. The Windows ZIP includes the ImageMath module. A text search across all 77 packaged Python files under `runtime/app/` found no direct references to `ImageMath` or `_imagingmath`. A source search alone cannot rule out every indirect use.

Include this advisory in site software review. Recheck the publisher's fix status on each refresh. When a suitable fix is available, update the reviewed version and wheel digest, rebuild, and retest the image and control paths with the new dependency. The upstream CI exception does not change the packaged code.

## Rebuild comparison

A separate clean build of the release tag used freshly fetched, pinned inputs and offline assembly. Comparing the payloads found two different bytes in the PE linker timestamp of `runtime/FreefallControls.exe`. All its executable sections matched. The time change propagated into the inventory and checksums. Do not substitute rebuilt files for the published files or relax exact SHA-256 checks on transfers.
