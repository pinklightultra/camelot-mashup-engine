"""Interactive onboarding walkthrough for the Camelot Mashup Engine CLI.

Run:  python cli.py wizard

The wizard offers focused tasks (separate, analyze, restore, score) plus a full
walkthrough. Every question includes a short explanation and default, shows the
resulting command, asks for confirmation before running, and prints outputs.
Restoration and saturation are explained as separate post audio paths; clean
(no tape distortion) is the recommended default.
"""
from __future__ import annotations

import sys
from pathlib import Path

import config as cfgmod
import post_paths

BANNER = """Camelot Mashup Engine wizard
This walkthrough guides you through:
  1. Stem isolation (optional, for full songs)
  2. Analysis (BPM, key, beat grid, vocal phrases)
  3. Restoration (optional cleanup of isolated stems)
  4. Scoring and rendering
  5. Drift DJ Zero export (optional)

Post-isolation paths are separate: restoration cleans stems before mixing;
saturation is a creative tape effect on the final mix and is off by default."""

SCORE_EXPLAIN = (
    "Post-mix paths: clean writes _CLEAN.wav with no tape distortion (recommended); "
    "saturation writes _SATURATION_<variant>.wav for creative character. "
    "Restoration runs earlier on stems.")

TASK_OPTIONS = [
    ("full", "Full walkthrough",
     "choose isolation, analysis, restoration, scoring/rendering and Zero export step by step"),
    ("separate", "Isolate stems from full songs",
     "audio-separator (default) or Demucs into per-song stem folders"),
    ("analyze", "Analyze an existing stems folder",
     "BPM, key, beat grid, vocal phrases and optional sidecars"),
    ("restore", "Restore stems (denoise / de-reverb)",
     "cleanup post-isolation path; separate from saturation; writes <root>_RESTORED"),
    ("score", "Score, render and export",
     "choose clean or saturation post-mix path, renders, CSV and optional Zero package"),
]


class Prompter:
    """Small input/output helper with validation and explanations."""

    def __init__(self, input_fn=None, out_fn=None):
        self.input_fn = input_fn or input
        self.out = out_fn or (lambda s="": print(s))

    def say(self, text: str = ""):
        self.out(str(text))

    def _ask_raw(self, prompt, default=None, explain=None, validator=None):
        if explain:
            self.out(f"  {explain}")
        while True:
            suffix = f" [{default}]" if default not in (None, "") else ""
            try:
                raw = self.input_fn(f"{prompt}{suffix}: ")
            except EOFError:
                raise
            raw = "" if raw is None else str(raw).strip()
            if raw == "" and default is not None:
                raw = str(default)
            if raw == "" and default == "":
                return validator("") if validator else ""
            if raw == "":
                self.out("  Please enter a value.")
                continue
            try:
                return validator(raw) if validator else raw
            except ValueError as e:
                self.out(f"  Invalid: {e}")

    def text(self, prompt, default="", explain=None):
        return self._ask_raw(prompt, default=default, explain=explain)

    def yes_no(self, prompt, default=True, explain=None):
        if explain:
            self.out(f"  {explain}")
        hint = "Y/n" if default else "y/N"
        while True:
            try:
                raw = self.input_fn(f"{prompt} [{hint}]: ")
            except EOFError:
                raise
            raw = "" if raw is None else str(raw).strip().lower()
            if raw == "":
                return bool(default)
            if raw in ("y", "yes", "true", "1"):
                return True
            if raw in ("n", "no", "false", "0"):
                return False
            self.out("  Invalid: answer yes or no.")

    def choice(self, prompt, options, default=None, explain=None):
        """options: list of (key, label, description) tuples."""
        self.say(prompt)
        if explain:
            self.say(f"  {explain}")
        keys = [o[0] for o in options]
        for i, (key, label, desc) in enumerate(options, 1):
            line = f"  {i}) {label}"
            if desc:
                line += f": {desc}"
            self.say(line)
        default = default if default in keys else keys[0]

        def _parse(raw):
            if raw in keys:
                return raw
            if raw.isdigit() and 1 <= int(raw) <= len(options):
                return options[int(raw) - 1][0]
            raise ValueError(f"choose 1-{len(options)} or one of {', '.join(keys)}")

        return self._ask_raw("Select option", default=default, validator=_parse)

    def number(self, prompt, default, min_value=None, max_value=None, kind=float, explain=None):
        def _parse(raw):
            try:
                v = kind(raw)
            except ValueError:
                raise ValueError(f"enter a {'whole number' if kind is int else 'number'}")
            if min_value is not None and v < min_value:
                raise ValueError(f"must be >= {min_value}")
            if max_value is not None and v > max_value:
                raise ValueError(f"must be <= {max_value}")
            return v

        return self._ask_raw(prompt, default=str(default), explain=explain, validator=_parse)

    def path(self, prompt, default=None, must_exist=False, explain=None):
        def _parse(raw):
            p = Path(raw).expanduser()
            if must_exist and not p.exists():
                raise ValueError(f"not found: {p}")
            return p

        d = str(default) if default is not None else None
        return self._ask_raw(prompt, default=d, explain=explain, validator=_parse)


