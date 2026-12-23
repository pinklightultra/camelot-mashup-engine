# Post-Isolation Audio Paths: Restoration vs Saturation

Once stems are isolated, the engine keeps two independent post audio paths apart. They never run together automatically.

| Path | Stage | Purpose | Command | Output marker | Manifest |
|---|---|---|---|---|---|
| Restoration | After stem isolation, before analysis and mixing | Cleanup: denoise, de-reverb, de-echo | `restore` | `<root>_RESTORED/` with canonical stem names | `restoration.json` per song and `restoration_manifest.json` at the root |
| Saturation | After mix render | Creative tape/saturation character | `score --render-dir --variant <name>` | `<base>_SATURATION_<variant>.wav` | `render_manifest.json` with `"post_path": "saturation"` |
| Clean | After mix render | No post processing | `score --render-dir --variant clean` | `<base>_CLEAN.wav` | `render_manifest.json` with `"post_path": "clean"` |

Full flow:

```
full song
  -> separate (audio-separator or Demucs)
  -> isolated stems (vocals + drums/bass/other or no_vocals)
       -> restore [optional restoration path]
            -> <root>_RESTORED (cleaned stems, no saturation)
       -> analyze / score on original or restored root
            -> mix
                 -> clean render (_CLEAN.wav) [no saturation]
                 -> saturation render (_SATURATION_<variant>.wav)
                 -> Drift DJ Zero package
```

## Stem isolation with audio-separator

`separate` uses `nomadkaraoke/python-audio-separator` by default. Install the optional package with the extra for your hardware:

```bash
pip install "audio-separator[cpu]"     # CPU
pip install "audio-separator[gpu]"     # NVIDIA CUDA
```

Then isolate one file or a folder:

```bash
python cli.py separate song.mp3 --output-dir my-stems
python cli.py separate album_folder --output-dir my-stems --backend audio-separator
```

Default model is `htdemucs.yaml` (four stems). To use another audio-separator model or ensemble preset:

```bash
python cli.py separate song.mp3 --output-dir my-stems --model model_bs_roformer_ep_317_sdr_12.9755.ckpt
python cli.py separate song.mp3 --output-dir my-stems --preset vocal_balanced
python cli.py separate song.mp3 --output-dir my-stems --model-dir D:\models\audio-separator
```

Result: one folder per input under the output root, for example `my-stems/song/`, with canonical stem names. Two-stem models map `Vocals` to `vocals.wav` and `Instrumental` to `no_vocals.wav`. Four-stem models map to `vocals.wav`, `drums.wav`, `bass.wav` and `other.wav`. A `separation.json` file records backend, model, preset and source.

Demucs remains available as a backend:

```bash
python cli.py separate song.mp3 --output-dir my-stems --backend demucs --demucs-python C:\path\to\venv\python.exe
```

Install hints: `pip install demucs` for Demucs and `pip install "audio-separator[cpu]"` or `"audio-separator[gpu]"` for audio-separator. `python cli.py doctor` lists both as optional tools.

audio-separator requires ffmpeg for its Separator setup. `separate` and `restore` add a discovered ffmpeg folder to PATH for the process automatically (from `FFMPEG_PATH`, PATH, or the Jellyfin fallback used by `doctor`), so a separate ffmpeg PATH entry is optional for these commands.

## Restoration path

Restoration cleans isolated stems with audio-separator restoration models (MelBand RoFormer and VR Arch denoise, de-reverb and de-echo models). It runs on the stem files, before analysis or mixing.

```bash
# Default: dereverb preset on vocals, output to my-stems_RESTORED
python cli.py restore my-stems

# Denoise vocals explicitly
python cli.py restore my-stems --preset denoise --stems vocals

# Restore vocals and other in the same pass
python cli.py restore my-stems --preset dereverb_light --stems vocals,other

# Custom audio-separator model and target clean stem
python cli.py restore my-stems --model UVR-De-Reverb-aufr33-jarredou.pth --stem dry --stems vocals
```

Presets (`RESTORATION_PRESETS` in `restoration.py`):

