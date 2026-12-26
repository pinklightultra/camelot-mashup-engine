"""Bounce selected stems into one mixdown.

Pick specific stems from an isolated song folder, or separate a full song with
the Camelot stem separator (audio-separator or Demucs) first, optional per-stem
healing (restoration path) or saturation (tape DSP), sum the selected stems and
export one mixdown as WAV, MP3, FLAC or AAC.

Healing and saturation stay separate post paths: a stem can use at most one of
them, and both are off unless named explicitly. WAV, FLAC and MP3 export use
soundfile (libsndfile); MP3 falls back to ffmpeg and AAC always uses ffmpeg
into an .m4a container. Output name is `<name>_MIXDOWN.<ext>`.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import config as cfgmod
import post_paths
import restoration
from separation import SeparationError

AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aif", ".aiff"}
STEM_KINDS = ("vocals", "no_vocals", "drums", "bass", "other")
FILE_STEMS = ("vocals", "drums", "bass", "other")
STEM_CHOICES = ("all",) + STEM_KINDS
FORMAT_CHOICES = ("wav", "mp3", "flac", "aac")
FORMAT_EXT = {"wav": ".wav", "mp3": ".mp3", "flac": ".flac", "aac": ".m4a"}
HEAL_CHOICES = ("none",) + tuple(cfgmod.RESTORATION_CHOICES)
SATURATION_VARIANTS = tuple(v for v in cfgmod.TAPE_CHOICES if v != "clean")
SATURATION_CHOICES = ("clean",) + SATURATION_VARIANTS
MIXDOWN_MANIFEST = "mixdown_manifest.json"


class BounceError(RuntimeError):
    """Stem bounce validation or export failed."""


def safe_name(name) -> str:
    name = str(name).strip()
    if not name:
        return "item"
    out = re.sub(r'[<>:"/\\|?*]+', "_", name).strip(" .")
    return out or "item"


def _base_name(name) -> str:
    base = safe_name(name)
    if Path(base).suffix.lower() in AUDIO_EXT:
        base = safe_name(Path(base).stem)
    return base


def classify_stem_name(name: str) -> str | None:
    """Map a filename stem to a canonical stem kind, or None when unrecognized."""
    low = str(name).strip().lower()
    if low in STEM_KINDS:
        return low
    if "no_vocal" in low or "no vocal" in low or "no-vocal" in low \
            or "instrumental" in low or "accompaniment" in low:
        return "no_vocals"
    if "vocal" in low:
        return "vocals"
    if "drum" in low:
        return "drums"
    if "bass" in low:
        return "bass"
    if "other" in low:
        return "other"
    return None


def discover_stems(folder) -> dict[str, Path]:
    """Return canonical stem name -> audio path for a song folder."""
    folder = Path(folder)
    if not folder.is_dir():
        raise BounceError(f"stems folder not found: {folder}")
    found = {}
    for p in sorted(folder.iterdir(), key=lambda q: q.name.lower()):
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
            continue
        kind = classify_stem_name(p.stem)
        if kind and kind not in found:
            found[kind] = p
    return {k: found[k] for k in STEM_KINDS if k in found}


def list_selectable_stems(source) -> list[str]:
    """Stem names to offer as checkboxes for a song file or stems folder."""
    p = Path(source)
    if p.is_file():
        if p.suffix.lower() not in AUDIO_EXT:
            raise BounceError(f"unsupported audio input: {p}")
        return list(FILE_STEMS)
    if p.is_dir():
        stems = discover_stems(p)
        if not stems:
            raise BounceError(
                f"no stems found in {p}; expected audio files named vocals, no_vocals, drums, bass or other")
        return list(stems)
    raise BounceError(f"bounce source not found: {p}")


def normalize_requested_stems(stems) -> list[str]:
    if stems is None:
        return ["all"]
    if isinstance(stems, (list, tuple, set)):
        parts = [str(x).strip().lower() for x in stems if str(x).strip()]
    else:
        s = str(stems).strip()
        if not s:
            raise BounceError("no stems selected; tick at least one stem or use all")
        parts = [p.strip().lower() for p in s.split(",") if p.strip()]
    if not parts:
        raise BounceError("no stems selected; tick at least one stem or use all")
    bad = [p for p in parts if p not in STEM_CHOICES]
    if bad:
        raise BounceError(f"unknown stem(s) {bad}; choices: {', '.join(STEM_CHOICES)}")
    if "all" in parts and len(parts) > 1:
        raise BounceError("choose 'all' or specific stems, not both")
    out = []
    for p in parts:
        if p not in out:
            out.append(p)
    return out


def parse_stem_map(value, kind: str = "heal") -> dict[str, str]:
    """Parse per-stem effects from a dict or `stem=value,stem=value` string."""
    if kind not in ("heal", "saturation"):
        raise BounceError(f"unknown stem effect kind {kind!r}")
    active = HEAL_CHOICES[1:] if kind == "heal" else SATURATION_VARIANTS
    off = {"", "none", "off"} | ({"clean"} if kind == "saturation" else set())
    items = []
    if value is None:
        return {}
    if isinstance(value, dict):
        for k, v in value.items():
            items.append((str(k).strip().lower(), "" if v is None else str(v).strip().lower()))
    else:
        s = str(value).strip()
        if not s:
            return {}
        for raw in s.split(","):
            chunk = raw.strip()
            if not chunk:
                continue
            if "=" not in chunk:
                raise BounceError(f"{kind} entries must be STEM=VALUE, got {chunk!r}")
            k, v = chunk.split("=", 1)
            items.append((k.strip().lower(), v.strip().lower()))
    out = {}
    seen = set()
    for k, v in items:
        if k not in STEM_KINDS:
            raise BounceError(f"{kind}: unknown stem {k!r}; choices: {', '.join(STEM_KINDS)}")
        if k in seen:
            raise BounceError(f"{kind}: duplicate stem {k!r}")
        seen.add(k)
        if v in off:
            continue
        if v not in active:
            off_label = "clean, none" if kind == "saturation" else "none"
            raise BounceError(f"{kind}: unknown value {v!r} for stem {k!r}; choices: {off_label}, {', '.join(active)}")
        out[k] = v
    return out


def validate_effects(stems="all", heal=None, saturation=None) -> tuple[list[str], dict, dict]:
    """Validate stem selection and per-stem heal/saturation maps."""
    requested = normalize_requested_stems(stems)
    heal_map = parse_stem_map(heal, "heal")
    sat_map = parse_stem_map(saturation, "saturation")
    if requested != ["all"]:
        req = set(requested)
        for label, mp in (("heal", heal_map), ("saturation", sat_map)):
            extra = sorted(k for k in mp if k not in req)
            if extra:
                raise BounceError(
                    f"{label} refers to unselected stem(s) {', '.join(extra)}; selected: {', '.join(requested)}")
    overlap = sorted(set(heal_map) & set(sat_map))
    if overlap:
        raise BounceError(
            f"stem(s) {', '.join(overlap)} cannot use healing and saturation together; "
            "restoration and saturation are separate post paths, choose one per stem")
    return requested, heal_map, sat_map


def _read_audio(path: Path):
    import soundfile as sf
    try:
        y, sr = sf.read(str(path), dtype="float32", always_2d=False)
    except Exception as sf_err:
        try:
            import librosa
            y, sr = librosa.load(str(path), sr=None, mono=False)
            y = np.asarray(y, dtype=np.float32)
            if y.ndim == 2:
                y = y.T
        except Exception as e2:
            raise BounceError(f"cannot read audio {path}: {sf_err}; fallback failed: {e2}")
    y = np.asarray(y, dtype=np.float32)
    if y.size == 0:
        raise BounceError(f"audio is empty: {path}")
    if int(sr) <= 0:
        raise BounceError(f"invalid sample rate in {path}: {sr}")
    return y, int(sr)


def _num_channels(y: np.ndarray) -> int:
    return int(y.shape[1]) if y.ndim == 2 else 1


def _as_channels(y: np.ndarray, channels: int) -> np.ndarray:
    arr = np.asarray(y, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[:, None]
    have = arr.shape[1]
    if have == channels:
        return arr
    if have == 1:
        return np.repeat(arr, channels, axis=1)
    return arr[:, :channels]


def _mix_parts(parts) -> tuple[np.ndarray, int]:
    if not parts:
        raise BounceError("no audio parts to mix")
    sr = int(parts[0][1])
    for y, s in parts[1:]:
        if int(s) != sr:
            raise BounceError(f"sample rate mismatch: selected stems use {sr} Hz and {s} Hz")
    channels = max(_num_channels(y) for y, _ in parts)
    n = max(len(y) for y, _ in parts)
    mix = np.zeros((n, channels), dtype=np.float64)
    for y, _ in parts:
        a = _as_channels(y, channels)
        mix[:len(a)] += a
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 0:
        mix = mix * (0.98 / peak)
    return np.clip(mix, -0.99, 0.99).astype(np.float32), sr


def _ffmpeg_encode(mix: np.ndarray, sr: int, dest: Path, codec_args: list[str]) -> Path:
    import soundfile as sf
    import doctor
    ffmpeg = doctor.find_ffmpeg()
    if not ffmpeg:
        raise BounceError(
            "ffmpeg is required for AAC export (and MP3 when libsndfile lacks an MP3 writer); "
            "install ffmpeg, set FFMPEG_PATH, or choose wav or flac")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="camelot_bounce_enc_") as td:
        wav = Path(td) / "mix.wav"
        sf.write(str(wav), mix, int(sr), subtype="PCM_16")
        cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
               "-i", str(wav), *codec_args, str(dest)]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=240)
        except FileNotFoundError as e:
            raise BounceError(f"cannot run ffmpeg at {ffmpeg}: {e}")
        except subprocess.TimeoutExpired:
            raise BounceError(f"ffmpeg timed out writing {dest}")
        if getattr(r, "returncode", 1) != 0:
            msg = ((getattr(r, "stderr", "") or "") + "\n" + (getattr(r, "stdout", "") or "")).strip()
            tail = msg.splitlines()[-1] if msg else f"exit code {getattr(r, 'returncode', '?')}"
            raise BounceError(f"ffmpeg failed writing {dest}: {tail}")
    if not dest.exists() or dest.stat().st_size == 0:
        raise BounceError(f"ffmpeg produced no output for {dest}")
    return dest


def write_mixdown(mix: np.ndarray, sr: int, dest: Path, fmt: str = "wav") -> Path:
    """Write one mixdown array in wav, mp3, flac or aac (.m4a) format."""
    import soundfile as sf
    fmt = str(fmt or "wav").strip().lower()
    if fmt not in FORMAT_CHOICES:
        raise BounceError(f"unknown output format {fmt!r}; choices: {', '.join(FORMAT_CHOICES)}")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "wav":
        sf.write(str(dest), mix, int(sr), subtype="PCM_16")
        return dest
    if fmt == "flac":
        sf.write(str(dest), mix, int(sr))
        return dest
    if fmt == "mp3":
        try:
            if "MP3" not in sf.available_formats():
                raise RuntimeError("libsndfile has no MP3 writer")
            sf.write(str(dest), mix, int(sr), format="MP3")
            if dest.exists() and dest.stat().st_size > 0:
                return dest
            raise RuntimeError("libsndfile wrote an empty MP3")
        except Exception as sf_err:
            try:
                return _ffmpeg_encode(mix, int(sr), dest, ["-codec:a", "libmp3lame", "-b:a", "320k"])
            except BounceError as e:
                raise BounceError(f"MP3 export failed with soundfile ({sf_err}) and ffmpeg ({e})")
    return _ffmpeg_encode(mix, int(sr), dest, ["-codec:a", "aac", "-b:a", "320k"])


def _separate_source(source: Path, dest_dir: Path, *, backend, model, preset, model_dir,
                     separation_format, demucs_python, log) -> dict:
    import separation
    log(f"  separating {source.name} -> {dest_dir} ({backend}, {preset or model})")
    if backend == "demucs":
        rec = separation.separate_with_demucs(
            source, dest_dir, model=model or "htdemucs", demucs_python=demucs_python)
    else:
        rec = separation.separate_with_audio_separator(
            source, dest_dir, model=model or "htdemucs.yaml", preset=preset or None,
            model_dir=model_dir or None, output_format=separation_format or "wav")
    (dest_dir / "separation.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def bounce_song(source, output_dir, *, name=None, stems="all", fmt="wav", heal=None,
                saturation=None, backend=None, model=None, preset=None, model_dir=None,
                separation_format="wav", demucs_python=None, separator_factory=None,
                output_name=None, log=None) -> dict:
    """Bounce selected stems from one song folder or full song file into one mixdown."""
    source = Path(source).expanduser()
    output_dir = Path(output_dir).expanduser()
    log = log or (lambda m: None)
    if not source.exists():
        raise BounceError(f"bounce source not found: {source}")
    fmt = str(fmt or "wav").strip().lower()
    if fmt not in FORMAT_CHOICES:
        raise BounceError(f"unknown output format {fmt!r}; choices: {', '.join(FORMAT_CHOICES)}")
    req_stems, heal_map, sat_map = validate_effects(stems, heal, saturation)
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        raise BounceError(f"config error: {e}")
    backend_used = backend or cfg["separation_backend"]
    if backend_used not in ("audio-separator", "demucs"):
        raise BounceError(f"unknown separation backend {backend_used!r}; choices: audio-separator, demucs")
    model_used = model if model is not None and str(model).strip() else cfg["separation_model"]
    preset_used = preset if preset is not None else cfg["separation_preset"]
    model_dir_used = model_dir if model_dir is not None else cfg["separator_model_dir"]
    output_dir.mkdir(parents=True, exist_ok=True)

    separated = False
    separated_dir = None
    sep_record = None
    if source.is_file():
        if source.suffix.lower() not in AUDIO_EXT:
            raise BounceError(f"unsupported audio input: {source}")
        name = name or source.stem
        separated = True
        separated_dir = output_dir / "separated" / safe_name(name)
        sep_record = _separate_source(
            source, separated_dir, backend=backend_used, model=model_used,
            preset=preset_used, model_dir=model_dir_used or None,
            separation_format=separation_format, demucs_python=demucs_python, log=log)
        stem_dir = separated_dir
    elif source.is_dir():
        name = name or source.name
        stem_dir = source
    else:
        raise BounceError(f"bounce source is not a file or folder: {source}")

    available = discover_stems(stem_dir)
    if not available:
        raise BounceError(
            f"no stems found in {stem_dir}; expected audio files named vocals, no_vocals, drums, bass or other")
    if req_stems == ["all"]:
        selected = list(available)
    else:
        missing = [s for s in req_stems if s not in available]
        if missing:
            raise BounceError(
                f"requested stem(s) not found in {stem_dir}: {', '.join(missing)} "
                f"(available: {', '.join(available)})")
        selected = list(req_stems)
    for label, mp in (("heal", heal_map), ("saturation", sat_map)):
        extra = sorted(k for k in mp if k not in selected)
        if extra:
            raise BounceError(
                f"{label} refers to stem(s) that are not selected or not present: {', '.join(extra)}; "
                f"selected: {', '.join(selected)}")

    base = _base_name(output_name or name)
    dest = output_dir / f"{base}_MIXDOWN{FORMAT_EXT[fmt]}"
    parts = []
    stem_records = []
    with tempfile.TemporaryDirectory(prefix="camelot_bounce_") as td:
        for stem in selected:
            src_path = available[stem]
            y, sr = _read_audio(src_path)
            post_path = post_paths.POST_PATH_CLEAN
            heal_used = heal_map.get(stem)
            sat_used = sat_map.get(stem)
            heal_rec = None
            if heal_used:
                healed = Path(td) / f"{stem}_healed.wav"
                log(f"  heal {stem}: {heal_used} ({src_path.name})")
                heal_rec = restoration.restore_audio(
                    src_path, healed, preset=heal_used, model=None, stem=None,
                    model_dir=model_dir_used or None, separator_factory=separator_factory)
                y, sr = _read_audio(healed)
                post_path = post_paths.POST_PATH_RESTORATION
            elif sat_used:
                import camelot_mashup as cm
                log(f"  saturate {stem}: {sat_used} ({src_path.name})")
                y = cm.render_tape(y, sr, sat_used)
                post_path = post_paths.POST_PATH_SATURATION
            parts.append((y, sr))
            rec = {
                "stem": stem,
                "source": str(src_path),
                "heal": heal_used,
                "saturation": sat_used,
                "post_path": post_path,
                "sample_rate": int(sr),
                "channels": _num_channels(y),
                "duration_s": round(len(y) / float(sr), 3),
            }
            if heal_rec:
                rec["heal_model"] = heal_rec.get("model")
                rec["heal_target_stem"] = heal_rec.get("target_stem")
            stem_records.append(rec)
        mix, mix_sr = _mix_parts(parts)
        written = write_mixdown(mix, mix_sr, dest, fmt)

    record = {
        "name": base,
        "source": str(source),
        "separated": separated,
        "separated_dir": str(separated_dir) if separated_dir else None,
        "separation_backend": backend_used if separated else None,
        "separation_model": (sep_record or {}).get("model") if separated else None,
        "output": str(written),
        "format": fmt,
        "sample_rate": int(mix_sr),
        "channels": int(mix.shape[1]) if mix.ndim == 2 else 1,
        "duration_s": round(len(mix) / float(mix_sr), 3),
        "peak": round(float(np.max(np.abs(mix))) if mix.size else 0.0, 4),
        "requested_stems": req_stems,
        "selected_stems": selected,
        "stems": stem_records,
        "post_paths": sorted({r["post_path"] for r in stem_records}),
        "note": "Selected stems summed into one mixdown. Healing uses the restoration path "
                "and saturation is opt-in tape DSP per stem; both stay off unless named. "
                "A stem uses at most one of them.",
    }
    log(f"  mixdown -> {written} ({', '.join(selected)}; {fmt}; {mix_sr} Hz)")
    return record


def bounce_root(root, output_dir, **kwargs) -> list[dict]:
    """Bounce every song folder under a stems root into output_dir/<song>/."""
    root = Path(root).expanduser()
    output_dir = Path(output_dir).expanduser()
    if not root.exists() or not root.is_dir():
        raise BounceError(f"stems root not found: {root}")
    log = kwargs.get("log") or (lambda m: None)
    if discover_stems(root):
        return [bounce_song(root, output_dir / safe_name(root.name), name=root.name, **kwargs)]
    folders = [d for d in sorted(root.iterdir(), key=lambda p: p.name.lower())
               if d.is_dir() and discover_stems(d)]
    if not folders:
        raise BounceError(
            f"no stems found under {root}; expected song folders with audio files named "
            "vocals, no_vocals, drums, bass or other")
    records = []
    for folder in folders:
        log(f"song {folder.name}")
        records.append(bounce_song(folder, output_dir / safe_name(folder.name), name=folder.name, **kwargs))
    return records


def write_mixdown_manifest(records: list[dict], output_dir, path=None) -> Path:
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = Path(path) if path else out_dir / MIXDOWN_MANIFEST
    payload = {
        "post_paths": sorted({p for r in records for p in r.get("post_paths", [])}),
        "format": records[0]["format"] if records else None,
        "records": records,
        "note": "Stem bounce manifest. Healing is the restoration path, saturation is opt-in tape DSP; "
                "each stem uses at most one and both stay off unless named.",
    }
    dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return dest


def main(argv=None) -> int:
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(
        prog="camelot-mashup bounce",
        description="Bounce selected stems into one mixdown (WAV, MP3, FLAC or AAC). "
                    "A song file is separated first with the Camelot stem separator.")
    ap.add_argument("input", type=Path,
                    help="song folder with stems, stems root with song folders, or full song file to separate first")
    ap.add_argument("--output-dir", type=Path, default=Path("mixdowns"),
                    help="output folder for mixdowns and mixdown_manifest.json (default: %(default)s)")
    ap.add_argument("--stems", default="all",
                    help="comma list of vocals, no_vocals, drums, bass, other, or all (default: all present)")
    ap.add_argument("--heal", default="",
                    help="per-stem restoration map, e.g. vocals=dereverb,drums=denoise (default: off)")
    ap.add_argument("--saturation", default="",
                    help="per-stem tape map, e.g. drums=warm_cassette (default: off; clean/none disables)")
    ap.add_argument("--format", default="wav", choices=list(FORMAT_CHOICES),
                    help="output format (default: %(default)s; aac writes an .m4a file)")
    ap.add_argument("--name", default="",
                    help="output base name for one song or audio file (default: source name)")
    ap.add_argument("--backend", choices=["audio-separator", "demucs"],
                    default=cfg["separation_backend"],
                    help="separator backend when the input is a full song file (default: %(default)s)")
    ap.add_argument("--model", default=cfg["separation_model"],
                    help="audio-separator model filename or Demucs model name (default: %(default)s)")
    ap.add_argument("--preset", default=cfg["separation_preset"],
                    help="audio-separator ensemble preset (overrides --model)")
    ap.add_argument("--model-dir", default=cfg["separator_model_dir"],
                    help="audio-separator model cache folder")
    ap.add_argument("--separation-format", choices=["wav", "flac"], default="wav",
                    help="separator output format when the input is a full song file (default: wav)")
    ap.add_argument("--demucs-python", default=None,
                    help="Python executable with demucs installed (default: current interpreter)")
    args = ap.parse_args(argv)

    inp = args.input.expanduser()
    if not inp.exists():
        print(f"error: input not found: {inp}", file=sys.stderr)
        return 2
    if inp.is_file() and inp.suffix.lower() not in AUDIO_EXT:
        print(f"error: unsupported audio input: {inp}", file=sys.stderr)
        return 2
    try:
        validate_effects(args.stems, args.heal, args.saturation)
    except BounceError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    kwargs = dict(
        stems=args.stems, fmt=args.format, heal=args.heal, saturation=args.saturation,
        backend=args.backend, model=args.model, preset=args.preset,
        model_dir=args.model_dir or None, separation_format=args.separation_format,
        demucs_python=args.demucs_python)
    try:
        if inp.is_dir() and not discover_stems(inp):
            records = bounce_root(inp, args.output_dir, **kwargs)
        elif inp.is_dir():
            records = [bounce_song(inp, args.output_dir, name=inp.name,
                                   output_name=args.name or None, **kwargs)]
        else:
            records = [bounce_song(inp, args.output_dir, output_name=args.name or None, **kwargs)]
    except (BounceError, SeparationError, restoration.RestorationError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"error: mixdown failed: {e}", file=sys.stderr)
        return 1
    manifest = write_mixdown_manifest(records, args.output_dir)
    for r in records:
        print(f"bounced {r['output']} [{', '.join(r['selected_stems'])}; {r['format']}; "
              f"post={','.join(r['post_paths'])}]")
    print(f"mixdown manifest -> {manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
