"""Restoration post-isolation audio path.

Restoration cleans isolated stems with audio-separator restoration models
(denoise, de-reverb, de-echo). It is deliberately separate from the saturation
path (`camelot_mashup.render_tape`): restoration runs on stems before analysis
and mixing, writes a sibling root `<stems-root>_RESTORED` with canonical stem
names plus `restoration.json` / `restoration_manifest.json`, and never applies
tape saturation. Saturation runs later on a rendered mix and writes
`*_SATURATION_<variant>.wav`.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

import config as cfgmod
import post_paths
from separation import SeparationError, import_audio_separator

# Models and target stems follow audio-separator's models-scores.json.
RESTORATION_PRESETS = {
    "denoise": {
        "model": "denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt",
        "stem": "dry",
        "description": "MelBand RoFormer denoise (clean signal = dry)",
    },
    "denoise_aggressive": {
        "model": "denoise_mel_band_roformer_aufr33_aggr_sdr_27.9768.ckpt",
        "stem": "dry",
        "description": "MelBand RoFormer denoise, aggressive",
    },
    "dereverb": {
        "model": "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt",
        "stem": "noreverb",
        "description": "MelBand RoFormer de-reverb (clean signal = noreverb)",
    },
    "dereverb_light": {
        "model": "dereverb_mel_band_roformer_less_aggressive_anvuew_sdr_18.8050.ckpt",
        "stem": "noreverb",
        "description": "MelBand RoFormer de-reverb, less aggressive",
    },
    "dereverb_echo": {
        "model": "dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt",
        "stem": "dry",
        "description": "MelBand RoFormer de-reverb and de-echo V2",
    },
    "dereverb_vr": {
        "model": "UVR-De-Reverb-aufr33-jarredou.pth",
        "stem": "dry",
        "description": "VR Arch de-reverb by aufr33-jarredou",
    },
}

VALID_STEMS = ("vocals", "no_vocals", "drums", "bass", "other")


class RestorationError(RuntimeError):
    """Restoration failed."""


def resolve_preset(preset: str | None, model: str | None = None, stem: str | None = None):
    """Return (model_filename, target_stem, preset_name)."""
    if model:
        if not stem:
            raise RestorationError("--stem is required when --model is used")
        return model, stem, ""
    name = preset or "dereverb"
    if name not in RESTORATION_PRESETS:
        raise RestorationError(f"unknown restoration preset {name!r}; choices: {sorted(RESTORATION_PRESETS)}")
    info = RESTORATION_PRESETS[name]
    return info["model"], stem or info["stem"], name


def _pick_target_file(files, target_stem: str):
    paths = [Path(f) for f in (files or [])]
    if len(paths) == 1:
        return paths[0]
    target = str(target_stem).lower()
    for p in paths:
        low = p.stem.lower().replace("_", " ").replace("-", " ")
        if target in ("dry", "noreverb"):
            if target in low.replace(" ", "") and f"no {target}" not in low and f"no {target.replace(' ', '')}" not in low:
                return p
        elif target.replace(" ", "") in low.replace(" ", ""):
            return p
    raise RestorationError(
        f"could not pick restoration target stem {target_stem!r} from outputs: "
        f"{[p.name for p in paths]}")


def _frame_rms_db(y, sr):
    """Return (quiet_db, active_db, frame_rms) for 30 ms frames, 10 ms hop."""
    import librosa
    mono = np.mean(y, axis=1) if getattr(y, "ndim", 1) > 1 else y
    mono = np.asarray(mono, dtype=np.float32)
    if mono.size == 0:
        return -240.0, -240.0, np.array([1e-9], dtype=np.float64)
    fl = max(64, int(0.03 * sr))
    hop = max(32, int(0.01 * sr))
    r = librosa.feature.rms(y=mono, frame_length=fl, hop_length=hop)[0].astype(np.float64)
    if not np.any(r > 1e-9):
        r = np.array([1e-9], dtype=np.float64)
    active = r[r >= np.percentile(r, 60)]
    quiet = r[r <= np.percentile(r, 20)]

    def db(x):
        return 20.0 * np.log10(float(np.mean(x)) + 1e-12)

    return db(quiet), db(active), r


def quiet_suppression_metrics(original, restored, sr: int | None = None) -> dict:
    """Compare quiet-frame versus active-frame level of a restored stem.

    Arguments may be WAV paths or float arrays. Negative
    `relative_quiet_suppression_db` means quiet frames (noise, bleed, reverb
    tails) were attenuated more than active vocal frames. `envelope_log_corr`
    is the correlation of log frame-RMS envelopes.
    """
    import soundfile as sf
    if isinstance(original, (str, Path)) or isinstance(restored, (str, Path)):
        y0, sr0 = sf.read(str(original), dtype="float32", always_2d=False)
        y1, sr1 = sf.read(str(restored), dtype="float32", always_2d=False)
        if sr is None:
            sr = sr0
    else:
        if sr is None:
            raise RestorationError("sr is required when comparing arrays")
        y0 = np.asarray(original, dtype=np.float32)
        y1 = np.asarray(restored, dtype=np.float32)
    if int(sr) <= 0:
        raise RestorationError("invalid sample rate")
    q0, a0, r0 = _frame_rms_db(y0, sr)
    q1, a1, r1 = _frame_rms_db(y1, sr)
    n = min(len(r0), len(r1))
    if n > 1:
        corr = float(np.corrcoef(np.log(r0[:n] + 1e-9), np.log(r1[:n] + 1e-9))[0, 1])
        if not np.isfinite(corr):
            corr = 0.0
    else:
        corr = 0.0
    return {
        "sr": int(sr),
        "frames_in": int(len(r0)), "frames_out": int(len(r1)),
        "quiet_db_in": round(q0, 2), "quiet_db_out": round(q1, 2),
        "active_db_in": round(a0, 2), "active_db_out": round(a1, 2),
        "quiet_change_db": round(q1 - q0, 2),
        "active_change_db": round(a1 - a0, 2),
        "relative_quiet_suppression_db": round((q1 - q0) - (a1 - a0), 2),
        "envelope_log_corr": round(corr, 4),
    }


def restore_audio(input_path, output_path, preset="dereverb", model=None, stem=None,
                  model_dir=None, separator_factory=None) -> dict:
    """Restore one stem file and write the cleaned audio to output_path."""
    input_path = Path(input_path)
    output_path = Path(output_path)
    if not input_path.exists():
        raise RestorationError(f"input audio not found: {input_path}")
    model_name, target_stem, preset_name = resolve_preset(preset, model, stem)
    factory = separator_factory or import_audio_separator()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="camelot_restore_") as td:
        kwargs = {"output_dir": td, "output_format": "WAV", "output_single_stem": target_stem}
        if model_dir:
            kwargs["model_file_dir"] = str(model_dir)
        try:
            sep = factory(**kwargs)
            sep.load_model(model_filename=model_name)
            files = sep.separate(str(input_path))
        except (RestorationError, SeparationError):
            raise
        except Exception as e:
            raise RestorationError(f"restoration failed for {input_path} ({model_name}): {e}")
        if isinstance(files, str):
            files = [files]
        candidates = []
        for f in files or []:
            p = Path(f)
            if not p.is_absolute():
                p = Path(td) / p
            if not p.exists():
                hits = list(Path(td).rglob(Path(f).name))
                if hits:
                    p = hits[0]
            if p.exists():
                candidates.append(p)
        if not candidates:
            # Fall back to any WAV written by the separator in the temp folder.
            candidates = sorted(Path(td).rglob("*.wav"))
        if not candidates:
            raise RestorationError(f"restoration produced no output for {input_path}")
        selected = _pick_target_file(candidates, target_stem)
        try:
            import soundfile as sf
            y, sr = sf.read(str(selected), dtype="float32", always_2d=False)
            if y.size == 0:
                raise RestorationError(f"restoration produced empty audio for {input_path}")
            sf.write(str(output_path), y, sr)
        except RestorationError:
            raise
        except Exception as e:
            raise RestorationError(f"cannot write restored audio {output_path}: {e}")
    return {"output": str(output_path), "selected_source": str(selected),
            "model": model_name, "target_stem": target_stem, "preset": preset_name}


def parse_stems_arg(value) -> list[str]:
    if isinstance(value, (list, tuple)):
        parts = [str(x).strip().lower() for x in value if str(x).strip()]
    else:
        parts = [p.strip().lower() for p in str(value or "").split(",") if p.strip()]
    if not parts:
        raise RestorationError("no stems selected; use vocals or a comma list of stems")
    if "all" in parts:
        return ["all"]
    bad = [p for p in parts if p not in VALID_STEMS]
    if bad:
        raise RestorationError(f"unknown stem(s) {bad}; choices: {', '.join(VALID_STEMS)} or all")
    out = []
    for p in parts:
        if p not in out:
            out.append(p)
    return out


def restore_stems_root(root, output_dir=None, preset="dereverb", stems="vocals",
                       model=None, stem=None, model_dir=None,
                       separator_factory=None, overwrite=False, log=print) -> dict:
    """Restore selected stems for every song under root into a restored root."""
    from camelot_mashup import find_songs

    root = Path(root)
    if not root.exists() or not root.is_dir():
        raise RestorationError(f"stems root not found: {root}")
    songs = find_songs(root)
    if not songs:
        raise RestorationError(f"no song folders found under {root}")
    selected_stems = parse_stems_arg(stems)
    model_name, target_stem, preset_name = resolve_preset(preset, model, stem)
    factory = separator_factory or import_audio_separator()
    output_root = Path(output_dir) if output_dir else post_paths.restored_root(root)
    output_root.mkdir(parents=True, exist_ok=True)

    agg = {
        "post_path": post_paths.POST_PATH_RESTORATION,
        "source_root": str(root),
        "restored_root": str(output_root),
        "preset": preset_name,
        "model": model_name,
        "target_stem": target_stem,
        "stems_requested": selected_stems,
        "note": "Restoration is the post-isolation cleanup path. Saturation runs later "
                "on rendered mixes and is stored separately with _SATURATION_ filenames.",
        "songs": {},
    }
    failed = 0
    for song in songs:
        name = song["name"]
        outdir = output_root / name
        manifest_path = outdir / post_paths.RESTORATION_MANIFEST
        if manifest_path.exists() and not overwrite:
            log(f"SKIP {name}: {manifest_path} exists (use --overwrite)")
            try:
                agg["songs"][name] = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                pass
            continue
        outdir.mkdir(parents=True, exist_ok=True)
        song_stems = song["stems"]
        kinds_present = list(song_stems)
        restore_kinds = set(kinds_present) if selected_stems == ["all"] else set(selected_stems)
        restored, copied, files = [], [], {}
        try:
            for kind, src in song_stems.items():
                if kind in restore_kinds:
                    dst = outdir / f"{kind}.wav"
                    rec = restore_audio(src, dst, preset=preset_name, model=model_name,
                                        stem=target_stem, model_dir=model_dir,
                                        separator_factory=factory)
                    rec["preset"] = preset_name
                    rec["model"] = model_name
                    rec["target_stem"] = target_stem
                    rec["stem"] = kind
                    rec["source"] = str(src)
                    restored.append(rec)
                    files[kind] = str(dst)
                else:
                    dst = outdir / Path(src).name
                    shutil.copy2(src, dst)
                    copied.append({"stem": kind, "source": str(src), "output": str(dst)})
                    files[kind] = str(dst)
        except Exception as e:
            failed += 1
            log(f"ERROR {name}: {e}")
            continue
        if not restored:
            log(f"SKIP {name}: none of the requested stems {selected_stems} are present "
                f"(available: {', '.join(kinds_present)})")
            continue
        manifest = {
            "post_path": post_paths.POST_PATH_RESTORATION,
            "song": name,
            "source_root": str(root),
            "restored_root": str(output_root),
            "preset": preset_name,
            "model": model_name,
            "target_stem": target_stem,
            "restored_stems": [r["stem"] for r in restored],
            "copied_stems": [c["stem"] for c in copied],
            "files": files,
            "restored": restored,
            "copied": copied,
            "note": "Restoration only. No saturation or tape DSP was applied to these stems.",
        }
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        agg["songs"][name] = manifest
        log(f"restored {name}: {', '.join(manifest['restored_stems'])} "
            f"({preset_name}, {model_name}) -> {outdir}")
    if failed:
        raise RestorationError(f"restoration failed for {failed} song(s)")
    (output_root / post_paths.RESTORATION_ROOT_MANIFEST).write_text(
        json.dumps(agg, indent=2), encoding="utf-8")
    return agg


def main(argv=None) -> int:
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(
        prog="camelot-mashup restore",
        description="Restoration post-isolation path: clean isolated stems with audio-separator models.")
    ap.add_argument("root", type=Path, help="stems root (vocals plus drums/bass/other or no_vocals)")
    ap.add_argument("--preset", default=cfg["restoration_preset"],
                    choices=sorted(RESTORATION_PRESETS),
                    help="restoration model preset (default: %(default)s)")
    ap.add_argument("--model", default=None,
                    help="custom audio-separator model filename (requires --stem)")
    ap.add_argument("--stem", default=None,
                    help="target clean stem name for a custom --model, e.g. dry or noreverb")
    ap.add_argument("--stems", default=cfg["restoration_stems"],
                    help="comma-separated stems to restore, or all (default: %(default)s)")
    ap.add_argument("--output-dir", type=Path, default=None,
                    help="restored root (default: <root>_RESTORED)")
    ap.add_argument("--model-dir", default=cfg["separator_model_dir"],
                    help="audio-separator model cache folder")
    ap.add_argument("--overwrite", action="store_true",
                    help="restore songs that already have a restoration.json")
    args = ap.parse_args(argv)

    if not args.root.exists() or not args.root.is_dir():
        print(f"error: stems root not found: {args.root}", file=sys.stderr)
        return 2
    try:
        parse_stems_arg(args.stems)
    except RestorationError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.model and not args.stem:
        print("error: --stem is required when --model is used", file=sys.stderr)
        return 2
    try:
        import_audio_separator()
    except SeparationError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    try:
        agg = restore_stems_root(
            args.root, output_dir=args.output_dir, preset=args.preset,
            stems=args.stems, model=args.model, stem=args.stem,
            model_dir=args.model_dir or None, overwrite=args.overwrite)
    except (RestorationError, SeparationError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"error: restoration failed: {e}", file=sys.stderr)
        return 1
    print(f"restoration post path: {len(agg['songs'])} song(s) -> {agg['restored_root']} "
          f"[{agg['preset'] or 'custom'}: {agg['model']}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
