# Freefall On-Prem

Run [Freefall](https://github.com/walidboulanouar/freefall) on an isolated Windows 10 or 11 x64 desktop. Type or dictate a task, preview it, and let Freefall work in one selected application. Connect your own OpenAI-compatible Chat Completions service for model-assisted tasks.

**[Download the Windows x64 ZIP · 1.0.0 · 221 MiB](https://github.com/F4doraOfDoom/freefall-airgap/releases/download/airgap-1.0.0/Freefall-Airgap-1.0.0-Windows-x64.zip)**

[Checksums](https://github.com/F4doraOfDoom/freefall-airgap/releases/download/airgap-1.0.0/SHA256SUMS.txt) · [Release and component inventory](https://github.com/F4doraOfDoom/freefall-airgap/releases/tag/airgap-1.0.0) · [Test results](../airgap/TESTING.md)

## Start on a disconnected PC

1. On a connected transfer station, download the **Windows x64 ZIP**. Verify its SHA-256 before and after transfer. Only this ZIP is needed on the desktop.
2. Select **Extract All** into a short local path. Open **Freefall.exe** in the extracted folder. The program runs as a regular user with its own runtime and speech model. This community build is unsigned. Follow your organization's software approval process.
3. Open **Offline check → Run offline check**. It checks the files, recognizes recorded speech and exercises both model modes using a local simulator. Try **Local typing → Test a real window** for a disposable text box.
4. On **Task**, try **Dictate**, speak after recording starts, then click **Finish**. Review or edit your words. For a simple test, select an empty document in a running application and preview `type "Hello"`. **Run in app** can change data. Press Esc twice or use **Stop** to interrupt.

## Use your internal DeepSeek deployment

In **Connection**, enter your internal `https://…/v1/chat/completions` URL, confirm the exact model ID and add a bearer key if needed. The editable suggestion is `deepseek-v4.1-flash-1214`. Select **Test and save**. It checks generated samples. A server that cannot identify images can use Windows UI Automation controls. The key stays in memory for this session.

| Mode | Where the data goes |
| --- | --- |
| Dictation | Bundled multilingual Whisper runs on the desktop CPU. Recording fills the editor. |
| Built-in typing, scrolling and key commands | Directly to the selected app, without a model call or screen capture. |
| Controls only | The internal server gets the task and accessible app text, including labels and field values. |
| App images | The internal server can also receive images of windows in the selected app instance. |

**Preview** can send app data to the configured model. It sends no input to the app. Close sensitive documents first. App images need Windows 10 1903 or later, a supported graphics driver and a model that accepts images. Some programs expose few usable controls.

There is no updater, first-run download or cloud fallback. Keep egress restrictions in place, including on the model server. Use internal DNS or an IP address. The desktop and other apps have their own network behavior.

### Verify the local model before using real data

DeepSeek [lists V4.1 Flash 1214 as supporting computer use](https://api-docs.deepseek.com/guides/computer_use/). Its [vision interface](https://api-docs.deepseek.com/guides/vision/) accepts inline JPEGs. Your internal server decides which capabilities and model name it exposes. **Test and save** checks text and, if enabled, a generated color image. The optional [model check](../airgap/diagnostics/README.md) also scores target selection and command format without executing any proposed action.

## Update the fork

**[Start the release runbook](../airgap/UPDATE.md)** to merge an upstream update, verify the native client, rebuild without internet, trace attempted connections, test Windows and the internal model, and publish a verified release. [AGENTS.md](../AGENTS.md) and [CLAUDE.md](../CLAUDE.md) point future maintainers to the same procedure.

## Documentation

- [Quick start](../airgap/docs/START%20HERE.txt) and [IT deployment guide](../airgap/docs/Deployment.txt)
- [Tests, evidence and Windows acceptance checklist](../airgap/TESTING.md)
- [Build environment and architecture](../airgap/README.md)
- [Connection trace and validation evidence](../airgap/evidence/1.0.0/README.md)
- [Pillow 13.0.0 advisory and scope review](../airgap/evidence/1.0.0/README.md#dependency-review)
- [Windows network checks and site acceptance](../airgap/UPDATE.md#6-verify-on-an-isolated-windows-test-desktop) and [offline test instructions](../airgap/SITE-CHECKS.txt)
- [Original Freefall README](../README.md) and [MIT license](../LICENSE)

This is an independent fork. The upstream files are preserved for future merges. Use the release ZIP above for an on-prem installation.
