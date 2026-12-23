#!/usr/bin/env python3
"""Camelot Mashup Engine command line interface.

Commands:
  analyze <root> [--no-db] [--write-sidecars]
      Detect BPM, key, beat grid and vocal segments for each song folder.
  score <root> [--out scores.csv] [--max-stretch-pct 25] [--no-db]
        [--write-sidecars] [--stem-mode vocal_on_inst|vocal_plus_drums|drum_swap|auto]
        [--duck-db 2.8] [--no-duck] [--no-warp] [--render-dir DIR]
        [--variant warm_cassette|clean|all] [--top 10]
        [--zero-export-dir DIR] [--zero-device-music-dir /media/usb0/ZeroMashups]
        [--zero-playlist "Zero Mashups"]
      Score compatible vocal x instrumental pairs, render mixes and optionally
      write a Drift DJ Zero package.
  zero-export --render mix.wav --analysis inst.analysis.json --outdir DIR
        --title "A x B" --artist "A x B" [--camelot 6A] [--bpm 127]
        [--id3-source track.mp3] [--device-music-dir /media/usb0/ZeroMashups]
      Export a rendered mix as 44.1 kHz WAV with ID3 tags, zero.db and
      Rekordbox XML.
  generate-markers <root> [--whisper-model tiny|base|small] [--overwrite]
      Transcribe vocal stems with Whisper and write *_vocal_song_labels.txt.
  gui
      Launch the desktop app.
  version
      Print the version.
"""
from __future__ import annotations

import sys

VERSION = "1.0.0"
ENGINE_COMMANDS = ("analyze", "score", "generate-markers")
ALL_COMMANDS = ENGINE_COMMANDS + ("zero-export", "gui", "version")


def usage() -> str:
    return __doc__ or ""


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
        else:
            print(usage().strip())
            return 0

    if cmd in ENGINE_COMMANDS:
        import camelot_mashup
        return camelot_mashup.main([cmd] + rest)
    if cmd == "zero-export":
        import zero_export
        return zero_export._main(rest)
    if cmd == "gui":
        import app
        return app.main()
    if cmd in ("-V", "--version", "version"):
        print(VERSION)
        return 0

    print(f"Unknown command: {cmd}")
    print()
    print(usage().strip())
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
