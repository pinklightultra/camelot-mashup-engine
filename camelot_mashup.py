#!/usr/bin/env python3
"""Camelot mashup engine (recreated + v2 improvements).

Pipeline per song (Demucs naming: vocals/drums/bass/other, or no_vocals):
  1. BPM/key: MusicBrainz+AcousticBrainz if artist/title/duration match;
     else tempo from the DRUM stem only (transient beat tracking, octave
     corrected against bpm_hint); key from VOCAL stem tuner
     (pyin note-medians snapped to chromatic grid after tuning-offset removal)
     cross-voted with vocal-stem and instrumental chroma (Krumhansl profiles).
  2. Beat/downbeat grid from the drum stem with kick/snare/chord-flux phase
     scoring; bar-synchronous triad chord matrices from bass+other.
  3. Pairing: same/adjacent Camelot or relative (no shift); exact-tonic match
     within 1 to 2 semitones; tempo stretch beyond --max-stretch-pct rejected.
  4. Placement: each vocal phrase keeps its pickup (anacrusis) offset relative
     to its source downbeat, then snaps within +/- search_bars of the
     instrumental's own vocal slot using transposed bar-chord progression
     similarity (Song A's bass+other vs Song B's bass+other), with optional
     piecewise bar-by-bar time-stretch (raised-cosine crossfades).
  5. Scoring on pre-tape aligned mix, 0-100 (doc weights):
     Harmonic 40 (chroma_corr 20, key_clarity 10, diss_rise 10),
     Rhythm 30 (phase_consistency 20 vs downbeat-anchored eighth grid, stretch 10),
     Spectral 30 (mask_overlap 12, loudness balance 9, dynamic range 9).
  6. Optional Tape16 renders.

New vs. original: downbeat/pickup preservation, chord-locked slot snap,
bar-by-bar warp, spectral ducking (melodic 'other' stem only, never drums),
clean 115 Hz vocal HPF instead of hard 300 Hz cut.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from functools import lru_cache

import config as cfgmod
import post_paths
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

SR = 22050
HOP = 512
# Weight of the sine-wave triad key score in the blended harmonic key vote.
# 0.0 = chroma profile correlations only, 1.0 = sine-triad probes only.
KEY_TRIAD_WEIGHT = float(cfgmod.DEFAULTS["key_triad_weight"])
# Drift thresholds for the constant-tempo downbeat fit (milliseconds).
GRID_DRIFT_WARN_MEDIAN_MS = float(cfgmod.DEFAULTS["grid_drift_warn_median_ms"])
GRID_DRIFT_WARN_MAX_MS = float(cfgmod.DEFAULTS["grid_drift_warn_max_ms"])
AUDIO_EXT = {".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aif", ".aiff"}
NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
CAMELOT_MAP = {
    ("B", "major"): "1B", ("G#", "minor"): "1A", ("Ab", "minor"): "1A",
    ("F#", "major"): "2B", ("Gb", "major"): "2B", ("D#", "minor"): "2A", ("Eb", "minor"): "2A",
    ("C#", "major"): "3B", ("Db", "major"): "3B", ("A#", "minor"): "3A", ("Bb", "minor"): "3A",
    ("G#", "major"): "4B", ("Ab", "major"): "4B", ("F", "minor"): "4A",
    ("D#", "major"): "5B", ("Eb", "major"): "5B", ("C", "minor"): "5A",
    ("A#", "major"): "6B", ("Bb", "major"): "6B", ("G", "minor"): "6A",
    ("F", "major"): "7B", ("D", "minor"): "7A",
    ("C", "major"): "8B", ("A", "minor"): "8A",
    ("G", "major"): "9B", ("E", "minor"): "9A",
    ("D", "major"): "10B", ("B", "minor"): "10A",
    ("A", "major"): "11B", ("F#", "minor"): "11A",
    ("E", "major"): "12B", ("C#", "minor"): "12A",
}
NOTE_PC = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5,
           "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}
CODE_TO_TONIC_PC = {}
CODE_TO_MODE = {}
for (_note, _mode), _code in CAMELOT_MAP.items():
    CODE_TO_TONIC_PC.setdefault(_code, NOTE_PC[_note])
    CODE_TO_MODE[_code] = "B" if _mode == "major" else "A"

# New modules (same directory)
from bar_grid import (extract_beat_grid, compute_bar_chord_matrix,
                      chord_progression_similarity, warp_bar_by_bar)
from mix_dsp import clean_vocal_hpf, presence_duck_accompaniment, reference_master
from arrangement import align_vocal_phrases_chord_locked, assemble_backing_and_duck, STEM_MODES
from whisper_bar_grid import parse_marker_file, generate_bar_grid, write_marker_file, _WHISPER_AVAILABLE

_audio_cache: dict = {}


def parse_camelot(code: str):
    return int(code[:-1]), code[-1]


def is_relative_pair(code_a: str, code_b: str) -> bool:
    na, ma = parse_camelot(code_a)
    nb, mb = parse_camelot(code_b)
    return na == nb and ma != mb


def sanitize(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    return s or "untitled"


def load_audio(path, sr: int = SR):
    import librosa
    key = (str(path), sr)
    if key not in _audio_cache:
        y, _ = librosa.load(str(path), sr=sr, mono=True)
        _audio_cache[key] = y.astype(np.float32)
    return _audio_cache[key]


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2) + 1e-12))


# ---------------------------------------------------------------- stem sets
def classify_stems(folder: Path) -> dict:
    stems = {}
    for p in sorted(folder.iterdir()):
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXT:
            continue
        s = p.stem.lower()
        if "no_vocal" in s or "no vocal" in s or "instrumental" in s or "accompaniment" in s:
            kind = "no_vocals"
        elif "vocal" in s:
            kind = "vocals"
        elif "drum" in s:
            kind = "drums"
        elif "bass" in s:
            kind = "bass"
        elif "other" in s:
            kind = "other"
        else:
            continue
        stems.setdefault(kind, p)
    return stems


def parse_artist_title(folder_name: str):
    if " - " in folder_name:
        artist, title = folder_name.split(" - ", 1)
        return artist.strip(), title.strip()
    return "", folder_name.strip()


def parse_tag_hints(folder_name: str):
    """Parse '[NNN BPM]' and Camelot key (e.g. '1A' in '[G#m 1A]') from a
    library folder name. Returns (bpm or None, key or None)."""
    bpm = None
    key = None
    m = re.search(r"\[(\d+)\s*BPM\]", folder_name)
    if m:
        bpm = int(m.group(1))
    m2 = re.search(r"\[[^\]]*\b(\d{1,2}[AB])\b[^\]]*\]", folder_name)
    if m2:
        key = m2.group(1)
    return bpm, key


_TONIC_CAMELOT_MAJOR = {
    "B": "1B", "F#": "2B", "GB": "2B", "DB": "3B", "C#": "3B",
    "AB": "4B", "G#": "4B", "EB": "5B", "D#": "5B", "BB": "6B",
    "A#": "6B", "F": "7B", "C": "8B", "G": "9B", "D": "10B",
    "A": "11B", "E": "12B",
}
_TONIC_CAMELOT_MINOR = {
    "AB": "1A", "G#": "1A", "EB": "2A", "D#": "2A", "BB": "3A",
    "A#": "3A", "F": "4A", "C": "5A", "G": "6A", "D": "7A",
    "A": "8A", "E": "9A", "B": "10A", "F#": "11A", "GB": "11A",
    "C#": "12A", "DB": "12A",
}


def normalize_camelot_key(text: str | None):
    """Normalize a Camelot code ('6a') or musical key ('Gm', 'Gmin', 'F#m',
    'Abmaj') to canonical Camelot code ('6A'). Returns None if unparseable."""
    if text is None:
        return None
    s = str(text).strip().replace("♭", "b").replace("♯", "#")
    if not s:
        return None
    m = re.match(r"^(\d{1,2})\s*([ABab])$", s)
    if m:
        n = int(m.group(1))
        if 1 <= n <= 12:
            return f"{n}{m.group(2).upper()}"
    low = s.lower().replace(" ", "").replace("-", "")
    low = low.replace("major", "").replace("maj", "")
    is_minor = False
    if low.endswith("minor") or low.endswith("min"):
        is_minor = True
        tonic = low.replace("minor", "").replace("min", "")
    elif low.endswith("m") and len(low) > 1:
        # e.g. 'gm', 'f#m', 'abm'; but 'am' is A minor
        is_minor = True
        tonic = low[:-1]
    else:
        tonic = low
    tonic = tonic.replace("♯", "#").upper()
    if tonic.startswith("DB") and len(tonic) == 2:
        pass
    table = _TONIC_CAMELOT_MINOR if is_minor else _TONIC_CAMELOT_MAJOR
    for key in (tonic, tonic.replace("B", "B") if len(tonic) <= 2 else tonic):
        if key in table:
            return table[key]
    # allow 'd♭' etc already replaced; handle 'c#' style
    if len(tonic) >= 1:
        base = tonic[0]
        rest = tonic[1:]
        if rest in ("#", "B") and base in "ABCDEFG":
            k2 = base + rest
            if k2 in table:
                return table[k2]
    return None


def read_id3_hints(path) -> tuple:
    """Read TBPM (bpm) and TKEY (Camelot/musical key) from an audio file's
    ID3 tags. Returns (bpm as float or None, Camelot key or None)."""
    try:
        from mutagen import File as _MFile
    except Exception:
        return None, None
    try:
        f = _MFile(str(path))
        tags = getattr(f, "tags", None) if f is not None else None
        if not tags:
            return None, None
        bpm = None
        key = None
        try:
            items = list(tags.items())
        except Exception:
            items = []
        for k, v in items:
            ks = str(k)
            text = getattr(v, "text", None)
            if text is not None and len(text):
                val = str(text[0]).strip()
            else:
                val = str(v).strip()
            if ks == "TBPM" or ks.lower() == "bpm":
                try:
                    bpm = float(val)
                except Exception:
                    m = re.search(r"(\d+(?:\.\d+)?)", val)
                    if m:
                        bpm = float(m.group(1))
            elif ks == "TKEY" or ks.lower() in ("key", "initialkey"):
                key = normalize_camelot_key(val)
        return bpm, key
    except Exception:
        return None, None


def find_songs(root: Path) -> list:
    root = Path(root)
    folders = []
    own = classify_stems(root) if root.is_dir() else {}
    if "vocals" in own and ("no_vocals" in own or "other" in own):
        folders.append(root)
    if root.is_dir():
        for d in sorted(p for p in root.iterdir() if p.is_dir()):
            stems = classify_stems(d)
            if "vocals" in stems and ("no_vocals" in stems or "other" in stems):
                folders.append(d)
    songs = []
    for folder in folders:
        artist, title = parse_artist_title(folder.name)
        songs.append({"folder": folder, "name": folder.name, "artist": artist,
                      "title": title, "stems": classify_stems(folder), "analysis": None,
                      "bar_chroma": None})
    return songs


def sidecar_path(song: dict) -> Path:
    return song["folder"] / f'{song["folder"].name}.analysis.json'


def load_sidecar(song: dict):
    p = sidecar_path(song)
    if p.exists():
        try:
            song["analysis"] = json.loads(p.read_text(encoding="utf-8"))
            return song["analysis"]
        except Exception:
            pass
    return None


def instrumental_audio(song: dict, sr: int = SR) -> np.ndarray:
    stems = song["stems"]
    if "no_vocals" in stems:
        return load_audio(stems["no_vocals"], sr)
    parts = [load_audio(stems[k], sr) for k in ("bass", "drums", "other") if k in stems]
    if not parts:
        raise ValueError(f'no instrumental stem in {song["folder"]}')
    n = min(len(p) for p in parts)
    return np.sum([p[:n] for p in parts], axis=0).astype(np.float32)


# ---------------------------------------------------------------- database
def db_lookup(artist: str, title: str, duration: float):
    """MusicBrainz recording (duration within 15 s) -> AcousticBrainz BPM/key."""
    if not artist or not title or artist.lower() == "unknown artist" or title.lower().startswith("track"):
        return None
    clean_title = title.split("(")[0].split("[")[0].strip()
    clean_artist = artist.split(";")[0].split("&")[0].strip()
    if not clean_title or not clean_artist:
        return None
    query = f'recording:"{clean_title}" AND artist:"{clean_artist}"'
    url = "https://musicbrainz.org/ws/2/recording/?query=" + urllib.parse.quote(query) + "&fmt=json"
    headers = {"User-Agent": "CamelotMashupEngine/1.0.0 (local recreation)"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        recs = data.get("recordings", [])
        if not recs:
            return None
        best, min_diff = None, 1e18
        for r in recs:
            r_len = r.get("length", 0) / 1000.0
            diff = abs(r_len - duration) if r_len > 0 and duration > 0 else 0
            if diff < min_diff:
                min_diff, best = diff, r
        if not best or (duration > 0 and min_diff > 15.0):
            return None
        mbid = best["id"]
    except Exception:
        return None
    try:
        req2 = urllib.request.Request(f"https://acousticbrainz.org/api/v1/{mbid}/low-level", headers=headers)
        with urllib.request.urlopen(req2, timeout=4) as resp2:
            ab = json.loads(resp2.read().decode("utf-8"))
        bpm = round(ab.get("rhythm", {}).get("bpm", 0.0))
        tonal = ab.get("tonal", {})
        code = CAMELOT_MAP.get((tonal.get("key_key", ""), tonal.get("key_scale", "")), "Unknown")
        if bpm > 0 and code != "Unknown":
            return int(bpm), code
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- tempo
HALFTIME_MIN_BPM = float(cfgmod.DEFAULTS["halftime_min_bpm"])
HALFTIME_ACF_RATIO = float(cfgmod.DEFAULTS["halftime_acf_ratio"])


def _acf_ratio_2beat(y, sr: int, bpm: float):
    """Onset-envelope autocorrelation at two beats relative to one beat.

    Fast estimates on slow ballads often lock onto a subdivision (for example
    152 BPM on a 76 BPM ballad). There the one-beat (subdivision) periodicity
    is strong while the two-beat periodicity is weak, giving a low ratio. On
    genuine fast tracks both are comparable.
    """
    import librosa
    env = librosa.onset.onset_strength(y=np.asarray(y, dtype=np.float32), sr=sr, hop_length=HOP)
    if len(env) < 20:
        return None
    env = env - env.mean()
    nfft = 1 << int(np.ceil(np.log2(2 * len(env))))
    ac = np.fft.irfft(np.abs(np.fft.rfft(env, nfft)) ** 2)[:len(env)]
    if ac[0] <= 0:
        return None
    ac = ac / ac[0]
    frame_dt = HOP / float(sr)
    lags = np.arange(len(ac))
    lag = 60.0 / float(bpm)
    a1 = float(np.interp(lag / frame_dt, lags, ac))
    a2 = float(np.interp(2.0 * lag / frame_dt, lags, ac))
    if a1 <= 0.05:
        return None
    return a2 / a1


def apply_halftime_correction(y, sr: int, bpm: float) -> float:
    """Halve fast estimates on slow ballads whose subdivision dominates."""
    min_bpm = float(cfgmod.get("halftime_min_bpm"))
    ratio_limit = float(cfgmod.get("halftime_acf_ratio"))
    if bpm >= min_bpm and bpm / 2.0 >= 65.0:
        ratio = _acf_ratio_2beat(y, sr, bpm)
        if ratio is not None and ratio < ratio_limit:
            return float(bpm) / 2.0
    return float(bpm)


def drum_tempo(y: np.ndarray, sr: int = SR):
    """Tempo from a drum stem only (transient beat tracking, folded to 70-180)."""
    import librosa
    bpm = None
    try:
        tempo = librosa.beat.beat_track(y=np.asarray(y), sr=sr)[0]
        bpm = float(np.atleast_1d(tempo)[0])
    except Exception:
        bpm = None
    if not bpm or not np.isfinite(bpm) or bpm <= 0:
        env = librosa.onset.onset_strength(y=np.asarray(y), sr=sr, hop_length=HOP)
        if len(env) < 10:
            return 120
        env = env - env.mean()
        ac = np.correlate(env, env, mode="full")[len(env) - 1:]
        frame_dt = HOP / sr
        lo = int((60.0 / 200.0) / frame_dt)
        hi = int((60.0 / 50.0) / frame_dt)
        hi = min(hi, len(ac) - 1)
        lag = lo + int(np.argmax(ac[lo:hi + 1])) if hi > lo else lo
        bpm = 60.0 / (lag * frame_dt)
    try:
        env = librosa.onset.onset_strength(y=np.asarray(y), sr=sr, hop_length=HOP)
        if len(env) >= 20:
            env = env - env.mean()
            nfft = 1 << int(np.ceil(np.log2(2 * len(env))))
            ac = np.fft.irfft(np.abs(np.fft.rfft(env, nfft)) ** 2)[:len(env)]
            if ac[0] > 0:
                ac = ac / ac[0]
                frame_dt = HOP / sr
                lags = np.arange(len(ac))

                def _score(cand):
                    lag_beat = 60.0 / (cand * frame_dt)
                    prior = math.exp(-0.5 * ((math.log2(cand / 120.0)) / 0.7) ** 2)
                    return (float(np.interp(lag_beat, lags, ac))
                            + 0.5 * float(np.interp(lag_beat / 2.0, lags, ac))) * prior

                best = (-1.0, bpm)
                step = 0.25
                for base in (bpm / 2.0, bpm, bpm * 2.0):
                    if not (40.0 <= base <= 240.0):
                        continue
                    for cand in np.arange(base * 0.94, base * 1.06 + 1e-9, step):
                        s = _score(float(cand))
                        if s > best[0]:
                            best = (s, float(cand))
                if best[0] > -1.0:
                    bpm = best[1]
                    s_m, s_0, s_p = _score(bpm - step), best[0], _score(bpm + step)
                    denom = s_m - 2.0 * s_0 + s_p
                    if denom != 0:
                        shift = 0.5 * (s_m - s_p) / denom
                        if np.isfinite(shift):
                            bpm = float(np.clip(bpm + shift * step, bpm - step, bpm + step))
    except Exception:
        pass
    # Half-time correction for slow ballads tracked at double tempo.
    try:
        bpm = apply_halftime_correction(y, sr, bpm)
    except cfgmod.ConfigError:
        raise
    except Exception:
        pass
    while bpm < 70:
        bpm *= 2
    while bpm > 180:
        bpm /= 2
    return int(round(bpm))


# ---------------------------------------------------------------- vocal markers
def _close_gap_segments(active: np.ndarray, close_frames: int) -> list:
    """Return (start,end) frame indices of active segments, closing gaps <= close_frames."""
    n = len(active)
    segs = []
    i = 0
    while i < n:
        if not active[i]:
            i += 1
            continue
        j = i
        while j < n:
            if active[j]:
                j += 1
            else:
                k = j
                while k < n and not active[k]:
                    k += 1
                if k < n and (k - j) <= close_frames:
                    j = k
                else:
                    break
        segs.append((i, j - 1))
        i = j
    return segs


def vocal_segments(y: np.ndarray, sr: int = SR, min_dur=0.30, close_gap=0.40):
    """Vocal in/out regions: energy RMS + pyin voiced frames (union), adaptive threshold.

    Catches breathy/quiet vocals (pyin voiced frames) and loud/sustained vocals (RMS)
    across genres; closes short breath gaps; filters segments shorter than min_dur.
    """
    import librosa
    if len(y) < sr // 2:
        return []
    y = np.asarray(y, dtype=np.float32)
    frame_dt = HOP / sr

    # --- RMS energy detection ---
    r = librosa.feature.rms(y=y, frame_length=2048, hop_length=HOP)[0]
    active_rms = np.zeros(len(r), dtype=bool)
    if r.size > 0 and r.max() > 0:
        # Noise-floor / peak threshold: works when the vocal is active
        # for most of the song (p70 and median are then both "active" level).
        floor = float(np.percentile(r, 10))
        peak = float(np.percentile(r, 95))
        thr = max(floor + 0.4 * max(peak - floor, 0.0), 0.02 * float(r.max()))
        active_rms = r > thr

    # RMS activity is the primary detector (works for steady/loud/quiet vocals).
    # Fall back to pyin voiced frames only if RMS finds nothing at all, so that
    # pitched accompaniment bleeding through the vocal stem cannot fill the
    # gaps between vocal phrases. Only pay the pyin cost when it is needed.
    active = active_rms
    if not active_rms.any():
        active_voiced = np.zeros(len(r), dtype=bool)
        try:
            f0, voiced_flag, probs = librosa.pyin(
                y, fmin=librosa.note_to_hz("C2"), fmax=librosa.note_to_hz("C7"), sr=sr)
            if f0 is not None and len(f0) >= len(r):
                vf = np.asarray(voiced_flag[:len(r)], dtype=bool)
                pr = np.asarray(probs[:len(r)], dtype=np.float64) if probs is not None else np.zeros(len(r))
                active_voiced = vf & (pr > 0.4)
        except Exception:
            pass
        active = active_voiced

    # Close breath gaps within close_gap seconds
    close_frames = max(int(round(close_gap / frame_dt)), 1)
    segs = _close_gap_segments(active, close_frames)

    return [
        {"start": round(s[0] * frame_dt, 3), "end": round((s[1] + 1) * frame_dt, 3)}
        for s in segs if (s[1] - s[0] + 1) * frame_dt >= min_dur
    ]


# ---------------------------------------------------------------- key guesses
def _key_correlations(vec: np.ndarray) -> dict:
    v = np.asarray(vec, dtype=np.float64)
    if v.sum() <= 0 or np.std(v) == 0:
        return {}
    out = {}
    for tonic in range(12):
        for prof, mode in ((KS_MAJOR, "major"), (KS_MINOR, "minor")):
            r = float(np.corrcoef(np.roll(prof, tonic), v)[0, 1])
            if np.isfinite(r):
                out[CAMELOT_MAP[(NOTES[tonic], mode)]] = r
    return out


def _best_key_from_vector(vec: np.ndarray):
    corrs = _key_correlations(vec)
    if not corrs:
        return None, 0.0
    code = max(corrs, key=corrs.get)
    return code, corrs[code]


def _combined_key(sources) -> str:
    sources = [(w, d) for w, d in sources if d and w > 0]
    if not sources:
        return None
    total_w = sum(w for w, _ in sources)
    codes = set()
    for _, d in sources:
        codes.update(d)
    best_code, best_score = None, -1e18
    for code in codes:
        s = sum(w * d.get(code, -1.0) for w, d in sources) / total_w
        if s > best_score:
            best_code, best_score = code, s
    return best_code


def grid_bpm_stats(downbeats):
    """Fit a constant BPM to downbeat times. Returns (bpm, median_ms, max_ms)."""
    dbs = np.asarray(downbeats, dtype=np.float64)
    if len(dbs) < 3:
        return None, 0.0, 0.0
    idx = np.arange(len(dbs), dtype=np.float64)
    slope, intercept = np.polyfit(idx, dbs, 1)
    if slope <= 0.05:
        return None, 0.0, 0.0
    bpm = 240.0 / float(slope)
    resid = np.abs(dbs - (intercept + slope * idx)) * 1000.0
    return float(bpm), float(np.median(resid)), float(np.max(resid))


def grid_drift_warning(median_ms, max_ms) -> bool:
    """True when the downbeats depart from the fitted constant-tempo grid."""
    return bool(float(median_ms or 0.0) > float(cfgmod.get("grid_drift_warn_median_ms")) or
                float(max_ms or 0.0) > float(cfgmod.get("grid_drift_warn_max_ms")))


def chroma_correlations(y: np.ndarray, sr: int = SR) -> dict:
    import librosa
    if len(y) < sr:
        return {}
    c = librosa.feature.chroma_cqt(y=np.asarray(y), sr=sr, hop_length=HOP)
    return _key_correlations(c.mean(axis=1))


def harmonic_key(y: np.ndarray, sr: int = SR):
    import librosa
    if len(y) < sr:
        return None, 0.0
    c = librosa.feature.chroma_cqt(y=np.asarray(y), sr=sr, hop_length=HOP)
    return _best_key_from_vector(c.mean(axis=1))


@lru_cache(maxsize=4)
def sine_triad_templates(sr: int = SR) -> dict:
    """Chroma templates built from constant sine-wave triads.

    For each of the 12 roots, synthesise a constant major triad (root, +4, +7
    semitones) and a constant minor triad (root, +3, +7 semitones) out of pure
    sine waves, then take the time-averaged chroma_cqt of each probe. Returns a
    dict keyed by (root_pc, "major"|"minor") with L2-normalised 12-bin chroma.
    """
    import librosa
    dur = 1.2
    t = np.arange(int(dur * sr), dtype=np.float64) / float(sr)
    out = {}
    for mode, intervals in (("major", (0, 4, 7)), ("minor", (0, 3, 7))):
        for root_pc in range(12):
            midi0 = 48 + root_pc  # C3..B3
            y = np.zeros_like(t)
            for iv in intervals:
                y += np.sin(2.0 * np.pi * float(librosa.midi_to_hz(midi0 + iv)) * t)
            y = (0.2 * y / max(float(np.max(np.abs(y))), 1e-9)).astype(np.float32)
            ch = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=HOP)
            v = ch.mean(axis=1)
            nrm = float(np.linalg.norm(v))
            out[(root_pc, mode)] = v / nrm if nrm > 1e-12 else v
    return out


def sine_triad_key(y, sr: int = SR, bass=None, bass_weight: float = 0.25) -> dict | None:
    """Key vote from the sine-wave triad probes.

    Compares 1.5 s blocks of the tuning-corrected harmonic chroma with every
    major and minor triad template. The mean similarity gives a major-triad
    ranking and a minor-triad ranking. Diatonic key scores weight those triads
    (major key: I, ii, iii, IV, V, vi; minor key: i, III, iv, v, VI, VII, with
    the tonic triad weighted highest) and pick the best major candidate, the
    best minor candidate, and the overall Camelot key.
    """
    import librosa
    y = np.asarray(y, dtype=np.float32)
    if len(y) < sr // 2:
        return None
    if bass is not None:
        b = np.asarray(bass, dtype=np.float32)
        n = min(len(y), len(b))
        y = (y[:n] + float(bass_weight) * b[:n]).astype(np.float32)
    try:
        tuning = float(librosa.estimate_tuning(y=y, sr=sr))
    except Exception:
        tuning = 0.0
    ch = librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=HOP, tuning=tuning)
    blk = max(16, int(round(1.5 * sr / HOP)))
    step = max(4, blk // 4)
    vecs = []
    if ch.shape[1] >= blk:
        for i in range(0, ch.shape[1] - blk + 1, step):
            v = ch[:, i:i + blk].mean(axis=1)
            nrm = float(np.linalg.norm(v))
            if nrm > 1e-6:
                vecs.append(v / nrm)
    else:
        v = ch.mean(axis=1)
        nrm = float(np.linalg.norm(v))
        if nrm > 1e-6:
            vecs.append(v / nrm)
    if not vecs:
        return None
    C = np.asarray(vecs)
    keys = [(r, m) for m in ("major", "minor") for r in range(12)]
    templates = sine_triad_templates(sr)
    T = np.stack([templates[k] for k in keys], axis=1)
    sim = C @ T  # (blocks, 24): cosine similarity of each block to each probe
    soft = sim.mean(axis=0)
    assign = sim.argmax(axis=1)
    nblk = max(len(assign), 1)
    maj_s, min_s = soft[:12], soft[12:]
    hist_maj, hist_min = np.zeros(12), np.zeros(12)
    for j in assign:
        r, m = keys[int(j)]
        (hist_maj if m == "major" else hist_min)[r] += 1.0
    hist_maj /= nblk
    hist_min /= nblk

    key_scores = {}
    maj_best = (None, -1e9)
    min_best = (None, -1e9)
    for k in range(12):
        # major key root k: I ii iii IV V vi
        code = CAMELOT_MAP[(NOTES[k], "major")]
        sc = (3.0 * maj_s[k] + min_s[(k + 2) % 12] + min_s[(k + 4) % 12] +
              2.0 * maj_s[(k + 5) % 12] + 2.0 * maj_s[(k + 7) % 12] +
              2.0 * min_s[(k + 9) % 12]) / 11.0
        key_scores[code] = float(sc)
        if sc > maj_best[1]:
            maj_best = (code, float(sc))
        # minor key root k: i III iv v VI VII
        code = CAMELOT_MAP[(NOTES[k], "minor")]
        sc = (3.0 * min_s[k] + 2.0 * maj_s[(k + 3) % 12] + 2.0 * min_s[(k + 5) % 12] +
              2.0 * min_s[(k + 7) % 12] + 2.0 * maj_s[(k + 8) % 12] +
              1.0 * maj_s[(k + 10) % 12]) / 12.0
        key_scores[code] = float(sc)
        if sc > min_best[1]:
            min_best = (code, float(sc))
    ranked = sorted(key_scores.items(), key=lambda kv: -kv[1])
    best_code, best_score = ranked[0]
    second_score = ranked[1][1] if len(ranked) > 1 else best_score
    maj_order = np.argsort(-maj_s)[:3]
    min_order = np.argsort(-min_s)[:3]
    return {
        "camelot": best_code,
        "score": round(float(best_score), 4),
        "margin": round(float(best_score - second_score), 4),
        "major_key": maj_best[0],
        "major_score": round(float(maj_best[1]), 4),
        "minor_key": min_best[0],
        "minor_score": round(float(min_best[1]), 4),
        "major_triads": [
            {"root": NOTES[int(i)], "score": round(float(maj_s[int(i)]), 4),
             "share": round(float(hist_maj[int(i)]), 4)} for i in maj_order
        ],
        "minor_triads": [
            {"root": NOTES[int(i)], "score": round(float(min_s[int(i)]), 4),
             "share": round(float(hist_min[int(i)]), 4)} for i in min_order
        ],
        "key_scores": {c: round(float(s), 5) for c, s in ranked},
        "candidates": [{"camelot": c, "score": round(float(s), 4)} for c, s in ranked[:3]],
    }


def _zscore_dict(d: dict) -> dict:
    if not d:
        return {}
    vals = np.asarray(list(d.values()), dtype=np.float64)
    sd = float(vals.std())
    if sd <= 1e-12:
        return {k: 0.0 for k in d}
    mean = float(vals.mean())
    return {k: (float(v) - mean) / sd for k, v in d.items()}


def blend_key_scores(harmonic_scores: dict, triad_info: dict | None,
                     triad_weight: float | None = None,
                     resolve_relative: bool | None = None) -> str | None:
    """Blend z-scored harmonic chroma correlations with sine-triad key scores.

    If the blended top two are a relative major/minor pair (same Camelot
    number, different letter), the chroma profile correlations cannot separate
    the two well because they share a pitch-class set. The triad estimate is
    deferred to when it picks one of the pair.
    """
    if not harmonic_scores:
        return None
    if triad_weight is None:
        triad_weight = float(cfgmod.get("key_triad_weight"))
    if resolve_relative is None:
        resolve_relative = bool(cfgmod.get("resolve_relative_triad"))
    if not triad_info or not triad_info.get("key_scores"):
        return max(harmonic_scores, key=harmonic_scores.get)
    zh = _zscore_dict(harmonic_scores)
    zs = _zscore_dict(triad_info["key_scores"])
    codes = [c for c in zh if c in zs]
    if not codes:
        return max(harmonic_scores, key=harmonic_scores.get)
    w = float(np.clip(triad_weight, 0.0, 1.0))
    blended = {c: (1.0 - w) * zh[c] + w * zs[c] for c in codes}
    ranked = sorted(blended.items(), key=lambda kv: -kv[1])
    best = ranked[0][0]
    if resolve_relative and w > 0 and len(ranked) > 1:
        second = ranked[1][0]
        if best[:-1] == second[:-1] and best[-1] != second[-1]:
            triad_key = triad_info.get("camelot")
            if triad_key in (best, second):
                best = triad_key
    return best


def vocal_key(y: np.ndarray, sr: int = SR):
    """Key vote from the vocal stem: pyin -> note medians snapped to the
    chromatic grid (after global tuning-offset removal), histogram
    duration-weighted, unstable (slide/scream) note segments excluded."""
    import librosa
    try:
        f0, voiced, probs = librosa.pyin(
            np.asarray(y, dtype=np.float32), fmin=librosa.note_to_hz("C2"),
            fmax=librosa.note_to_hz("C7"), sr=sr)
    except Exception:
        return None
    if f0 is None:
        return None
    probs = np.zeros_like(f0) if probs is None else np.asarray(probs, dtype=np.float64)
    voiced = np.asarray(voiced, dtype=bool) & np.isfinite(f0) & (f0 > 0) & (probs > 0.5)
    if voiced.sum() < 20:
        return None
    midi = np.full_like(f0, np.nan, dtype=np.float64)
    midi[voiced] = librosa.hz_to_midi(f0[voiced])
    dev_cents = (midi[voiced] - np.round(midi[voiced])) * 100.0
    _bins = np.arange(-50, 61, 10)
    _counts, _ = np.histogram(dev_cents, bins=_bins)
    if _counts.sum() > 0:
        _peak = int(np.argmax(_counts))
        offset_cents = float(np.clip((_bins[_peak] + _bins[_peak + 1]) / 2.0, -50, 50))
    else:
        offset_cents = float(np.clip(np.median(dev_cents), -50, 50))
    offset_st = offset_cents / 100.0
    snapped = np.full(len(f0), -1, dtype=int)
    snapped[voiced] = np.round(midi[voiced] - offset_st).astype(int)
    frame_dt = HOP / sr
    hist = np.zeros(12, dtype=np.float64)
    total_w = 0.0
    i = 0
    n = len(f0)
    try:
        from scipy.signal import medfilt
        have_medfilt = True
    except Exception:
        have_medfilt = False
    while i < n:
        if snapped[i] < 0:
            i += 1
            continue
        j = i
        while j < n and snapped[j] >= 0:
            j += 1
        run = snapped[i:j]
        if have_medfilt and len(run) >= 5:
            run = medfilt(run, 5)
        k = 0
        while k < len(run):
            m = int(run[k])
            k2 = k
            while k2 < len(run) and int(run[k2]) == m:
                k2 += 1
            trim = int(0.05 / frame_dt)
            if (k2 - k) > 2 * trim + 2:
                a, b = k + trim, k2 - trim
            else:
                a, b = k, k2
            dur = (b - a) * frame_dt
            seg_midi = midi[i + a:i + b] - offset_st
            std_cents = float(np.nanstd(seg_midi) * 100.0) if np.isfinite(seg_midi).any() else 999.0
            w = dur * float(np.mean(probs[i + a:i + b])) if b > a else 0.0
            if dur >= 0.09 and std_cents <= 80.0 and w > 0:
                hist[m % 12] += w
                total_w += w
            k = k2
        i = j
    if total_w < 0.30:
        return None
    code, corr = _best_key_from_vector(hist)
    if code is None:
        return None
    return {"camelot": code, "corr": float(corr), "tuning_offset_cents": offset_cents,
            "histogram": [round(float(v), 4) for v in hist],
            "correlations": _key_correlations(hist)}


# ---------------------------------------------------------------- bar chord cache
def bar_chroma_for(song: dict, sr: int = SR):
    """Bar-synchronous chroma + Viterbi triads for bass+other stems, cached."""
    if song.get("bar_chroma") is not None:
        return song["bar_chroma"]
    a = song["analysis"]
    dbs = np.asarray(a.get("downbeats") or [], dtype=np.float64)
    if len(dbs) < 2:
        song["bar_chroma"] = None
        return None
    try:
        y_harm = instrumental_audio(song, sr)
        res = compute_bar_chord_matrix(y_harm, sr, dbs, a.get("beats_per_bar", 4))
        song["bar_chroma"] = res["bar_chroma"]
        return song["bar_chroma"]
    except Exception:
        song["bar_chroma"] = None
        return None


# ---------------------------------------------------------------- analysis
def analyze_song(song: dict, use_db: bool = True, sr: int = SR,
                 triad_weight: float | None = None,
                 resolve_relative: bool | None = None) -> dict:
    stems = song["stems"]
    y_voc = load_audio(stems["vocals"], sr)
    duration = len(y_voc) / sr
    bpm = key = None
    bpm_source = key_source = "UNKNOWN"
    tuning_offset = None
    if use_db and song["artist"] and song["title"]:
        hit = db_lookup(song["artist"], song["title"], duration)
        if hit:
            bpm, key = hit
            bpm_source = key_source = "DATABASE"
    # ID3 tags (TBPM / TKEY) on the stems, else folder-name tags.
    id3_bpm, id3_key = None, None
    for _k in ("vocals", "no_vocals", "other", "drums", "bass"):
        if _k in stems and stems[_k]:
            _b, _key = read_id3_hints(stems[_k])
            if id3_bpm is None and _b:
                id3_bpm = _b
            if id3_key is None and _key:
                id3_key = _key
            if id3_bpm is not None and id3_key is not None:
                break
    tag_bpm, tag_key = parse_tag_hints(song.get("name") or "")
    hint_bpm = id3_bpm if id3_bpm else tag_bpm
    hint_key = id3_key if id3_key else tag_key
    if bpm is None and hint_bpm:
        bpm = int(round(hint_bpm))
        bpm_source = "ID3_TAG" if id3_bpm else "FILENAME_TAG"
    if bpm is None:
        if "drums" in stems:
            bpm = drum_tempo(load_audio(stems["drums"], sr), sr)
            bpm_source = "DRUM_STEM"
        else:
            bpm = drum_tempo(instrumental_audio(song, sr), sr)
            bpm_source = "INSTRUMENTAL_FALLBACK"
    if key is None and hint_key:
        key = hint_key
        key_source = "ID3_TAG" if id3_key else "FILENAME_TAG"
    triad_info = None
    if key is None:
        # Harmonic stems carry the most reliable key evidence. Prefer the
        # melodic 'other' stem with a small bass vote; also probe the harmonic
        # chroma with constant sine-wave major/minor triads. Fall back to vocal
        # key estimation when no harmonic stem exists or confidence is low.
        harm_corrs, bass_corrs = {}, {}
        y_other = y_bass = None
        try:
            if "other" in stems:
                y_other = load_audio(stems["other"], sr)
                harm_corrs = chroma_correlations(y_other, sr)
                if "bass" in stems:
                    y_bass = load_audio(stems["bass"], sr)
                    bass_corrs = chroma_correlations(y_bass, sr)
            else:
                y_other = instrumental_audio(song, sr)
                harm_corrs = chroma_correlations(y_other, sr)
        except Exception:
            harm_corrs, bass_corrs = {}, {}
        try:
            if y_other is not None and y_bass is not None:
                n = min(len(y_other), len(y_bass))
                triad_info = sine_triad_key(y_other[:n], sr, bass=y_bass[:n], bass_weight=0.25)
            elif y_other is not None:
                triad_info = sine_triad_key(y_other, sr)
        except Exception:
            triad_info = None
        harmonic_combined = None
        harm_scores = {}
        if harm_corrs:
            h_sources = [(1.0, harm_corrs)]
            if bass_corrs:
                h_sources.append((0.1, bass_corrs))
            harmonic_combined = _combined_key(h_sources)
            harm_scores = {c: (v + 0.1 * bass_corrs.get(c, v)) / 1.1 for c, v in harm_corrs.items()}
        harm_top_corr = max(harm_corrs.values()) if harm_corrs else -1.0
        if harmonic_combined and harm_top_corr >= 0.45:
            blended = blend_key_scores(harm_scores, triad_info, triad_weight=triad_weight,
                                       resolve_relative=resolve_relative)
            if blended:
                key, key_source = blended, "SINE_TRIAD+HARMONIC"
            else:
                key, key_source = harmonic_combined, "HARMONIC_CHROMA"
        else:
            vk = vocal_key(y_voc, sr)
            voc_chroma_corrs = {}
            try:
                voc_chroma_corrs = chroma_correlations(y_voc, sr)
            except Exception:
                pass
            sources = []
            if vk:
                tuning_offset = vk["tuning_offset_cents"]
                sources.append((0.50, vk.get("correlations", {})))
            if harm_corrs:
                sources.append((0.35, harm_corrs))
            if bass_corrs:
                sources.append((0.05, bass_corrs))
            if voc_chroma_corrs:
                sources.append((0.15, voc_chroma_corrs))
            combined = _combined_key(sources) if sources else None
            if combined:
                key, key_source = combined, "VOCAL_HISTOGRAM+CROSS_VOTE"
            elif vk:
                key, key_source = vk.get("camelot"), "VOCAL_HISTOGRAM"
            elif harmonic_combined:
                key, key_source = harmonic_combined, "HARMONIC_CHROMA"
    # Beat / downbeat grid (bar-1): prefer Whisper marker file if present
    marker_path = song["folder"] / f'{song["folder"].name}_vocal_song_labels.txt'
    marker_data = None
    if marker_path.exists():
        try:
            marker_data = parse_marker_file(marker_path)
        except Exception:
            marker_data = None

    if marker_data and len(marker_data.get("downbeats") or []) >= 2:
        # Use marker file downbeat grid as source of truth
        analysis_downbeats = marker_data["downbeats"]
        analysis_beats_per_bar = marker_data.get("beats_per_bar", 4)
        # Estimate bpm from median bar duration
        dbs = np.asarray(analysis_downbeats, dtype=np.float64)
        if len(dbs) >= 2:
            bar_dur = float(np.median(np.diff(dbs)))
            derived_bpm = int(round(240.0 / bar_dur)) if bar_dur > 0 else None
        else:
            derived_bpm = None
        # Prefer database bpm if available, else derived from marker grid
        if bpm is None:
            bpm = derived_bpm
            bpm_source = "MARKER_GRID" if derived_bpm else "UNKNOWN"
        # Use real detected vocal segments for placement. VOX entries are entry
        # points (not full segment ranges) and are kept in analysis for reference.
        vocal_segs = vocal_segments(y_voc, sr)
    else:
        # Auto-detect downbeat grid from drum stem + harmonic flux
        bgd = None
        try:
            y_dr = load_audio(stems["drums"], sr) if "drums" in stems else None
            y_hr = instrumental_audio(song, sr)
            bgd = extract_beat_grid(y_dr, sr, bpm_hint=float(bpm) if bpm else None,
                                    y_harm=y_hr)
        except Exception:
            bgd = None
        if bgd:
            analysis_downbeats = bgd["downbeats"]
            analysis_beats_per_bar = bgd["beats_per_bar"]
        else:
            analysis_downbeats = []
            analysis_beats_per_bar = 4
        vocal_segs = vocal_segments(y_voc, sr)
        marker_data = None

    grid_bpm, grid_resid_med, grid_resid_max = grid_bpm_stats(analysis_downbeats)
    if grid_bpm and bpm_source in ("DRUM_STEM", "INSTRUMENTAL_FALLBACK"):
        bpm = grid_bpm

    analysis = {
        "song": song["name"], "artist": song["artist"], "title": song["title"],
        "bpm": round(float(bpm), 3) if bpm else None, "key": key,
        "bpm_source": bpm_source, "key_source": key_source,
        "id3_bpm": id3_bpm, "id3_key": id3_key,
        "grid_bpm": round(float(grid_bpm), 3) if grid_bpm else None,
        "grid_residual_median_ms": round(float(grid_resid_med), 2),
        "grid_residual_max_ms": round(float(grid_resid_max), 2),
        "grid_drift_warning": grid_drift_warning(grid_resid_med, grid_resid_max),
        "key_major": triad_info.get("major_key") if triad_info else None,
        "key_minor": triad_info.get("minor_key") if triad_info else None,
        "triad_key": triad_info.get("camelot") if triad_info else None,
        "triad_key_score": triad_info.get("score") if triad_info else None,
        "major_triads": triad_info.get("major_triads") if triad_info else [],
        "minor_triads": triad_info.get("minor_triads") if triad_info else [],
        "key_candidates": triad_info.get("candidates") if triad_info else [],
        "tuning_offset_cents": tuning_offset,
        "vocal_segments": vocal_segs,
        "stems": {k: v.name for k, v in stems.items()},
        "downbeats": analysis_downbeats,
        "beats": analysis_downbeats,  # downbeats serve as beat grid
        "bar_phase": 0,
        "beats_per_bar": analysis_beats_per_bar,
    }
    if marker_data:
        analysis["marker_file"] = str(marker_path)
        analysis["vox_entries"] = marker_data.get("vox_entries", [])
        analysis["marker_bpm"] = marker_data.get("bpm")
    song["analysis"] = analysis
    return analysis


def ensure_analysis(song: dict, use_db: bool = True, write_sidecar: bool = False) -> dict:
    if song.get("analysis"):
        return song["analysis"]
    a = load_sidecar(song)
    if a:
        return a
    a = analyze_song(song, use_db=use_db)
    if write_sidecar:
        sidecar_path(song).write_text(json.dumps(a, indent=2), encoding="utf-8")
    return a


# ---------------------------------------------------------------- pairing
def _signed_semi_dist(src_pc: int, tgt_pc: int) -> int:
    d = (tgt_pc - src_pc) % 12
    return d - 12 if d > 6 else d


def pair_plan(vocal_bpm, vocal_key, inst_bpm, inst_key, max_stretch_pct=6.0):
    if not vocal_bpm or not inst_bpm or not vocal_key or not inst_key:
        return None
    stretch = inst_bpm / vocal_bpm
    if abs(stretch - 1.0) * 100.0 > max_stretch_pct:
        return None
    vn, vm = parse_camelot(vocal_key)
    in_, im = parse_camelot(inst_key)
    shift, kclass = 0, None
    if vm == im:
        wheel = min(abs(vn - in_), 12 - abs(vn - in_))
        if wheel == 0:
            kclass = "same"
        elif wheel == 1:
            kclass = "adjacent"
        else:
            dist = _signed_semi_dist(CODE_TO_TONIC_PC[vocal_key], CODE_TO_TONIC_PC[inst_key])
            if 1 <= abs(dist) <= 2:
                shift, kclass = dist, "shifted"
            else:
                return None
    else:
        if vn == in_:
            kclass = "relative"
        else:
            return None
    return {"stretch": stretch, "duration_scale": vocal_bpm / inst_bpm,
            "shift_semitones": int(shift), "key_class": kclass,
            "max_stretch_pct": max_stretch_pct}


def _seg_samples(segs, sr):
    return [(int(round(s["start"] * sr)), int(round(s["end"] * sr))) for s in segs]


def _mask_samples(segs, n, sr):
    mask = np.zeros(n, dtype=bool)
    for a, b in segs:
        a, b = max(a, 0), min(b, n)
        if b > a:
            mask[a:b] = True
    return mask


# ---------------------------------------------------------------- scoring
def _chroma(y, sr):
    import librosa
    return librosa.feature.chroma_cqt(y=np.asarray(y), sr=sr, hop_length=HOP)


def _roughness(mean_chroma):
    c = np.asarray(mean_chroma, dtype=np.float64)
    if c.sum() > 0:
        c = c / c.sum()
    weights = {1: 1.0, 2: 0.30, 3: 0.10, 4: 0.05, 5: 0.0, 6: 0.80}
    total = 0.0
    for i in range(12):
        for j in range(i + 1, 12):
            d = min(j - i, 12 - (j - i))
            total += weights.get(d, 0.0) * c[i] * c[j]
    return float(total)


def _downbeat_eighth_grid(inst_analysis: dict, sr: int, n_samples: int):
    """Eighth-note grid anchored to detected downbeats (bar-1) instead of
    beat_track, so pickup-preserved phrases stay on-grid across drifts."""
    dbs = np.asarray(inst_analysis.get("downbeats") or [], dtype=np.float64)
    bpb = int(inst_analysis.get("beats_per_bar") or 4)
    duration = n_samples / float(sr)
    grid = []
    if len(dbs) >= 2:
        for bd, bd_next in zip(dbs[:-1], dbs[1:]):
            b_dur = bd_next - bd
            for k in range(bpb):
                grid.append(bd + k * (b_dur / bpb))
        grid.append(dbs[-1])
    grid = sorted(g for g in grid if 0 <= g <= duration)
    return grid, None


def score_pair(vocal_song, inst_song, plan, sr: int = SR,
               stem_mode: str = "vocal_on_inst", duck_db: float = 2.8,
               use_bar_warp: bool = True) -> dict:
    import librosa
    va = ensure_analysis(vocal_song, use_db=False)
    ia = ensure_analysis(inst_song, use_db=False)
    vc = bar_chroma_for(vocal_song, sr)
    tc = bar_chroma_for(inst_song, sr)

    y_voc = load_audio(vocal_song["stems"]["vocals"], sr)
    n_out = len(instrumental_audio(inst_song, sr))

    placed_vocal, rep = align_vocal_phrases_chord_locked(
        y_voc, sr, va, ia, plan, n_out,
        src_bar_chroma=vc, tgt_bar_chroma=tc,
        search_bars=2, use_bar_warp=use_bar_warp)

    backing, backing_mode = assemble_backing_and_duck(
        vocal_song, inst_song, placed_vocal, load_audio, sr, plan,
        stem_mode=stem_mode, duck_db=duck_db)

    n = min(len(placed_vocal), len(backing), n_out)
    placed_vocal, backing = placed_vocal[:n], backing[:n]

    # Gain-match vocal to backing (target +3 dB over inst during vocal-active regions).
    # Without this, a single vocal stem is often buried under summed drums+bass+other.
    active = np.abs(placed_vocal) > 1e-4
    if np.any(active):
        v_rms = rms(placed_vocal[active])
        b_rms = rms(backing[active])
        if v_rms > 1e-9 and b_rms > 1e-9:
            target_voc_db = 3.0
            current_db = 20.0 * math.log10(v_rms / max(b_rms, 1e-12))
            gain_db = float(np.clip(target_voc_db - current_db, -6.0, 18.0))
            placed_vocal = (placed_vocal * (10.0 ** (gain_db / 20.0))).astype(np.float32)

    mix = (backing + placed_vocal).astype(np.float32)

    tgt_segs = ia.get("vocal_segments") or []
    cv, ci, cm = _chroma(placed_vocal, sr), _chroma(backing, sr), _chroma(mix, sr)
    times = librosa.frames_to_time(np.arange(cv.shape[1]), sr=sr, hop_length=HOP)
    if tgt_segs:
        fmask = np.zeros(len(times), dtype=bool)
        for s in tgt_segs:
            fmask |= (times >= s["start"]) & (times <= s["end"])
        if not fmask.any():
            fmask = np.ones(len(times), dtype=bool)
    else:
        fmask = np.ones(len(times), dtype=bool)
    f = min(cv.shape[1], ci.shape[1], cm.shape[1])
    fmask = fmask[:f]
    cv, ci, cm = cv[:, :f], ci[:, :f], cm[:, :f]

    def frame_cos(A, B):
        num = np.sum(A * B, axis=0)
        den = np.linalg.norm(A, axis=0) * np.linalg.norm(B, axis=0)
        return np.where(den > 0, num / np.maximum(den, 1e-12), 0.0)

    chroma_corr = float(np.clip(np.mean(frame_cos(cv, ci)[fmask]), -1, 1)) if fmask.any() else 0.0
    _kc, key_clarity = _best_key_from_vector(cm.mean(axis=1))
    key_clarity = float(np.clip(key_clarity, 0, 1))
    diss_rise = _roughness(cm[:, fmask].mean(axis=1)) - _roughness(ci[:, fmask].mean(axis=1))

    grid, _period = _downbeat_eighth_grid(ia, sr, n)
    try:
        onsets = librosa.onset.onset_detect(y=placed_vocal, sr=sr, units="time", hop_length=HOP)
    except Exception:
        onsets = np.array([])
    if len(onsets) and grid:
        g = np.array(grid)
        dists = np.min(np.abs(np.asarray(onsets)[:, None] - g[None, :]), axis=1)
        phase_consistency = float(np.mean(dists <= 0.05))
    else:
        phase_consistency = 0.0

    s_v = librosa.stft(placed_vocal, n_fft=2048, hop_length=HOP)
    s_i = librosa.stft(backing, n_fft=2048, hop_length=HOP)
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    band = (freqs >= 200) & (freqs <= 4000)
    fv = np.mean(np.abs(s_v)[band, :min(s_v.shape[1], s_i.shape[1])], axis=1)
    fi = np.mean(np.abs(s_i)[band, :len(fv)], axis=1)
    if fv.sum() > 0 and fi.sum() > 0:
        mask_overlap = float(np.sum(np.minimum(fv / fv.sum(), fi / fi.sum())))
    else:
        mask_overlap = 0.0

    if tgt_segs:
        smask = _mask_samples(_seg_samples(tgt_segs, sr), n, sr)
    else:
        smask = np.ones(n, dtype=bool)
    voc_db = 20.0 * math.log10(rms(placed_vocal[smask]) / max(rms(backing[smask]), 1e-12))

    win = max(int(sr * 0.05), 1)
    nw = max(n // win, 1)
    wr = np.array([rms(mix[i * win:(i + 1) * win]) for i in range(nw)])
    wdb = 20.0 * np.log10(wr / max(wr.max(), 1e-12) + 1e-12)
    mix_dr = float(np.percentile(wdb, 95) - np.percentile(wdb, 10))

    max_frac = plan["max_stretch_pct"] / 100.0
    harmonic = 20.0 * max(chroma_corr, 0.0) + 10.0 * key_clarity + \
        10.0 * float(np.clip(1.0 - max(diss_rise, 0.0) / 0.02, 0, 1))
    rhythm = 20.0 * phase_consistency + \
        10.0 * float(np.clip(1.0 - abs(plan["stretch"] - 1.0) / 0.15, 0, 1))
    spectral = 12.0 * (1.0 - float(np.clip(mask_overlap, 0, 1))) + \
        9.0 * float(np.clip(1.0 - abs(voc_db - 2.5) / 6.0, 0, 1)) + \
        9.0 * float(np.clip(mix_dr / 18.0, 0, 1))
    total = float(np.clip(harmonic + rhythm + spectral, 0, 100))
    return {
        "total": round(total, 1),
        "harmonic": round(float(harmonic), 2), "rhythm": round(float(rhythm), 2),
        "spectral": round(float(spectral), 2),
        "chroma_corr": round(chroma_corr, 3), "key_clarity": round(key_clarity, 3),
        "diss_rise": round(float(diss_rise), 4), "phase_consistency": round(phase_consistency, 3),
        "stretch": round(float(plan["stretch"]), 3),
        "shift_semitones": int(plan["shift_semitones"]), "key_class": plan["key_class"],
        "mask_overlap": round(mask_overlap, 3), "voc_minus_inst_dB": round(float(voc_db), 1),
        "mix_DR_dB": round(mix_dr, 1),
        "chord_prog_sim": round(float(rep.get("chord_prog_sim", 0.0)), 3),
        "placement_mode": rep.get("mode", "fallback_slot"),
        "backing_mode": backing_mode,
        "_mix": mix, "_placed": placed_vocal, "_inst": backing,
    }


# ---------------------------------------------------------------- tape renders
def _filter(y, sr, cutoff, kind):
    try:
        from scipy.signal import butter, sosfilt
        sos = butter(2, cutoff, btype=kind, fs=sr, output="sos")
        return sosfilt(sos, y).astype(np.float32)
    except Exception:
        x = np.zeros_like(y)
        a = 1.0 - math.exp(-2.0 * math.pi * cutoff / sr) if kind == "low" else None
        prev = 0.0
        for i, v in enumerate(y):
            if kind == "low":
                prev = prev + a * (float(v) - prev)
                x[i] = prev
            else:
                x[i] = float(v) - prev
                prev = prev + 0.02 * (float(v) - prev)
        return x


def _wow(y, sr, depth_s, freq, flutter_s=0.0, flutter_freq=9.0):
    n = len(y)
    if n == 0:
        return y
    t = np.arange(n) / sr
    off = sr * (depth_s * np.sin(2 * np.pi * freq * t) + flutter_s * np.sin(2 * np.pi * flutter_freq * t))
    pos = np.clip(np.arange(n) + off, 0, n - 1)
    return np.interp(pos, np.arange(n), y).astype(np.float32)


def _crackle(y, sr, level=0.15, per_sec=25, seed=0):
    rng = np.random.default_rng(seed)
    out = y.copy()
    count = int(len(y) / sr * per_sec)
    if count <= 0:
        return out
    decay_n = max(int(sr * 0.003), 1)
    kernel = np.exp(-np.arange(decay_n) / max(decay_n / 3.0, 1.0))
    for _ in range(count):
        at = int(rng.integers(0, len(y)))
        amp = float(rng.uniform(-level, level))
        end = min(len(y), at + decay_n)
        out[at:end] += (amp * kernel[:end - at]).astype(np.float32)
    return out


TAPE_VARIANTS = {
    "warm_cassette": dict(lp=7000, hp=70, drive=1.4, wow=0.002, flutter=0.0003, hiss=0.002, crackle=False),
    "vintage_reel": dict(lp=6000, hp=90, drive=2.0, wow=0.004, flutter=0.0008, hiss=0.004, crackle=False),
    "dusty_drifter": dict(lp=5000, hp=80, drive=2.4, wow=0.005, flutter=0.0010, hiss=0.006, crackle=True),
    "overdriven_crush": dict(lp=8000, hp=60, drive=5.0, wow=0.001, flutter=0.0002, hiss=0.001, crackle=False),
    "vaporwave_slowdown": dict(lp=6500, hp=70, drive=1.6, wow=0.003, flutter=0.0005, hiss=0.003, crackle=False, speed=0.82),
}


def render_tape(mix: np.ndarray, sr: int, variant: str) -> np.ndarray:
    if variant not in TAPE_VARIANTS:
        raise ValueError(f"unknown tape variant {variant!r}; choices: {sorted(TAPE_VARIANTS)}")
    cfg = TAPE_VARIANTS[variant]
    y = np.asarray(mix, dtype=np.float32).copy()
    peak0 = float(np.max(np.abs(y))) if len(y) else 0.0
    if "speed" in cfg and cfg["speed"] != 1.0:
        new_len = max(int(len(y) / cfg["speed"]), 1)
        y = np.interp(np.linspace(0, len(y) - 1, new_len), np.arange(len(y)), y).astype(np.float32)
    y = _filter(y, sr, cfg["hp"], "high")
    y = _filter(y, sr, cfg["lp"], "low")
    y = _wow(y, sr, cfg["wow"], 0.4, cfg["flutter"])
    drive = cfg["drive"]
    y = (np.tanh(drive * y) / np.tanh(drive)).astype(np.float32)
    if cfg.get("crackle"):
        y = _crackle(y, sr)
    if cfg.get("hiss", 0) > 0:
        rng = np.random.default_rng(0)
        hiss = _filter(rng.normal(0, 1, len(y)).astype(np.float32), sr, 6000, "low")
        hn = np.max(np.abs(hiss)) if len(hiss) else 1.0
        y = y + (hiss / hn * cfg["hiss"]).astype(np.float32)
    peak = float(np.max(np.abs(y))) if len(y) else 0.0
    target = min(peak0 * 0.98, 0.99) if peak0 > 0 else 0.99
    if peak > 0:
        y = y * (target / peak)
    return np.clip(y, -0.99, 0.99).astype(np.float32)


# ---------------------------------------------------------------- CLI
STEMS_HELP = ("Expected one folder per song containing vocals.wav plus drums.wav, bass.wav "
              "and other.wav (or no_vocals.wav), or a single song folder with those stems.")


def _validate_stems_root(root: Path):
    if not root.exists():
        return f"stems root not found: {root}"
    if not root.is_dir():
        return f"stems root is not a folder: {root}"
    return None


def cmd_analyze(args):
    root = Path(args.root)
    err = _validate_stems_root(root)
    if err:
        print(f"error: {err}")
        print(STEMS_HELP)
        return 2
    songs = find_songs(root)
    if not songs:
        print(f"error: no song folders found under {root}")
        print(STEMS_HELP)
        return 1
    failed = 0
    for song in songs:
        try:
            a = analyze_song(song, use_db=not args.no_db)
            if args.write_sidecars:
                sidecar_path(song).write_text(json.dumps(a, indent=2), encoding="utf-8")
            print(f'{song["name"]}: bpm={a["bpm"]} ({a["bpm_source"]}) key={a["key"]} '
                  f'({a["key_source"]}) vocal_segments={len(a["vocal_segments"])} '
                  f'downbeats={len(a.get("downbeats") or [])} bars={a.get("beats_per_bar", 4)}'
                  f'{" DRIFT" if a.get("grid_drift_warning") else ""}')
        except Exception as e:
            failed += 1
            print(f'ERROR {song["name"]}: {e}')
    return 1 if failed else 0


def _all_pairs(songs, max_stretch_pct, use_db, write_sidecars, stem_mode, duck_db, use_bar_warp):
    for s in songs:
        ensure_analysis(s, use_db=use_db, write_sidecar=write_sidecars)
    usable = [s for s in songs if s["analysis"].get("bpm") and s["analysis"].get("key")]
    skipped = [s for s in songs if s not in usable]
    for s in skipped:
        print(f'SKIP {s["name"]}: bpm/key unresolved {s["analysis"]}')
    results = []
    for v in usable:
        for i in usable:
            if v is i:
                continue
            plan = pair_plan(v["analysis"]["bpm"], v["analysis"]["key"],
                             i["analysis"]["bpm"], i["analysis"]["key"], max_stretch_pct)
            if not plan:
                continue
            sc = score_pair(v, i, plan, stem_mode=stem_mode, duck_db=duck_db,
                            use_bar_warp=use_bar_warp)
            results.append({"vocal_song": v, "inst_song": i, "plan": plan, "scores": sc})
    results.sort(key=lambda r: r["scores"]["total"], reverse=True)
    for rank, r in enumerate(results, 1):
        r["code"] = f"P{rank:03d}"
        r["rank"] = rank
    return results


def cmd_score(args):
    import soundfile as sf
    root = Path(args.root)
    err = _validate_stems_root(root)
    if err:
        print(f"error: {err}")
        print(STEMS_HELP)
        return 2
    if args.max_stretch_pct < 0:
        print("error: --max-stretch-pct must be >= 0")
        return 2
    if args.duck_db < 0:
        print("error: --duck-db must be >= 0")
        return 2
    if args.top < 1:
        print("error: --top must be >= 1")
        return 2
    songs = find_songs(root)
    if not songs:
        print(f"error: no song folders found under {root}")
        print(STEMS_HELP)
        return 1
    stem_mode = "vocal_on_inst" if args.no_duck else args.stem_mode
    duck_db = 0.0 if args.no_duck else args.duck_db
    results = _all_pairs(songs, args.max_stretch_pct, not args.no_db, args.write_sidecars,
                         stem_mode, duck_db, not args.no_warp)
    if not results:
        print("error: no compatible vocal/instrumental pairs found; "
              "check BPM/key or raise --max-stretch-pct")
        return 1
    fields = ["rank", "code", "vocal", "instrumental", "total", "harmonic", "rhythm", "spectral",
              "chroma_corr", "key_clarity", "diss_rise", "phase_consistency", "stretch",
              "shift_semitones", "key_class", "mask_overlap", "voc_minus_inst_dB", "mix_DR_dB",
              "chord_prog_sim", "placement_mode", "backing_mode"]
    rows = []
    for r in results:
        sc = r["scores"]
        rows.append({
            "rank": r["rank"], "code": r["code"],
            "vocal": r["vocal_song"]["name"], "instrumental": r["inst_song"]["name"],
            "total": sc["total"], "harmonic": sc["harmonic"], "rhythm": sc["rhythm"],
            "spectral": sc["spectral"], "chroma_corr": sc["chroma_corr"],
            "key_clarity": sc["key_clarity"], "diss_rise": sc["diss_rise"],
            "phase_consistency": sc["phase_consistency"], "stretch": sc["stretch"],
            "shift_semitones": sc["shift_semitones"], "key_class": sc["key_class"],
            "mask_overlap": sc["mask_overlap"], "voc_minus_inst_dB": sc["voc_minus_inst_dB"],
            "mix_DR_dB": sc["mix_DR_dB"], "chord_prog_sim": sc["chord_prog_sim"],
            "placement_mode": sc["placement_mode"], "backing_mode": sc["backing_mode"],
        })
        print(f'{r["code"]} {sc["total"]:5.1f}  {r["vocal_song"]["name"]} x {r["inst_song"]["name"]}  '
              f'chroma={sc["chroma_corr"]} key={sc["key_clarity"]} phase={sc["phase_consistency"]} '
              f'stretch={sc["stretch"]} shift={sc["shift_semitones"]}st ({sc["key_class"]}) '
              f'chordsim={sc["chord_prog_sim"]} mode={sc["placement_mode"]}')
    if args.out:
        out_path = Path(args.out)
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            with open(out_path, "w", newline="", encoding="utf-8") as fh:
                w = csv.DictWriter(fh, fieldnames=fields)
                w.writeheader()
                w.writerows(rows)
        except OSError as e:
            print(f"error: cannot write scores CSV {out_path}: {e}", file=sys.stderr)
            return 2
        print(f"wrote {len(rows)} rows -> {out_path}")
    if args.render_dir:
        outdir = Path(args.render_dir)
        outdir.mkdir(parents=True, exist_ok=True)
        variants = list(TAPE_VARIANTS) if args.variant == "all" else [args.variant]
        render_entries = []
        for r in results[:args.top]:
            sc = r["scores"]
            base = (f'{r["code"]}_{sanitize(r["vocal_song"]["title"])}_x_'
                    f'{sanitize(r["inst_song"]["title"])}')
            for var in variants:
                mix = np.asarray(sc["_mix"], dtype=np.float32)
                if var == "clean":
                    dest = outdir / post_paths.clean_filename(base)
                    y = np.clip(mix, -0.99, 0.99).astype(np.float32)
                    post_path = post_paths.POST_PATH_CLEAN
                    label = "clean (no saturation)"
                else:
                    y = render_tape(mix, SR, var)
                    dest = outdir / post_paths.saturation_filename(base, var)
                    post_path = post_paths.POST_PATH_SATURATION
                    label = f"saturation:{var}"
                sf.write(str(dest), y, SR)
                render_entries.append({
                    "file": dest.name, "post_path": post_path, "variant": var,
                    "rank": r["rank"],
                    "vocal": r["vocal_song"]["name"],
                    "instrumental": r["inst_song"]["name"],
                    "label": label,
                })
                print(f"rendered {dest} [{label}]")
        (outdir / post_paths.RENDER_MANIFEST).write_text(json.dumps({
            "post_paths": [post_paths.POST_PATH_CLEAN, post_paths.POST_PATH_SATURATION],
            "note": "Saturation is the creative post-mix path (_SATURATION_<variant>.wav). "
                    "Restoration is a separate post-isolation stem path (restore command, "
                    "_RESTORED root). Clean files (_CLEAN.wav) have no saturation.",
            "files": render_entries,
        }, indent=2), encoding="utf-8")
    if getattr(args, "zero_export_dir", None):
        from zero_export import prepare_zero_entry, write_zero_db, write_rekordbox_xml
        zdir = Path(args.zero_export_dir)
        zdir.mkdir(parents=True, exist_ok=True)
        entries = []
        for r in results[:args.top]:
            sc = r["scores"]
            inst = r["inst_song"]
            voc = r["vocal_song"]
            base = (f'{r["code"]}_{sanitize(voc["title"])}_x_'
                    f'{sanitize(inst["title"])}')
            title = f'{voc["artist"]} - {voc["title"]} x {inst["artist"]} - {inst["title"]}'
            entry = prepare_zero_entry(
                sc["_mix"], SR, inst["analysis"], zdir,
                title=title, artist=f'{voc["artist"]} x {inst["artist"]}',
                album="Zero Mashups", genre="Mashup", year=0,
                camelot=inst["analysis"].get("key"),
                filename=f"{base}_CLEAN.wav",
                device_music_dir=args.zero_device_music_dir,
            )
            entries.append(entry)
            print(f'zero-export {entry["local_audio_path"]} bpm={entry["bpm"]} '
                  f'key={entry["camelot"]}({entry["key"]}) '
                  f'grid_start={entry["beat_grid_start_sample"]}'
                  f'{" DRIFT" if entry.get("grid_drift_warning") else ""}')
        write_zero_db(entries, zdir / "zero.db", library_name="Zero Mashups",
                      playlist_name=args.zero_playlist)
        write_rekordbox_xml(entries, zdir / "rekordbox.xml", playlist_name=args.zero_playlist)
        (zdir / "manifest.json").write_text(json.dumps(entries, indent=2), encoding="utf-8")
        print(f"zero export: {len(entries)} track(s) -> {zdir}")
    return 0


def cmd_generate_markers(args):
    """Generate *_vocal_song_labels.txt marker files for song folders via Whisper."""
    if not _WHISPER_AVAILABLE:
        print("error: openai-whisper is not installed; install it with: pip install openai-whisper")
        return 1
    try:
        import whisper as _whisper_mod  # noqa: F401
    except Exception as e:
        print(f"error: cannot import whisper: {e}")
        return 1
    root = Path(args.root)
    err = _validate_stems_root(root)
    if err:
        print(f"error: {err}")
        print(STEMS_HELP)
        return 2
    songs = find_songs(root)
    if not songs:
        print(f"error: no song folders found under {root}")
        print(STEMS_HELP)
        return 1
    model_name = args.whisper_model
    for song in songs:
        marker_path = song["folder"] / f'{song["folder"].name}_vocal_song_labels.txt'
        if marker_path.exists() and not args.overwrite:
            print(f'SKIP (exists): {marker_path.name}')
            continue
        drums = song["stems"].get("drums")
        print(f'Generating markers for {song["name"]} (whisper={model_name})...')
        try:
            grid = generate_bar_grid(
                str(song["stems"]["vocals"]),
                str(drums) if drums else None,
                model_name=model_name,
                bpm_hint=None,
            )
            write_marker_file(marker_path, grid)
            n_bar = len(grid["bar_lines"])
            n_vox = len(grid["vox_entries"])
            print(f'  wrote {marker_path.name}: {n_bar} bar lines, {n_vox} VOX entries, '
                  f'bpm={grid["bpm"]}')
        except Exception as e:
            print(f'  ERROR {song["name"]}: {e}')
    return 0


def main(argv=None):
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(prog="camelot_mashup", description="Camelot mashup engine (recreated + v2).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("analyze", help="detect BPM/key + downbeat grid + vocal markers per song folder")
    a.add_argument("root", type=Path)
    a.add_argument("--no-db", action="store_true", help="skip MusicBrainz lookup (drum/vocal fallbacks only)")
    a.add_argument("--write-sidecars", action="store_true", help="write <folder>.analysis.json per song")
    a.set_defaults(fn=cmd_analyze)
    g = sub.add_parser("generate-markers", help="generate *_vocal_song_labels.txt via Whisper transcription")
    g.add_argument("root", type=Path)
    g.add_argument("--whisper-model", default=cfg["whisper_model"], choices=["tiny", "base", "small"],
                   help="Whisper model size (tiny=fastest, base=good balance, small=best)")
    g.add_argument("--overwrite", action="store_true", help="overwrite existing marker files")
    g.set_defaults(fn=cmd_generate_markers)
    s = sub.add_parser("score", help="score compatible vocal x instrumental pairs, optionally render Tape16")
    s.add_argument("root", type=Path)
    s.add_argument("--out", type=Path, default=None, help="scores CSV path")
    s.add_argument("--max-stretch-pct", type=float, default=cfg["max_stretch_pct"])
    s.add_argument("--no-db", action="store_true")
    s.add_argument("--write-sidecars", action="store_true")
    s.add_argument("--stem-mode", default="vocal_on_inst",
                   choices=list(STEM_MODES),
                   help="stem-swap backing mode (default vocal_on_inst)")
    s.add_argument("--duck-db", type=float, default=cfg["duck_db"],
                   help="presence-band duck depth on 'other' stem (dB)")
    s.add_argument("--no-duck", action="store_true", help="disable spectral ducking")
    s.add_argument("--no-warp", action="store_true", help="disable piecewise bar-by-bar warp")
    s.add_argument("--render-dir", type=Path, default=None)
    s.add_argument("--variant", default=cfg["default_variant"],
                   choices=sorted(TAPE_VARIANTS) + ["all", "clean"],
                   help="saturation post path: clean (no saturation), a tape variant, or all")
    s.add_argument("--top", type=int, default=10)
    s.add_argument("--zero-export-dir", type=Path, default=None,
                   help="also export a Drift DJ Zero package (44.1k stereo WAV + zero.db + rekordbox.xml)")
    s.add_argument("--zero-device-music-dir", default=cfg["zero_device_music_dir"],
                   help="device-side folder where exported WAVs will live (stored in zero.db filepath)")
    s.add_argument("--zero-playlist", default=cfg["zero_playlist"])
    s.set_defaults(fn=cmd_score)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
