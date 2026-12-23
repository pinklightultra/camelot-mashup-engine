"""Dynamic bar-grid and VOX-marker generation from Whisper transcription.

For songs without existing *_vocal_song_labels.txt marker files:
1. Transcribe vocal stem with Whisper (word-level timestamps)
2. Group words into phrases by silence gaps
3. Estimate bar grid from phrase structure + drum-stem downbeats
4. Detect VOX entries with pickup measurements
5. Output *_vocal_song_labels.txt matching existing format

Output format (tab-separated, one per line):
    start_time\tend_time\tlabel
    where label is one of:
    - "PHRASE16 Bar N" — start of a 16-bar phrase
    - "PHRASE8 Bar N" — start of an 8-bar phrase
    - "Bar N" — every bar boundary
    - "VOX: vocal enters bar N beat M, pickup starts beat X.Y of bar Z"
      — vocal entry with bar/beat/pickup detail

The bar grid and VOX entries are the alignment ground truth used by
camelot_mashup.py for downbeat/pickup-preserving vocal placement.

CUDA note: If the current Python process doesn't have CUDA torch (e.g. main
Python 3.11 on this machine is CPU-only), transcription falls back to the
CUDA venv at F:\alien-voice-training-env\.venv\Scripts\python.exe which has
torch 2.5.1+cu121 + whisper on the GTX 980 Ti.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

SR = 22050
HOP = 512

# CUDA venv path (has torch+cu121 + whisper on GTX 980 Ti)
_CUDA_VENV_PY = r"F:\alien-voice-training-env\.venv\Scripts\python.exe"

try:
    import whisper
    _WHISPER_AVAILABLE = True
    try:
        import torch
        _CUDA_AVAILABLE = bool(torch.cuda.is_available())
    except Exception:
        _CUDA_AVAILABLE = False
except Exception:
    _WHISPER_AVAILABLE = False
    _CUDA_AVAILABLE = False

_whisper_model: object | None = None
_whisper_model_name: str | None = None
_whisper_model_device: str | None = None


def _cuda_transcribe_subprocess(vocal_path: str, model_name: str) -> list:
    """Run Whisper transcription in the CUDA venv subprocess."""
    script = r"""
import sys, json, soundfile as sf, librosa, whisper
vocal_path = sys.argv[1]
model_name = sys.argv[2]
model = whisper.load_model(model_name, device="cuda")
audio, sr = sf.read(vocal_path, dtype="float32")
if sr != 16000:
    audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
if audio.ndim > 1:
    audio = audio.mean(axis=1)
result = model.transcribe(audio, word_timestamps=True, verbose=False, fp16=False)
words = []
for seg in result.get("segments", []):
    for w in seg.get("words", []):
        words.append({"word": w["word"].strip(), "start": float(w["start"]), "end": float(w["end"])})
