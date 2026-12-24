"""Opt-in live tests against the real audio-separator package and cached models.

Skipped by default so the offline suite stays fast and deterministic. Run with:

    CAMELOT_LIVE_AUDIO_SEPARATOR=1 python -m unittest discover -s tests -p "test_live_audio_separator.py" -v

or through run_tests.py with the same environment variable. The model cache is
taken from CAMELOT_LIVE_MODEL_DIR, config `separator_model_dir`, or
`~/.camelot_mashup/models/audio-separator`. Tests skip if a needed model file is
not in the cache.
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config as cfgmod
import restoration
import separation

LIVE = os.environ.get("CAMELOT_LIVE_AUDIO_SEPARATOR", "").strip().lower() in ("1", "true", "yes", "on")
HAS_SEPARATOR = importlib.util.find_spec("audio_separator") is not None
SR = 44100


def live_model_dir() -> Path:
    env = os.environ.get("CAMELOT_LIVE_MODEL_DIR", "").strip()
    if env:
        return Path(env)
    try:
        d = cfgmod.get("separator_model_dir")
    except Exception:
        d = ""
    if d:
        return Path(d)
    return Path.home() / ".camelot_mashup" / "models" / "audio-separator"


def make_synthetic_song(path: Path, dur: float = 5.0) -> Path:
    n = int(dur * SR)
    t = np.arange(n, dtype=np.float64) / SR
    vocal = np.zeros(n, dtype=np.float64)
    for start, length, f0 in ((0.2, 1.2, 523.25), (1.6, 1.2, 659.25),
                              (3.0, 1.2, 783.99), (4.2, 0.7, 1046.50)):
        s, e = int(start * SR), min(n, int((start + length) * SR))
        tt = np.arange(e - s) / SR
        env = np.sin(np.pi * np.clip(tt / length, 0, 1)) ** 0.5
        vocal[s:e] += 0.25 * np.sin(2 * np.pi * f0 * tt) * env
    pad = sum(0.05 * np.sin(2 * np.pi * f * t) for f in (130.81, 164.81, 196.0, 261.63))
    drums = np.zeros(n, dtype=np.float64)
    click_n = int(0.03 * SR)
    tk = np.arange(click_n) / SR
    click = (0.25 * np.sin(2 * np.pi * 90.0 * tk) * np.exp(-tk * 55.0)).astype(np.float64)
    for i, at in enumerate(np.arange(0.0, dur, 0.5)):
        s = int(at * SR)
        if s + click_n <= n:
            drums[s:s + click_n] += click * (1.0 if i % 2 == 0 else 0.45)
    mix = vocal + pad + drums
    mix = (0.9 * mix / max(1e-9, float(np.max(np.abs(mix))))).astype(np.float32)
    stereo = np.stack([mix, mix], axis=1)
    sf.write(str(path), stereo, SR)
    return path


class TestLiveAudioSeparator(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.model_dir = live_model_dir()

    def tearDown(self):
        self.tmp.cleanup()

    def _require_model(self, filename: str):
        p = self.model_dir / filename
        if not p.exists():
            self.skipTest(f"model {filename} not found in {self.model_dir}; "
                          "set CAMELOT_LIVE_MODEL_DIR or download it first")
        return p

    @unittest.skipUnless(LIVE, "set CAMELOT_LIVE_AUDIO_SEPARATOR=1 to run live audio-separator tests")
    @unittest.skipUnless(HAS_SEPARATOR, "audio-separator is not installed")
    def test_live_separation_mdx_two_stem(self):
        model = "UVR_MDXNET_KARA_2.onnx"
        self._require_model(model)
        wav = make_synthetic_song(self.base / "demo.wav")
        outdir = self.base / "stems" / "demo"
        rec = separation.separate_with_audio_separator(
            wav, outdir, model=model, model_dir=self.model_dir)
        self.assertEqual(rec["backend"], "audio-separator")
        self.assertEqual(rec["model"], model)
        self.assertEqual(sorted(rec["files"]), ["no_vocals", "vocals"])
        for kind in ("vocals", "no_vocals"):
            p = Path(rec["files"][kind])
            self.assertTrue(p.exists(), p)
            info = sf.info(str(p))
            self.assertEqual(info.samplerate, SR)
            self.assertGreater(info.frames, 0)
            self.assertAlmostEqual(info.duration, 5.0, delta=0.2)
        # The live run writes a separation manifest only through the CLI; this
        # checks direct API output and model loading.

    @unittest.skipUnless(LIVE, "set CAMELOT_LIVE_AUDIO_SEPARATOR=1 to run live audio-separator tests")
    @unittest.skipUnless(HAS_SEPARATOR, "audio-separator is not installed")
    def test_live_restore_dereverb_vr_on_vocal_stem(self):
        model = "UVR-De-Reverb-aufr33-jarredou.pth"
        self._require_model(model)
        wav = make_synthetic_song(self.base / "vocal_stem.wav")
        # Add quiet bleed to mimic a Demucs vocal stem.
        y, sr = sf.read(str(wav), dtype="float32")
        rng = np.random.default_rng(3)
        rms = float(np.sqrt(np.mean(y ** 2)) + 1e-9)
        y = y + (0.03 * rms * rng.normal(0, 1, y.shape)).astype(np.float32)
        sf.write(str(wav), y, sr)
        out = self.base / "vocal_restored.wav"
        rec = restoration.restore_audio(
            wav, out, preset="dereverb_vr", model_dir=self.model_dir)
        self.assertEqual(rec["model"], model)
        self.assertEqual(rec["target_stem"], "dry")
        self.assertTrue(out.exists())
        y1, sr1 = sf.read(str(out), dtype="float32")
        self.assertEqual(sr1, SR)
        self.assertGreater(len(y1), 0)
        self.assertAlmostEqual(len(y1) / SR, len(y) / SR, delta=0.2)
        self.assertGreater(float(np.max(np.abs(y1))), 1e-4)
        n = min(len(y), len(y1))
        self.assertFalse(np.allclose(y[:n], y1[:n], atol=1e-4), "restoration returned input unchanged")
        m = restoration.quiet_suppression_metrics(wav, out)
        for k in ("quiet_change_db", "active_change_db", "relative_quiet_suppression_db",
                  "envelope_log_corr"):
            self.assertIn(k, m)


if __name__ == "__main__":
    unittest.main()
