"""Built-in and custom workflow presets with a small CLI scripting engine.

A workflow is a JSON object with metadata, an input kind and an ordered list of
steps. Each step names a capability of this package (create acapella, create
instrumental, full stem separation, analyze, detect BPM, detect key, restore,
score and render) and carries typed parameters with defaults.

Run presets from the CLI:

    python cli.py workflow list
    python cli.py workflow show batch-mashup-clean
    python cli.py workflow run batch-mashup-clean --input my-stems --output-dir out
    python cli.py workflow run single-acapella --input song.wav --output-dir out \\
        --set acapella.backend=demucs

Custom workflows are JSON files that can be run with the same command, edited
with `workflow export`, or built visually with `python cli.py workflow editor`.
"""
from __future__ import annotations

import argparse
import copy
import io
import json
import re
import shutil
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

import config as cfgmod
import post_paths

WORKFLOW_VERSION = 1
CATEGORIES = ["Single File Process", "Batch Process"]
SUBCATEGORIES = ["Acapella", "Instrumental", "Restore", "Analysis", "Mashup"]
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aif", ".aiff"}


class WorkflowError(RuntimeError):
    """Workflow validation or execution failed."""


STEP_TYPES = {
    "create_acapella": {
        "label": "Create acapella",
        "description": "Isolate the vocal from a song with audio-separator or Demucs and write <name>_acapella.wav.",
        "mode": "audio",
        "params": {
            "backend": {"type": "choice", "choices": ["audio-separator", "demucs"], "default": "audio-separator",
                        "help": "Separation backend."},
            "model": {"type": "str", "default": "UVR_MDXNET_KARA_2.onnx",
                      "help": "audio-separator model or Demucs model name."},
            "preset": {"type": "str", "default": "", "help": "Optional audio-separator ensemble preset."},
            "model_dir": {"type": "str", "default": "", "help": "Model cache folder (empty = config or default)."},
            "format": {"type": "choice", "choices": ["wav", "flac"], "default": "wav",
                       "help": "Temporary separation format; the final acapella is always WAV."},
            "demucs_python": {"type": "str", "default": "", "help": "Python executable with Demucs installed."},
        },
    },
    "create_instrumental": {
        "label": "Create instrumental",
        "description": "Isolate the instrumental from a song with audio-separator or Demucs and write <name>_instrumental.wav.",
        "mode": "audio",
        "params": {
            "backend": {"type": "choice", "choices": ["audio-separator", "demucs"], "default": "audio-separator"},
            "model": {"type": "str", "default": "UVR_MDXNET_KARA_2.onnx"},
            "preset": {"type": "str", "default": ""},
            "model_dir": {"type": "str", "default": ""},
            "format": {"type": "choice", "choices": ["wav", "flac"], "default": "wav",
                       "help": "Temporary separation format; the final instrumental is always WAV."},
            "demucs_python": {"type": "str", "default": ""},
        },
    },
    "full_stem_separation": {
        "label": "Full stem separation",
        "description": "Separate a full song into vocals, drums, bass and other stems under stems/<name>/.",
        "mode": "audio",
        "params": {
            "backend": {"type": "choice", "choices": ["audio-separator", "demucs"], "default": "audio-separator"},
            "model": {"type": "str", "default": "htdemucs.yaml"},
            "preset": {"type": "str", "default": ""},
            "model_dir": {"type": "str", "default": ""},
            "format": {"type": "choice", "choices": ["wav", "flac"], "default": "wav"},
            "demucs_python": {"type": "str", "default": ""},
        },
    },
    "analyze_stems": {
        "label": "Analyze stems",
        "description": "Detect BPM, key, triad summary, beat grid and vocal phrases; optionally write analysis sidecars.",
        "mode": "any",
        "params": {
            "source": {"type": "choice", "choices": ["auto", "stems", "restored"], "default": "auto"},
            "write_sidecars": {"type": "bool", "default": True},
        },
    },
    "detect_bpm": {
        "label": "Detect BPM",
        "description": "Record BPM per song from analysis (runs analysis first if needed).",
        "mode": "any",
        "params": {
            "source": {"type": "choice", "choices": ["auto", "stems", "restored"], "default": "auto"},
        },
    },
    "detect_key": {
        "label": "Detect key",
        "description": "Record Camelot key and triad candidates per song from analysis.",
        "mode": "any",
        "params": {
            "source": {"type": "choice", "choices": ["auto", "stems", "restored"], "default": "auto"},
        },
    },
    "restore_stem": {
        "label": "Restore stem",
        "description": "Restoration cleanup path (denoise/de-reverb) on isolated stems or a single vocal file. Separate from saturation.",
        "mode": "any",
        "params": {
            "preset": {"type": "str", "default": "dereverb",
                       "help": "dereverb, dereverb_light, denoise, denoise_aggressive, dereverb_echo, dereverb_vr."},
            "stems": {"type": "str", "default": "vocals", "help": "Comma list or all."},
            "model": {"type": "str", "default": "", "help": "Custom audio-separator model (requires stem)."},
            "stem": {"type": "str", "default": "", "help": "Target clean stem for custom --model."},
            "model_dir": {"type": "str", "default": ""},
        },
    },
    "score_render": {
        "label": "Score and render pairs",
        "description": "Pair compatible vocal and instrumental songs, render mixes and optionally write CSV and Drift DJ Zero packages.",
        "mode": "stems",
        "params": {
            "source": {"type": "choice", "choices": ["auto", "stems", "restored"], "default": "auto"},
            "top": {"type": "int", "default": 5, "min": 1, "max": 100},
            "variant": {"type": "choice",
                        "choices": ["clean", "warm_cassette", "vintage_reel", "dusty_drifter",
                                    "overdriven_crush", "vaporwave_slowdown", "all"],
                        "default": "clean",
                        "help": "Post-mix path: clean or an opt-in saturation variant."},
            "max_stretch_pct": {"type": "float", "default": 25.0, "min": 0.0, "max": 100.0},
            "duck_db": {"type": "float", "default": 2.8, "min": 0.0, "max": 24.0},
            "stem_mode": {"type": "choice",
                          "choices": ["vocal_on_inst", "vocal_plus_drums", "drum_swap", "auto"],
                          "default": "vocal_on_inst"},
            "warp": {"type": "bool", "default": False},
            "write_sidecars": {"type": "bool", "default": True},
            "zero_export": {"type": "bool", "default": True},
            "device_dir": {"type": "str", "default": "/media/usb0/ZeroMashups"},
            "playlist": {"type": "str", "default": "Zero Mashups"},
            "render_subdir": {"type": "str", "default": "renders"},
        },
    },
    "bounce_stems": {
        "label": "Bounce selected stems to mixdown",
        "description": "Separate a full song (or read a song folder), tick specific stems, apply optional per-stem healing or saturation, and bounce one mixdown as WAV, MP3, FLAC or AAC.",
        "mode": "any",
        "params": {
            "stems": {"type": "multichoice",
                      "choices": ["all", "vocals", "no_vocals", "drums", "bass", "other"],
                      "default": ["all"],
                      "help": "Stems to bounce. all uses every stem present; otherwise tick specific stems."},
            "heal": {"type": "str", "default": "",
                     "help": "Per-stem restoration cleanup, e.g. vocals=dereverb,drums=denoise. Empty = off."},
            "saturation": {"type": "str", "default": "",
                           "help": "Per-stem tape saturation, e.g. drums=warm_cassette. Empty or clean = off."},
            "format": {"type": "choice", "choices": ["wav", "mp3", "flac", "aac"], "default": "wav",
                       "help": "Mixdown format. aac writes an .m4a file."},
            "backend": {"type": "choice", "choices": ["audio-separator", "demucs"], "default": "audio-separator",
                        "help": "Separator backend when the input is a full song file."},
            "model": {"type": "str", "default": "htdemucs.yaml",
                      "help": "audio-separator model or Demucs model name."},
            "preset": {"type": "str", "default": "", "help": "Optional audio-separator ensemble preset."},
            "model_dir": {"type": "str", "default": "", "help": "Separator and restoration model cache folder."},
            "demucs_python": {"type": "str", "default": "", "help": "Python executable with Demucs installed."},
            "output_name": {"type": "str", "default": "", "help": "Optional output base name (single file input)."},
        },
    },
}


