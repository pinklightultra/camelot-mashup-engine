"""Post-isolation audio path names and file markers.

Stems are isolated first (see separation.py). After isolation there are two
independent post audio paths, plus a clean pass-through:

* Restoration path: cleanup of isolated stems (denoise/de-reverb) with
  audio-separator restoration models. Runs before analysis/mixing and writes a
  sibling root `<name>_RESTORED` with canonical stem names, `restoration.json`
  per song and `restoration_manifest.json` at the root.
* Saturation path: creative tape/saturation finishing applied to a rendered
  mix. Runs after mixing and writes `<base>_SATURATION_<variant>.wav` plus
  `render_manifest.json` with `"post_path": "saturation"`.
* Clean path: no saturation. Writes `<base>_CLEAN.wav` (and the Zero package
  clean mix) with `"post_path": "clean"`.

Restoration and saturation never run together automatically. A restored stem
root is a normal stems root that `analyze` and `score` can read.
"""
from __future__ import annotations

from pathlib import Path

POST_PATH_RESTORATION = "restoration"
POST_PATH_SATURATION = "saturation"
POST_PATH_CLEAN = "clean"

RESTORATION_ROOT_SUFFIX = "_RESTORED"
RESTORATION_MANIFEST = "restoration.json"
RESTORATION_ROOT_MANIFEST = "restoration_manifest.json"
RENDER_MANIFEST = "render_manifest.json"

SATURATION_TAG = "SATURATION"
CLEAN_TAG = "CLEAN"


def saturation_filename(base: str, variant: str) -> str:
    """Filename for the saturation post path: <base>_SATURATION_<variant>.wav."""
    return f"{base}_{SATURATION_TAG}_{variant}.wav"


def clean_filename(base: str) -> str:
    """Filename for the clean (no post processing) render."""
    return f"{base}_{CLEAN_TAG}.wav"


def restored_root(root, suffix: str = RESTORATION_ROOT_SUFFIX) -> Path:
    """Default sibling root for restored stems: <root>_RESTORED."""
    p = Path(root)
    return p.parent / f"{p.name}{suffix}"
