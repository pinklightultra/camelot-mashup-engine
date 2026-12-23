import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bar_grid as bg
import mix_dsp as md
import arrangement as arr
import camelot_mashup as cm

SR = 22050


def midi_hz(m: int) -> float:
    return 440.0 * (2.0 ** ((m - 69) / 12.0))


def chord_tone(midis: list[int], dur_s: float, amp: float = 0.15) -> np.ndarray:
    n = int(round(dur_s * SR))
    t = np.arange(n) / float(SR)
    y = np.zeros(n, dtype=np.float32)
    for m in midis:
        f = midi_hz(m)
        # Fundamental + 2nd harmonic for realistic CQT chroma
        y += (amp * np.sin(2 * np.pi * f * t) + 0.35 * amp * np.sin(2 * np.pi * 2 * f * t)).astype(np.float32)
    return y


def make_patterned_drums(bpm: float = 120.0, n_beats: int = 24, downbeat_phase: int = 2) -> tuple[np.ndarray, list[float]]:
    beat_dt = 60.0 / bpm
    dur_s = n_beats * beat_dt + 0.5
    y = np.zeros(int(dur_s * SR), dtype=np.float32)
    rng = np.random.default_rng(42)

    kick_n = int(0.11 * SR)
    tk = np.arange(kick_n) / float(SR)
    kick = (0.95 * np.sin(2 * np.pi * 75.0 * tk) * np.exp(-tk * 28.0)).astype(np.float32)

    snare_n = int(0.09 * SR)
    ts = np.arange(snare_n) / float(SR)
    noise = rng.normal(0, 1, snare_n).astype(np.float32)
    snare = (0.55 * (noise * 0.4 + np.sin(2 * np.pi * 950.0 * ts) * 0.6) * np.exp(-ts * 35.0)).astype(np.float32)

    hat_n = int(0.03 * SR)
    th = np.arange(hat_n) / float(SR)
    hat = (0.12 * np.sin(2 * np.pi * 4200.0 * th) * np.exp(-th * 80.0)).astype(np.float32)

    beat_times = []
    for i in range(n_beats):
        bt = 0.25 + i * beat_dt
        beat_times.append(bt)
        s = int(round(bt * SR))
        bar_pos = (i - downbeat_phase) % 4
        if bar_pos == 0:
            y[s:s + kick_n] += kick
        elif bar_pos in (1, 3):
            y[s:s + snare_n] += snare
        else:
            # lighter kick on beat 3
            y[s:s + kick_n] += 0.35 * kick
        y[s:s + hat_n] += hat
    return y, beat_times


