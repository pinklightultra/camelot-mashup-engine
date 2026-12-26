# Post-Isolation Audio Paths: Restoration vs Saturation

Once stems are isolated, the engine keeps two independent post audio paths apart. They never run together automatically.

| Path | Stage | Purpose | Command | Output marker | Manifest |
|---|---|---|---|---|---|
| Restoration | After stem isolation, before analysis and mixing, or on one selected stem in `bounce` | Cleanup: denoise, de-reverb, de-echo | `restore`, or `bounce --heal` | `restore`: `<root>_RESTORED/` with canonical stem names; `bounce`: `<name>_MIXDOWN.<ext>` | `restoration.json` / `restoration_manifest.json`; bounce: `mixdown_manifest.json` with per-stem `post_path: "restoration"` |
| Saturation | After mix render, or on one selected stem in `bounce` | Creative tape/saturation character | `score --render-dir --variant <name>`, or `bounce --saturation` | `score`: `<base>_SATURATION_<variant>.wav`; `bounce`: `<name>_MIXDOWN.<ext>` | `render_manifest.json` with `"post_path": "saturation"`; bounce: `mixdown_manifest.json` |
| Clean | After mix render, or on one selected stem in `bounce` | No post processing | `score --render-dir --variant clean`, or `bounce` without effect maps | `score`: `<base>_CLEAN.wav`; `bounce`: `<name>_MIXDOWN.<ext>` | `render_manifest.json` with `"post_path": "clean"`; bounce: `mixdown_manifest.json` |

Full flow:

```
full song
  -> separate (audio-separator or Demucs)
  -> isolated stems (vocals + drums/bass/other or no_vocals)
       -> restore [optional restoration path]
            -> <root>_RESTORED (cleaned stems, no saturation)
       -> bounce [optional per-stem heal or saturation, never both]
            -> <name>_MIXDOWN.<ext> + mixdown_manifest.json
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
- The desktop app labels the control "Post-mix path" (clean by default, or an opt-in saturation variant), writes the clean or saturation post file with the same filename markers, and exports the Zero package from the clean mix as `_CLEAN.wav` in `zero_export/`. Render top pairs (batch) uses the same markers and `render_manifest.json`.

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

### Vocal-stem check (Demucs)

Three 8 s excerpts from Demucs-separated vocal stems (`vocals.wav` produced by Demucs from the original full tracks: Eminem - Without Me, Gnarls Barkley - Crazy, Rihanna - Diamonds) were run through all six restoration presets with audio-separator 0.49.1 on CPU. This checks restoration on Demucs vocal stems, not on the Juesswork acapella files. Each excerpt started at the first sustained vocal segment of the Demucs stem. No subjective listening test was done.

Metric: `relative quiet suppression dB` = (restored quiet RMS - original quiet RMS) - (restored active RMS - original active RMS) over 30 ms frames, where quiet is the lowest 20% of frames and active the top 40%. Negative values mean quiet frames, including bleed, noise and reverb tails, were attenuated more than the vocal; positive values mean the quiet level rose relative to the vocal. `Envelope corr` is the correlation of log frame-RMS envelopes between original and restored audio.

| Preset | Eminem suppression / corr | Gnarls Barkley suppression / corr | Rihanna suppression / corr |
|---|---|---|---|
| `denoise` | -0.3 dB / 1.000 | -0.1 dB / 1.000 | -0.0 dB / 1.000 |
| `denoise_aggressive` | -0.2 dB / 1.000 | -0.1 dB / 1.000 | -0.1 dB / 1.000 |
| `dereverb` | -9.7 dB / 0.887 | -23.2 dB / 0.884 | -11.4 dB / 0.915 |
| `dereverb_light` | -7.0 dB / 0.933 | -20.2 dB / 0.900 | -10.6 dB / 0.935 |
| `dereverb_echo` | -22.0 dB / 0.747 | -24.7 dB / 0.828 | -12.0 dB / 0.911 |
| `dereverb_vr` | -2.8 dB / 0.992 | -0.9 dB / 0.996 | -0.7 dB / 0.993 |

Readings:

- On Demucs vocal stems, all four de-reverb presets remove a large amount of quiet-frame content relative to the vocal: 7.0 to 24.7 dB on Eminem and Gnarls Barkley, 10.6 to 12.0 dB on Rihanna for the RoFormer de-reverb models. This is consistent with removing instrumental bleed and reverb tails picked up by the Demucs vocal stem.
- `dereverb_light` keeps slightly more envelope similarity than `dereverb` on all three stems (0.900 to 0.935 against 0.884 to 0.915) with 2 to 3 dB less suppression.
- `dereverb_echo` is the most aggressive: -22.0 dB on Eminem, -24.7 dB on Gnarls Barkley, -12.0 dB on Rihanna, with lower envelope correlation (0.747 to 0.911). Check by ear before using it in a mix.
- `dereverb_vr` is mild on Demucs stems (-0.7 to -2.8 dB), very fast (about 5 s per 8 s clip on CPU) and preserves the envelope best (corr 0.992 to 0.996).
- Denoise presets have almost no relative effect on Demucs vocal stems (0.0 to 0.3 dB suppression, envelope correlation 1.000). They are not a useful bleed or reverb cleanup step for these stems.
- Active vocal level barely moved (active frame change -0.3 to +0.1 dB), so the measured change is concentrated in the quiet frames rather than overall loudness.

The metric is available in Python as `restoration.quiet_suppression_metrics(original, restored)` and is covered by `tests/test_demucs_vocal_restoration.py`, which runs all six presets against synthetic Demucs vocal stems with quiet bleed using a deterministic fake separator.

This is a small objective check, not a quality verdict; listen to restored stems before committing to a preset.

### Full-song Demucs chain check

The same chain was run on a complete full-length track (Gnarls Barkley - Crazy, 178.05 s, 44.1 kHz stereo) rather than an excerpt:

1. `python -m demucs -n htdemucs` on the full original mix produced `vocals.wav`, `drums.wav`, `bass.wav` and `other.wav` (about 17 s on a GTX 980 Ti).
2. `python cli.py restore <stems-root> --preset dereverb --stems vocals` ran the MelBand RoFormer de-reverb (`dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt`, target stem `noreverb`) on the fresh Demucs vocal stem.

| Metric | Full Demucs vocal stem | Restored |
|---|---:|---:|
| Frames / duration | 7,852,032 / 178.05 s | 7,852,032 / 178.05 s |
| Quiet frame level | -42.69 dB | -61.51 dB (-18.82 dB) |
| Active frame level | -14.20 dB | -15.25 dB (-1.05 dB) |
| Relative quiet suppression | | -17.77 dB |
| Envelope log correlation | | 0.8623 |
| Peak | 0.978 | 0.8957 |
| CPU runtime | | 961.5 s |

The manifest recorded `post_path: restoration`, preset `dereverb`, restored stem `vocals`, copied stems `drums`, `bass`, `other`, and no saturation files. The vocal stem stayed sample-identical in length with no drift over the full song. A second full-length run on the older Demucs stem gave -16.9 dB relative quiet suppression and envelope correlation 0.873, consistent with this fresh run.

Commands to reproduce with your own files:

```bash
python cli.py separate full_song.wav --output-dir my-stems --backend demucs --demucs-python C:\path\to\venv\python.exe
python cli.py restore my-stems --preset dereverb --stems vocals
python cli.py analyze my-stems_RESTORED --no-db --write-sidecars
```

The audio files from this check are copyrighted and are not committed to the repository; only the measured results are recorded here.

## Stem bounce and mixdown

`bounce` selects stems from one song folder (or separates a full song first) and sums them into `<name>_MIXDOWN.wav`, `.mp3`, `.flac` or `.m4a` (AAC). The two post paths stay separate per stem and remain off unless named:

```bash
# Clean sum of selected stems, no restoration or saturation
python cli.py bounce my-stems/"Artist - Song" --stems vocals,drums --output-dir out/mixdowns