| Preset | Model | Target clean stem | Use |
|---|---|---|---|
| `denoise` | `denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt` | `dry` | Remove noise and light bleed |
| `denoise_aggressive` | `denoise_mel_band_roformer_aufr33_aggr_sdr_27.9768.ckpt` | `dry` | Stronger denoise |
| `dereverb` (default) | `dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt` | `noreverb` | Remove reverb from vocals |
| `dereverb_light` | `dereverb_mel_band_roformer_less_aggressive_anvuew_sdr_18.8050.ckpt` | `noreverb` | Lighter de-reverb |
| `dereverb_echo` | `dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt` | `dry` | De-reverb and de-echo V2 |
| `dereverb_vr` | `UVR-De-Reverb-aufr33-jarredou.pth` | `dry` | VR Arch de-reverb |

Rules for the restoration path:

- Output root defaults to `<root>_RESTORED`. Override with `--output-dir`.
- Restored folder keeps canonical stem names (`vocals.wav`, `drums.wav`, `bass.wav`, `other.wav`, `no_vocals.wav`) so `analyze` and `score` can point at the restored root directly.
- Stems not selected with `--stems` are copied unchanged.
- `restoration.json` per song and `restoration_manifest.json` at the root record `post_path: "restoration"`, preset, model, target stem, restored stems, copied stems and output paths.
- Existing songs are skipped unless `--overwrite` is passed.
- No tape or saturation DSP runs in this path. The manifests state that explicitly.

Then analyze or score the restored root:

```bash
python cli.py analyze my-stems_RESTORED --no-db --write-sidecars
python cli.py score my-stems_RESTORED --no-db --render-dir out/renders --variant clean
```

## Saturation path

Saturation is creative finishing on an already rendered mix. It is not restoration and does not clean stems. Tape distortion and saturation are off by default (`score --variant clean`); pass a tape variant to opt in.

```bash
# Default: clean render, no saturation
python cli.py score my-stems --no-db --render-dir out/renders

# Explicit clean render
python cli.py score my-stems --no-db --render-dir out/renders --variant clean

# Opt in to one saturation variant
python cli.py score my-stems --no-db --render-dir out/renders --variant warm_cassette

# Opt in to all five saturation variants
python cli.py score my-stems --no-db --render-dir out/renders --variant all --top 3
```

Variants: `warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`. `clean` (the default) writes `_CLEAN.wav` with no tape distortion.

Rules for the saturation path:

- Saturation output files end `_SATURATION_<variant>.wav`.
- Clean output files end `_CLEAN.wav`.
- `render_manifest.json` in the render folder lists every file with `"post_path": "saturation"` or `"clean"`, the variant, rank, vocal and instrumental song names.
- The Drift DJ Zero package is written from the clean mix (`*_CLEAN.wav`) with its own ID3 tags and beat grid. It is a separate export, not a restoration or saturation step.
- The desktop app labels the control "Saturation variant:" and uses the same filename markers, including for Zero export filenames.

## Live verification

All presets and documented models were downloaded and run with audio-separator 0.49.1 on Windows CPU using an 8 s synthetic mix. Every command exited 0 and wrote readable 44.1 kHz stereo WAVs.

| Path | Model or preset | Output |
|---|---|---|
| `separate` default | `htdemucs.yaml` | `vocals.wav`, `drums.wav`, `bass.wav`, `other.wav` |
| `separate --model` | `UVR_MDXNET_KARA_2.onnx` | `vocals.wav`, `no_vocals.wav` |
| `separate --model` | `model_bs_roformer_ep_317_sdr_12.9755.ckpt` | `vocals.wav`, `no_vocals.wav` |
| `separate --preset` | `vocal_balanced` (`bs_roformer_vocals_resurrection_unwa.ckpt` + `melband_roformer_big_beta6x.ckpt`) | `vocals.wav`, `no_vocals.wav` |
| `restore --preset denoise` | `denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt` | `vocals.wav` restored, `no_vocals.wav` copied, `restoration.json` |
| `restore --preset denoise_aggressive` | `denoise_mel_band_roformer_aufr33_aggr_sdr_27.9768.ckpt` | restored vocals + manifests |
| `restore --preset dereverb` | `dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt` | restored vocals + manifests |
| `restore --preset dereverb_light` | `dereverb_mel_band_roformer_less_aggressive_anvuew_sdr_18.8050.ckpt` | restored vocals + manifests |
| `restore --preset dereverb_echo` | `dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt` | restored vocals + manifests |
| `restore --preset dereverb_vr` | `UVR-De-Reverb-aufr33-jarredou.pth` | restored vocals + manifests |