class TestV2Modules(unittest.TestCase):
    def test_downbeat_phase_and_beat_grid(self):
        y_drums, true_beats = make_patterned_drums(bpm=120.0, n_beats=28, downbeat_phase=2)
        grid = bg.extract_beat_grid(y_drums, SR, bpm_hint=120.0)
        self.assertGreaterEqual(len(grid["beats"]), 24)
        self.assertGreaterEqual(len(grid["downbeats"]), 5)
        true_downbeats = np.array(true_beats[2::4])
        det_downbeats = np.array(grid["downbeats"])
        # Every true downbeat should sit within 45 ms of a detected downbeat
        min_dists = [float(np.min(np.abs(det_downbeats - td))) for td in true_downbeats[:-1]]
        self.assertLess(float(np.median(min_dists)), 0.045, (min_dists, det_downbeats, true_downbeats))

    def test_auto_bpm_hint_and_trimmed_downbeat_anchor(self):
        # No bpm_hint must not fall back to librosa's 120 BPM default.
        y_drums, true_beats = make_patterned_drums(bpm=100.0, n_beats=48, downbeat_phase=2)
        grid_none = bg.extract_beat_grid(y_drums, SR, bpm_hint=None)
        db_none = np.array(grid_none["downbeats"])
        bpm_none = 240.0 / float(np.median(np.diff(db_none)))
        self.assertAlmostEqual(bpm_none, 100.0, delta=1.5)

        # A clip trimmed on a downbeat keeps its phase and anchors near t=0.
        s0 = int(round(true_beats[2] * SR))
        trimmed = bg.extract_beat_grid(y_drums[s0:], SR, bpm_hint=None)
        db_trim = np.array(trimmed["downbeats"])
        self.assertLess(float(db_trim[0]), 0.08, trimmed["downbeats"][:3])
        self.assertEqual(trimmed["bar_phase"], 0)
        self.assertAlmostEqual(240.0 / float(np.median(np.diff(db_trim))), 100.0, delta=1.5)

    def test_grid_bpm_stats(self):
        bpm, med, mx = cm.grid_bpm_stats([0.0, 2.0, 4.0, 6.0, 8.0])
        self.assertAlmostEqual(bpm, 120.0, places=3)
        self.assertLess(med, 1e-6)
        self.assertLess(mx, 1e-6)
        bpm2, med2, mx2 = cm.grid_bpm_stats([0.0, 2.02, 4.0, 6.0, 8.0])
        self.assertAlmostEqual(bpm2, 120.0, delta=1.0)
        self.assertGreater(med2, 0.0)
        self.assertGreaterEqual(mx2, med2)
        self.assertEqual(cm.grid_bpm_stats([]), (None, 0.0, 0.0))

    def test_halftime_rule_and_drift_flag(self):
        from unittest import mock
        y_drums, _ = make_patterned_drums(bpm=140.0, n_beats=48, downbeat_phase=2)
        with mock.patch.object(cm, "_acf_ratio_2beat", return_value=0.9):
            self.assertAlmostEqual(cm.apply_halftime_correction(y_drums, SR, 152.0), 152.0)
        with mock.patch.object(cm, "_acf_ratio_2beat", return_value=0.5):
            self.assertAlmostEqual(cm.apply_halftime_correction(y_drums, SR, 152.0), 76.0)
        with mock.patch.object(cm, "_acf_ratio_2beat", return_value=0.5):
            self.assertAlmostEqual(cm.apply_halftime_correction(y_drums, SR, 120.0), 120.0)
        ratio = cm._acf_ratio_2beat(y_drums, SR, 152.0)
        self.assertTrue(ratio is None or isinstance(float(ratio), float))
        self.assertFalse(cm.grid_drift_warning(10.0, 100.0))
        self.assertTrue(cm.grid_drift_warning(45.0, 100.0))
        self.assertTrue(cm.grid_drift_warning(5.0, 400.0))
        self.assertFalse(cm.grid_drift_warning(None, None))

    def test_bar_chord_matrix_and_transposed_similarity(self):
        # 4 bars @ 120 BPM (2.0 s per bar): C -> Am -> F -> G
        prog_c = [
            [48, 52, 55, 60],  # C
            [45, 48, 52, 57],  # Am
            [41, 45, 48, 53],  # F
            [43, 47, 50, 55],  # G
        ]
        # +2 semitones: D -> Bm -> G -> A
        prog_d = [[m + 2 for m in ch] for ch in prog_c]
        y_c = np.concatenate([chord_tone(ch, 2.0) for ch in prog_c])
        y_d = np.concatenate([chord_tone(ch, 2.0) for ch in prog_d])
        dbs = [0.0, 2.0, 4.0, 6.0, 8.0]

        res_c = bg.compute_bar_chord_matrix(y_c, SR, dbs)
        res_d = bg.compute_bar_chord_matrix(y_d, SR, dbs)
        self.assertEqual(res_c["bar_chords"], ["C", "Am", "F", "G"])
        self.assertEqual(res_d["bar_chords"], ["D", "Bm", "G", "A"])

        sim_aligned = bg.chord_progression_similarity(res_c["bar_chroma"], res_d["bar_chroma"], shift_semitones=2)
        sim_wrong_shift = bg.chord_progression_similarity(res_c["bar_chroma"], res_d["bar_chroma"], shift_semitones=0)
        sim_misaligned_bar = bg.chord_progression_similarity(res_c["bar_chroma"][:3], res_d["bar_chroma"][1:4], shift_semitones=2)
        self.assertGreater(sim_aligned, 0.90)
        self.assertGreater(sim_aligned, sim_wrong_shift + 0.20)
        self.assertGreater(sim_aligned, sim_misaligned_bar + 0.20)

    def test_warp_bar_by_bar_drifting_tempo(self):
        src_db = [0.0, 1.88, 3.98, 6.05]
        tgt_db = [0.0, 2.00, 4.00, 6.00]
        t = np.arange(int(6.2 * SR)) / float(SR)
        y = (0.4 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
        warped = bg.warp_bar_by_bar(y, SR, src_db, tgt_db)
        self.assertEqual(len(warped), int(round(6.0 * SR)))
        self.assertTrue(np.all(np.isfinite(warped)))
        # No large step jump at bar boundaries (2.0s and 4.0s)
        for seam_s in (2.0, 4.0):
            idx = int(round(seam_s * SR))
            local_diff = float(np.max(np.abs(np.diff(warped[idx - 32:idx + 32]))))
            self.assertLess(local_diff, 0.15)

    def test_chord_locked_pickup_preserving_vocal_placement(self):
        # 4 bars @ 120 BPM (2.0s/bar, 0.5s/beat); dbs = [0, 2, 4, 6, 8]
        dbs = [0.0, 2.0, 4.0, 6.0, 8.0]
        # Source song bar 1 (t=2.0..4.0) has chord F; vocal phrase has a 0.5-beat (0.25s) pickup -> starts at 1.75s!
        src_prog = [[48, 52, 55], [41, 45, 48], [43, 47, 50], [48, 52, 55]]  # C, F, G, C
        # Target song has F at bar 2 (t=4.0..6.0), even though its rough vocal slot starts near bar 1 (t=2.0s)
        tgt_prog = [[48, 52, 55], [45, 48, 52], [41, 45, 48], [43, 47, 50]]  # C, Am, F, G
        src_cm = bg.compute_bar_chord_matrix(np.concatenate([chord_tone(c, 2.0) for c in src_prog]), SR, dbs)["bar_chroma"]
        tgt_cm = bg.compute_bar_chord_matrix(np.concatenate([chord_tone(c, 2.0) for c in tgt_prog]), SR, dbs)["bar_chroma"]

        y_voc = np.zeros(int(8.0 * SR), dtype=np.float32)
        t_p = np.arange(int(1.5 * SR)) / float(SR)
        y_voc[int(1.75 * SR):int(3.25 * SR)] = (0.5 * np.sin(2 * np.pi * 349.23 * t_p)).astype(np.float32)

        va = {"bpm": 120, "downbeats": dbs, "beats_per_bar": 4, "vocal_segments": [{"start": 1.75, "end": 3.25}]}
        ia = {"bpm": 120, "downbeats": dbs, "beats_per_bar": 4, "vocal_segments": [{"start": 1.75, "end": 5.50}]}
        plan = {"stretch": 1.0, "duration_scale": 1.0, "shift_semitones": 0}

        placed, rep = arr.align_vocal_phrases_chord_locked(
            y_voc, SR, va, ia, plan, n_out=int(8.0 * SR),
            src_bar_chroma=src_cm, tgt_bar_chroma=tgt_cm, search_bars=2,
        )
        self.assertEqual(rep["mode"], "downbeat_chord_locked")
        self.assertEqual(len(rep["phrases"]), 1)
        ph = rep["phrases"][0]
        # Snapped from bar 1 (Am) to bar 2 (F) where chords match, preserving -0.5 beat pickup -> starts at 3.75s!
        self.assertEqual(ph["tgt_bar"], 2, ph)
        self.assertAlmostEqual(ph["pickup_beats"], -0.5, delta=0.05)
        # Energy should sit at 3.75..5.25s, silent before 3.65s
        self.assertLess(float(np.max(np.abs(placed[:int(3.65 * SR)]))), 1e-4)
        self.assertGreater(float(np.sqrt(np.mean(placed[int(3.85 * SR):int(5.10 * SR)] ** 2))), 0.15)

    def test_presence_duck_hpf_and_reference_master(self):
        t = np.arange(int(4.0 * SR)) / float(SR)
        # Accompaniment = 80 Hz bass tone + 1200 Hz guitar tone
        y_low = (0.30 * np.sin(2 * np.pi * 80.0 * t)).astype(np.float32)
        y_mid = (0.30 * np.sin(2 * np.pi * 1200.0 * t)).astype(np.float32)
        y_other = y_low + y_mid

        # Vocal silent 0..2s, active 2..3.5s
        y_voc = np.zeros_like(y_other)
        y_voc[int(2.0 * SR):int(3.5 * SR)] = (0.45 * np.sin(2 * np.pi * 440.0 * t[:int(1.5 * SR)])).astype(np.float32)

        ducked = md.presence_duck_accompaniment(y_voc, y_other, SR, max_duck_db=3.0)
        # Silent vocal region (0.2..1.5s) is untouched
        self.assertLess(float(np.max(np.abs(ducked[int(0.2 * SR):int(1.5 * SR)] - y_other[int(0.2 * SR):int(1.5 * SR)]))), 1e-4)
        # Active vocal region (2.3..3.3s) attenuates total RMS of y_other while preserving sub-bass
        sl = slice(int(2.3 * SR), int(3.3 * SR))
        rms_before = float(np.sqrt(np.mean(y_other[sl] ** 2)))
        rms_after = float(np.sqrt(np.mean(ducked[sl] ** 2)))
        self.assertLess(rms_after, rms_before * 0.90)

        # Clean vocal HPF strips 45 Hz rumble without hurting 440 Hz vocal
        rumble = (0.4 * np.sin(2 * np.pi * 45.0 * t)).astype(np.float32)
        voice = (0.4 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
        hpf_r = md.clean_vocal_hpf(rumble, SR, 115.0)
        hpf_v = md.clean_vocal_hpf(voice, SR, 115.0)
        self.assertLess(float(np.sqrt(np.mean(hpf_r ** 2))), 0.28 * 0.35)
        self.assertGreater(float(np.sqrt(np.mean(hpf_v ** 2))), 0.25)

        # Reference master respects ceiling
        hot_mix = (1.6 * (y_other + y_voc)).astype(np.float32)
        mastered = md.reference_master(hot_mix, y_other, SR, target_lufs=-14.0)
        self.assertTrue(np.all(np.isfinite(mastered)))
        self.assertLessEqual(float(np.max(np.abs(mastered))), 0.98)

    # ---------------------------------------------------------------- genre tests
    def _song_analysis(self, bpm: float, n_bars: int, segments: list) -> dict:
        beat_dur = 60.0 / bpm
        bar_dur = 4 * beat_dur
        dbs = [i * bar_dur for i in range(n_bars + 1)]
        return {"bpm": bpm, "downbeats": dbs, "beats_per_bar": 4, "vocal_segments": segments}

    def test_vocal_segments_pop_rock(self):
        # Sustained loud vocal 0..8s with brief breath gap at 4s
        t = np.arange(int(8.0 * SR)) / float(SR)
        y = np.zeros(int(8.0 * SR), dtype=np.float32)
        y[int(0.5 * SR):int(4.0 * SR)] = 0.5 * np.sin(2 * np.pi * 220.0 * t[:int(3.5 * SR)])
        y[int(4.5 * SR):int(8.0 * SR)] = 0.5 * np.sin(2 * np.pi * 246.94 * t[:int(3.5 * SR)])
        segs = cm.vocal_segments(y, SR)
        self.assertGreaterEqual(len(segs), 1, segs)
        # At least one segment should start near 0.5s and cover the loud part
        covered = any(s["start"] < 1.0 and s["end"] > 3.0 for s in segs)
        self.assertTrue(covered, segs)

    def test_vocal_segments_ballad(self):
        # Breathy quiet vocal: sparse phrases with long silences
        t = np.arange(int(12.0 * SR)) / float(SR)
        y = np.zeros(int(12.0 * SR), dtype=np.float32)
        # Quiet phrases at 0-2s and 10-12s, silence in between
        y[int(0.5 * SR):int(2.0 * SR)] = 0.12 * np.sin(2 * np.pi * 196.0 * t[:int(1.5 * SR)])
        y[int(10.5 * SR):int(12.0 * SR)] = 0.12 * np.sin(2 * np.pi * 220.0 * t[:int(1.5 * SR)])
        segs = cm.vocal_segments(y, SR, min_dur=0.25)
        self.assertGreaterEqual(len(segs), 2, segs)
        # Both quiet phrases should be detected
        early = any(s["start"] < 1.0 and s["end"] > 1.0 for s in segs)
        late = any(s["start"] > 9.0 for s in segs)
        self.assertTrue(early and late, segs)

    def test_vocal_segments_metal_scream(self):
        # High-energy distorted vocal with formants + noise (realistic metal scream)
        t = np.arange(int(6.0 * SR)) / float(SR)
        rng = np.random.default_rng(7)
        y = np.zeros(int(6.0 * SR), dtype=np.float32)
        # Distorted tonal core (formants around 300-800 Hz) + noise
        f0 = 220.0 * (1 + 0.3 * np.sin(2 * np.pi * 4.0 * t))  # vibrato
        tonal = 0.4 * np.sin(2 * np.pi * f0 * t) + 0.2 * np.sin(2 * np.pi * 2 * f0 * t)
        noise = 0.3 * rng.standard_normal(int(6.0 * SR))
        y[int(1.0 * SR):int(5.0 * SR)] = (tonal[int(1.0 * SR):int(5.0 * SR)] +
                                           noise[int(1.0 * SR):int(5.0 * SR)]).astype(np.float32)
        segs = cm.vocal_segments(y, SR)
        self.assertGreaterEqual(len(segs), 1, segs)
        covered = any(s["start"] < 2.0 and s["end"] > 4.0 for s in segs)
        self.assertTrue(covered, segs)

    def test_vocal_segments_rap_spoken(self):
        # Low pitch variation, rhythmic spoken vocal with rapid onsets
        t = np.arange(int(8.0 * SR)) / float(SR)
        y = np.zeros(int(8.0 * SR), dtype=np.float32)
        # Rapid staccato bursts
        for start in [0.5, 1.2, 2.0, 2.8, 3.5, 4.3, 5.1, 5.9]:
            s = int(start * SR)
            n = int(0.25 * SR)
            y[s:s + n] = 0.4 * np.sin(2 * np.pi * 110.0 * t[:n]).astype(np.float32)
        segs = cm.vocal_segments(y, SR, min_dur=0.15, close_gap=0.15)
        self.assertGreaterEqual(len(segs), 3, segs)

    def test_vocal_segments_piano_ballad(self):
        # Very quiet vocal over piano accompaniment (vocal RMS < piano RMS)
        t = np.arange(int(10.0 * SR)) / float(SR)
        y = np.zeros(int(10.0 * SR), dtype=np.float32)
        # Piano is louder than vocal throughout
        piano = 0.35 * np.sin(2 * np.pi * 261.63 * t) + 0.2 * np.sin(2 * np.pi * 329.63 * t)
        # Quiet vocal phrases at 1-3s and 7-9s
        y[:] = piano
        y[int(1.0 * SR):int(3.0 * SR)] += 0.15 * np.sin(2 * np.pi * 392.0 * t[:int(2.0 * SR)])
        y[int(7.0 * SR):int(9.0 * SR)] += 0.15 * np.sin(2 * np.pi * 440.0 * t[:int(2.0 * SR)])
        segs = cm.vocal_segments(y, SR, min_dur=0.5)
        self.assertGreaterEqual(len(segs), 1, segs)
        # Should detect at least one of the two quiet vocal phrases
        detected_early = any(0.5 < s["start"] < 3.5 for s in segs)
        detected_late = any(6.5 < s["start"] < 9.5 for s in segs)
        self.assertTrue(detected_early or detected_late, segs)

    def test_synthetic_segments_when_no_real_segments(self):
        # When vocal_segments returns empty, _synth_segments_from_grid should
        # produce 4-bar phrase slots from the downbeat grid.
        dbs = np.arange(0, 16.01, 2.0)  # 8 bars @ 120 BPM
        segs = arr._synth_segments_from_grid(dbs, beats_per_bar=4, phrase_bars=4)
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0], {"start": 0.0, "end": 8.0})
        self.assertEqual(segs[1], {"start": 8.0, "end": 16.0})