def _step(step_id, step_type, params=None, label=None, x=None, y=None):
    spec = STEP_TYPES[step_type]
    merged = {k: copy.deepcopy(v["default"]) for k, v in spec["params"].items()}
    merged.update(copy.deepcopy(params or {}))
    d = {"id": step_id, "type": step_type, "label": label or spec["label"], "params": merged}
    if x is not None:
        d["x"] = int(x)
    if y is not None:
        d["y"] = int(y)
    return d


def _wf(wf_id, name, description, category, subcategory, input_kind, steps, batch=None):
    if batch is None:
        batch = category == "Batch Process"
    laid = []
    for i, s in enumerate(steps):
        s = dict(s)
        if "x" not in s:
            s["x"] = 40 + i * 210
        if "y" not in s:
            s["y"] = 90 + (i % 2) * 90
        laid.append(s)
    return {
        "id": wf_id, "version": WORKFLOW_VERSION, "name": name, "description": description,
        "category": category, "subcategory": subcategory, "input_kind": input_kind,
        "batch": bool(batch), "steps": laid,
    }


BUILTIN_WORKFLOWS = {
    wf["id"]: wf for wf in [
        _wf("single-acapella", "Create acapella from a song",
            "Separate one full song and save the isolated vocal as <name>_acapella.wav.",
            "Single File Process", "Acapella", "audio",
            [_step("acapella", "create_acapella", {"model": "UVR_MDXNET_KARA_2.onnx"})]),
        _wf("single-instrumental", "Create instrumental from a song",
            "Separate one full song and save the backing as <name>_instrumental.wav.",
            "Single File Process", "Instrumental", "audio",
            [_step("instrumental", "create_instrumental", {"model": "UVR_MDXNET_KARA_2.onnx"})]),
        _wf("single-stems-analyze", "Full stem separation plus BPM and key",
            "Separate one song into four stems, analyze them, and report BPM and key.",
            "Single File Process", "Analysis", "audio",
            [_step("separate", "full_stem_separation", {"model": "htdemucs.yaml"}),
             _step("analyze", "analyze_stems", {"write_sidecars": True}),
             _step("bpm", "detect_bpm", {}),
             _step("key", "detect_key", {})]),
        _wf("single-restore-vocal", "De-reverb a vocal or acapella file",
            "Run the restoration path on one isolated vocal or acapella file and write <name>_restored.wav.",
            "Single File Process", "Restore", "audio",
            [_step("restore", "restore_stem", {"preset": "dereverb"})]),
        _wf("single-song-separate-restore", "Separate a song and de-reverb its vocal",
            "Separate one full song into stems, then restore (de-reverb) the vocal stem into stems_restored/.",
            "Single File Process", "Restore", "audio",
            [_step("separate", "full_stem_separation", {"model": "htdemucs.yaml"}),
             _step("restore", "restore_stem", {"preset": "dereverb", "stems": "vocals"})]),
        _wf("batch-acapellas", "Batch: acapellas from a folder of songs",
            "Run create_acapella on every audio file in a folder; writes <name>/<name>_acapella.wav per song.",
            "Batch Process", "Acapella", "audio",
            [_step("acapella", "create_acapella", {"model": "UVR_MDXNET_KARA_2.onnx"})]),
        _wf("batch-instrumentals", "Batch: instrumentals from a folder of songs",
            "Run create_instrumental on every audio file in a folder; writes <name>/<name>_instrumental.wav per song.",
            "Batch Process", "Instrumental", "audio",
            [_step("instrumental", "create_instrumental", {"model": "UVR_MDXNET_KARA_2.onnx"})]),
        _wf("batch-restore-vocals", "Batch: de-reverb vocal stems in a stems folder",
            "Run the restoration path on the vocal stem of every song in a stems root; writes a restored root.",
            "Batch Process", "Restore", "stems_root",
            [_step("restore", "restore_stem", {"preset": "dereverb", "stems": "vocals"})]),
        _wf("batch-analyze", "Batch: analyze BPM, key and beat grid",
            "Analyze every song folder in a stems root, write sidecars and BPM/key JSON reports.",
            "Batch Process", "Analysis", "stems_root",
            [_step("analyze", "analyze_stems", {"write_sidecars": True}),
             _step("bpm", "detect_bpm", {}),
             _step("key", "detect_key", {})]),
        _wf("batch-mashup-clean", "Batch: score and render top pairs (clean)",
            "Analyze a stems root, score compatible pairs, render the top pairs clean, write CSV and Zero package.",
            "Batch Process", "Mashup", "stems_root",
            [_step("analyze", "analyze_stems", {"write_sidecars": True}),
             _step("render", "score_render", {"top": 5, "variant": "clean", "zero_export": True,
                                              "max_stretch_pct": 25.0, "duck_db": 2.8, "warp": False})]),
        _wf("batch-mashup-saturation", "Batch: score and render top pairs (saturation opt-in)",
            "Same as batch-mashup-clean but applies the warm_cassette saturation variant to rendered mixes.",
            "Batch Process", "Mashup", "stems_root",
            [_step("analyze", "analyze_stems", {"write_sidecars": True}),
             _step("render", "score_render", {"top": 5, "variant": "warm_cassette", "zero_export": False,
                                              "max_stretch_pct": 25.0, "duck_db": 2.8, "warp": False})]),
        _wf("single-stem-mixdown", "Bounce selected stems from a song to one mixdown",
            "Separate one full song with the Camelot stem separator, then bounce all or selected stems into <name>_MIXDOWN.wav.",
            "Single File Process", "Mashup", "audio",
            [_step("bounce", "bounce_stems", {"stems": ["all"], "format": "wav"})]),
        _wf("batch-stem-mixdowns", "Batch: bounce selected stems from full songs",
            "Separate every audio file in a folder and bounce all or selected stems into <name>_MIXDOWN.wav per song.",
            "Batch Process", "Mashup", "audio",
            [_step("bounce", "bounce_stems", {"stems": ["all"], "format": "wav"})]),
        _wf("batch-stems-mixdowns", "Batch: bounce selected stems from a stems root",
            "Read every song folder in a stems root without separating again and bounce all or selected stems into mixdowns/<song>/.",
            "Batch Process", "Mashup", "stems_root",
            [_step("bounce", "bounce_stems", {"stems": ["all"], "format": "wav"})]),
    ]
}


