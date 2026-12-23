# Command acceptance history

The release check replays 764 published text cases in five active and two sleeping modes. The 729 distinct prompts include requests repeated in different foreground applications. One prompt counts as correct only when every tested application and activation mode agrees with its label. This audit measures text routing. It excludes audio recognition, application dispatch, latency, inferred suggestions and live page extraction.

## Reviewed baselines

| Version | Pinned active challenge routes | Remaining advisory misses | Manifest SHA-256 |
| --- | ---: | ---: | --- |
| [v1](../research/fixtures/acceptance_baseline-v1.json) | 855 | 145 | `907f2c3a549438182d72124b8f08e81ccdc8244c659ee9d83dcf921ae49d223a` |
| [v2](../tests/acceptance_baseline.json) | 930 | 70 | `5053cf1f8f09de7fc23b8b61d0d25fb8f58a560b159b00465f61e9e7d08523d3` |

The v2 review retained every v1 pass. Fifteen Opus cases gained all five active modes. Each gain required an exact key and an appropriate foreground application. The corpus hashes, expected routes, tiers and wake boundaries stayed fixed. Correct prompts increased from 700 to 715 of 729. The remaining 14 missed prompts account for 70 advisory routes. Required routes passed 2,820 of 2,820 and sleeping routes passed 1,528 of 1,528. All 1,330 active refusals were correct.

| Reviewed Opus IDs | Routing distinction |
| --- | --- |
| 0001, 0007, 0010, 0040 | Workbook navigation and browser tab movement |
| 0002, 0046 | Search inside the current file versus across the project |
| 0004, 0009, 0047 | Selected Office content and explicit formatting |
| 0021, 0022, 0071 | Copy the selection or paste here |
| 0033, 0038, 0072 | Open a reply or a new email in Outlook |

The [candidate log](../research/results/workday/acceptance-v1-candidate.jsonl) and [final replay](../research/results/workday/acceptance-v2-replay.jsonl) both ran the improved parser. The first used v1 as the minimum and the second enforced v2. Each JSONL record preserves a machine-readable event and its data. The [reviewed gains](../research/results/workday/acceptance-v2-gains.jsonl) include the original prompt, foreground application, expected key and actual routes. The historical column comes from [the earlier Opus run](../research/results/workday/opus-initial.jsonl), which covered only four modes. No historical result was imputed for a missing mode.

## Repeat after changing the language rules

From the airgap directory with the local Python environment and source imports available, run the following. On Windows use `set "PYTHONPATH=.;..\src"` in cmd.exe instead of the export.

```sh
export PYTHONPATH=.:../src
python -B tests/acceptance.py
python -B tests/acceptance.py --candidate-baseline
```

The second command prints a proposal only. Review `gained_challenge_routes` and `lost_challenge_routes` in `NOVA_BENCHMARK`. Keep the current version if there are no gains. Never accept losses, bad actions or changed labels. The dedicated page checks also distinguish the current page from a saved website in English, Hebrew and mixed speech.

For a clean gain, archive the original manifest byte for byte and both replay logs. Compare each gained case and mode against the locked corpus. Serialize the reviewed `NOVA_BASELINE_CANDIDATE` object using sorted keys, two-space indentation, UTF-8 and one final LF. Set `BASELINE_SHA` in tests/acceptance.py to its SHA-256. Update only `BASELINE_VERSION` and the complementary `ALLOWED_MISSES` in offline/acceptance.py. Keep individual modes explicit for partial gains. Rerun the first command and verify zero lost or unpinned gains before staging.
