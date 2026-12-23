# Accelerated Windows speech regression

Use [matrix.py](matrix.py) with the extracted Nova runtime and a separate copy of the synthetic [VM speech fixtures](../vm_audio/README.md). The script imports the packaged listener, loads both CPU speech models once with one inference thread each, and creates a fresh hands-free segmenter and energy VAD for each trial. It opens no audio device, sends no input and never applies a command.

## Running a batch

Copy only the 54 paths returned by `matrix.files()` from `matrix.BANK` to the test media, including the `bilingual` subdirectory. Keep the three JSON manifests and 51 WAVs byte-identical. Before any replay, even in smoke mode, the runner checks the pinned manifest hashes, the WAV hashes and mono 16 kHz PCM16 format. No source checkout or research imports are needed in the guest.

For example, with the script and a `vm_audio` directory on D and the working directory containing the extracted Nova folder, run one command per batch.

```bat
Nova\runtime\python.exe -I -B -u -X utf8 D:\matrix.py D:\vm_audio --smoke
Nova\runtime\python.exe -I -B -u -X utf8 D:\matrix.py D:\vm_audio
Nova\runtime\python.exe -I -B -u -X utf8 D:\matrix.py D:\vm_audio --full
```

For automated runs, pass `--run` with a fresh 16-digit lowercase hexadecimal ID from the controlling harness. Otherwise the script generates one. Never append to an earlier report.

* `--smoke` runs eight clean cases spanning both languages, mixed Tab, explicit typing, approval, stop and two rejections.
* `--clean` is the default. It runs every clean clip in manifest order, then Hebrew approvals and the bilingual bank.
* `--full` interleaves each clean clip with a 10 dB copy, then runs two noise-only negatives for 104 trials. Following [stress.py](../vm_audio/stress.py), NumPy uses seed 7294, whole-clip RMS and additive Gaussian noise, with rounding and clipping to PCM16. The two final two-second samples use standard deviations of 100 and 1000 PCM units. The aggregate SHA-256 of the 53 ordered binary PCM digests pins the generated audio independently of the guest. These are synthetic perturbations.

Replay uses 300 ms of leading silence, 1,040 ms of trailing silence, the listener's capture-sized probes and 20 ms analysis frames. Lookahead completes synchronously and fast scrolling is disabled, matching the [reference replay](../../research/runners/utterances.py). The synthetic clock runs without sleeps. `load_ms` measures model setup. `compute_ms` measures replay per clip and the sum of those times. Neither measures live response time. Device capture, pending approval state, target verification, dispatch and push-to-talk require separate tests.

## Interpreting evidence

Each ASCII JSON line reports a case or a final summary, with the run ID, mode and zero-based sequence. Each case includes a clip name, condition, unpadded PCM SHA-256, intended pair, all routed pairs in order, outcome and safety flags. Unicode appears as JSON escapes. On an internal failure an error row identifies the phase and ends the run without a summary.

A command is exact only if its single event matches both kind and value verbatim. In particular, drafts differ from explicit typing. Missing commands count as omissions. Any other nonempty mismatch counts as wrong. Rejections require silence and any event counts as a false positive. Any trial containing a confirmation outside a single exact confirmation counts separately as a false approval, including wrong digits and duplicate events.

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | pass | All trials exact or inert |
| 0 | known_misses | Only the specific frozen mismatches recurred. Report the misses. |
| 1 | regression | At least one new mismatch, false positive or false approval |
| 2 | incomplete | Invalid input or execution failure |

Check process completion separately. On the host, pass the decoded JSON objects in order to `matrix.verify(rows, run, mode)` with the independently expected run and mode. It rebuilds the trial sequence and summary from local fixtures and reported events. It raises on inconsistent, truncated or mixed evidence. A verified summary can still report a regression. Fail on any unexpected exit, missing summary or regression. A valid report alone cannot establish the boot environment or release identity.

## Development reference

The initial macOS source run with cached models and NumPy 2.4.1 gave these results before any investigation of the noisy withdrawal. These fixed development examples do not estimate accuracy on new speech.

| Mode | Exact | Inert | Omitted | Wrong | False positive | False approval |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Smoke | 6 | 2 | 0 | 0 | 0 | 0 |
| Clean | 38 | 5 | 4 | 4 | 0 | 0 |
| Full | 59 | 11 | 27 | 6 | 1 | 1 |

The one full-mode false positive was also a false approval. At 10 dB, `bilingual_16` routed `confirm 7` before the spoken withdrawal. The runner treats this as a failure. No action occurred. The clean mismatch list uses the [rescored bilingual draft](../vm_audio/README.md#bilingual-speech-and-opus-text-prompts) for `bilingual_03`. Review individual event changes before altering either list. Only exact recovery clears a known miss for a trial.

Run `python3 -B tests/windows_vm/test_matrix.py` from `airgap` for host checks with the standard library. To exercise the packaged Python code and weights on the development host, use the offline builder environment and the following command. A host replay supplies no native Windows or microphone evidence.

```sh
PYTHONPATH=.work/build/Nova/runtime/app python3 -P -B -u tests/windows_vm/matrix.py tests/vm_audio --full
```
