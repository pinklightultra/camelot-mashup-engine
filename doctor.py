"""Environment checks for Camelot Mashup Engine onboarding."""
from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

import config as cfgmod

REQUIRED_MODULES = ("numpy", "scipy", "librosa", "soundfile", "mutagen")
OPTIONAL_MODULES = {
    "whisper": "optional: openai-whisper for generate-markers (pip install openai-whisper)",
    "demucs": "optional: demucs for separating full songs into stems (pip install demucs)",
    "audio_separator": 'optional: audio-separator for separate/restore (pip install "audio-separator[cpu]")',
}


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def find_ffmpeg() -> str | None:
    """Return an ffmpeg path from FFMPEG_PATH, PATH or the common Jellyfin location."""
    env = os.environ.get("FFMPEG_PATH") or os.environ.get("CAMELOT_FFMPEG")
    if env and Path(env).expanduser().exists():
        return str(Path(env).expanduser())
    found = shutil.which("ffmpeg")
    if found:
        return found
    fallback = Path(r"C:\Program Files\Jellyfin\Server\ffmpeg.exe")
    if fallback.exists():
        return str(fallback)
    return None


def run_checks() -> list[dict]:
    """Run environment checks and return a list of {name, status, detail}."""
    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    py_ok = sys.version_info >= (3, 10)
    add("python", "ok" if py_ok else "fail",
        f"{sys.version.split()[0]} (need >= 3.10)")

    for mod in REQUIRED_MODULES:
        found = _has_module(mod)
        add(mod, "ok" if found else "fail",
            "installed" if found else "required: pip install -r requirements.txt")

    for mod, note in OPTIONAL_MODULES.items():
        found = _has_module(mod)
        add(mod, "ok" if found else "warn", "installed" if found else note)

    ffmpeg = find_ffmpeg()
    add("ffmpeg", "ok" if ffmpeg else "warn",
        ffmpeg if ffmpeg else "optional: not found on PATH; set FFMPEG_PATH if another tool needs it")

    try:
        cfgmod.load_config()
        add("config", "ok", str(cfgmod.config_path()))
    except cfgmod.ConfigError as e:
        add("config", "fail", str(e))
    return checks


def doctor_main(argv=None) -> int:
    checks = run_checks()
    for c in checks:
        print(f"[{c['status'].upper():4s}] {c['name']}: {c['detail']}")
    fails = [c for c in checks if c["status"] == "fail"]
    if fails:
        print(f"\n{len(fails)} required check(s) failed. See docs/INSTALL.md.")
        return 1
    print("\nRequired checks passed. Optional warnings only affect those features.")
    return 0


if __name__ == "__main__":
    raise SystemExit(doctor_main())