def _safe_name(path) -> str:
    name = Path(path).stem.strip() or "item"
    return re.sub(r'[<>:"/\\|?*]+', "_", name)


def coerce_param(spec: dict, raw):
    kind = spec.get("type", "str")
    if kind == "bool":
        if isinstance(raw, bool):
            return raw
        s = str(raw).strip().lower()
        if s in ("1", "true", "yes", "on"):
            return True
        if s in ("0", "false", "no", "off"):
            return False
        raise WorkflowError(f"expected true or false, got {raw!r}")
    if kind == "int":
        try:
            v = int(str(raw).strip())
        except ValueError:
            raise WorkflowError(f"expected a whole number, got {raw!r}")
        if "min" in spec and v < spec["min"]:
            raise WorkflowError(f"must be >= {spec['min']}")
        if "max" in spec and v > spec["max"]:
            raise WorkflowError(f"must be <= {spec['max']}")
        return v
    if kind == "float":
        try:
            v = float(str(raw).strip())
        except ValueError:
            raise WorkflowError(f"expected a number, got {raw!r}")
        if "min" in spec and v < spec["min"]:
            raise WorkflowError(f"must be >= {spec['min']}")
        if "max" in spec and v > spec["max"]:
            raise WorkflowError(f"must be <= {spec['max']}")
        return v
    if kind == "choice":
        v = str(raw)
        if v not in spec.get("choices", []):
            raise WorkflowError(f"must be one of {spec['choices']}, got {v!r}")
        return v
    if kind == "multichoice":
        choices = list(spec.get("choices", []))
        if isinstance(raw, (list, tuple)):
            parts = [str(x).strip().lower() for x in raw if str(x).strip()]
        else:
            parts = [p.strip().lower() for p in str(raw).split(",") if p.strip()]
        if not parts:
            raise WorkflowError(f"select at least one of {choices}")
        bad = [p for p in parts if p not in choices]
        if bad:
            raise WorkflowError(f"unknown choice(s) {bad}; choices: {choices}")
        out = []
        for p in parts:
            if p not in out:
                out.append(p)
        return out
    return str(raw)


