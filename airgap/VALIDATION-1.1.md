# Nova 1.1.0 RC1 · Known issues and validation

23 December 2026 · Windows 10 and 11 x64 · [Download](https://github.com/F4doraOfDoom/Nova/releases/tag/airgap-1.1.0-rc.1) · [Site checks](SITE-CHECKS.txt)

**For isolated evaluation only.** The main risk is that Nova understands a much smaller set of real requests than the familiar examples suggest. Start in a disposable session. Check every proposed action, field, text and recording destination. Keep Ctrl+Alt+F10 available. It cannot undo an action already delivered.

## Problems to fix before broad deployment

| Priority | Finding and effect | Work needed |
| --- | --- | --- |
| Critical | A completed scroll can fire before the speaker adds a correction. With a 73 ms pause it fired early in 48/120 synthetic pairs. At 85 ms it fired in 120/120. No early scrolls occurred at the tested 59, 65 and 70 ms gaps. | Offer more conservative turn detection, measure longer pauses and distinguish immediate actions from reviewable ones. Until then, give one complete command at a time. [Pause trials](research/results/speech/corrections-72.jsonl) |
| Critical | Preview and dispatch can see different controls. Earlier simulations clicked a replacement after hover, accepted a different tab sharing a long title prefix, treated a Save As box as multiline and let terminal shortcuts through. | RC1 rechecks labels after movement, compares full captions, checks multiline support and restricts the shortcut in the focused control. Regression simulations passed. Verify on actual Windows, including identical tab titles, embedded terminals, overlapping windows and delayed hover menus. The final check and OS input are separate operations. |
| High | Unseen everyday text routed exactly for **13 of 120 positive requests**. Another 24 of 24 negative prompts were correctly refused. The familiar command battery significantly overstates coverage for free-form language. | Improve paraphrase handling, label extraction, app context and recovery. Keep unsupported commands inert. Freeze fresh independent prompts for the next evaluation. |
| High | In the unseen mixed-language set **1 of 50 intended drafts** matched exactly. Two of 20 negative prompts produced unwanted offers. A draft still requires review. | Retain English terms and punctuation, recognize hesitations and withdrawals, test natural Israeli speech. Use explicit “type” or “כתוב” and verify the exact text. |
| High | English spoken approvals were unreliable in a synthetic cohort. Hebrew אשר passed 20/20 while English confirm passed 9/20. A separate mixed-tag challenge passed 0/20. | Test real voices, room noise, false wakes and reply echo. Keep wrong-digit and ambiguity refusals. Repeat a rejected command or use typed preview. [Wake trials](research/wake/README.md) |
| High | Sub-100 ms behavior is inconsistent even on a short warm local command. The wider bilingual test passed 35 of 40. | Measure physical speech through visible action on a 10th-generation i7 with 16 GB. Report the worst case and misses, including slow recognition and server calls. Never remove confirmation or shorten a safety check to gain a timing pass. |
| High | Server compatibility, actual response latency and summary accuracy remain unknown for the private DeepSeek deployment. A success response can still contain only reasoning or an unsupported action. | Test with the exact vLLM alias, bearer and CA setup, long transcripts, streaming and non-streaming, token limits, timeouts and a disconnected gateway. Confirm that thinking controls have a measured effect. [Diagnostic](diagnostics/README.md) |
| High | Multi-person meeting tests use simulated audio devices and generated samples. They cannot establish accuracy for an actual room or a meeting with overlapping voices. | Verify mic selection, disconnect, pause, stop and recovery. Check transcripts, omissions, decisions, dates, numbers and owners against consenting participants' test material. The microphone misses isolated headphone audio. Speaker identification is unavailable. |
| High | An offline test run covers only the exercised processes and code paths. An idle launch does not establish absence of all future network attempts. | Check process-aware TCP, UDP and DNS events with external traffic blocked on a clean Windows host. Then allow only approved internal services and repeat. Confirm that no model downloads occur. Test Chrome and Office traffic separately. |
| Medium | Local screen reading missed four of 48 Hebrew single targets. All 16 mixed single targets matched. Across 192 synthetic scenarios there were zero unsafe targets. | Expand fonts, scaling, visually similar labels and mixed-DPI monitors. Use the numbered grid for missing text and icons. [Target results](research/results/workday/labels-diversity.jsonl) |
| Medium | A successful Windows input call does not prove the destination application changed. RDP, elevated apps, protected controls, minimization and disconnected sessions can prevent capture or activation. | Exercise the real Chrome, Office, editor and accessibility flows plus everyday applications on an unlocked desktop. Repeat on two displays with differing scale, negative coordinates, focus changes and an active remote session. [Native exercises](tests/NATIVE-JOURNEYS.md) |
| Medium | The ZIP is unsigned. Application control and endpoint protection may block it. Available RAM, sustained CPU demand and actual microphone delay on the target machine are unverified. | Verify hashes, use approved internal software review and signing procedures and measure CPU and memory in each mode. Keep existing policy enabled. [Resource runs](research/results/resources/) |

## What the tests actually measured

The main battery tested 934 labeled rows across five active and two sleeping modes. All 734 required rows passed. The 200 challenges had 188 correct and 12 known misses. A success on this battery permits those 12 recorded misses. Its 6,538 checks include repetitions of the same requests. It starts with text and sends no OS input.

After freezing the RC1 implementation we evaluated separate, hash-pinned sets. The counts below use one prompt once across the active modes. They test exact routing, including arguments and draft text. A different implementation of a similar task may count as a mismatch. No wrong command here proves that a click or keystroke reached a real application.

| Unseen input | Expected output | Exact | Missed | Other outcomes |
| --- | --- | ---: | ---: | --- |
| [Everyday](research/results/rc1/general-text.jsonl) | 120 actions or drafts | 13 | 87 | 13 wrong routes or parameters, 3 changed texts, 4 unwanted text offers |
| Everyday | 24 refusals | 24 | 0 | None |
| [Mixed-language](research/results/rc1/blind-text.jsonl) | 50 drafts | 1 | 40 | 9 changed texts |
| Mixed-language | 20 refusals | 18 | 0 | 2 unwanted text offers |

For example, “Click the button that says New chat” retained “that says” in the label. “לחצי על Crop בתפריט למעלה” included the menu location in the search text. Opening Photos was classified as launching the application when the test expected switching to it. Those cases need different remedies. The mixed set requires literal payload matching. It measures more than technical-term retention. These inputs are public regression fixtures now. A future improvement on these same prompts is no longer an independent generalization result.

A separate stateful run passed 3,680 simulated desktop scenarios covering 18,662 turns. It exercises controller and dispatch decisions with simulated OS boundaries. The input, navigation, visual and everyday guard suites also passed. [Test source](tests/workday_stress.py)

## Timing and deployment boundary

The [five-recording bilingual run](research/results/speed/bilingual-4f.jsonl) used local speech recognition, E5 and a Windows test-window repaint under Wine on a Mac with 8 ms of simulated driver delay. Best 82.9 ms, median 86.3 ms, P95 108.7 ms and worst 123.1 ms. A prior packaged run on a shorter quiet test measured 73.6–134.4 ms with one miss in 20. The target is **strictly below 100 ms**. Neither run measured physical microphone, monitor scan-out, Windows on the target CPU, WAN latency, human approval or the private server. They cannot establish a universal lower bound. [Timing method](tests/BILINGUAL-LATENCY.md)

RC1 Windows ZIP SHA-256 is `28de8b9a5738b94d3e0655cf02b48a651c4709e7c04768d2c790fb20ac728823`. Packaging verified 1,386 files and a 108-component CycloneDX inventory. No organization credentials or field recordings are required for the tests. Use [the model archive](research/README.md), [the update guide](UPDATE.md) and [deployment instructions](docs/Deployment.txt) to reproduce them.

Local commands, wake words, screen reading, prerecorded responses and meeting transcription work without a model server. Meeting summaries require the configured service. The app allows a configured routable address. The test harness blocks external IP traffic separately. A physical Windows air gap, site monitoring and live inference remain unverified.

### RC1 packaged replay

The first run of the RC1 ZIP under Wine recorded **16/20** local E5 scrolls under 100 ms. Best 75.6 ms, median 79.5 ms, P95 127.7 ms and worst 146.5 ms. Other validation jobs were using the host at the same time. The result is a speed miss. The separate control saw a blocked outbound TCP and UDP attempt. With a saved test configuration the idle app made zero connections. The self-test recorded eight connections, all to 127.0.0.1. Do not generalize this to an unmeasured Windows session or to connections requested by the user.

### Published RC1 verification

All four [release assets](https://github.com/F4doraOfDoom/Nova/releases/tag/airgap-1.1.0-rc.1) downloaded from GitHub matched the local build byte for byte. The tag points to `550b495`. The first trace above ended during a Hebrew font test. After the test loaded the font from memory, the same ZIP completed the [full trace](evidence/1.1.0-rc.1/summary.json). The post-test manifest passed.

The [connection log](evidence/1.1.0-rc.1/connections.csv) contains zero idle connections, 8 self-test connections, 672 across the 516-test suite and 469 across 12 model simulator tests. All app connections went to loopback. Only the separate network probe targeted 192.0.2.1. The sandbox blocked its external TCP and UDP probes. These results cover the tested paths under Wine. Follow [the update guide](UPDATE.md) for native Windows checks.

| Synthetic local scroll to repaint | Under 100 ms | Best | P95 | Worst |
| --- | ---: | ---: | ---: | ---: |
| Standalone self-test | 19/20 | 74.8 ms | 79.8 ms | 158.9 ms |
| Suite self-test | 19/20 | 74.3 ms | 79.8 ms | 105.0 ms |
| Suite desktop | 20/20 | 74.1 ms | 80.0 ms | 98.1 ms |

### Synthetic speech on unfamiliar requests

**Hands-free accuracy is a release blocker.** These are accelerated replays of synthetic speech in three modes per prompt. They score proposals before desktop input. They cannot measure real-time latency. An exact draft includes punctuation and spacing.

| Dataset | Exact positives | Misses | Other positive errors | Correct abstentions |
| --- | ---: | ---: | --- | ---: |
| [General](research/results/rc1/general-scored.jsonl) | 16/360 | 290 | 30 wrong commands, 17 unwanted drafts, 7 changed texts | 71/72 |
| [Mixed Hebrew and English](research/results/rc1/blind-scored.jsonl) | 0/150 | 119 | 31 changed texts | 52/60 |

One general negative produced an unwanted draft. Six mixed negatives produced drafts and two interrupted. No live actions were taken. Before rollout, test with consenting speakers on target machines and independently check commands, corrections and exact text. Use a fresh set for future claims of generalization.

To reproduce scoring from `airgap` with the matching synthetic bank, run the following. The [manifest hashes](research/results/rc1/replay-pins.json) were reconstructed from the archives for replay, so they do not independently prove when the inputs were frozen. Both rescored files matched the archived results byte for byte.

```sh
export PYTHONPATH=.:../src
r=research/results/rc1
for d in general blind; do
  python -B research/runners/sealed.py asr "$d" "$r/$d-asr.jsonl" \
    --audio-root .work/research/v2 --frozen --full-matrix \
    --pins "$r/replay-pins.json" > "$d-recheck.jsonl" &&
    cmp "$d-recheck.jsonl" "$r/$d-scored.jsonl"
done
```

To regenerate hypotheses separately, run `python -B research/runners/utterances.py "$d-single-165" "$d-dual-165" "$d-push-165" --trace --audio-root .work/research/v2` with each dataset name. Keep new output separate. Timing and individual recognition results can vary.
