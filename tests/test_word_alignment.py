import json
import os
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import word_alignment as wa
import arrangement as arr


class TestWordAlignmentUnit(unittest.TestCase):
    def test_build_sixteenth_grid(self):
        beats = np.array([0.0, 2.0, 4.0])  # 120 BPM, 4 beats/bar => 2 s/bar
        grid = wa.build_sixteenth_grid(beats, 120.0, pb=4)
        self.assertEqual(len(grid), 33)
        self.assertAlmostEqual(float(grid[0]), 0.0, places=6)
        self.assertAlmostEqual(float(grid[1]), 0.125, places=6)
        self.assertAlmostEqual(float(grid[-1]), 4.0, places=6)
        self.assertTrue(np.all(np.diff(grid) > 0))

    def test_build_sixteenth_grid_empty(self):
        grid = wa.build_sixteenth_grid(np.array([]), 120.0)
        self.assertEqual(len(grid), 0)

    def test_snap_to_16th(self):
        grid = wa.build_sixteenth_grid(np.array([0.0, 2.0, 4.0]), 120.0)
        self.assertAlmostEqual(wa.snap_to_16th(0.06, grid), 0.0, places=6)
        self.assertAlmostEqual(wa.snap_to_16th(0.30, grid), 0.25, places=6)
        self.assertEqual(wa.snap_to_16th(1.23, np.array([])), 1.23)

    def test_align_words_to_grid_basic(self):
        beats = np.array([0.0, 2.0, 4.0])
        words = [
            {"word": "a", "start": 0.03, "end": 0.23},
            {"word": "b", "start": 0.26, "end": 0.46},
            {"word": "c", "start": 0.99, "end": 1.19},
        ]
        out = wa.align_words_to_grid(words, beats, 120.0, min_gap_beats=0.18)
        self.assertEqual(len(out), 3)
        for w in out:
            self.assertIn("grid_onset", w)
            self.assertIn("grid_offset", w)
            self.assertGreater(w["grid_offset"], w["grid_onset"])
        self.assertAlmostEqual(out[0]["grid_onset"], 0.0, places=6)
        self.assertAlmostEqual(out[2]["grid_onset"], 1.0, places=6)
        # monotonic non-overlap; consecutive gap preserved unless clamped
        for prev, nxt in zip(out, out[1:]):
            self.assertLessEqual(prev["grid_offset"], nxt["grid_onset"] + 1e-9)
            self.assertGreaterEqual(
                nxt["grid_onset"] - prev["grid_offset"], 0.18 * 0.5 - 1e-6
            )

    def test_align_words_enforces_min_gap(self):
        beats = np.array([0.0, 2.0])
        words = [
            {"word": "x", "start": 0.01, "end": 0.20},
            {"word": "y", "start": 0.02, "end": 0.22},
        ]
        out = wa.align_words_to_grid(words, beats, 120.0, min_gap_beats=0.18)
        spb = 0.5
        self.assertGreaterEqual(
            out[1]["grid_onset"], out[0]["grid_offset"] + 0.18 * spb - 1e-6
        )
        self.assertLess(out[0]["grid_onset"], out[1]["grid_onset"])

    def test_align_words_empty(self):
        out = wa.align_words_to_grid([], np.array([0.0, 2.0]), 120.0)
        self.assertEqual(out, [])

    def test_compute_word_grid_metrics(self):
        beats = np.array([0.0, 2.0, 4.0])
        on_grid = [
            {"word": "a", "start": 0.0, "end": 0.1},
            {"word": "b", "start": 0.25, "end": 0.35},
        ]
        m = wa.compute_word_grid_metrics(on_grid, beats, 120.0)
        self.assertEqual(m["median_offset_ms"], 0.0)
        self.assertEqual(m["pct_within_tolerance_percent"], 100.0)
        self.assertEqual(m["max_offset_ms"], 0.0)
        self.assertEqual(m["word_count"], 2)
        json.dumps(m)  # must be JSON serializable (plain floats)

        off_grid = [
            {"word": "a", "start": 0.025, "end": 0.1},
            {"word": "b", "start": 0.225, "end": 0.35},
        ]
        m2 = wa.compute_word_grid_metrics(off_grid, beats, 120.0)
        self.assertAlmostEqual(m2["median_offset_ms"], 25.0, delta=0.01)
        self.assertEqual(m2["pct_within_tolerance_percent"], 100.0)
        self.assertAlmostEqual(m2["max_offset_ms"], 25.0, delta=0.01)

        m3 = wa.compute_word_grid_metrics([], beats, 120.0)
        self.assertEqual(m3["word_count"], 0)
        json.dumps(m3)

    def test_apply_word_taper_and_slice(self):
        sr = 16000
        t = np.arange(int(1.5 * sr)) / sr
        audio = (0.8 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        wi = {"word": "x", "start": 0.5, "end": 0.7,
              "grid_onset": 0.5, "grid_offset": 0.7}
        seg, center = wa.apply_word_taper_and_slice(audio, wi, sr)
        expected = int(round((0.7 + 0.03 - 0.5) * sr))
        self.assertLessEqual(abs(len(seg) - expected), 2)
        # Hann tapers: first/last samples near zero, peak normalized to 0.90
        self.assertLess(abs(float(seg[0])), 1e-2)
        self.assertLess(abs(float(seg[-1])), 1e-2)
        self.assertAlmostEqual(float(np.max(np.abs(seg))), 0.90, delta=1e-3)
        self.assertAlmostEqual(center, 0.6, delta=1e-6)

    def test_apply_word_taper_out_of_range(self):
        sr = 16000
        audio = np.zeros(int(1.0 * sr), dtype=np.float32)
        wi = {"word": "x", "start": 5.0, "end": 5.2,
              "grid_onset": 5.0, "grid_offset": 5.2}
        seg, center = wa.apply_word_taper_and_slice(audio, wi, sr)
        self.assertGreater(len(seg), 0)
        self.assertTrue(np.all(np.isfinite(seg)))
        self.assertAlmostEqual(float(np.max(np.abs(seg))), 0.0, places=6)


class TestWordAlignmentIntegration(unittest.TestCase):
    def test_arrangement_reexports_word_alignment(self):
        self.assertIs(arr.align_words_to_grid, wa.align_words_to_grid)
        self.assertIs(arr.apply_word_taper_and_slice, wa.apply_word_taper_and_slice)
        self.assertIs(arr.compute_word_grid_metrics, wa.compute_word_grid_metrics)
        self.assertIs(arr.build_sixteenth_grid, wa.build_sixteenth_grid)
        self.assertIs(arr.snap_to_16th, wa.snap_to_16th)

    def test_engine_grid_format_integration(self):
        # Same downbeat format produced by camelot_mashup.analyze_song
        dbs = np.arange(0.0, 16.01, 2.0)  # 8 bars @ 120 BPM
        bpm = 120.0
        words = [
            {"word": f"w{i}", "start": 1.02 + i * 0.5, "end": 1.20 + i * 0.5}
            for i in range(8)
        ]
        aligned = wa.align_words_to_grid(words, dbs, bpm, min_gap_beats=0.18)
        # Every aligned onset is on the 16th grid and metrics on snapped words are 0
        grid = wa.build_sixteenth_grid(dbs, bpm)
        for w in aligned:
            self.assertLessEqual(float(np.min(np.abs(grid - w["grid_onset"]))), 1e-6)
        snapped_as_words = [{"word": w["word"], "start": w["grid_onset"]} for w in aligned]
        m = wa.compute_word_grid_metrics(snapped_as_words, dbs, bpm)
        self.assertEqual(m["median_offset_ms"], 0.0)
        self.assertEqual(m["pct_within_tolerance_percent"], 100.0)

    def test_reference_assets_roundtrip_if_present(self):
        assets = Path(os.environ.get(
            "MASHUP_REF_ASSETS",
            str(Path.home() / "AppData" / "Local" / "Temp" / "opencode"),
        ))
        words_path = assets / "ref_words.json"
        grid_path = assets / "goodgirl_grid.json"
        if not words_path.exists() or not grid_path.exists():
            self.skipTest("reference word/grid assets not present")
        words = json.loads(words_path.read_text(encoding="utf-8"))
        grid = json.loads(grid_path.read_text(encoding="utf-8"))
        beats = np.asarray(grid["beats"], dtype=np.float64)
        # goodgirl_grid.json holds BEAT times (129.2 BPM). build_sixteenth_grid
        # expects DOWNBEAT / bar-start times, so take every 4th beat (4/4 bar).
        downbeats = beats[::4]
        aligned = wa.align_words_to_grid(words, downbeats, grid["tempo"], min_gap_beats=0.18)
        self.assertEqual(len(aligned), len(words))
        m = wa.compute_word_grid_metrics(words, downbeats, grid["tempo"])
        self.assertLessEqual(m["median_offset_ms"], 50.0)
        self.assertGreaterEqual(m["pct_within_tolerance_percent"], 80.0)
        json.dumps(m)
        # Taper/slice should work when reference vocal stem is present
        voc_path = assets / "reference_demucs" / "htdemucs" / "reference_mashup" / "vocals.wav"
        if voc_path.exists():
            import soundfile as sf
            audio, sr = sf.read(str(voc_path), dtype="float32")
            if audio.ndim > 1:
                audio = audio.mean(axis=1)
            for w in aligned[:5]:
                seg, center = wa.apply_word_taper_and_slice(audio, w, sr)
                self.assertGreater(len(seg), 0)
                self.assertTrue(np.all(np.isfinite(seg)))
                self.assertLessEqual(float(np.max(np.abs(seg))), 0.9001)


if __name__ == "__main__":
    unittest.main()
