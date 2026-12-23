import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))
import bar_grid as bg
import camelot_mashup as cm
import config as cfgmod
import test_engine as te
import test_v2_modules as t2
import zero_export as ze

SR = 22050


class TestRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        cls._cfg_tmp = tempfile.TemporaryDirectory()
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(Path(cls._cfg_tmp.name) / "config.json")
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name) / "stems"
        te.make_song(root, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])   # C major 8B
        te.make_song(root, "Tester - Beta", 120, [(1.5, 3.5), (6.0, 8.0)],
                     [67, 71, 74, 79], [43, 38, 43, 38], [43, 47, 50])   # G major 9B
        cls.songs = {s["name"]: s for s in cm.find_songs(root)}
        cls.analysis = {n: cm.analyze_song(s, use_db=False) for n, s in cls.songs.items()}
        cls.plan = cm.pair_plan(
            cls.analysis["Tester - Alpha"]["bpm"], cls.analysis["Tester - Alpha"]["key"],
            cls.analysis["Tester - Beta"]["bpm"], cls.analysis["Tester - Beta"]["key"])
        cls.score = cm.score_pair(cls.songs["Tester - Alpha"], cls.songs["Tester - Beta"], cls.plan)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        cls._cfg_tmp.cleanup()
        if cls._old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = cls._old_env

    def setUp(self):
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        self.cfg_tmp = tempfile.TemporaryDirectory()
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(Path(self.cfg_tmp.name) / "config.json")

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.cfg_tmp.cleanup()

    def test_analysis_golden(self):
        a = self.analysis["Tester - Alpha"]
        b = self.analysis["Tester - Beta"]
        self.assertAlmostEqual(a["bpm"], 120.186, delta=2.0)
        self.assertAlmostEqual(b["bpm"], 119.767, delta=2.0)
        self.assertEqual(a["bpm_source"], "DRUM_STEM")
        self.assertEqual(a["key"], "8B")
        self.assertEqual(b["key"], "9B")
        self.assertEqual(a["key_source"], "SINE_TRIAD+HARMONIC")
        self.assertEqual(a["triad_key"], "8B")
        self.assertEqual(b["triad_key"], "9B")
        self.assertEqual(a["major_triads"][0]["root"], "C")
        self.assertEqual(b["major_triads"][0]["root"], "G")
        self.assertEqual(a["key_major"], "8B")
        self.assertEqual(a["key_minor"], "8A")
        self.assertTrue(a["grid_residual_median_ms"] < 20.0)
        self.assertIs(a["grid_drift_warning"], False)
        self.assertEqual(len(a["vocal_segments"]), 2)
        self.assertAlmostEqual(a["vocal_segments"][0]["start"], 1.0, delta=0.35)
        self.assertAlmostEqual(a["vocal_segments"][1]["start"], 5.0, delta=0.35)

    def test_score_and_plan_golden(self):
        self.assertEqual(self.plan["key_class"], "adjacent")
        self.assertEqual(self.plan["shift_semitones"], 0)
        self.assertAlmostEqual(self.plan["stretch"], 1.0, delta=0.02)
        sc = self.score
        self.assertAlmostEqual(sc["total"], 57.3, delta=8.0)
        self.assertAlmostEqual(sc["harmonic"], 25.36, delta=6.0)
        self.assertAlmostEqual(sc["stretch"], 1.0, delta=0.02)
        self.assertEqual(sc["shift_semitones"], 0)
        self.assertEqual(sc["key_class"], "adjacent")
        self.assertEqual(sc["backing_mode"], "vocal_on_inst")
        self.assertIn(sc["placement_mode"], ("downbeat_chord_locked", "fallback_slot", "slot_snap"))
        self.assertTrue(0.0 <= sc["total"] <= 100.0)
        self.assertTrue(len(sc["_mix"]) > 0)

    def test_triad_key_golden(self):
        c_major = t2.TestSineTriadKey._progression([(0, "major"), (5, "major"), (7, "major"), (0, "major")])
        r = cm.sine_triad_key(c_major, SR)
        self.assertEqual(r["camelot"], "8B")
        self.assertEqual(r["major_key"], "8B")
        self.assertEqual(r["minor_key"], "8A")
        self.assertEqual([t["root"] for t in r["major_triads"]][:2], ["C", "F"])
        a_minor = t2.TestSineTriadKey._progression([(9, "minor"), (2, "minor"), (4, "minor"), (9, "minor")])
        r2 = cm.sine_triad_key(a_minor, SR)
        self.assertEqual(r2["camelot"], "8A")
        self.assertEqual(r2["minor_key"], "8A")
        self.assertEqual(r2["major_key"], "8B")

    def test_relative_pair_resolution_golden(self):
        harm = {"10A": 0.95, "10B": 0.80, "8A": 0.30, "9B": 0.20}
        triad = {"camelot": "10B", "key_scores": {"10A": 0.52, "10B": 0.55, "8A": 0.20, "9B": 0.25}}
        self.assertEqual(cm.blend_key_scores(harm, triad, triad_weight=0.2), "10B")
        self.assertEqual(cm.blend_key_scores(harm, triad, triad_weight=0.2, resolve_relative=False), "10A")
        self.assertEqual(cm.blend_key_scores(harm, triad, triad_weight=0.0), "10A")

    def test_slow_tempo_grid_golden(self):
        y = te.make_drums(76, 12.0)
        self.assertAlmostEqual(cm.drum_tempo(y, SR), 76, delta=2)
        grid = bg.extract_beat_grid(y, SR, bpm_hint=76.0)
        dbs = np.asarray(grid["downbeats"])
        self.assertGreaterEqual(len(dbs), 3)
        self.assertAlmostEqual(240.0 / float(np.median(np.diff(dbs))), 76.0, delta=1.0)
        self.assertLess(float(dbs[0]), 0.6)
        y2, _ = t2.make_patterned_drums(bpm=76.0, n_beats=48, downbeat_phase=2)
        self.assertAlmostEqual(cm.drum_tempo(y2, SR), 76, delta=2)
        grid2 = bg.extract_beat_grid(y2, SR, bpm_hint=None)
        dbs2 = np.asarray(grid2["downbeats"])
        self.assertAlmostEqual(240.0 / float(np.median(np.diff(dbs2))), 76.0, delta=1.0)

    def test_halftime_config_and_drift_thresholds(self):
        y = np.zeros(SR, dtype=np.float32)
        with mock.patch.object(cm, "_acf_ratio_2beat", return_value=0.5):
            self.assertEqual(cm.apply_halftime_correction(y, SR, 152.0), 76.0)
            self.assertEqual(cm.apply_halftime_correction(y, SR, 120.0), 120.0)
        self.assertFalse(cm.grid_drift_warning(30.0, 250.0))
        self.assertTrue(cm.grid_drift_warning(30.1, 0.0))
        self.assertTrue(cm.grid_drift_warning(0.0, 250.1))

    def test_zero_grid_priority_and_drift_manifest(self):
        analysis = {"bpm": 120.0, "key": "8B", "downbeats": [0.0, 2.0, 4.0, 6.0, 8.0]}
        self.assertAlmostEqual(ze.compute_zero_grid(analysis)["bpm"], 120.0, places=2)
        self.assertEqual(ze.compute_zero_grid(analysis)["beat_grid_start_sample"], 0)
        self.assertAlmostEqual(ze.compute_zero_grid(analysis, bpm_override=128.0)["bpm"], 128.0, places=2)
        with_id3 = dict(analysis, id3_bpm=127.0)
        self.assertAlmostEqual(ze.compute_zero_grid(with_id3)["bpm"], 127.0, places=2)
        self.assertAlmostEqual(ze.compute_zero_grid(with_id3, bpm_override=128.0)["bpm"], 128.0, places=2)

        # Drifting downbeats: alternate +-50 ms around a 120 BPM grid.
        dbs = [0.0]
        for i in range(1, 40):
            dbs.append(2.0 * i + (0.05 if i % 2 else -0.05))
        drifting = {"bpm": 120.0, "key": "8B", "downbeats": dbs}
        t = np.arange(int(0.5 * 44100), dtype=np.float32) / 44100.0
        mix = (0.05 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
        with tempfile.TemporaryDirectory() as td:
            out1 = Path(td) / "a"
            entry = ze.export_for_zero(mix, 44100, drifting, out1,
                                       title="Drift Test", artist="Tester", filename="drift.wav")
            self.assertIs(entry["grid_drift_warning"], True)
            self.assertGreater(entry["grid_residual_median_ms"], 30.0)
            cfgmod.set_values({"grid_drift_warn_median_ms": "500",
                               "grid_drift_warn_max_ms": "5000"})
            out2 = Path(td) / "b"
            entry2 = ze.export_for_zero(mix, 44100, drifting, out2,
                                        title="Drift Test", artist="Tester", filename="drift.wav")
            self.assertIs(entry2["grid_drift_warning"], False)

    def test_pair_plan_matrix(self):
        same = cm.pair_plan(120, "8B", 120, "8B")
        self.assertEqual((same["key_class"], same["shift_semitones"]), ("same", 0))
        self.assertEqual(cm.pair_plan(120, "8B", 120, "9B")["key_class"], "adjacent")
        self.assertEqual(cm.pair_plan(120, "8A", 120, "8B")["key_class"], "relative")
        shifted = cm.pair_plan(120, "8B", 120, "10B")
        self.assertEqual((shifted["key_class"], shifted["shift_semitones"]), ("shifted", 2))
        self.assertIsNone(cm.pair_plan(120, "8B", 120, "2B"))
        self.assertIsNone(cm.pair_plan(120, "8B", 140, "8B"))


if __name__ == "__main__":
    unittest.main()
