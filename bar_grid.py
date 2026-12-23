"""Beat, downbeat (bar-1), bar-synchronous chord/chroma matrices, and
piecewise bar-by-bar time-warping.

Inspired by darinchau/AutoMasher (bar-normalized chord matching + piecewise
downbeat stretching) and ax-le/automashup (barwise section time-stretching),
implemented in pure NumPy/SciPy/librosa without natten or madmom C++ builds.
"""
from __future__ import annotations

import math
import numpy as np

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def _bandpass_1d(y: np.ndarray, sr: int, lo: float, hi: float) -> np.ndarray:
    from scipy.signal import butter, sosfiltfilt
    nyq = 0.5 * sr
    lo_n = max(lo / nyq, 1e-4)
    hi_n = min(hi / nyq, 0.99)
    if lo_n >= hi_n or len(y) < 32:
        return np.asarray(y, dtype=np.float32)
    sos = butter(2, [lo_n, hi_n], btype="bandpass", output="sos")
    return sosfiltfilt(sos, np.asarray(y, dtype=np.float32)).astype(np.float32)


def _regularize_beats(raw_beats: np.ndarray, duration: float, bpm_hint: float | None) -> np.ndarray:
    """Fill leading/trailing beat gaps and reconcile 2x/0.5x octave beat tracking against bpm_hint."""
    raw = np.asarray([float(b) for b in raw_beats if 0.0 <= b <= duration], dtype=np.float64)
    if bpm_hint and bpm_hint > 0 and len(raw) >= 3:
        target_ibi = 60.0 / float(bpm_hint)
        raw_ibi = float(np.median(np.diff(raw)))
        if 1.65 * target_ibi <= raw_ibi <= 2.40 * target_ibi:
            # Beat tracker locked onto half-time; subdivide each beat interval
            sub = []
            for a, b in zip(raw[:-1], raw[1:]):
                sub.append(a)
                sub.append(0.5 * (a + b))
            sub.append(raw[-1])
            raw = np.asarray(sub, dtype=np.float64)
        elif 0.40 * target_ibi <= raw_ibi <= 0.62 * target_ibi:
            # Beat tracker locked onto double-time; decimate by 2
            raw = raw[::2]

    if len(raw) >= 2:
        diffs = np.diff(raw)
        good = diffs[(diffs > 0.20) & (diffs < 1.50)]
        ibi = float(np.median(good)) if len(good) else (60.0 / float(bpm_hint or 120.0))
    else:
        ibi = 60.0 / float(bpm_hint or 120.0)
    ibi = max(ibi, 0.20)

    if len(raw) == 0:
        return np.arange(0.0, max(duration, ibi), ibi, dtype=np.float64)

    beats = list(float(b) for b in raw)

    # Prepend beats back toward t=0. Allow one missing beat just before the
    # first detected beat (clamped to 0) so a clip trimmed on a downbeat keeps
    # its grid anchored at the start.
    prepend = []
    t = beats[0] - ibi
    while t >= -0.65 * ibi:
        prepend.append(max(t, 0.0))
        t -= ibi
    prepend.reverse()

    # Subdivide any internal gaps > 1.75 * ibi (breakdowns / rests)
    filled = prepend + [beats[0]]
    for b in beats[1:]:
        gap = b - filled[-1]
        if gap > 1.75 * ibi:
            steps = int(round(gap / ibi))
            for s in range(1, steps):
                filled.append(filled[-1] + gap / steps)
                # wait: step from anchor, not cumulative
            # recompute cleanly from anchor
            anchor = filled[-(steps)] if steps > 1 else filled[-1]
            if steps > 1:
                del filled[-(steps - 1):]
                for s in range(1, steps):
                    filled.append(anchor + s * (gap / steps))
        filled.append(b)

    # Append beats up to duration
    t = filled[-1] + ibi
    while t <= duration - 0.05 * ibi:
        filled.append(t)
        t += ibi

    return np.asarray(sorted(set(round(x, 6) for x in filled)), dtype=np.float64)


