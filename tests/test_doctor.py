import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import config as cfgmod
import doctor


class TestDoctor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(Path(self.tmp.name) / "config.json")

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def test_checks_structure_and_cli(self):
        checks = doctor.run_checks()
        names = {c["name"] for c in checks}
        for required in ("python", "numpy", "scipy", "librosa", "soundfile", "mutagen",
                         "whisper", "demucs", "audio_separator", "ffmpeg", "config"):
            self.assertIn(required, names)
        for c in checks:
            self.assertIn(c["status"], ("ok", "warn", "fail"))
            self.assertTrue(c["detail"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = doctor.doctor_main([])
        self.assertEqual(rc, 0, buf.getvalue())
        self.assertIn("[OK", buf.getvalue())

    def test_invalid_config_fails_doctor(self):
        p = Path(os.environ[cfgmod.ENV_CONFIG_PATH])
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("not json", encoding="utf-8")
        checks = doctor.run_checks()
        cfg_check = next(c for c in checks if c["name"] == "config")
        self.assertEqual(cfg_check["status"], "fail")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = doctor.doctor_main([])
        self.assertEqual(rc, 1)
        self.assertIn("required check(s) failed", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