print(json.dumps(words))
"""
    result = subprocess.run(
        [_CUDA_VENV_PY, "-c", script, vocal_path, model_name],
        capture_output=True, text=True, timeout=600,
    )
    if result.returncode != 0:
        raise RuntimeError(f"CUDA Whisper failed: {result.stderr}")
    return json.loads(result.stdout)


def _load_whisper(model_name: str = "base", device: str = "auto"):
    """Load (and cache) a Whisper model. Tries CUDA first, falls back to CPU.

    If CUDA isn't available in this process, transcription is delegated to
    the CUDA venv subprocess (_cuda_transcribe_subprocess).
    """
    global _whisper_model, _whisper_model_name, _whisper_model_device
    if not _WHISPER_AVAILABLE:
        raise RuntimeError("openai-whisper not installed: pip install openai-whisper")

    chosen_device = device
    if device == "auto":
        chosen_device = "cuda" if _CUDA_AVAILABLE else "cpu"

    if _whisper_model is None or _whisper_model_name != model_name or _whisper_model_device != chosen_device:
        if chosen_device == "cuda" and _CUDA_AVAILABLE:
            _whisper_model = whisper.load_model(model_name, device="cuda")
        else:
            _whisper_model = whisper.load_model(model_name, device="cpu")
        _whisper_model_name = model_name
        _whisper_model_device = chosen_device
    return _whisper_model


def transcribe_vocal_words(vocal_path: str, model_name: str = "base", device: str = "auto") -> list:
    """Transcribe vocal stem with Whisper, return word-level timestamps.

    Returns list of dicts: {"word": str, "start": float, "end": float}.

    Audio is loaded with librosa (16kHz mono) and passed as a numpy array to
    Whisper, avoiding ffmpeg dependency for file loading.

    If CUDA is unavailable in this process but available in the CUDA venv
    (F:\alien-voice-training-env\.venv\Scripts\python.exe), transcription
    runs there as a subprocess.
    """
    chosen_device = device
    if device == "auto":
        chosen_device = "cuda" if _CUDA_AVAILABLE else "cpu"

    # If we want CUDA but this process is CPU-only, use the venv subprocess
    if chosen_device == "cuda" and not _CUDA_AVAILABLE:
        return _cuda_transcribe_subprocess(vocal_path, model_name)

    import librosa
    import soundfile as sf

    model = _load_whisper(model_name, chosen_device)

    # Load audio at 16kHz mono (Whisper's expected format)
    audio, sr = sf.read(vocal_path, dtype="float32")
    if sr != 16000:
        audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    result = model.transcribe(audio, word_timestamps=True, verbose=False, fp16=False)
    words = []
    for seg in result.get("segments", []):
        for w in seg.get("words", []):
            words.append({
                "word": w["word"].strip(),
                "start": float(w["start"]),
                "end": float(w["end"]),
            })
    return words


# ---------------------------------------------------------------- marker file IO

def write_marker_file(marker_path: Path, grid: dict) -> None:
    """Write *_vocal_song_labels.txt matching existing format."""
    lines = []
    for bl in grid["bar_lines"]:
        lines.append(f"{bl['time']}\t{bl['time']}\t{bl['label']}")
    for vox in grid["vox_entries"]:
        lines.append(f"{vox['time']}\t{vox['time']}\t{vox['label']}")
    lines.sort(key=lambda l: float(l.split("\t")[0]))
    marker_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_marker_file(marker_path: Path) -> dict:
    """Parse existing *_vocal_song_labels.txt into bar grid + VOX entries."""
    downbeats = []
    vox_entries = []
    beats_per_bar = 4
    with open(marker_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            t_start = float(parts[0])
            label = parts[2]
            m = re.match(r"(?:PHRASE16|PHRASE8|Bar)\s+(\d+)", label)
            if m:
                bar_num = int(m.group(1))
                downbeats.append({"bar": bar_num, "time": t_start})
            m2 = re.match(
                r"VOX: vocal enters bar (\d+) beat ([\d.]+)"
                r"(?:, pickup starts beat ([\d.]+) of bar (\d+))?", label
            )
            if m2:
                vox_entries.append({
                    "time": t_start,
                    "bar": int(m2.group(1)),
                    "beat": float(m2.group(2)),
                    "pickup_bar": int(m2.group(4)) if m2.group(4) else None,
                    "pickup_beat": float(m2.group(3)) if m2.group(3) else None,
                })
    downbeats.sort(key=lambda x: x["time"])
    times = [d["time"] for d in downbeats]
    return {
        "downbeats": times,
        "bar_numbers": [d["bar"] for d in downbeats],
        "vox_entries": vox_entries,
        "beats_per_bar": beats_per_bar,
    }


def generate_bar_grid(
    vocal_path: str,
    drums_path: str | None = None,
    model_name: str = "base",
    bpm_hint: float | None = None,
) -> dict:
    """Generate bar grid + VOX markers from vocal stem via Whisper."""
    words = transcribe_vocal_words(vocal_path, model_name=model_name)
    phrases = _group_into_phrases(words)
    bpm, bar_dur = _estimate_tempo_from_phrases(phrases)
    if bpm_hint and abs(bpm_hint - bpm) / bpm_hint < 0.10:
        bpm = bpm_hint
        bar_dur = 240.0 / bpm
    grid_offset = phrases[0][0]["start"] if phrases else 0.0

    import librosa
    dur = librosa.get_duration(filename=vocal_path, sr=SR)
    n_bars = int(math.ceil(dur / bar_dur)) + 1
    bar_lines = []
    phrase_idx = 0
    for b in range(n_bars):
        t = grid_offset + b * bar_dur
        if t > dur + 1.0:
            break
        is_phrase_start = False
        while phrase_idx < len(phrases) and phrases[phrase_idx][0]["start"] < t - bar_dur * 0.25:
            phrase_idx += 1
        if phrase_idx < len(phrases):
            p_start = phrases[phrase_idx][0]["start"]
            if abs(p_start - t) < bar_dur * 0.3:
                next_idx = phrase_idx + 1
                bars_to_next = 0
                while next_idx < len(phrases):
                    if abs(phrases[next_idx][0]["start"] - (t + bars_to_next * bar_dur)) < bar_dur * 0.3:
                        break
                    bars_to_next += 1
                if bars_to_next >= 15:
                    label = f"PHRASE16 Bar {b + 1}"
                elif bars_to_next >= 7:
                    label = f"PHRASE8 Bar {b + 1}"
                else:
                    label = f"Bar {b + 1}"
                bar_lines.append({"time": round(t, 3), "label": label})
                phrase_idx += 1
                continue
        bar_lines.append({"time": round(t, 3), "label": f"Bar {b + 1}"})

    vox_entries = []
    for pi, phrase in enumerate(phrases):
        entry_time = phrase[0]["start"]
        bar_idx, beat, pickup = _snap_to_bar_grid(entry_time, bar_dur, grid_offset)
        label_num = bar_idx + 1
        vox_entries.append({
            "time": round(entry_time, 3),
            "bar": label_num,
            "beat": round(beat, 2),
            "pickup_beats": round(pickup, 2),
            "label": (
                f"VOX: vocal enters bar {label_num} beat {beat:.2f}"
                + (f", pickup starts beat {abs(pickup):.2f} of bar {label_num - 1}" if pickup < -0.1 else "")
            ),
        })

    return {
        "bpm": round(bpm, 1),
        "bar_dur": round(bar_dur, 4),
        "grid_offset": round(grid_offset, 3),
        "beats_per_bar": 4,
        "bar_lines": bar_lines,
        "vox_entries": vox_entries,
    }


def _snap_to_bar_grid(
    time: float,
    bar_dur: float,
    grid_offset: float,
    beats_per_bar: int = 4,
) -> tuple:
    """Snap a time to the bar grid. Returns (bar_index, beat_in_bar, pickup_beats)."""
    offset_time = time - grid_offset
    if offset_time < 0:
        bar_index = 0
        frac = 0.0
    else:
        bar_index = int(math.floor(offset_time / bar_dur))
        frac = (offset_time % bar_dur) / bar_dur
    beat = frac * beats_per_bar + 1.0
    pickup = -frac * beats_per_bar
    return bar_index, beat, pickup
