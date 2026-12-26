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
import doctor
import restoration
import separation
import stem_bounce
import workflows

SR = 22050
SECONDS = 0.5
FREQS = {"vocals": 330.0, "drums": 90.0, "bass": 55.0, "other": 220.0, "no_vocals": 150.0}


def tone(freq, seconds=SECONDS, sr=SR, amp=0.1):
    t = np.arange(int(seconds * sr), dtype=np.float32) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def make_song(folder: Path, stems=("vocals", "drums", "bass", "other")) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for k in stems:
        sf.write(str(folder / f"{k}.wav"), tone(FREQS[k]), SR)
    return folder


def fake_sep(input_path, out_dir, model=None, preset=None, model_dir=None,
             output_format="wav", separator_factory=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    for k in ("vocals", "drums", "bass", "other"):
        p = out_dir / f"{k}.wav"
        sf.write(str(p), tone(FREQS[k]), SR)
        files[k] = str(p)
    return {"files": files, "backend": "audio-separator", "model": model,
            "preset": preset or "", "model_dir": model_dir, "format": output_format}


def _run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            rc = cli.main(argv)
        except SystemExit as e:
            rc = int(e.code or 0)
    return rc, out.getvalue(), err.getvalue()


class TestStemBounce(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")
        self.song = make_song(self.base / "Tester - Alpha")

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self._old_env
        self._tmp.cleanup()

    def test_discover_and_selectable_stems(self):
        found = stem_bounce.discover_stems(self.song)
        self.assertEqual(list(found), ["vocals", "drums", "bass", "other"])
        self.assertEqual(stem_bounce.list_selectable_stems(self.song),
                         ["vocals", "drums", "bass", "other"])
        no_vocals = make_song(self.base / "Tester - Beta", stems=("vocals", "no_vocals"))
        self.assertEqual(stem_bounce.list_selectable_stems(no_vocals), ["vocals", "no_vocals"])
        audio = self.base / "full.mp3"
        sf.write(str(audio), tone(200.0), SR)
        self.assertEqual(stem_bounce.list_selectable_stems(audio), ["vocals", "drums", "bass", "other"])
        empty = self.base / "empty"
        empty.mkdir()
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.list_selectable_stems(empty)
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.list_selectable_stems(self.base / "missing.wav")

    def test_requested_stem_validation(self):
        self.assertEqual(stem_bounce.normalize_requested_stems(None), ["all"])
        self.assertEqual(stem_bounce.normalize_requested_stems("vocals, drums,vocals"),
                         ["vocals", "drums"])
        self.assertEqual(stem_bounce.normalize_requested_stems(["bass", "other"]), ["bass", "other"])
        for bad in ("", [], "nope", ["vocals", "nope"], "all,vocals"):
            with self.assertRaises(stem_bounce.BounceError, msg=repr(bad)):
                stem_bounce.normalize_requested_stems(bad)

    def test_per_stem_effect_validation(self):
        requested, heal_map, sat_map = stem_bounce.validate_effects(
            "vocals,drums", {"vocals": "dereverb", "drums": "none"},
            "drums=warm_cassette,vocals=clean")
        self.assertEqual(requested, ["vocals", "drums"])
        self.assertEqual(heal_map, {"vocals": "dereverb"})
        self.assertEqual(sat_map, {"drums": "warm_cassette"})
        self.assertEqual(stem_bounce.parse_stem_map({"bass": "none", "drums": "warm_cassette"}, "saturation"),
                         {"drums": "warm_cassette"})
        # Both post paths default off.
        self.assertEqual(stem_bounce.validate_effects("all", "", ""), (["all"], {}, {}))
        # Healing and saturation cannot be combined on one stem.
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.validate_effects("vocals", "vocals=dereverb", "vocals=warm_cassette")
        # Effects on unselected stems are rejected.
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.validate_effects("vocals", "drums=dereverb", "")
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.validate_effects("vocals", "", "drums=warm_cassette")
        # Unknown and malformed entries are rejected.
        for kind, bad in (("heal", "vocals"), ("heal", "vocals=not_a_preset"),
                          ("heal", "nope=dereverb"), ("heal", "vocals=none,vocals=dereverb"),
                          ("saturation", "vocals=clean,x"), ("saturation", "vocals=not_a_variant")):
            with self.assertRaises(stem_bounce.BounceError, msg=f"{kind}:{bad}"):
                stem_bounce.parse_stem_map(bad, kind)

    def test_bounce_selected_stems_sums_and_writes_manifest(self):
        out = self.base / "out"
        rec = stem_bounce.bounce_song(
            self.song, out, stems=["vocals", "drums"], fmt="wav", output_name="My Mix")
        dest = Path(rec["output"])
        self.assertEqual(dest.name, "My Mix_MIXDOWN.wav")
        self.assertTrue(dest.exists() and dest.stat().st_size > 0)
        self.assertEqual(rec["selected_stems"], ["vocals", "drums"])
        self.assertEqual(rec["format"], "wav")
        self.assertEqual(rec["post_paths"], ["clean"])
        self.assertFalse(rec["separated"])
        self.assertEqual([s["stem"] for s in rec["stems"]], ["vocals", "drums"])
        self.assertTrue(all(s["heal"] is None and s["saturation"] is None for s in rec["stems"]))
        # The output matches the peak-normalised sum of the two selected stems.
        v, sr1 = sf.read(str(self.song / "vocals.wav"), dtype="float32")
        d, sr2 = sf.read(str(self.song / "drums.wav"), dtype="float32")
        got, sr3 = sf.read(str(dest), dtype="float32")
        self.assertEqual((sr1, sr2, sr3), (SR, SR, SR))
        expected = v + d
        expected = expected * (0.98 / float(np.max(np.abs(expected))))
        self.assertEqual(len(got), len(expected))
        np.testing.assert_allclose(got, expected, atol=2e-3)
        manifest = stem_bounce.write_mixdown_manifest([rec], out)
        self.assertEqual(manifest.name, "mixdown_manifest.json")
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(payload["format"], "wav")
        self.assertEqual(payload["post_paths"], ["clean"])
        self.assertEqual(payload["records"][0]["output"], str(dest))
        # Requesting a stem that is not in the folder fails clearly.
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.bounce_song(self.song, out, stems=["no_vocals"])
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.bounce_song(self.song, out, fmt="ogg")

    def test_heal_and_saturation_are_separate_opt_in_per_stem(self):
        out = self.base / "out_fx"

        def fake_restore(src, dst, **kwargs):
            y, sr = sf.read(str(src), dtype="float32")
            sf.write(str(dst), (y * 0.25).astype(np.float32), sr)
            return {"output": str(dst), "model": "fake-restoration",
                    "target_stem": "noreverb", "preset": kwargs.get("preset", "")}

        with mock.patch.object(restoration, "restore_audio", side_effect=fake_restore) as m:
            rec = stem_bounce.bounce_song(
                self.song, out, stems=["vocals", "drums"], fmt="wav",
                heal={"vocals": "dereverb"}, saturation={"drums": "warm_cassette"})
        self.assertEqual(m.call_count, 1)
        self.assertEqual(m.call_args.kwargs.get("preset"), "dereverb")
        by = {s["stem"]: s for s in rec["stems"]}
        self.assertEqual(by["vocals"]["post_path"], "restoration")
        self.assertEqual(by["vocals"]["heal"], "dereverb")
        self.assertIsNone(by["vocals"]["saturation"])
        self.assertEqual(by["vocals"]["heal_model"], "fake-restoration")
        self.assertEqual(by["drums"]["post_path"], "saturation")
        self.assertEqual(by["drums"]["saturation"], "warm_cassette")
        self.assertIsNone(by["drums"]["heal"])
        self.assertEqual(rec["post_paths"], ["restoration", "saturation"])
        self.assertTrue(Path(rec["output"]).exists())
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.bounce_song(self.song, out, stems=["vocals"],
                                    heal={"vocals": "dereverb"},
                                    saturation={"vocals": "warm_cassette"})
        # Default stays clean with no restoration call.
        with mock.patch.object(restoration, "restore_audio") as m2:
            rec_clean = stem_bounce.bounce_song(self.song, out, stems=["vocals", "drums"])
        self.assertEqual(m2.call_count, 0)
        self.assertEqual(rec_clean["post_paths"], ["clean"])
        self.assertEqual(rec_clean["stems"][0]["heal"], None)
        self.assertEqual(rec_clean["stems"][0]["saturation"], None)

    def test_export_formats(self):
        ffmpeg = doctor.find_ffmpeg()
        for fmt, ext in (("wav", ".wav"), ("flac", ".flac"), ("mp3", ".mp3"), ("aac", ".m4a")):
            if fmt == "aac" and not ffmpeg:
                continue
            if fmt == "mp3" and "MP3" not in sf.available_formats() and not ffmpeg:
                continue
            with self.subTest(fmt=fmt):
                out = self.base / f"out_{fmt}"
                rec = stem_bounce.bounce_song(self.song, out, stems=["vocals", "bass"], fmt=fmt)
                dest = Path(rec["output"])
                self.assertEqual(dest.suffix, ext)
                self.assertTrue(dest.exists() and dest.stat().st_size > 0)
                self.assertEqual(rec["format"], fmt)
                if fmt in ("wav", "flac", "mp3"):
                    try:
                        info = sf.info(str(dest))
                    except Exception:
                        self.assertEqual(fmt, "mp3")
                        raw = dest.read_bytes()[:4]
                        self.assertTrue(raw.startswith(b"ID3") or (raw[0] == 0xFF and (raw[1] & 0xE0) == 0xE0))
                    else:
                        self.assertEqual(info.format, fmt.upper())
                        self.assertEqual(info.samplerate, SR)
                else:
                    raw = dest.read_bytes()[:12]
                    self.assertEqual(raw[4:8], b"ftyp")
                    r = subprocess.run([ffmpeg, "-v", "error", "-i", str(dest), "-f", "null", "-"],
                                       capture_output=True, text=True, timeout=60)
                    self.assertEqual(r.returncode, 0, r.stderr)

    def test_bounce_full_song_separates_first_with_mock(self):
        full = self.base / "full_song.wav"
        sf.write(str(full), tone(200.0), SR)
        out = self.base / "out_sep"
        with mock.patch.object(separation, "separate_with_audio_separator",
                               side_effect=fake_sep) as m:
            rec = stem_bounce.bounce_song(
                full, out, stems=["vocals", "other"], fmt="wav", model="my_model.yaml",
                preset="", model_dir=None)
        self.assertTrue(rec["separated"])
        self.assertEqual(rec["separation_model"], "my_model.yaml")
        self.assertEqual(m.call_count, 1)
        sep_dir = Path(rec["separated_dir"])
        self.assertTrue((sep_dir / "vocals.wav").exists())
        self.assertTrue((sep_dir / "separation.json").exists())
        self.assertTrue((out / "full_song_MIXDOWN.wav").exists())
        self.assertEqual(m.call_args.kwargs.get("model"), "my_model.yaml")
        data = json.loads((sep_dir / "separation.json").read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "my_model.yaml")
        # The separated stems are summed, not the full song.
        v, _ = sf.read(str(sep_dir / "vocals.wav"), dtype="float32")
        o, _ = sf.read(str(sep_dir / "other.wav"), dtype="float32")
        got, _ = sf.read(rec["output"], dtype="float32")
        expected = v + o
        expected = expected * (0.98 / float(np.max(np.abs(expected))))
        np.testing.assert_allclose(got, expected, atol=2e-3)

    def test_bounce_root_batch(self):
        root = self.base / "stems_root"
        make_song(root / "Artist - One")
        make_song(root / "Artist - Two", stems=("vocals", "no_vocals"))
        out = self.base / "out_root"
        records = stem_bounce.bounce_root(root, out, stems="all", fmt="wav")
        self.assertEqual(len(records), 2)
        names = sorted(Path(r["output"]).name for r in records)
        self.assertEqual(names, ["Artist - One_MIXDOWN.wav", "Artist - Two_MIXDOWN.wav"])
        self.assertTrue((out / "Artist - One" / "Artist - One_MIXDOWN.wav").exists())
        self.assertTrue((out / "Artist - Two" / "Artist - Two_MIXDOWN.wav").exists())
        manifest = stem_bounce.write_mixdown_manifest(records, out)
        self.assertEqual(len(json.loads(manifest.read_text(encoding="utf-8"))["records"]), 2)
        # A root that is itself a single song folder bounces once into a named subfolder.
        one_out = self.base / "out_one"
        one = stem_bounce.bounce_root(self.song, one_out, stems="vocals")
        self.assertEqual(len(one), 1)
        self.assertTrue((one_out / "Tester - Alpha" / "Tester - Alpha_MIXDOWN.wav").exists())
        with self.assertRaises(stem_bounce.BounceError):
            stem_bounce.bounce_root(self.base / "empty_root", out)

    def test_cli_bounce_command(self):
        out = self.base / "cli_out"
        rc, stdout, stderr = _run_cli([
            "bounce", str(self.song), "--output-dir", str(out), "--stems", "vocals,bass",
            "--saturation", "bass=warm_cassette", "--format", "wav",
        ])
        self.assertEqual(rc, 0, stdout + stderr)
        self.assertIn("bounced", stdout)
        self.assertIn("Tester - Alpha_MIXDOWN.wav", stdout)
        manifest = out / "mixdown_manifest.json"
        self.assertTrue(manifest.exists())
        rec = json.loads(manifest.read_text(encoding="utf-8"))["records"][0]
        self.assertEqual(rec["selected_stems"], ["vocals", "bass"])
        self.assertEqual(rec["post_paths"], ["clean", "saturation"])
        rc, stdout, stderr = _run_cli([
            "bounce", str(self.song), "--output-dir", str(out),
            "--heal", "vocals=dereverb", "--saturation", "vocals=warm_cassette",
        ])
        self.assertEqual(rc, 2)
        self.assertIn("cannot use healing and saturation together", stderr)
        rc, stdout, stderr = _run_cli(["bounce", str(self.base / "missing"), "--output-dir", str(out)])
        self.assertEqual(rc, 2)
        self.assertIn("input not found", stderr)
        rc, stdout, stderr = _run_cli(["bounce", "--help"])
        self.assertEqual(rc, 0)
        self.assertIn("Bounce selected stems", stdout)


class TestBounceWorkflows(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self._old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(self.base / "config.json")
        self.root = self.base / "stems_root"
        make_song(self.root / "Tester - Alpha")
        make_song(self.root / "Tester - Beta")

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self._old_env
        self._tmp.cleanup()

    def test_presets_and_validation(self):
        ids = {w["id"] for w in workflows.list_workflows()}
        for expected in ("single-stem-mixdown", "batch-stem-mixdowns", "batch-stems-mixdowns"):
            self.assertIn(expected, ids)
        self.assertIn("bounce_stems", workflows.STEP_TYPES)
        for wid in ("single-stem-mixdown", "batch-stem-mixdowns", "batch-stems-mixdowns"):
            wf = workflows.get_workflow(wid)
            self.assertEqual(wf["steps"][0]["type"], "bounce_stems")
            self.assertEqual(wf["steps"][0]["params"]["stems"], ["all"])
            self.assertEqual(wf["steps"][0]["params"]["saturation"], "")
        self.assertEqual(workflows.get_workflow("batch-stems-mixdowns")["subcategory"], "Mashup")
        self.assertTrue(workflows.get_workflow("batch-stem-mixdowns")["batch"])
        wf = workflows.get_workflow("single-stem-mixdown")
        wf2 = workflows.apply_overrides(wf, [
            "bounce.stems=vocals,drums", "bounce.format=aac",
            "bounce.heal=vocals=dereverb", "bounce.saturation=drums=warm_cassette",
        ])
        params = wf2["steps"][0]["params"]
        self.assertEqual(params["stems"], ["vocals", "drums"])
        self.assertEqual(params["format"], "aac")
        self.assertEqual(params["heal"], "vocals=dereverb")
        self.assertEqual(params["saturation"], "drums=warm_cassette")
        # Effects on unselected stems are rejected during validation.
        with self.assertRaises(workflows.WorkflowError):
            workflows.apply_overrides(wf, ["bounce.stems=vocals", "bounce.heal=drums=dereverb"])
        with self.assertRaises(workflows.WorkflowError):
            workflows.apply_overrides(wf, ["bounce.stems=vocals", "bounce.saturation=drums=warm_cassette"])
        for bad in ("bounce.stems=", "bounce.stems=vocals,nope", "bounce.stems=all,vocals",
                    "bounce.format=ogg", "bounce.saturation=warm_cassette", "bounce.nope=1"):
            with self.assertRaises(workflows.WorkflowError, msg=bad):
                workflows.apply_overrides(wf, [bad])
        with self.assertRaises(workflows.WorkflowError):
            workflows.normalize_workflow({"steps": [{
                "id": "b", "type": "bounce_stems",
                "params": {"stems": ["vocals"], "heal": "vocals=dereverb",
                           "saturation": "vocals=warm_cassette"}}]})

    def test_stems_root_workflow_runs_batch(self):
        out = self.base / "wf_root"
        summary = workflows.run_workflow(
            "batch-stems-mixdowns", self.root, out, log=lambda m: None,
            overrides=["bounce.stems=vocals,drums", "bounce.format=mp3",
                       "bounce.saturation=drums=warm_cassette"])
        self.assertEqual(summary["failures"], 0, summary)
        self.assertEqual(len(summary["runs"]), 1)
        art = summary["runs"][0]["artifacts"]
        self.assertTrue(Path(art["mixdown_manifest"]).exists())
        payload = json.loads(Path(art["mixdown_manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(payload["format"], "mp3")
        self.assertEqual(len(payload["records"]), 2)
        names = sorted(Path(r["output"]).name for r in payload["records"])
        self.assertEqual(names, ["Tester - Alpha_MIXDOWN.mp3", "Tester - Beta_MIXDOWN.mp3"])
        for r in payload["records"]:
            self.assertEqual(r["selected_stems"], ["vocals", "drums"])
            self.assertEqual(r["post_paths"], ["clean", "saturation"])
            self.assertTrue(Path(r["output"]).exists())
        # A single stems folder given to the same stems_root workflow bounces inside a named folder.
        out2 = self.base / "wf_root_single"
        summary2 = workflows.run_workflow("batch-stems-mixdowns", self.root / "Tester - Alpha",
                                           out2, log=lambda m: None)
        self.assertEqual(summary2["failures"], 0, summary2)
        self.assertTrue((out2 / "mixdowns" / "Tester - Alpha" /
                         "Tester - Alpha_MIXDOWN.wav").exists())

    def test_audio_workflow_separates_then_bounces(self):
        audio_in = self.base / "demo.wav"
        sf.write(str(audio_in), tone(200.0), SR)
        out = self.base / "wf_audio"
        with mock.patch.object(separation, "separate_with_audio_separator",
                               side_effect=fake_sep) as m:
            summary = workflows.run_workflow(
                "single-stem-mixdown", audio_in, out, log=lambda m: None,
                overrides=["bounce.stems=vocals,other", "bounce.format=flac"])
        self.assertEqual(summary["failures"], 0, summary)
        self.assertEqual(m.call_count, 1)
        art = summary["runs"][0]["artifacts"]
        self.assertTrue((out / "demo_MIXDOWN.flac").exists())
        self.assertTrue((Path(art["separated_dir"]) / "vocals.wav").exists())
        self.assertEqual(Path(art["mixdown"]).name, "demo_MIXDOWN.flac")
        payload = json.loads(Path(art["mixdown_manifest"]).read_text(encoding="utf-8"))
        self.assertEqual(payload["records"][0]["selected_stems"], ["vocals", "other"])
        self.assertEqual(payload["records"][0]["post_paths"], ["clean"])
        # Dry run plans the step without separating or writing audio.
        dry_out = self.base / "wf_dry"
        with mock.patch.object(separation, "separate_with_audio_separator") as m2:
            dry = workflows.run_workflow("single-stem-mixdown", audio_in, dry_out,
                                         log=lambda m: None, dry_run=True)
        self.assertEqual(m2.call_count, 0)
        self.assertEqual(dry["runs"][0]["planned_steps"][0]["type"], "bounce_stems")
        self.assertEqual(list(dry_out.iterdir()), [])

    def test_batch_audio_workflow_per_file(self):
        folder = self.base / "songs"
        folder.mkdir()
        for name in ("one", "two"):
            sf.write(str(folder / f"{name}.wav"), tone(200.0), SR)
        out = self.base / "wf_batch_audio"
        with mock.patch.object(separation, "separate_with_audio_separator",
                               side_effect=fake_sep) as m:
            summary = workflows.run_workflow("batch-stem-mixdowns", folder, out,
                                             log=lambda m: None)
        self.assertEqual(summary["failures"], 0, summary)
        self.assertEqual(m.call_count, 2)
        for name in ("one", "two"):
            self.assertTrue((out / name / f"{name}_MIXDOWN.wav").exists())
            self.assertTrue((out / name / "mixdown_manifest.json").exists())

    def test_restore_and_bounce_steps_keep_paths_separate(self):
        # An audio workflow can separate, restore one stem per song, then bounce other stems clean.
        # Here restore_stem operates on a single file; bounce_stems on the same audio re-uses
        # the already separated stems when full_stem_separation ran first.
        audio_in = self.base / "chain.wav"
        sf.write(str(audio_in), tone(200.0), SR)
        wf = {
            "id": "chain", "name": "chain", "category": "Single File Process",
            "subcategory": "Mashup", "input_kind": "audio",
            "steps": [
                {"id": "sep", "type": "full_stem_separation"},
                {"id": "bounce", "type": "bounce_stems",
                 "params": {"stems": ["vocals", "drums"], "saturation": "drums=warm_cassette"}},
            ],
        }
        out = self.base / "wf_chain"
        with mock.patch.object(separation, "separate_with_audio_separator",
                               side_effect=fake_sep) as m:
            summary = workflows.run_workflow(wf, audio_in, out, log=lambda m: None)
        self.assertEqual(summary["failures"], 0, summary)
        # Only the explicit full_stem_separation call ran; bounce reused its stems.
        self.assertEqual(m.call_count, 1)
        rec = json.loads((out / "mixdown_manifest.json").read_text(encoding="utf-8"))["records"][0]
        self.assertFalse(rec["separated"])
        self.assertEqual(rec["post_paths"], ["clean", "saturation"])
        self.assertTrue((out / "chain_MIXDOWN.wav").exists())


if __name__ == "__main__":
    unittest.main()
