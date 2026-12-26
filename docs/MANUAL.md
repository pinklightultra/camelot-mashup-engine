# User Manual

Camelot Mashup Engine pairs a vocal stem with an instrumental stem by Camelot key and tempo, places vocal phrases on the beat grid, renders mixes, and exports Drift DJ Zero libraries.

The manual covers the desktop app, the question-based CLI wizard, the direct CLI, post-isolation restoration and saturation paths, configuration, outputs and testing.

## Install and verify

1. Follow [INSTALL.md](INSTALL.md) to create a Python 3.10+ environment and install `requirements.txt`.
2. Run `python cli.py doctor`.

Result: required checks print `[OK]`. Optional tools such as audio-separator, Demucs, Whisper and ffmpeg print `[WARN]` when absent. Those features stay unavailable; analysis, scoring, rendering and Zero export still work.

## Stem layout

Each song is one folder named `Artist - Title`:

```
my-stems/
  Artist A - Song One/
    vocals.wav  drums.wav  bass.wav  other.wav
  Artist B - Song Two/
    vocals.wav  drums.wav  bass.wav  other.wav
```

A song needs `vocals` plus either `other` (with optional `drums` and `bass`) or `no_vocals`. WAV, MP3, FLAC and other librosa-readable formats work.

Two ways to create stems from full songs:

- `python cli.py separate song.mp3 --output-dir my-stems` uses audio-separator, default model `htdemucs.yaml` (four stems). Install audio-separator first with `pip install "audio-separator[cpu]"` or `"audio-separator[gpu]"`. Use `--preset vocal_balanced` or `--model MODEL` to choose another model.
- `python cli.py separate song.mp3 --output-dir my-stems --backend demucs` runs `python -m demucs` in the current interpreter or the one passed with `--demucs-python`.

Result: one folder per input under the output root with canonical stem names and `separation.json`.

## Desktop app

Run `python app.py` or `python cli.py gui`.

The single window is organized in five sections:

1. **Stems and output folders.** Use Browse next to Stems folder to select the folder that contains one subfolder per song. Click Analyze to load BPM, key and grid information. Use Browse next to Output folder to choose where renders go.
2. **Choose songs.** Pick a Vocal song and an Instrumental song from the drop-downs. Click Swap to exchange them.
3. **Mix and export options.**
   - **Max tempo stretch %** slider (0 to 50): pairs whose BPM differs by more than this are rejected. 6% is strict; 25% is loose.
   - **Vocal ducking depth (dB)** slider (0 to 12): reduces the melodic `other` stem while the vocal is active. 2.8 dB is the default; 0 disables.
   - **Batch top pairs** slider (1 to 20): used by Render top pairs.
   - **Stem mode**: `vocal_on_inst`, `vocal_plus_drums`, `drum_swap` or `auto`.
   - **Post-mix path**: `clean` (default, no tape distortion) or an opt-in saturation variant (`warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`).
   - **Bar-by-bar time warp for tempo mismatches** checkbox: off avoids stretch artefacts; on can align drifting tempos.
   - **Write .analysis.json sidecars when analyzing** checkbox: stores BPM, key, triad rankings, drift warnings and vocal phrases for reuse.
   - **Export Drift DJ Zero package** checkbox: writes 44.1 kHz stereo WAV with ID3 tags, `zero.db`, `rekordbox.xml` and `manifest.json`.
   - **Zero folder** and **Playlist**: device path stored in `zero.db` and playlist name.
4. **Stem bounce / mixdown.** Use Browse file or Browse folder to choose a full song file or a stems folder, then click Scan stems. One row appears per stem with a checkbox, a **Heal** picker and a **Saturation** picker:
   - A song file offers the four file stem names (`vocals`, `drums`, `bass`, `other`) and is separated first with the separator model in the section (default `htdemucs.yaml`) into `<output>/separated/<name>/`.
   - A stems folder is read as-is and offers the canonical stems it contains (`vocals`, `no_vocals`, `drums`, `bass`, `other`).
   - Tick only the stems to sum. All scanned stems start ticked.
   - **Heal** sets an opt-in restoration cleanup preset for that stem (`none` by default). **Saturation** sets an opt-in tape variant for that stem (`clean` by default). Both post paths are off unless named, and a stem cannot use both: choosing healing and saturation on the same stem is refused before the bounce starts.
   - **Output format** is `wav` (default), `mp3`, `flac` or `aac` (writes `.m4a`). **Output name** is optional; empty uses the source name. Click **Bounce mixdown**.