def normalize_workflow(wf: dict) -> dict:
    """Validate a workflow and fill step param defaults. Returns a copy."""
    if not isinstance(wf, dict):
        raise WorkflowError("workflow must be a JSON object")
    w = copy.deepcopy(wf)
    w.setdefault("id", _safe_name(w.get("name", "workflow")))
    w.setdefault("version", WORKFLOW_VERSION)
    w.setdefault("name", w["id"])
    w.setdefault("description", "")
    cat = w.get("category", "Single File Process")
    if cat not in CATEGORIES:
        raise WorkflowError(f"category must be one of {CATEGORIES}")
    w["category"] = cat
    w.setdefault("subcategory", "Analysis")
    if w["subcategory"] not in SUBCATEGORIES:
        raise WorkflowError(f"subcategory must be one of {SUBCATEGORIES}")
    w["input_kind"] = w.get("input_kind", "audio")
    if w["input_kind"] not in ("audio", "stems_root"):
        raise WorkflowError("input_kind must be audio or stems_root")
    w.setdefault("batch", cat == "Batch Process")
    steps = w.get("steps") or []
    if not isinstance(steps, list) or not steps:
        raise WorkflowError("workflow needs at least one step")
    seen = set()
    norm_steps = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            raise WorkflowError(f"step {i + 1} must be an object")
        stype = s.get("type")
        if stype not in STEP_TYPES:
            raise WorkflowError(f"step {i + 1}: unknown type {stype!r}; choices: {sorted(STEP_TYPES)}")
        sid = s.get("id") or f"{stype}_{i + 1}"
        if not re.match(r"^[A-Za-z0-9_-]+$", str(sid)):
            raise WorkflowError(f"step id {sid!r} may only contain letters, digits, underscore and hyphen")
        if sid in seen:
            raise WorkflowError(f"duplicate step id {sid!r}")
        seen.add(sid)
        spec = STEP_TYPES[stype]
        params = {k: copy.deepcopy(v["default"]) for k, v in spec["params"].items()}
        extra = s.get("params") or {}
        if not isinstance(extra, dict):
            raise WorkflowError(f"step {sid}: params must be an object")
        for k, v in extra.items():
            if k not in spec["params"]:
                raise WorkflowError(f"step {sid}: unknown param {k!r}; valid: {sorted(spec['params'])}")
            params[k] = coerce_param(spec["params"][k], v)
        if stype == "bounce_stems":
            import stem_bounce
            try:
                stem_bounce.validate_effects(params["stems"], params["heal"], params["saturation"])
            except stem_bounce.BounceError as e:
                raise WorkflowError(f"step {sid}: {e}")
        ns = {"id": sid, "type": stype, "label": s.get("label") or spec["label"], "params": params}
        for k in ("x", "y"):
            if k in s:
                try:
                    ns[k] = int(s[k])
                except (TypeError, ValueError):
                    ns[k] = 0
        norm_steps.append(ns)
    if w["input_kind"] == "stems_root":
        for s in norm_steps:
            if STEP_TYPES[s["type"]]["mode"] == "audio":
                raise WorkflowError(
                    f"step {s['id']!r} ({s['type']}) needs an audio file input; "
                    "use input_kind 'audio' or remove that step from a stems_root workflow")
    else:
        seen_audio_source = False
        for s in norm_steps:
            if s["type"] == "full_stem_separation":
                seen_audio_source = True
            if s["type"] == "score_render" and not seen_audio_source:
                raise WorkflowError(
                    f"step {s['id']!r} (score_render) needs a stems root; "
                    "add full_stem_separation before it or use a stems_root workflow")
    w["steps"] = norm_steps
    return w


def apply_overrides(wf: dict, overrides: list[str] | None) -> dict:
    """Apply STEP.PARAM=VALUE overrides to a normalized workflow copy."""
    w = normalize_workflow(wf)
    by_id = {s["id"]: s for s in w["steps"]}
    for item in overrides or []:
        if "=" not in item:
            raise WorkflowError(f"override must be STEP.PARAM=VALUE, got {item!r}")
        key, raw = item.split("=", 1)
        if "." not in key:
            raise WorkflowError(f"override key must be STEP.PARAM, got {key!r}")
        sid, pname = key.split(".", 1)
        if sid not in by_id:
            raise WorkflowError(f"unknown step id {sid!r}; valid: {sorted(by_id)}")
        step = by_id[sid]
        spec = STEP_TYPES[step["type"]]["params"]
        if pname not in spec:
            raise WorkflowError(f"unknown param {pname!r} for step {sid!r}; valid: {sorted(spec)}")
        step["params"][pname] = coerce_param(spec[pname], raw)
    return normalize_workflow(w)


def get_workflow(identifier: str) -> dict:
    """Resolve a built-in workflow id or a path to a workflow JSON file."""
    if identifier in BUILTIN_WORKFLOWS:
        return normalize_workflow(BUILTIN_WORKFLOWS[identifier])
    p = Path(identifier).expanduser()
    if p.exists() and p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except Exception as e:
            raise WorkflowError(f"cannot read workflow JSON {p}: {e}")
        return normalize_workflow(raw)
    raise WorkflowError(f"unknown workflow preset {identifier!r}; choose from {sorted(BUILTIN_WORKFLOWS)} or pass a JSON file")


def _log_stream(log):
    class _Stream(io.TextIOBase):
        def __init__(self):
            self._buf = ""

        def write(self, s):
            s = str(s)
            self._buf += s
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                if line.strip():
                    log(line)
            return len(s)

        def flush(self):
            if self._buf.strip():
                log(self._buf.strip())
                self._buf = ""
    return _Stream()


def _norm_model_for_backend(params: dict, default_model: str) -> str:
    backend = params.get("backend") or cfgmod.get("separation_backend")
    model = params.get("model") or default_model
    if backend == "demucs" and (not model or model.lower().endswith((".onnx", ".yaml", ".ckpt", ".pth"))):
        return "htdemucs"
    if backend == "audio-separator" and not model:
        return default_model
    return model


def _run_separation(audio: Path, out_dir: Path, params: dict, ctx: dict, default_model: str, log):
    import separation
    backend = params.get("backend") or cfgmod.get("separation_backend", "audio-separator")
    model = _norm_model_for_backend(params, default_model)
    preset = params.get("preset") or None
    model_dir = params.get("model_dir") or ctx.get("model_dir") or cfgmod.get("separator_model_dir") or None
    if backend == "demucs":
        return separation.separate_with_demucs(
            audio, out_dir, model=model, demucs_python=params.get("demucs_python") or None)
    return separation.separate_with_audio_separator(
        audio, out_dir, model=model, preset=preset, model_dir=model_dir,
        output_format=params.get("format") or "wav")


def _write_wav_copy(src: Path, dst: Path):
    import soundfile as sf
    y, sr = sf.read(str(src), dtype="float32", always_2d=False)
    dst.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(dst), y, sr)


