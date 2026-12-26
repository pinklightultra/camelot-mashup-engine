# Install and Onboarding

This guide takes a new machine from nothing to a rendered mashup and a Drift DJ Zero package.

## Before you start

You need:

- Python 3.10 or newer (3.11 recommended)
- About 2 GB free disk space for the environment and a few songs
- One folder per song with separated stems (`vocals`, `drums`, `bass`, `other`), or `vocals` plus `no_vocals`

Optional extras:

- `audio-separator` (`pip install "audio-separator[cpu]"` or `pip install "audio-separator[gpu]"`) for `separate` and `restore`
- `ffmpeg` on `PATH` for AAC stem-bounce export (`.m4a`) and as the MP3 fallback when libsndfile has no MP3 writer; WAV and FLAC mixdowns do not need it. `separate`, `restore` and `bounce` also reuse a discovered ffmpeg via `FFMPEG_PATH`, `CAMELOT_FFMPEG`, PATH or the standard Jellyfin location, so audio-separator starts even when ffmpeg is not globally on PATH
- `openai-whisper` for `generate-markers`
- `demucs` for the `separate --backend demucs` path. Use a separate virtual environment when you want the CUDA build of PyTorch.

## Windows

1. Install Python 3.11 from python.org and tick "Add python.exe to PATH".
2. Open PowerShell in the folder where you want the project.
3. Clone and create a virtual environment:

```powershell
git clone https://github.com/pinklightultra/camelot-mashup-engine.git
cd camelot-mashup-engine
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, or call `.\.venv\Scripts\python.exe` directly instead of activating.

4. Check the environment:

```powershell
python cli.py doctor
```

Result: required checks print `[OK]`. Optional tools such as Whisper or Demucs may print `[WARN]`; those features stay unavailable but the core pipeline works.

## macOS and Linux

```bash
git clone https://github.com/pinklightultra/camelot-mashup-engine.git
cd camelot-mashup-engine
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python cli.py doctor
```

On Debian or Ubuntu the Tkinter app needs `sudo apt install python3-tk`. `libsndfile` is normally bundled with the `soundfile` wheel; if `soundfile` import fails, install it with `sudo apt install libsndfile1` or `brew install libsndfile`.

## Installing the commands

Inside the activated environment:

```bash
python -m pip install -e .
```

Result: `camelot-mashup`, `camelot-mashup-gui` and `camelot-mashup-zero` are on `PATH`. All examples below also work as `python cli.py <command>` without this step.

## Prepare stems

The engine expects one folder per song:

```
my-stems/
  Artist A - Song One/
    vocals.wav  drums.wav  bass.wav  other.wav
  Artist B - Song Two/
    vocals.wav  drums.wav  bass.wav  other.wav
```

If you start from full songs, isolate stems with audio-separator (optional) or Demucs.

Option A, audio-separator (default backend for `separate`):

```bash
python -m pip install "audio-separator[cpu]"     # CPU
# or: python -m pip install "audio-separator[gpu]"   CUDA
python cli.py separate song.mp3 --output-dir my-stems
python cli.py separate album_folder --output-dir my-stems --preset vocal_balanced
```

Result: `my-stems/<song>/vocals.wav` plus `drums.wav`/`bass.wav`/`other.wav` (or `no_vocals.wav` for a two-stem model), plus `separation.json`. Models download automatically on first use into the audio-separator cache. Set `separator_model_dir` (or `--model-dir`) to keep them in a chosen folder. All restoration presets plus the documented separation models total about 6.9 GB.

Option B, Demucs backend:

```bash
python -m pip install demucs
python cli.py separate song.mp3 --output-dir my-stems --backend demucs
# or use Demucs in another environment:
python cli.py separate song.mp3 --output-dir my-stems --backend demucs --demucs-python C:\path\to\venv\python.exe
```

Result: canonical four-stem song folders under `my-stems/`. If you prefer raw Demucs output, point `analyze` at the folder that holds one subfolder per song (`stems_root/htdemucs`).

You can also use any other stem separator or existing acapella/instrumental files. Rename the files to `vocals`, `drums`, `bass` and `other` inside each song folder. `no_vocals.wav` can replace the three backing stems.

### Optional restoration path

After stems are isolated, `restore` is the cleanup path (denoise or de-reverb). It is separate from saturation, which only runs on rendered mixes. See [POST_PATHS.md](POST_PATHS.md).

```bash
python cli.py restore my-stems --preset dereverb --stems vocals
python cli.py analyze my-stems_RESTORED --no-db --write-sidecars
```

Result: `my-stems_RESTORED/<song>/` with restored vocals and unchanged copied stems, plus `restoration.json`. No saturation DSP is applied in this path.

### Optional stem bounce (mixtape mixdown)

To sum selected stems from one song into a single mixdown:

```bash
python cli.py bounce my-stems/"Artist - Song" --stems vocals,drums --output-dir out/mixdowns
python cli.py bounce full_song.wav --stems vocals,other --format mp3 --output-dir out/mixdowns
```

Result: `out/mixdowns/<name>_MIXDOWN.wav` or `.mp3`, `.flac` or `.m4a` (AAC), plus `mixdown_manifest.json`. Add `--heal vocals=dereverb` or `--saturation drums=warm_cassette` for opt-in per-stem cleanup or saturation; a stem cannot use both. AAC and the MP3 ffmpeg fallback need ffmpeg.

## First run

Guided option: run `python cli.py wizard` for a question-based walkthrough. It first asks which task you want (full walkthrough, isolate stems, analyze, restore, or score/render), then explains each relevant option, shows the command it will run, and prints the output folders. The manual steps below do the same thing.

1. Analyze two songs:

```bash
python cli.py analyze my-stems --no-db --write-sidecars
```

Result: one line per song with BPM, key, sources and downbeat count. A `DRIFT` suffix means the downbeat grid departs from a constant tempo; check the sidecar residuals before relying on beat sync.

2. Score, render and export:

```bash
python cli.py score my-stems --no-db --top 5 --max-stretch-pct 25 \
  --render-dir out/renders --variant clean --zero-export-dir out/zero_export
