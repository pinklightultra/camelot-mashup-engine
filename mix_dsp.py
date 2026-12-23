"""Presence-band dynamic spectral ducking, clean vocal high-pass filtering,
and optional 3-band reference spectral/loudness mastering.

Fixes two flaws observed in darinchau/AutoMasher:
  1. Uses a gentle 115 Hz zero-phase vocal high-pass instead of a hard 300 Hz cut.
  2. Ducks ONLY the melodic accompaniment ('other' stem) in 300-3500 Hz when the
     vocal is active, leaving drums and bass untouched and centered (no stereo
     low-end panning).
"""
from __future__ import annotations

import math
import numpy as np


def clean_vocal_hpf(y_voc: np.ndarray, sr: int, cutoff_hz: float = 115.0) -> np.ndarray:
    """Zero-phase 2nd-order Butterworth high-pass on vocal stem to strip sub/kick bleed."""
    from scipy.signal import butter, sosfiltfilt
    y = np.asarray(y_voc, dtype=np.float32)
    if len(y) < 32 or cutoff_hz <= 0:
        return y.copy()
    nyq = 0.5 * sr
    wn = min(max(cutoff_hz / nyq, 1e-4), 0.95)
    sos = butter(2, wn, btype="highpass", output="sos")
    return sosfiltfilt(sos, y).astype(np.float32)