class TestSineTriadKey(unittest.TestCase):
    @staticmethod
    def _progression(chords, dur=1.6):
        import librosa
        t = np.arange(int(dur * SR), dtype=np.float64) / float(SR)
        parts = []
        for root_pc, mode in chords:
            iv = (0, 4, 7) if mode == "major" else (0, 3, 7)
            y = np.zeros_like(t)
            for k in iv:
                y += np.sin(2 * np.pi * float(librosa.midi_to_hz(60 + root_pc + k)) * t)
            parts.append(0.15 * y)
        return np.concatenate(parts).astype(np.float32)

    def test_sine_templates_are_pure_triads(self):
        T = cm.sine_triad_templates(SR)
        self.assertEqual(len(T), 24)
        for key, members in (((0, "major"), {0, 4, 7}), ((9, "minor"), {9, 0, 4})):
            v = T[key]
            top = {int(i) for i in np.argsort(-v)[:3]}
            self.assertEqual(top, members)
            self.assertGreater(float((v[list(members)] ** 2).sum() / (v ** 2).sum()), 0.95)

    def test_major_progression_c_major(self):
        y = self._progression([(0, "major"), (5, "major"), (7, "major"), (0, "major")])
        r = cm.sine_triad_key(y, SR)
        self.assertEqual(r["camelot"], "8B", r)
        self.assertEqual(r["major_key"], "8B", r)
        self.assertEqual(r["minor_key"], "8A", r)
        self.assertEqual(r["major_triads"][0]["root"], "C", r)
        self.assertIn("F", [t["root"] for t in r["major_triads"][:2]], r)
        self.assertIn("G", [t["root"] for t in r["major_triads"][:3]], r)

    def test_minor_progression_a_minor(self):
        y = self._progression([(9, "minor"), (2, "minor"), (4, "minor"), (9, "minor")])
        r = cm.sine_triad_key(y, SR)
        self.assertEqual(r["camelot"], "8A", r)
        self.assertEqual(r["minor_key"], "8A", r)
        self.assertEqual(r["minor_triads"][0]["root"], "A", r)
        self.assertEqual(r["major_key"], "8B", r)

    def test_blend_relative_pair_resolves_with_triad_key(self):
        harm = {"10A": 0.95, "10B": 0.80, "8A": 0.30, "9B": 0.20}
        triad = {"camelot": "10B", "key_scores": {"10A": 0.52, "10B": 0.55, "8A": 0.20, "9B": 0.25}}
        self.assertEqual(cm.blend_key_scores(harm, triad), "10B")
        triad_other = {"camelot": "9B", "key_scores": {"10A": 0.50, "10B": 0.40, "8A": 0.10, "9B": 0.90}}
        self.assertEqual(cm.blend_key_scores(harm, triad_other), "10A")
        self.assertEqual(cm.blend_key_scores(harm, triad, triad_weight=0.0), "10A")
        self.assertEqual(cm.blend_key_scores(harm, triad, triad_weight=0.2), "10B")
        self.assertEqual(cm.blend_key_scores(harm, triad, triad_weight=0.2, resolve_relative=False), "10A")


if __name__ == "__main__":
    unittest.main()