def run_command(args: list[str]) -> int:
    """Run one normal CLI command and return its exit code."""
    import cli
    rc = cli.main(list(args))
    return int(rc or 0)


def _print_args(p: Prompter, args: list[str]):
    p.say("  Command: python cli.py " + " ".join(
        f'"{a}"' if " " in a else a for a in args))


def _run_step(p: Prompter, label: str, args: list[str]) -> int:
    _print_args(p, args)
    try:
        rc = run_command(args)
    except KeyboardInterrupt:
        p.say("\nCancelled.")
        return 130
    if rc != 0:
        p.say(f"{label} failed with exit code {rc}. Fix the error above and rerun the wizard.")
    return rc


def _ask_stems_root(p: Prompter) -> Path:
    return p.path("Stems folder (contains one folder per song)", must_exist=True,
                  explain="Each song folder needs vocals.wav plus drums/bass/other or no_vocals.wav.")


def _ask_separate(p: Prompter, cfg: dict):
    p.say("\nStep: Stem isolation")
    p.say("Isolation turns full songs into stem folders the engine can analyze.")
    inp = p.path("Audio file or folder to isolate", must_exist=True,
                 explain="A single audio file or a folder of audio files.")
    backend = p.choice(
        "Stem isolation backend",
        [
            ("audio-separator", "audio-separator (default)",
             "optional nomadkaraoke/python-audio-separator; downloads models on first use"),
            ("demucs", "Demucs",
             "runs python -m demucs; needs demucs in this or another Python"),
        ],
        default=cfg["separation_backend"],
        explain="audio-separator supports MDX, VR, Demucs and RoFormer models plus ensemble presets.")
    out_dir = p.path("Output folder for isolated stems",
                     default=cfg["separation_output_dir"],
                     explain="One subfolder per song is created with canonical stem names.")
    args = ["separate", str(inp), "--output-dir", str(out_dir), "--backend", backend]
    if backend == "audio-separator":
        preset = p.text("Ensemble preset (blank = use a single model)",
                        default=cfg["separation_preset"] or "",
                        explain="Presets such as vocal_balanced combine multiple models; leave blank for one model.")
        if preset:
            args += ["--preset", preset]
        else:
            model = p.text("audio-separator model filename",
                           default=cfg["separation_model"],
                           explain="Default htdemucs.yaml gives four stems; two-stem models produce vocals + no_vocals.")
            args += ["--model", model]
        model_dir = p.text("Model cache folder (blank = audio-separator default)",
                           default=cfg["separator_model_dir"],
                           explain="All downloaded models are cached here and reused.")
        if model_dir:
            args += ["--model-dir", model_dir]
    else:
        model = p.text("Demucs model name", default="htdemucs",
                       explain="htdemucs is the standard four-stem Demucs v4 model.")
        args += ["--model", model]
        demucs_py = p.text("Python executable with demucs (blank = current interpreter)",
                           default="",
                           explain="Use this if demucs lives in another virtual environment.")
        if demucs_py:
            args += ["--demucs-python", demucs_py]
    return args, out_dir


def _ask_analyze_flags(p: Prompter, stems_root: Path, use_db: bool | None = None):
    if use_db is None:
        use_db = p.yes_no("Use online MusicBrainz lookup when artist/title match?", default=False,
                          explain="No = local audio analysis only, works offline and gives reproducible results.")
    write_side = p.yes_no("Write .analysis.json sidecars?", default=True,
                          explain="Sidecars store BPM, key, triad rankings, drift warnings and vocal phrases for reuse.")
    args = ["analyze", str(stems_root)]
    if not use_db:
        args.append("--no-db")
    if write_side:
        args.append("--write-sidecars")
    return args, use_db


