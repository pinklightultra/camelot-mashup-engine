# BPM and Key Detection: Double-Blind Control Test

## Goal

Measure how often `camelot_mashup.analyze_song` recovers the BPM and Camelot key of real full tracks when it has no label hints.

## Control group

Ground truth comes from the Juesswork Acapella Stash (Vol. 1-3). Each acapella filename carries the BPM and key of the original track, for example `112 BPM (G Maj) - Eminem - Without Me.mp3`, which normalizes to `112 BPM`, `9B`. Twelve tracks were selected across three volumes and a range of tempos.

## Method

1. Download the full original track from YouTube with `yt-dlp` using `ytsearch1:<artist> <title> audio`.
2. Convert each download to 44.1 kHz stereo WAV with `-map_metadata -1`, then assign a random opaque ID (`case_01` ...). The filenames carry no artist, title, BPM or key.
3. Separate each WAV with Demucs (`htdemucs`) into `vocals`, `drums`, `bass`, `other`.
4. Run `analyze_song(song, use_db=False)` on folders named only `case_XX`. No MusicBrainz lookup, no folder-name tags, no ID3 tags. BPM comes from `drum_tempo` on the drum stem, then the reported BPM is fitted to the downbeat grid. Key comes from the harmonic `other` and `bass` stems, with the vocal histogram as fallback when harmonic confidence is low.
5. Save predictions by opaque ID. Load the ground-truth file only after every prediction was written, then compare.

## Coverage

Twelve tracks were selected. Three downloads failed because the available YouTube results are DRM-protected, leaving nine scored cases. Failed cases: MF DOOM - 2 Stings, Sage The Gemini - Gas Pedal, LL Cool J - Headsprung.

## Results

Results after the fixes described under "Engine changes" below:

| Case | Track | GT BPM | Pred BPM | BPM ±2 | GT key | Pred key | Exact key | Compatible key |
|---|---|---:|---:|---|---|---|---|---|
| case_01 | Soulja Boy - Turn My Swag On | 150 | 150.0 | yes | 2A | 2A | yes | yes |
| case_02 | Iggy Azalea - Bounce | 126 | 126.0 | yes | 3B | 4B | no | yes |
| case_03 | Summer Walker - Tonight | 106 | 106.4 | yes | 3B | 3B | yes | yes |
| case_05 | Ying Yang Twins - Salt Shaker | 101 | 102.0 | yes | 1B | 2A | no | no |
| case_06 | Eminem - Without Me | 112 | 112.3 | yes | 9B | 10B | no | yes |
| case_07 | YNW Melly - Mixed Personalities | 150 | 150.0 | yes | 10B | 10A | no | yes |
| case_08 | Post Malone - Congratulations | 123 | 123.0 | yes | 2B | 2B | yes | yes |
| case_10 | 50 Cent - Many Men | 108 | 107.3 | yes | 11A | 10A | no | yes |
| case_12 | J. Cole - Lights Please | 83 | 113.2 | no | 9B | 8B | no | yes |

| Metric | Before fixes | After fixes |
|---|---:|---:|
| BPM within ±2 BPM | 7/9 = 78% | 8/9 = 89% |
| BPM within ±2 after half/double equivalence | 7/9 = 78% | 8/9 = 89% |
| Key exact Camelot match | 3/9 = 33% | 3/9 = 33% |
| Key Camelot-compatible match (same, adjacent, relative) | 4/9 = 44% | 8/9 = 89% |

"Compatible" means the same Camelot code, same mode with a wheel distance of 1, or relative major/minor.

## Reading the misses

- case_12 (Lights Please): the downloaded YouTube video runs 266 s against 241 s for the acapella, so it may be a different edit. The tempo label also does not sit at a half or double ratio of the prediction (83 against 113).
- Key detection improved on compatible matches from 4/9 to 8/9, but exact matches stayed at 3/9. Four cases now land on the relative major or minor (10A against 10B, 10B against 9B, 8B against 9B), which is usable for harmonically compatible mashups but is the wrong mode label.
- case_05 (Salt Shaker): predicted key 2A against 1B. The harmonic estimate is one wheel step and a mode change away.

## Aligned-pair check

To remove edit and offset differences, each Juesswork acapella was time-aligned to the original instrumental:

1. DTW (chroma-CENS) maps the acapella to the instrumental's vocal stem timeline.
2. The acapella is warped onto the instrumental timeline, then both sides are trimmed to the same first and last instrumental downbeat. Sample 0, length, beat grid and cue points (`Bar 1`, `Bar 9`, ..., `End`) are identical for the acapella and instrumental.
3. `analyze_song(use_db=False)` runs blind on the trimmed pair stems. No ID3, filename or database hints.

