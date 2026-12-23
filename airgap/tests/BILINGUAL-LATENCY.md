# Bilingual timing and spoken corrections

## Windows replay through paint

Use a matching extracted Nova bundle on an isolated local Windows test desktop. Run from the checkout root in PowerShell. Set `$nova` to the extracted bundle directory. Pass absolute WAV paths because the packaged interpreter changes its working directory.

```powershell
$python = Join-Path $nova 'runtime\python.exe'
$samples = (Resolve-Path .\airgap\assets\samples).Path
$replay = (Resolve-Path .\airgap\tests\bilingual_latency.py).Path
& $python -I -B -X utf8 .\airgap\tests\bilingual_guards.py
if ($LASTEXITCODE -ne 0) { throw 'Measurement checks failed' }
& $python -I -B -u -X utf8 $replay --english "$samples\scroll-en.wav" --hebrew "$samples\scroll-he.wav" "$samples\scroll-he-2.wav" --each 40 --buffer-ms 8
$cleanExit = $LASTEXITCODE
foreach ($snr in 30, 20, 10) {
    & $python -I -B -u -X utf8 $replay --english "$samples\scroll-en.wav" --hebrew "$samples\scroll-he.wav" "$samples\scroll-he-2.wav" --each 40 --buffer-ms 8 --snr-db $snr
    Write-Host "Fan SNR $snr dB exited $LASTEXITCODE"
}
Write-Host "Clean replay exited $cleanExit"
```

- Each run schedules 40 trials per language. With these three recordings, each WAV spans all 20 integer callback alignments. English repeats each phase twice. Repetition measures timing variation on the same speech. It adds no new speakers.
- The independent clock starts at the last clean 1 ms bin above −45 dBFS and ends at the sample window's GDI paint acknowledgement. It includes simulated device delay, queueing, both recognizers, warm local E5, target checks and dispatch. Physical microphone delivery, startup, display scan-out and remote desktop transfer are outside the measurement. The energy reference can differ from the phonetic end.
- The optional seeded fan mixes 120 and 240 Hz tones with filtered noise throughout each trial. Its gain targets the requested signal-to-noise ratio over clean active milliseconds above −45 dBFS. A common gain prevents clipping. The reference stays anchored to clean speech. These artificial challenges cannot characterize real rooms.
- The runner checks the accepted command's letters after the wake phrase against the supplied label. It rejects a mismatch or unresolved script. This is evidence from recognition and cannot independently identify the audio language. Only script labels are logged.
- The denominator includes every scheduled trial. Missing events, duplicate results, unresolved language or clocks, and unassigned events prevent a complete score. P95 requires a complete group of at least 20 and uses nearest rank. Exit 0 requires every paint under 100 ms. Exit 3 means a complete run missed that deadline at least once. Exit 1 indicates a functional or measurement failure. Exit 2 indicates invalid arguments.

## Developer pause challenge

Use an offline development environment with NumPy, ONNX Runtime and the matching local stream models under `airgap/.work/cache/stream`. Run from `airgap`. The first two commands require the local macOS Samantha and Carmit voices and generate the full named synthetic banks. Skip those two commands when the banks already exist. For another platform copy the four WAVs listed below, preserving the relative paths under `.work/research/speech`.

```sh
python -B research/runners/synthesize.py --set everyday --style push --rate 165
python -B research/runners/synthesize.py --set workplace --style push --rate 155
PYTHONPATH=.:../src python -B research/runners/pause_corrections.py --check
PYTHONPATH=.:../src python -B research/runners/pause_corrections.py --gaps 30 40 50 59 60 70 80 100
```

- `everyday-push-165/131.wav` says “Stop listening” and `132.wav` says “Cancel this”.
- `workplace-push-155/070.wav` says “עצור” and `069.wav` says “בטל”.
- `--check` verifies fixture shape and distinctness and prints decoded PCM hashes. Synthesizer versions can change the audio. Compare hashes before comparing runs.
- At every alignment the clean control must produce exactly one scroll down after the clean energy reference. Each paired negative trims the scroll at that reference, inserts the specified silence and resumes at the first active millisecond of a same-language correction without another wake word. Each gap has 120 pairs across three recordings, two corrections and 20 alignments.
- The runner feeds every continuation to completion. It accepts abstention or an interrupt. Any scroll, including one followed by cancellation, or other command counts as unsafe. It separates decisions before resumption, through the first 20 ms after resumption and later. The default sweep intentionally includes pauses long enough for the command to have fired before the correction was audible. Exit 1 records any unsafe result or missed control.
- Speculative decoding runs synchronously on synthetic frames. Offsets refer to input sample positions. This exercise measures routing behavior without desktop actions, wall-clock speed or human participants.
