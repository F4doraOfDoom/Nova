# Optional Windows Sandbox startup check

Use a Windows 10 or 11 x64 host with [Windows Sandbox configuration support](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file) already enabled, 8 GiB available for the guest and enough local temporary storage for the ZIP and extraction. Use 64-bit Windows PowerShell 5.1 with an existing policy that permits the reviewed launcher.

From this directory run one command with the downloaded Windows x64 release ZIP and its independently trusted SHA-256 digest. Replace both placeholders.

```powershell
.\Start-NovaSandbox.ps1 -Zip 'C:\Downloads\Nova-VERSION-Windows-x64.zip' -Sha256 'REPLACE_WITH_64_HEX_DIGITS'
```

Add `-SelfTest` to run `Nova.exe --self-test` first. It must exit zero within ten minutes. Exit 3 reports a speed miss in this virtual environment and stops the check. Use `-PrepareOnly` to inspect the generated configuration without opening Sandbox. The script prints the path to Nova.wsb in a fresh temporary directory. After closing Sandbox, remove that directory and its staged ZIP.

The host checks the digest before and after staging. Only the staged ZIP directory is mapped read-only. The Sandbox configuration disables networking, microphone input, camera, printer, clipboard and virtual GPU. No host or guest service, execution policy or Windows feature is changed. Speaker output is not controlled by the microphone setting. No result directory is shared.

Read the console **inside Sandbox**. The guest copies the ZIP to its private disk, verifies that copy, extracts it and starts Nova.exe. Within two minutes the launcher must remain running while the packaged pythonw.exe shows Nova's exact main title and responds across four consecutive polls. Look for `PASS Nova GUI startup`. A missing result, launch failure or closed console is incomplete. Starting Sandbox alone gives no pass.

This checks startup only. It provides no microphone, speaker loopback, speech recognition, latency, desktop interaction or network trace evidence. Use the separate [QEMU audio test](../audio/README.md) for synthetic input. Run `python3 guards.py` on a development machine for static template checks without Windows. Those checks cannot verify the behavior of Windows Sandbox.
