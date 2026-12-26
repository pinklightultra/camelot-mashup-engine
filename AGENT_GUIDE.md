# Repository Guide for Contributors and Agents

This repository now aligns with the **tool-agnostic guardrails** defined in [`doc-skills-library`](https://github.com/pinklightultra/doc-skills-library). All agents should follow the central `GUARDRAILS.md` (read-only by default, explicit confirmation for writes, no fabrication, diffable reports).

## Core Guardrails (summary)

- Default to read-only unless the user explicitly confirms a write after seeing a diff.
- Use real parsers. Never guess paths, credentials, or data.
- Label uncertainty clearly (`NOT VERIFIED`, `NO KB SOURCE`, `NO SIGNAL`).
- Verify before claiming completion (`python run_tests.py` must pass).

---

# Repository Guide for Contributors and Agents (continued)

This file applies to work inside the Camelot Mashup Engine repository. It helps automated agents and human contributors make changes that fit the existing code and docs.

## Ground rules

- Read `README.md`, `docs/CLI.md`, `docs/CONFIGURATION.md` and the module you are changing before editing.
- Keep changes small and focused. Do not rewrite unrelated code or reformat whole files.
- Verify before claiming completion. Run `python run_tests.py` after any code change and report failures with the failing test names.
- Never commit copyrighted audio, downloaded tracks, personal config files, API keys or local absolute paths from your machine.
- Tests must use synthetic audio the test generates itself, temporary folders and no network access.
- Do not add heavy runtime dependencies. Optional tools such as Whisper and Demucs must stay optional.
- Do not change the Zero database schema or ID3 conventions unless you also update `docs/ZERO_EXPORT.md` and `tests/test_zero_export.py`.

## House style for docs

- No em dashes. Use commas, colons, parentheses or plain hyphens.
- Direct prose. Say what a command or step does and what the result is.
- Prefer short sections, tables for options and copy-pasteable commands.
- Keep `README.md`, `docs/CLI.md`, `docs/CONFIGURATION.md`, `docs/INSTALL.md` and the CLI help text in sync when a flag or default changes.
- Update `docs/BENCHMARK.md` only with measured numbers from actual runs. State the dataset and sample size.

## Repository layout

| Module | Responsibility |
|---|---|
| `camelot_mashup.py` | Core analysis, pairing, scoring, renders and CLI subcommands |
| `bar_grid.py` | Beat and downbeat grid, phase scoring, bar-chord matrix, bar warp |
| `arrangement.py` | Chord-locked vocal placement and backing/duck assembly |
| `mix_dsp.py` | Vocal high-pass, spectral ducking, reference mastering |
| `word_alignment.py` | 16th-grid word alignment and metrics |
| `zero_export.py` | Drift DJ Zero WAV, ID3, `zero.db`, Rekordbox XML and manifest |
| `separation.py` | Optional stem isolation backends: audio-separator and Demucs |
| `restoration.py` | Restoration post-isolation path with audio-separator model presets |
| `post_paths.py` | Shared filename and manifest markers for restoration, saturation and clean paths |
| `workflows.py` | Workflow presets, step registry, parameter overrides, workflow runner and CLI `workflow` commands |
| `workflow_editor.py` | Visual Tkinter workflow builder with draggable nodes, parameter fields and run controls |
| `wizard.py` | Interactive CLI walkthrough with option explanations and confirmation |
| `whisper_bar_grid.py` | Optional Whisper marker generation |
| `config.py` | User config schema, validation, load and save |
| `doctor.py` | Environment checks for onboarding |
| `cli.py` | Unified CLI dispatch, config and doctor commands, error handling |
| `app.py` | Tkinter single-window desktop app with sliders, checkboxes and batch rendering; pure helpers testable without display |
| `tests/` | Unit, integration and regression tests |

## Key invariants

- `word_alignment.build_sixteenth_grid` expects downbeat (bar start) times. Pass `beats[::4]` when only beats exist.
- `analyze_song` reports `bpm` equal to `grid_bpm` when no ID3 or filename hint is used. Do not reintroduce the `int(round(...))` mismatch between reported BPM and beat grid.
- `grid_bpm_stats` fits a constant tempo to downbeat times. `grid_drift_warning` reads thresholds from config; keep `config.SCHEMA` defaults in sync with the module constants.
- `sine_triad_key` renders 12 major and 12 minor sine-wave triad probes and returns `camelot`, `major_key`, `minor_key`, `major_triads`, `minor_triads`, `key_scores` and `candidates`. The blended key uses `key_triad_weight` from config, and relative-pair resolution only runs when the weight is above zero and `resolve_relative_triad` is true.
- `apply_halftime_correction` halves estimates at or above `halftime_min_bpm` when `_acf_ratio_2beat` is below `halftime_acf_ratio`.
- `extract_beat_grid` uses double-tempo tracking, decimation and parity phase scoring for hints below 90 BPM. Do not remove that path without re-running the slow-tempo regression tests.
- `config.TAPE_CHOICES` must match `camelot_mashup.TAPE_VARIANTS` keys plus `clean`. `config.RESTORATION_CHOICES` must match `restoration.RESTORATION_PRESETS` keys.
- Post-isolation audio paths are deliberately separate and must stay that way:
  - Restoration runs on isolated stems before analysis/mixing (`restore`, `restoration.py`), writes `<root>_RESTORED` plus `restoration.json` and `restoration_manifest.json`, and applies no saturation DSP.
  - Saturation runs on rendered mixes after mixing (`score --variant`), writes `*_SATURATION_<variant>.wav`; clean writes `*_CLEAN.wav`; both are listed in `render_manifest.json` with `post_path`.
  - Shared naming helpers live in `post_paths.py`. Do not put saturation outputs in the restored root or restoration outputs under `_SATURATION_` names.
- `separation.py` optionally imports `audio_separator`; it must stay optional (no top-level import failure when missing). Tests mock the separator factory and Demucs runner so no models download and no GPU is needed.
- `zero_export` entry fields are consumed by the manifest, Rekordbox XML and zero.db tests. New fields go into `prepare_zero_entry` and the manifest without breaking existing keys.

## CLI and error handling conventions

- Exit codes: `0` success, `1` runtime failure (no songs, no pairs, failed songs), `2` usage or input error, `130` interrupted.
- User-facing errors start with `error:` and go to stderr where practical. Per-song analysis failures print `ERROR <song>: <reason>` and make the command exit 1 after processing the rest.
- `cli.py main` catches unexpected exceptions and prints `error: <Type>: <message>` unless `CAMELOT_DEBUG=1` is set, in which case it prints the traceback.
- Never let a missing file, malformed JSON, corrupt WAV or invalid config produce a raw traceback in normal mode.

## Adding or changing configuration

1. Add the key to `config.SCHEMA` with type, default, range or choices and a help string.
2. Read it with `config.get("key")` at call time or use it as an argparse default in `camelot_mashup.main`, `zero_export._main` or `cli.py`.
3. Add tests in `tests/test_config.py` for defaults, validation and effect.
4. Document the key in `docs/CONFIGURATION.md` and, if it is a common option, in the README table.
5. Run `python cli.py doctor` and `python run_tests.py`.

## Testing

- `python run_tests.py` runs the whole suite with an isolated temporary config path.
- Focused run: `python -m unittest discover -s tests -p "test_integration.py" -v`.
- Test layers:
  - Unit: `test_engine.py`, `test_v2_modules.py`, `test_improvements.py`, `test_word_alignment.py`, `test_zero_export.py`, `test_cli.py`.
  - Config and onboarding: `test_config.py`, `test_doctor.py`.
  - Separation and restoration: `test_separation.py`, `test_restoration.py` (mocked audio-separator and Demucs, presets, manifests, post-path naming, error paths).
  - Demucs vocal-stem restoration: `test_demucs_vocal_restoration.py` (all six presets with a gate-style fake separator, quiet-suppression metric math, copied-stem hashes, CLI restore, no saturation artefacts).
  - Opt-in live models: `test_live_audio_separator.py` runs MDX separation and VR de-reverb on a synthetic clip when `CAMELOT_LIVE_AUDIO_SEPARATOR=1`; skipped by default so the normal suite needs no models or network. Model cache comes from `CAMELOT_LIVE_MODEL_DIR` or `separator_model_dir`.
  - Wizard: `test_wizard.py` covers prompt validation, the task menu, each task-only flow (separate, analyze, restore with analyze follow-up, score), the default end-to-end walkthrough, custom saturation flow, separate and restore argument building, EOF/cancel handling and CLI registration.
  - Desktop app: `test_app_logic.py` covers option defaults from config, post-path labels, the batch command builder, the log stream and a Tk window smoke test that skips when no display is available.
  - Workflows: `test_workflows.py` and `test_workflow_editor.py` cover the preset registry, `--set` overrides and validation, batch analyze/mashup runs, mocked separate/restore steps, CLI list/show/export/validate/run, editor helpers and a Tk editor smoke test.
  - End-to-end CLI: `test_integration.py` (analyze, score, clean and saturation renders, CSV, Zero export, config, doctor, error paths).
  - Golden checks: `test_regression.py` (analysis, score, triad key, slow-tempo grid, drift manifest, pair plan).
- Do not weaken a regression assertion to make a change pass. If expected output changes intentionally, update the value and explain why in the commit message.
- Avoid tests that depend on network access, a physical Zero device, a specific user folder or a copyrighted file.

## Documentation updates checklist

When changing behaviour, update the relevant docs in the same commit:

- New flag or default: `docs/CLI.md`, `--help` and `README.md` if common.
- New sidecar or manifest field: `README.md`, `docs/CLI.md`, `docs/ZERO_EXPORT.md` or `docs/CONFIGURATION.md`.
- Post-isolation path or audio-separator behaviour: `docs/POST_PATHS.md`, `README.md`, `docs/CLI.md` and `docs/CONFIGURATION.md`.
- Setup or dependency change: `docs/INSTALL.md` and `requirements.txt` or `pyproject.toml`.
- Benchmark or accuracy claim: `docs/BENCHMARK.md` with dataset, sample size and date of the run.

## Before committing

1. `python run_tests.py` passes.
2. `python cli.py doctor` reports required checks as `[OK]`.
3. `git diff` contains no scratch files, downloaded audio or local paths.
4. Docs have no em dashes and match the implemented defaults.
5. Commit message states what changed and why.
