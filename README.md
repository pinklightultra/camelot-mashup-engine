# Camelot Mashup Engine

[![CI](https://github.com/pinklightultra/camelot-mashup-engine/actions/workflows/test.yml/badge.svg)](https://github.com/pinklightultra/camelot-mashup-engine/actions/workflows/test.yml)

Camelot Mashup Engine combines an acapella or vocal stem with a separate instrumental stem by musical key and tempo compatibility. It detects BPM, key, beat grid and vocal phrases, places each vocal phrase on the instrumental's beat grid, renders the mix, and exports Drift DJ Zero libraries.

It works as a desktop app, a command line tool, or a Python library. The full user manual is [docs/MANUAL.md](docs/MANUAL.md).

## What it does

- Chains capabilities into workflow presets by category (Single File Process, Batch Process) and subcategory (Acapella, Instrumental, Restore, Analysis, Mashup), with CLI `--set` overrides and a visual ComfyUI-style workflow builder.
- Isolates stems from full songs with optional `python-audio-separator` (UVR MDX, VR, Demucs and RoFormer models) or a Demucs backend.
- Bounces selected stems into one mixdown as WAV, MP3, FLAC or AAC from a stems folder, or separates a full song first. Each stem can opt in to healing (restoration) or saturation, never both.
- Keeps two post-isolation audio paths clearly separate: restoration (stem cleanup with audio-separator models) and saturation (creative tape variants on the final mix).
- Analyzes songs with Demucs stems (`vocals`, `drums`, `bass`, `other`) or `no_vocals` mixes.
- Detects tempo from the drum stem, checks fast estimates for half-time, and fits the reported BPM to the downbeat grid.
- Detects key from harmonic chroma profiles blended with 24 constant sine-wave triad probes (12 major, 12 minor). Reports the best major key, best minor key, top triads and a triad-only key.
- Extracts a bar-1 downbeat grid with kick, snare and chord-change phase scoring, and flags grids that drift from a constant tempo.
- Scores vocal and instrumental pairs by Camelot compatibility and tempo stretch.
- Places vocal phrases with pickup preservation, snaps to the target 16th grid, and matches bar-chord progressions within a search window.
- Renders clean mixes and five tape variants, with optional bar-by-bar time warping and vocal-triggered spectral ducking.
- Exports Drift DJ Zero packages: 44.1 kHz stereo WAV with ID3 tags, `zero.db`, `rekordbox.xml` and `manifest.json`.
- Includes a Tkinter desktop app, CLI, configuration file and environment diagnostics.

## Requirements

- Python 3.10 or newer
- `numpy`, `scipy`, `librosa`, `soundfile`, `mutagen` (installed with `requirements.txt`)
- Optional: `audio-separator` for `separate` and `restore` (`pip install "audio-separator[cpu]"` or `pip install "audio-separator[gpu]"`)
- Optional: `openai-whisper` for `generate-markers`
- Optional: `demucs` for the `separate --backend demucs` path (use a separate environment if you use CUDA)
- Optional: `ffmpeg` on `PATH` for AAC mixdown export (`.m4a`) and as the MP3 fallback when libsndfile has no MP3 writer; WAV, FLAC and libsndfile MP3 export do not need it. `FFMPEG_PATH` or `CAMELOT_FFMPEG` can point at the executable; `doctor.find_ffmpeg()` also checks the Jellyfin Server fallback. Normal analysis, scoring and Zero export do not need ffmpeg

See [docs/INSTALL.md](docs/INSTALL.md) for step-by-step onboarding on Windows, macOS and Linux.

## Quick start

### 1. Install

```bash
git clone https://github.com/pinklightultra/camelot-mashup-engine.git
cd camelot-mashup-engine
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
python -m pip install -r requirements.txt
python cli.py doctor
```

`doctor` checks required packages, optional tools and the config file. Fix any `[FAIL]` lines before continuing.

### 2. Prepare stems

Create one folder per song. A folder needs `vocals.wav` and either `other.wav` (plus `drums.wav` and `bass.wav`) or `no_vocals.wav`:

```
my-stems/
  Artist A - Song One/
    vocals.wav  drums.wav  bass.wav  other.wav
  Artist B - Song Two/
    vocals.wav  drums.wav  bass.wav  other.wav
```

If you start from full songs, isolate stems with `audio-separator` (optional package) or Demucs:

```bash
# audio-separator backend (default model htdemucs.yaml, four stems)
pip install "audio-separator[cpu]"     # or "audio-separator[gpu]"
python cli.py separate song.mp3 --output-dir my-stems
python cli.py separate album_folder --output-dir my-stems --preset vocal_balanced

# Demucs backend
python cli.py separate song.mp3 --output-dir my-stems --backend demucs
```

Result: `my-stems/<song>/` with canonical stem names (`vocals.wav` + `drums.wav`/`bass.wav`/`other.wav`, or `vocals.wav` + `no_vocals.wav` for a two-stem model) and `separation.json`. Then analyze or score that root.

### 3. Analyze and render

```bash
python cli.py analyze my-stems --no-db --write-sidecars

python cli.py score my-stems \
  --no-db --max-stretch-pct 25 --top 5 \
  --render-dir out/renders --variant clean \
  --zero-export-dir out/zero_export
```

Results:

- `out/renders/*.wav`: rendered Tape16 mixes for the top pairs.
- `out/zero_export/`: `zero.db`, `rekordbox.xml`, `manifest.json` and 44.1 kHz WAVs with ID3 tags.
- Add `--out out/scores.csv` to save the full score table.

### 4. Interactive wizard

If you prefer a guided walkthrough with an explanation for every option and its default:

```bash
python cli.py wizard
```

The wizard first asks which task you want: full walkthrough, isolate stems, analyze, restore, or score/render. Each task asks only relevant questions with explanations and defaults. The full walkthrough covers stem isolation (optional), analysis, restoration (optional), scoring and rendering, and Zero export. It explains clean vs saturation, restoration vs saturation, stem modes, ducking, stretch limits and other options, shows the command it will run, and asks for confirmation before executing.

### 5. Desktop app

```bash
python app.py
```

The single window has five sections:

1. **Stems and output folders.** Click **Browse** next to Stems folder, pick the folder that contains one subfolder per song, then click **Analyze**. Sidecars are written when the sidecar checkbox is on. Choose the Output folder with **Browse**.
2. **Choose songs.** Pick a Vocal song and an Instrumental song, or click **Swap** to exchange them.
3. **Mix and export options.** Use the **Max tempo stretch %** and **Vocal ducking depth (dB)** sliders, pick a **Stem mode** and the **Post-mix path** (`clean` by default, or an opt-in saturation variant), and tick the checkboxes for **Bar-by-bar time warp**, **Write analysis sidecars** and **Export Drift DJ Zero package**. Zero folder and playlist fields appear when Zero export is on.
4. **Stem bounce / mixdown.** Pick a full song file or a stems folder and click **Scan stems**. The section shows one checkbox row per stem (`vocals`, `no_vocals`, `drums`, `bass`, `other`, or the four file stem names for a full song). Tick the stems to include and optionally choose one post path per stem: **Heal** (restoration preset) or **Saturation** (tape variant). Both default to off (`none` / `clean`), and healing and saturation cannot be used on the same stem. Choose an output format (`wav`, `mp3`, `flac` or `aac`; AAC writes `.m4a`), an optional output name and a separator model for full song files, then click **Bounce mixdown**. A song file is separated into `<output>/separated/<name>/` first; a stems folder is read as-is.
5. **Actions.** **Render mashup** renders the selected pair. **Render top pairs (batch)** scores every compatible pair and renders the top N pairs using the Batch top pairs slider. **Open output folder** opens the render folder. **Workflow builder** opens the visual workflow creator. **Reset options** restores defaults from config.

Progress shows in the bar and status label; commands, scores, DRIFT warnings and output paths appear in the log panel. Single renders write `_CLEAN.wav` or `_SATURATION_<variant>.wav`; Zero packages are built from the clean mix in `<output>\zero_export`. Stem bounces write `<name>_MIXDOWN.<ext>` plus `mixdown_manifest.json` into the output folder.

### 6. Install as commands (optional)

```bash
python -m pip install -e .
camelot-mashup analyze my-stems --no-db
camelot-mashup-gui
```

## CLI overview

| Command | Purpose |
|---|---|
| `analyze <root>` | Detect BPM, key, downbeat grid and vocal segments. `--write-sidecars` saves `<folder>.analysis.json` |
| `score <root>` | Rank compatible vocal and instrumental pairs, render mixes, export CSV and Zero packages |
| `zero-export` | Export one rendered WAV as a Drift DJ Zero package |
| `separate <input>` | Isolate stems with `audio-separator` (default) or `demucs` into canonical song folders |
| `restore <root>` | Restoration post path: clean isolated stems with audio-separator restoration models into `<root>_RESTORED` |
| `bounce <input>` | Bounce selected stems from a song folder, stems root or full song file into one mixdown (WAV, MP3, FLAC or AAC), with optional per-stem healing or saturation |
| `generate-markers <root>` | Transcribe vocal stems with Whisper and write marker files |
| `workflow` | Workflow presets (`list`, `show`, `export`, `validate`, `steps`, `run` with `--set` overrides, `editor`) |
| `wizard` | Interactive walkthrough with explanations for every option and default |
| `config show\|get\|set\|reset` | Read and change persistent options |
| `doctor` | Check Python packages, optional tools and the config file |
| `gui` | Launch the desktop app |
| `version` | Print the version |

`python cli.py <command> --help` lists options. [docs/CLI.md](docs/CLI.md) has the full reference, including exit codes.

## Post-isolation audio paths: restoration vs saturation

Once stems are isolated, two post audio paths stay separate and never run together automatically:

| Path | When it runs | Command | Output marker | Manifest |
|---|---|---|---|---|
| Restoration (cleanup) | On isolated stems, before analysis and mixing | `restore <root> --preset dereverb --stems vocals` | `<root>_RESTORED/` with canonical stems | `restoration.json`, `restoration_manifest.json` |
| Saturation (creative, opt-in) | On a rendered mix, after scoring and mixing | `score ... --render-dir out --variant warm_cassette` | `*_SATURATION_<variant>.wav` | `render_manifest.json` with `post_path: "saturation"` |
| Clean (none) | On a rendered mix | `score ... --render-dir out --variant clean` | `*_CLEAN.wav` | `render_manifest.json` with `post_path: "clean"` |

Restoration example:

```bash
python cli.py restore my-stems --preset dereverb --stems vocals
python cli.py analyze my-stems_RESTORED --no-db --write-sidecars
python cli.py score my-stems_RESTORED --no-db --render-dir out/renders --variant clean
```

Restoration presets: `denoise`, `denoise_aggressive`, `dereverb` (default), `dereverb_light`, `dereverb_echo`, `dereverb_vr`. Pass `--model` and `--stem` for another audio-separator restoration model. Stems not selected with `--stems` are copied unchanged. Restoration never applies tape or saturation DSP, and saturation never calls separation or restoration models. [docs/POST_PATHS.md](docs/POST_PATHS.md) has the full table, model names, live verification results and rules.

### Stem bounce and mixdown

`bounce` selects any subset of stems from one song folder and sums them into one peak-normalised mixdown. Give it a full song file and it separates the song into `<output>/separated/<name>/` with the Camelot stem separator first; give it a stems root and it bounces every song folder into `<output>/<song>/`.

```bash
# Bounce vocals and drums from an isolated song folder as WAV
python cli.py bounce my-stems/"Artist - Song" --stems vocals,drums --output-dir out/mixdowns

# Separate a full song, then bounce vocals and other as MP3
python cli.py bounce full-song.mp3 --stems vocals,other --format mp3 --output-dir out/mixdowns

# Per-stem cleanup or saturation (opt-in; both off by default)
python cli.py bounce my-stems --stems vocals,drums \
  --heal vocals=dereverb --saturation drums=warm_cassette --format aac

# Same job through the built-in workflow preset, with overrides
python cli.py workflow run single-stem-mixdown --input full-song.mp3 --output-dir out/mixdowns \
  --set bounce.stems=vocals,drums --set bounce.format=flac
```

Rules:

- `--stems` is a comma list of `vocals`, `no_vocals`, `drums`, `bass`, `other`, or `all` (default: all stems present).
- `--heal` and `--saturation` take `stem=value` pairs. Healing uses the restoration preset list (`dereverb`, `denoise`, `dereverb_light`, `dereverb_echo`, `dereverb_vr`, `denoise_aggressive`); saturation uses the tape variants (`warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`). `none` and `clean` switch an entry off.
- A stem can use healing or saturation, never both, and an effect on an unselected or missing stem is rejected.
- Output is `<output>/<name>_MIXDOWN.wav`, `.mp3`, `.flac` or `.m4a` (for `--format aac`); name it with `--name`.
- `mixdown_manifest.json` records the selected stems, per-stem post paths, source files, peak, duration and separation details.
- AAC export needs ffmpeg (or `FFMPEG_PATH`/`CAMELOT_FFMPEG`); MP3 uses libsndfile and falls back to ffmpeg if needed.
- Built-in presets: `single-stem-mixdown`, `batch-stem-mixdowns`, `batch-stems-mixdowns`; see [docs/WORKFLOWS.md](docs/WORKFLOWS.md).

## Stems layout

Each song folder is named `Artist - Title`:

```
<stems-root>/
  Artist A - Song One/
    vocals.wav  drums.wav  bass.wav  other.wav
  Artist B - Song Two/
    vocals.wav  drums.wav  bass.wav  other.wav
```

A song needs `vocals` plus either `no_vocals` or `other`. Any format librosa reads works (WAV, MP3, FLAC and others). `--stem-mode` selects the backing:

| Mode | Backing |
|---|---|
| `vocal_on_inst` (default) | Instrumental `drums` + `bass` + `other` |
| `vocal_plus_drums` | Instrumental `bass` + `other`, plus warped drums from the vocal song |
| `drum_swap` | Instrumental `bass` + `other` + its own vocal, plus warped drums from the vocal song |
| `auto` | Falls back to `vocal_on_inst` |

## How analysis works

BPM and key come from the first available source:

1. MusicBrainz / AcousticBrainz, when `--no-db` is not set and artist/title match.
2. ID3 `TBPM` and `TKEY` on the stem files. `TKEY` accepts Camelot codes (`6A`) or names (`Gm`, `F#m`, `Abmin`).
3. Folder-name tags such as `[152 BPM]` and `[G#m 1A]`.
4. Audio analysis:
   - **Tempo**: `drum_tempo` tracks beats on the drum stem and folds to 70-180 BPM. Estimates at or above 135 BPM are halved when two-beat onset autocorrelation is below 70% of one-beat autocorrelation (slow ballads tracked at double tempo). `analyze_song` reports `grid_bpm`, the constant tempo fitted to the downbeat times.
   - **Key**: harmonic chroma profile correlations from `other` and `bass` are blended with sine-wave triad key scores (`key_triad_weight`, default 0.2). Constant sine waves are rendered for all 12 major and 12 minor triads, converted to chroma templates, and matched against 1.5 s harmonic blocks. This yields `major_triads`, `minor_triads`, `key_major`, `key_minor` and `triad_key`. If the blended top two are a relative major/minor pair, the triad key resolves them. The vocal pyin histogram plus chroma cross-vote is the fallback when harmonic confidence is low.

Beat grid:

- `*_vocal_song_labels.txt` markers win when present.
- Otherwise `extract_beat_grid` uses beat tracking plus kick, snare and chord-flux scoring for the downbeat phase. For hints below 90 BPM it tracks at double tempo, decimates the beats and keeps the parity with the stronger downbeat phase score.
- `bpm` in the analysis matches `grid_bpm`. `grid_residual_median_ms` and `grid_residual_max_ms` report drift from that constant grid. `grid_drift_warning` is true when the median exceeds 30 ms or the maximum exceeds 250 ms. `analyze` and zero-export print `DRIFT` for those songs, and the Zero manifest stores the flag.

Vocal segments use RMS activity first, with pyin voiced frames as a fallback when RMS finds nothing.

## Placement, mix and scoring

- Each vocal phrase keeps its pickup offset relative to its source downbeat, snaps to the target 16th-note grid, and searches a window of target bars for the best transposed bar-chord match.
- The vocal is pitch-shifted by the plan's `shift_semitones`.
- `--no-warp` disables bar-by-bar time stretching. Large stretches with warp can add audible artefacts.
- Ducking attenuates only the melodic `other` stem in 300-3500 Hz while the vocal is active. The vocal gets a 115 Hz zero-phase high-pass and is gain-matched to about +3 dB over the backing in active regions.
- Total score is 0-100: harmonic (chroma, key clarity, roughness), rhythm (phase consistency, stretch), spectral (mask overlap, loudness balance, dynamic range). Output includes `chord_prog_sim`, `placement_mode`, `backing_mode` and `voc_minus_inst_dB`.
- Tape variants (`warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`) are DSP approximations.

## Configuration

Persistent options live in JSON at `~/.camelot_mashup/config.json`, or at the path in `CAMELOT_MASHUP_CONFIG`. Missing files use the defaults. CLI flags override config values.

```bash
python cli.py config show
python cli.py config set key_triad_weight 0.2
python cli.py config set grid_drift_warn_median_ms 40
python cli.py config get key_triad_weight
python cli.py config reset
```

| Key | Default | Purpose |
|---|---|---|
| `key_triad_weight` | `0.2` | Triad share in the blended key (0 = chroma only, 1 = triad only) |
| `resolve_relative_triad` | `true` | Use the triad key to break relative major/minor ties |
| `halftime_min_bpm` | `135` | Check tempo estimates at or above this for half-time |
| `halftime_acf_ratio` | `0.7` | Halve when two-beat / one-beat onset autocorrelation is below this |
| `grid_drift_warn_median_ms` | `30` | Median residual threshold for `grid_drift_warning` |
| `grid_drift_warn_max_ms` | `250` | Max residual threshold for `grid_drift_warning` |
| `max_stretch_pct` | `6.0` | Default `--max-stretch-pct` for `score` |
| `duck_db` | `2.8` | Default `--duck-db` for `score` |
| `default_variant` | `clean` | Default post-mix path for `score`; `clean` disables tape saturation, tape variants are opt-in |
| `separation_backend` | `audio-separator` | Default backend for `separate`: `audio-separator` or `demucs` |
| `separation_model` | `htdemucs.yaml` | Default audio-separator model filename (or Demucs model name) |
| `separation_preset` | empty | Optional audio-separator ensemble preset for `separate` |
| `separator_model_dir` | empty | Shared audio-separator model cache folder |
| `separation_output_dir` | `separated_stems` | Default output root for `separate` |
| `restoration_preset` | `dereverb` | Default restoration preset for `restore` |
| `restoration_stems` | `vocals` | Default comma-separated stems restored by `restore` |
| `zero_device_music_dir` | `/media/usb0/ZeroMashups` | Default device path stored in `zero.db` |
| `zero_playlist` | `Zero Mashups` | Default playlist name |
| `whisper_model` | `base` | Default Whisper model for `generate-markers` |

Invalid keys, out-of-range values and broken JSON fail with a clear error and exit code 2. `doctor` reports config problems. [docs/CONFIGURATION.md](docs/CONFIGURATION.md) has details and examples.

## Drift DJ Zero export

`zero_export.py` writes a package for the Drift DJ Zero (`drift-dj/zero-sdk`):

- `<name>.wav`: 44.1 kHz stereo PCM_16 with ID3 `TBPM`, `TKEY`, `TIT2`, `TPE1`, `TALB`, `TCON`, `TDRC`, `COMM`.
- `zero.db`: SQLite library using the SDK schema: song, audio, catalog, performance, curation, cuepoints, playlist, link tables, `Menu_Query`.
- `rekordbox.xml`: Rekordbox-style XML with `TRACK`, `TEMPO`, `POSITION_MARK` cuepoints and a playlist.
- `manifest.json`: BPM, key enum, grid start sample, residuals, `grid_drift_warning`, cuepoints, checksum, device path.

BPM and key precedence: explicit flags, then ID3 `TBPM` / `TKEY`, then the downbeat linear fit and analysis key. [docs/ZERO_EXPORT.md](docs/ZERO_EXPORT.md) lists the SDK field mapping and device install steps.

## Testing

Run everything:

```bash
python run_tests.py
```

or:

```bash
python -m unittest discover -s tests -v
```

GitHub Actions runs the suite on Ubuntu with Python 3.10, 3.11 and 3.12, and runs the Windows build job.

The suite has four layers:

| File | Role |
|---|---|
| `tests/test_config.py`, `test_doctor.py` | Configuration persistence, validation and environment checks |
| `tests/test_separation.py`, `test_restoration.py` | Stem isolation backends (mocked audio-separator and Demucs), restoration presets, manifests and post-path filename markers |
| `tests/test_demucs_vocal_restoration.py` | All six restoration presets on synthetic Demucs vocal stems with quiet bleed, quiet-suppression metrics, copied-stem integrity and CLI path |
| `tests/test_live_audio_separator.py` | Opt-in live tests against real audio-separator and cached models (skipped by default) |
| `tests/test_wizard.py` | Wizard prompt validation, task menu, per-task flows, default walkthrough, custom saturation/clean flow, argument building and cancellation |
| `tests/test_app_logic.py` | Desktop app option defaults, post-path labels, batch command builder, log stream and window smoke test |
| `tests/test_workflows.py`, `test_workflow_editor.py` | Workflow preset registry, `--set` overrides, batch analyze/mashup runs, mocked separate/restore steps, CLI commands and visual editor helpers/window smoke |
| `tests/test_stem_bounce.py` | Stem selection, per-stem healing/saturation separation, WAV/MP3/FLAC/AAC export, mocked full-song separation, root batching, CLI `bounce` and workflow bounce presets |
| `tests/test_integration.py` | End-to-end CLI runs: analyze, score, clean and saturation renders, CSV, Zero export, config, doctor and error paths |
| `tests/test_regression.py` | Golden checks on synthetic songs: analysis, score, triad key, slow-tempo grid, drift manifest and pairing matrix |
| `tests/test_engine.py`, `test_v2_modules.py`, `test_improvements.py`, `test_word_alignment.py`, `test_zero_export.py`, `test_cli.py` | Unit coverage for engine math, DSP, word alignment, Zero format and CLI basics |

Tests use synthetic audio and temporary folders. `run_tests.py` points `CAMELOT_MASHUP_CONFIG` at a temporary path so your personal config cannot change test results.

Optional live audio-separator tests are skipped by default. With the models cached (see [docs/INSTALL.md](docs/INSTALL.md)) run:

```bash
CAMELOT_LIVE_AUDIO_SEPARATOR=1 python -m unittest discover -s tests -p "test_live_audio_separator.py" -v
```

On Windows PowerShell set `$env:CAMELOT_LIVE_AUDIO_SEPARATOR = "1"` first. The live tests run MDX two-stem separation and VR de-reverb on a 5 s synthetic clip. They read the model cache from `CAMELOT_LIVE_MODEL_DIR` or `separator_model_dir`, and skip any test whose model file is missing.

[docs/BENCHMARK.md](docs/BENCHMARK.md) records the double-blind BPM and key tests on the Juesswork acapella control set, including 9 hip-hop and 10 non-hip-hop tracks.

## Portable build

```powershell
.\build_portable.ps1
```

The script installs requirements and PyInstaller, runs the test suite (the build stops on failure), then builds:

- `dist\CamelotMashupEngine\CamelotMashupEngine.exe`: desktop app
- `dist\CamelotMashupCLI\CamelotMashupCLI.exe`: CLI
- `dist\CamelotMashupEngine-win64.zip`: both folders

GitHub Actions runs the tests and builds the Windows zip on push and pull requests via `.github/workflows/build-windows.yml`.

## Project layout

| Path | Content |
|---|---|
| `cli.py` | Unified command line interface, config and doctor dispatch, error handling |
| `config.py` | JSON user configuration, defaults, validation |
| `doctor.py` | Environment checks used by `doctor` |
| `separation.py` | Stem isolation with audio-separator (optional) or Demucs |
| `restoration.py` | Restoration post-isolation path and audio-separator model presets |
| `stem_bounce.py` | Stem selection, per-stem heal/saturation, mixdown sum and WAV/MP3/FLAC/AAC export |
| `post_paths.py` | Shared naming and manifest markers for restoration, saturation and clean paths |
| `workflows.py` | Built-in workflow presets, step engine, validation, CLI workflow commands |
| `workflow_editor.py` | Visual Tkinter workflow builder with draggable nodes and parameter editor |
| `wizard.py` | Interactive CLI walkthrough with option explanations and confirmation |
| `app.py` | Tkinter single-window app with sliders, checkboxes and batch render |
| `camelot_mashup.py` | Engine and `analyze` / `score` / `generate-markers` commands |
| `arrangement.py` | Chord-locked vocal placement and backing/duck assembly |
| `bar_grid.py` | Beat and downbeat extraction, bar-chord matrix, bar-by-bar warp |
| `mix_dsp.py` | Vocal HPF, presence-band ducking, reference mastering |
| `word_alignment.py` | 16th-grid word alignment, taper/slice, metrics |
| `zero_export.py` | Drift DJ Zero export (WAV + ID3, `zero.db`, Rekordbox XML) |
| `whisper_bar_grid.py` | Whisper transcription to bar grid and VOX markers |
| `docs/` | User manual, install guide, config reference, CLI reference, workflow guide, post-path guide, Zero export notes, benchmark |
| `tests/` | Unit, integration and regression tests |

## Limits

- Scoring curves are calibrated to notes, not bit-identical to any original tool.
- Tape variants are approximations.
- `word_alignment.py` expects downbeat (bar start) times. Pass `beats[::4]` when you only have a beat grid.
- Beat tracking can drift on live drums or heavily edited tracks. Check `grid_drift_warning` and `grid_residual_*` in the sidecar and Zero manifest.
- Slow ballads are sensitive to the half-time threshold; adjust `halftime_min_bpm` or `halftime_acf_ratio` if a track is reported at double or half tempo.
- Key detection is strongest on harmonic stems. Vocal-only input scored lower in the control tests; see [docs/BENCHMARK.md](docs/BENCHMARK.md).
- The Zero export follows the public SDK and has not been tested on physical hardware.
- The `separate` and `restore` commands need the optional `audio-separator` package and download its models on first use. Preset model filenames follow audio-separator's model list and live in `restoration.py`; if upstream renames a model, pass `--model` and `--stem` or update the preset table.
- `bounce` sums the selected stems linearly and peak-normalises the result to 0.98; it is a stem mixdown, not a key/tempo-matched mashup. Mixdown AAC export (and MP3 when libsndfile lacks an MP3 writer) requires ffmpeg. Healing a stem in `bounce` loads a restoration model per stem and is slower than a clean bounce.

## Contributing

- Read [AGENT_GUIDE.md](AGENT_GUIDE.md) before making changes.
- Keep docs in the house style: no em dashes, direct prose, step followed by result.
- Run `python run_tests.py` before opening a pull request. Add a regression or integration test for every behaviour change.

## License

MIT. See [LICENSE](LICENSE).
