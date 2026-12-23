![Nova. A voice waveform meets a four-point star above a mountain observatory.](../airgap/docs/artwork/nova.svg)

<h1 align="center">Control Windows by voice in Hebrew and English</h1>

<p align="center">
  <strong>Windows 10 and 11 x64 · 1.1.0 RC3 · Lab use only</strong><br>
  <strong><a href="https://github.com/F4doraOfDoom/Nova/releases/download/airgap-1.1.0-rc.3/Nova-1.1.0-Windows-x64.zip">Download the Windows x64 ZIP</a></strong> &nbsp; · &nbsp;
  <a href="https://github.com/F4doraOfDoom/Nova/releases/download/airgap-1.1.0-rc.3/SHA256SUMS.txt">Checksums</a> &nbsp; · &nbsp;
  <a href="#your-first-command">Quick start</a> &nbsp; · &nbsp;
  <a href="../WHATS-NEXT.md">What’s next and known issues</a>
</p>

Say **“Nova, scroll down”** to move through a document, then **“נובה, תגלול למעלה”** to scroll back up. Nova runs speech recognition, button lookup and everyday commands on your PC. You can leave the server settings empty.

> [!WARNING]
> **Use an isolated PC and disposable files.** This unsigned preview controls the whole desktop. Scrolling and pointer movement can happen without approval. In a [separate synthetic replay](../WHATS-NEXT.md), Nova missed three of nine Stop requests. Press **Ctrl+Alt+F10** to stop desktop control. Check all dictated text.

## Watch Nova in action