# Restoration cleanup on the vocal stem and saturation on the drum stem, then sum
python cli.py bounce my-stems/"Artist - Song" --stems vocals,drums,other \
  --heal vocals=dereverb --saturation drums=warm_cassette --format mp3 --output-dir out/mixdowns
```

Rules:

- `--heal STEM=PRESET` runs the restoration path on that isolated stem only, using the same presets as `restore`.
- `--saturation STEM=VARIANT` runs the tape saturation path on that isolated stem only, using the same variants as `score --variant`.
- A stem can use healing or saturation, never both. Both default off; `none` and `clean` in the maps keep a stem clean.
- Effects on a stem that is not selected or not present are rejected before any audio is written.
- `mixdown_manifest.json` records `post_paths` for the mixdown and `post_path` for each stem (`clean`, `restoration` or `saturation`), plus any restoration model used. Restored stem temp files are not kept; the bounced mixdown and manifest are the outputs.
- A full song file is separated into `<output-dir>/separated/<name>/` before selection, with `separation.json` recorded alongside the stems. A stems root bounces each song folder into `<output-dir>/<song>/`.
- The mixdown is a linear sum of the post-processed stems, peak-normalised to 0.98.

Workflow equivalents use the `bounce_stems` step and the presets `single-stem-mixdown`, `batch-stem-mixdowns` and `batch-stems-mixdowns`.

## Why the split exists

- Restoration bases decisions on a model of speech or music and removes noise or room sound. It belongs on isolated stems before tempo, key and chord analysis.
- Saturation is a tone/character effect on a finished mix. It should never be mistaken for cleanup or applied before key and chord analysis.
- Separate roots, filenames and manifests make it obvious which audio has been restored, which has been saturated, and which is clean. Any output can be identified from its name alone.
