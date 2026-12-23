import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import cli
import config as cfgmod
import post_paths
import separation

SR = 22050


class FakeSeparator:
    instances = []
    mode = "2stem"
    fail = False

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.loaded = None
        self.loaded_called = False
        FakeSeparator.instances.append(self)

    def load_model(self, model_filename=None):
        self.loaded = model_filename
        self.loaded_called = True

    def separate(self, path):
        if FakeSeparator.fail:
            raise RuntimeError("synthetic separator failure")
        outdir = Path(self.kwargs["output_dir"])
        outdir.mkdir(parents=True, exist_ok=True)
        t = np.arange(SR, dtype=np.float32) / SR
        names = (["Vocals", "Instrumental"] if FakeSeparator.mode == "2stem"
                 else ["Vocals", "Drums", "Bass", "Other"])
        files = []
        for i, name in enumerate(names):
            p = outdir / f"song_({name})_model.wav"
            sf.write(str(p), (0.05 * np.sin(2 * np.pi * (220 + 50 * i) * t)).astype(np.float32), SR)
            files.append(str(p))
        return files


def _run(argv, fn=None):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = (fn or cli.main)(argv)
    return rc, out.getvalue(), err.getvalue()


class TestSeparation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")
        self.input = self.base / "Artist - Song.wav"
        sf.write(str(self.input), np.zeros(SR, dtype=np.float32), SR)
        FakeSeparator.instances = []
        FakeSeparator.mode = "2stem"
        FakeSeparator.fail = False

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def test_audio_separator_two_stem_mapping(self):
        outdir = self.base / "out"
        rec = separation.separate_with_audio_separator(
            self.input, outdir, model="custom.yaml", separator_factory=FakeSeparator)
        self.assertEqual(rec["backend"], "audio-separator")
        self.assertEqual(rec["model"], "custom.yaml")
        self.assertEqual(sorted(rec["files"]), ["no_vocals", "vocals"])
        self.assertTrue((outdir / "vocals.wav").exists())
        self.assertTrue((outdir / "no_vocals.wav").exists())
        inst = FakeSeparator.instances[-1]
        self.assertEqual(inst.loaded, "custom.yaml")
        self.assertEqual(inst.kwargs["output_format"], "WAV")
        self.assertNotIn("ensemble_preset", inst.kwargs)

    def test_audio_separator_four_stem_mapping(self):
        FakeSeparator.mode = "4stem"
        outdir = self.base / "out4"
        rec = separation.separate_with_audio_separator(
            self.input, outdir, separator_factory=FakeSeparator)
        self.assertEqual(sorted(rec["files"]), ["bass", "drums", "other", "vocals"])
        for name in ("vocals.wav", "drums.wav", "bass.wav", "other.wav"):
            self.assertTrue((outdir / name).exists(), name)
        self.assertEqual(FakeSeparator.instances[-1].loaded, separation.DEFAULT_MODEL)

    def test_audio_separator_preset_and_custom_model_dir(self):
        outdir = self.base / "outp"
        rec = separation.separate_with_audio_separator(
            self.input, outdir, preset="vocal_balanced", model_dir=self.base / "models",
            separator_factory=FakeSeparator)
        inst = FakeSeparator.instances[-1]
        self.assertEqual(inst.kwargs.get("ensemble_preset"), "vocal_balanced")
        self.assertEqual(inst.kwargs.get("model_file_dir"), str(self.base / "models"))
        self.assertIsNone(inst.loaded)
        self.assertEqual(rec["model"], "preset:vocal_balanced")

    def test_audio_separator_failure_raises(self):
        FakeSeparator.fail = True
        with self.assertRaises(separation.SeparationError):
            separation.separate_with_audio_separator(
                self.input, self.base / "outf", separator_factory=FakeSeparator)

    def test_demucs_backend_runner(self):
        def fake_runner(cmd, **kwargs):
            tmp = Path(cmd[cmd.index("-o") + 1])
            model = cmd[cmd.index("-n") + 1]
            song = Path(cmd[-1]).stem
            out = tmp / model / song
            out.mkdir(parents=True)
            for name in ("vocals.wav", "drums.wav", "bass.wav", "other.wav"):
                sf.write(str(out / name), np.zeros(SR, dtype=np.float32), SR)
            return subprocess.CompletedProcess(cmd, 0, "", "")

        outdir = self.base / "demucs_out"
        rec = separation.separate_with_demucs(
            self.input, outdir, model="htdemucs", runner=fake_runner)
        self.assertEqual(rec["backend"], "demucs")
        self.assertEqual(sorted(rec["files"]), ["bass", "drums", "other", "vocals"])
        for name in ("vocals.wav", "drums.wav", "bass.wav", "other.wav"):
            self.assertTrue((outdir / name).exists(), name)

    def test_demucs_failure_raises(self):
        def bad_runner(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, "", "demucs exploded")
        with self.assertRaises(separation.SeparationError) as ctx:
            separation.separate_with_demucs(self.input, self.base / "bad", runner=bad_runner)
        self.assertIn("demucs exploded", str(ctx.exception))

    def test_ensure_ffmpeg_on_path_uses_doctor_fallback(self):
        fake_ffmpeg = self.base / "ffmpeg.exe"
        fake_ffmpeg.write_bytes(b"")
        old_path = os.environ.get("PATH", "")
        try:
            with mock.patch("shutil.which", return_value=None):
                with mock.patch("doctor.find_ffmpeg", return_value=str(fake_ffmpeg)):
                    got = separation.ensure_ffmpeg_on_path()
            self.assertEqual(got, str(fake_ffmpeg))
            self.assertIn(str(self.base).lower(), os.environ.get("PATH", "").lower())
        finally:
            os.environ["PATH"] = old_path

    def test_cli_separate_audio_separator_with_fake(self):
        with mock.patch.object(separation, "import_audio_separator", return_value=FakeSeparator):
            rc, out, err = _run(["separate", str(self.input), "--output-dir", str(self.base / "stems")])
        self.assertEqual(rc, 0, out + err)
        song_dir = self.base / "stems" / "Artist - Song"
        self.assertTrue((song_dir / "vocals.wav").exists())
        self.assertTrue((song_dir / "no_vocals.wav").exists())
        meta = json.loads((song_dir / "separation.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["backend"], "audio-separator")
        self.assertEqual(meta["post_path_input"], "stems_isolated")
        self.assertIn("separated", out)

    def test_cli_separate_missing_audio_separator_and_input(self):
        rc, out, err = _run(["separate", str(self.base / "missing.wav")])
        self.assertEqual(rc, 2)
        self.assertIn("input not found", err)
        with mock.patch.object(separation, "import_audio_separator",
                               side_effect=separation.SeparationError("audio-separator missing; install hint")):
            rc, out, err = _run(["separate", str(self.input), "--output-dir", str(self.base / "x")])
        self.assertEqual(rc, 1)
        self.assertIn("audio-separator missing", err)


if __name__ == "__main__":
    unittest.main()
