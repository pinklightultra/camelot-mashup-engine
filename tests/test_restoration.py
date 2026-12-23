import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))
import cli
import config as cfgmod
import post_paths
import restoration
import test_engine as te

SR = 22050


class FakeRestorationSeparator:
    instances = []
    gain = 0.5

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.loaded = None
        FakeRestorationSeparator.instances.append(self)

    def load_model(self, model_filename=None):
        self.loaded = model_filename

    def separate(self, path):
        outdir = Path(self.kwargs["output_dir"])
        outdir.mkdir(parents=True, exist_ok=True)
        y, sr = sf.read(str(path), dtype="float32")
        peak = float(np.max(np.abs(y))) if y.size else 1.0
        y = (y / peak * 0.25 * FakeRestorationSeparator.gain).astype(np.float32)
        target = self.kwargs.get("output_single_stem") or "dry"
        dry = outdir / f"{Path(path).stem}_({target})_model.wav"
        sf.write(str(dry), y, sr)
        if self.kwargs.get("output_single_stem"):
            return [str(dry)]
        other = outdir / f"{Path(path).stem}_(other)_model.wav"
        sf.write(str(other), (y * 0.1).astype(np.float32), sr)
        return [str(dry), str(other)]


def _run(argv, fn=None):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = (fn or cli.main)(argv)
    return rc, out.getvalue(), err.getvalue()


