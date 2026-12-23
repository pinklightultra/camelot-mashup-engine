"""Downbeat/pickup-preserving, chord-locked vocal slot placement and safe
4-stem swap modes (vocal_on_inst, vocal_plus_drums, drum_swap, auto).

Key design guarantees:
  1. Target harmonic accompaniment is NEVER chopped or stitched (unlike automashup).
  2. Each vocal phrase preserves its pickup (anacrusis) offset relative to its
     source downbeat and snaps within +/- search_bars of the target vocal slot
     using transposed bar-chord progression similarity between Song A's discarded
     bass+other and Song B's bass+other.
  3. Drum stems are NEVER pitch-shifted in stem-swap modes (fixing AutoMasher's bug).
"""

from __future__ import annotations

import numpy as np

from bar_grid import chord_progression_similarity, warp_bar_by_bar
from mix_dsp import clean_vocal_hpf, presence_duck_accompaniment
from word_alignment import (
    align_words_to_grid,
    apply_word_taper_and_slice,
    compute_word_grid_metrics,
    build_sixteenth_grid,
    snap_to_16th,
)

STEM_MODES = ("vocal_on_inst", "vocal_plus_drums", "drum_swap", "auto")


def _apply_edge_fade(seg: np.ndarray, sr: int, fade_ms: float = 15.0) -> np.ndarray:
    n = len(seg)
    f = min(int(round(fade_ms * 1e-3 * sr)), n // 4)
    if f <= 1:
        return seg
    out = seg.copy()
    ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(f) / float(f)))
    out[:f] *= ramp.astype(np.float32)
    out[-f:] *= ramp[::-1].astype(np.float32)
    return out


def _synth_segments_from_grid(downbeats: np.ndarray, beats_per_bar: int = 4,
                              phrase_bars: int = 4) -> list:
    """Synthetic vocal slots from the downbeat grid when no vocal segments were
    detected (quiet/breathy/sparse vocals). Phrases of `phrase_bars` bars each."""
    if len(downbeats) < 2:
        return []
    segs = []
    n_bars = len(downbeats) - 1
    i = 0
    while i + phrase_bars <= n_bars:
        s = float(downbeats[i])
        e = float(downbeats[i + phrase_bars])
        segs.append({"start": round(s, 3), "end": round(e, 3)})
        i += phrase_bars
    return segs


def _nearest_bar_index(db: np.ndarray, t: float) -> int:
    """Return index b of the downbeat anchor closest to t (preferring the bar
    containing t unless t is a short pickup < 1.5 beats before the next bar)."""
    if len(db) < 2:
        return 0
    idx = int(np.argmin(np.abs(db - t)))
    return int(np.clip(idx, 0, max(len(db) - 2, 0)))


def _median_bar_dur(db: np.ndarray, bpm: float | None, beats_per_bar: int = 4) -> float:
    """Median bar duration from downbeat array, in seconds (ignores tiny gaps)."""
    if len(db) >= 2:
        diffs = np.diff(db)
        good = diffs[diffs > 0.3]
        if len(good):
            return float(np.median(good))
    return beats_per_bar * 60.0 / float(bpm or 120.0)


