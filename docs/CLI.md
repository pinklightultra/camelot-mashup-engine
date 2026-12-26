# CLI Reference

`cli.py` is the command line entry point. After `python -m pip install -e .`, use `camelot-mashup` instead. `python cli.py <command> --help` prints the same options.

Commands: `analyze`, `score`, `zero-export`, `generate-markers`, `separate`, `restore`, `bounce`, `workflow`, `wizard`, `config`, `doctor`, `gui`, `version`.

Defaults shown in the tables below come from `config` when a user config file exists. See [CONFIGURATION.md](CONFIGURATION.md). CLI flags always override config values.

## analyze

Detect BPM, key, downbeat grid and vocal segments for every song folder under a root. Prints one line per song and updates in memory; add `--write-sidecars` to save `<folder>/<folder>.analysis.json`. A song line ends with `DRIFT` when the downbeat grid departs from the fitted constant tempo (`grid_drift_warning`). Sidecars include `key_major`, `key_minor`, `triad_key`, `major_triads`, `minor_triads`, `key_candidates`, `grid_drift_warning`, `grid_residual_median_ms` and `grid_residual_max_ms`.

```bash
python cli.py analyze <stems-root> --no-db --write-sidecars
```

| Argument | Default | Meaning |
|---|---|---|
| `root` | required | Folder containing one subfolder per song |
| `--no-db` | off | Skip MusicBrainz / AcousticBrainz lookup |
| `--write-sidecars` | off | Write `<folder>.analysis.json` per song |

## score

Score every compatible vocal × instrumental pair, then optionally render the top results and export a Zero package.

```bash
python cli.py score <stems-root> \
  --max-stretch-pct 25 --no-db --no-warp \
  --render-dir out --variant clean --top 10 \
  --zero-export-dir out/zero_export
```

| Argument | Default | Meaning |
|---|---|---|
| `root` | required | Stems root |
| `--out PATH` | none | Write scores CSV |
| `--max-stretch-pct N` | `6.0` | Reject pairs whose `inst_bpm / vocal_bpm` departs from 1 by more than N % |
| `--no-db` | off | Skip MusicBrainz / AcousticBrainz lookup |
| `--write-sidecars` | off | Write analysis sidecars |
| `--stem-mode MODE` | `vocal_on_inst` | `vocal_on_inst`, `vocal_plus_drums`, `drum_swap`, or `auto` |
| `--duck-db N` | `2.8` | Presence-band duck depth on `other` stem (dB) |
| `--no-duck` | off | Disable spectral ducking |
| `--no-warp` | off | Disable bar-by-bar time stretching |
| `--render-dir DIR` | none | Render the top N results into DIR with a `render_manifest.json` |
| `--variant NAME` | `clean` | Post-mix path. `clean` (default) writes `_CLEAN.wav` and leaves tape distortion off. Saturation is opt-in: `warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`, or `all`, writing `_SATURATION_<variant>.wav` |
| `--top N` | `10` | How many ranked pairs to render/export |
| `--zero-export-dir DIR` | none | Also write a Zero package (`zero.db`, `rekordbox.xml`, `manifest.json`, 44.1 kHz WAVs) for the top N |
| `--zero-device-music-dir PATH` | `/media/usb0/ZeroMashups` | Device-side folder stored in `Audio_Data_Entity.filepath` |
| `--zero-playlist NAME` | `Zero Mashups` | Playlist name in the Zero package |

Output CSV columns: `rank, code, vocal, instrumental, total, harmonic, rhythm, spectral, chroma_corr, key_clarity, diss_rise, phase_consistency, stretch, shift_semitones, key_class, mask_overlap, voc_minus_inst_dB, mix_DR_dB, chord_prog_sim, placement_mode, backing_mode`.

Zero export runs on the clean `_mix` array, not on the tape-processed variant.

## separate

Isolate stems from one audio file or a folder of audio files. Uses `audio-separator` (`nomadkaraoke/python-audio-separator`) by default, or Demucs with `--backend demucs`.

```bash
python cli.py separate song.mp3 --output-dir my-stems
python cli.py separate album_folder --output-dir my-stems --preset vocal_balanced
python cli.py separate song.mp3 --output-dir my-stems --backend demucs
```

| Argument | Default | Meaning |
|---|---|---|
| `input` | required | Audio file or folder of audio files |
| `--output-dir DIR` | config `separation_output_dir` (`separated_stems`) | Root for per-song stem folders |
| `--backend NAME` | config `separation_backend` (`audio-separator`) | `audio-separator` or `demucs` |
| `--model NAME` | config `separation_model` (`htdemucs.yaml`) | audio-separator model filename or Demucs model name |
| `--preset NAME` | config `separation_preset` (empty) | audio-separator ensemble preset; overrides `--model` |
| `--model-dir DIR` | config `separator_model_dir` (empty) | audio-separator model cache folder |
| `--format NAME` | `wav` | audio-separator output format: `wav` or `flac` |
| `--demucs-python PATH` | current interpreter | Python executable with Demucs installed |