def step_create_acapella(step, ctx, params, log):
    import separation
    audio = Path(ctx["audio"])
    tmp = Path(ctx["workdir"]) / "_tmp" / f"sep_{step['id']}"
    if tmp.exists():
        shutil.rmtree(tmp)
    rec = _run_separation(audio, tmp, params, ctx, "UVR_MDXNET_KARA_2.onnx", log)
    files = rec.get("files") or {}
    vocals = files.get("vocals")
    if not vocals or not Path(vocals).exists():
        raise WorkflowError(f"separation produced no vocals stem for {audio}")
    dest = Path(ctx["workdir"]) / f"{ctx['name']}_acapella.wav"
    _write_wav_copy(Path(vocals), dest)
    shutil.rmtree(tmp, ignore_errors=True)
    log(f"  acapella -> {dest}")
    return {"acapella": str(dest)}


def step_create_instrumental(step, ctx, params, log):
    import numpy as np
    import soundfile as sf
    audio = Path(ctx["audio"])
    tmp = Path(ctx["workdir"]) / "_tmp" / f"sep_{step['id']}"
    if tmp.exists():
        shutil.rmtree(tmp)
    rec = _run_separation(audio, tmp, params, ctx, "UVR_MDXNET_KARA_2.onnx", log)
    files = rec.get("files") or {}
    dest = Path(ctx["workdir"]) / f"{ctx['name']}_instrumental.wav"
    if files.get("no_vocals") and Path(files["no_vocals"]).exists():
        _write_wav_copy(Path(files["no_vocals"]), dest)
    else:
        parts = [Path(files[k]) for k in ("drums", "bass", "other") if files.get(k) and Path(files[k]).exists()]
        if not parts:
            raise WorkflowError(f"separation produced no instrumental or backing stems for {audio}")
        y = None
        sr = None
        for p in parts:
            yy, ss = sf.read(str(p), dtype="float32", always_2d=False)
            if y is None:
                y, sr = yy.copy(), ss
            else:
                n = min(len(y), len(yy))
                y = y[:n] + yy[:n]
        peak = float(np.max(np.abs(y))) if len(y) else 0.0
        if peak > 0:
            y = (y * (0.98 / peak)).astype(np.float32)
        sf.write(str(dest), y, sr)
    shutil.rmtree(tmp, ignore_errors=True)
    log(f"  instrumental -> {dest}")
    return {"instrumental": str(dest)}


def step_full_stem_separation(step, ctx, params, log):
    audio = Path(ctx["audio"])
    stems_root = Path(ctx["workdir"]) / "stems"
    song_dir = stems_root / ctx["name"]
    stems_root.mkdir(parents=True, exist_ok=True)
    rec = _run_separation(audio, song_dir, params, ctx, "htdemucs.yaml", log)
    log(f"  stems -> {song_dir} ({', '.join(sorted(rec.get('files', {})))})")
    return {"stems_root": str(stems_root), "stems_song": str(song_dir),
            "separation": rec}


def _select_analysis_root(ctx, params):
    source = params.get("source", "auto")
    stems = ctx.get("stems_root")
    restored = ctx.get("restored_root")
    if source == "restored":
        if not restored:
            raise WorkflowError("restored source requested but no restored_root artifact exists")
        return Path(restored)
    if source == "stems":
        if not stems:
            raise WorkflowError("stems source requested but no stems_root artifact exists")
        return Path(stems)
    if restored:
        return Path(restored)
    if stems:
        return Path(stems)
    return None


def _analyze_root(root: Path, write_sidecars: bool, log):
    import camelot_mashup as cm
    songs = cm.find_songs(root)
    if not songs:
        raise WorkflowError(f"no song folders found under {root}; expected vocals plus drums/bass/other or no_vocals")
    out = {}
    for s in songs:
        a = cm.analyze_song(s, use_db=False)
        if write_sidecars:
            try:
                cm.sidecar_path(s).write_text(json.dumps(a, indent=2), encoding="utf-8")
            except Exception as e:
                log(f"  warning: could not write sidecar for {s['name']}: {e}")
        dbs = a.get("downbeats") or []
        out[s["name"]] = {
            "bpm": a.get("bpm"), "bpm_source": a.get("bpm_source"),
            "grid_bpm": a.get("grid_bpm"),
            "grid_residual_median_ms": a.get("grid_residual_median_ms"),
            "grid_residual_max_ms": a.get("grid_residual_max_ms"),
            "grid_drift_warning": a.get("grid_drift_warning"),
            "key": a.get("key"), "key_source": a.get("key_source"),
            "triad_key": a.get("triad_key"), "key_major": a.get("key_major"),
            "key_minor": a.get("key_minor"),
            "vocal_segments": len(a.get("vocal_segments") or []),
            "downbeats": len(dbs),
            "first_downbeat_s": round(float(dbs[0]), 3) if dbs else None,
        }
        log(f"  {s['name']}: bpm={out[s['name']]['bpm']} key={out[s['name']]['key']}"
            f"{' DRIFT' if out[s['name']]['grid_drift_warning'] else ''}")
    return out


def _analyze_audio(audio: Path, log):
    import camelot_mashup as cm
    y = cm.load_audio(str(audio), cm.SR)
    bpm = cm.drum_tempo(y, cm.SR)
    tk = cm.sine_triad_key(y, cm.SR) or {}
    info = {
        "bpm": float(bpm), "bpm_source": "FULL_MIX",
        "grid_bpm": None, "grid_residual_median_ms": None, "grid_residual_max_ms": None,
        "grid_drift_warning": False,
        "key": tk.get("camelot"), "key_source": "SINE_TRIAD" if tk.get("camelot") else None,
        "triad_key": tk.get("camelot"), "key_major": tk.get("major_key"), "key_minor": tk.get("minor_key"),
        "vocal_segments": 0, "downbeats": 0, "first_downbeat_s": None,
    }
    log(f"  {_safe_name(audio)} (raw audio): bpm={info['bpm']} key={info['key']}")
    return {_safe_name(audio): info}