def align_vocal_phrases_chord_locked(
    y_voc_raw, sr, vocal_analysis, inst_analysis, plan, n_out,
    src_bar_chroma=None, tgt_bar_chroma=None, search_bars=2, use_bar_warp=True,
):
    """Pitch-shift y_voc_raw, preserve pickup offsets relative to source downbeats,
    snap each phrase to the best chord-matching bar near the instrumental's own
    vocal slot, and stretch bar-by-bar (or by local bar tempo ratio)."""
    import librosa

    y_voc = clean_vocal_hpf(np.asarray(y_voc_raw, dtype=np.float32), sr, cutoff_hz=115.0)
    shift = int(plan.get("shift_semitones", 0))
    if shift != 0 and len(y_voc) >= 512:
        y_voc = librosa.effects.pitch_shift(y_voc, sr=sr, n_steps=float(shift)).astype(np.float32)

    src_segs = list(vocal_analysis.get("vocal_segments") or [])
    tgt_segs = list(inst_analysis.get("vocal_segments") or [])
    src_db = np.asarray(vocal_analysis.get("downbeats") or [], dtype=np.float64)
    tgt_db = np.asarray(inst_analysis.get("downbeats") or [], dtype=np.float64)
    bpb = int(inst_analysis.get("beats_per_bar") or 4)

    out = np.zeros(n_out, dtype=np.float32)

    if len(src_db) < 2 or len(tgt_db) < 2:
        stretch = float(plan.get("stretch", 1.0))
        y_st = (librosa.effects.time_stretch(y_voc, rate=stretch).astype(np.float32)
                if abs(stretch - 1.0) > 0.0001 else y_voc)
        end = min(n_out, len(y_st))
        out[:end] = y_st[:end]
        return out, {"mode": "fallback_slot", "chord_prog_sim": 0.0, "phrases": []}

    src_had_segs = len(src_segs) > 0
    tgt_had_segs = len(tgt_segs) > 0
    if not src_had_segs and len(src_db) >= 2:
        src_segs = _synth_segments_from_grid(src_db, bpb, phrase_bars=4)
    if not tgt_had_segs and len(tgt_db) >= 2:
        tgt_segs = _synth_segments_from_grid(tgt_db, bpb, phrase_bars=4)

    src_bar_dur = _median_bar_dur(src_db, vocal_analysis.get("bpm"), bpb)
    tgt_bar_dur = _median_bar_dur(tgt_db, inst_analysis.get("bpm"), bpb)
    src_beat_dur = src_bar_dur / bpb
    tgt_beat_dur = tgt_bar_dur / bpb
    n_tgt_bars = len(tgt_db) - 1
    n_src_bars = len(src_db) - 1

    have_chords = (
        src_bar_chroma is not None
        and tgt_bar_chroma is not None
        and len(src_bar_chroma) >= 1
        and len(tgt_bar_chroma) >= 1
    )

    phrase_logs = []
    chord_sims = []
    min_next_sample = 0
    mapped = min(len(src_segs), len(tgt_segs))

    # Build 16th-note grid from target downbeats for word/phrase onset snapping.
    tgt_sixteenth = []
    if len(tgt_db) >= 2:
        for bi in range(len(tgt_db) - 1):
            b0, b1 = float(tgt_db[bi]), float(tgt_db[bi + 1])
            step = (b1 - b0) / float(bpb * 4)
            for k in range(bpb * 4):
                tgt_sixteenth.append(b0 + k * step)
        tgt_sixteenth.append(float(tgt_db[-1]))
    tgt_sixteenth = np.asarray(tgt_sixteenth, dtype=np.float64)

    def _snap_to_16th(t: float) -> float:
        if len(tgt_sixteenth) == 0:
            return t
        idx = int(np.argmin(np.abs(tgt_sixteenth - t)))
        return float(tgt_sixteenth[idx])

    def _place_one(s_start: float, s_end: float, anchor_tgt_time: float) -> None:
        nonlocal min_next_sample
        src_b = _nearest_bar_index(src_db, s_start)
        local_src_bar = (src_db[src_b + 1] - src_db[src_b]) if src_b + 1 < len(src_db) else src_bar_dur
        local_src_beat = max(local_src_bar / bpb, 0.15)
        pickup_beats = (s_start - src_db[src_b]) / local_src_beat
        while pickup_beats < -2.0 and src_b > 0:
            src_b -= 1
            local_src_bar = src_db[src_b + 1] - src_db[src_b]
            local_src_beat = max(local_src_bar / bpb, 0.15)
            pickup_beats = (s_start - src_db[src_b]) / local_src_beat
        while pickup_beats > 2.0 and src_b + 1 < n_src_bars:
            src_b += 1
            local_src_bar = src_db[src_b + 1] - src_db[src_b]
            local_src_beat = max(local_src_bar / bpb, 0.15)
            pickup_beats = (s_start - src_db[src_b]) / local_src_beat

        span_bars = max(1, int(round((s_end - s_start) / max(src_bar_dur, 0.4))))

        desired = anchor_tgt_time - pickup_beats * tgt_beat_dur
        snapped = _snap_to_16th(desired)
        base_tgt_b = _nearest_bar_index(tgt_db, snapped)
        best_b = base_tgt_b
        best_csim = 0.0

        if have_chords:
            s_end_b = min(src_b + span_bars, len(src_bar_chroma))
            lo_b = max(0, base_tgt_b - int(search_bars))
            hi_b = min(len(tgt_bar_chroma) - 1, base_tgt_b + int(search_bars))
            for cand_b in range(lo_b, hi_b + 1):
                t_end_b = min(cand_b + span_bars, len(tgt_bar_chroma))
                if t_end_b <= cand_b:
                    continue
                csim = chord_progression_similarity(
                    src_bar_chroma[src_b:s_end_b],
                    tgt_bar_chroma[cand_b:t_end_b],
                    shift_semitones=shift,
                )
                if csim > best_csim:
                    best_csim = csim
                    best_b = cand_b

        local_tgt_bar = (tgt_db[best_b + 1] - tgt_db[best_b]) if best_b + 1 < len(tgt_db) else tgt_bar_dur
        local_tgt_beat = max(local_tgt_bar / bpb, 0.15)
        if best_b != base_tgt_b:
            tgt_start_time = max(0.0, float(tgt_db[best_b]) + pickup_beats * local_tgt_beat)
        else:
            tgt_start_time = max(0.0, snapped + pickup_beats * local_tgt_beat)
        at_sample = int(round(tgt_start_time * sr))
        if at_sample < min_next_sample:
            at_sample = min_next_sample
        if at_sample >= n_out:
            return

        if (
            use_bar_warp
            and span_bars >= 2
            and src_b + span_bars < len(src_db)
            and best_b + span_bars < len(tgt_db)
            and abs(pickup_beats) <= 0.35
        ):
            warped_bars = warp_bar_by_bar(
                y_voc, sr,
                src_db[src_b:src_b + span_bars + 1],
                tgt_db[best_b:best_b + span_bars + 1],
            )
            at_sample = max(min_next_sample, int(round(tgt_db[best_b] * sr)))
            piece = _apply_edge_fade(warped_bars, sr)
        else:
            s0 = max(int(round(s_start * sr)), 0)
            s1 = min(int(round(s_end * sr)), len(y_voc))
            if s1 <= s0 + 16:
                return
            raw_piece = y_voc[s0:s1]
            if src_b + span_bars < len(src_db) and best_b + span_bars < len(tgt_db):
                s_span = src_db[src_b + span_bars] - src_db[src_b]
                t_span = tgt_db[best_b + span_bars] - tgt_db[best_b]
                rate = s_span / t_span if t_span > 0.1 else float(plan.get("stretch", 1.0))
                g_rate = float(plan.get("stretch", 1.0))
                rate = float(np.clip(rate, g_rate * 0.85, g_rate * 1.15))
            else:
                rate = float(plan.get("stretch", 1.0))
            if abs(rate - 1.0) > 0.001 and len(raw_piece) >= 512:
                stretched = librosa.effects.time_stretch(raw_piece, rate=rate).astype(np.float32)
            else:
                stretched = raw_piece.copy()
            piece = _apply_edge_fade(stretched, sr)

        end = min(n_out, at_sample + len(piece))
        if end > at_sample:
            out[at_sample:end] += piece[:end - at_sample]
            min_next_sample = end
            if have_chords:
                chord_sims.append(best_csim)
                phrase_logs.append({
                    "src_bar": int(src_b),
                    "tgt_bar": int(best_b),
                    "bar_shift": int(best_b - base_tgt_b),
                    "pickup_beats": round(float(pickup_beats), 2),
                    "chord_sim": round(float(best_csim), 3),
                })

    ds = float(plan.get("duration_scale", 1.0))
    dur_out = n_out / float(sr)
    for seg in src_segs:
        anchor_t = seg["start"] * ds
        if anchor_t >= dur_out:
            continue
        _place_one(seg["start"], seg["end"], anchor_t)

    mean_csim = float(np.mean(chord_sims)) if chord_sims else 0.0
    return out, {
        "mode": "downbeat_chord_locked",
        "chord_prog_sim": round(mean_csim, 3),
        "phrases": phrase_logs,
    }


