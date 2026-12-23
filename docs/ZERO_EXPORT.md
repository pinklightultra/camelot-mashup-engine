# Drift DJ Zero Export

`zero_export.py` turns a rendered mashup into a library package for the Drift DJ Zero (device: https://driftdj.com, SDK: https://github.com/drift-dj/zero-sdk).

## SDK facts the export follows

- Audio pipeline: 44.1 kHz, 32-bit float internally. Library formats: mp3, wav, aif/aiff, flac, aac, m4a, ogg (`zdj_fs_path_is_audio_filename`).
- Beat grid: one constant BPM plus a start sample (`Performance_Data_Entity.bpm`, `has_beat_grid`, `beat_grid_start_sample`).
  - `bars_per_minute = bpm / 4.0` (firmware assumes 4/4)
  - `samples_per_bar = sample_rate * 60.0 / bars_per_minute`
  - Grid coordinates are in bars. A quarter note is `0.25` bars.
  - Source: `zdj_signal_math.c`, `zdj_decode_addr.c`.
- Key: `Performance_Data_Entity.key` stores the `zdj_library_key_t` enum int. Camelot codes map directly: `6A` = 24, `1A` = 4, `4B` = 3, `1B` = 5. Zero's ID3 parser (`zdj_library_get_key_for_id3`) accepts Camelot codes in `TKEY`.
- ID3 data source: `ZDJ_LIBRARY_DATA_SOURCE_ID3 = "id3"`. `TBPM` and `TKEY` are read as BPM and key.
- Library DB: `/media/internal/library/v1/zero.db` (SQLite). Tables are created by `zdj_library_create_db_tables()` in `src/library/zdj_library.c`.
- Developer panel install: "Install Library" copies a selected `zero.db` plus sibling `playback_waveform/` and `thumb_waveform/` directories to the library folder, then reboots. Audio files are not copied. `Audio_Data_Entity.filepath` must already exist on the device.
- External library import: Rekordbox XML with `DJ_PLAYLISTS` root and `PRODUCT` and `COLLECTION` children (`zdj_fs_path_is_rb_xml_library`).

## Files written

| File | Content |
|---|---|
| `<name>.wav` | 44.1 kHz stereo PCM_16 WAV with ID3 tags `TIT2`, `TPE1`, `TALB`, `TCON`, `TBPM`, `TKEY`, `TDRC`, `COMM` |
| `zero.db` | Zero library v1 SQLite using the SDK schema: song, audio, catalog, performance, curation, cuepoints, playlist, link tables, `Menu_Query` |
| `rekordbox.xml` | Rekordbox-style XML: `TRACK` attributes `AverageBpm`, `Tonality`, `Location`; `TEMPO` child; `POSITION_MARK` cuepoints; `PLAYLISTS` |
| `manifest.json` | BPM, `bpm_source`, key enum, grid start sample, residuals, `grid_drift_warning`, cuepoints, checksum, device path |

## Commands

From the repository root:

```bash
# Standalone export
python cli.py zero-export \
  --render mix.wav --analysis inst.analysis.json \
  --outdir out/zero_export \
  --title "Plan B x Good Girl" --artist "Migos & Young Thug x oldsoul" \
  --album "Zero Mashups" --year 2026 \
  --id3-source "Good Girl (Instrumental).mp3"
```

`--id3-source` reads `TBPM` and `TKEY` from a track file and overrides the analysis BPM and key. The mix audio is not modified.

Export during scoring:

```bash
python cli.py score <stems-root> --no-db --no-warp \
  --zero-export-dir out/zero_export \
  --zero-device-music-dir /media/usb0/ZeroMashups
```

The desktop app exports too. Tick "Export Drift DJ Zero package" before clicking **Render mashup**.

## BPM and key selection

Precedence for BPM and key in the exported package:

1. Explicit `--bpm` or `--camelot`.
2. ID3 `TBPM` or `TKEY` from `--id3-source` or the analysis sidecar (`id3_bpm`, `id3_key`).
3. Downbeat linear fit for BPM, analysis key for key.

`manifest.json` reports `bpm_source`, `grid_residual_median_ms`, `grid_residual_max_ms` and `grid_drift_warning` against the chosen constant BPM. Large residuals mean the detected downbeats do not follow one constant grid, so Zero's beat sync will drift on that track. `grid_drift_warning` is true when the median residual exceeds 30 ms or the maximum exceeds 250 ms. Check the manifest before a set.

## Install on the device

1. Copy the exported WAV files to a USB drive under the folder passed as `--device-music-dir` (default `/media/usb0/ZeroMashups`). The files exist at `/media/usb0/ZeroMashups/<name>.wav`.
2. Copy `zero.db` and any sibling waveform folders to the USB drive. The file `zero.db` is at the USB root or in the export folder.
3. On the Zero, open Developer panel → **Install Library** and select `zero.db`. The device copies it to `/media/internal/library/v1/zero.db`, copies `playback_waveform/` and `thumb_waveform/` if present, and reboots.
4. Alternative: import `rekordbox.xml` through the device's external-library import.

## Device path assumption

`Audio_Data_Entity.filepath` defaults to `/media/usb0/ZeroMashups/<file>.wav`. This assumes the USB stick mounts at `/media/usb0` (as in `zdj_usb_device_db.c`). If the device mounts it elsewhere, pass `--device-music-dir` or `--zero-device-music-dir` with the actual mount path.

The export was built against the public SDK. It has not been run on physical Zero hardware in this repository.

## ID3 handling

`camelot_mashup.analyze_song` reads `TBPM` and `TKEY` from the stem files first. If both are missing it falls back to `[NNN BPM] [Key]` folder-name tags, then to grid-fitted drum-stem tempo and harmonic key estimation (with vocal-key fallback). `TKEY` accepts Camelot codes (`6A`) and musical names (`Gm`, `F#m`, `Abmin`).

`zero_export.py` writes the same tags into the exported WAV.

## Cuepoints

Default cuepoints: `Bar 1` at the first downbeat sample and `Cue 1` at sample 0. Both are stored in `Cuepoint_Entity` with `sample`, `is_loop`, and `loop_len`.
