import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_engine as te
import camelot_mashup as cm

SR = te.SR


def glide_tone(midi_target, dur_s=1.0):
    n = int(dur_s * SR)
    t = np.arange(n) / SR
    cents = np.where(t < 0.15, -150.0 * (1.0 - t / 0.15),
                     15.0 * np.sin(2 * np.pi * 5.0 * (t - 0.15)))
    inst = te.midi_hz(midi_target) * 2.0 ** (cents / 1200.0)
    phase = np.cumsum(2 * np.pi * inst / SR)
    y = 0.5 * np.sin(phase)
    edge = max(int(0.03 * SR), 1)
    env = np.ones(n)
    env[:edge] = np.linspace(0, 1, edge)
    env[-edge:] = np.linspace(1, 0, edge)
    return (y * env).astype(np.float32)


class TestImprovements(unittest.TestCase):
    def test_drum_tempo_exact(self):
        for bpm in (90, 140):
            got = cm.drum_tempo(te.make_drums(bpm, 10.0), SR)
            self.assertLessEqual(abs(got - bpm), 2, (bpm, got))

    def test_vocal_key_with_note_scoops(self):
        y = np.concatenate([glide_tone(m) for m in (60, 64, 67, 72, 60, 64, 67, 72)])
        vk = cm.vocal_key(y.astype(np.float32), SR)
        self.assertIsNotNone(vk)
        self.assertEqual(vk["camelot"], "8B", vk)   # C major despite scoops

    def test_combined_key_relative_pair(self):
        hist = {"8B": 0.80, "8A": 0.78}
        voc_chroma = {"8B": 0.70, "8A": 0.65}
        harm = {"8B": 0.20, "8A": 0.90}
        got = cm._combined_key([(0.50, hist), (0.25, voc_chroma), (0.25, harm)])
        self.assertEqual(got, "8A")


if __name__ == "__main__":
    unittest.main()