| Case | Grid BPM | Pred BPM | dBPM | Tag BPM | First downbeat s | Downbeats | Pred key | Tag key | Key compatible |
|---|---:|---:|---:|---:|---:|---|---|---|---|
| case_01 | 149.79 | 150.0 | +0.2 | 150 | 0.0 | 113/113 | 2A | 2A | yes |
| case_02 | 126.05 | 126.0 | -0.1 | 126 | 0.0 | 86/87 | 4B | 3B | yes |
| case_03 | 106.56 | 106.4 | -0.2 | 106 | 0.0 | 67/67 | 3B | 3B | yes |
| case_05 | 101.83 | 102.0 | +0.1 | 101 | 0.0 | 86/87 | 2A | 1B | no |
| case_06 | 112.35 | 112.3 | -0.1 | 112 | 0.0 | 116/117 | 10B | 9B | yes |
| case_07 | 149.80 | 150.0 | +0.2 | 150 | 0.0 | 129/129 | 10A | 10B | yes |
| case_08 | 123.05 | 123.0 | -0.0 | 123 | 0.0 | 103/104 | 2B | 2B | yes |
| case_10 | 107.67 | 108.0 | +0.3 | 108 | 0.0 | 97/97 | 10A | 11A | yes |
| case_12 | 111.14 | 113.2 | +2.0 | 83 | 0.209 | 114/115 | 8B | 9B | yes |

| Metric | Before fixes | After fixes |
|---|---:|---:|
| BPM within ±2 of Juesswork tag | 7/9 = 78% | 8/9 = 89% |
| BPM within ±1 of shared grid BPM | 4/9 = 44% | 8/9 = 89% |
| First downbeat at 0.0 s | 6/9 | 8/9 |
| Downbeat count within 1 of shared grid | 9/9 | 9/9 |
| Key exact vs tag | 2/9 = 22% | 3/9 = 33% |
| Key Camelot-compatible vs tag | 3/9 = 33% | 8/9 = 89% |

Earlier ablation runs on the same cases with the old vocal-first key path:

| Input | Key exact | Key compatible |
|---|---:|---:|
| Demucs vocal stem aligned to acapella | 3/9 = 33% | 5/9 = 56% |
| Raw Juesswork acapella | 2/9 = 22% | 3/9 = 33% |
| Blind full stems, before fixes | 3/9 = 33% | 4/9 = 44% |

Findings:

- Sharing start, grid and cue points does not change the ranking: the harmonic stems carry the key evidence on rap and pop material. The vocal-first path scored 5/9 compatible even on an aligned Demucs vocal; the harmonic-first path scores 8/9 compatible on the full mix and on the aligned pair.
- Reported BPM now equals the fitted downbeat-grid tempo, so the BPM in the analysis, sidecar and Zero export agrees with the exported beat grid. All nine aligned pairs match the shared grid within 1 BPM except case_12 (+2.0, drifting or different edit).
- Downbeat phase is preserved after trimming: the first detected downbeat is 0.0 s in 8 of 9 cases; case_12 is 0.209 s.

## Engine changes

1. `extract_beat_grid` now computes `drum_tempo` when `bpm_hint` is None instead of leaving librosa at its 120 BPM default. This removes the double-time grid seen on case_05 (202 BPM against 101.8 BPM).
2. `_regularize_beats` allows one missing beat before the first tracked beat (clamped to 0), and near-tie downbeat phases prefer the earliest downbeat. Trimmed clips now start their grid at the first downbeat.
3. `analyze_song` fits a constant tempo to the downbeat times (`grid_bpm_stats`), reports that fitted BPM as `bpm` when no ID3/filename hint exists, and stores `grid_bpm`, `grid_residual_median_ms` and `grid_residual_max_ms`.
4. Key detection now scores the harmonic `other` stem with a small `bass` vote first and uses `HARMONIC_CHROMA` when its top correlation is at least 0.45. The vocal histogram plus chroma cross-vote remains the fallback.
5. Regression tests cover the auto BPM hint, trimmed downbeat anchoring, and `grid_bpm_stats` (`run_tests.py`: 42 tests pass).

## Files and reproducibility

The control metadata comes from the Juesswork stash on this machine. The downloaded audio and the `blind_key.json` mapping are not committed because the tracks are copyrighted. The steps above reproduce the run with any local copy of the stash and `yt-dlp`, Demucs, and the Python dependencies in `requirements.txt`.