5. **Actions.** Render mashup renders the selected pair. Render top pairs (batch) scores all compatible pairs in the stems folder and renders the top N pairs. Open output folder opens the render folder. Workflow builder opens the visual workflow creator. Reset options restores defaults from config. The progress bar and status show work in progress; the log panel shows commands, scores, DRIFT warnings and output paths.

Output behavior:

- Single render writes `<base>_CLEAN.wav` or `<base>_SATURATION_<variant>.wav` into the output folder.
- When Zero export is checked, the Zero package goes into `<output>/zero_export/` and is built from the clean mix, named `<base>_CLEAN.wav`.
- Batch render calls the same engine as `cli.py score` and writes renders, `render_manifest.json`, `scores.csv` and optional `zero_export/`.
- Bounce writes `<name>_MIXDOWN.<ext>` and `mixdown_manifest.json` into the output folder. AAC export needs ffmpeg; MP3 uses libsndfile and falls back to ffmpeg if needed.

## Question-based CLI wizard

Run `python cli.py wizard`. The first question is **What do you want to do?**:

| Task | Behavior |
|---|---|
| Full walkthrough | Start from stems or isolate full songs, analyze, optionally restore, score and render, optional Zero export |
| Isolate stems from full songs | Ask input, backend, model/preset, cache, output root; run `separate` |
| Analyze an existing stems folder | Ask stems root, online lookup, sidecars; run `analyze` |
| Restore stems (denoise / de-reverb) | Ask stems root, preset, stems, restored root; run `restore`, then optionally analyze the restored root |
| Score, render and export | Ask stems root, online lookup, recommended defaults or custom options; run `score` |

Every question shows an explanation and default. The wizard prints the command before running it, asks for confirmation, and prints output locations. Press Enter to accept a default. EOF or Ctrl+C cancels with exit code 130.

Recommended defaults for scoring: max stretch 25%, duck 2.8 dB, stem mode `vocal_on_inst`, bar warp off, top 5, clean renders, CSV and Drift DJ Zero export.

## Workflow presets, CLI scripting and visual builder

Workflows chain engine steps into repeatable jobs. Categories are **Single File Process** and **Batch Process**. Subcategories are **Acapella**, **Instrumental**, **Restore**, **Analysis** and **Mashup**. Steps include `create_acapella`, `create_instrumental`, `full_stem_separation`, `analyze_stems`, `detect_bpm`, `detect_key`, `restore_stem`, `score_render` and `bounce_stems`.

List, inspect and run built-in presets:

```bash
python cli.py workflow list
python cli.py workflow show batch-mashup-clean
python cli.py workflow steps
python cli.py workflow run single-acapella --input song.wav --output-dir out
python cli.py workflow run batch-restore-vocals --input my-stems --output-dir out \
  --set restore.preset=dereverb_light
python cli.py workflow run batch-mashup-clean --input my-stems --output-dir out \
  --set render.top=3 --set render.zero_export=false --dry-run
python cli.py workflow run single-stem-mixdown --input full-song.wav --output-dir out/mixdowns \
  --set bounce.stems=vocals,drums --set bounce.format=mp3
python cli.py workflow run batch-stems-mixdowns --input my-stems --output-dir out/mixdowns \
  --set bounce.stems=vocals,other --set bounce.format=aac
```

The stem mixdown presets are `single-stem-mixdown`, `batch-stem-mixdowns` and `batch-stems-mixdowns`. They use the `bounce_stems` step, whose `stems` multichoice parameter accepts `all`, `vocals`, `no_vocals`, `drums`, `bass` and `other`, with optional per-stem `heal` and `saturation` maps, `format` (`wav`, `mp3`, `flac` or `aac`) and separator options.

