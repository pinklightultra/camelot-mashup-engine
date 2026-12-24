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
import config as cfgmod
import restoration
import separation
import test_engine as te
import workflows

SR = 22050


def _run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = workflows.main(argv)
    return rc, out.getvalue(), err.getvalue()


def make_wav(path: Path, seconds=0.6):
    t = np.arange(int(seconds * SR), dtype=np.float32) / SR
    sf.write(str(path), (0.1 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), SR)
    return path


def fake_sep_two_stem(input_path, out_dir, model=None, preset=None, model_dir=None,
                      output_format="wav", separator_factory=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(0.5 * SR), dtype=np.float32) / SR
    y = (0.1 * np.sin(2 * np.pi * 330 * t)).astype(np.float32)
    v = out_dir / "vocals.wav"
    i = out_dir / "no_vocals.wav"
    sf.write(str(v), y, SR)
    sf.write(str(i), y * 0.5, SR)
    return {"files": {"vocals": str(v), "no_vocals": str(i)}, "backend": "audio-separator",
            "model": model, "preset": preset or "", "kwargs": {"model_dir": model_dir}}


def fake_sep_four_stem(input_path, out_dir, model=None, preset=None, model_dir=None,
                       output_format="wav", separator_factory=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(0.5 * SR), dtype=np.float32) / SR
    files = {}
    for k, f in (("vocals", 330), ("drums", 90), ("bass", 55), ("other", 220), ("no_vocals", 150)):
        p = out_dir / f"{k}.wav"
        sf.write(str(p), (0.1 * np.sin(2 * np.pi * f * t)).astype(np.float32), SR)
        files[k] = str(p)
    return {"files": files, "backend": "audio-separator", "model": model, "preset": preset or ""}


