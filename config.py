"""User configuration for Camelot Mashup Engine.

The config file is JSON. Its path is `CAMELOT_MASHUP_CONFIG` when that
environment variable is set, otherwise `~/.camelot_mashup/config.json`.
Missing files use the defaults below. Unknown keys and invalid values raise
`ConfigError` with the file path and the valid range or choices.

The engine reads these values on each analysis run, so edits apply without
restarting a shell. CLI flags always override config values.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

ENV_CONFIG_PATH = "CAMELOT_MASHUP_CONFIG"

# Keep choices in sync with TAPE_VARIANTS in camelot_mashup.py.
TAPE_CHOICES = ["warm_cassette", "vintage_reel", "dusty_drifter",
                "overdriven_crush", "vaporwave_slowdown", "clean"]

# Keep choices in sync with RESTORATION_PRESETS in restoration.py.
RESTORATION_CHOICES = ["denoise", "denoise_aggressive", "dereverb",
                       "dereverb_light", "dereverb_echo", "dereverb_vr"]
RESTORATION_STEMS = ["vocals", "no_vocals", "drums", "bass", "other"]

SCHEMA = {
    "key_triad_weight": {
        "type": "float", "min": 0.0, "max": 1.0, "default": 0.2,
        "help": "Share of the sine-wave triad key score in the blended key (0 = chroma only, 1 = triad only).",
    },
    "resolve_relative_triad": {
        "type": "bool", "default": True,
        "help": "Use the triad key to break relative major/minor ties in the blended key.",
    },
    "halftime_min_bpm": {
        "type": "float", "min": 60.0, "max": 240.0, "default": 135.0,
        "help": "Tempo estimates at or above this value are checked for half-time.",
    },
    "halftime_acf_ratio": {
        "type": "float", "min": 0.0, "max": 2.0, "default": 0.70,
        "help": "Halve the tempo when two-beat onset autocorrelation divided by one-beat is below this.",
    },
    "grid_drift_warn_median_ms": {
        "type": "float", "min": 0.0, "max": 5000.0, "default": 30.0,
        "help": "Set grid_drift_warning when the median downbeat residual exceeds this many milliseconds.",
    },
    "grid_drift_warn_max_ms": {
        "type": "float", "min": 0.0, "max": 20000.0, "default": 250.0,
        "help": "Set grid_drift_warning when the maximum downbeat residual exceeds this many milliseconds.",
    },
    "max_stretch_pct": {
        "type": "float", "min": 0.0, "max": 100.0, "default": 6.0,
        "help": "Default --max-stretch-pct for score.",
    },
    "duck_db": {
        "type": "float", "min": 0.0, "max": 24.0, "default": 2.8,
        "help": "Default --duck-db for score.",
    },
    "default_variant": {
        "type": "choice", "choices": list(TAPE_CHOICES), "default": "clean",
        "help": "Default post-mix path for score. clean = no saturation; tape variants are opt-in.",
    },
    "zero_device_music_dir": {
        "type": "str", "default": "/media/usb0/ZeroMashups",
        "help": "Default device folder stored in zero.db filepath.",
    },
    "zero_playlist": {
        "type": "str", "default": "Zero Mashups",
        "help": "Default playlist name for Zero export and Rekordbox XML.",
    },
    "whisper_model": {
        "type": "choice", "choices": ["tiny", "base", "small"], "default": "base",
        "help": "Default Whisper model for generate-markers.",
    },
    "separation_backend": {
        "type": "choice", "choices": ["audio-separator", "demucs"], "default": "audio-separator",
        "help": "Default stem isolation backend for separate.",
    },
    "separation_model": {
        "type": "str", "default": "htdemucs.yaml",
        "help": "audio-separator model filename (or Demucs model name) used by separate.",
    },
    "separation_preset": {
        "type": "str", "default": "",
        "help": "Optional audio-separator ensemble preset for separate (empty = use separation_model).",
    },
    "separator_model_dir": {
        "type": "str", "default": "",
        "help": "Shared audio-separator model cache folder (empty = audio-separator default).",
    },
    "separation_output_dir": {
        "type": "str", "default": "separated_stems",
        "help": "Default output root for separate.",
    },
    "restoration_preset": {
        "type": "choice", "choices": list(RESTORATION_CHOICES), "default": "dereverb",
        "help": "Default restoration model preset for restore.",
    },
    "restoration_stems": {
        "type": "str", "default": "vocals",
        "help": "Comma-separated stem names restored by default (vocals,no_vocals,drums,bass,other).",
    },
}

DEFAULTS = {k: v["default"] for k, v in SCHEMA.items()}


class ConfigError(ValueError):
    """Invalid config file, key or value."""


def config_path() -> Path:
    env = os.environ.get(ENV_CONFIG_PATH)
    if env:
        return Path(env).expanduser()
    return Path.home() / ".camelot_mashup" / "config.json"


def _coerce(key: str, value):
    if key not in SCHEMA:
        valid = ", ".join(sorted(SCHEMA))
        raise ConfigError(f"unknown config key {key!r}; valid keys: {valid}")
    spec = SCHEMA[key]
    kind = spec["type"]
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            v = value.strip().lower()
            if v in ("1", "true", "yes", "on"):
                return True
            if v in ("0", "false", "no", "off"):
                return False
        raise ConfigError(f"{key} must be true or false, got {value!r}")
    if kind == "float":
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise ConfigError(f"{key} must be a number, got {value!r}")
        if not math.isfinite(v):
            raise ConfigError(f"{key} must be a finite number, got {value!r}")
        if "min" in spec and v < spec["min"]:
            raise ConfigError(f"{key} must be >= {spec['min']}, got {v}")
        if "max" in spec and v > spec["max"]:
            raise ConfigError(f"{key} must be <= {spec['max']}, got {v}")
        return v
    if kind == "choice":
        v = str(value)
        if v not in spec["choices"]:
            raise ConfigError(f"{key} must be one of {spec['choices']}, got {v!r}")
        return v
    return str(value)


def load_config() -> dict:
    """Return defaults merged with the user config file."""
    cfg = dict(DEFAULTS)
    path = config_path()
    if not path.exists():
        return cfg
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read config file {path}: {e}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ConfigError(f"invalid JSON in config file {path}: {e}")
    if not isinstance(data, dict):
        raise ConfigError(f"config file {path} must contain a JSON object")
    for key, value in data.items():
        try:
            cfg[key] = _coerce(key, value)
        except ConfigError as e:
            raise ConfigError(f"{path}: {e}")
    return cfg


def get(key: str):
    """Return one configured value."""
    if key not in SCHEMA:
        valid = ", ".join(sorted(SCHEMA))
        raise ConfigError(f"unknown config key {key!r}; valid keys: {valid}")
    return load_config()[key]


def set_values(updates: dict) -> tuple[Path, dict]:
    """Validate updates, merge into the user config file and return (path, cfg)."""
    path = config_path()
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise ConfigError(f"cannot update invalid config file {path}: {e}")
        if not isinstance(data, dict):
            raise ConfigError(f"config file {path} must contain a JSON object")
    for key, value in updates.items():
        data[key] = _coerce(key, value)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)
    except OSError as e:
        raise ConfigError(f"cannot write config file {path}: {e}")
    return path, load_config()


def reset_config() -> tuple[Path, bool]:
    """Delete the user config file. Returns (path, existed)."""
    path = config_path()
    existed = path.exists()
    if existed:
        try:
            path.unlink()
        except OSError as e:
            raise ConfigError(f"cannot remove config file {path}: {e}")
    return path, existed


def format_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