def _downbeat_phase_scores(y_d, sr, beats, y_harm, beats_per_bar):
    import librosa
    y_kick = _bandpass_1d(y_d, sr, 45.0, 160.0)
    y_snare = _bandpass_1d(y_d, sr, 250.0, 3500.0)
    pre = int(0.025 * sr)
    post = int(0.065 * sr)

    kick_e = np.zeros(len(beats), dtype=np.float64)
    snare_e = np.zeros(len(beats), dtype=np.float64)
    for idx, bt in enumerate(beats):
        c = int(round(bt * sr))
        a, b = max(0, c - pre), min(len(y_d), c + post)
        if b > a:
            kick_e[idx] = float(np.sqrt(np.mean(y_kick[a:b] ** 2) + 1e-12))
            snare_e[idx] = float(np.sqrt(np.mean(y_snare[a:b] ** 2) + 1e-12))
    if kick_e.max() > 0:
        kick_e /= kick_e.max()
    if snare_e.max() > 0:
        snare_e /= snare_e.max()

    harm_flux = np.zeros(len(beats), dtype=np.float64)
    if y_harm is not None and len(y_harm) >= sr:
        try:
            hop = 512
            ch = librosa.feature.chroma_cqt(y=np.asarray(y_harm, dtype=np.float32), sr=sr, hop_length=hop)
            norms = np.linalg.norm(ch, axis=0, keepdims=True)
            ch_n = ch / np.maximum(norms, 1e-12)
            beat_frames = np.clip(librosa.time_to_frames(beats, sr=sr, hop_length=hop), 0, ch_n.shape[1] - 1)
            prev_vec = None
            for idx in range(len(beats)):
                f0 = beat_frames[idx]
                f1 = beat_frames[idx + 1] if idx + 1 < len(beats) else ch_n.shape[1]
                f1 = max(f1, f0 + 1)
                vec = ch_n[:, f0:min(f1, ch_n.shape[1])].mean(axis=1)
                nrm = np.linalg.norm(vec)
                if nrm > 0:
                    vec = vec / nrm
                if prev_vec is not None:
                    harm_flux[idx] = float(1.0 - np.clip(np.dot(vec, prev_vec), -1.0, 1.0))
                prev_vec = vec
            if harm_flux.max() > 0:
                harm_flux /= harm_flux.max()
        except Exception:
            pass

    phase_scores = np.zeros(beats_per_bar, dtype=np.float64)
    for p in range(beats_per_bar):
        idx_1 = np.arange(p, len(beats), beats_per_bar)
        score = 1.0 * float(np.mean(kick_e[idx_1])) + 0.85 * float(np.mean(harm_flux[idx_1]))
        if beats_per_bar == 4:
            idx_2 = np.arange((p + 1) % 4, len(beats), 4)
            idx_4 = np.arange((p + 3) % 4, len(beats), 4)
            idx_3 = np.arange((p + 2) % 4, len(beats), 4)
            backbeat = 0.5 * (float(np.mean(snare_e[idx_2])) + float(np.mean(snare_e[idx_4])))
            half_time_snare = float(np.mean(snare_e[idx_3]))
            score += 0.45 * max(backbeat, 0.85 * half_time_snare)
            score += 0.25 * float(np.mean(kick_e[idx_3]))
        phase_scores[p] = score
    return phase_scores


def _best_phase(phase_scores, beats, beats_per_bar):
    best_phase = int(np.argmax(phase_scores))
    # Near-tie phases: prefer the earliest downbeat. Trimming or leading
    # silence can make the periodic phase scores nearly equal.
    top_score = float(np.max(phase_scores))
    tol = 0.05 * max(abs(top_score), 1e-9)
    candidates = [p for p in range(beats_per_bar) if phase_scores[p] >= top_score - tol]
    if len(candidates) > 1 and len(beats) >= beats_per_bar:
        best_phase = min(candidates, key=lambda p: float(beats[p]))
    return best_phase


