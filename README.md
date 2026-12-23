# Camelot Mashup Engine

Combines a vocal stem with a separate instrumental by Camelot key and tempo compatibility. It detects BPM, key, beat grid and vocal phrases, places vocal phrases on the instrumental's beat grid, renders the mix, and exports Drift DJ Zero libraries.

## Requirements

- Python 3.10 or newer
- One folder per song with Demucs stems:

```
<root>/<Artist - Title>/
    vocals.wav  drums.wav  bass.wav  other.wav
```

`no_vocals.wav` works in place of `drums.wav` + `bass.wav` + `other.wav`. Any format `librosa` can load works (WAV, MP3, FLAC).
- Optional: `openai-whisper` for `generate-markers`.
- Optional: `mutagen` for reading and writing ID3 `TBPM` / `TKEY` tags (included in `requirements.txt`).

## Install

```bash
git clone https://github.com/pinklightultra/camelot-mashup-engine.git
cd camelot-mashup-engine
python -m pip install -r requirements.txt
```

Install the console entry points (optional):

```bash
python -m pip install -e .
```

`camelot-mashup` then runs `cli.py`, `camelot-mashup-gui` runs `app.py`, and `camelot-mashup-zero` runs `zero_export.py`.

## Quick start

### Desktop app

Run:

```bash
python app.py
```

1. Click **Browse…** next to Stems folder and select the folder that holds one subfolder per song. Click **Analyze**. The song list fills with BPM, key and source columns.
2. Pick a vocal song and an instrumental song from the drop-downs.
3. Set Max stretch %, Duck dB, Stem mode, No bar warp, Tape variant, and whether to export a Drift DJ Zero package.
4. Click **Render mashup**. Progress and results print in the log panel.

### CLI

`cli.py` wraps every command. After `pip install -e .` the same commands work as `camelot-mashup`.

```bash
# Analyze stems (write .analysis.json sidecars for reuse)
python cli.py analyze <stems-root> --no-db --write-sidecars

# Score compatible pairs and render mixes
python cli.py score <stems-root> \
  --max-stretch-pct 25 --no-db --no-warp \
  --render-dir out --variant warm_cassette --top 10 \
  --zero-export-dir out/zero_export

# Export one existing render for Drift DJ Zero
python cli.py zero-export --render mix.wav --analysis inst.analysis.json \
  --outdir out/zero_export --title "A x B" --artist "A x B"

# Generate Whisper bar and VOX markers (needs openai-whisper)
python cli.py generate-markers <stems-root> --whisper-model base

# Launch the desktop app
python cli.py gui
```

`python cli.py <command> --help` prints the options for that command. [docs/CLI.md](docs/CLI.md) lists every flag and example.

## Stems layout

Each song is a folder named `Artist - Title`:

```
<stems-root>/
  Artist A - Song One/
    vocals.wav  drums.wav  bass.wav  other.wav
  Artist B - Song Two/
    vocals.wav  drums.wav  bass.wav  other.wav
```

A song folder needs `vocals` plus either `no_vocals` or `other`. `--stem-mode` selects which stems form the backing:

| Mode | Backing |
|---|---|
| `vocal_on_inst` (default) | instrumental song's `drums` + `bass` + `other` |
| `vocal_plus_drums` | instrumental's `bass` + `other`, plus warped drums from the vocal song |
| `drum_swap` | instrumental's `bass` + `other` + its own vocal, plus warped drums from the vocal song |
| `auto` | falls back to `vocal_on_inst` |

## How analysis works

BPM and key come from the first available source:

1. MusicBrainz / AcousticBrainz, when `--no-db` is not set and artist/title match.
2. ID3 `TBPM` and `TKEY` on the stem files. `TKEY` accepts Camelot codes (`6A`) or musical names (`Gm`, `F#m`, `Abmin`).
3. Folder-name tags: `[152 BPM]` and `[G#m 1A]`.
4. Drum-stem tempo detection, fitted to the downbeat grid, and harmonic key estimation from the `other` and `bass` stems. Constant sine-wave probes for all 12 major and 12 minor triads score 1.5 s blocks of the harmonic chroma; the sine-triad key scores are z-scored and blended at 20% with the chroma profile correlations (80%). When the blended top two are a relative major/minor pair, the triad key resolves them if it picks one of the pair. The analysis also stores the pure triad result (`triad_key`), the best major and minor scale candidates (`key_major`, `key_minor`), the top triads (`major_triads`, `minor_triads`) and `key_candidates`. The vocal-stem pyin histogram plus chroma cross-vote is the fallback when harmonic confidence is low.

Beat grid:

- `*_vocal_song_labels.txt` markers win when present.
- Otherwise the grid comes from the drum stem: beat tracking plus kick/snare/chord-flux scoring for the downbeat phase. `extract_beat_grid` uses the drum tempo as its hint when none is passed.
- Fast tempo estimates (135 BPM or above) are checked for half-time. If the two-beat onset autocorrelation is below 0.70 of the one-beat value, the tempo is halved (for example a 76 BPM ballad tracked at 152 BPM). For hints below 90 BPM the beat tracker runs at double tempo, decimates the beats and keeps the parity with the stronger downbeat phase score.
- `bpm` in the analysis matches `grid_bpm`, the constant tempo fitted to the downbeat times. `grid_residual_median_ms` and `grid_residual_max_ms` report how far the downbeats drift from that constant grid. `grid_drift_warning` is true when the median residual exceeds 30 ms or the maximum exceeds 250 ms; `cli.py analyze` prints `DRIFT` for those songs and the Zero manifest stores the same flag.