def _restore_intro(p: Prompter):
    p.say("\nStep: Restoration path (optional)")
    p.say("Restoration cleans isolated stems before mixing (denoise, de-reverb, de-echo) using audio-separator.")
    p.say("It is separate from saturation: restored stems go to <root>_RESTORED and never get tape distortion.")


def _ask_restore_args(p: Prompter, cfg: dict, stems_root: Path):
    import restoration
    preset_options = []
    for name in ("dereverb", "dereverb_light", "denoise", "denoise_aggressive",
                 "dereverb_echo", "dereverb_vr"):
        info = restoration.RESTORATION_PRESETS[name]
        preset_options.append((name, name,
                               f"{info['description']} (model {info['model']})"))
    preset = p.choice("Restoration preset", preset_options,
                      default=cfg["restoration_preset"],
                      explain="dereverb_light and dereverb are balanced; dereverb_vr is fast and mild; denoise had little effect on Demucs vocal stems.")
    stems_choice = p.text("Stems to restore (comma list or all)",
                          default=cfg["restoration_stems"],
                          explain="Choices: vocals, no_vocals, drums, bass, other. Unselected stems are copied unchanged.")
    restored_out = p.path("Restored root folder",
                          default=str(post_paths.restored_root(stems_root)),
                          explain="The restored root is a normal stems root with canonical filenames and restoration.json manifests.")
    args = ["restore", str(stems_root), "--preset", preset,
            "--stems", stems_choice, "--output-dir", str(restored_out)]
    return args, restored_out


def _ask_score_args(p: Prompter, cfg: dict, scoring_root: Path, use_db: bool):
    p.say("\nStep: Score and render")
    p.say("Scoring pairs a vocal song with an instrumental song by Camelot key and tempo, places vocal phrases on the beat grid and renders the mix.")
    p.say("Tape saturation is off by default: clean renders have no distortion.")
    p.say("  " + SCORE_EXPLAIN)
    quick = p.yes_no("Use recommended defaults for scoring and rendering?", default=True,
                     explain="max stretch 25%, duck 2.8 dB, stem mode vocal_on_inst, no bar warp, top 5, clean renders, CSV and Drift DJ Zero export.")
    max_stretch = 25.0
    duck = float(cfg["duck_db"])
    stem_mode = "vocal_on_inst"
    warp = False
    top = 5
    render_dir = Path(scoring_root).parent / "renders"
    variant = "clean"
    do_zero = True
    device_dir = cfg["zero_device_music_dir"]
    playlist = cfg["zero_playlist"]
    save_csv = True
    if not quick:
        max_stretch = p.number(
            "Max tempo stretch % allowed between a pair", 25.0, 0, 100, float,
            explain="6% is strict; 25% allows looser BPM matches. Pairs beyond this are rejected.")
        duck = p.number(
            "Ducking depth in dB on the melodic 'other' stem while the vocal is active",
            float(cfg["duck_db"]), 0, 24, float,
            explain="2.8 dB is the default. 0 disables spectral ducking.")
        stem_mode = p.choice(
            "Backing/stem mode",
            [
                ("vocal_on_inst", "vocal_on_inst (default)", "instrumental drums + bass + other"),
                ("vocal_plus_drums", "vocal_plus_drums", "instrumental bass + other plus warped vocal-song drums"),
                ("drum_swap", "drum_swap", "instrumental bass + other + vocal, with warped vocal-song drums"),
                ("auto", "auto", "fall back to vocal_on_inst"),
            ],
            default="vocal_on_inst")
        warp = p.yes_no("Enable bar-by-bar time warping for tempo mismatches?", default=False,
                        explain="Off avoids stretch artefacts. On can align drifting tempos but may sound processed.")
        top = p.number("How many top pairs to render/export", 5, 1, 100, int,
                       explain="Rendering many pairs takes longer and uses more disk.")
        render_dir = p.path("Render output folder", default=str(render_dir),
                            explain="Clean files end _CLEAN.wav; saturation files end _SATURATION_<variant>.wav.")
        variant = p.choice(
            "Post-mix path: clean vs saturation",
            [
                ("clean", "clean (default)", "no tape distortion; recommended unless you want a tape character effect"),
                ("saturation", "saturation", "creative tape/saturation effect applied to the rendered mix only"),
            ],
            default="clean",
            explain=SCORE_EXPLAIN)
        if variant == "saturation":
            import camelot_mashup as cm
            var_options = [(v, v, "creative tape/saturation approximation") for v in sorted(cm.TAPE_VARIANTS)]
            variant = p.choice("Saturation variant", var_options, default="warm_cassette",
                               explain="Tape distortion is opt-in and never runs with restoration.")
        do_zero = p.yes_no("Export a Drift DJ Zero package for each rendered track?", default=False,
                           explain="Writes 44.1 kHz stereo WAV with ID3 tags, zero.db, rekordbox.xml and manifest.json.")
        if do_zero:
            device_dir = p.text("Device-side folder stored in zero.db",
                                default=cfg["zero_device_music_dir"],
                                explain="Where the WAV files will live on the Zero USB drive.")
            playlist = p.text("Zero playlist name", default=cfg["zero_playlist"])
        save_csv = p.yes_no("Save the full score table to CSV?", default=True,
                            explain="Writes scores.csv next to the renders.")
    else:
        do_zero = True

    args = ["score", str(scoring_root)]
    if not use_db:
        args.append("--no-db")
    args += ["--write-sidecars",
             "--max-stretch-pct", f"{max_stretch:g}",
             "--duck-db", f"{duck:g}",
             "--stem-mode", stem_mode,
             "--top", str(top),
             "--render-dir", str(render_dir),
             "--variant", variant]
    if not warp:
        args.append("--no-warp")
    if do_zero:
        args += ["--zero-export-dir", str(Path(render_dir) / "zero_export"),
                 "--zero-device-music-dir", device_dir,
                 "--zero-playlist", playlist]
    if save_csv:
        args += ["--out", str(Path(render_dir) / "scores.csv")]
    info = {"render_dir": render_dir, "variant": variant, "do_zero": do_zero,
            "save_csv": save_csv, "device_dir": device_dir, "playlist": playlist}
    return args, info


