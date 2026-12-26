#!/usr/bin/env python3
"""Camelot Mashup Engine command line interface.

Commands:
  analyze <root> [--no-db] [--write-sidecars]
      Detect BPM, key, beat grid and vocal segments for each song folder.
  score <root> [--out scores.csv] [--max-stretch-pct 25] [--no-db]
        [--write-sidecars] [--stem-mode vocal_on_inst|vocal_plus_drums|drum_swap|auto]
        [--duck-db 2.8] [--no-duck] [--no-warp] [--render-dir DIR]
        [--variant clean|warm_cassette|vintage_reel|dusty_drifter|overdriven_crush|vaporwave_slowdown|all]
        [--top 10] [--zero-export-dir DIR]
        [--zero-device-music-dir /media/usb0/ZeroMashups] [--zero-playlist "Zero Mashups"]
      Score compatible vocal x instrumental pairs, render mixes and optionally
      write a Drift DJ Zero package.
  zero-export --render mix.wav --analysis inst.analysis.json --outdir DIR
        --title "A x B" --artist "A x B" [--camelot 6A] [--bpm 127]
        [--id3-source track.mp3] [--device-music-dir /media/usb0/ZeroMashups]
        [--playlist "Zero Mashups"] [--filename name.wav]
      Export a rendered mix as 44.1 kHz WAV with ID3 tags, zero.db and
      Rekordbox XML.
  generate-markers <root> [--whisper-model tiny|base|small] [--overwrite]
      Transcribe vocal stems with Whisper and write *_vocal_song_labels.txt.
  separate <input> [--backend audio-separator|demucs] [--output-dir DIR]
        [--model MODEL] [--preset PRESET] [--model-dir DIR] [--format wav|flac]
        [--demucs-python PATH]
      Isolate stems from full songs. audio-separator is the optional default
      backend; Demucs is also supported. Writes one folder per song with
      canonical vocals + drums/bass/other or no_vocals stems.
  restore <root> [--preset denoise|dereverb|...] [--stems vocals,drums,...|all]
        [--model MODEL --stem STEM] [--output-dir DIR] [--overwrite]
      Restoration post-isolation path: clean isolated stems with
      audio-separator restoration models into <root>_RESTORED. This is
      separate from the saturation path (score --variant, _SATURATION_ files).
  bounce <input> [--stems vocals,drums,...|all] [--heal vocals=dereverb,...]
        [--saturation drums=warm_cassette,...] [--format wav|mp3|flac|aac]
        [--output-dir DIR] [--name NAME] [--backend audio-separator|demucs]
        [--model MODEL] [--preset PRESET] [--model-dir DIR]
        [--separation-format wav|flac] [--demucs-python PATH]
      Bounce selected stems into one mixdown. A full song file is separated
      first with the Camelot stem separator; a stems folder is read as-is.
      Per-stem healing (restoration) or saturation is opt-in and separate.
  workflow list|show|export|validate|steps|run|editor
      Workflow presets by category (Single File Process, Batch Process) and
      subcategory (Acapella, Instrumental, Restore, Analysis, Mashup), a small
      scripting engine with STEP.PARAM=VALUE overrides, and a visual workflow
      creator (ComfyUI-style draggable node canvas).
  wizard
      Question-based walkthrough. Asks which task you want (full, separate,
      analyze, restore, score), explains each option and default, shows the
      command, and asks before running.
  config show | get KEY | set KEY VALUE | reset
      Show, read, change or remove persistent user options.
  doctor
      Check the Python environment, audio tools and config file.
  gui
      Launch the desktop app.
  version
      Print the version.

Exit codes: 0 success, 1 runtime failure (no songs, no pairs, failed songs),
2 usage or input error, 130 interrupted.
"""
from __future__ import annotations

import json
import os
import sys
import traceback

VERSION = "1.0.0"
ENGINE_COMMANDS = ("analyze", "score", "generate-markers")
ALL_COMMANDS = ENGINE_COMMANDS + ("separate", "restore", "bounce", "zero-export", "workflow", "wizard",
                                  "gui", "config", "doctor", "version")


def usage() -> str:
    return __doc__ or ""


def _config_command(argv) -> int:
    import config as cfgmod

    sub = argv[0] if argv else "show"
    if sub in ("-h", "--help", "help"):
        print("usage: camelot-mashup config show | get KEY | set KEY VALUE | reset")
        print(f"config file: {cfgmod.config_path()} (override with {cfgmod.ENV_CONFIG_PATH})")
        print("keys:")
        for key in sorted(cfgmod.SCHEMA):
            spec = cfgmod.SCHEMA[key]
            print(f"  {key} = {cfgmod.format_value(spec['default'])} "
                  f"[{spec['type']}] {spec['help']}")
        return 0
    try:
        if sub == "show":
            cfg = cfgmod.load_config()
            print(f"# config file: {cfgmod.config_path()}")
            print(json.dumps(cfg, indent=2))
            return 0
        if sub == "get":
            if len(argv) != 2:
                print("error: usage: config get KEY", file=sys.stderr)
                return 2
            print(cfgmod.format_value(cfgmod.get(argv[1])))
            return 0
        if sub == "set":
            if len(argv) != 3:
                print("error: usage: config set KEY VALUE", file=sys.stderr)
                return 2
            path, cfg = cfgmod.set_values({argv[1]: argv[2]})
            print(f"set {argv[1]} = {cfgmod.format_value(cfg[argv[1]])} in {path}")
            return 0
        if sub == "reset":
            path, existed = cfgmod.reset_config()
            print(f"removed {path}" if existed else f"no config file at {path}")
            return 0
        print(f"error: unknown config subcommand: {sub}", file=sys.stderr)
        return 2
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(usage().strip())
        return 1
    cmd, rest = argv[0], argv[1:]

    if cmd in ("-h", "--help", "help"):
        if rest and rest[0] in ALL_COMMANDS:
            cmd = rest[0]
            rest = ["--help"]
            if cmd == "gui":
                print("gui: launch the desktop app (no options).")
                return 0
            if cmd == "doctor":
                print("doctor: check Python packages, optional tools and the config file (no options).")
                return 0
        else:
            print(usage().strip())
            return 0

    try:
        if cmd in ENGINE_COMMANDS:
            import camelot_mashup
            return camelot_mashup.main([cmd] + rest)
        if cmd == "separate":
            import separation
            return separation.main(rest)
        if cmd == "restore":
            import restoration
            return restoration.main(rest)
        if cmd == "bounce":
            import stem_bounce
            return stem_bounce.main(rest)
        if cmd in ("workflow", "workflows"):
            import workflows
            return workflows.main(rest)
        if cmd == "wizard":
            import wizard
            return wizard.main(rest)
        if cmd == "zero-export":
            import zero_export
            return zero_export._main(rest)
        if cmd == "gui":
            import app
            return app.main()
        if cmd == "config":
            return _config_command(rest)
        if cmd == "doctor":
            import doctor
            return doctor.doctor_main(rest)
        if cmd in ("-V", "--version", "version"):
            print(VERSION)
            return 0
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 0
    except SystemExit:
        raise
    except Exception as e:
        if os.environ.get("CAMELOT_DEBUG"):
            traceback.print_exc()
        else:
            print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        return 1

    print(f"Unknown command: {cmd}")
    print()
    print(usage().strip())
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