class TestRestoration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")
        self.stems = self.base / "stems"
        te.make_song(self.stems, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])
        FakeRestorationSeparator.instances = []
        FakeRestorationSeparator.gain = 0.5

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def test_presets_and_config_choices_match(self):
        self.assertEqual(sorted(restoration.RESTORATION_PRESETS), sorted(cfgmod.RESTORATION_CHOICES))
        self.assertEqual(restoration.RESTORATION_PRESETS["denoise"]["stem"], "dry")
        self.assertEqual(restoration.RESTORATION_PRESETS["dereverb"]["stem"], "noreverb")
        self.assertIn("dereverb-echo", restoration.RESTORATION_PRESETS["dereverb_echo"]["model"])
        model, stem, name = restoration.resolve_preset("denoise")
        self.assertEqual((stem, name), ("dry", "denoise"))
        with self.assertRaises(restoration.RestorationError):
            restoration.resolve_preset("nope")
        with self.assertRaises(restoration.RestorationError):
            restoration.resolve_preset(None, model="custom.pth", stem=None)
        self.assertEqual(restoration.resolve_preset(None, model="custom.pth", stem="dry")[0], "custom.pth")

    def test_parse_stems(self):
        self.assertEqual(restoration.parse_stems_arg("vocals, other"), ["vocals", "other"])
        self.assertEqual(restoration.parse_stems_arg("all"), ["all"])
        with self.assertRaises(restoration.RestorationError):
            restoration.parse_stems_arg("guitar")
        with self.assertRaises(restoration.RestorationError):
            restoration.parse_stems_arg("")

    def test_pick_target_file(self):
        files = ["song_(no dry)_model.wav", "song_(dry)_model.wav"]
        self.assertEqual(restoration._pick_target_file(files, "dry").name, "song_(dry)_model.wav")
        files2 = ["song_(reverb)_model.wav", "song_(noreverb)_model.wav"]
        self.assertEqual(restoration._pick_target_file(files2, "noreverb").name,
                         "song_(noreverb)_model.wav")

    def test_restore_audio_writes_cleaned_wav(self):
        src = self.stems / "Tester - Alpha" / "vocals.wav"
        dst = self.base / "restored_vocals.wav"
        rec = restoration.restore_audio(src, dst, preset="denoise",
                                        separator_factory=FakeRestorationSeparator)
        self.assertTrue(dst.exists())
        self.assertEqual(rec["target_stem"], "dry")
        self.assertEqual(rec["preset"], "denoise")
        self.assertIn("denoise_mel_band_roformer", rec["model"])
        inst = FakeRestorationSeparator.instances[-1]
        self.assertEqual(inst.kwargs.get("output_single_stem"), "dry")
        y_in, sr_in = sf.read(str(src), dtype="float32")
        y_out, sr_out = sf.read(str(dst), dtype="float32")
        self.assertEqual(sr_in, sr_out)
        self.assertLess(float(np.max(np.abs(y_out))), float(np.max(np.abs(y_in))))

    def test_restore_stems_root_and_manifests(self):
        out_root = self.base / "stems_RESTORED"
        agg = restoration.restore_stems_root(
            self.stems, output_dir=out_root, preset="dereverb",
            separator_factory=FakeRestorationSeparator, log=lambda m: None)
        self.assertEqual(agg["post_path"], post_paths.POST_PATH_RESTORATION)
        self.assertEqual(agg["preset"], "dereverb")
        self.assertEqual(agg["target_stem"], "noreverb")
        song_out = out_root / "Tester - Alpha"
        self.assertTrue((song_out / "vocals.wav").exists())
        for name in ("drums.wav", "bass.wav", "other.wav", "no_vocals.wav"):
            self.assertTrue((song_out / name).exists(), name)
        manifest = json.loads((song_out / post_paths.RESTORATION_MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest["post_path"], "restoration")
        self.assertEqual(manifest["restored_stems"], ["vocals"])
        self.assertEqual(manifest["restored"][0]["preset"], "dereverb")
        self.assertEqual(manifest["restored"][0]["model"], manifest["model"])
        self.assertIn("other", manifest["copied_stems"])
        self.assertIn("No saturation", manifest["note"])
        self.assertTrue((out_root / post_paths.RESTORATION_ROOT_MANIFEST).exists())
        # Restored root is directly consumable by the engine.
        import camelot_mashup as cm
        songs = cm.find_songs(out_root)
        self.assertEqual(len(songs), 1)
        self.assertIn("vocals", songs[0]["stems"])

    def test_restore_stems_root_skip_overwrite_and_all(self):
        out_root = self.base / "stems_RESTORED"
        restoration.restore_stems_root(self.stems, output_dir=out_root, preset="denoise",
                                       separator_factory=FakeRestorationSeparator, log=lambda m: None)
        n_first = len(FakeRestorationSeparator.instances)
        logs = []
        restoration.restore_stems_root(self.stems, output_dir=out_root, preset="denoise",
                                       separator_factory=FakeRestorationSeparator, log=logs.append)
        self.assertTrue(any("SKIP" in line for line in logs), logs)
        self.assertEqual(len(FakeRestorationSeparator.instances), n_first)
        agg = restoration.restore_stems_root(self.stems, output_dir=out_root, preset="denoise",
                                             stems="all", separator_factory=FakeRestorationSeparator,
                                             overwrite=True, log=lambda m: None)
        manifest = agg["songs"]["Tester - Alpha"]
        self.assertEqual(sorted(manifest["restored_stems"]), ["bass", "drums", "no_vocals", "other", "vocals"])
        self.assertEqual(manifest["copied_stems"], [])

    def test_cli_restore_and_errors(self):
        out_root = self.base / "rest_stems"
        with mock.patch.object(restoration, "import_audio_separator",
                               return_value=FakeRestorationSeparator):
            rc, out, err = _run(["restore", str(self.stems), "--preset", "denoise",
                                 "--output-dir", str(out_root)])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("restoration post path", out)
        manifest = json.loads((out_root / "Tester - Alpha" / "restoration.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["preset"], "denoise")
        # No saturation artefacts from the restoration path.
        self.assertEqual(list(out_root.rglob("*SATURATION*")), [])

        rc, out, err = _run(["restore", str(self.base / "missing")])
        self.assertEqual(rc, 2)
        self.assertIn("stems root not found", err)
        rc, out, err = _run(["restore", str(self.stems), "--stems", "guitar"])
        self.assertEqual(rc, 2)
        self.assertIn("unknown stem", err)
        rc, out, err = _run(["restore", str(self.stems), "--model", "custom.pth"])
        self.assertEqual(rc, 2)
        self.assertIn("--stem is required", err)
        with mock.patch.object(restoration, "import_audio_separator",
                               side_effect=restoration.SeparationError("audio-separator missing; install hint")):
            rc, out, err = _run(["restore", str(self.stems), "--output-dir", str(out_root),
                                 "--overwrite"])
        self.assertEqual(rc, 1)
        self.assertIn("audio-separator missing", err)

    def test_post_path_names_are_distinct(self):
        self.assertEqual(post_paths.saturation_filename("P001_A_x_B", "warm_cassette"),
                         "P001_A_x_B_SATURATION_warm_cassette.wav")
        self.assertEqual(post_paths.clean_filename("P001_A_x_B"), "P001_A_x_B_CLEAN.wav")
        restored = post_paths.restored_root(self.stems)
        self.assertEqual(restored.name, "stems_RESTORED")
        self.assertEqual(restored.parent, self.stems.parent)


if __name__ == "__main__":
    unittest.main()