[Voice modes](#your-first-command) · [Command examples](#speak-to-the-app-in-front-of-you) · [Meeting transcripts](#record-a-meeting) · [Benchmarking](#how-long-does-a-command-take)

![Nova RC3 in a Windows 11 practice window. English speech scrolls down, Click Save without the wake word leaves the button untouched, Hebrew speech scrolls back up, and Nova stops listening.](../airgap/docs/artwork/nova-voice.gif)

*Windows 11 virtual machine · Synthetic speech · 6× playback · [Still frame](../airgap/docs/artwork/nova-voice.png)*

Watch the first visible line move from **001** to **010** and back. “Click Save” without the wake word leaves the counter at zero. “Nova, stop” closes the virtual microphone in this run. All four checks passed in the [scroll test](../airgap/tests/windows_vm/BENCH.md). The VM clock ran at one sixth of normal speed, so timing was unscored. The full Windows suite, room microphones and on-premises DeepSeek still need testing.

All four demos use the [RC3 Windows package](https://github.com/F4doraOfDoom/Nova/releases/tag/airgap-1.1.0-rc.3), which displays **v1.1.0**. The next three show scripted steps in the app under Wine, with captions and edited timing.

## Your first command

1. **Extract the ZIP.** Verify its SHA-256 against a trusted copy of the checksums. Choose **Extract All** to a short local path and open **Nova.exe**. Keep `runtime` and `Info` beside it. The runtime and speech models are included.
2. **Check the PC.** In **Offline check**, select **Run offline check**. Leave the sample window open. This tests bundled audio and local inference without using your microphone. Deselect any saved server test for a local run.
3. **Try your mic.** In **Desktop**, choose a microphone and select **Test mic**. Speak, check the level and stop the test. Choose **English + Hebrew**, your display and **Hands-free**. Select **Start listening**, review the permissions and wait for the voice bar.
4. **Say “Nova, show windows”** or **“נובה, הצג חלונות”**. Look for your open apps. Say **“Cancel”** or **“בטל”** to dismiss the list.

![Nova RC3 switches between Hands-free and Push to talk, then opens the English and Hebrew command examples.](../airgap/docs/artwork/nova-desktop.gif)

*In Hands-free mode, start with “Nova” or “נובה”. In Push to talk, hold F8 while speaking and skip the wake word. [Still frame](../airgap/docs/artwork/nova-desktop.png)*

## Speak to the app in front of you

| Try this | English | עברית |
| --- | --- | ---: |
| Switch to an open app | Nova, switch to Word | נובה, עבור לוורד |
| Read further | Nova, scroll down | נובה, גלול למטה |
| See connected displays | Nova, show screens | נובה, הצג מסכים |
| Select a visible button | Nova, click Save | נובה, תלחצי על שמור |
| Dictate into a blank document | Nova, dictate hello | נובה, כתוב שלום |
| Discard a proposal | Cancel | בטל |
| Stop listening | Stop | עצור |

**Check the target before you approve.** Button lookup is on by default. Nova reads Windows control names and may look at visible text in the active window locally. If the match is ambiguous, say the full label, such as “Nova, click Save As”. If the marker is wrong, cancel. Only when the displayed code is **7**, say **“Nova, confirm seven”** or **“נובה, אשר שבע”**.

**Prefer push to talk?** Switch on the voice bar. Hold <kbd>F8</kbd>, say “click Save” without the wake word and release. Hold it again to confirm. To try a typed command instead, use **Desktop → Preview**.

**To stop active control**, press <kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>F10</kbd>. Scrolling and pointer movement can happen immediately. Stopping cannot undo input already sent. During spoken replies, hands-free mode listens only for Stop and Cancel.

### Mix languages in a draft

Focus a blank chat field with **Review mixed Hebrew and English drafts** enabled. Try **“נובה, תפתח subagent חדש שעושה grilling”**. Check the English terms and the destination before approving the draft. Nova types the approved text without pressing Enter. You decide when to send it. The receiving app decides what to do with the request.

## Record a meeting

Get everyone’s agreement, then open **Meetings** and use **Test mic** to check the room microphone. Choose **Record meeting** or say **“Nova, start recording a new meeting”** and approve the microphone and language. Desktop control pauses while you record. Stop and save when finished.

![Nova RC3 imports a fictional bilingual WAV and transcribes it locally. A scripted edit corrects the second line after Nova flags two possible readings.](../airgap/docs/artwork/nova-meetings.gif)

*The demo uses a synthetic recording. At transcript time **00:00:04**, the script demonstrates how to correct the English sentence manually. No transcript was sent to a server. [Still frame](../airgap/docs/artwork/nova-meetings.png)*

**Check English** flags words to review even when the counter reads **0 unclear sections**. The counter tracks quiet or undecodable audio. Listen to the flagged lines and keep only the correct wording.

A room microphone can miss remote participants, headphone audio and overlapping speech. Nova doesn’t identify speakers. Check the transcript and save a copy locally. For a summary, choose **Review and summarize** and verify the destination and text before sending. Audio stays on the PC. Check dates, amounts, decisions and owners before exporting to Word or text.

## What leaves the PC?

| Feature | Where it runs |
| --- | --- |
| Speech, desktop commands, button lookup, spoken replies and transcription | Locally on Windows |
| **Suggest** | The bundled multilingual E5 model matches requests to supported actions locally. |
| **Ask**, server tests and summaries | Your configured Chat Completions service receives requests. Enabling voice **Ask** sends a warm-up request, then the words after “ask” or “שאל”. Summaries use the text you approve. |
| Websites and other apps | Each app uses its own network settings. |

For an approved OpenAI-compatible service such as a private DeepSeek deployment, open **Connection**. Enter the base URL or full `/v1/chat/completions` URL and exact model ID. Prefer HTTPS. Choose **Test and save**. Leave images off for text-only models. Use `127.0.0.1` only for a service running on this PC. Nova has no public inference fallback. Your network enforces the air gap.

## How long does a command take?

Standard hands-free mode waits for **380 ms of silence** to allow corrections. With **Fast scroll** enabled, a short scroll command can trigger after a **72 ms pause**, even if you’re about to correct it. Total response time also includes recognition, command processing and the display update.

In **Benchmarking**, choose **Replay audio** to compare each stage’s time with its budget. Choose **Test my voice** to include your microphone or **Test model** to measure the configured server.

![Nova RC3 replays a bundled scroll command and shows the budget, actual duration and result for each stage.](../airgap/docs/artwork/nova-benchmark.gif)

*Replay stops at the app’s feedback. It skips the microphone, Windows input, physical display and server. The 500 ms end-to-end goal remains unverified. [Still frame](../airgap/docs/artwork/nova-benchmark.png)*

See [What’s next](../WHATS-NEXT.md) for RC3 results and the [earlier RC2 checklist](../airgap/VALIDATION-RC2.md) for the original test criteria.

## Guides and development

- [First-use guide](../airgap/docs/START%20HERE.txt) · [Network, privacy, custom voices and troubleshooting](../airgap/docs/Deployment.txt) · [Site checks](../airgap/SITE-CHECKS.txt)
- [Model trials and benchmarks](../airgap/research/README.md) · [Bilingual timing method](../airgap/tests/BILINGUAL-LATENCY.md) · [Windows verification](../airgap/tests/NATIVE-JOURNEYS.md)
- [Build Nova](../airgap/README.md) · [Update and release](../airgap/UPDATE.md) · [Maintainer instructions](../AGENTS.md)

Nova is a Windows fork of [Freefall](https://github.com/walidboulanouar/freefall). The downstream application, build scripts and tests live in [airgap/](../airgap/). The upstream [README](https://github.com/walidboulanouar/freefall/blob/67d375713405aab12cea4bc5eadab121d822af71/README.md) describes the original distribution. [License](../LICENSE).
