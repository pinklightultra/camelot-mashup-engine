# Workflow Presets, CLI Scripting and Visual Builder

Workflows chain the engine's capabilities into repeatable jobs. Each workflow is a JSON object with metadata and an ordered list of steps. Built-in presets ship with the package; custom workflows are JSON files that run with the same commands or are built in the visual editor.

## Categories and subcategories

| Category | Input | Subcategories |
|---|---|---|
| Single File Process | one audio file | Acapella, Instrumental, Restore, Analysis, Mashup |
| Batch Process | a folder of audio files or a stems root | Acapella, Instrumental, Restore, Analysis, Mashup |

Workflow steps use the same capabilities as the direct CLI: create acapella, create instrumental, full stem separation, analyze stems, detect BPM, detect key, restore stem, score and render, bounce selected stems to a mixdown.

## Built-in presets

List them from the CLI:

```bash
python cli.py workflow list
python cli.py workflow list --category "Batch Process" --subcategory Restore
```

| Preset id | Category / Subcategory | Input | Steps |
|---|---|---|---|
| `single-acapella` | Single File Process / Acapella | audio file | create_acapella (`UVR_MDXNET_KARA_2.onnx`) |
| `single-instrumental` | Single File Process / Instrumental | audio file | create_instrumental (`UVR_MDXNET_KARA_2.onnx`) |
| `single-stems-analyze` | Single File Process / Analysis | audio file | full_stem_separation (`htdemucs.yaml`) -> analyze_stems -> detect_bpm -> detect_key |
| `single-restore-vocal` | Single File Process / Restore | isolated vocal or acapella file | restore_stem (`dereverb`) |
| `single-song-separate-restore` | Single File Process / Restore | audio file | full_stem_separation -> restore_stem (`dereverb`, `vocals`) |
| `batch-acapellas` | Batch Process / Acapella | folder of audio files | create_acapella per file |
| `batch-instrumentals` | Batch Process / Instrumental | folder of audio files | create_instrumental per file |
| `batch-restore-vocals` | Batch Process / Restore | stems root | restore_stem (`dereverb`, `vocals`) across all songs |
| `batch-analyze` | Batch Process / Analysis | stems root | analyze_stems -> detect_bpm -> detect_key |
| `batch-mashup-clean` | Batch Process / Mashup | stems root | analyze_stems -> score_render (top 5, clean, Zero export) |
| `batch-mashup-saturation` | Batch Process / Mashup | stems root | analyze_stems -> score_render (top 5, warm_cassette, no Zero) |
| `single-stem-mixdown` | Single File Process / Mashup | audio file | bounce_stems (all stems, WAV; separates the song first) |
| `batch-stem-mixdowns` | Batch Process / Mashup | folder of audio files | bounce_stems per file (all stems, WAV; separates each song first) |
| `batch-stems-mixdowns` | Batch Process / Mashup | stems root | bounce_stems across every song folder (all stems, WAV; no re-separation) |

Each preset can be shown in full, exported to JSON, or edited with `--set` overrides. For `bounce_stems`, override `stems`, `heal`, `saturation` and `format`, for example `--set bounce.stems=vocals,drums --set bounce.saturation=drums=warm_cassette --set bounce.format=mp3`.

## CLI scripting engine

```bash
python cli.py workflow show single-acapella
python cli.py workflow export batch-mashup-clean --out mashup.workflow.json
python cli.py workflow validate mashup.workflow.json
python cli.py workflow steps
python cli.py workflow run <preset-or-json> --input PATH --output-dir DIR [flags]
```

`workflow run` flags:

| Flag | Meaning |
|---|---|
| `--input PATH` | Audio file, folder of audio files, or stems root, matching the workflow `input_kind` |
| `--output-dir DIR` | Output root (default `workflow_output`) |
| `--model-dir DIR` | audio-separator model cache override |
| `--set STEP.PARAM=VALUE` | Override one step parameter; repeatable |
| `--dry-run` | Validate and print the planned steps without running them |
| `--json` | Print the run summary as JSON and keep engine logs quiet |

Exit codes: 0 success, 1 one or more runs failed, 2 usage, validation or input error.

Examples:

```bash
# Single file: create an acapella
python cli.py workflow run single-acapella --input song.wav --output-dir out

# Switch the same workflow to Demucs
python cli.py workflow run single-acapella --input song.wav --output-dir out \
  --set acapella.backend=demucs

# Batch acapellas from a folder of songs
python cli.py workflow run batch-acapellas --input songs_folder --output-dir out

# Batch de-reverb vocal stems with a different preset and model cache
python cli.py workflow run batch-restore-vocals --input my-stems --output-dir out \
  --set restore.preset=dereverb_light --model-dir /path/to/models

# Batch score and render top pairs, clean, top 3, no Zero package
python cli.py workflow run batch-mashup-clean --input my-stems --output-dir out \
  --set render.top=3 --set render.zero_export=false

# Separate one full song and bounce selected stems as MP3 with per-stem saturation
python cli.py workflow run single-stem-mixdown --input song.mp3 --output-dir out/mixdowns \
  --set bounce.stems=vocals,drums --set bounce.format=mp3 \
  --set bounce.saturation=drums=warm_cassette

# Bounce selected stems from an existing stems root as AAC (writes .m4a files)
python cli.py workflow run batch-stems-mixdowns --input my-stems --output-dir out/mixdowns \
  --set bounce.stems=vocals,other --set bounce.format=aac

# Run an exported or custom workflow JSON
python cli.py workflow run my.workflow.json --input my-stems --output-dir out --dry-run
```

Step parameters are validated before running. Unknown step ids, unknown parameters, out-of-range numbers and invalid choices exit 2 with the valid options listed.