def _vocal_envelope(
    y_voc: np.ndarray,
    sr: int,
    attack_ms: float = 15.0,
    release_ms: float = 120.0,
    block: int = 256,
) -> np.ndarray:
    """Smooth [0, 1] vocal activity envelope evaluated on blocks and interpolated to sample rate."""
    y = np.asarray(y_voc, dtype=np.float32)
    n = len(y)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    n_blk = max((n + block - 1) // block, 1)
    pad = n_blk * block - n
    yp = np.pad(y, (0, pad)) if pad > 0 else y
    blk_rms = np.sqrt(np.mean(yp.reshape(n_blk, block) ** 2, axis=1) + 1e-12)

    active = blk_rms[blk_rms > 1e-4]
    if len(active) == 0:
        return np.zeros(n, dtype=np.float32)
    ref = float(np.percentile(active, 85))
    if ref <= 1e-6:
        return np.zeros(n, dtype=np.float32)

    drive = np.clip((blk_rms - 0.12 * ref) / max(0.88 * ref, 1e-9), 0.0, 1.0)
    dt = block / float(sr)
    a_att = 1.0 - math.exp(-dt / max(attack_ms * 1e-3, 1e-4))
    a_rel = 1.0 - math.exp(-dt / max(release_ms * 1e-3, 1e-4))

    env = np.zeros(n_blk, dtype=np.float64)
    cur = 0.0
    for i, d in enumerate(drive):
        coeff = a_att if float(d) > cur else a_rel
        cur = cur + coeff * (float(d) - cur)
        env[i] = cur

    centers = np.minimum(np.arange(n_blk) * block + block // 2, max(n - 1, 0))
    return np.interp(np.arange(n), centers, env).astype(np.float32)


def presence_duck_accompaniment(
    y_voc: np.ndarray,
    y_other: np.ndarray,
    sr: int,
    band: tuple[float, float] = (300.0, 3500.0),
    max_duck_db: float = 2.8,
    attack_ms: float = 15.0,
    release_ms: float = 120.0,
) -> np.ndarray:
    """Attenuate ONLY the 300-3500 Hz presence band of y_other by up to max_duck_db
    when y_voc is active. Uses exact complementary decomposition (y_res = y_other - y_mid)
    so silent vocal sections leave y_other 100% unaltered."""
    from scipy.signal import butter, sosfiltfilt

    yo = np.asarray(y_other, dtype=np.float32)
    yv = np.asarray(y_voc, dtype=np.float32)
    n = min(len(yo), len(yv))
    if n < 64 or max_duck_db <= 0.0:
        return yo.copy()

    nyq = 0.5 * sr
    lo_n = max(band[0] / nyq, 1e-4)
    hi_n = min(band[1] / nyq, 0.95)
    if lo_n >= hi_n:
        return yo.copy()

    sos = butter(2, [lo_n, hi_n], btype="bandpass", output="sos")
    y_mid = sosfiltfilt(sos, yo[:n]).astype(np.float32)
    y_res = yo[:n] - y_mid  # exact complementary low + air residual

    env = _vocal_envelope(yv[:n], sr, attack_ms=attack_ms, release_ms=release_ms)
    min_gain = 10.0 ** (-abs(max_duck_db) / 20.0)
    gain = (1.0 - env * (1.0 - min_gain)).astype(np.float32)

    out = yo.copy()
    out[:n] = y_res + y_mid * gain
    return out


def reference_master(
    mix: np.ndarray,
    ref_audio: np.ndarray | None,
    sr: int,
    target_lufs: float = -14.0,
    max_tilt_db: float = 3.0,
) -> np.ndarray:
    """Lightweight 3-band spectral tilt match to ref_audio (clamped to +/- max_tilt_db)
    plus integrated loudness normalization and soft-knee peak ceiling (-0.5 dBFS)."""
    from scipy.signal import butter, sosfiltfilt

    y = np.asarray(mix, dtype=np.float32).copy()
    if len(y) < 64:
        return y

    nyq = 0.5 * sr
    if ref_audio is not None and len(ref_audio) >= 64 and max_tilt_db > 0:
        ref = np.asarray(ref_audio, dtype=np.float32)
        sos_lo = butter(2, min(200.0 / nyq, 0.9), btype="lowpass", output="sos")
        sos_hi = butter(2, min(4000.0 / nyq, 0.95), btype="highpass", output="sos")

        def split3(sig):
            lo = sosfiltfilt(sos_lo, sig).astype(np.float32)
            hi = sosfiltfilt(sos_hi, sig).astype(np.float32)
            mid = sig - lo - hi
            return lo, mid, hi

        m_lo, m_mid, m_hi = split3(y)
        r_lo, r_mid, r_hi = split3(ref)

        def rms_val(x):
            return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2) + 1e-12))

        m_tot = max(rms_val(y), 1e-9)
        r_tot = max(rms_val(ref), 1e-9)

        def band_gain(mb, rb):
            mr = rms_val(mb) / m_tot
            rr = rms_val(rb) / r_tot
            if mr <= 1e-6 or rr <= 1e-6:
                return 1.0
            db = float(np.clip(20.0 * math.log10(rr / mr), -max_tilt_db, max_tilt_db))
            return 10.0 ** (db / 20.0)

        y = (m_lo * band_gain(m_lo, r_lo)
             + m_mid * band_gain(m_mid, r_mid)
             + m_hi * band_gain(m_hi, r_hi)).astype(np.float32)

    # Approximate K-weighted LUFS normalization (high-pass 80 Hz + high-shelf boost proxy)
    sos_k = butter(2, min(80.0 / nyq, 0.9), btype="highpass", output="sos")
    yk = sosfiltfilt(sos_k, y)
    ms = float(np.mean(np.asarray(yk, dtype=np.float64) ** 2))
    if ms > 1e-12:
        cur_lufs = -0.691 + 10.0 * math.log10(ms)
        gain_db = float(np.clip(target_lufs - cur_lufs, -18.0, 18.0))
        y = (y * (10.0 ** (gain_db / 20.0))).astype(np.float32)

    # Soft-knee limiter ceiling at ~0.944 (-0.5 dBFS)
    ceiling = 0.944
    peak = float(np.max(np.abs(y)))
    if peak > ceiling:
        knee = 0.80 * ceiling
        abs_y = np.abs(y)
        over = abs_y > knee
        if np.any(over):
            span = ceiling - knee
            compressed = knee + span * np.tanh((abs_y[over] - knee) / max(span, 1e-6))
            y[over] = np.sign(y[over]) * compressed.astype(np.float32)
    return np.clip(y, -0.98, 0.98).astype(np.float32)
