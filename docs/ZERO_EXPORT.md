# Drift DJ Zero Export

The engine can turn a rendered mashup into files for the **Drift DJ Zero**
(`https://driftdj.com`, firmware/SDK: `https://github.com/drift-dj/zero-sdk`).

## What Zero expects (from the SDK)

- **Audio pipeline:** 44.1 kHz, 32-bit float; library formats: mp3, wav, aif/aiff,
  flac, aac, m4a, ogg (`zdj_fs_path_is_audio_filename`).
- **Beat grid:** single constant BPM + start sample
  (`Performance_Data_Entity.bpm`, `has_beat_grid`, `beat_grid_start_sample`).
  Math from `zdj_signal_math.c` / `zdj_decode_addr.c`:
  - `bars_per_minute = bpm / 4.0` (firmware assumes 4/4)
  - `samples_per_bar = sample_rate * 60.0 / bars_per_minute`
  - beat-grid coordinate in **bars**; a quarter note is `0.25` bars.
- **Key:** `Performance_Data_Entity.key` is the `zdj_library_key_t` enum int.
  Camelot codes map directly (e.g. `6A` -> 24, `1A` -> 4, `4B` -> 3, `1B` -> 5).
  Zero also accepts Camelot strings in ID3 `TKEY` (`zdj_library_get_key_for_id3`).
- **ID3 data source:** `ZDJ_LIBRARY_DATA_SOURCE_ID3 = "id3"`; TBPM / TKEY tags
  are recognised as BPM / key.
- **Library DB:** `/media/internal/library/v1/zero.db` (SQLite). Tables are
  created by `zdj_library_create_db_tables()` in `src/library/zdj_library.c`.
  Developer panel → "Install Library" copies a selected `zero.db` plus sibling
  `playback_waveform/` and `thumb_waveform/` directories to the library folder
  and reboots. It does **not** copy audio files: `Audio_Data_Entity.filepath`
  must be a path that already exists on the device.
- **External library import:** Rekordbox XML (`DJ_PLAYLISTS` root with `PRODUCT`
  and `COLLECTION` children; `zdj_fs_path_is_rb_xml_library` check).

## What `zero_export.py` produces

Running `python zero_export.py ...` (or the app's Zero export, or
`camelot_mashup.py score --zero-export-dir OUT`) writes:

| File | Purpose |
|------|---------|
| `<name>.wav` | 44.1 kHz **stereo PCM_16** WAV; ID3 tags written: TIT2/TPE1/TALB/TCON/TBPM/TKEY/TDRC/COMM |
| `zero.db` | Zero library v1 SQLite matching the SDK schema: song/audio/catalog/performance/curation rows + cuepoints + playlist + link tables + `Menu_Query` |
| `rekordbox.xml` | Rekordbox-style XML (TRACK with AverageBpm, Tonality, Location, `TEMPO`, `POSITION_MARK` cuepoints, PLAYLISTS) |
| `manifest.json` | All exported metadata (bpm, key enum, grid start, cuepoints, checksum, device path) |

BPM/key precedence in export:
1. explicit override (`--bpm`, `--camelot`)
2. ID3 `TBPM` / `TKEY` (from analysis: `id3_bpm` / `id3_key`, or `--id3-source FILE`)
3. fitted BPM from downbeats; analysis key

`grid_residual_median_ms` / `grid_residual_max_ms` in the manifest report how
well the detected downbeats fit the chosen constant-BPM grid. If a track drifts
(live drums etc.) this will be large; a tight grid needs a steady-tempo source.

## Getting it onto the Zero

1. Copy the exported WAV file(s) onto a USB drive in the folder used as
   `--device-music-dir` (default `/media/usb0/ZeroMashups`).
2. Copy `zero.db` + the export folder onto the same USB drive.
3. On the Zero: Developer panel → **Install Library**, select `zero.db`.
   The device copies it to `/media/internal/library/v1/zero.db`, copies any
   `playback_waveform/` and `thumb_waveform/` dirs if present, and reboots.
4. Alternatively use the Rekordbox XML through the device's external-library
   import.

> Paths `filepath = /media/usb0/ZeroMashups/<file>.wav` assume the USB stick is
> mounted at `/media/usb0` (as in `zdj_usb_device_db.c`). If your device mounts
> it elsewhere, pass `--device-music-dir` / `--zero-device-music-dir` to match.
> This export was developed against the public SDK; it has not been run on
> physical Zero hardware here.

## ID3 tags

The analysis step (`camelot_mashup.analyze_song`) reads ID3 `TBPM` and `TKEY`
from the stem files first, then falls back to `[NNN BPM] [Key]` folder-name
tags, then to drum-stem tempo / vocal-key detection. `TKEY` accepts Camelot
codes (`6A`) or musical names (`Gm`, `F#m`, `Abmin`, ...).

The exported WAV gets the same tags so Zero's ID3 data source can read them.

## Cuepoints

Default export cuepoints: `Bar 1` at the first downbeat sample and `Cue 1` at
sample 0. They are stored in `Cuepoint_Entity` (sample, is_loop, loop_len).
