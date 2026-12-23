# Hebrew challenge responses

Use these five synthetic recordings only on a disposable test desktop with a harmless pending action. Select only the requested digit and verify the WAV against [he_approval.json](he_approval.json). This is a separate bank. The original manifest does not index these files.

| Clip | Requested speech | Expected and observed single event |
| --- | --- | --- |
| he_confirm_3.wav | נובה מאשר שלוש | `["confirm", "3"]` |
| he_confirm_5.wav | נובה מאשר חמש | `["confirm", "5"]` |
| he_confirm_6.wav | נובה מאשר שש | `["confirm", "6"]` |
| he_confirm_7.wav | נובה מאשר שבע | `["confirm", "7"]` |
| he_confirm_9.wav | נובה מאשר תשע | `["confirm", "9"]` |

The only configuration tried for this five-clip set was BlueV3 Daniel at speed 1.0 with seed 23871. [The renderer](he_approval.py) supplies fixed IPA for each Hebrew phrase and uses the same CPU synthesis, gain limits and FFmpeg conversion as the [extended trials](EXTENDED.md). Files are mono 16 kHz signed PCM16. The [Daniel credit and license](README.md#credits) apply here too.

All five matched on the first pass. There were zero omissions, wrong digits or additional events. A second render reproduced the WAVs and manifest byte for byte. Both packaged streaming models were active in hands-free replay with synchronous lookahead and fast scroll disabled. No challenge dialog, actual approval, VM, human speech or microphone was involved.

## Reproduction

Use the [baseline setup](README.md#reproduction) from the offline voice-lab directory with the same environment variables and network isolation. The renderer requires a new output directory. Measure creates a new manifest only if every trial emits exactly its intended event. Check is read-only.

```sh
tmp=$(mktemp -d)
isolated speech/bin/python "$bank/he_approval.py" render "$tmp/render"
isolated "$ASR_PYTHON" "$bank/he_approval.py" measure "$tmp/render"
diff -u "$bank/he_approval.json" "$tmp/render/he_approval.json"
isolated "$ASR_PYTHON" "$bank/he_approval.py" check "$bank"
```