Flags: `--input`, `--output-dir`, `--model-dir`, repeatable `--set STEP.PARAM=VALUE`, `--dry-run`, `--json`. Export any preset to JSON with `workflow export`, validate with `workflow validate`, and run custom JSON files with `workflow run path.json`. Each run writes `workflow_run.json` with per-step status, timings, artifacts and errors.

Visual workflow creator:

```bash
python cli.py workflow editor
```

Or click **Workflow builder** in the desktop app. The window has preset filters on the left, a draggable node canvas in the center, step add/remove/reorder and typed parameter fields on the right, and input/output paths with Dry run and Run workflow buttons. Multichoice parameters such as the `bounce_stems` stem list render as checkbox groups. It uses the same workflow JSON format as the CLI.

[docs/WORKFLOWS.md](WORKFLOWS.md) lists all built-in presets, step parameters, artifact paths and the workflow JSON schema.

## Direct CLI

| Command | Purpose |
|---|---|
| `analyze <root> [--no-db] [--write-sidecars]` | Detect BPM, key, beat grid and vocal phrases |
| `score <root> [--render-dir DIR] [--variant clean|VARIANT|all] ...` | Score all compatible pairs, render mixes, write CSV and optional Zero package |
| `separate <input> [--backend audio-separator|demucs] ...` | Isolate stems from full songs |
| `restore <root> [--preset PRESET] [--stems LIST] ...` | Restoration cleanup path for stems |
| `bounce <input> [--stems LIST] [--heal MAP] [--saturation MAP] [--format wav|mp3|flac|aac]` | Bounce selected stems into one mixdown; a full song file is separated first. Per-stem healing or saturation is opt-in and separate |
| `zero-export --render WAV --analysis JSON --outdir DIR` | Export one render for Drift DJ Zero |
| `generate-markers <root>` | Optional Whisper marker generation |
| `workflow list\|show\|export\|validate\|steps\|run\|editor` | Workflow presets, scripting flags and visual builder |
| `wizard` | Question-based walkthrough |
| `config show|get|set|reset` | Persistent user options |
| `doctor` | Environment and config checks |
| `gui` | Launch the desktop app |
| `version` | Print the CLI version |

`score` works as a file-path batch command: give it a stems root and it analyzes every song folder, scores every compatible vocal and instrumental pair, renders the top N pairs and optionally exports Zero packages. See [CLI.md](CLI.md) for every flag and exit code.

Examples:

```bash
python cli.py analyze my-stems --no-db --write-sidecars
python cli.py score my-stems --no-db --write-sidecars --max-stretch-pct 25 \
  --duck-db 2.8 --top 5 --render-dir out/renders --variant clean \
  --zero-export-dir out/renders/zero_export --out out/renders/scores.csv
python cli.py score my-stems --no-db --render-dir out/renders --variant warm_cassette

# Stem bounce: selected stems, per-stem healing and saturation kept separate, AAC output
python cli.py bounce my-stems --stems vocals,drums,other \
  --heal vocals=dereverb --saturation drums=warm_cassette --format aac --output-dir out/mixdowns
```

## Post-isolation paths: restoration vs saturation

Stems are isolated first. Two independent post audio paths exist:

| Path | When it runs | Command | Output marker | Manifest |
|---|---|---|---|---|
| Restoration | On isolated stems, before analysis and mixing | `restore <root> --preset dereverb --stems vocals` | `<root>_RESTORED/` with canonical stems | `restoration.json`, `restoration_manifest.json` |
| Saturation | On a rendered mix, after mixing, opt-in | `score ... --render-dir DIR --variant warm_cassette` | `*_SATURATION_<variant>.wav` | `render_manifest.json` with `post_path: "saturation"` |
| Clean | On a rendered mix, no saturation, default | `score ... --render-dir DIR` or `--variant clean` | `*_CLEAN.wav` | `render_manifest.json` with `post_path: "clean"` |

