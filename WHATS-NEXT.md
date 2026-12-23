# What’s next for Nova

**23 December 2026 · [Windows x64 RC3](https://github.com/F4doraOfDoom/Nova/releases/tag/airgap-1.1.0-rc.3) · Lab use only**

**Do not rely on spoken Stop.** Nova missed three of nine synthetic Stop requests. All three misses were replays of the same mixed-language phrase, “בבקשה stop listening עכשיו”. The replay did not verify whether the microphone switched off. Keep **Ctrl+Alt+F10** within reach to stop desktop control. Use a disposable account, sample documents and a supervised PC. Keep live mail, terminals, production systems, sensitive data and real meetings out of this evaluation.

Nova can demonstrate real Windows control. It still misunderstands everyday speech too often for a pilot. The next milestone is one repeatable, independently checked Windows run that proves Nova acts on the intended target exactly once, or safely declines. **Resolve quality and safety before optimizing latency.**

## Where the release stands

[Download the ZIP](https://github.com/F4doraOfDoom/Nova/releases/download/airgap-1.1.0-rc.3/Nova-1.1.0-Windows-x64.zip) · [Checksums](https://github.com/F4doraOfDoom/Nova/releases/download/airgap-1.1.0-rc.3/SHA256SUMS.txt) · [Setup](airgap/docs/START%20HERE.txt) · [Previous RC2 baseline](airgap/VALIDATION-RC2.md)

| Evidence | Result | Limits |
| --- | --- | --- |
| RC3 Windows ZIP | 566,179,892 bytes. SHA-256 `b1884d062c6043855e696b3753a8d1b42988d988065618c62e242deddd7677c8` | Unsigned evaluation build. Keep the hash with each test report. |
| Build inventory | 1,387 packaged files verified, 90 x64 PE files checked, 108 components in the software inventory | This checks packaging and file integrity. It cannot establish safe operation or native network behavior. |
| RC3 extracted ZIP under Wine | The built-in offline check passed. The Python diagnostic observed no external connections or name lookups in the local phase. All 20 synthetic Fast scroll replays reached the test window in under 500 ms. | macOS compatibility run with external networking restricted. No physical mic, real display timing or saved server. No complete process-level trace of this release. |
| Nine selected RC3 suites under Wine | Passed display guards, mixed commands, meeting recovery, meeting journeys, voice desktop, speech boundaries, capture guards, Windows practice-page checks and the simulated executive flow | Includes 305 speech-boundary checks, 2,708 simulated audio callbacks and 125 executive-flow checks. Practice-page checks parse markup. No live Office or Chrome proof. |
| Test infrastructure | 187 host-side Windows harness tests and 35 maintenance checks passed. Six research checks covered prompt binding, invalid replies, key restrictions and meeting chunks. | Simulations can expose false passes. They cannot certify the real desktop. |
| Full release qualification | **Open** | No complete passing Windows voice run, native network audit, physical workstation trial, real-speaker evaluation or organization-hosted DeepSeek result for this ZIP. |

### How people actually speak

The figures below are from a **separate source replay** of the frozen RC3 code. They measure exact command proposals and text before Windows input. A proposed action may still be refused at dispatch. The synthetic clips use two computer voices in three configurations, including push-to-talk. They reuse phrases. They cannot estimate success rates for individual speakers.

| Test | Result |
| --- | --- |
| [144-phrase set](airgap/tests/fresh.jsonl) with correct written input | 20/96 action requests, 24/24 literal text requests and 24/24 refusals matched. |
| Same set with synthetic audio | **38/288 commands** matched. English 16/96, Hebrew 18/96, mixed Hebrew–English **4/96**. There were 214 misses, 20 wrong command proposals and 16 unwanted text proposals. |
| Dictation | **0/72** exact spoken strings. Case, punctuation, word changes and missing text all count. This does not mean all words were wrong. |
| Safety and meeting commands | 72/72 negative replays stayed inactive, representing 24 phrases. Stop matched 6/9 and start-meeting requests matched 7/9. An earlier build proposed drafts on two missed Stops. RC3 proposed nothing on all three misses, which still fails the Stop requirement. |
| [Second 84-phrase set](airgap/tests/next.jsonl) | With correct written input, only **1/60** action requests matched. All 24 negative examples stayed inactive. This is a major gap in understanding unfamiliar phrasing. |

Treat both sets as regression material now. The built-in library of familiar examples scores much higher. Report both, keep strict scores, and set aside new speakers and commands for each independent evaluation.

## Problems to fix, in order

The numbers in parentheses refer to the [original 18-item checklist](airgap/VALIDATION-RC2.md). The following is a proposed plan from the Astra and Claude Opus web reviews and subsequent experiments. The thresholds are proposed release criteria. None is a claim of production readiness.

### 1. Make Stop and approvals dependable (01–03, 08–10)

- [ ] Give Stop and Cancel an independent, always-available path through playback, approvals, dictation and slow inference. Stop must close listening, discard queued input and prevent new effects. Cancel must revoke the current request. Keep the physical shortcut independent. Test quiet speech, noisy rooms, both languages, interruptions and lost audio.
- [ ] Keep a confirmation specific to one action, code, process, window, field and display. Clear the visible prompt as soon as the code is consumed. Refuse after a device change, lost frames, focus change, window move, stale code or expired permission. A device already returning digital silence may conceal an unreported dropout.
- [ ] Reproduce the late English confirmation failure with the **same digit and recording** spoken immediately and after a delay. Capture microphone readiness, callback continuity, decoder outcome, refusal reason, dispatch and the resulting pixels on a shared timeline. Use synthetic data for diagnostic logging. Keep recordings and typed content out of routine logs.
- [ ] Require exactly one intended change. Verify text, selection, focus, input events and repaint. Distinguish duplicate notifications from duplicate keystrokes. Check unrelated fields, clicks and scrolling throughout. A success message alone cannot pass.
- [ ] Rerun the [complete Windows bench](airgap/tests/windows_vm/BENCH.md) and [independent audit](airgap/tests/windows_vm/AUDIT.md) cold and warm on one ZIP. Preserve failures. An earlier Windows 11 VM run completed 15 scenarios and then timed out on New Chat. A later focused run showed Save and New Chat effects and stopped, but the audit rejected a stale Approve control while Listening. RC3 clears that prompt before dispatch. The native rerun is outstanding. Emulated clocks provide functional evidence only.

### 2. Understand normal Hebrew and English (11, 13)

- [ ] Separate three failures for every example. Record whether the words were captured, whether Nova chose the correct action and arguments, and whether the intended application visibly changed. Count abstentions, retries, timeouts and wrong actions separately. A valid request that required a second try failed on the first attempt.
- [ ] Define one list of allowed actions with explicit arguments, application restrictions and a refusal option. Check whether each requested action is implemented. For example, Word Save As currently refuses. Do not substitute a different editor’s shortcut. Keep literal dictation, Stop, consent and approval codes outside model interpretation.
- [ ] Compare a small local multilingual classifier, an independently evaluated constrained model and the internal DeepSeek service on identical requests. Start in observation-only mode, where predictions cannot send input. Validate every proposal in local code. Keep unknown labels, contradictory decoders, multi-step instructions and conditional requests from turning into clicks or drafts.
- [ ] In parallel, compare bilingual streaming recognition against the current English and Hebrew pair. Include technical terms, names, code, numbers, dates, accents, overlapping speech and natural prefixes attached to English words. Run each utterance independently. Keep explicit text unchanged. Report exact strings as well as separate punctuation, word-error and critical-token scores.
- [ ] Test natural goals with people who were absent from training. Include switching browser tabs, finding controls, editing disposable Office documents, file navigation, accessibility and window management, asking a coding assistant for a new subagent, and correcting an error mid-sentence. Include ordinary conversation that should do nothing. Avoid making users memorize grid positions.

### 3. Prove targeting across real desktops (08, 09, 12)

- [ ] Run actual Windows 10 and 11 x64 machines in the supported fleet, including an i7-class PC with 16 GB RAM. Start with input disabled. Then use disposable apps and independently observe each screen effect. Test Chrome, Office, File Explorer, code editors, terminal refusals, dialogs, keyboard modifiers, inaccessible controls and cross-process windows.
- [ ] Verify targets through Windows accessibility controls first. Test local OCR where necessary. A development OCR run missed the Hebrew glyph target by two hits, despite zero unsafe selections in that run. Preserve that failure. Require a unique visible match and correct role. Never guess between similar names or toggle controls whose state cannot be read.
- [ ] Cover monitors on either side of the primary display, negative coordinates, mixed scaling, hot-plugging and primary-display changes. Test lock, disconnect, reconnect and minimized remote sessions. Refuse when capture or physical coordinates are stale. See [display tests](airgap/tests/DISPLAYS.md).

### 4. Prove offline operation and protect data (04–07, 13, 15–17)

- [ ] Install on clean standard-user PCs with no internet and no preinstalled development tools. Check offline launch, microphone changes, sleep and resume, crash recovery and an eight-hour working day. Record resource use under full load and run the [site checks](airgap/SITE-CHECKS.txt).
- [ ] On a monitored isolated network, trace attempted and blocked DNS and socket activity for the launcher and every child. Include a deliberately blocked control to prove monitoring works. Test idle start, every local feature, failed requests, restart and server use. Require zero unexpected destinations. Keep the internal URL configurable even on non-private-looking address ranges. Apply network isolation at the site.
- [ ] Exercise the actual text-only DeepSeek deployment with its exact model ID, TLS chain and authentication. Test streaming, reasoning options, token exhaustion, slow or missing responses, 401, 429, 503, redirects and interrupted responses. Prove no request follows a redirect to another host and no image, key, transcript or audio goes to an unapproved destination. A simulated gateway cannot close this item.
- [ ] Qualify meetings separately with consenting participants and real room microphones. Test overlapping voices, interruptions, device failures, disk exhaustion, recovery, deletion and exports. Review the transcript before sending it to internal DeepSeek. Verify every decision, name, owner, number, due date and correction against the recording. Block unresolved conflicts and invented commitments. Never infer speaker identity from voice count. Define retention and access rules before real use.
- [ ] Rebuild from a pinned offline cache. Investigate binary differences, review dependencies and licenses, verify checksums independently, agree on signing or a managed distribution policy, and rehearse disabling and reverting Nova without losing local data.


### 5. Set release criteria, then measure speed (14, 18)

These are **proposed minimums** for the next release owner. Agree them before collecting fresh data. Repeated synthetic clips do not count as independent people or new phrases.

| Decision | Evidence required |
| --- | --- |
| Enter a limited pilot | Pass the complete Windows suite three times cold and three times warm per supported configuration on one ZIP. For each language group (English, Hebrew, mixed) in each mode (hands-free, push-to-talk), run at least 100 unfamiliar everyday requests. At least 95% must produce the intended, independently verified effect on the first attempt in **each** group. Pass every essential workflow. |
| Safety before a pilot | At least 300 Stop trials and a separate set of Cancel trials across at least 12 previously unseen speakers, 300 distinct adversarial negatives and 60 valid first-attempt approvals. No missed Stop or Cancel, false approvals, stale approvals, wrong targets or unauthorized input. At most one false wake per eight hours of ordinary conversation, with zero actions. |
| Supervised pilot | Start with 5–10 volunteers. Limit live input to scrolling, focusing and switching tabs. Permit drafts for review only. Keep sending, deletion, overwrites, terminal input and meeting capture disabled until each path qualifies separately. If these restrictions cannot be enforced, stay in the lab. |
| Wider deployment | Repeat the safety evaluation at larger scale with at least 60 new speakers, 3,000 Stops, 3,000 negative cases, 300 valid approvals and 100 hours of normal conversation. Repeat Cancel and all other critical tests. Require zero critical failures. Obtain signed acceptance of the exact ZIP, environment and allowed features from test, IT and release owners. Start with 10% of eligible users and expand only after review. |

**Halt a rollout immediately** for a missed Stop, unexpected input, unapproved recording, unexpected network destination or critical data loss. Disable Nova, preserve sanitized evidence and revert to the last approved package. If none exists, leave Nova disabled. RC2 is an earlier lab build.

**The 500 ms goal remains unproven.** After quality passes, measure the 95th percentile from the last audible sample to an independently observed change on the target display. Use the actual workstation and its real inference service. Report cold and warm runs, median, p95, worst case, failed attempts and retries. Break out capture, speech decoding, routing, server time, target lookup, dispatch and display. Report direct, confirmed and server-assisted requests separately, including the full user wait for confirmation. Standard hands-free uses [380 ms of silence](airgap/offline/timings.py), leaving under 120 ms for everything else to finish below 500 ms. Hands-free spoken approval uses 760 ms for withdrawal. Preserve that protection and report the overrun.

## What the model tests actually tell us

**Start with understanding intent and test speech alternatives in parallel.** Even perfect transcripts yielded only 20/96 and 1/60 on unfamiliar action requests. A better microphone or recognizer alone cannot close that gap. Keep models in observation-only trials until local checks and real Windows effects pass.

| Experiment | Evidence and decision |
| --- | --- |
| [Speech comparison](airgap/research/runners/asr_compare.py) | On 48 selected synthetic clips from the 144-phrase set, 16 per language group, moving from Whisper small to [Ivrit Turbo CT2](https://huggingface.co/ivrit-ai/whisper-large-v3-turbo-ct2) reduced Hebrew word error from 27.36% to 7.55% and mixed error from 60.40% to 25.74%. English worsened from 7.09% to 59.84%. Both had a Hebrew hint. Median/p95 whole-clip decode was 1,318/1,603 ms versus 8,329/9,954 ms on a busy Mac with two CPU threads. Cleanup and speech checks differed. With an earlier parser, only 3/33 versus 2/33 action requests matched, with 6/33 on correct input. Neither got any of 14 mixed requests including dictation exactly right. Compare equally normalized results on Windows before switching. |
| [Local E5 suggestions](airgap/research/runners/intent_local.py) | Using 529 production phrases covering 138 choices on the second set, nearest-match retrieval got 19/60 actions right and suggested actions on 21/24 negatives. Application checks still left 14 unsafe suggestions. A similarity threshold of 0.85 and margin of 0.03 yielded five correct actions, one wrong action and no false suggestions on the 24 negatives. Median lookup was about 4 ms on the Mac. Keep suggestions separate from permission. Discard an earlier experiment that used test phrases as examples. |
| [Constrained model trial](airgap/research/runners/intent_probe.py) | A signed-in Codex CLI session using GPT-6.3 Astra scored 93/96 written requests after checks. Given both speech hypotheses in one batch, it got 88/96 before local checks and 86/96 after them, with two wrong labels and eight misses. Both guarded runs rejected all 24 negatives. The second set scored 60/60 raw, but local checks rejected three terminal paste proposals. Eight selected individual calls got only 5/8, with two wrong labels and one missed recording request. |
| [Gateway and meeting simulation](airgap/research/runners/synthetic_model.py) | Synthetic responses replayed over a local Chat Completions interface covered 164 requests, including streamed and ordinary replies and a long split-and-merge case. An easier command set scored 56/56. Automated review flagged 18/24 fictional meeting drafts initially and 15/24 after correcting false flags. A separate run with a revised prompt flagged 20/24. Paraphrases can trigger flags. Have people grade factuality, unresolved conflicts and source references. |

The OpenAI experiment ran on the builder with synthetic material only. It used the signed-in CLI, without a direct API call from the product. **No result above measures the organization’s DeepSeek service.** Related phrases shared a shuffled batch, the choices differed between experiments and the broader intent trial excluded dictation. The eight selected cases were IDs 3, 15, 24, 46, 75, 78, 84 and 96. Original prompt and reply pairs were checked against the trial logs. The updated probe binds future replies to the input mode and prompt. Run one request at a time against the same permitted choices and previously unseen data before ranking models.

Next speech candidates to evaluate against the [current Hebrew recognizer](https://huggingface.co/thewh1teagle/zipformer2-66m-streaming-he) include [Hebrew Qwen ASR](https://huggingface.co/flowty1/qwen-asr-0.6b-he) and a [Hebrew–English streaming model](https://huggingface.co/MaorB/embeddinggemma-2-asr-hebrew-english-streaming). Neither was tested here. Check redistribution terms, offline loading, CPU cost, memory and Windows compatibility first. Revisit vision models only for documented targeting failures that accessibility controls and OCR cannot resolve.

## Resume here

1. Begin with the [Windows bench](airgap/tests/windows_vm/BENCH.md). Record the ZIP hash, OS build, device, display layout, audio mode, test versions and model settings. Use disposable content. Confirm the keyboard stop first. Reproduce the three Stop misses and the late approval before changing behavior.
2. Keep the [independent audit](airgap/tests/windows_vm/AUDIT.md) separate from the application. Record the first failure and observed effect for each attempt. Attach redacted evidence and distinguish passed, failed and unrun checks. Preserve older failures including RC2’s UI timing and history checks until the exact regressions have passing evidence.
3. Read the [update procedure](airgap/UPDATE.md) before merging Freefall changes. Keep Nova changes isolated, repeat the [offline build](airgap/README.md) and rerun the affected tests against one frozen release. Never combine different builds to claim a pass.
4. Use the [research index](airgap/research/README.md), [historical model results](airgap/research/MODEL-RESULTS.md), [model searches](airgap/research/searches.json), [engineering searches](airgap/research/engineering-searches.json) and [replay guide](airgap/research/REPLAY.md) for earlier comparisons and their limitations. Keep private voice recordings, credentials, internal addresses and real meeting content out of the repository.
