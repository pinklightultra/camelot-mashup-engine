# Configuration Reference

Persistent options are stored in a JSON file. Defaults apply when the file does not exist.

## File location

| Priority | Path |
|---|---|
| 1 | `CAMELOT_MASHUP_CONFIG` environment variable when set |
| 2 | `~/.camelot_mashup/config.json` |

On Windows, `~` is your user folder, so the default is `C:\Users\<name>\.camelot_mashup\config.json`.

The file is read on every analysis run. Edits apply to the next command or app action without restarting.

## Managing options

```bash
python cli.py config show
python cli.py config get key_triad_weight
python cli.py config set key_triad_weight 0.35
python cli.py config set resolve_relative_triad false
python cli.py config set default_variant vintage_reel
python cli.py config reset
```

- `set` validates the key and value, writes the file atomically and prints the stored value.
- `reset` deletes the file and returns to defaults.
- Invalid keys, out-of-range numbers, unknown choices and malformed JSON print `error: ...` and exit with code 2.
- CLI flags override config values for that run. For example `--max-stretch-pct 25` beats `max_stretch_pct`.
- `python cli.py doctor` reports an invalid config file as `[FAIL] config`.

Example config file:

```json
{
  "key_triad_weight": 0.35,
  "resolve_relative_triad": true,
  "halftime_min_bpm": 135.0,
  "halftime_acf_ratio": 0.7,
  "grid_drift_warn_median_ms": 40.0,
  "grid_drift_warn_max_ms": 300.0,
  "max_stretch_pct": 10.0,
  "duck_db": 3.0,
  "default_variant": "clean",
  "zero_device_music_dir": "/media/usb0/ZeroMashups",
  "zero_playlist": "Zero Mashups",
  "whisper_model": "base"
}
```

## Options

### Key detection

| Key | Type | Default | Range or choices | Effect |
|---|---|---|---|---|
| `key_triad_weight` | float | `0.2` | 0 to 1 | Share of the sine-wave triad score in the blended key. `0` uses chroma profiles only. `1` uses triad probes only. |
| `resolve_relative_triad` | bool | `true` | true or false | When the blended top two are a relative major/minor pair, use the triad key if it picks one of the pair. |

Measured on the 28-track control set: chroma only gave 8/28 exact and 23/28 compatible; the default blend with the relative rule gave 14/28 exact and 23/28 compatible; triad only gave 14/28 exact and 19/28 compatible. See [BENCHMARK.md](BENCHMARK.md).

### Tempo and beat grid

| Key | Type | Default | Range | Effect |
|---|---|---|---|---|
| `halftime_min_bpm` | float | `135` | 60 to 240 | Estimates at or above this tempo are checked for half-time. |
| `halftime_acf_ratio` | float | `0.7` | 0 to 2 | Halve the tempo when onset autocorrelation at two beats divided by one beat is below this value. |
| `grid_drift_warn_median_ms` | float | `30` | 0 to 5000 | Set `grid_drift_warning` when the median downbeat residual exceeds this. |
| `grid_drift_warn_max_ms` | float | `250` | 0 to 20000 | Set `grid_drift_warning` when the maximum residual exceeds this. |

Both drift keys apply to `analyze_song` sidecars and the Zero manifest. Both `score` and zero-export print `DRIFT` when the flag is true.

### Scoring and rendering defaults

| Key | Type | Default | Range or choices | Effect |
|---|---|---|---|---|
| `max_stretch_pct` | float | `6.0` | 0 to 100 | Default `--max-stretch-pct` for `score`. |
| `duck_db` | float | `2.8` | 0 to 24 | Default `--duck-db` for `score`. |
| `default_variant` | choice | `clean` | `clean`, `warm_cassette`, `vintage_reel`, `dusty_drifter`, `overdriven_crush`, `vaporwave_slowdown` | Default post-mix path for `score`. `clean` keeps tape distortion off; tape variants are opt-in. |
| `zero_device_music_dir` | string | `/media/usb0/ZeroMashups` | any path | Device folder stored in `zero.db` filepath and manifest. |
| `zero_playlist` | string | `Zero Mashups` | any name | Playlist name for Zero export and Rekordbox XML. |
| `whisper_model` | choice | `base` | `tiny`, `base`, `small` | Default Whisper model for `generate-markers`. |

### Stem isolation and post-isolation audio paths

| Key | Type | Default | Range or choices | Effect |
|---|---|---|---|---|
| `separation_backend` | choice | `audio-separator` | `audio-separator`, `demucs` | Default backend for `separate`. |
| `separation_model` | string | `htdemucs.yaml` | any model filename or Demucs model name | Model used when `--preset` is empty. |
| `separation_preset` | string | empty | any audio-separator ensemble preset, for example `vocal_balanced` | Preset passed to audio-separator `separate`; overrides `separation_model`. |
| `separator_model_dir` | string | empty | any folder | Shared audio-separator model cache folder. Empty uses audio-separator's default. |
| `separation_output_dir` | string | `separated_stems` | any folder | Default output root for `separate`. |
| `restoration_preset` | choice | `dereverb` | `denoise`, `denoise_aggressive`, `dereverb`, `dereverb_light`, `dereverb_echo`, `dereverb_vr` | Default restoration preset for `restore`. See [POST_PATHS.md](POST_PATHS.md). |
| `restoration_stems` | string | `vocals` | comma list of `vocals`, `no_vocals`, `drums`, `bass`, `other`, or `all` | Default stems restored by `restore`. |

Restoration is the post-isolation cleanup path and writes `<root>_RESTORED` plus `restoration.json`. Saturation is the post-mix creative path and is controlled by `default_variant` with `_SATURATION_<variant>.wav` files. The two paths never run together automatically.

## Python API

The engine also accepts explicit arguments that override config for one call:

```python
import camelot_mashup as cm
analysis = cm.analyze_song(song, use_db=False, triad_weight=0.2, resolve_relative=True)
```

`cm.analyze_song` reads `key_triad_weight` and `resolve_relative_triad` from config only when the arguments are omitted. `cm.grid_drift_warning` and `zero_export` read the drift thresholds from config on each call.
