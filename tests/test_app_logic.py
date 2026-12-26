import tempfile
import unittest
from pathlib import Path

import app


class TestAppLogic(unittest.TestCase):
    def setUp(self):
        import os
        import config as cfgmod
        self._old_env = os.environ.get(cfgmod.ENV_CONFIG_PATH)
        self._tmp = tempfile.TemporaryDirectory()
        os.environ[cfgmod.ENV_CONFIG_PATH] = str(Path(self._tmp.name) / "config.json")

    def tearDown(self):
        import os
        import config as cfgmod
        if self._old_env is None:
            os.environ.pop(cfgmod.ENV_CONFIG_PATH, None)
        else:
            os.environ[cfgmod.ENV_CONFIG_PATH] = self._old_env
        self._tmp.cleanup()

    def test_gui_defaults_from_config(self):
        d = app.gui_defaults({})
        self.assertEqual(d["max_stretch_pct"], 6.0)
        self.assertEqual(d["duck_db"], 2.8)
        self.assertEqual(d["stem_mode"], "vocal_on_inst")
        self.assertIs(d["bar_warp"], False)
        self.assertEqual(d["variant"], "clean")
        self.assertIs(d["zero_export"], True)
        self.assertIs(d["write_sidecars"], True)
        self.assertEqual(d["top_pairs"], 5)
        custom = app.gui_defaults({
            "max_stretch_pct": "25", "duck_db": "4.5", "default_variant": "vintage_reel",
            "zero_device_music_dir": "/music", "zero_playlist": "Set A",
        })
        self.assertEqual(custom["max_stretch_pct"], 25.0)
        self.assertEqual(custom["duck_db"], 4.5)
        self.assertEqual(custom["variant"], "vintage_reel")
        self.assertEqual(custom["zero_device_music_dir"], "/music")
        self.assertEqual(custom["zero_playlist"], "Set A")
        bad = app.gui_defaults({"default_variant": "nope", "max_stretch_pct": "bad", "duck_db": None})
        self.assertEqual(bad["variant"], "clean")
        self.assertEqual(bad["max_stretch_pct"], 6.0)
        self.assertEqual(bad["duck_db"], 2.8)

    def test_describe_post_path(self):
        self.assertEqual(app.describe_post_path("clean"), "clean (no tape distortion)")
        self.assertEqual(app.describe_post_path(""), "clean (no tape distortion)")
        self.assertEqual(app.describe_post_path("warm_cassette"), "saturation: warm_cassette")

    def test_batch_argv(self):
        args = app.batch_argv(
            "C:/stems", "C:/out", max_stretch_pct=25, duck_db=2.8,
            stem_mode="vocal_on_inst", variant="clean", warp=False, top=5,
            write_sidecars=True, zero_export=True,
            device_dir="/media/usb0/ZeroMashups", playlist="Zero Mashups")
        self.assertEqual(args[:2], ["score", "C:/stems"])
        self.assertIn("--no-db", args)
        self.assertIn("--write-sidecars", args)
        self.assertIn("--no-warp", args)
        self.assertEqual(args[args.index("--max-stretch-pct") + 1], "25")
        self.assertEqual(args[args.index("--duck-db") + 1], "2.8")
        self.assertEqual(args[args.index("--variant") + 1], "clean")
        self.assertEqual(args[args.index("--top") + 1], "5")
        self.assertEqual(args[args.index("--out") + 1], str(Path("C:/out") / "scores.csv"))
        self.assertEqual(args[args.index("--zero-playlist") + 1], "Zero Mashups")

        args2 = app.batch_argv(
            "C:/stems", "C:/out", max_stretch_pct=10, duck_db=0,
            stem_mode="drum_swap", variant="warm_cassette", warp=True, top=0,
            write_sidecars=False, zero_export=False)
        self.assertNotIn("--no-warp", args2)
        self.assertNotIn("--write-sidecars", args2)
        self.assertNotIn("--zero-export-dir", args2)
        self.assertEqual(args2[args2.index("--variant") + 1], "warm_cassette")
        self.assertEqual(args2[args2.index("--top") + 1], "1")

    def test_log_stream_splits_lines(self):
        lines = []
        s = app._LogStream(lines.append)
        s.write("one\ntwo\nthr")
        self.assertEqual(lines, ["one", "two"])
        s.flush()
        self.assertEqual(lines, ["one", "two", "thr"])

    def test_gui_stem_bounce_checkboxes_and_options(self):
        if app.tk is None:
            self.skipTest("Tkinter not available")
        import numpy as np
        import soundfile as sf
        from unittest import mock
        try:
            root_win = app.tk.Tk()
        except Exception as e:
            self.skipTest(f"Tk display not available: {e}")
        try:
            root_win.withdraw()
            gui = app.MashupApp(root_win)
            root_win.update_idletasks()
            sr = 22050
            t = np.arange(int(0.3 * sr), dtype=np.float32) / sr
            song = Path(self._tmp.name) / "Tester - Alpha"
            song.mkdir()
            for name, freq in (("vocals", 330), ("drums", 90), ("bass", 55)):
                sf.write(str(song / f"{name}.wav"),
                         (0.1 * np.sin(2 * np.pi * freq * t)).astype(np.float32), sr)
            gui.bounce_src_var.set(str(song))
            gui._on_scan_stems()
            root_win.update_idletasks()
            self.assertEqual(set(gui.bounce_stem_vars), {"vocals", "drums", "bass"})
            # Defaults: all scanned stems ticked, healing none, saturation clean.
            sel = gui.bounce_selection()
            self.assertEqual(sel["stems"], ["vocals", "drums", "bass"])
            self.assertEqual(sel["heal"], {})
            self.assertEqual(sel["saturation"], {})
            # Per-stem checkbox selection and separate healing / saturation choices.
            gui.bounce_stem_vars["bass"].set(False)
            gui.bounce_heal_vars["vocals"].set("dereverb")
            gui.bounce_sat_vars["drums"].set("warm_cassette")
            sel = gui.bounce_selection()
            self.assertEqual(sel["stems"], ["vocals", "drums"])
            self.assertEqual(sel["heal"], {"vocals": "dereverb"})
            self.assertEqual(sel["saturation"], {"drums": "warm_cassette"})
            # Both paths on the same stem are refused before any background work starts.
            gui.bounce_sat_vars["vocals"].set("warm_cassette")
            with mock.patch.object(app.messagebox, "showerror") as err, \
                    mock.patch.object(gui, "_run_bg") as run_bg:
                gui._on_bounce()
            self.assertTrue(err.called)
            self.assertIn("cannot use healing and saturation together", str(err.call_args))
            self.assertFalse(run_bg.called)
            # Reset returns bounce options to off defaults.
            gui._reset_options()
            self.assertEqual(gui.bounce_format_var.get(), "wav")
            self.assertEqual(gui.bounce_heal_vars["vocals"].get(), "none")
            self.assertEqual(gui.bounce_sat_vars["drums"].get(), "clean")
            # Scanning a folder with no stems clears rows and reports an error.
            empty = Path(self._tmp.name) / "empty"
            empty.mkdir()
            gui.bounce_src_var.set(str(empty))
            with mock.patch.object(app.messagebox, "showerror") as err2:
                gui._on_scan_stems()
            self.assertTrue(err2.called)
            self.assertEqual(gui.bounce_stem_vars, {})
        finally:
            try:
                root_win.destroy()
            except Exception:
                pass

    def test_gui_window_smoke(self):
        if app.tk is None:
            self.skipTest("Tkinter not available")
        try:
            root = app.tk.Tk()
        except Exception as e:
            self.skipTest(f"Tk display not available: {e}")
        try:
            root.withdraw()
            gui = app.MashupApp(root)
            root.update_idletasks()
            self.assertAlmostEqual(float(gui.stretch_var.get()), 6.0)
            self.assertAlmostEqual(float(gui.duck_var.get()), 2.8)
            self.assertAlmostEqual(float(gui.top_var.get()), 5.0)
            self.assertEqual(gui.variant_var.get(), "clean")
            self.assertFalse(bool(gui.warp_var.get()))
            self.assertTrue(bool(gui.zero_var.get()))
            gui.zero_var.set(False)
            gui.warp_var.set(True)
            gui.variant_var.set("warm_cassette")
            gui._reset_options()
            self.assertTrue(bool(gui.zero_var.get()))
            self.assertFalse(bool(gui.warp_var.get()))
            self.assertEqual(gui.variant_var.get(), "clean")
        finally:
            try:
                root.destroy()
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
