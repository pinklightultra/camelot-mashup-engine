import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camelot_mashup as cm

SR = 22050


def midi_hz(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def tone(freq, dur_s, sr=SR, amp=0.4, vibrato_cents=0.0):
    n = int(dur_s * sr)
    t = np.arange(n) / sr
    if vibrato_cents:
        cents = vibrato_cents * np.sin(2 * np.pi * 5.0 * t)
        inst = freq * 2.0 ** (cents / 1200.0)
        phase = np.cumsum(2 * np.pi * inst / sr)
    else:
        phase = 2 * np.pi * freq * t
    y = amp * np.sin(phase)
    edge = max(int(0.03 * sr), 1)
    env = np.ones(n)
    env[:edge] = np.linspace(0, 1, edge)
    env[-edge:] = np.linspace(1, 0, edge)
    return (y * env).astype(np.float32)


def make_drums(bpm, dur_s=10.0):
    y = np.zeros(int(dur_s * SR), dtype=np.float32)
    beat = 60.0 / bpm
    click_n = int(0.12 * SR)
    t = np.arange(click_n) / SR
    click = (0.9 * np.sin(2 * np.pi * 120 * t) * np.exp(-t * 35)).astype(np.float32)
    at = 0.25
    while at + 0.12 < dur_s:
        s = int(at * SR)
        y[s:s + click_n] += click
        at += beat
    return y


def make_vocal(segments, note_midis, dur_s=10.0):
    y = np.zeros(int(dur_s * SR), dtype=np.float32)
    for (start, end) in segments:
        seg_len = end - start
        per = seg_len / len(note_midis)
        for i, m in enumerate(note_midis):
            s = int((start + i * per) * SR)
            n = int(per * SR)
            y[s:s + n] += tone(midi_hz(m), per, amp=0.5, vibrato_cents=20.0)
    return y


def make_pad(midis, dur_s=10.0, amp=0.06):
    y = np.zeros(int(dur_s * SR), dtype=np.float32)
    for m in midis:
        y += tone(midi_hz(m), dur_s, amp=amp)
    return y


def make_song(root, folder_name, bpm, vocal_segments, vocal_notes, bass_midis, pad_midis):
    folder = Path(root) / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    drums = make_drums(bpm)
    vocals = make_vocal(vocal_segments, vocal_notes)
    bass = np.zeros(10 * SR, dtype=np.float32)
    for i, m in enumerate(bass_midis):
        s = int(i * 2.5 * SR)
        bass[s:s + int(2.5 * SR)] += tone(midi_hz(m), 2.5, amp=0.35)
    pad = make_pad(pad_midis)
    no_vocals = np.clip(drums + bass + pad, -1, 1).astype(np.float32)
    for name, data in [("vocals.wav", vocals), ("drums.wav", drums),
                       ("bass.wav", bass), ("other.wav", pad), ("no_vocals.wav", no_vocals)]:
        sf.write(str(folder / name), data, SR)
    return folder


class TestEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        make_song(root, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                  [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])   # C major 8B
        make_song(root, "Tester - Beta", 120, [(1.5, 3.5), (6.0, 8.0)],
                  [67, 71, 74, 79], [43, 38, 43, 38], [43, 47, 50])   # G major 9B
        cls.songs = {s["name"]: s for s in cm.find_songs(root)}
        cls.analysis = {name: cm.analyze_song(s, use_db=False) for name, s in cls.songs.items()}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_drum_tempo_and_vocal_key_and_markers(self):
        a = self.analysis["Tester - Alpha"]
        self.assertEqual(a["bpm_source"], "DRUM_STEM")
        self.assertTrue(117 <= a["bpm"] <= 123, a["bpm"])
        self.assertEqual(a["key"], "8B", a)          # C major
        self.assertIn(a["key_source"], ("SINE_TRIAD+HARMONIC", "HARMONIC_CHROMA",
                                        "VOCAL_HISTOGRAM+CROSS_VOTE", "VOCAL_HISTOGRAM",
                                        "CROSS_CHROMA_FALLBACK"))
        self.assertIsNotNone(a.get("triad_key"))
        self.assertTrue(a.get("major_triads"))
        self.assertTrue(a.get("minor_triads"))
        self.assertIn(a.get("key_major"), ("8B", "8A"))
        self.assertIn(a.get("key_minor"), ("8B", "8A"))
        self.assertIs(a.get("grid_drift_warning"), False)
        self.assertIsNotNone(a.get("grid_bpm"))
        self.assertAlmostEqual(float(a["bpm"]), float(a["grid_bpm"]), delta=0.5)
        segs = a["vocal_segments"]
        self.assertEqual(len(segs), 2, segs)
        self.assertAlmostEqual(segs[0]["start"], 1.0, delta=0.35)
        self.assertAlmostEqual(segs[1]["start"], 5.0, delta=0.35)
        b = self.analysis["Tester - Beta"]
        self.assertEqual(b["key"], "9B", b)          # G major

    def test_pairing_rules(self):
        self.assertEqual(cm.pair_plan(120, "8B", 120, "8B")["key_class"], "same")
        self.assertEqual(cm.pair_plan(120, "8B", 120, "9B")["key_class"], "adjacent")
        self.assertEqual(cm.pair_plan(120, "8A", 120, "8B")["key_class"], "relative")
        shifted = cm.pair_plan(120, "8B", 120, "10B")  # C -> D, +2 st
        self.assertEqual(shifted["key_class"], "shifted")
        self.assertEqual(shifted["shift_semitones"], 2)
        self.assertIsNone(cm.pair_plan(120, "8B", 140, "8B"))       # stretch 16.7%
        self.assertIsNone(cm.pair_plan(120, "8B", 120, "2B"))       # incompatible

    def test_score_pair_fields_and_alignment(self):
        vocal = self.songs["Tester - Alpha"]
        inst = self.songs["Tester - Beta"]
        plan = cm.pair_plan(vocal["analysis"]["bpm"], vocal["analysis"]["key"],
                            inst["analysis"]["bpm"], inst["analysis"]["key"])
        self.assertIsNotNone(plan)
        sc = cm.score_pair(vocal, inst, plan)
        self.assertGreaterEqual(sc["total"], 0)
        self.assertLessEqual(sc["total"], 100)
        for f in ["chroma_corr", "key_clarity", "diss_rise", "phase_consistency",
                  "stretch", "mask_overlap", "voc_minus_inst_dB", "mix_DR_dB"]:
            self.assertIn(f, sc)
        self.assertAlmostEqual(sc["stretch"], 1.0, delta=0.01)
        self.assertEqual(len(sc["_placed"]), len(sc["_inst"]))

    def test_tape_variants(self):
        mix = tone(220.0, 1.0, amp=0.5)
        for var in cm.TAPE_VARIANTS:
            out = cm.render_tape(mix, SR, var)
            self.assertTrue(np.all(np.isfinite(out)), var)
            self.assertLessEqual(float(np.max(np.abs(out))), 0.99 + 1e-6, var)
            if var == "vaporwave_slowdown":
                self.assertGreater(len(out), len(mix) * 1.15)


if __name__ == "__main__":
    unittest.main()