def _ensure_analysis(ctx, params, log):
    if ctx.get("analysis"):
        return ctx["analysis"]
    root = _select_analysis_root(ctx, params)
    if root is not None:
        info = _analyze_root(root, bool(params.get("write_sidecars", True)), log)
    elif ctx.get("audio"):
        info = _analyze_audio(Path(ctx["audio"]), log)
    else:
        raise WorkflowError("no stems root or audio input available for analysis")
    ctx["analysis"] = info
    return info


def step_analyze_stems(step, ctx, params, log):
    ctx["analysis"] = None
    info = _ensure_analysis(ctx, params, log)
    dest = Path(ctx["workdir"]) / "analysis.json"
    dest.write_text(json.dumps(info, indent=2), encoding="utf-8")
    return {"analysis": info, "analysis_json": str(dest)}


def step_detect_bpm(step, ctx, params, log):
    info = _ensure_analysis(ctx, params, log)
    data = {name: {"bpm": v.get("bpm"), "bpm_source": v.get("bpm_source"),
                   "grid_bpm": v.get("grid_bpm"),
                   "grid_drift_warning": v.get("grid_drift_warning")}
            for name, v in info.items()}
    dest = Path(ctx["workdir"]) / "bpm.json"
    dest.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for name, v in data.items():
        log(f"  BPM {name}: {v['bpm']} ({v['bpm_source']})")
    return {"bpm": data, "bpm_json": str(dest)}


def step_detect_key(step, ctx, params, log):
    info = _ensure_analysis(ctx, params, log)
    data = {name: {"key": v.get("key"), "key_source": v.get("key_source"),
                   "triad_key": v.get("triad_key"), "key_major": v.get("key_major"),
                   "key_minor": v.get("key_minor")}
            for name, v in info.items()}
    dest = Path(ctx["workdir"]) / "key.json"
    dest.write_text(json.dumps(data, indent=2), encoding="utf-8")
    for name, v in data.items():
        log(f"  KEY {name}: {v['key']} ({v['key_source']})")
    return {"key": data, "key_json": str(dest)}


def step_restore_stem(step, ctx, params, log):
    import restoration
    preset = params.get("preset") or "dereverb"
    stems = params.get("stems") or "vocals"
    model = params.get("model") or None
    target_stem = params.get("stem") or None
    model_dir = params.get("model_dir") or ctx.get("model_dir") or cfgmod.get("separator_model_dir") or None
    stems_root = ctx.get("stems_root")
    if stems_root:
        out_root = Path(ctx["workdir"]) / "restored"
        agg = restoration.restore_stems_root(
            Path(stems_root), output_dir=out_root, preset=preset, stems=stems,
            model=model, stem=target_stem, model_dir=model_dir, overwrite=True, log=log)
        log(f"  restored root -> {out_root}")
        return {"restored_root": str(out_root), "restoration_manifest": str(out_root / post_paths.RESTORATION_ROOT_MANIFEST),
                "restoration_summary": {k: {"restored_stems": v.get("restored_stems"),
                                            "model": v.get("model")}
                                        for k, v in agg.get("songs", {}).items()}}
    target = ctx.get("acapella") or ctx.get("instrumental") or ctx.get("audio")
    if not target:
        raise WorkflowError("restore_stem needs a stems folder or an audio file")
    dest = Path(ctx["workdir"]) / f"{ctx['name']}_restored.wav"
    rec = restoration.restore_audio(Path(target), dest, preset=preset, model=model,
                                    stem=target_stem, model_dir=model_dir)
    log(f"  restored audio -> {dest}")
    return {"restored_audio": str(dest), "restoration": rec}


def _step_score_render(step, ctx, params, log):
    import camelot_mashup as cm
    source = params.get("source", "auto")
    restored = ctx.get("restored_root")
    stems = ctx.get("stems_root")
    if source == "restored":
        root = restored
    elif source == "stems":
        root = stems
    else:
        root = restored or stems
    if not root:
        raise WorkflowError("score_render needs a stems_root or restored_root artifact")
    outdir = Path(ctx["workdir"]) / (params.get("render_subdir") or "renders")
    outdir.mkdir(parents=True, exist_ok=True)
    args = ["score", str(root), "--no-db",
            "--max-stretch-pct", f"{float(params['max_stretch_pct']):g}",
            "--duck-db", f"{float(params['duck_db']):g}",
            "--stem-mode", params["stem_mode"],
            "--top", str(int(params["top"])),
            "--render-dir", str(outdir),
            "--variant", params["variant"]]
    if params.get("write_sidecars", True):
        args.append("--write-sidecars")
    if not params.get("warp", False):
        args.append("--no-warp")
    args += ["--out", str(outdir / "scores.csv")]
    if params.get("zero_export", True):
        args += ["--zero-export-dir", str(outdir / "zero_export"),
                 "--zero-device-music-dir", params.get("device_dir") or "/media/usb0/ZeroMashups",
                 "--zero-playlist", params.get("playlist") or "Zero Mashups"]
    log("  score: python cli.py " + " ".join(args))
    stream = _log_stream(log)
    with redirect_stdout(stream):
        rc = cm.main(args)
    stream.flush()
    if rc != 0:
        raise WorkflowError(f"score_render failed with exit code {rc}")
    artifacts = {"renders": str(outdir), "scores_csv": str(outdir / "scores.csv")}
    if (outdir / "render_manifest.json").exists():
        artifacts["render_manifest"] = str(outdir / "render_manifest.json")
    if params.get("zero_export", True):
        artifacts["zero_export"] = str(outdir / "zero_export")
    return artifacts