Restoration presets: `denoise`, `denoise_aggressive`, `dereverb` (default), `dereverb_light`, `dereverb_echo`, `dereverb_vr`. Pass `--model` and `--stem` for a custom audio-separator restoration model. Unselected stems are copied unchanged. Restoration never applies tape distortion, and saturation never calls separation or restoration models.

Stem bounce is the third consumer of these paths and keeps them separate per stem. `bounce --heal stem=preset` runs the restoration model on that stem only before summing; `bounce --saturation stem=variant` runs the tape variant on that stem only before summing. Both are off unless named, a stem uses at most one of them, and `mixdown_manifest.json` records the `post_path` for every stem (`clean`, `restoration` or `saturation`). The desktop app exposes the same choice as the per-stem Heal and Saturation pickers.

Example flow:

```bash
python cli.py separate full_song.wav --output-dir my-stems
python cli.py restore my-stems --preset dereverb --stems vocals
python cli.py analyze my-stems_RESTORED --no-db --write-sidecars
python cli.py score my-stems_RESTORED --no-db --render-dir out/renders --variant clean
```

See [POST_PATHS.md](POST_PATHS.md) for model names, live verification results and manifests.

## Configuration

Options live in `~/.camelot_mashup/config.json`, or at the path in `CAMELOT_MASHUP_CONFIG`. CLI flags override config values. Use:

```bash
python cli.py config show
python cli.py config set default_variant warm_cassette
python cli.py config set separator_model_dir /path/to/models
python cli.py config reset
```

The desktop app and wizard use these defaults: `default_variant` (`clean` by default), `max_stretch_pct`, `duck_db`, `zero_device_music_dir`, `zero_playlist`, `restoration_preset`, `restoration_stems`, separation options and key/tempo detection tuning. [CONFIGURATION.md](CONFIGURATION.md) lists every key with range and effect.

## Outputs

- Renders: `*_CLEAN.wav` or `*_SATURATION_<variant>.wav`.
- `render_manifest.json`: files, rank, pair names and `post_path`.
- `scores.csv`: full score table from `score` or batch render.
- `zero_export/`: `<name>.wav` with ID3 tags, `zero.db`, `rekordbox.xml`, `manifest.json`.
- Analysis sidecars: `<folder>.analysis.json` with BPM, key, triad summary, residuals and `grid_drift_warning`.
- Restoration roots: `<name>_RESTORED/` with restored stems, `restoration.json` per song and `restoration_manifest.json`.
- Stem bounces: `<name>_MIXDOWN.wav`, `.mp3`, `.flac` or `.m4a` (AAC), plus `mixdown_manifest.json` with selected stems, per-stem post paths and separation details; a separated full song lands in `<output>/separated/<name>/`.

## Testing

```bash
python run_tests.py
```

Result: unit, config, integration, regression, wizard, separation and restoration tests pass; two live audio-separator tests are skipped by default.

Optional live model tests with cached audio-separator models:

```bash
CAMELOT_LIVE_AUDIO_SEPARATOR=1 python -m unittest discover -s tests -p "test_live_audio_separator.py" -v
```

On PowerShell set `$env:CAMELOT_LIVE_AUDIO_SEPARATOR = "1"` first. Tests use synthetic audio and temporary folders. [BENCHMARK.md](BENCHMARK.md) records the double-blind BPM and key control tests.

## Limits

- Scoring curves are calibrated to notes, not bit-identical to any original tool.
- Tape variants are approximations.
- Full-song restoration and separation are CPU/GPU heavy. Demucs is fast on a GPU; RoFormer de-reverb took about 16 minutes for a 178 s song on CPU.
- Beat tracking can drift on live drums or edited tracks. Check `grid_drift_warning` and `grid_residual_*` in sidecars and Zero manifests.
- Stem bounces are a linear sum of the selected stems, peak-normalised to 0.98. They are not key- or tempo-matched mashups. AAC export requires ffmpeg; MP3 falls back to ffmpeg when libsndfile has no MP3 writer.
- The Zero export follows the public SDK and has not been tested on physical hardware.