`bounce_stems` parameters:

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `stems` | multichoice (`all`, `vocals`, `no_vocals`, `drums`, `bass`, `other`) | `["all"]` | Stems to sum. `all` uses every stem present; specific choices must all exist in the song (or be produced by separation). |
| `heal` | string map | empty (off) | Per-stem restoration cleanup as `stem=preset` pairs, for example `vocals=dereverb,drums=denoise` |
| `saturation` | string map | empty (off) | Per-stem tape saturation as `stem=variant` pairs, for example `drums=warm_cassette`; `clean` or `none` turns it off |
| `format` | choice (`wav`, `mp3`, `flac`, `aac`) | `wav` | Mixdown format; `aac` writes `.m4a` |
| `backend` | choice (`audio-separator`, `demucs`) | `audio-separator` | Separator used when the step receives a full audio file rather than an existing stems folder |
| `model` | string | `htdemucs.yaml` | Separator model filename or Demucs model name |
| `preset` | string | empty | Optional audio-separator ensemble preset for separation |
| `model_dir` | string | empty | audio-separator model cache folder; falls back to the `--model-dir` flag |
| `demucs_python` | string | empty | Python executable with Demucs installed |
| `output_name` | string | empty | Output base name for a single song; empty uses the input name |

Validation rejects an effect on a stem that is not selected, healing and saturation on the same stem, unknown presets or variants, malformed `stem=value` entries and duplicate stems. Both effects default off. If a `full_stem_separation` step runs earlier in the same workflow, `bounce_stems` reuses those stems without separating again.

## Outputs

Each run writes `workflow_run.json` in the output folder with workflow metadata, per-step status, timings, artifacts and errors.

Per item artifacts:

| Step | Artifacts |
|---|---|
| `create_acapella` | `<workdir>/<name>_acapella.wav` |
| `create_instrumental` | `<workdir>/<name>_instrumental.wav` |
| `full_stem_separation` | `<workdir>/stems/<name>/` with `vocals.wav`, `drums.wav`, `bass.wav`, `other.wav` (or `no_vocals.wav`) |
| `analyze_stems` | `<workdir>/analysis.json` plus optional `<folder>.analysis.json` sidecars |
| `detect_bpm` | `<workdir>/bpm.json` |
| `detect_key` | `<workdir>/key.json` |
| `restore_stem` on stems root | `<workdir>/restored/` plus `restoration_manifest.json` |
| `restore_stem` on one audio file | `<workdir>/<name>_restored.wav` |
| `score_render` | `<workdir>/renders/` with clean or saturation WAVs, `render_manifest.json`, `scores.csv`, optional `zero_export/` |
| `bounce_stems` on one song (audio file or song folder) | `<workdir>/<name>_MIXDOWN.<ext>` and `<workdir>/mixdown_manifest.json`; for a full audio file also `<workdir>/separated/<name>/` with `separation.json` |
| `bounce_stems` on a stems root | `<workdir>/mixdowns/<song>/<song>_MIXDOWN.<ext>` per song and `<workdir>/mixdowns/mixdown_manifest.json` |

Single File workflows write directly into `--output-dir`. Batch workflows with audio folder input write `<output-dir>/<file name>/` per song. Batch workflows with a stems root write into `--output-dir` once for the whole root, except `bounce_stems` which writes per-song folders under `<output-dir>/mixdowns/`.

## Visual workflow builder

The visual builder is a lightweight ComfyUI-style node editor built into the package with Tkinter. It uses the same workflow JSON format as `workflow run`, so anything created visually can be run from the CLI and the reverse.

Open it with:

```bash
python cli.py workflow editor
python cli.py workflow editor --file my.workflow.json --output-dir out
```

Or click **Workflow builder** in the desktop app.

| Area | Use |
|---|---|
| Left presets | Filter built-in presets by Category and Subcategory, then click Load preset. New workflow starts a valid one-step workflow |
| Center graph | Steps appear as nodes connected in order. Click a node to select it and drag it to arrange the canvas |
| Right steps | Pick a step type from Add step, then use Up, Down and Remove to change order. The selected step exposes typed parameter fields with help text. Multichoice parameters such as the `bounce_stems` `stems` list render as checkbox groups |
| Top fields | Edit workflow name, Category, Subcategory and input kind (`audio` or `stems_root`) |
| Top buttons | Load JSON and Save JSON for custom workflow files |
| Run bar | Choose an input path and output folder, then click Dry run or Run workflow. The log shows step output and errors |

The editor marks the selected step with a yellow node and a `*` in the step list. Arrow connections follow step order automatically.

## Workflow JSON format

```json
{
  "id": "my-acapella-flow",
  "version": 1,
  "name": "My acapella flow",
  "description": "Separate and analyze one song.",
  "category": "Single File Process",
  "subcategory": "Analysis",
  "input_kind": "audio",
  "batch": false,
  "steps": [
    {
      "id": "separate",
      "type": "full_stem_separation",
      "label": "Full stem separation",
      "params": {"backend": "audio-separator", "model": "htdemucs.yaml"},
      "x": 40,
      "y": 90
    },
    {
      "id": "analyze",
      "type": "analyze_stems",
      "label": "Analyze stems",
      "params": {"source": "auto", "write_sidecars": true},
      "x": 250,
      "y": 180
    }
  ]
}
```

`x` and `y` are optional node canvas positions. Step ids must be unique and contain letters, digits, underscore or hyphen. Unknown parameters are rejected.

Text parameters can be overridden from the CLI with `--set step_id.param=value`. Strings need no quotes. Booleans accept true/false, yes/no or 1/0. Choice values are checked against the workflow step specification. Multichoice parameters accept a comma list in `--set` overrides (`--set bounce.stems=vocals,drums`) or a JSON array in workflow files; the editor renders them as checkboxes.
