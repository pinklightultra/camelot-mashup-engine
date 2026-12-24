import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import librosa
import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import camelot_mashup as cm
import cli
import config as cfgmod
import post_paths
import restoration

SR = 22050

EXPECTED_PRESETS = {
    "denoise": ("denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt", "dry"),
    "denoise_aggressive": ("denoise_mel_band_roformer_aufr33_aggr_sdr_27.9768.ckpt", "dry"),
    "dereverb": ("dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt", "noreverb"),
    "dereverb_light": ("dereverb_mel_band_roformer_less_aggressive_anvuew_sdr_18.8050.ckpt", "noreverb"),
    "dereverb_echo": ("dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt", "dry"),
    "dereverb_vr": ("UVR-De-Reverb-aufr33-jarredou.pth", "dry"),
}


class FakeGateSeparator:
    """Stand-in for a restoration model: keeps active vocal, attenuates quiet bleed."""

    instances = []
    quiet_gain = 0.05
    active_gain = 0.95

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.loaded = None
        self.instances.append(self)

    def load_model(self, model_filename=None):
        self.loaded = model_filename

    def separate(self, path):
        y, sr = sf.read(str(path), dtype="float32", always_2d=False)
        mono = y.mean(axis=1) if y.ndim > 1 else y
        fl = max(64, int(0.03 * sr))
        hop = max(32, int(0.01 * sr))
        r = librosa.feature.rms(y=mono.astype(np.float32), frame_length=fl, hop_length=hop)[0]
        thr = float(np.percentile(r, 40)) if r.size else 0.0
        gains = np.where(r <= thr, self.quiet_gain, self.active_gain).astype(np.float32)
        centers = np.arange(len(r), dtype=np.float64) * hop + fl / 2.0
        sample_gain = np.interp(np.arange(len(mono)), centers, gains).astype(np.float32)
        if y.ndim > 1:
            sample_gain = sample_gain[:, None]
        out = (y * sample_gain).astype(np.float32)
        outdir = Path(self.kwargs["output_dir"])
        outdir.mkdir(parents=True, exist_ok=True)
        target = self.kwargs.get("output_single_stem") or "dry"
        dst = outdir / f"{Path(path).stem}_({target})_model.wav"
        sf.write(str(dst), out, sr)
        return [str(dst)]


def _hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_demucs_vocal_stems(root: Path) -> Path:
    """Create a Demucs-style song folder with a vocal stem containing quiet bleed."""
    folder = root / "Artist - DemucsSong"
    folder.mkdir(parents=True, exist_ok=True)
    n = int(6.0 * SR)
    t = np.arange(n, dtype=np.float64) / SR
    vocal = np.zeros(n, dtype=np.float64)
    for start, end, f0 in ((0.3, 2.3, 523.25), (3.1, 5.4, 659.25)):
        s, e = int(start * SR), int(end * SR)
        tt = np.arange(e - s) / SR
        env = np.sin(np.pi * np.clip(tt / (end - start), 0, 1)) ** 0.5
        vocal[s:e] += 0.30 * np.sin(2 * np.pi * f0 * tt) * env
    rng = np.random.default_rng(7)
    bleed = 0.02 * rng.normal(0.0, 1.0, n) + 0.012 * np.sin(2 * np.pi * 110.0 * t)
    vocals = (vocal + bleed).astype(np.float32)
    drums = np.zeros(n, dtype=np.float32)
    click_n = int(0.03 * SR)
    tk = np.arange(click_n) / SR
    click = (0.4 * np.sin(2 * np.pi * 90.0 * tk) * np.exp(-tk * 50.0)).astype(np.float32)
    for at in np.arange(0.2, 5.8, 0.5):
        s = int(at * SR)
        drums[s:s + click_n] += click
    bass = (0.15 * np.sin(2 * np.pi * 55.0 * t)).astype(np.float32)
    other = (0.05 * np.sin(2 * np.pi * 220.0 * t) + 0.04 * np.sin(2 * np.pi * 330.0 * t)).astype(np.float32)
    for name, y in (("vocals", vocals), ("drums", drums), ("bass", bass), ("other", other)):
        sf.write(str(folder / f"{name}.wav"), np.stack([y, y], axis=1), SR)
    return folder