def _confirm_score(p: Prompter, args, info, stems_root: Path, scoring_root: Path) -> int:
    render_dir = info["render_dir"]
    variant = info["variant"]
    p.say("")
    p.say("Summary:")
    p.say(f"  Stems root: {stems_root}")
    p.say(f"  Scoring root: {scoring_root}")
    p.say(f"  Post-mix path: {variant if variant != 'clean' else 'clean (no saturation)'}")
    p.say(f"  Render folder: {render_dir}")
    p.say(f"  Drift DJ Zero export: {'yes -> ' + str(Path(render_dir) / 'zero_export') if info['do_zero'] else 'no'}")
    p.say(f"  Score CSV: {'yes -> ' + str(Path(render_dir) / 'scores.csv') if info['save_csv'] else 'no'}")
    if not p.yes_no("Run score and render now?", default=True,
                    explain="Press n to cancel without rendering."):
        p.say("Cancelled.")
        return 0
    rc = _run_step(p, "score", args)
    if rc != 0:
        return rc
    p.say("\nDone. Outputs:")
    p.say(f"  Renders: {render_dir}")
    if info["do_zero"]:
        p.say(f"  Drift DJ Zero package: {Path(render_dir) / 'zero_export'}")
    if info["save_csv"]:
        p.say(f"  Scores CSV: {Path(render_dir) / 'scores.csv'}")
    if scoring_root != stems_root:
        p.say(f"  Restored stems: {scoring_root}")
    p.say("Next: inspect the outputs, or change persistent defaults with `python cli.py config show`.")
    return 0