def assemble_backing_and_duck(vocal_song, inst_song, placed_vocal, load_audio_fn,
                              sr: int, plan, stem_mode: str = "vocal_on_inst",
                              duck_db: float = 2.8) -> tuple:
    """Build the instrumental backing for the requested stem_mode and apply
    presence-band dynamic spectral ducking ONLY to the melodic 'other' stem.
    Drums are NEVER pitch-shifted."""
    import librosa

    v_stems = vocal_song["stems"]
    i_stems = inst_song["stems"]
    n = len(placed_vocal)

    def _fit(arr: np.ndarray) -> np.ndarray:
        if len(arr) >= n:
            return arr[:n].astype(np.float32)
        out = np.zeros(n, dtype=np.float32)
        out[:len(arr)] = arr
        return out

    def _warped_drums_from_a() -> np.ndarray | None:
        if "drums" not in v_stems:
            return None
        yd = load_audio_fn(v_stems["drums"], sr).astype(np.float32)
        src_db = np.asarray((vocal_song.get("analysis") or {}).get("downbeats") or [], dtype=np.float64)
        tgt_db = np.asarray((inst_song.get("analysis") or {}).get("downbeats") or [], dtype=np.float64)
        if len(src_db) >= 3 and len(tgt_db) >= 3:
            n_bars = min(len(src_db), len(tgt_db)) - 1
            warped = warp_bar_by_bar(yd, sr, src_db[:n_bars + 1], tgt_db[:n_bars + 1])
            at = int(round(tgt_db[0] * sr))
            out = np.zeros(n, dtype=np.float32)
            end = min(n, at + len(warped))
            if end > at:
                out[at:end] = warped[:end - at]
            return out
        stretch = float(plan.get("stretch", 1.0))
        if abs(stretch - 1.0) > 0.0001:
            yd = librosa.effects.time_stretch(yd, rate=stretch).astype(np.float32)
        return _fit(yd)

    has_4stem_b = "bass" in i_stems and "other" in i_stems

    if stem_mode == "vocal_plus_drums" and has_4stem_b and "drums" in v_stems:
        drums = _warped_drums_from_a()
        bass = _fit(load_audio_fn(i_stems["bass"], sr))
        other = _fit(load_audio_fn(i_stems["other"], sr))
        if duck_db > 0:
            other = presence_duck_accompaniment(placed_vocal, other, sr, max_duck_db=duck_db)
        return (drums + bass + other).astype(np.float32), "vocal_plus_drums"

    if stem_mode == "drum_swap" and has_4stem_b and "drums" in v_stems and "vocals" in i_stems:
        drums = _warped_drums_from_a()
        bass = _fit(load_audio_fn(i_stems["bass"], sr))
        other = _fit(load_audio_fn(i_stems["other"], sr))
        voc_b = clean_vocal_hpf(_fit(load_audio_fn(i_stems["vocals"], sr)), sr, cutoff_hz=115.0)
        if duck_db > 0:
            other = presence_duck_accompaniment(voc_b, other, sr, max_duck_db=duck_db)
        return (drums + bass + other + voc_b).astype(np.float32), "drum_swap"

    if has_4stem_b and "drums" in i_stems:
        drums = _fit(load_audio_fn(i_stems["drums"], sr))
        bass = _fit(load_audio_fn(i_stems["bass"], sr))
        other = _fit(load_audio_fn(i_stems["other"], sr))
        if duck_db > 0:
            other = presence_duck_accompaniment(placed_vocal, other, sr, max_duck_db=duck_db)
        return (drums + bass + other).astype(np.float32), "vocal_on_inst"

    if "no_vocals" in i_stems:
        inst = _fit(load_audio_fn(i_stems["no_vocals"], sr))
    else:
        parts = [_fit(load_audio_fn(i_stems[k], sr)) for k in ("drums", "bass", "other") if k in i_stems]
        inst = np.sum(parts, axis=0).astype(np.float32) if parts else np.zeros(n, dtype=np.float32)
    if duck_db > 0:
        inst = presence_duck_accompaniment(placed_vocal, inst, sr, max_duck_db=min(duck_db, 2.0))
    return inst, "vocal_on_inst"