def step_bounce_stems(step, ctx, params, log):
    import stem_bounce
    workdir = Path(ctx["workdir"])
    model_dir = params.get("model_dir") or ctx.get("model_dir") or None
    common = dict(
        stems=params["stems"], fmt=params["format"], heal=params["heal"],
        saturation=params["saturation"], backend=params.get("backend") or "audio-separator",
        model=params.get("model") or "htdemucs.yaml", preset=params.get("preset") or "",
        model_dir=model_dir, demucs_python=params.get("demucs_python") or None, log=log)
    if ctx.get("stems_song"):
        workdir.mkdir(parents=True, exist_ok=True)
        records = [stem_bounce.bounce_song(
            Path(ctx["stems_song"]), workdir, name=ctx["name"],
            output_name=params.get("output_name") or None, **common)]
        manifest_dir = workdir
    elif ctx.get("stems_root") and not ctx.get("audio"):
        out_root = workdir / "mixdowns"
        records = stem_bounce.bounce_root(Path(ctx["stems_root"]), out_root, **common)
        manifest_dir = out_root
    else:
        if not ctx.get("audio"):
            raise WorkflowError("bounce_stems needs an audio file or stems root artifact")
        workdir.mkdir(parents=True, exist_ok=True)
        records = [stem_bounce.bounce_song(
            Path(ctx["audio"]), workdir, name=ctx["name"],
            output_name=params.get("output_name") or None, **common)]
        manifest_dir = workdir
    manifest = stem_bounce.write_mixdown_manifest(records, manifest_dir)
    for r in records:
        log(f"  bounce -> {r['output']} ({', '.join(r['selected_stems'])}; {r['format']}; "
            f"post={','.join(r['post_paths'])})")
    artifacts = {"mixdown_manifest": str(manifest),
                 "mixdown_files": [r["output"] for r in records]}
    if len(records) == 1:
        artifacts["mixdown"] = records[0]["output"]
        if records[0].get("separated_dir"):
            artifacts["separated_dir"] = records[0]["separated_dir"]
    else:
        artifacts["mixdowns"] = str(manifest_dir)
    return artifacts


STEP_FUNCS = {
    "create_acapella": step_create_acapella,
    "create_instrumental": step_create_instrumental,
    "full_stem_separation": step_full_stem_separation,
    "analyze_stems": step_analyze_stems,
    "detect_bpm": step_detect_bpm,
    "detect_key": step_detect_key,
    "restore_stem": step_restore_stem,
    "score_render": _step_score_render,
    "bounce_stems": step_bounce_stems,
}


def _json_safe(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items() if k not in ("analysis", "bpm", "key")}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _run_item(wf: dict, item: Path, workdir: Path, model_dir, log, dry_run: bool) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    ctx = {
        "input": str(item), "name": _safe_name(item), "workdir": str(workdir),
        "model_dir": str(model_dir) if model_dir else "",
        "audio": str(item) if wf["input_kind"] == "audio" else None,
        "stems_root": str(item) if wf["input_kind"] == "stems_root" else None,
    }
    record = {"item": str(item), "workdir": str(workdir), "ok": True, "steps": [], "artifacts": {}}
    if dry_run:
        record["planned_steps"] = [{"id": s["id"], "type": s["type"], "label": s["label"],
                                    "params": s["params"]} for s in wf["steps"]]
        return record
    for s in wf["steps"]:
        t0 = time.time()
        step_rec = {"id": s["id"], "type": s["type"], "label": s["label"], "params": s["params"]}
        try:
            out = STEP_FUNCS[s["type"]](s, ctx, s["params"], log) or {}
            if isinstance(out, dict):
                ctx.update(out)
                for k, v in out.items():
                    if isinstance(v, (str, Path)):
                        record["artifacts"][k] = str(v)
            step_rec.update({"ok": True, "secs": round(time.time() - t0, 1)})
        except Exception as e:
            step_rec.update({"ok": False, "error": str(e), "secs": round(time.time() - t0, 1)})
            record["steps"].append(step_rec)
            record["ok"] = False
            record["error"] = f"step {s['id']} ({s['type']}): {e}"
            return record
        record["steps"].append(step_rec)
    return record


def run_workflow(workflow, input_path, output_dir, model_dir=None, log=print,
                 dry_run: bool = False, overrides=None) -> dict:
    """Run a workflow preset id or workflow dict on one input path. Returns a summary dict."""
    base = get_workflow(workflow) if isinstance(workflow, str) else workflow
    wf = apply_overrides(base, overrides) if overrides is not None else normalize_workflow(base)
    inp = Path(input_path).expanduser()
    if not inp.exists():
        raise WorkflowError(f"input not found: {inp}")
    out_root = Path(output_dir).expanduser()
    out_root.mkdir(parents=True, exist_ok=True)
    summary = {"workflow": wf["id"], "name": wf["name"], "category": wf["category"],
               "subcategory": wf["subcategory"], "input": str(inp),
               "output_dir": str(out_root), "dry_run": bool(dry_run), "runs": [], "failures": 0}

    def _log(msg):
        if log:
            log(str(msg))

    if wf["input_kind"] == "stems_root":
        if not inp.is_dir():
            raise WorkflowError(f"this workflow needs a stems folder, got: {inp}")
        runs = [(inp, out_root)]
    else:
        if inp.is_dir():
            if not wf.get("batch"):
                raise WorkflowError("this is a Single File workflow; pass one audio file, not a folder")
            files = sorted(p for p in inp.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXT)
            if not files:
                raise WorkflowError(f"no audio files found in {inp}")
            runs = [(f, out_root / _safe_name(f)) for f in files]
        else:
            if inp.suffix.lower() not in AUDIO_EXT:
                raise WorkflowError(f"unsupported audio input: {inp}")
            runs = [(inp, (out_root / _safe_name(inp)) if wf.get("batch") else out_root)]

    for item, workdir in runs:
        _log(f"== {wf['name']} | {item.name} -> {workdir}")
        rec = _run_item(wf, item, workdir, model_dir, _log, dry_run)
        summary["runs"].append(rec)
        if not rec.get("ok"):
            summary["failures"] += 1
            _log(f"ERROR: {rec.get('error')}")
    if not dry_run:
        (out_root / "workflow_run.json").write_text(json.dumps(_json_safe(summary), indent=2), encoding="utf-8")
    return summary