Result: `<output-dir>/<song>/` with canonical stems (`vocals.wav` plus `drums.wav`/`bass.wav`/`other.wav`, or `vocals.wav` + `no_vocals.wav` for two-stem models) and `separation.json`.

`audio-separator` is optional. Install with `pip install "audio-separator[cpu]"` or `pip install "audio-separator[gpu]"`. If it is missing, `separate` exits 1 with the install hint.

## restore

Restoration post-isolation path. Runs audio-separator restoration models on isolated stems and writes a sibling restored root. This is separate from saturation (`score --variant`). See [POST_PATHS.md](POST_PATHS.md).

```bash
python cli.py restore my-stems --preset dereverb --stems vocals
python cli.py restore my-stems --preset denoise --stems vocals,other
python cli.py restore my-stems --model UVR-De-Reverb-aufr33-jarredou.pth --stem dry --stems vocals
```

| Argument | Default | Meaning |
|---|---|---|
| `root` | required | Stems root to restore |
| `--preset NAME` | config `restoration_preset` (`dereverb`) | `denoise`, `denoise_aggressive`, `dereverb`, `dereverb_light`, `dereverb_echo`, `dereverb_vr` |
| `--model NAME` | none | Custom audio-separator model filename; requires `--stem` |
| `--stem NAME` | none | Target clean stem name for `--model`, for example `dry` or `noreverb` |
| `--stems LIST` | config `restoration_stems` (`vocals`) | Comma list of `vocals`, `no_vocals`, `drums`, `bass`, `other`, or `all` |
| `--output-dir DIR` | `<root>_RESTORED` | Restored root |
| `--model-dir DIR` | config `separator_model_dir` | audio-separator model cache folder |
| `--overwrite` | off | Reprocess songs that already have `restoration.json` |

Result: `<root>_RESTORED/<song>/` with restored canonical stems, unchanged copied stems, `restoration.json` per song and `restoration_manifest.json` at the root. No tape or saturation DSP is applied. Point `analyze` or `score` at the restored root.

## bounce

Bounce selected stems into one mixdown. Give a song folder to read its stems as-is, a stems root to bounce every song folder into `<output-dir>/<song>/`, or a full song file to separate it first with the Camelot stem separator. Per-stem healing (restoration preset) and saturation (tape variant) are opt-in, separate post paths; a stem uses at most one of them.

```bash
python cli.py bounce my-stems/"Artist - Song" --stems vocals,drums --output-dir out/mixdowns
python cli.py bounce my-stems --stems all --format mp3 --output-dir out/mixdowns
python cli.py bounce full-song.wav --stems vocals,other --format aac --output-dir out/mixdowns
python cli.py bounce my-stems/"Artist - Song" --stems vocals,drums \
  --heal vocals=dereverb --saturation drums=warm_cassette --output-dir out/mixdowns
```

| Argument | Default | Meaning |
|---|---|---|
| `input` | required | Song folder with stems, stems root with song folders, or full song audio file to separate first |
| `--output-dir DIR` | `mixdowns` | Output folder for mixdowns and `mixdown_manifest.json` |
| `--stems LIST` | `all` | Comma list of `vocals`, `no_vocals`, `drums`, `bass`, `other`, or `all` (every stem present) |
| `--heal MAP` | empty (off) | Per-stem restoration cleanup as `STEM=PRESET` pairs, for example `vocals=dereverb,drums=denoise`; `none` disables a stem |
| `--saturation MAP` | empty (off) | Per-stem tape saturation as `STEM=VARIANT` pairs, for example `drums=warm_cassette`; `clean` or `none` disables a stem |
| `--format NAME` | `wav` | `wav`, `mp3`, `flac` or `aac`; AAC writes an `.m4a` file |
| `--name NAME` | source name | Output base name for one song or audio file |
| `--backend NAME` | config `separation_backend` | `audio-separator` or `demucs` when the input is a full song file |
| `--model NAME` | config `separation_model` | audio-separator model filename or Demucs model name |
| `--preset NAME` | config `separation_preset` | audio-separator ensemble preset |
| `--model-dir DIR` | config `separator_model_dir` | audio-separator model cache folder, also used for restoration models |
| `--separation-format NAME` | `wav` | Separator temp output format when the input is a full song file: `wav` or `flac` |
| `--demucs-python PATH` | current interpreter | Python executable with Demucs installed |