All restored roots had `post_path: restoration`, the copied `no_vocals.wav`, and no `*SATURATION*` files. The analyzed `htdemucs.yaml` stems produced `bpm=120.186 (DRUM_STEM)` and `key=8B (SINE_TRIAD+HARMONIC)` on the synthetic fixture. The full model set referenced here is about 6.9 GB; models are cached in `separator_model_dir` or audio-separator's default cache.

### Acapella excerpt check

Three 8 s excerpts from Juesswork acapella files (Eminem - Without Me, Gnarls Barkley - Crazy, Rihanna - Diamonds) were run through all six restoration presets with audio-separator 0.49.1 on CPU. Each excerpt started at the first sustained vocal segment. No subjective listening test was done.

Metric: `relative quiet suppression dB` = (restored quiet RMS - original quiet RMS) - (restored active RMS - original active RMS) over 30 ms frames, where quiet is the lowest 20% of frames and active the top 40%. Negative values mean quiet frames, including noise and reverb tails, were attenuated more than the vocal; positive values mean the quiet level rose relative to the vocal. `Envelope corr` is the correlation of log frame-RMS envelopes between original and restored audio.

| Preset | Eminem suppression / corr | Gnarls Barkley suppression / corr | Rihanna suppression / corr |
|---|---|---|---|
| `denoise` | -0.7 dB / 0.999 | +3.9 dB / 0.875 | -0.0 dB / 1.000 |
| `denoise_aggressive` | -0.7 dB / 0.999 | +3.9 dB / 0.873 | -0.0 dB / 1.000 |
| `dereverb` | -5.3 dB / 0.985 | +0.0 dB / 0.724 | -4.0 dB / 0.385 |
| `dereverb_light` | -5.4 dB / 0.986 | -0.8 dB / 0.777 | -3.3 dB / 0.374 |
| `dereverb_echo` | -8.3 dB / 0.846 | -1.8 dB / 0.818 | +0.1 dB / 0.289 |
| `dereverb_vr` | -4.5 dB / 0.994 | -0.5 dB / 1.000 | -1.5 dB / 0.990 |

Readings:

- De-reverb models clearly attenuated quiet frames relative to the vocal on the Eminem and Rihanna excerpts, by 1.5 to 8.3 dB. `dereverb_vr` was fast (about 5 s per 8 s on CPU) and preserved the RMS envelope best (corr 0.990 to 1.000) with a smaller effect.
- `dereverb_echo` was the most aggressive on Eminem (-8.3 dB) and also changed the envelope most (corr 0.846 on Eminem, 0.289 on Rihanna), so it needs a listening check before production use.
- The denoise presets had almost no relative effect on Eminem and Rihanna, and on Gnarls Barkley they raised quiet-frame level by about 4 dB with envelope correlation 0.87. Do not use denoise on acapellas without checking the output.
- Rihanna's de-reverb runs had low envelope correlation (0.37 to 0.39) on this sustained-vocal excerpt, so they alter the vocal dynamics noticeably even when quiet-frame suppression looks good.

This is a small objective check, not a quality verdict; listen to restored stems before committing to a preset.

## Why the split exists

- Restoration bases decisions on a model of speech or music and removes noise or room sound. It belongs on isolated stems before tempo, key and chord analysis.
- Saturation is a tone/character effect on a finished mix. It should never be mistaken for cleanup or applied before key and chord analysis.
- Separate roots, filenames and manifests make it obvious which audio has been restored, which has been saturated, and which is clean. Any output can be identified from its name alone.