def extract_beat_grid(
    y_drums: np.ndarray,
    sr: int,
    bpm_hint: float | None = None,
    y_harm: np.ndarray | None = None,
    beats_per_bar: int = 4,
) -> dict:
    """Extract beat timestamps and bar-1 downbeats from a drum stem (+ optional
    harmonic stem for chord-change flux on beat 1)."""
    import librosa

    y_d = np.asarray(y_drums, dtype=np.float32)
    duration = len(y_d) / float(sr) if sr > 0 else 0.0
    if duration <= 0.5:
        return {"beats": [], "downbeats": [], "bar_phase": 0, "beats_per_bar": beats_per_bar}

    if bpm_hint is None:
        # Use the engine's drum tempo estimator instead of letting beat_track
        # default to 120 BPM (which causes octave errors, e.g. 202 vs 101).
        try:
            from camelot_mashup import drum_tempo as _drum_tempo
            bpm_hint = float(_drum_tempo(y_d, sr))
        except Exception:
            bpm_hint = None

    raw_beats = np.array([], dtype=np.float64)
    try:
        _tempo, bt = librosa.beat.beat_track(
            y=y_d,
            sr=sr,
            start_bpm=float(bpm_hint or 120.0),
            tightness=100,
            units="time",
        )
        raw_beats = np.asarray(bt, dtype=np.float64)
    except Exception:
        raw_beats = np.array([], dtype=np.float64)

    beats = None
    # Slow tracks (< 90 BPM): direct beat tracking can lock onto irregular
    # beats. Track at double tempo then decimate and keep the parity with the
    # better downbeat phase score.
    if bpm_hint and float(bpm_hint) < 90.0:
        try:
            _t2, bt2 = librosa.beat.beat_track(
                y=y_d, sr=sr, start_bpm=float(bpm_hint) * 2.0,
                tightness=100, units="time")
            rb2 = np.asarray(bt2, dtype=np.float64)
            if len(rb2) >= 2 * beats_per_bar:
                best_cand = None
                for parity in (0, 1):
                    cand = _regularize_beats(rb2[parity::2], duration, bpm_hint)
                    if len(cand) < beats_per_bar or len(cand) < 2:
                        continue
                    cand_bpm = 60.0 / float(np.median(np.diff(cand)))
                    if abs(cand_bpm - float(bpm_hint)) / float(bpm_hint) > 0.15:
                        continue
                    ps = _downbeat_phase_scores(y_d, sr, cand, y_harm, beats_per_bar)
                    score = float(np.max(ps))
                    if best_cand is None or score > best_cand[0]:
                        best_cand = (score, cand)
                if best_cand is not None:
                    beats = best_cand[1]
        except Exception:
            beats = None
    if beats is None:
        beats = _regularize_beats(raw_beats, duration, bpm_hint)
    if len(beats) < beats_per_bar:
        return {
            "beats": [round(float(b), 4) for b in beats],
            "downbeats": [round(float(beats[0]), 4)] if len(beats) else [0.0],
            "bar_phase": 0,
            "beats_per_bar": beats_per_bar,
        }

    # Score each candidate downbeat phase p in 0..beats_per_bar-1:
    #   1. Kick energy (45-160 Hz) in a [-25 ms, +65 ms] window around beat 1
    #   2. Backbeat snare/transient energy (250-3500 Hz) on beat 3 (or 2 & 4)
    #   3. Harmonic chord-change flux at beat 1 when y_harm is supplied
    phase_scores = _downbeat_phase_scores(y_d, sr, beats, y_harm, beats_per_bar)
    best_phase = _best_phase(phase_scores, beats, beats_per_bar)
    downbeats = beats[best_phase::beats_per_bar]
    return {
        "beats": [round(float(b), 4) for b in beats],
        "downbeats": [round(float(d), 4) for d in downbeats],
        "bar_phase": best_phase,
        "beats_per_bar": beats_per_bar,
    }


def _triad_templates() -> tuple[list[str], np.ndarray]:
    names = []
    mats = []
    for root in range(12):
        maj = np.zeros(12, dtype=np.float64)
        maj[[root, (root + 4) % 12, (root + 7) % 12]] = [1.0, 0.8, 0.9]
        maj /= np.linalg.norm(maj)
        names.append(NOTES[root])
        mats.append(maj)

        min_t = np.zeros(12, dtype=np.float64)
        min_t[[root, (root + 3) % 12, (root + 7) % 12]] = [1.0, 0.8, 0.9]
        min_t /= np.linalg.norm(min_t)
        names.append(f"{NOTES[root]}m")
        mats.append(min_t)
    return names, np.vstack(mats)  # (24, 12)