def run_wizard(input_fn=None, out_fn=None, cfg=None) -> int:
    """Run the interactive walkthrough. Returns an exit code."""
    p = Prompter(input_fn, out_fn)
    try:
        if cfg is None:
            cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        p.say(f"error: {e}")
        return 2
    p.say(BANNER)
    p.say("")
    try:
        task = p.choice(
            "What do you want to do?",
            TASK_OPTIONS,
            default="full",
            explain="Pick one task to answer only relevant questions, or run the full walkthrough.")
        if task == "separate":
            args, out_dir = _ask_separate(p, cfg)
            rc = _run_step(p, "separate", args)
            if rc != 0:
                return rc
            p.say("\nDone. Stems root:")
            p.say(f"  {out_dir}")
            p.say("Next: python cli.py analyze <stems-root> --no-db --write-sidecars")
            return 0

        if task == "analyze":
            stems_root = _ask_stems_root(p)
            args, _ = _ask_analyze_flags(p, stems_root)
            rc = _run_step(p, "analyze", args)
            if rc != 0:
                return rc
            p.say("\nDone. Sidecars are in each song folder when --write-sidecars was chosen.")
            p.say("Next: python cli.py score <stems-root> ... or rerun the wizard and choose Score.")
            return 0

        if task == "restore":
            stems_root = _ask_stems_root(p)
            _restore_intro(p)
            args, restored_out = _ask_restore_args(p, cfg, stems_root)
            rc = _run_step(p, "restore", args)
            if rc != 0:
                return rc
            p.say("\nDone. Restored root:")
            p.say(f"  {restored_out}")
            if p.yes_no("Analyze the restored root now?", default=True,
                        explain="Runs analyze with sidecars on the restored root so it is ready to score."):
                p.say("\nStep: Analyze stems")
                a_args, _ = _ask_analyze_flags(p, restored_out)
                rc = _run_step(p, "analyze", a_args)
                if rc != 0:
                    return rc
            p.say("Next: python cli.py score <restored-root> ... or rerun the wizard and choose Score.")
            return 0

        if task == "score":
            stems_root = _ask_stems_root(p)
            use_db = p.yes_no("Use online MusicBrainz lookup when artist/title match?", default=False,
                              explain="No = local audio analysis only, works offline and gives reproducible results.")
            args, info = _ask_score_args(p, cfg, stems_root, use_db)
            return _confirm_score(p, args, info, stems_root, stems_root)

        # Full walkthrough
        use_db = False
        mode = p.choice(
            "How do you want to start?",
            [
                ("stems", "I already have a stems folder",
                 "one folder per song with vocals plus drums/bass/other or no_vocals"),
                ("separate", "I have full song audio files to isolate first",
                 "runs separate with audio-separator (default) or Demucs"),
            ],
            default="stems",
            explain="Pick separate if you only have MP3/WAV full mixes. Pick stems if Demucs or another tool already made song folders.")
        if mode == "separate":
            args, out_dir = _ask_separate(p, cfg)
            rc = _run_step(p, "separate", args)
            if rc != 0:
                return rc
            stems_root = out_dir
        else:
            stems_root = _ask_stems_root(p)

        p.say("\nStep: Analyze stems")
        p.say("Analysis detects BPM, key, bar-1 beat grid and vocal phrases.")
        if p.yes_no("Run analysis now?", default=True,
                    explain="Recommended. It writes sidecars when asked and score would otherwise analyze again."):
            args, use_db = _ask_analyze_flags(p, stems_root)
            rc = _run_step(p, "analyze", args)
            if rc != 0:
                return rc

        scoring_root = stems_root
        _restore_intro(p)
        if p.yes_no("Run restoration on these stems now?", default=False,
                    explain="Useful when Demucs vocal stems contain bleed, room reverb or echo. Needs the optional audio-separator package."):
            args, restored_out = _ask_restore_args(p, cfg, stems_root)
            rc = _run_step(p, "restore", args)
            if rc != 0:
                return rc
            if p.yes_no("Use the restored root for scoring and rendering?", default=True,
                        explain=f"Restored root: {restored_out}"):
                scoring_root = restored_out

        args, info = _ask_score_args(p, cfg, scoring_root, use_db)
        return _confirm_score(p, args, info, stems_root, scoring_root)
    except EOFError:
        p.say("\nInput ended; wizard cancelled.")
        return 130
    except KeyboardInterrupt:
        p.say("\nCancelled.")
        return 130


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help", "help"):
        print("usage: camelot-mashup wizard")
        print("Question-based walkthrough for stem isolation, analysis, optional restoration,")
        print("scoring/rendering (clean or saturation) and Drift DJ Zero export.")
        print("Starts by asking which task you want: full, separate, analyze, restore or score.")
        return 0
    if argv:
        print(f"error: wizard takes no arguments (got {argv[0]})", file=sys.stderr)
        return 2
    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return run_wizard(cfg=cfg)


if __name__ == "__main__":
    raise SystemExit(main())
