# Shorter interrupt clips for live timing

The four `*_live.wav` files keep the original speech and shorten the quiet tail. Their logical names and source hashes are in [live.json](live.json). Keep the original WAVs and [manifest.json](manifest.json) for the baseline suite. The same [synthetic voice credits](README.md#credits) apply.

Run from `airgap`. The generator checks the pinned source manifest and source WAVs, then compares all five derived files byte for byte. Use `--write` to create any missing outputs. It refuses to overwrite divergent files.

```sh
python3 -B tests/vm_audio/generate_live.py
python3 -B tests/vm_audio/test_live.py
PYTHONPATH=.:../src python3 -B tests/vm_audio/generate_live.py --replay
```

The first two commands require only the standard library. The replay uses the offline builder environment and both English and Hebrew models in `.work/cache/stream`.

## Source replay on macOS

Each original and shortened clip produced exactly one matching command at the same audio timestamp. All retained mono PCM16 samples at 16 kHz matched the source prefix byte for byte. Each Hebrew trim removed only zeros. The English trims removed quiet residuals. Every discarded sample was below −54 dBFS, including the largest peak of 51 PCM counts.

| Logical clip | Cut (ms) | Last audible bin end (ms) | Route time (ms) | Event |
| --- | ---: | ---: | ---: | --- |
| he_cancel | 410 | 1220 | 1595 | cancel |
| en_cancel | 75 | 1354 | 1730 | cancel |
| he_stop | 410 | 1227 | 1600 | stop |
| en_stop | 60 | 1088 | 1460 | stop |

The audible bin uses the listener’s −45 dBFS reference on the unpadded file. Route time includes the [accelerated replay](../../research/runners/utterances.py) runner’s 300 ms leading silence. With 600 ms trailing silence, synchronous lookahead and fast scrolling off, the four route times were 72–76 ms after the last audible bin. These timings describe the synthetic audio clock only. The check does not open a device, run Windows or dispatch an action.