TRIAD_NAMES, TRIAD_MATRIX = _triad_templates()


def compute_bar_chord_matrix(
    y_harm: np.ndarray,
    sr: int,
    downbeats: list[float] | np.ndarray,
    beats_per_bar: int = 4,
    smooth_reg: float = 0.20,
    viterbi_penalty: float = 0.25,
) -> dict:
    """Compute a bar-synchronous chroma tensor (n_bars, beats_per_bar, 12) and
    Viterbi-smoothed per-bar triad labels on harmonic stems (bass + other)."""
    import librosa

    dbs = np.asarray(downbeats, dtype=np.float64)
    y_h = np.asarray(y_harm, dtype=np.float32)
    if len(dbs) < 2 or len(y_h) < sr // 2:
        return {"bar_chroma": np.zeros((0, beats_per_bar, 12), dtype=np.float32), "bar_chords": []}

    hop = 512
    ch = librosa.feature.chroma_cqt(y=y_h, sr=sr, hop_length=hop)
    n_frames = ch.shape[1]
    n_bars = len(dbs) - 1
    mat = np.zeros((n_bars, beats_per_bar, 12), dtype=np.float64)

    for b in range(n_bars):
        t0, t1 = dbs[b], dbs[b + 1]
        if t1 <= t0:
            continue
        sub_dt = (t1 - t0) / beats_per_bar
        for k in range(beats_per_bar):
            s_t = t0 + k * sub_dt
            e_t = s_t + sub_dt
            f0 = int(np.clip(round(s_t * sr / hop), 0, n_frames - 1))
            f1 = int(np.clip(round(e_t * sr / hop), f0 + 1, n_frames))
            vec = ch[:, f0:f1].mean(axis=1)
            nrm = np.linalg.norm(vec)
            if nrm > 1e-9:
                vec = vec / nrm
            mat[b, k, :] = vec

    # Temporal smoothing across consecutive beat cells to suppress passing-note flicker
    flat = mat.reshape(-1, 12)
    if len(flat) >= 3 and smooth_reg > 0:
        sm = flat.copy()
        w_self = 1.0 - smooth_reg
        w_nb = 0.5 * smooth_reg
        sm[1:-1] = w_self * flat[1:-1] + w_nb * (flat[:-2] + flat[2:])
        norms = np.linalg.norm(sm, axis=1, keepdims=True)
        sm = np.where(norms > 1e-9, sm / np.maximum(norms, 1e-12), sm)
        mat = sm.reshape(n_bars, beats_per_bar, 12)

    # Viterbi-smoothed bar-level triad sequence (inspired by AutoMasher chord.py)
    bar_vecs = mat.mean(axis=1)  # (n_bars, 12)
    b_norms = np.linalg.norm(bar_vecs, axis=1, keepdims=True)
    bar_vecs_n = np.where(b_norms > 1e-9, bar_vecs / np.maximum(b_norms, 1e-12), bar_vecs)
    logits = bar_vecs_n @ TRIAD_MATRIX.T  # (n_bars, 24)

    K = logits.shape[1]
    dp = np.zeros_like(logits)
    back = np.zeros((n_bars, K), dtype=int)
    dp[0] = logits[0]
    eye_pen = viterbi_penalty * (1.0 - np.eye(K))
    for t in range(1, n_bars):
        # scores[prev, curr] = dp[t-1, prev] - penalty(prev != curr)
        scores = dp[t - 1][:, None] - eye_pen
        best_prev = np.argmax(scores, axis=0)
        dp[t] = logits[t] + scores[best_prev, np.arange(K)]
        back[t] = best_prev

    idx_seq = np.zeros(n_bars, dtype=int)
    idx_seq[-1] = int(np.argmax(dp[-1]))
    for t in range(n_bars - 2, -1, -1):
        idx_seq[t] = back[t + 1, idx_seq[t + 1]]

    chords = [TRIAD_NAMES[i] for i in idx_seq]
    return {"bar_chroma": mat.astype(np.float32), "bar_chords": chords}


