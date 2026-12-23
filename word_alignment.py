"""Word/phoneme alignment to 16th-note grid for mashup vocal placement.

Derived from Cheney Musical word-slice approach:
- Uses Whisper word timestamps (equivalent of Edge TTS WordBoundary)
- Snaps word onsets to 16th-note grid of target instrumental
- Enforces minimum gaps between words (>= 0.18 beats, from Cheney method)
- Includes Hann taper and release margin for word slicing
"""

import numpy as np


def build_sixteenth_grid(target_beats, target_bpm, pb=4):
    """Build a 16th-note grid from target DOWNBEAT (bar-start) times.

    Args:
        target_beats: numpy array of downbeat / bar-start times (seconds).
            Each adjacent pair is treated as one bar and split into pb*4
            sixteenth notes. If you only have a beat grid, pass every pb-th
            beat (e.g. beats[::4] for 4/4).
        target_bpm: target tempo (BPM)
        pb: beats per bar (default 4)

    Returns:
        numpy array of 16th-note grid positions (seconds)
    """
    spb = 60.0 / float(target_bpm)
    tgt_sixteenth = []
    if len(target_beats) >= 2:
        for bi in range(len(target_beats) - 1):
            b0, b1 = float(target_beats[bi]), float(target_beats[bi + 1])
            step = (b1 - b0) / float(pb * 4)  # step between consecutive 16th notes
            for k in range(pb * 4):
                tgt_sixteenth.append(b0 + k * step)
        tgt_sixteenth.append(float(target_beats[-1]))
    return np.asarray(tgt_sixteenth, dtype=np.float64)


def snap_to_16th(t, sixteenth_grid):
    """Snap a time value to the nearest 16th note in the grid."""
    if len(sixteenth_grid) == 0:
        return t
    idx = int(np.argmin(np.abs(sixteenth_grid - t)))
    return float(sixteenth_grid[idx])


def align_words_to_grid(words, target_beats, target_bpm, min_gap_beats=0.18):
    """Align Whisper word timestamps to a 16th-note target grid.

    Derived from Cheney Musical word-slice methodology:
    - Each word onset is rounded to the nearest 16th-note grid position
    - Minimum gap of min_gap_beats enforced between consecutive words
    - Backward pass ensures monotonic progression

    Args:
        words: list of dicts with "word", "start", "end" keys (Whisper output)
        target_beats: numpy array of target DOWNBEAT (bar-start) times (seconds)
        target_bpm: target tempo (BPM) for grid construction
        min_gap_beats: minimum gap between consecutive words in beats
                       (0.18 beats ~ reference mashup cadence constraint)

    Returns:
        list of dicts with original keys plus "grid_onset" and "grid_offset"
    """
    sixteenth_grid = build_sixteenth_grid(target_beats, target_bpm)
    spb = 60.0 / float(target_bpm)

    def _snap_to_16th(t):
        if len(sixteenth_grid) == 0:
            return t
        idx = int(np.argmin(np.abs(sixteenth_grid - t)))
        return float(sixteenth_grid[idx])

    results = []
    if not words:
        return results

    for i, w in enumerate(words):
        # Snap onset to nearest 16th note
        onset = round(float(w["start"]), 4)
        grid_onset = _snap_to_16th(onset)

        # Enforce minimum gap from previous word's grid offset
        if i > 0:
            gap_beats = (grid_onset - prev_grid_offset) / spb
            if gap_beats < min_gap_beats:
                grid_onset = prev_grid_offset + min_gap_beats * spb

        # Compute grid offset (end position)
        onset_time = float(w["start"])
        if "end" in w:
            dur = max(float(w["end"]) - onset_time, 0.001)
        else:
            # Default: use 1/16 note duration at target BPM
            dur = max(60.0 / float(target_bpm) / 4.0, 0.05)

        grid_offset = grid_onset + dur

        results.append(
            {
                "word": w["word"],
                "start": onset,
                "end": float(w.get("end", onset_time)),
                "grid_onset": grid_onset,
                "grid_offset": grid_offset,
            }
        )
        prev_grid_offset = grid_offset

    # Backward pass: ensure monotonic progression with minimum gaps
    for i in range(len(results) - 2, -1, -1):
        if results[i]["grid_onset"] >= results[i + 1]["grid_onset"]:
            results[i]["grid_onset"] = results[i + 1]["grid_onset"] - min_gap_beats * spb
        if results[i]["grid_offset"] > results[i + 1]["grid_onset"]:
            results[i]["grid_offset"] = results[i + 1]["grid_onset"] - 0.001

    return results