def _print_list(wfs, as_json=False):
    if as_json:
        print(json.dumps([{k: w[k] for k in ("id", "name", "category", "subcategory", "input_kind", "batch", "description")}
                          for w in wfs], indent=2))
        return
    cur = None
    for w in wfs:
        key = (w["category"], w["subcategory"])
        if key != cur:
            cur = key
            print(f"\n{w['category']} / {w['subcategory']}")
        print(f"  {w['id']:28s} {w['name']}")
        print(f"  {'':28s} steps: {' -> '.join(s['type'] for s in w['steps'])}")


def list_workflows(category=None, subcategory=None):
    out = []
    for w in BUILTIN_WORKFLOWS.values():
        wn = normalize_workflow(w)
        if category and wn["category"] != category:
            continue
        if subcategory and wn["subcategory"] != subcategory:
            continue
        out.append(wn)
    return out


def main(argv=None) -> int:
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(prog="camelot-mashup workflow",
                                 description="Workflow presets, scripting flags and visual editor.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    lp = sub.add_parser("list", help="list workflow presets")
    lp.add_argument("--category", choices=CATEGORIES)
    lp.add_argument("--subcategory", choices=SUBCATEGORIES)
    lp.add_argument("--json", action="store_true")

    sp = sub.add_parser("show", help="show one workflow preset or JSON file")
    sp.add_argument("workflow")
    sp.add_argument("--json", action="store_true")

    ep = sub.add_parser("export", help="export a workflow preset or file to JSON")
    ep.add_argument("workflow")
    ep.add_argument("--out", type=Path, required=True)

    vp = sub.add_parser("validate", help="validate a workflow JSON file or preset id")
    vp.add_argument("workflow")

    stp = sub.add_parser("steps", help="list available step types and parameters")
    stp.add_argument("--json", action="store_true")

    rp = sub.add_parser("run", help="run a workflow preset or JSON file")
    rp.add_argument("workflow")
    rp.add_argument("--input", type=Path, required=True, help="audio file/folder or stems root")
    rp.add_argument("--output-dir", type=Path, default=Path("workflow_output"))
    rp.add_argument("--model-dir", type=Path, default=None)
    rp.add_argument("--set", dest="overrides", action="append", default=[],
                    metavar="STEP.PARAM=VALUE", help="override one step parameter (repeatable)")
    rp.add_argument("--dry-run", action="store_true")
    rp.add_argument("--json", action="store_true")

    edp = sub.add_parser("editor", help="open the visual workflow creator")
    edp.add_argument("--file", type=Path, default=None, help="optional workflow JSON to load")
    edp.add_argument("--output-dir", type=Path, default=Path("workflow_output"))
    args = ap.parse_args(argv)

    if args.cmd == "list":
        _print_list(list_workflows(args.category, args.subcategory), args.json)
        return 0
    if args.cmd == "steps":
        if args.json:
            print(json.dumps(STEP_TYPES, indent=2))
        else:
            for name, spec in STEP_TYPES.items():
                print(f"{name}: {spec['label']} - {spec['description']}")
                for pname, ps in spec["params"].items():
                    extra = f" choices={ps['choices']}" if "choices" in ps else ""
                    rng = ""
                    if "min" in ps or "max" in ps:
                        rng = f" range={ps.get('min')}..{ps.get('max')}"
                    print(f"    {pname}: {ps['type']} default={ps['default']!r}{extra}{rng}")
        return 0
    if args.cmd == "show":
        try:
            wf = get_workflow(args.workflow)
        except WorkflowError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(wf, indent=2))
        else:
            print(f"{wf['id']}: {wf['name']}")
            print(f"  {wf['category']} / {wf['subcategory']} | input_kind={wf['input_kind']} batch={wf['batch']}")
            print(f"  {wf['description']}")
            for i, s in enumerate(wf["steps"], 1):
                print(f"  {i}. [{s['id']}] {s['label']} ({s['type']})")
                for k, v in s["params"].items():
                    print(f"       {k} = {v!r}")
        return 0
    if args.cmd == "export":
        try:
            wf = get_workflow(args.workflow)
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(wf, indent=2), encoding="utf-8")
        except WorkflowError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        print(f"exported {wf['id']} -> {args.out}")
        return 0
    if args.cmd == "validate":
        try:
            wf = get_workflow(args.workflow)
        except WorkflowError as e:
            print(f"INVALID: {e}", file=sys.stderr)
            return 2
        print(f"valid: {wf['id']} ({len(wf['steps'])} step(s))")
        return 0
    if args.cmd == "run":
        try:
            wf = get_workflow(args.workflow)
            wf = apply_overrides(wf, args.overrides)
            summary = run_workflow(wf, args.input, args.output_dir, model_dir=args.model_dir,
                                   log=(lambda m: None) if args.json else print,
                                   dry_run=args.dry_run)
        except WorkflowError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(_json_safe(summary), indent=2))
        elif args.dry_run:
            for run in summary["runs"]:
                print(f"dry run: {run['item']} -> {run['workdir']}")
                for s in run.get("planned_steps", []):
                    print(f"  [{s['id']}] {s['type']} {s['params']}")
        else:
            print(f"workflow {wf['id']}: {len(summary['runs']) - summary['failures']}/{len(summary['runs'])} run(s) ok; output -> {summary['output_dir']}")
        return 1 if summary["failures"] else 0
    if args.cmd == "editor":
        try:
            import workflow_editor
        except Exception as e:
            print(f"error: cannot load visual workflow editor: {e}", file=sys.stderr)
            return 1
        return workflow_editor.main(file=str(args.file) if args.file else None,
                                    output_dir=str(args.output_dir))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
