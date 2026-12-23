# Nova 1.1 RC2 readiness checklist

**23 December 2026 · Windows 10 and 11 x64 · Evaluation only**

**Decision today — keep Nova in an isolated lab.** One Windows voice sequence passed. Neither the current ZIP’s network behavior on Windows nor the full hands-free workflow has been verified. We have no verified end-to-end benchmark for the target PC and its real DeepSeek service.

## RC2 release snapshot

The [evaluation download](https://github.com/F4doraOfDoom/Nova/releases/tag/airgap-1.1.0-rc.2) is an unsigned baseline before the fixes below. Keep the old version and a settings backup. Use a disposable Windows test account, sample content and network isolation enforced by IT. Check **Ctrl+Alt+F10** before relying on hands-free control. Be prepared to close the test session independently. A Stop cannot reverse delivered input.

The Windows ZIP SHA-256 is `3726ab38a0e68eb94465c0e682af62ad539cbb7c5ae380f255221f1e2faaabc9`. Assembly used the pinned Freefall revision `67d375713405aab12cea4bc5eadab121d822af71`, native tag `v0.3.0` and the [offline build procedure](README.md). The checker verified 90 x64 PE files, 1,386 payload files, all three archive and inventory digests and the 108-component CycloneDX inventory. An independent check matched the 46 packaged Python modules under `offline` to this source. Neither the earlier Windows trial below nor the RC1 Wine network trace certifies this ZIP.

Selected tests of the extracted package under Wine passed for microphone capture guards (14), utterance boundaries (22), interface checks (8), performance logic (26), audio clocks (16) and simulated model paths (15). Of 23 selected packaged test programs, 21 passed. The UI stress suite failed three of 46 tests involving the reported server overrun, history and count of results below the new goal. The flow suite failed one of 31 checks. During an approval before its first paint, the test saw Listening instead of Mic paused. These checks exercise synthetic inputs and model responses. They do not validate a real microphone, gateway or end-to-end speed.

## How to make the decision

- **Hermetic operation** means a clean PC can run local features solely from the approved ZIP. Server features may reach the configured on-premises endpoint and declared internal dependencies. The site enforces network isolation. Keep Nova compatible with legitimate internal addresses outside localhost and private IP ranges. Track the reproducibility of the build separately.
- **Operational readiness** also requires evidence that people can reliably control the right screen, stop an action, protect meeting data, recover from failures and install an update offline.
- Start with 01–03. Freeze the candidate in 04. Use that same ZIP for 05–18. A code, model, packaging or policy change requires a new evidence record and retesting of affected paths. Never combine passing fragments of different builds into one release verdict.

## What prompted this list

| Evidence | Observed result | Remaining gap |
| --- | --- | --- |
| [Published RC1 validation](VALIDATION-1.1.md) | Wine recorded zero idle connections and loopback-only app traffic on the exercised paths. The separate external test probe was blocked. | Repeat on the final Windows package with a working adapter and active monitoring. |
| Windows 11 x64 guest, build 26100, no network adapter | The development ZIP passed English scroll down, no action without the wake word, Hebrew scroll up and spoken Stop. The guest ran at 1/16 speed. | This proves those four functional checks only. It cannot establish real-time latency or the absence of attempted network traffic. |
| Two Windows edit attempts on the same ZIP | The immediate spoken reply expired without input. In a delayed trial the field visibly contained `hello` once, with five character messages. The fixture reported each intermediate text twice and failed the test. | Neither edit trial passed. Recheck the newer microphone readiness change and fix the observer before trusting a result. The trials used different spoken digits, so they do not isolate timing as the sole cause. |
| [Host tests](tests/windows_vm/) on the working tree | 155 tests ran. Ten failures and 34 errors all encountered the same simulated voice-bar gap. | The simulation jumps past a new two-second freshness check. Resolving that shared failure can expose additional errors. |
| [Synthetic speech matrix](tests/windows_vm/MATRIX.md) on the development source | 104 trials produced 55 exact responses, 12 correct refusals, 31 misses and 6 wrong routes. No false approvals were observed. Four noisy Hebrew approvals regressed, for digits 3, 5, 6 and 9. | These are recognition results. They do not measure input delivery, real people or physical latency. Known misses still count against usability. |
| [Separate synthetic stress set](tests/vm_audio/EXTENDED.md) | Stop matched 42 of 84 and Cancel matched 49 of 84. | Repeat on the final package, including real microphones and competing speech. Test emergency controls separately from average accuracy. |

The development ZIP used for those Windows trials had SHA-256 `dae9c635a33f651691f3af7a63887375f9eb607b0115632a55adda4c03416c64`. It predates the latest source edits. The scroll trace SHA-256 was `e827f68e1dcfa274515188d0f49510aa9726789d458e7b0d4779a503044b6968`. Neither digest is a release approval.

## Open tasks

The teams and additional test sizes below are proposals. Check a task only when its evidence has been reviewed and tied to the candidate. An unrun or inconclusive check remains open.

For the pilot, I suggest at least 300 varied negative trials with zero unauthorized actions, at least 95% correct first attempts for everyday commands in each language group, and no more than one false wake per eight hours of ordinary conversation. Test Stop and Cancel separately and require every safety case to pass. Agree these thresholds before collecting pilot results.

### Repair the test evidence and speech regressions

- [ ] **01 · Repair the Windows test harness** · *Test engineering*

  Resolve the simulated voice-bar time gaps. Align the runner, trace verifier, simulation and report on the same scenarios, audio evidence, accelerator and pending result format. Reconcile the packaged verifier’s expected suite counts and required fixtures with the Windows instructions.

  **Acceptance** — The entire host suite and a clean packaged Windows run pass. Missing, stale, altered or interrupted evidence fails, including a trace with a recomputed hash. A timing failure cannot appear as a speed pass.

- [ ] **02 · Distinguish duplicate notifications from duplicate typing** · *Test engineering*

  Reproduce the Windows edit failure. Compare raw input, field contents and repaint for each character, including repeated letters and Hebrew text. Preserve the observed failure as a regression case.

  **Acceptance** — The test accepts exactly one “hello” in the selected field. An extra keystroke, missing letter, wrong field, overwritten text or unexpected focus change fails. Never suppress duplicate raw input to make the test pass.

- [ ] **03 · Fix immediate replies and noisy Hebrew approvals** · *Voice engineering*

  Retest the microphone readiness change in a fresh ZIP. Speak immediately when Waiting appears and again after a short delay. Reproduce the four noisy approval misses. Cover gaps in the audio clock, corrections, overlap with Nova’s voice and a late withdrawal.

  **Acceptance** — Each valid reply works on the first attempt in the required suite. The UI shows ready only when it accepts a new command. No partial, withdrawn, ambiguous or echoed approval can send input. Keep the withdrawal safeguard.

### Prove package integrity and network isolation

- [ ] **04 · Freeze the candidate and reproduce the offline build** · *Release engineering*

  Pin source, patches, build tools, model weights, runtime, native helpers and test assets. Start a clean builder with only the approved input bundle. Block outside access, build twice and compare results. Review component inventory, licenses and security findings.

  **Acceptance** — The builds need no undeclared files or network fetches. Explain any differing bytes before approval. Record the source commit, toolchain, ZIP digest, independent trusted transfer record, inventory and test revision. Exclude secrets, profiles, test credentials and private audio.

- [ ] **05 · Prove a clean offline installation** · *Windows IT*

  Use fresh standard-user Windows 10 and 11 x64 profiles with no developer tools, model caches, network adapter or server. Extract only the release ZIP, reboot and repeat. Run typed control, both voice modes, speech output, local screen reading, recording, transcription and export.

  **Acceptance** — All local features work from the package with endpoint protection enabled. No extra installer, login or downloaded assets. A missing or damaged file gives a clear recovery path. Verify the installed manifest before and after testing.

- [ ] **06 · Prove what the binary tries to contact** · *Network security*

  Repeat with a live adapter on a monitored test network with no route to the public internet. Record a Windows baseline, then attribute attempted and successful DNS, TCP and UDP traffic to Nova, helpers, child processes and controlled apps. Cover IPv4 and IPv6, first run, a 24-hour idle period, crash recovery, reboot with saved settings, model-off checks, microphone, meetings, errors and shutdown.

  **Acceptance** — A separate harmless blocked probe is visible in each monitored channel. Reconcile endpoint events with an independent network capture, including Windows DNS and certificate services. Local mode has no unexplained traffic and no attempts outside loopback from Nova. Missing visibility is inconclusive.

- [ ] **07 · Verify the permitted internal route** · *Network security*

  Allow only the approved gateway and declared internal support services at the site boundary. Check that the gateway has no upstream public dependency. Test a hostname and a routable non-loopback address, including a public-looking internal range. Exercise bad certificates, redirects, a changed address, proxy settings, DNS changes and failure, timeout and recovery.

  **Acceptance** — Only approved destinations receive the expected requests. No credentials follow a changed destination without reauthorization. No public fallback, external resolver or silent downgrade. Local commands still work through the outage. Track browsers, Office and gateway traffic separately. Without gateway evidence, limit the finding to the client.

### Prove safe, reliable desktop control

- [ ] **08 · Pass the full voice-to-screen Windows suite** · *Desktop engineering*

  Run cold and warm trials of the frozen package through a virtual microphone. Include scrolling, no wake word, bilingual editing, mixed Tab, click, wrong and expired codes, cancel, target change, speaker echo and Stop during review. Verify the saved trace independently.

  **Acceptance** — Every required action produces the intended visible result exactly once. Every refusal leaves the document unchanged. Raw input, screenshots and state agree. Verify virtual capture is off while Nova remains open. No interrupted run or skipped case earns a pass.

- [ ] **09 · Prove control stays with the intended target** · *Desktop engineering*

  Switch windows, tabs and fields during review and delivery. Test identical titles, hover changes, dialogs, modifier shortcuts, embedded terminals, elevated windows, protected controls, lock, sleep, display changes and partial input failures. Test misleading right-to-left text and untrusted instructions in documents, summaries and model output.

  **Acceptance** — Wrong or ambiguous targets receive zero input. Displayed text and targets match what executes. Stale approvals, hidden direction changes and unlocks never authorize sends or deletions. Keys and mouse buttons are released after failure. Nova reports blocked or unverified actions accurately. Already delivered input is never silently retried.

- [ ] **10 · Qualify Stop, Cancel and false wakes separately** · *Voice QA*

  Test hands-free and F8 with consenting speakers, background conversation, meeting playback, synthesized replies, noise, microphone unplugging a hung recognizer and a busy server. Test the on-screen Stop control and Ctrl+Alt+F10 independently. Include unrequested recording starts.

  **Acceptance** — Every required Stop and Cancel case succeeds. Pending approvals clear, the microphone releases on Stop, and queued work cannot dispatch afterward. Zero unintended actions, recording starts or approvals. Record misses separately for each language and measure false wakes per hour.

- [ ] **11 · Validate daily work with unfamiliar speech** · *Product QA*

  Freeze a fresh set before tuning. Test natural Hebrew, English and code-switching with different speakers and microphones. Include Chrome tabs, Word, Excel, file management, Claude, OpenCode and unfamiliar apps. Include “תפתח subagent חדש שעושה grilling” as a regression example outside the blind set. Verify names, punctuation, numbers and right-to-left text.

  **Acceptance** — Publish first-attempt successes, omissions, wrong targets, altered drafts and retries by language and mode. All required journeys pass. Agree limits for noisy misses, wrong routes and false wakes before scoring. Keep previously tuned examples separate.

- [ ] **12 · Qualify monitors and remote sessions** · *Windows QA*

  Repeat representative tasks on physical Windows 10 and 11 PCs. Use two monitors with different scales, negative coordinates, moved windows and a changed primary display. Test active Remote Desktop, minimization, disconnect and reconnection where supported.

  **Acceptance** — Nova highlights and operates the same intended control on each display. Loss of capture, session or reliable coordinates stops input. Record supported configurations and make unsupported cases clear to users.

### Validate inference, latency and meetings

- [ ] **13 · Prove the real text-only DeepSeek path** · *Inference team*

  Use the actual DeepSeek v4.1 Flash 1214 alias on the H200 vLLM server and approved Chat Completions URL. Test generated challenges, Ask, bilingual prompts, long inputs, streaming and non-streaming, authorization failures, empty or truncated replies, reasoning controls, cancellation and server loss. Check actual request bodies against synthetic test data.

  **Acceptance** — Reconcile the built-in model check with one warm-up and 20 timed requests at the server. Verify other features separately. No images reach a text-only endpoint. Unsupported, incomplete or late replies cannot trigger input. Verify token limits and thinking settings against measured server behavior. No alternate provider is used.

- [ ] **14 · Measure the 500 ms goal end to end** · *Performance QA*

  On the target 10th-generation i7 with 16 GB, use one independent timebase to measure acoustic speech end through the first correct visible result. Run direct, local-model and actual DeepSeek routes under idle and normal load. Include cold starts and warm sessions. Record request to review, final approval to effect and the entire exchange.

  **Acceptance** — Require every scored attempt to be correct and under 500 ms. Report attempts, correct results under 500 ms, misses, median, P95 and worst per route. An attempt at 500 ms or above misses the target. A wrong or missed action fails. Leave unsupported clocks unscored. Resolve the approval timing conflict openly before claiming universal compliance.

- [ ] **15 · Validate meeting capture and summaries** · *Meetings QA*

  Use a consenting multi-person bilingual meeting. Check device selection, level meter, explicit consent, voice start, pause, resume, Stop, mic changes, full disk, crash recovery and export. Compare local transcript and DeepSeek summary with a human reference.

  **Acceptance** — Capture stays off before approval and during pause. Saved audio remains recoverable after interruption. Summary requests use only the approved internal service and reviewed text or derived notes. Verify decisions, owners, dates, figures and uncertainties. Flag unsupported speaker identification.

- [ ] **16 · Verify data handling and recovery** · *Privacy and IT*

  Map settings, keys, recordings, transcripts, screenshots, exports, diagnostics, temporary files, backups and gateway logs. Exercise a second Windows account, crash paths and user deletion. Decide retention and access controls before real meetings.

  **Acceptance** — No session keys or unintended content appear in logs, support bundles or synced folders. Test who can read and delete each copy, including server-side data. Document approved locations, retention and recovery steps.

### Prepare operations and rollout

- [ ] **17 · Run a full working day and rehearse rollback** · *Operations*

  Run listening, meetings and desktop tasks alongside normal workloads. Track CPU, memory, disk and responsiveness. Exercise a quarantined component, restarts, settings migration, upgrade, rollback and removal using trusted offline packages. Have a fresh user follow the guide without coaching.

  **Acceptance** — The run completes without unexplained resource growth, hangs, stuck input or a lost meeting. The prior version and settings can be restored. Confirm how to stop control, collect redacted diagnostics, report a fault and recover without internet access.

- [ ] **18 · Sign off on one tested package** · *Release owner*

  Review failed and skipped tests, high-risk findings, operating limits and remaining exceptions. Pilot on disposable data with representative users. Establish rollout stop conditions, support ownership and an offline update path. Validate the unsigned ZIP with site application controls or the approved signing process. Compare all four release assets to the tested copies after transfer.

  **Acceptance** — One evidence pack identifies the exact ZIP, source, Windows builds, declared routes, test results, owners and rollback package. Resolve all isolation and unintended-action failures. Recheck affected gates after any change. Release only the configuration that was tested.

## The 500 ms decision

Use **strictly under 500 ms** from the last audible part of the command to the first verified correct screen change. Keep every attempt in the denominator. Measure real microphone and display timing on the target machine. Separate physical timing from accelerated replay, the built-in sample window, virtual screenshots and input submission. Start with 20 attempts per path and language, then repeat under load. Preserve the strict 20/20 speed check on the reference runs. A missing timing prevents a pass. Report all failures separately from the timing distribution of completed actions.

The current hands-free approval path deliberately requires **760 ms of quiet** so a speaker can withdraw approval. It therefore misses 500 ms before dispatch even begins. Keep that result visible. Any faster design must still reject corrections and late withdrawals. If a slower approval target is accepted later, record that decision explicitly. The existing target remains unmet for these actions.

## Evidence and handoff

- Use the [update guide](UPDATE.md), [Windows bench](tests/WINDOWS-VM.md) and [saved-run audit](tests/windows_vm/AUDIT.md). Some instructions describe the intended behavior of work in progress. Complete 01 before using them to certify a build.
- In [the release verifier](tests/verify_release.py), reconcile 29 expected flow tests with 31 in source, and 11 expected capture checks with 14. Validate the new assertions before updating counts. Include `benchmarks/meeting_content.jsonl`, `benchmarks/meeting_review.jsonl` and `docs/Windows practice.html` in the Windows QA kit. Verify that the runner’s `pending=True` call, accelerator fields and new scenario evidence are accepted and independently checked by the auditor.
- Use the [site checks](SITE-CHECKS.txt), [model diagnostic](diagnostics/README.md), [native journeys](tests/NATIVE-JOURNEYS.md) and [deployment guide](docs/Deployment.txt). Reconcile the site guide with the whole-desktop UI before handing it to users. Follow the [timing definitions](offline/timings.py) and [listener safeguards](offline/listener.py).
- For each check record the task ID, owner, date, ZIP and test revision, environment, result, evidence location and reviewer. Retain raw traces privately with separately trusted hashes. Share only sanitized aggregates. A fresh desktop should be able to repeat the acceptance run from the transferred kit.
