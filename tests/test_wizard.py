import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(TESTS))
import cli
import config as cfgmod
import test_engine as te
import wizard


def scripted(answers, out):
    it = iter(answers)

    def _input(prompt=""):
        out.append(f"PROMPT: {prompt}")
        try:
            return next(it)
        except StopIteration:
            raise EOFError

    return _input


class TestWizardHelpers(unittest.TestCase):
    def test_prompter_yes_no_retry_and_default(self):
        out = []
        answers = ["maybe", "", "n", "y", "no"]
        p = wizard.Prompter(scripted(answers, out), out.append)
        self.assertTrue(p.yes_no("Continue?", default=True, explain="default is yes"))
        self.assertFalse(p.yes_no("Enable?", default=True))
        self.assertTrue(p.yes_no("Run?", default=False))
        self.assertFalse(p.yes_no("Again?", default=True))
        text = "\n".join(out)
        self.assertIn("default is yes", text)
        self.assertIn("Invalid: answer yes or no", text)
        self.assertIn("[Y/n]", text)
        self.assertIn("[y/N]", text)

    def test_prompter_choice_number_path_and_optional_text(self):
        out = []
        existing = Path(tempfile.gettempdir())
        answers = ["9", "2", "-1", "abc", "3.5", str(existing / "nope_missing_xyz"), str(existing), ""]
        p = wizard.Prompter(scripted(answers, out), out.append)
        choice = p.choice("Pick", [("a", "Option A", "desc A"), ("b", "Option B", "desc B")],
                          default="a", explain="choice explanation")
        self.assertEqual(choice, "b")
        num = p.number("Amount", 1.0, 0, 10, float, explain="between 0 and 10")
        self.assertAlmostEqual(num, 3.5)
        path = p.path("Folder", must_exist=True, explain="must exist")
        self.assertEqual(path, existing)
        self.assertEqual(p.text("Optional preset", default=""), "")
        text = "\n".join(out)
        for needle in ("choice explanation", "1) Option A: desc A", "2) Option B: desc B",
                       "Invalid: choose", "Invalid: must be >= 0", "Invalid: enter a number",
                       "Invalid: not found:", "must exist"):
            self.assertIn(needle, text)

    def test_prompter_number_int_and_bounds(self):
        out = []
        answers = ["0", "101", "5"]
        p = wizard.Prompter(scripted(answers, out), out.append)
        v = p.number("Top", 3, 1, 100, int)
        self.assertEqual(v, 5)
        self.assertIn("Invalid: must be >= 1", "\n".join(out))
        self.assertIn("Invalid: must be <= 100", "\n".join(out))


class TestWizardFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")
        self.root = self.base / "stems"
        te.make_song(self.root, "Tester - Alpha", 120, [(1.0, 3.0), (5.0, 7.0)],
                     [60, 64, 67, 72], [36, 43, 36, 43], [48, 52, 55])
        te.make_song(self.root, "Tester - Beta", 120, [(1.5, 3.5), (6.0, 8.0)],
                     [67, 71, 74, 79], [43, 38, 43, 38], [43, 47, 50])

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self.old_env
        self.tmp.cleanup()

    def test_default_walkthrough_end_to_end(self):
        out = []
        answers = ["", "", str(self.root), "", "", "", "", "", ""]
        rc = wizard.run_wizard(scripted(answers, out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-2000:])
        render_dir = self.root.parent / "renders"
        wavs = list(render_dir.glob("*.wav"))
        self.assertTrue(wavs, text[-1000:])
        self.assertTrue(all(p.name.endswith("_CLEAN.wav") for p in wavs), [p.name for p in wavs])
        self.assertTrue((render_dir / "render_manifest.json").exists())
        self.assertTrue((render_dir / "scores.csv").exists())
        self.assertTrue((render_dir / "zero_export" / "zero.db").exists())
        self.assertTrue((render_dir / "zero_export" / "manifest.json").exists())
        self.assertIn("What do you want to do?", text)
        self.assertIn("Full walkthrough", text)
        self.assertIn("Tape saturation is off by default", text)
        self.assertIn("It is separate from saturation", text)
        self.assertIn("Post-mix paths: clean writes _CLEAN.wav with no tape distortion", text)
        self.assertIn("Post-mix path: clean (no saturation)", text)
        self.assertIn("Summary:", text)
        self.assertIn("Done. Outputs:", text)

    def test_custom_walkthrough_saturation_and_no_zero(self):
        out = []
        custom_render = self.base / "custom_renders"
        answers = [
            "",                   # full walkthrough
            "1",                  # stems mode
            str(self.root),
            "n",                  # skip analysis
            "n",                  # no restoration
            "n",                  # not recommended defaults
            "10",                 # max stretch
            "3",                  # duck db
            "",                   # stem mode default vocal_on_inst
            "n",                  # no bar warp
            "1",                  # top 1
            str(custom_render),   # render dir
            "saturation",         # post path
            "warm_cassette",      # saturation variant
            "n",                  # no zero export
            "y",                  # save csv
            "y",                  # run
        ]
        rc = wizard.run_wizard(scripted(answers, out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-2000:])
        wavs = list(custom_render.glob("*.wav"))
        self.assertTrue(wavs)
        self.assertTrue(any("_SATURATION_warm_cassette.wav" in p.name for p in wavs), [p.name for p in wavs])
        self.assertFalse((custom_render / "zero_export").exists())
        self.assertTrue((custom_render / "scores.csv").exists())
        manifest = json.loads((custom_render / "render_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["files"][0]["post_path"], "saturation")
        self.assertIn("Post-mix path: warm_cassette", text)
        self.assertIn("Drift DJ Zero export: no", text)

    def test_restore_branch_builds_args_with_mock(self):
        out, calls = [], []

        def fake_run(args):
            calls.append(list(args))
            return 0

        answers = [
            "",                  # full walkthrough
            "stems", str(self.root),
            "n",                 # skip analysis
            "y",                 # run restoration
            "dereverb_light",    # preset
            "vocals",            # stems
            "",                  # default restored root
            "",                  # use restored root for scoring
            "",                  # recommended defaults
            "n",                 # cancel before score
        ]
        with mock.patch.object(wizard, "run_command", side_effect=fake_run):
            rc = wizard.run_wizard(scripted(answers, out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-1500:])
        self.assertEqual(len(calls), 1, calls)
        restore_args = calls[0]
        self.assertEqual(restore_args[:2], ["restore", str(self.root)])
        self.assertIn("--preset", restore_args)
        self.assertEqual(restore_args[restore_args.index("--preset") + 1], "dereverb_light")
        self.assertEqual(restore_args[restore_args.index("--stems") + 1], "vocals")
        self.assertTrue(restore_args[restore_args.index("--output-dir") + 1].endswith("stems_RESTORED"))
        self.assertIn("Restored root:", text)
        self.assertIn("Cancelled.", text)

    def test_separate_branch_demucs_args_with_mock(self):
        out, calls = [], []
        audio_in = self.base / "song.mp3"
        audio_in.write_bytes(b"")
        def fake_run(args):
            calls.append(list(args))
            return 0
        answers = [
            "",                  # full walkthrough
            "separate",
            str(audio_in),
            "demucs",
            "",                  # default output dir
            "htdemucs",          # demucs model
            "",                  # current interpreter
            "n",                 # skip analysis
            "n",                 # no restoration
            "",                  # recommended defaults
            "n",                 # cancel before score
        ]
        with mock.patch.object(wizard, "run_command", side_effect=fake_run):
            rc = wizard.run_wizard(scripted(answers, out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-1500:])
        self.assertEqual(len(calls), 1, calls)
        args = calls[0]
        self.assertEqual(args[:2], ["separate", str(audio_in)])
        self.assertEqual(args[args.index("--backend") + 1], "demucs")
        self.assertEqual(args[args.index("--model") + 1], "htdemucs")
        self.assertIn("Stem isolation backend", text)
        self.assertIn("audio-separator", text)

    def test_eof_and_cancel(self):
        out = []
        rc = wizard.run_wizard(scripted([], out), out.append)
        self.assertEqual(rc, 130)
        self.assertIn("wizard cancelled", "\n".join(out))

        out2 = []
        answers = ["", "stems", str(self.root), "n", "n", "", "n"]
        with mock.patch.object(wizard, "run_command", side_effect=AssertionError("must not run")):
            rc2 = wizard.run_wizard(scripted(answers, out2), out2.append)
        self.assertEqual(rc2, 0)
        self.assertIn("Cancelled.", "\n".join(out2))

    def test_task_analyze_only(self):
        out, calls = [], []
        with mock.patch.object(wizard, "run_command", side_effect=lambda a: (calls.append(list(a)), 0)[1]):
            rc = wizard.run_wizard(scripted(["analyze", str(self.root), "", ""], out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-1200:])
        self.assertEqual(calls, [["analyze", str(self.root), "--no-db", "--write-sidecars"]])
        self.assertIn("Done. Sidecars", text)
        self.assertNotIn("Step: Score and render", text)

    def test_task_separate_only(self):
        out, calls = [], []
        audio_in = self.base / "song.mp3"
        audio_in.write_bytes(b"")
        with mock.patch.object(wizard, "run_command", side_effect=lambda a: (calls.append(list(a)), 0)[1]):
            rc = wizard.run_wizard(scripted(["separate", str(audio_in), "", "", "", "", ""], out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-1200:])
        self.assertEqual(len(calls), 1)
        args = calls[0]
        self.assertEqual(args[:2], ["separate", str(audio_in)])
        self.assertEqual(args[args.index("--backend") + 1], "audio-separator")
        self.assertEqual(args[args.index("--model") + 1], "htdemucs.yaml")
        self.assertIn("Done. Stems root:", text)

    def test_task_restore_only_with_analyze_followup(self):
        out, calls = [], []
        with mock.patch.object(wizard, "run_command", side_effect=lambda a: (calls.append(list(a)), 0)[1]):
            rc = wizard.run_wizard(
                scripted(["restore", str(self.root), "", "", "", "", "", ""], out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-1200:])
        self.assertEqual(len(calls), 2, calls)
        self.assertEqual(calls[0][:2], ["restore", str(self.root)])
        self.assertEqual(calls[0][calls[0].index("--preset") + 1], "dereverb")
        self.assertEqual(calls[0][calls[0].index("--stems") + 1], "vocals")
        restored_root = calls[0][calls[0].index("--output-dir") + 1]
        self.assertTrue(restored_root.endswith("stems_RESTORED"))
        self.assertEqual(calls[1], ["analyze", restored_root, "--no-db", "--write-sidecars"])
        self.assertIn("Restored root:", text)
        self.assertIn("Analyze the restored root now?", text)

    def test_task_score_only(self):
        out, calls = [], []
        with mock.patch.object(wizard, "run_command", side_effect=lambda a: (calls.append(list(a)), 0)[1]):
            rc = wizard.run_wizard(scripted(["score", str(self.root), "", "", ""], out), out.append)
        text = "\n".join(out)
        self.assertEqual(rc, 0, text[-1200:])
        self.assertEqual(len(calls), 1)
        args = calls[0]
        self.assertEqual(args[:2], ["score", str(self.root)])
        self.assertEqual(args[args.index("--variant") + 1], "clean")
        self.assertIn("--zero-export-dir", args)
        self.assertNotEqual(args[args.index("--max-stretch-pct") + 1], None)
        self.assertIn("Done. Outputs:", text)

    def test_cli_registration_and_help(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["wizard", "--help"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("Question-based walkthrough", out.getvalue())
        out2 = io.StringIO()
        with redirect_stdout(out2):
            rc2 = cli.main(["--help"])
        self.assertEqual(rc2, 0)
        self.assertIn("wizard", out2.getvalue())


if __name__ == "__main__":
    unittest.main()