Vocal segments use RMS activity first, with pyin voiced frames as a fallback when RMS finds nothing.

## Placement, mix and scoring

- Each vocal phrase keeps its pickup offset relative to its source downbeat, snaps to the target 16th-note grid, and searches ±`search_bars` target bars for the best transposed bar-chord match.
- The vocal is pitch-shifted by the plan's `shift_semitones`.
- `--no-warp` disables bar-by-bar time stretching. Large stretches with warp can add audible artefacts.
- Ducking attenuates only the melodic `other` stem in 300-3500 Hz while the vocal is active. The vocal gets a 115 Hz zero-phase high-pass and is gain-matched to about +3 dB over the backing in active regions.
- Total score is 0-100: harmonic (chroma, key clarity, roughness), rhythm (phase consistency, stretch), spectral (mask overlap, loudness balance, dynamic range). Output includes `chord_prog_sim`, `placement_mode`, `backing_mode`, `voc_minus_inst_dB`.
- Tape variants (`warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown`) are DSP approximations.

## Drift DJ Zero export

`zero_export.py` writes a package for the Drift DJ Zero (`drift-dj/zero-sdk`):

- `<name>.wav`: 44.1 kHz stereo PCM_16 with ID3 `TBPM`, `TKEY`, `TIT2`, `TPE1`, `TALB`, `TCON`, `TDRC`, `COMM`.
- `zero.db`: SQLite library using the SDK schema: song, audio, catalog, performance, curation, cuepoints, playlist, link tables, `Menu_Query`.
- `rekordbox.xml`: Rekordbox-style XML with `TRACK`, `TEMPO`, `POSITION_MARK` cuepoints and a playlist.
- `manifest.json`: BPM, key enum, grid start sample, cuepoints, checksum, device path.

BPM and key precedence: explicit flags, then ID3 `TBPM` / `TKEY`, then downbeat linear fit and analysis key. `grid_residual_median_ms` and `grid_residual_max_ms` in the manifest show how well the detected downbeats match the constant-BPM grid. Large residuals mean beat sync will drift.

[docs/ZERO_EXPORT.md](docs/ZERO_EXPORT.md) lists the SDK field mapping and device install steps.

## Portable build

```powershell
.\build_portable.ps1
```

The script installs requirements and PyInstaller, runs the test suite (the build stops on failure), then builds:

- `dist\CamelotMashupEngine\CamelotMashupEngine.exe`: desktop app
- `dist\CamelotMashupCLI\CamelotMashupCLI.exe`: CLI
- `dist\CamelotMashupEngine-win64.zip`: both folders

GitHub Actions runs the test suite and builds the Windows zip on push and pull requests via `.github/workflows/build-windows.yml`. Launch manual runs from the Actions tab.

## Tests

Run all tests:

```bash
python run_tests.py
```

or:

```bash
python -m unittest discover -s tests -v
```

The suite covers drum tempo, vocal key, marker parsing, pairing rules, scoring, chord-locked placement, spectral ducking, tape renders, word alignment, Zero export format, ID3 handling, beat-grid math, `zero.db` schema, and Rekordbox XML.

[docs/BENCHMARK.md](docs/BENCHMARK.md) records the double-blind BPM and key test on the Juesswork acapella control set.

## Project layout

| Path | Content |
|---|---|
| `cli.py` | Unified command line interface |
| `app.py` | Tkinter desktop app |
| `camelot_mashup.py` | Engine and `analyze` / `score` / `generate-markers` commands |
| `arrangement.py` | Chord-locked vocal placement and backing/duck assembly |
| `bar_grid.py` | Beat/downbeat extraction, bar-chord matrix, bar-by-bar warp |
| `mix_dsp.py` | Vocal HPF, presence-band ducking, reference mastering |
| `word_alignment.py` | 16th-grid word alignment, taper/slice, metrics |
| `zero_export.py` | Drift DJ Zero export (WAV + ID3, `zero.db`, Rekordbox XML) |
| `whisper_bar_grid.py` | Whisper transcription to bar grid and VOX markers |
| `docs/` | CLI reference, Zero export notes, CI workflow template |
| `tests/` | Unit and integration tests |

## Limits

- Scoring curves are calibrated to the original notes, not bit-identical.
- Tape variants are approximations.
- `word_alignment.py` expects downbeat (bar start) times. Pass `beats[::4]` when you only have a beat grid.
- Beat tracking can drift on live drums. Check `grid_residual_*` in the Zero manifest.
- The Zero export follows the public SDK and has not been tested on physical hardware. The default `/media/usb0/ZeroMashups` device path is configurable.

## License

MIT. See [LICENSE](LICENSE).