```

Result: `out/renders/*.wav` for the best pairs and `out/zero_export/` with `zero.db`, `rekordbox.xml`, `manifest.json` and tagged WAVs.

3. Optional desktop app:

```bash
python cli.py gui
```

The window has Browse and Analyze buttons, vocal and instrumental pickers, sliders for max tempo stretch %, vocal ducking and batch top pairs, a stem-mode picker, a clean or saturation post-mix path picker, checkboxes for bar warp, sidecars and Zero export, plus Render mashup, Render top pairs (batch), Open output folder, Workflow builder and Reset options buttons. See [MANUAL.md](MANUAL.md) and [WORKFLOWS.md](WORKFLOWS.md) for the walkthroughs.

Preset workflow example:

```bash
python cli.py workflow list
python cli.py workflow run batch-analyze --input my-stems --output-dir workflow_output
python cli.py workflow editor
```

4. Optional Whisper markers:

```bash
python -m pip install openai-whisper
python cli.py generate-markers my-stems --whisper-model base
```

Result: `<song folder>/<song folder>_vocal_song_labels.txt`. Analysis uses these markers as its bar grid on the next run.

## Portable Windows build

From a normal PowerShell prompt in the repository:

```powershell
.\build_portable.ps1
```

The script installs dependencies and PyInstaller, runs the full test suite, and stops if tests fail. Result: `dist\CamelotMashupEngine\CamelotMashupEngine.exe`, `dist\CamelotMashupCLI\CamelotMashupCLI.exe` and `dist\CamelotMashupEngine-win64.zip`.

## Configuration

Run `python cli.py config show` to see the active options and the config file path. Set persistent defaults with `python cli.py config set KEY VALUE`. See [CONFIGURATION.md](CONFIGURATION.md) for every key. The config path can be moved with the `CAMELOT_MASHUP_CONFIG` environment variable. CLI flags override config values.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `python` is not recognized | Install Python 3.10+ and tick "Add to PATH", or use `py -3.11` on Windows |
| `python cli.py doctor` shows `[FAIL]` for a module | Run `python -m pip install -r requirements.txt` in the active environment |
| Tkinter app does not open | On Linux install `python3-tk`; on other systems use the CLI |
| `error: stems root not found` | Check the path passed to `analyze` or `score` |
| `error: no song folders found` | Each song folder needs `vocals` plus `drums`/`bass`/`other` or `no_vocals` |
| `error: no compatible vocal/instrumental pairs found` | Keys or tempos are incompatible; raise `--max-stretch-pct` or add a closer pair |
| Song shows `DRIFT` | The grid drifts from a constant tempo. Check `grid_residual_median_ms` and `grid_residual_max_ms`; raise the drift thresholds only if you accept the sync error |
| Song is at double or half tempo | Adjust `halftime_min_bpm` or `halftime_acf_ratio`, or supply ID3/folder BPM tags |
| `error: invalid JSON in config file` | Fix the file printed in the error, or run `python cli.py config reset` |
| `error: render file not found` | Pass an existing WAV to `zero-export`; `score --render-dir` writes them |
| `error: analysis JSON has no bpm field` | Run `analyze --write-sidecars` and pass that sidecar, or pass `--bpm` |
| `error: openai-whisper is not installed` | `python -m pip install openai-whisper`, or skip `generate-markers` |
| `error: audio-separator is not installed or cannot be imported` | `python -m pip install "audio-separator[cpu]"` (or `[gpu]`), or install/point `--demucs-python` and use `--backend demucs` |
| `ModuleNotFoundError: No module named 'demucs'` | Demucs is optional and separate from the core requirements; install it or set `--demucs-python` |
| `restore` reports `ERROR ...` or model download failure | Check network access, `--model-dir` cache folder and `--preset`; run `audio-separator --list_models` if installed |
| Restored stems are not used | Point `analyze` and `score` at `<root>_RESTORED`, not the original root |

For anything not listed, run the failing command with `CAMELOT_DEBUG=1` to print the Python traceback. On Windows PowerShell use `$env:CAMELOT_DEBUG = "1"` first.
