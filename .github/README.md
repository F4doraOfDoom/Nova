# Nova

**Control a Windows desktop by voice in Hebrew, English or both.** Switch windows, move between displays, click a numbered grid and dictate into the focused field. Nova runs speech recognition and common commands locally. For executive summaries, connect your organization's DeepSeek service.

[Download the Windows x64 preview](https://github.com/F4doraOfDoom/Nova/releases/download/airgap-1.1.0-rc.1/Nova-1.1.0-Windows-x64.zip) · [Checksums](https://github.com/F4doraOfDoom/Nova/releases/download/airgap-1.1.0-rc.1/SHA256SUMS.txt) · [Known issues and test results](../airgap/VALIDATION-1.1.md)

> **1.1.0 release candidate 1** is an unsigned test build for Windows 10 and 11 x64. Start on an isolated test desktop with disposable documents. Native Windows, room audio and private inference validation remain open.

![Nova Desktop with hands-free and push-to-talk choices, microphone selection, display controls and spoken replies](../airgap/assets/screenshots/desktop-voice.png)

## Try it in a blank document

1. Transfer the Windows ZIP and verify its SHA-256 against a trusted copy of the checksums. Choose **Extract All** to a short local folder. Open **Nova.exe** beside `runtime` and `Info`. No installer, system Python, Wine or online model download is required.
2. Open **Offline check** and choose **Run offline check**. Leave the sample window open. Nova checks the files, bundled speech, local inference and scrolling without opening your microphone.
3. In **Desktop**, choose a microphone, select **Test mic**, then stop the test. Choose **English + Hebrew**, select a display and click **Start listening**. Review the permission prompt and wait for the voice bar.
4. Try a command below. You can also type a command in **Desktop** and choose **Preview**. For actions requiring approval, check the destination and the proposed text before you confirm.

| Action | English | עברית |
| --- | --- | --- |
| Show a numbered grid | Nova, show grid | נובה, רשת |
| Zoom into the middle cell | Nova, zoom five | נובה, הגדל חמש |
| Request a click | Nova, click two | נובה, לחץ שתיים |
| Approve only when the current code is 7 | Nova, confirm seven | נובה, אשר שבע |
| Switch displays | Nova, screen two | נובה, מסך שתיים |
| Scroll | Nova, scroll down | נובה, גלול למטה |
| Cancel a proposal | Cancel | בטל |
| Stop listening | Stop | עצור |

**Hands-free** uses the selected wake word. **Push to talk** uses F8. Hold it while speaking, omit the wake word and release it to finish. Switch modes on the voice bar. During spoken replies, hands-free mode listens only for Stop and Cancel. **Ctrl+Alt+F10** stops active control. It cannot undo input already sent.

Scrolling and pointer movement can happen immediately. Clicks require confirmation. **Find buttons by name** checks Windows accessibility controls first, then uses local optical character recognition when appropriate. Check the marker. If a label is missing or ambiguous, use the grid.

## Mixed-language work

With a chat input focused, try **“נובה, תפתח subagent חדש שעושה grilling”**. Nova can propose an editable draft. Check the English terms before approving. Sending it is a separate action. The receiving tool decides whether to create an agent. A text-only DeepSeek endpoint can recommend a supported action, but cannot see your desktop.

## Record a meeting

Select **Meetings**, choose the room microphone and watch the input level during **Test mic**. Get everyone's agreement. Choose **Record meeting** or say **“Nova, start recording a new meeting”** and approve the microphone and language. Desktop control pauses for recording. Stop and save when finished.

![Meeting review with a fictional bilingual transcript, local file and server destination](../airgap/assets/screenshots/meetings.png)

The microphone captures people it can hear. Headphones, remote participants and overlapping voices may be missed. Nova does not identify speakers. Review the transcript, then choose **Review and summarize** to approve sending text to your configured server. Audio stays on the PC. Verify names, amounts, dates, decisions and owners before exporting a Word or text document.

## What needs a server?

| Feature | Where it runs |
| --- | --- |
| Voice, typed commands, grid, local button lookup, prerecorded replies and transcription | Windows PC |
| **Suggest** | Bundled multilingual E5 model for matching a request to a supported action |
| **Ask**, model testing and meeting summaries | Your configured OpenAI-compatible Chat Completions service |
| Opening websites and using other apps | Those apps use their own network settings |

In **Connection**, enter the approved base URL or full `/v1/chat/completions` URL and exact model ID. Prefer HTTPS. Select **Test and save**. Leave images off for text-only deployments. `127.0.0.1` means this PC. A different reachable host or IP is supported. Your network enforces the air gap. Nova has no public inference fallback.

## Measure responsiveness

**Benchmarking** shows each stage's budget and actual time. Use **Replay audio** for a repeatable sample, **Test my voice** for the real microphone and **Test model** for the server. The goal is under 100 ms from the end of speech to the first visible action. It is not guaranteed. A local scroll replay excludes the physical microphone and monitor refresh. Slow commands, speech errors and model calls are covered in the [validation report](../airgap/VALIDATION-1.1.md).

## Deployment and development

- [First-use guide](../airgap/docs/START%20HERE.txt) · [Network, privacy, custom voices and troubleshooting](../airgap/docs/Deployment.txt) · [Site checks](../airgap/SITE-CHECKS.txt)
- [Model trials and benchmarks](../airgap/research/README.md) · [Bilingual timing method](../airgap/tests/BILINGUAL-LATENCY.md) · [Windows verification](../airgap/tests/NATIVE-JOURNEYS.md)
- [Build Nova](../airgap/README.md) · [Update and release](../airgap/UPDATE.md) · [Maintainer instructions](../AGENTS.md)

Nova is a Windows fork of [Freefall](https://github.com/walidboulanouar/freefall). The downstream application, build scripts and tests live in [airgap/](../airgap/). The upstream [README](https://github.com/walidboulanouar/freefall/blob/67d375713405aab12cea4bc5eadab121d822af71/README.md) describes the original distribution. [License](../LICENSE).