class TestWorkflows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.root = cls.base / "stems"
        te.make_song(cls.root, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])
        te.make_song(cls.root, "Tester - Beta", 120, [(1.5, 3.5), (6.0, 8.0)],
                     [67, 71, 74, 79], [43, 38, 43, 38], [43, 47, 50])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.out_tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.out_tmp.name)
        self._old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.out / "config.json")

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self._old_env
        self.out_tmp.cleanup()

    def test_preset_registry_and_coverage(self):
        wfs = workflows.list_workflows()
        ids = {w["id"] for w in wfs}
        for expected in ("single-acapella", "single-instrumental", "single-stems-analyze",
                         "single-restore-vocal", "single-song-separate-restore",
                         "batch-acapellas", "batch-instrumentals", "batch-restore-vocals",
                         "batch-analyze", "batch-mashup-clean", "batch-mashup-saturation"):
            self.assertIn(expected, ids)
        cats = {w["category"] for w in wfs}
        self.assertEqual(cats, set(workflows.CATEGORIES))
        subs = {w["subcategory"] for w in wfs}
        for sub in ("Acapella", "Instrumental", "Restore"):
            self.assertIn(sub, subs)
        for w in wfs:
            norm = workflows.normalize_workflow(w)
            self.assertTrue(norm["steps"])
            self.assertEqual(norm["batch"], norm["category"] == "Batch Process")
        for stype in ("create_acapella", "create_instrumental", "full_stem_separation",
                      "detect_bpm", "detect_key", "restore_stem", "analyze_stems", "score_render"):
            self.assertIn(stype, workflows.STEP_TYPES)

    def test_overrides_and_validation(self):
        wf = workflows.get_workflow("batch-mashup-clean")
        wf2 = workflows.apply_overrides(wf, ["render.top=2", "render.variant=warm_cassette",
                                             "render.zero_export=no", "render.max_stretch_pct=10"])
        by = {s["id"]: s for s in wf2["steps"]}
        self.assertEqual(by["render"]["params"]["top"], 2)
        self.assertEqual(by["render"]["params"]["variant"], "warm_cassette")
        self.assertIs(by["render"]["params"]["zero_export"], False)
        self.assertEqual(by["render"]["params"]["max_stretch_pct"], 10.0)
        for bad in ("render.top=abc", "nope.top=1", "render.bogus=1", "badformat",
                    "render.variant=nope"):
            with self.assertRaises(workflows.WorkflowError, msg=bad):
                workflows.apply_overrides(wf, [bad])
        with self.assertRaises(workflows.WorkflowError):
            workflows.normalize_workflow({"steps": []})
        with self.assertRaises(workflows.WorkflowError):
            workflows.normalize_workflow({"steps": [{"id": "x", "type": "bogus"}]})
        with self.assertRaises(workflows.WorkflowError):
            workflows.normalize_workflow({"steps": [{"id": "x", "type": "detect_bpm", "params": {"nope": 1}}]})
        with self.assertRaises(workflows.WorkflowError):
            workflows.normalize_workflow({"input_kind": "stems_root",
                                          "steps": [{"id": "a", "type": "create_acapella"}]})
        with self.assertRaises(workflows.WorkflowError):
            workflows.normalize_workflow({"input_kind": "audio",
                                          "steps": [{"id": "r", "type": "score_render"}]})

    def test_batch_analyze_workflow(self):
        out = self.out / "analyze_out"
        logs = []
        summary = workflows.run_workflow("batch-analyze", self.root, out, log=logs.append)
        self.assertEqual(summary["failures"], 0, logs)
        run = summary["runs"][0]
        self.assertTrue(run["ok"], run)
        analysis = json.loads((out / "analysis.json").read_text(encoding="utf-8"))
        self.assertEqual(analysis["Tester - Alpha"]["key"], "8B")
        self.assertEqual(analysis["Tester - Beta"]["key"], "9B")
        self.assertTrue(115 <= analysis["Tester - Alpha"]["bpm"] <= 125)
        self.assertEqual(analysis["Tester - Alpha"]["bpm_source"], "DRUM_STEM")
        self.assertTrue((out / "bpm.json").exists())
        self.assertTrue((out / "key.json").exists())
        self.assertTrue((self.root / "Tester - Alpha" / "Tester - Alpha.analysis.json").exists())
        self.assertTrue((out / "workflow_run.json").exists())
        text = "\n".join(logs)
        self.assertIn("BPM Tester - Alpha", text)
        self.assertIn("KEY Tester - Alpha", text)

    def test_batch_mashup_workflow_and_cli_overrides(self):
        out = self.out / "mashup_out"
        rc, stdout, stderr = _run_cli([
            "run", "batch-mashup-clean", "--input", str(self.root), "--output-dir", str(out),
            "--set", "render.top=1", "--set", "render.zero_export=false", "--json",
        ])
        self.assertEqual(rc, 0, stdout + stderr)
        summary = json.loads(stdout)
        self.assertEqual(summary["failures"], 0, summary)
        renders = out / "renders"
        wavs = list(renders.glob("*.wav"))
        self.assertTrue(wavs)
        self.assertTrue(all(p.name.endswith("_CLEAN.wav") for p in wavs), [p.name for p in wavs])
        self.assertTrue((renders / "render_manifest.json").exists())
        self.assertTrue((renders / "scores.csv").exists())
        self.assertFalse((renders / "zero_export").exists())
        manifest = json.loads((renders / "render_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["files"][0]["post_path"], "clean")

    def test_separate_and_restore_steps_with_mocks(self):
        # Single file: create acapella and instrumental.
        audio_in = make_wav(self.out / "demo.wav")
        wf_ac = workflows.BUILTIN_WORKFLOWS["single-acapella"]
        with mock.patch.object(separation, "separate_with_audio_separator", side_effect=fake_sep_two_stem) as m:
            summary = workflows.run_workflow(wf_ac, audio_in, self.out / "ac_out", log=lambda m: None)
        self.assertEqual(summary["failures"], 0)
        self.assertTrue((self.out / "ac_out" / "demo_acapella.wav").exists())
        self.assertEqual(m.call_args.kwargs.get("model"), "UVR_MDXNET_KARA_2.onnx")

        wf_inst = workflows.BUILTIN_WORKFLOWS["single-instrumental"]
        with mock.patch.object(separation, "separate_with_audio_separator", side_effect=fake_sep_two_stem):
            summary = workflows.run_workflow(wf_inst, audio_in, self.out / "inst_out", log=lambda m: None)
        self.assertEqual(summary["failures"], 0)
        self.assertTrue((self.out / "inst_out" / "demo_instrumental.wav").exists())

        # Full stem separation + restore stems root.
        wf_full = workflows.BUILTIN_WORKFLOWS["single-song-separate-restore"]
        with mock.patch.object(separation, "separate_with_audio_separator", side_effect=fake_sep_four_stem):
            with mock.patch.object(restoration, "restore_stems_root", return_value={
                "songs": {"demo": {"restored_stems": ["vocals"], "model": "fake"}}}) as rs:
                out = self.out / "full_restore"
                summary = workflows.run_workflow(wf_full, audio_in, out, log=lambda m: None)
        self.assertEqual(summary["failures"], 0, summary)
        stems_dir = out / "stems" / "demo"
        for name in ("vocals.wav", "drums.wav", "bass.wav", "other.wav"):
            self.assertTrue((stems_dir / name).exists(), name)
        self.assertEqual(rs.call_args.kwargs.get("preset"), "dereverb")
        self.assertEqual(rs.call_args.kwargs.get("stems"), "vocals")
        # Restored root artifact is recorded even though the real model is mocked.
        art = summary["runs"][0]["artifacts"]
        self.assertIn("restored_root", art)
        self.assertTrue(art["restored_root"].endswith("restored"))

        # File-mode restore on an isolated vocal file.
        wf_rest = workflows.BUILTIN_WORKFLOWS["single-restore-vocal"]
        def fake_restore_audio(src, dst, **kwargs):
            sf.write(str(dst), np.zeros(100, dtype=np.float32), SR)
            return {"output": str(dst), "model": "fake", "target_stem": "dry", "preset": kwargs.get("preset", "")}
        with mock.patch.object(restoration, "restore_audio", side_effect=fake_restore_audio) as ra:
            summary = workflows.run_workflow(wf_rest, audio_in, self.out / "rest_out", log=lambda m: None)
        self.assertEqual(summary["failures"], 0, summary)
        self.assertTrue((self.out / "rest_out" / "demo_restored.wav").exists())
        self.assertEqual(ra.call_args.kwargs.get("preset"), "dereverb")

    def test_batch_acapellas_audio_folder_with_mock(self):
        folder = self.out / "songs"
        folder.mkdir()
        make_wav(folder / "one.wav")
        make_wav(folder / "two.wav")
        with mock.patch.object(separation, "separate_with_audio_separator", side_effect=fake_sep_two_stem):
            summary = workflows.run_workflow(workflows.BUILTIN_WORKFLOWS["batch-acapellas"],
                                             folder, self.out / "batch_ac", log=lambda m: None)
        self.assertEqual(summary["failures"], 0)
        self.assertEqual(len(summary["runs"]), 2)
        for name in ("one", "two"):
            self.assertTrue((self.out / "batch_ac" / name / f"{name}_acapella.wav").exists())

    def test_restore_stems_root_from_input_kind(self):
        # batch-restore-vocals takes a stems_root input directly and runs restore_stems_root.
        def fake_restore_root(root, output_dir=None, **kwargs):
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
            (output_dir / "restoration_manifest.json").write_text("{}", encoding="utf-8")
            return {"songs": {"Tester - Alpha": {"restored_stems": ["vocals"], "model": "fake"}}}
        with mock.patch.object(restoration, "restore_stems_root", side_effect=fake_restore_root) as rs:
            summary = workflows.run_workflow(workflows.BUILTIN_WORKFLOWS["batch-restore-vocals"],
                                             self.root, self.out / "rest_batch", log=lambda m: None)
        self.assertEqual(summary["failures"], 0)
        self.assertTrue((self.out / "rest_batch" / "restored" / "restoration_manifest.json").exists())
        self.assertEqual(rs.call_args.kwargs.get("stems"), "vocals")

    def test_reframes_input_kind_errors_and_dry_run(self):
        with self.assertRaises(workflows.WorkflowError):
            workflows.run_workflow(workflows.BUILTIN_WORKFLOWS["batch-mashup-clean"],
                                   self.out / "missing", self.out / "x")
        with self.assertRaises(workflows.WorkflowError):
            workflows.run_workflow(workflows.BUILTIN_WORKFLOWS["single-acapella"],
                                   self.root, self.out / "x")
        audio_in = make_wav(self.out / "dry.wav")
        summary = workflows.run_workflow(workflows.BUILTIN_WORKFLOWS["single-acapella"],
                                         audio_in, self.out / "dry_out", log=lambda m: None, dry_run=True)
        self.assertTrue(summary["dry_run"])
        self.assertEqual(summary["runs"][0]["planned_steps"][0]["type"], "create_acapella")
        self.assertFalse((self.out / "dry_out" / "dry_acapella.wav").exists())

    def test_cli_list_show_export_validate_steps(self):
        rc, out, err = _run_cli(["list", "--json"])
        self.assertEqual(rc, 0, err)
        items = json.loads(out)
        self.assertTrue(items)
        self.assertIn("batch-mashup-clean", {x["id"] for x in items})
        rc, out, err = _run_cli(["list", "--category", "Single File Process", "--subcategory", "Acapella"])
        self.assertEqual(rc, 0)
        self.assertIn("single-acapella", out)
        rc, out, err = _run_cli(["show", "single-acapella", "--json"])
        self.assertEqual(rc, 0)
        wf = json.loads(out)
        self.assertEqual(wf["steps"][0]["type"], "create_acapella")
        rc, out, err = _run_cli(["steps", "--json"])
        self.assertEqual(rc, 0)
        self.assertIn("restore_stem", json.loads(out))
        export_path = self.out / "exported.json"
        rc, out, err = _run_cli(["export", "batch-analyze", "--out", str(export_path)])
        self.assertEqual(rc, 0, err)
        self.assertTrue(export_path.exists())
        rc, out, err = _run_cli(["validate", str(export_path)])
        self.assertEqual(rc, 0, err)
        bad = self.out / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        rc, out, err = _run_cli(["validate", str(bad)])
        self.assertEqual(rc, 2)
        rc, out, err = _run_cli(["run", "batch-analyze", "--input", str(self.out / "missing"),
                                 "--output-dir", str(self.out / "x")])
        self.assertEqual(rc, 2)
        audio_in = make_wav(self.out / "drycli.wav")
        rc, out, err = _run_cli(["run", "single-acapella", "--input", str(audio_in),
                                 "--output-dir", str(self.out / "drycli_out"), "--dry-run"])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("dry run", out)
        self.assertIn("create_acapella", out)


if __name__ == "__main__":
    unittest.main()