Result: `<output-dir>/<name>_MIXDOWN.<ext>` with `mixdown_manifest.json` in the output root. A separated full song is written to `<output-dir>/separated/<name>/` with its `separation.json`. Healing presets are the restoration presets (`denoise`, `denoise_aggressive`, `dereverb`, `dereverb_light`, `dereverb_echo`, `dereverb_vr`); saturation variants are `warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`. The manifest records `post_path` per stem (`clean`, `restoration` or `saturation`), so healing and saturation stay distinct. AAC export requires ffmpeg; MP3 uses libsndfile and falls back to ffmpeg when libsndfile has no MP3 writer.

## zero-export

Export one rendered WAV as a Drift DJ Zero package. Writes `zero.db`, `rekordbox.xml`, `manifest.json`, and a 44.1 kHz stereo PCM_16 WAV with ID3 tags into `--outdir`.

```bash
python cli.py zero-export \
  --render mix.wav --analysis inst.analysis.json \
  --outdir out/zero_export \
  --title "Plan B x Good Girl" --artist "Migos & Young Thug x oldsoul" \
  --album "Zero Mashups" --year 2026 \
  --id3-source "Good Girl (Instrumental).mp3"
```

| Argument | Default | Meaning |
|---|---|---|
| `--render PATH` | required | Rendered mix WAV (any sample rate) |
| `--analysis PATH` | required | Instrumental analysis sidecar JSON (needs `downbeats` and `bpm`) |
| `--outdir DIR` | required | Output folder |
| `--title TEXT` | `Mashup` | Track title for catalog, filename and ID3 |
| `--artist TEXT` | `Mashup` | Artist string |
| `--album TEXT` | `Zero Mashups` | Album / library name |
| `--genre TEXT` | `Mashup` | Genre |
| `--year N` | `0` | Year |
| `--camelot CODE` | analysis key | Camelot key such as `6A` |
| `--bpm N` | auto | Override BPM |
| `--id3-source PATH` | none | Read `TBPM` / `TKEY` from this file; overrides analysis BPM/key through `id3_bpm` / `id3_key` |
| `--device-music-dir PATH` | `/media/usb0/ZeroMashups` | Device path prefix stored in the library DB |
| `--playlist NAME` | `Zero Mashups` | Playlist name |
| `--filename NAME` | derived from title | Output WAV filename |

BPM and key precedence: explicit `--bpm` / `--camelot`, then ID3 `TBPM` / `TKEY` from `--id3-source` or analysis `id3_*` fields, then the downbeat linear fit and analysis key.

`--id3-source` only supplies BPM and key. The mix audio is not changed.

## generate-markers

Run Whisper on each vocal stem, group words into phrases, derive a bar grid, and write `<folder>/<Artist - Title>_vocal_song_labels.txt`. Requires `openai-whisper`.

```bash
python cli.py generate-markers <stems-root> --whisper-model base --overwrite
```

| Argument | Default | Meaning |
|---|---|---|
| `root` | required | Stems root |
| `--whisper-model NAME` | `base` | `tiny`, `base`, or `small` |
| `--overwrite` | off | Replace existing marker files |

## workflow

Workflow presets, a small scripting engine with `--set` overrides, and a visual workflow builder. Categories: Single File Process, Batch Process. Subcategories: Acapella, Instrumental, Restore, Analysis, Mashup. Steps: create_acapella, create_instrumental, full_stem_separation, analyze_stems, detect_bpm, detect_key, restore_stem, score_render, bounce_stems.

```bash
python cli.py workflow list [--category CAT] [--subcategory SUB] [--json]
python cli.py workflow show <preset-or-file> [--json]
python cli.py workflow export <preset-or-file> --out file.json
python cli.py workflow validate <preset-or-file>
python cli.py workflow steps [--json]
python cli.py workflow run <preset-or-file> --input PATH --output-dir DIR \
  [--model-dir DIR] [--set STEP.PARAM=VALUE ...] [--dry-run] [--json]
python cli.py workflow editor [--file workflow.json] [--output-dir DIR]
```

Built-in presets: `single-acapella`, `single-instrumental`, `single-stems-analyze`, `single-restore-vocal`, `single-song-separate-restore`, `single-stem-mixdown`, `batch-acapellas`, `batch-instrumentals`, `batch-restore-vocals`, `batch-analyze`, `batch-mashup-clean`, `batch-mashup-saturation`, `batch-stem-mixdowns`, `batch-stems-mixdowns`. The `bounce_stems` step takes multichoice `stems` (`all`, `vocals`, `no_vocals`, `drums`, `bass`, `other`), per-stem `heal` and `saturation` maps, `format` (`wav`, `mp3`, `flac`, `aac`) and separator options. Multichoice parameters render as checkbox lists in the visual builder. See [WORKFLOWS.md](WORKFLOWS.md) for the preset table, step parameters, artifacts, JSON schema and visual builder guide.

