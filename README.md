# Camelot Mashup Engine

A local mashup engine: takes Demucs 4-stem song folders (vocal + instrumental),
detects BPM/key/beat grids, scores Camelot-compatible **vocal × instrumental**
pairs, places vocal phrases onto the instrumental with pickup/chord-aware
alignment, and renders mixed mashups. It also exports **Drift DJ Zero**-ready
libraries (`zero.db`, 44.1 kHz WAV, Rekordbox XML).

## Features

- **Stems in:** `<root>/<Artist - Title>/vocals.wav`, `drums.wav`, `bass.wav`,
  `other.wav` (or `no_vocals.wav`). MP3/WAV/FLAC etc. are loaded via librosa.
- **Tempo/key detection:** optional MusicBrainz/AcousticBrainz lookup; otherwise
  ID3 `TBPM`/`TKEY`, folder-name `[NNN BPM] [Key]` hints, drum-stem tempo, and
  vocal-stem key estimation (`pyin` note histogram + chroma cross-vote).
- **Beat grid:** existing `*_vocal_song_labels.txt` marker files are the source
  of truth; otherwise drum-stem beat/downbeat extraction (`bar_grid.py`).
- **Pairing:** Camelot same/adjacent/relative keys or ±1–2 semitone shifted
  tonics; tempo stretch limit configurable (default 6 % CLI, 25 % allowed).
- **Vocal placement (`arrangement.py`):** each vocal phrase keeps its pickup
  offset, is anchored on the target's 16th-note grid and chord-locked within
  ±`search_bars` bars using transposed bar-chord similarity; optional bar-by-bar
  time-stretch (off with `--no-warp`). Vocal is pitch-shifted by plan shift.
- **Mix:** presence-band spectral ducking only on the melodic `other` stem,
  115 Hz zero-phase vocal HPF, +3 dB vocal gain match.
- **Scoring (0–100):** harmonic, rhythm, spectral sub-scores (chroma, key,
  roughness, phase consistency, mask overlap, loudness, DR).
- **Tape effects:** `warm_cassette`, `vintage_reel`, `dusty_drifter`,
  `overdriven_crush`, `vaporwave_slowdown` (approximations).
- **Word/phoneme grid alignment (`word_alignment.py`):** Whisper word
  timestamps → 16th-note grid snapping with ≥0.18-beat gaps, 8 ms Hann taper +
  30 ms release + 0.90 peak normalise (adapted from the Cheney Musical
  word-slice method).
- **Drift DJ Zero export (`zero_export.py`):** 44.1 kHz stereo WAV with ID3
  tags (TBPM/TKEY), Zero `zero.db` (SDK schema: song/audio/catalog/performance/
  curation/cuepoints/playlist), Rekordbox XML, manifest. See
  [`docs/ZERO_EXPORT.md`](docs/ZERO_EXPORT.md).

## Install

```bash
python -m pip install -r requirements.txt
```

Optional: `openai-whisper` (CUDA) for `generate-markers`.

## Use

### Portable desktop app

```bash
python app.py
```

Pick a stems folder → **Analyze** → select vocal and instrumental songs →
**Render mashup** (optionally exports the Zero package automatically).

### CLI

```bash
# analyze songs (write .analysis.json sidecars)
python camelot_mashup.py analyze <stems-root> --no-db --write-sidecars

# score & render pairs (clean mix + optional Zero export)
python camelot_mashup.py score <stems-root> \
  --max-stretch-pct 25 --no-db --no-warp \
  --render-dir out --variant warm_cassette --top 10 \
  --zero-export-dir out/zero_export

# standalone Zero export of a rendered WAV
python zero_export.py --render mix.wav --analysis inst.analysis.json \
  --outdir out/zero_export --title "A x B" --artist "A x B" \
  --id3-source original_track.mp3

# generate Whisper bar/VOX markers (optional, needs openai-whisper)
python camelot_mashup.py generate-markers <stems-root> --whisper-model base
```

`--stem-mode`: `vocal_on_inst` (default), `vocal_plus_drums`, `drum_swap`,
`auto`. `--no-duck` disables spectral ducking. `--no-warp` disables bar-by-bar
time-stretch (recommended when warp causes audible artefacts).

## Portable build

```powershell
.\build_portable.ps1
```

Produces `dist\CamelotMashupEngine\CamelotMashupEngine.exe` and
`dist\CamelotMashupEngine-win64.zip`. Requires PyInstaller (installed by the
script). GitHub Actions workflow `.github/workflows/build-windows.yml` runs
tests and builds/uploads this zip on push.

## Tests

```bash
python -m unittest discover -s tests -v
```

The suite covers drum tempo, vocal key, markers, pairing rules, scoring,
chord-locked placement, spectral ducking, tape renders, word alignment, and
Zero export (WAV format, ID3, beatgrid math, zero.db schema, Rekordbox XML).

## Files

| File | Purpose |
|------|---------|
| `camelot_mashup.py` | Engine + CLI (`analyze` / `score` / `generate-markers`) |
| `arrangement.py` | Chord-locked vocal placement + backing/duck assembly |
| `bar_grid.py` | Beat/downbeat extraction, bar-chord matrix, bar-by-bar warp |
| `mix_dsp.py` | Vocal HPF, presence-band ducking, reference mastering |
| `word_alignment.py` | 16th-grid word alignment, taper/slice, metrics |
| `zero_export.py` | Drift DJ Zero export (WAV + ID3, zero.db, Rekordbox XML) |
| `whisper_bar_grid.py` | Whisper transcription → bar grid + VOX markers |
| `app.py` | Tkinter portable desktop app |
| `docs/ZERO_EXPORT.md` | Zero SDK format notes and export instructions |
| `tests/` | Unit + integration tests |

## Caveats

- Pair scoring curves are calibrated from the original notes, not bit-identical.
- Tape variants are DSP approximations.
- Word alignment module expects **downbeat (bar-start)** times for its 16th
  grid; pass `beats[::4]` if you only have a beat grid.
- Zero export targets the public SDK; verify paths on hardware (`/media/usb0`
  mount assumption, Developer → Install Library flow).

## License

MIT — see [LICENSE](LICENSE).