def _run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


class TestDemucsVocalRestoration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "stems"
        self.song = make_demucs_vocal_stems(self.root)
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")
        FakeGateSeparator.instances = []
        FakeGateSeparator.quiet_gain = 0.05
        FakeGateSeparator.active_gain = 0.95

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def test_preset_registry_golden(self):
        self.assertEqual(set(restoration.RESTORATION_PRESETS), set(EXPECTED_PRESETS))
        for name, (model, stem) in EXPECTED_PRESETS.items():
            info = restoration.RESTORATION_PRESETS[name]
            self.assertEqual(info["model"], model, name)
            self.assertEqual(info["stem"], stem, name)
        self.assertEqual(sorted(cfgmod.RESTORATION_CHOICES), sorted(EXPECTED_PRESETS))
        self.assertEqual(cfgmod.get("restoration_preset"), "dereverb")
        self.assertEqual(cfgmod.get("restoration_stems"), "vocals")

    def test_quiet_suppression_metrics_math(self):
        n = int(4.0 * SR)
        t = np.arange(n) / SR
        y = 0.02 * np.sin(2 * np.pi * 440.0 * t)
        for a, b in ((0.5, 1.5), (2.2, 3.5)):
            s, e = int(a * SR), int(b * SR)
            y[s:e] = 0.2 * np.sin(2 * np.pi * 660.0 * t[:e - s])
        y = y.astype(np.float32)
        # Attenuate quiet frames more than active frames using the same quantile bands.
        restored = y.copy()
        restored[:int(0.5 * SR)] *= 0.05
        restored[int(1.5 * SR):int(2.2 * SR)] *= 0.05
        restored[int(3.5 * SR):] *= 0.05
        restored[int(0.5 * SR):int(1.5 * SR)] *= 0.9
        restored[int(2.2 * SR):int(3.5 * SR)] *= 0.9
        m = restoration.quiet_suppression_metrics(y, restored, SR)
        self.assertAlmostEqual(m["quiet_change_db"], 20 * np.log10(0.05), delta=0.8)
        self.assertAlmostEqual(m["active_change_db"], 20 * np.log10(0.9), delta=0.8)
        self.assertAlmostEqual(m["relative_quiet_suppression_db"],
                               m["quiet_change_db"] - m["active_change_db"], delta=0.02)
        self.assertLess(m["relative_quiet_suppression_db"], -10.0)
        self.assertGreater(m["envelope_log_corr"], 0.95)

        # File path form gives the same result.
        p0, p1 = self.base / "m0.wav", self.base / "m1.wav"
        sf.write(str(p0), y, SR)
        sf.write(str(p1), restored, SR)
        m2 = restoration.quiet_suppression_metrics(p0, p1)
        self.assertEqual(m2["quiet_change_db"], m["quiet_change_db"])
        self.assertEqual(m2["relative_quiet_suppression_db"], m["relative_quiet_suppression_db"])

    def test_all_presets_restore_demucs_vocal_stems(self):
        source_vocals = self.song / "vocals.wav"
        source_hash = _hash(source_vocals)
        for preset, (model, target) in EXPECTED_PRESETS.items():
            with self.subTest(preset=preset):
                out_root = self.base / f"out_{preset}"
                agg = restoration.restore_stems_root(
                    self.root, output_dir=out_root, preset=preset, stems="vocals",
                    separator_factory=FakeGateSeparator, log=lambda m: None)
                song_out = out_root / "Artist - DemucsSong"
                manifest = json.loads((song_out / post_paths.RESTORATION_MANIFEST).read_text(encoding="utf-8"))
                self.assertEqual(manifest["post_path"], "restoration")
                self.assertEqual(manifest["preset"], preset)
                self.assertEqual(manifest["model"], model)
                self.assertEqual(manifest["target_stem"], target)
                self.assertEqual(manifest["restored_stems"], ["vocals"])
                self.assertEqual(sorted(manifest["copied_stems"]), ["bass", "drums", "other"])
                self.assertEqual(manifest["restored"][0]["preset"], preset)
                self.assertEqual(manifest["restored"][0]["target_stem"], target)
                self.assertEqual(agg["songs"]["Artist - DemucsSong"]["preset"], preset)

                # Non-selected Demucs stems are copied byte-for-byte; restored vocals exist.
                for name in ("drums", "bass", "other"):
                    self.assertEqual(_hash(song_out / f"{name}.wav"), _hash(self.song / f"{name}.wav"), name)
                self.assertTrue((song_out / "vocals.wav").exists())
                self.assertNotEqual(_hash(song_out / "vocals.wav"), source_hash)

                # The fake model attenuates quiet bleed much more than the active vocal.
                m = restoration.quiet_suppression_metrics(source_vocals, song_out / "vocals.wav")
                self.assertLess(m["relative_quiet_suppression_db"], -15.0, (preset, m))
                self.assertLess(abs(m["active_change_db"]), 1.5, (preset, m))
                self.assertGreater(m["envelope_log_corr"], 0.8, (preset, m))
                self.assertEqual(list(out_root.rglob("*SATURATION*")), [])

                # Fake separator received the expected model and target stem.
                inst = FakeGateSeparator.instances[-1]
                self.assertEqual(inst.loaded, model)
                self.assertEqual(inst.kwargs.get("output_single_stem"), target)

                # Restored root is directly readable by the engine.
                songs = cm.find_songs(out_root)
                self.assertEqual(len(songs), 1)
                self.assertEqual(songs[0]["name"], "Artist - DemucsSong")
                self.assertIn("vocals", songs[0]["stems"])
                self.assertIn("other", songs[0]["stems"])

        # Original Demucs vocal stem is never modified.
        self.assertEqual(_hash(source_vocals), source_hash)
        self.assertTrue((self.base / "out_dereverb" / "restoration_manifest.json").exists())

    def test_cli_restore_demucs_stems_multiple_stems(self):
        out_root = self.base / "cli_restored"
        with mock.patch.object(restoration, "import_audio_separator",
                               return_value=FakeGateSeparator):
            rc, out, err = _run_cli([
                "restore", str(self.root), "--preset", "dereverb_light",
                "--stems", "vocals,other", "--output-dir", str(out_root),
            ])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("restoration post path", out)
        song_out = out_root / "Artist - DemucsSong"
        manifest = json.loads((song_out / "restoration.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(manifest["restored_stems"]), ["other", "vocals"])
        self.assertEqual(sorted(manifest["copied_stems"]), ["bass", "drums"])
        self.assertEqual(manifest["post_path"], "restoration")
        self.assertTrue((out_root / "restoration_manifest.json").exists())
        for name in ("vocals.wav", "other.wav"):
            self.assertTrue((song_out / name).exists(), name)

    def test_denoise_and_dereverb_behavior_contrast_on_demucs_stems(self):
        # A gate-like fake shows the metric separates suppression from no-op pass-through.
        src = self.song / "vocals.wav"
        noop = self.base / "noop.wav"
        shutil.copy2(src, noop)
        m_noop = restoration.quiet_suppression_metrics(src, noop)
        self.assertAlmostEqual(m_noop["relative_quiet_suppression_db"], 0.0, delta=0.05)
        self.assertGreater(m_noop["envelope_log_corr"], 0.999)

        fake_dir = self.base / "fake_restored"
        restoration.restore_stems_root(
            self.root, output_dir=fake_dir, preset="dereverb", stems="vocals",
            separator_factory=FakeGateSeparator, log=lambda m: None)
        m_restored = restoration.quiet_suppression_metrics(
            src, fake_dir / "Artist - DemucsSong" / "vocals.wav")
        self.assertLess(m_restored["relative_quiet_suppression_db"], -15.0)
        self.assertLess(m_restored["quiet_change_db"], -15.0)


if __name__ == "__main__":
    unittest.main()
