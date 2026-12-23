# Nova assets

A normal build uses the checked-in art, command vectors, synthetic recordings and small verification samples. The voice generators, their weights and this development guide stay outside the Windows application. The [notices](../docs/Third-party.txt) ship in the ZIP.

## Design and fonts

The original starfield and icon were made with OpenAI image generation. The Windows launcher uses the six PNG resolutions in the resource file. In the app, [glass.py](../offline/glass.py) draws the starfield and glass surfaces. Its timer repaints a limited band, responds to the pointer, respects the Windows animation setting and suspends for reduced layouts, remote sessions, heavy work, hidden windows and minimization. Use the solid appearance setting if translucency reduces contrast.

Nova uses installed Anthropic Sans, Serif and Mono when present. It ships open alternatives Instrument Sans, Newsreader and JetBrains Mono plus Heebo for Hebrew. The font files come from the build cache. The desktop does not fetch web fonts. [Screenshots](screenshots) use synthetic examples and local renders. Their timings illustrate the interface only.

<details>
<summary>Artwork generation prompts</summary>

Create an original widescreen 3:2 landscape galaxy wallpaper for the dark outer background of a beautiful desktop app. It is artwork only. An exceptionally elegant cinematic, deep indigo starfield, velvety midnight blue and ink black. The brightest point, a tiny white hot supernova with razor-fine diffraction rays and a very delicate elongated streak of light, sits high in the upper-right, at about x=74%, y=12% of the canvas. A graceful long diagonal river of luminous, photoreal deep space dust and wispy rose violet, electric iris and ice blue interstellar gas arcs from near top middle to the upper right, along the right edge, then fades into the dark. A secondary faint blue-violet aurora glow at lower left. Rich natural fine film-grain details, individually resolved stars with a variety of brightness, and depth. Keep the left half and center spacious, smooth and quite dark for the interface that will later cover the center of the photograph. Emphasize exquisite optical realism, restraint, translucent layers of dust. No text, lettering, logos, interface, framing, planets, people or hardware. Full bleed.

Design one premium app icon for Nova. Square 1:1 canvas, authentic alpha transparent background outside the icon. A large centered macOS-style rounded squircle tile, filling 96 percent of the canvas. The tile is midnight navy glass with rich indigo and amethyst colour and the finest translucent rim and polished specular edges. The central symbol is one single bold, four-pointed supernova star with gracefully concave tapered sides, a bright white core, faceted iridescent icy cyan and lilac gradients and a longer vertical axis. A very slender luminous elliptical orbital ring angled upwards to the right threads precisely around it like a satellite path. A clean instantly readable high-contrast logo, a glass sculpture, vivid at 24 pixels wide, balanced radii, no clutter. Standalone centered straight-on icon. No letters, text, typography, branding, other graphics, decorative scene or shadow outside tile.

</details>

## Spoken replies and samples

Each of 67 fixed prompts has one English and one Hebrew WAV. Nova can play them without TTS inference, microphone transmission or access to the voice generator. [spoken_text.py](../offline/spoken_text.py) defines the vocabulary. The application does not read confidential documents or generated model responses out loud. A local custom voice is a replacement set of these same WAVs. [Deployment](../docs/Deployment.txt) describes the folder. Keep custom recordings out of source control and out of the installation folder. Raw input, personal voices and meeting recordings are never fixtures.

The six verification recordings in [samples](samples) use the same synthetic voices. The explicit texts appear in [voice_samples.py](../research/runners/voice_samples.py). Two versions of the Hebrew scroll command exercise different pronunciations. The other samples include Hebrew with English terms, English and Hebrew meeting sentences and an English scroll. Repeated replays of the same speaker cannot establish recognition accuracy across speakers.

### Recreate a candidate voice set on a staging machine

1. Start in a clean directory outside the repository. Pin [BlueTTS](https://github.com/maxmelichov/BlueTTS/tree/261a785c1080dacf0c264208b6c2bbfa5009278d) and its [BlueV3 release bundle](https://huggingface.co/notmax123/BlueV3-onnx/tree/e9fbcd90b01e0f265c176ce00533bb14fc329944). Under `bundle/` place the manifest, license, Daniel style, full-precision ONNX files and Renikud frontend. Put the two top-level Kokoro files from [model-files-v1.1](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.1) beside that directory. Verify against [the input list](../research/reply-inputs.json). Review licenses before changing the voice or use.
2. The development environment used Python 3.12 or newer, blue-onnx 3.1.0 from the pinned source, renikud-plus 0.6.0, heb-tts-normalizer 0.2.0, kokoro-onnx 0.6.1, phonemizer-fork 3.3.2, espeakng-loader 0.2.4, onnxruntime 1.29.0 CPU, numpy 2.5.5, soundfile 0.14.0 and FFmpeg 9.0.2. Keep this environment separate from the version-locked Windows build. Set `APP` to the absolute path of the checkout’s `airgap` folder. Disable external traffic before rendering.
3. Use a new output folder. These commands use the Daniel style at speed 1.05, seed 23871, and the British bm_george voice at 1.04.

```sh
export PYTHONPATH="$APP:$APP/../src" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
mkdir candidate
python -B "$APP/research/runners/replies.py" en candidate/replies > candidate/en.log
python -B "$APP/research/runners/replies.py" he candidate/replies > candidate/he.log
python -B "$APP/research/runners/voice_samples.py" candidate/samples
```

4. Compare the per-key durations and hashes with [the original render](../research/results/replies). Numerical differences between installations may change samples. Check every changed clip by listening. Pay particular attention to the confirmation numbers 3, 5, 6, 7 and 9, the recording consent question and the Hebrew right-click prompt. Never certify pronunciation from a checksum.
5. Only after review, copy approved files into this folder. From `airgap` run `python -B stage.py --reply-digest`. Update `replies.sha256` with the verified digest and separately review any sample pins in `stage.py`. Repeat the offline build, reply, meeting, echo, microphone and latency checks. Keep the generator and attribution history.

### Credits

English uses [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M). Hebrew uses BlueV3 by Maxim Melichov and contributors, RenikudPlus pronunciation and a decoder derived from Supertonic-3 by Supertone Inc. The Daniel style uses LibriTTS-R speaker 6209 under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Credit to Y. Koizumi et al., [LibriTTS-R](https://www.openslr.org/141/), Interspeech 2023, derived from LibriTTS by H. Zen et al., 2019, and LibriVox public-domain audiobook recordings. New sentences were generated, trimmed, gain-adjusted and resampled. No endorsement is implied. See the [model notices](https://huggingface.co/notmax123/BlueV3-onnx/blob/main/LICENSES.md).

## Commands and screen text

`commands.bin` holds derived E5 phrase vectors. Run `python -B -m maintenance.command_index --parity` with the verified local cache and tokenizer installed. Use `--write` only to rebuild after a deliberate catalog change. Then rerun the classifier and routing fixtures. Keep the Hebrew and English OCR alphabets paired to their respective pinned recognizers. `alphabet.txt` belongs to the tiny English recognizer. `build_models.py` stages the Hebrew alphabet separately.
