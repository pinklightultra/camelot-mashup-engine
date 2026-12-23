import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))
import cli
import config as cfgmod
import test_engine as te


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


class TestIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "stems"
        te.make_song(self.root, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])
        te.make_song(self.root, "Tester - Beta", 120, [(1.5, 3.5), (6.0, 8.0)],
                     [67, 71, 74, 79], [43, 38, 43, 38], [43, 47, 50])
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def _write_sidecars(self):
        rc, out, err = run_cli(["analyze", str(self.root), "--no-db", "--write-sidecars"])
        self.assertEqual(rc, 0, out + err)
        return out

    def test_analyze_writes_sidecars(self):
        out = self._write_sidecars()
        self.assertIn("Tester - Alpha", out)
        self.assertIn("8B", out)
        self.assertIn("9B", out)
        for name, key in (("Tester - Alpha", "8B"), ("Tester - Beta", "9B")):
            p = self.root / name / f"{name}.analysis.json"
            self.assertTrue(p.exists(), p)
            a = json.loads(p.read_text(encoding="utf-8"))
            for field in ("bpm", "key", "bpm_source", "key_source", "downbeats",
                          "grid_bpm", "grid_drift_warning", "grid_residual_median_ms",
                          "grid_residual_max_ms", "triad_key", "key_major", "key_minor",
                          "major_triads", "minor_triads", "key_candidates", "vocal_segments"):
                self.assertIn(field, a, field)
            self.assertEqual(a["key"], key)
            self.assertEqual(a["bpm_source"], "DRUM_STEM")
            self.assertTrue(115 <= a["bpm"] <= 125, a["bpm"])
            self.assertGreaterEqual(len(a["downbeats"]), 4)
            self.assertIsInstance(a["grid_drift_warning"], bool)
            self.assertEqual(len(a["vocal_segments"]), 2)

    def test_score_render_csv_and_zero_export(self):
        out_csv = self.base / "scores.csv"
        render_dir = self.base / "renders"
        zero_dir = self.base / "zero"
        rc, out, err = run_cli([
            "score", str(self.root), "--no-db", "--out", str(out_csv),
            "--render-dir", str(render_dir), "--variant", "warm_cassette",
            "--top", "2", "--zero-export-dir", str(zero_dir),
        ])
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(out_csv.exists())
        lines = out_csv.read_text(encoding="utf-8").splitlines()
        self.assertGreaterEqual(len(lines), 2)
        header = lines[0].split(",")
        for col in ("rank", "code", "vocal", "instrumental", "total", "harmonic",
                    "rhythm", "spectral", "key_class", "placement_mode"):
            self.assertIn(col, header)
        wavs = list(render_dir.glob("*.wav"))
        self.assertGreaterEqual(len(wavs), 1)
        self.assertTrue(all("_SATURATION_warm_cassette" in p.name for p in wavs), [p.name for p in wavs])
        info = sf.info(str(wavs[0]))
        self.assertGreater(info.frames, 5 * info.samplerate)
        render_manifest = json.loads((render_dir / "render_manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(render_manifest["files"])
        self.assertTrue(all(e["post_path"] == "saturation" for e in render_manifest["files"]))
        self.assertEqual(render_manifest["files"][0]["variant"], "warm_cassette")

        for name in ("zero.db", "rekordbox.xml", "manifest.json"):
            self.assertTrue((zero_dir / name).exists(), name)
        self.assertTrue(list(zero_dir.glob("*.wav")))
        entries = json.loads((zero_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertIsInstance(entries, list)
        self.assertGreaterEqual(len(entries), 1)
        e = entries[0]
        self.assertGreater(e["bpm"], 0)
        self.assertIn(e["camelot"], ("8B", "8A", "9B", "9A"))
        self.assertIsInstance(e["grid_drift_warning"], bool)
        db = sqlite3.connect(str(zero_dir / "zero.db"))
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("Audio_Data_Entity", "Performance_Data_Entity", "Catalog_Data_Entity"):
            self.assertIn(table, tables)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM Audio_Data_Entity").fetchone()[0], len(entries))
        db.close()

    def test_score_clean_render_is_marked_clean(self):
        render_dir = self.base / "clean_renders"
        rc, out, err = run_cli(["score", str(self.root), "--no-db", "--top", "1",
                                "--render-dir", str(render_dir), "--variant", "clean"])
        self.assertEqual(rc, 0, out + err)
        wavs = list(render_dir.glob("*.wav"))
        self.assertEqual(len(wavs), 1, wavs)
        self.assertTrue(wavs[0].name.endswith("_CLEAN.wav"), wavs[0].name)
        self.assertNotIn("SATURATION", wavs[0].name)
        manifest = json.loads((render_dir / "render_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["files"][0]["post_path"], "clean")
        self.assertEqual(manifest["files"][0]["variant"], "clean")

    def test_zero_export_single_render(self):
        self._write_sidecars()
        mix = self.base / "mix.wav"
        sf.write(str(mix), (0.1 * __import__("numpy").ones(22050 * 2)).astype("float32"), 22050)
        analysis = self.root / "Tester - Beta" / "Tester - Beta.analysis.json"
        outdir = self.base / "single_zero"
        rc, out, err = run_cli([
            "zero-export", "--render", str(mix), "--analysis", str(analysis),
            "--outdir", str(outdir), "--title", "Integration Test", "--artist", "Tester",
            "--year", "2026",
        ])
        self.assertEqual(rc, 0, out + err)
        entry = json.loads(out)
        self.assertEqual(entry["title"], "Integration Test")
        self.assertEqual(entry["sample_rate"], 44100)
        self.assertIn(entry["camelot"], ("8B", "9B"))
        self.assertTrue((outdir / "manifest.json").exists())
        self.assertTrue((outdir / "zero.db").exists())

    def test_doctor_and_config_through_cli(self):
        rc, out, err = run_cli(["doctor"])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("python", out)
        self.assertIn("[OK", out)
        rc, out, err = run_cli(["config", "set", "default_variant", "vintage_reel"])
        self.assertEqual(rc, 0, err)
        rc, out, err = run_cli(["config", "get", "default_variant"])
        self.assertEqual((rc, out.strip()), (0, "vintage_reel"))
        # Score should pick up the configured variant as its default.
        render_dir = self.base / "renders_cfg"
        rc, out, err = run_cli(["score", str(self.root), "--no-db", "--top", "1",
                                "--render-dir", str(render_dir)])
        self.assertEqual(rc, 0, out + err)
        wavs = list(render_dir.glob("*.wav"))
        self.assertTrue(any("vintage_reel" in p.name for p in wavs), wavs)

    def test_error_missing_and_empty_root(self):
        missing = self.base / "does_not_exist"
        for cmd in ("analyze", "score"):
            rc, out, err = run_cli([cmd, str(missing), "--no-db"])
            self.assertEqual(rc, 2, out + err)
            self.assertIn("stems root not found", out + err)
        empty = self.base / "empty"
        empty.mkdir()
        rc, out, err = run_cli(["analyze", str(empty), "--no-db"])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("no song folders found", out + err)
        rc, out, err = run_cli(["score", str(empty), "--no-db"])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("no song folders found", out + err)

    def test_error_invalid_score_options(self):
        bad = [
            (["--top", "0"], "--top"),
            (["--max-stretch-pct", "-1"], "--max-stretch-pct"),
            (["--duck-db", "-1"], "--duck-db"),
        ]
        for extra, needle in bad:
            rc, out, err = run_cli(["score", str(self.root), "--no-db"] + extra)
            self.assertEqual(rc, 2, out + err)
            self.assertIn(needle, out + err)

    def test_error_no_compatible_pairs(self):
        root = self.base / "incompatible"
        te.make_song(root, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])       # 8B
        te.make_song(root, "Tester - Gamma", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [66, 70, 73, 78], [42, 37, 42, 37], [54, 58, 61])       # 2B
        rc, out, err = run_cli(["score", str(root), "--no-db"])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("no compatible vocal/instrumental pairs found", out + err)

    def test_error_broken_stem_and_zero_export_inputs(self):
        broken = self.base / "broken"
        song = broken / "Broken - Song"
        song.mkdir(parents=True)
        for name in ("vocals.wav", "drums.wav", "bass.wav", "other.wav"):
            (song / name).write_bytes(b"this is not a wav file")
        rc, out, err = run_cli(["analyze", str(broken), "--no-db"])
        self.assertEqual(rc, 1, out + err)
        self.assertIn("ERROR Broken - Song", out)

        missing = self.base / "missing.wav"
        rc, out, err = run_cli(["zero-export", "--render", str(missing),
                                "--analysis", str(missing), "--outdir", str(self.base / "z")])
        self.assertEqual(rc, 2)
        self.assertIn("render file not found", err)

        sf.write(str(self.base / "ok.wav"), __import__("numpy").zeros(22050, dtype="float32"), 22050)
        rc, out, err = run_cli(["zero-export", "--render", str(self.base / "ok.wav"),
                                "--analysis", str(missing), "--outdir", str(self.base / "z")])
        self.assertEqual(rc, 2)
        self.assertIn("analysis file not found", err)

        bad_json = self.base / "bad.json"
        bad_json.write_text("{not json", encoding="utf-8")
        rc, out, err = run_cli(["zero-export", "--render", str(self.base / "ok.wav"),
                                "--analysis", str(bad_json), "--outdir", str(self.base / "z")])
        self.assertEqual(rc, 2)
        self.assertIn("cannot read analysis JSON", err)

        no_bpm = self.base / "nobpm.json"
        no_bpm.write_text(json.dumps({"key": "8B", "downbeats": [0.0, 2.0]}), encoding="utf-8")
        rc, out, err = run_cli(["zero-export", "--render", str(self.base / "ok.wav"),
                                "--analysis", str(no_bpm), "--outdir", str(self.base / "z")])
        self.assertEqual(rc, 2)
        self.assertIn("no bpm field", err)

    def test_generate_markers_requires_root_or_whisper(self):
        missing = self.base / "missing_markers"
        rc, out, err = run_cli(["generate-markers", str(missing)])
        self.assertIn(rc, (1, 2))
        self.assertIn("error:", out + err)


if __name__ == "__main__":
    unittest.main()