def apply_word_taper_and_slice(audio, word_info, sr, taper_ms=8.0, release_margin_ms=30.0):
    """Apply Hann taper and release margin to a word slice, per vocal_sample_chopper.py.

    Args:
        audio: numpy array of the vocal stem
        word_info: dict with "start", "end", "grid_onset", "grid_offset" keys
        sr: sample rate
        taper_ms: Hann taper duration in ms (default 8.0 ms, from vocal_sample_chopper.py)
        release_margin_ms: additional release margin in ms (default 30.0 ms)

    Returns:
        tuple of (sliced_audio, center_time) where center_time is the grid-aligned
        position word was placed at, in seconds
    """
    start_s = float(word_info["grid_onset"])
    end_s = float(word_info["grid_offset"])

    # Apply release margin: extend end by release_margin_ms
    release_samples = int(round(release_margin_ms * 1e-3 * sr))
    end_s_adj = min(end_s + release_samples / sr, len(audio) / sr)

    # Extract slice with release margin
    start_sample = max(0, int(round(start_s * sr)))
    end_sample = min(len(audio), int(round(end_s_adj * sr)))

    if end_sample <= start_sample:
        # Return a tiny slice instead
        slice_len = max(1, len(audio) // 100)
        start_sample = max(0, len(audio) // 2 - slice_len // 2)
        end_sample = start_sample + slice_len

    slice_seg = audio[start_sample:end_sample].copy()

    # Apply Hann taper at start (8 ms, from vocal_sample_chopper.py)
    start_taper = int(round(taper_ms * 1e-3 * sr))
    if start_taper > 0 and start_taper < len(slice_seg) // 2:
        ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(start_taper) / float(start_taper)))
        slice_seg[:start_taper] *= ramp.astype(np.float32)

    # Apply Hann taper at end (8 ms, from vocal_sample_chopper.py)
    end_taper = int(round(taper_ms * 1e-3 * sr))
    if end_taper > 0 and end_taper < len(slice_seg) // 2:
        taper_start = len(slice_seg) - end_taper
        if taper_start > 0:
            ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(end_taper) / float(end_taper)))
            slice_seg[taper_start:] *= ramp[::-1].astype(np.float32)

    # Peak-normalize to 0.90, per vocal_sample_chopper.py
    peak = np.max(np.abs(slice_seg)) if len(slice_seg) > 0 else 0
    if peak > 0:
        slice_seg = slice_seg * (0.90 / peak)

    # Center time for placement
    center_time = (start_s + end_s) / 2.0 if "end" in word_info else word_info["grid_onset"]

    return slice_seg, center_time


def compute_word_grid_metrics(words, target_beats, target_bpm, grid_tolerance=0.05):
    """Compute alignment metrics for word-grid placement.

    Args:
        words: list of dicts with "word", "start", "end" keys
        target_beats: numpy array of target beat times
        target_bpm: target tempo
        grid_tolerance: seconds tolerance for considering a word on-grid

    Returns:
        dict with metrics: median_offset_ms, pct_within_tolerance, max_offset_ms
    """
    sixteenth_grid = build_sixteenth_grid(target_beats, target_bpm)

    offsets_ms = []
    for w in words:
        onset = float(w["start"])
        # Find nearest 16th grid position
        idx = int(np.argmin(np.abs(sixteenth_grid - onset)))
        grid_pos = float(sixteenth_grid[idx])
        offset_ms = abs(onset - grid_pos) * 1000
        offsets_ms.append(offset_ms)

    if not offsets_ms:
        return {
            "median_offset_ms": 0.0,
            "pct_within_tolerance_percent": 0.0,
            "max_offset_ms": 0.0,
            "tolerance": f"{grid_tolerance*1000:.0f}ms",
            "word_count": 0,
        }
    offsets_ms = np.array(offsets_ms)
    median_offset = float(np.median(offsets_ms))
    within_tolerance = float(np.mean(offsets_ms <= grid_tolerance * 1000) * 100)
    max_offset = float(np.max(offsets_ms))

    return {
        "median_offset_ms": round(median_offset, 2),
        "pct_within_tolerance_percent": round(within_tolerance, 1),
        "max_offset_ms": round(max_offset, 2),
        "tolerance": f"{grid_tolerance*1000:.0f}ms",
        "word_count": len(words),
    }