## wizard

Question-based walkthrough for new users. It first asks which task you want, then asks only the relevant questions with an explanation and default for each option, shows the resulting command, asks for confirmation, and prints the output locations.

```bash
python cli.py wizard
```

First question, **What do you want to do?**:

| Task | What it asks and runs |
|---|---|
| Full walkthrough (default) | Start from stems or isolate full songs, analyze, optionally restore, score and render, optional Zero export |
| Isolate stems from full songs | Input file/folder, audio-separator or Demucs backend, model or preset, model cache, output root; runs `separate` |
| Analyze an existing stems folder | Stems root, online MusicBrainz lookup (default off), sidecar writing (default on); runs `analyze` |
| Restore stems (denoise / de-reverb) | Stems root, preset, stems to restore, restored root; runs `restore`, then optionally analyzes the restored root |
| Score, render and export | Stems root, online lookup, recommended defaults or custom options (stretch, duck, stem mode, warp, top N, render folder, clean vs saturation, Zero export, CSV); runs `score` |

Full walkthrough details:

1. Start from a stems folder or isolate full songs with `separate` (audio-separator or Demucs).
2. Analyze stems: online MusicBrainz lookup (default off) and sidecar writing (default on).
3. Optional restoration path: preset (`dereverb`, `dereverb_light`, `denoise`, `denoise_aggressive`, `dereverb_echo`, `dereverb_vr`), stems to restore, restored root, and whether to score the restored root.
4. Score and render: recommended defaults (max stretch 25%, duck 2.8 dB, vocal_on_inst, no bar warp, top 5, clean renders, CSV and Zero export) or custom answers for every option.
5. Post-mix path: clean (default, no tape distortion) or opt-in saturation with a tape variant.
6. Summary and confirmation before running, then output paths and a next-step hint.

EOF (piped input ending) and Ctrl+C cancel cleanly with exit code 130. `python cli.py wizard --help` prints a short description.

## config

Show, read, change or remove persistent user options. The file defaults to `~/.camelot_mashup/config.json` and moves when `CAMELOT_MASHUP_CONFIG` is set.

```bash
python cli.py config show
python cli.py config get key_triad_weight
python cli.py config set default_variant vintage_reel
python cli.py config reset
```

| Subcommand | Meaning |
|---|---|
| `show` | Print the config file path and active JSON |
| `get KEY` | Print one value |
| `set KEY VALUE` | Validate, save atomically and print the stored value |
| `reset` | Delete the config file and return to defaults |

## doctor

Check the Python version, required modules (`numpy`, `scipy`, `librosa`, `soundfile`, `mutagen`), optional tools (`whisper`, `demucs`, `audio_separator`, `ffmpeg`) and the config file.

```bash
python cli.py doctor
```

Required failures print `[FAIL]` and exit `1`. Optional gaps print `[WARN]` and do not fail the check.

## gui

Launch the Tkinter desktop app. The window has five sections: stems and output folders; vocal and instrumental song pickers; mix options with sliders (max tempo stretch %, vocal ducking depth, batch top pairs), a stem-mode picker, a post-mix path picker (clean by default or a saturation variant), checkboxes (bar-by-bar warp, sidecars, Zero export) and Zero folder/playlist fields; stem bounce with a song file or stems folder scan, per-stem checkboxes, per-stem **Heal** (restoration preset) and **Saturation** (tape variant) pickers, output format (`wav`, `mp3`, `flac`, `aac`), separator model, output name and **Bounce mixdown**; and actions for Analyze, Render mashup, Render top pairs (batch), Open output folder, Workflow builder and Reset options. A progress bar, status label and log panel show progress and output paths.

```bash
python cli.py gui
```

The stem bounce section is labeled "Stem bounce / mixdown". Bounce output is written to the Output folder as `<name>_MIXDOWN.<ext>` with `mixdown_manifest.json`. Defaults for healing are `none` and for saturation are `clean`, so a bounce is a plain sum unless a post path is chosen. The full user manual is [MANUAL.md](MANUAL.md).

## version

```bash
python cli.py version
```

Prints the CLI version (`1.0.0` in this release).

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Runtime failure: no songs found, no compatible pairs, one or more songs failed, required `doctor` check failed |
| `2` | Usage or input error: unknown command, invalid option, missing path, invalid config, bad Zero export input |
| `130` | Interrupted with Ctrl+C |

Subcommand parse errors exit with `2` from `argparse`. Per-song analysis failures print `ERROR <song>: <reason>`, continue with the remaining songs and make `analyze` exit `1`. Set `CAMELOT_DEBUG=1` to print a Python traceback for unexpected errors.