def chord_progression_similarity(
    src_bar_chroma: np.ndarray,
    tgt_bar_chroma: np.ndarray,
    shift_semitones: int = 0,
) -> float:
    """Mean beat-synchronous cosine similarity between two bar-chroma slices
    after transposing src_bar_chroma by shift_semitones."""
    a = np.asarray(src_bar_chroma, dtype=np.float64)
    b = np.asarray(tgt_bar_chroma, dtype=np.float64)
    n = min(len(a), len(b))
    if n <= 0:
        return 0.0
    a = np.roll(a[:n], int(shift_semitones), axis=-1).reshape(-1, 12)
    b = b[:n].reshape(-1, 12)
    num = np.sum(a * b, axis=1)
    den = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
    valid = den > 1e-9
    if not np.any(valid):
        return 0.0
    return float(np.clip(np.mean(num[valid] / den[valid]), -1.0, 1.0))


def warp_bar_by_bar(
    y: np.ndarray,
    sr: int,
    src_downbeats: list[float] | np.ndarray,
    tgt_downbeats: list[float] | np.ndarray,
    crossfade_ms: float = 12.0,
    max_local_dev: float = 0.22,
) -> np.ndarray:
    """Piecewise bar-by-bar time-stretching from src_downbeats to tgt_downbeats
    with raised-cosine overlap-add crossfades so bar seams never click."""
    import librosa

    src_db = np.asarray(src_downbeats, dtype=np.float64)
    tgt_db = np.asarray(tgt_downbeats, dtype=np.float64)
    n_bars = min(len(src_db), len(tgt_db)) - 1
    if n_bars <= 0 or len(y) == 0:
        return np.asarray(y, dtype=np.float32)

    xf = max(int(round(crossfade_ms * 1e-3 * sr)), 0)
    total_out = max(int(round((tgt_db[n_bars] - tgt_db[0]) * sr)), 1)
    out = np.zeros(total_out, dtype=np.float32)

    src_total = max(src_db[n_bars] - src_db[0], 1e-6)
    tgt_total = max(tgt_db[n_bars] - tgt_db[0], 1e-6)
    global_rate = src_total / tgt_total

    for b in range(n_bars):
        s0 = max(int(round(src_db[b] * sr)) - (xf if b > 0 else 0), 0)
        s1 = min(int(round(src_db[b + 1] * sr)) + (xf if b + 1 < n_bars else 0), len(y))
        if s1 <= s0 + 4:
            continue
        chunk = np.asarray(y[s0:s1], dtype=np.float32)

        t_start = int(round((tgt_db[b] - tgt_db[0]) * sr)) - (xf if b > 0 else 0)
        t_end = int(round((tgt_db[b + 1] - tgt_db[0]) * sr)) + (xf if b + 1 < n_bars else 0)
        t_start = max(t_start, 0)
        t_end = min(t_end, total_out)
        want_len = t_end - t_start
        if want_len <= 4:
            continue

        rate = len(chunk) / float(want_len)
        lo_r = global_rate * (1.0 - max_local_dev)
        hi_r = global_rate * (1.0 + max_local_dev)
        rate = float(np.clip(rate, max(lo_r, 0.5), min(hi_r, 2.0)))

        if abs(rate - 1.0) > 1e-3 and len(chunk) >= 512:
            stretched = librosa.effects.time_stretch(chunk, rate=rate).astype(np.float32)
        else:
            stretched = chunk.copy()

        # Trim or pad to exact target window so errors never accumulate across bars
        if len(stretched) >= want_len:
            piece = stretched[:want_len].copy()
        else:
            piece = np.zeros(want_len, dtype=np.float32)
            piece[:len(stretched)] = stretched

        if b > 0 and xf > 0 and len(piece) > xf:
            fade_in = 0.5 * (1.0 - np.cos(np.pi * np.arange(xf) / float(xf)))
            piece[:xf] *= fade_in.astype(np.float32)
        if b + 1 < n_bars and xf > 0 and len(piece) > xf:
            fade_out = 0.5 * (1.0 + np.cos(np.pi * np.arange(xf) / float(xf)))
            piece[-xf:] *= fade_out.astype(np.float32)

        out[t_start:t_end] += piece

    return out
