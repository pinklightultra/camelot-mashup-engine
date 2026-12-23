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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import camelot_mashup as cm
import cli
import config as cfgmod

SR = 22050


class TestConfig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        self.cfg_file = Path(self.tmp.name) / "nested" / "config.json"
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.cfg_file)

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def test_defaults_and_schema(self):
        cfg = cfgmod.load_config()
        self.assertEqual(cfg, cfgmod.DEFAULTS)
        self.assertEqual(cfgmod.get("key_triad_weight"), 0.2)
        self.assertEqual(cfgmod.get("default_variant"), "clean")
        self.assertEqual(cfgmod.config_path(), self.cfg_file)
        for key, spec in cfgmod.SCHEMA.items():
            self.assertIn("type", spec)
            self.assertIn("help", spec)

    def test_set_load_coerce_and_reset(self):
        path, cfg = cfgmod.set_values({
            "key_triad_weight": "0.35",
            "resolve_relative_triad": "false",
            "halftime_min_bpm": "140",
            "default_variant": "vintage_reel",
            "grid_drift_warn_median_ms": 40,
        })
        self.assertEqual(path, self.cfg_file)
        self.assertTrue(path.exists())
        self.assertAlmostEqual(cfg["key_triad_weight"], 0.35)
        self.assertIs(cfg["resolve_relative_triad"], False)
        self.assertAlmostEqual(cfg["halftime_min_bpm"], 140.0)
        self.assertEqual(cfg["default_variant"], "vintage_reel")
        loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertAlmostEqual(loaded["key_triad_weight"], 0.35)
        # Updating one key preserves the others.
        cfgmod.set_values({"zero_playlist": "My Set"})
        cfg2 = cfgmod.load_config()
        self.assertEqual(cfg2["zero_playlist"], "My Set")
        self.assertEqual(cfg2["default_variant"], "vintage_reel")
        removed_path, existed = cfgmod.reset_config()
        self.assertTrue(existed)
        self.assertFalse(removed_path.exists())
        self.assertFalse(cfgmod.reset_config()[1])

    def test_invalid_values_and_files(self):
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.set_values({"not_a_key": "1"})
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.set_values({"key_triad_weight": "1.5"})
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.set_values({"resolve_relative_triad": "maybe"})
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.set_values({"default_variant": "nope"})
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.get("nope")
        self.cfg_file.parent.mkdir(parents=True, exist_ok=True)
        self.cfg_file.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.load_config()
        self.cfg_file.write_text('["not", "an", "object"]', encoding="utf-8")
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.load_config()

    def test_cli_config_commands(self):
        def run(argv):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = cli.main(argv)
            return rc, out.getvalue(), err.getvalue()

        rc, out, err = run(["config", "set", "duck_db", "4.5"])
        self.assertEqual(rc, 0, err)
        self.assertIn("4.5", out)
        rc, out, err = run(["config", "get", "duck_db"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "4.5")
        rc, out, err = run(["config", "show"])
        self.assertEqual(rc, 0, err)
        payload = out.split("\n", 1)[1]
        self.assertAlmostEqual(json.loads(payload)["duck_db"], 4.5)
        rc, out, err = run(["config", "set", "duck_db", "999"])
        self.assertEqual(rc, 2)
        self.assertIn("duck_db", err)
        rc, out, err = run(["config", "reset"])
        self.assertEqual(rc, 0)
        self.assertFalse(self.cfg_file.exists())
        rc, out, err = run(["config", "--help"])
        self.assertEqual(rc, 0)
        self.assertIn("key_triad_weight", out)

    def test_engine_honors_config(self):
        self.assertFalse(cm.grid_drift_warning(20.0, 100.0))
        cfgmod.set_values({"grid_drift_warn_median_ms": "10"})
        self.assertTrue(cm.grid_drift_warning(20.0, 100.0))
        # Triad-only via config weight.
        harm = {"10A": 0.95, "10B": 0.80, "8A": 0.30, "9B": 0.20}
        triad = {"camelot": "10B", "key_scores": {"10A": 0.52, "10B": 0.55, "8A": 0.20, "9B": 0.25}}
        self.assertEqual(cm.blend_key_scores(harm, triad), "10B")
        cfgmod.set_values({"key_triad_weight": "0.0"})
        self.assertEqual(cm.blend_key_scores(harm, triad), "10A")
        cfgmod.set_values({"key_triad_weight": "0.2", "resolve_relative_triad": "false"})
        self.assertEqual(cm.blend_key_scores(harm, triad), "10A")
        # Half-time threshold from config.
        y = np.zeros(SR, dtype=np.float32)
        with mock.patch.object(cm, "_acf_ratio_2beat", return_value=0.6):
            self.assertEqual(cm.apply_halftime_correction(y, SR, 150.0), 75.0)
            cfgmod.set_values({"halftime_min_bpm": "160"})
            self.assertEqual(cm.apply_halftime_correction(y, SR, 150.0), 150.0)


if __name__ == "__main__":
    unittest.main()
