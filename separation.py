"""Stem isolation backends: audio-separator (optional) and Demucs.

`audio-separator` (nomadkaraoke/python-audio-separator) is an optional package
that runs UVR MDX, VR, Demucs and RoFormer models. It is not required for
analysis of existing stems. Install it with:

    pip install "audio-separator[cpu]"     CPU
    pip install "audio-separator[gpu]"     CUDA

After isolation the next stage is one of the post-isolation audio paths in
post_paths.py: restoration (cleanup) or saturation (creative finishing).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import config as cfgmod
import post_paths

AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aif", ".aiff"}
DEFAULT_MODEL = "htdemucs.yaml"
INSTALL_HINT = 'pip install "audio-separator[cpu]" (CPU) or pip install "audio-separator[gpu]" (CUDA)'


class SeparationError(RuntimeError):
    """Stem isolation failed."""


def ensure_ffmpeg_on_path():
    """Put a discovered ffmpeg folder on PATH for the current process.

    audio-separator calls `ffmpeg -version` when its Separator is created. On
    Windows ffmpeg may exist outside PATH (for example the Jellyfin install),
    so reuse doctor.find_ffmpeg before audio-separator checks.
    """
    import os
    import shutil
    if shutil.which("ffmpeg"):
        return shutil.which("ffmpeg")
    try:
        from doctor import find_ffmpeg
        ff = find_ffmpeg()
    except Exception:
        ff = None
    if ff and Path(ff).exists():
        folder = str(Path(ff).parent)
        cur = os.environ.get("PATH", "")
        if folder.lower() not in cur.lower():
            os.environ["PATH"] = folder + os.pathsep + cur
        return ff
    return None


def import_audio_separator():
    """Import and return the audio_separator Separator class."""
    try:
        from audio_separator.separator import Separator
    except Exception as e:
        raise SeparationError(
            f"audio-separator is not installed or cannot be imported ({e}). "
            f"Install it with: {INSTALL_HINT}")
    ensure_ffmpeg_on_path()
    return Separator


def stem_kind_from_name(name: str):
    """Map an audio-separator or Demucs output filename to a canonical stem kind."""
    s = Path(name).stem.lower()
    if "no_vocal" in s or "no vocal" in s or "instrumental" in s or "accompaniment" in s:
        return "no_vocals"
    if "vocal" in s:
        return "vocals"
    if "drum" in s:
        return "drums"
    if "bass" in s:
        return "bass"
    if "other" in s:
        return "other"
    return None


def _safe_song_name(path: Path) -> str:
    name = Path(path).stem.strip() or "song"
    return re.sub(r'[<>:"/\\|?*]+', "_", name)


def list_audio_inputs(path) -> list[Path]:
    p = Path(path)
    if not p.exists():
        return []
    if p.is_file():
        return [p] if p.suffix.lower() in AUDIO_EXT else []
    if p.is_dir():
        return sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() in AUDIO_EXT)
    return []


def _copy_standard_stems(found: list[Path], out_dir: Path) -> dict:
    written = {}
    for src in found:
        if not src.is_file():
            continue
        kind = stem_kind_from_name(src.name)
        if kind is None or kind in written:
            continue
        dst = out_dir / f"{kind}{src.suffix.lower() or '.wav'}"
        shutil.copy2(src, dst)
        written[kind] = str(dst)
    return written


def _has_engine_stems(written: dict) -> bool:
    return "vocals" in written and ("other" in written or "no_vocals" in written or
                                    ("drums" in written and "bass" in written))


def separate_with_audio_separator(input_path, out_dir, model=None, preset=None,
                                  model_dir=None, output_format="wav",
                                  separator_factory=None) -> dict:
    """Run audio-separator on one input file and write canonical stem files."""
    input_path = Path(input_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    factory = separator_factory or import_audio_separator()
    model = model or DEFAULT_MODEL
    with tempfile.TemporaryDirectory(prefix="camelot_sep_") as td:
        kwargs = {"output_dir": td, "output_format": str(output_format).upper()}
        if model_dir:
            kwargs["model_file_dir"] = str(model_dir)
        try:
            if preset:
                kwargs["ensemble_preset"] = preset
                sep = factory(**kwargs)
                sep.load_model()
            else:
                sep = factory(**kwargs)
                sep.load_model(model_filename=model)
            files = sep.separate(str(input_path))
        except SeparationError:
            raise
        except Exception as e:
            raise SeparationError(f"audio-separator failed for {input_path}: {e}")
        if isinstance(files, str):
            files = [files]
        found = []
        for f in files or []:
            p = Path(f)
            if not p.is_absolute():
                p = Path(td) / p
            if not p.exists():
                hits = list(Path(td).rglob(Path(f).name))
                if hits:
                    p = hits[0]
            if p.exists():
                found.append(p)
        if not found:
            hits = sorted(Path(td).rglob("*.*"))
            found = [h for h in hits if h.suffix.lower() in AUDIO_EXT and h.is_file()]
        written = _copy_standard_stems(found, out_dir)
        if not _has_engine_stems(written):
            raise SeparationError(
                f"separation for {input_path} did not produce vocals plus a backing stem "
                f"(got {sorted(written)} from model {preset or model})")
        return {"song_dir": str(out_dir), "files": written,
                "backend": "audio-separator",
                "model": model if not preset else f"preset:{preset}",
                "preset": preset or ""}


def separate_with_demucs(input_path, out_dir, model="htdemucs", demucs_python=None,
                         runner=None) -> dict:
    """Run Demucs (`python -m demucs`) on one input file and copy canonical stems."""
    input_path = Path(input_path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    py = demucs_python or sys.executable
    model = model or "htdemucs"
    runner = runner or subprocess.run
    with tempfile.TemporaryDirectory(prefix="camelot_demucs_") as td:
        cmd = [py, "-m", "demucs", "-n", model, "-o", td, str(input_path)]
        try:
            r = runner(cmd, capture_output=True, text=True)
        except FileNotFoundError as e:
            raise SeparationError(f"cannot run Demucs with {py}: {e}. Set --demucs-python to a Python with demucs installed.")
        if getattr(r, "returncode", 1) != 0:
            msg = ((getattr(r, "stderr", "") or "") + "\n" + (getattr(r, "stdout", "") or "")).strip()
            tail = msg.splitlines()[-1] if msg else "unknown error"
            raise SeparationError(f"Demucs failed for {input_path}: {tail}. Install demucs or set --demucs-python.")
        hit = None
        for ext in (".wav", ".mp3", ".flac"):
            hits = sorted(Path(td).rglob(f"vocals{ext}"))
            if hits:
                hit = hits[0]
                break
        if hit is None:
            raise SeparationError("Demucs produced no vocals stem")
        written = _copy_standard_stems(sorted(hit.parent.iterdir(), key=lambda p: p.name), out_dir)
        if not _has_engine_stems(written):
            raise SeparationError(f"Demucs output missing vocals or backing stem: {sorted(written)}")
        return {"song_dir": str(out_dir), "files": written,
                "backend": "demucs", "model": model, "preset": ""}


def main(argv=None) -> int:
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(
        prog="camelot-mashup separate",
        description="Isolate stems from full songs with audio-separator or Demucs.")
    ap.add_argument("input", type=Path, help="audio file or folder of audio files")
    ap.add_argument("--output-dir", type=Path, default=Path(cfg["separation_output_dir"]),
                    help="root for per-song stem folders (default: %(default)s)")
    ap.add_argument("--backend", choices=["audio-separator", "demucs"],
                    default=cfg["separation_backend"])
    ap.add_argument("--model", default=cfg["separation_model"],
                    help="audio-separator model filename or Demucs model name")
    ap.add_argument("--preset", default=cfg["separation_preset"],
                    help="audio-separator ensemble preset (overrides --model)")
    ap.add_argument("--model-dir", default=cfg["separator_model_dir"],
                    help="audio-separator model cache folder")
    ap.add_argument("--format", default="wav", choices=["wav", "flac"],
                    help="audio-separator output format (Demucs writes wav)")
    ap.add_argument("--demucs-python", default=None,
                    help="Python executable with demucs installed (default: current interpreter)")
    args = ap.parse_args(argv)

    if not args.input.exists():
        print(f"error: input not found: {args.input}", file=sys.stderr)
        return 2
    inputs = list_audio_inputs(args.input)
    if not inputs:
        print(f"error: no audio files found at: {args.input}", file=sys.stderr)
        return 1
    if args.backend == "audio-separator":
        try:
            import_audio_separator()
        except SeparationError as e:
            print(f"error: {e}", file=sys.stderr)
            return 1

    output_root = Path(args.output_dir)
    try:
        output_root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"error: cannot create output folder {output_root}: {e}", file=sys.stderr)
        return 2

    used = set()
    failures = 0
    for inp in inputs:
        name = _safe_song_name(inp)
        base = name
        n = 2
        while name in used:
            name = f"{base}_{n}"
            n += 1
        used.add(name)
        outdir = output_root / name
        try:
            if args.backend == "audio-separator":
                rec = separate_with_audio_separator(
                    inp, outdir, model=args.model, preset=args.preset or None,
                    model_dir=args.model_dir or None, output_format=args.format)
            else:
                rec = separate_with_demucs(inp, outdir, model=args.model,
                                           demucs_python=args.demucs_python)
            rec["source"] = str(inp)
            rec["output_dir"] = str(outdir)
            rec["post_path_input"] = "stems_isolated"
            (outdir / "separation.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
            print(f"separated {inp.name} -> {outdir} via {rec['backend']} "
                  f"({', '.join(sorted(rec['files']))})")
        except Exception as e:
            failures += 1
            print(f"ERROR {inp.name}: {e}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
