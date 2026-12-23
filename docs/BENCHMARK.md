# BPM and Key Detection: Double-Blind Control Test

## Goal

Measure how often `camelot_mashup.analyze_song` recovers the BPM and Camelot key of real full tracks when it has no label hints.

## Control group

Ground truth comes from the Juesswork Acapella Stash (Vol. 1-3). Each acapella filename carries the BPM and key of the original track, for example `112 BPM (G Maj) - Eminem - Without Me.mp3`, which normalizes to `112 BPM`, `9B`. Twelve tracks were selected across three volumes and a range of tempos.

## Method

1. Download the full original track from YouTube with `yt-dlp` using `ytsearch1:<artist> <title> audio`.
2. Convert each download to 44.1 kHz stereo WAV with `-map_metadata -1`, then assign a random opaque ID (`case_01` ...). The filenames carry no artist, title, BPM or key.
3. Separate each WAV with Demucs (`htdemucs`) into `vocals`, `drums`, `bass`, `other`.
4. Run `analyze_song(song, use_db=False)` on folders named only `case_XX`. No MusicBrainz lookup, no folder-name tags, no ID3 tags. BPM comes from `drum_tempo` on the drum stem, then the reported BPM is fitted to the downbeat grid. Key comes from the harmonic `other` and `bass` stems, blending sine-wave triad probe scores (20%) with chroma profile correlations (80%), with the vocal histogram as fallback when harmonic confidence is low.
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
| case_06 | Eminem - Without Me | 112 | 112.3 | yes | 9B | 9B | yes | yes |
| case_07 | YNW Melly - Mixed Personalities | 150 | 150.0 | yes | 10B | 10A | no | yes |
| case_08 | Post Malone - Congratulations | 123 | 123.0 | yes | 2B | 2B | yes | yes |
| case_10 | 50 Cent - Many Men | 108 | 107.3 | yes | 11A | 10A | no | yes |
| case_12 | J. Cole - Lights Please | 83 | 113.2 | no | 9B | 8B | no | yes |

| Metric | Before fixes | After fixes |
|---|---:|---:|
| BPM within ±2 BPM | 7/9 = 78% | 8/9 = 89% |
| BPM within ±2 after half/double equivalence | 7/9 = 78% | 8/9 = 89% |
| Key exact Camelot match | 3/9 = 33% | 4/9 = 44% |
| Key Camelot-compatible match (same, adjacent, relative) | 4/9 = 44% | 8/9 = 89% |

"Compatible" means the same Camelot code, same mode with a wheel distance of 1, or relative major/minor.

## Reading the misses

- case_12 (Lights Please): the downloaded YouTube video runs 266 s against 241 s for the acapella, so it may be a different edit. The tempo label also does not sit at a half or double ratio of the prediction (83 against 113).
- Exact key matches rose from 3/9 to 4/9 (case_06 now matches 9B). The four compatible misses are adjacent or relative: case_02 4B against 3B, case_07 10A against 10B, case_10 10A against 11A, case_12 8B against 9B.
- case_05 (Salt Shaker): predicted key 2A against 1B, not compatible.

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
| case_06 | 112.35 | 112.3 | -0.1 | 112 | 0.0 | 116/117 | 9B | 9B | yes |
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
| Key exact vs tag | 2/9 = 22% | 4/9 = 44% |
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
4. Key detection now scores the harmonic `other` stem with a small `bass` vote first, blends the sine-wave triad key scores at `KEY_TRIAD_WEIGHT = 0.2`, and uses `SINE_TRIAD+HARMONIC` when the harmonic top correlation is at least 0.45. The vocal histogram plus chroma cross-vote remains the fallback.
5. Regression tests cover the auto BPM hint, trimmed downbeat anchoring, `grid_bpm_stats`, and the sine-triad probes (`run_tests.py`: 45 tests pass).

## Sine-wave triad probes

`sine_triad_key` synthesises constant sine waves for every major triad (root, +4, +7 semitones) and every minor triad (root, +3, +7 semitones), takes the chroma_cqt of each probe as a template, and compares tuning-corrected harmonic chroma blocks (1.5 s, hop 0.37 s) against all 24 templates.

- The mean block similarity ranks the major triads and the minor triads. The top three of each are stored as `major_triads` and `minor_triads` with `score` (mean cosine similarity) and `share` (share of blocks won).
- Diatonic key scores weight the triads of each key (major: I 3, ii 1, iii 1, IV 2, V 2, vi 2; minor: i 3, III 2, iv 2, v 2, VI 2, VII 1) and pick `triad_key`, the best major candidate `key_major` and the best minor candidate `key_minor`.
- `analyze_song` blends the z-scored triad key scores with the z-scored chroma profile correlations. `KEY_TRIAD_WEIGHT` (default 0.2) sets the triad share.

Evaluation on 28 labeled tracks (9 hip-hop aligned pairs, 9 hip-hop full stems, 10 non-hip-hop full stems):

| Key method | Exact | Compatible | Hip-hop pairs (exact) | Hip-hop full (exact) | Non-hip-hop (exact) |
|---|---:|---:|---|---|---|
| Chroma profile correlations only | 8/28 = 29% | 23/28 = 82% | 3/9 | 3/9 | 2/10 |
| Blend 20% triad + 80% chroma (default) | 10/28 = 36% | 23/28 = 82% | 4/9 | 4/9 | 2/10 |
| Sine-triad probes only | 14/28 = 50% | 19/28 = 68% | 5/9 | 5/9 | 4/10 |

Compatible counts for the blend are 8/9, 8/9 and 7/10; for the triad-only run they are 6/9, 6/9 and 7/10.

Example on the non-hip-hop control set:

- The Weeknd - Can't Feel My Face (tag 8A): `triad_key` 8A, `key_major` 8B, `key_minor` 8A, top major triads F/A/D, top minor triads A/D/F#.
- Rihanna - Diamonds (tag 10A): `triad_key` 10A, `key_major` 10B, `key_minor` 10A. The blended default returns 10B (compatible), because the chroma profile vote overrides the triad-only exact call.
- Ariana Grande - No Tears Left To Cry (tag 8B): `triad_key` 8B, `key_major` 8B, `key_minor` 8A. The blended default returns 8A (relative, compatible).

Trade-off: triad-only doubles exact matches (8/28 to 14/28) but loses compatible matches (23/28 to 19/28), because its misses land further from the label. The 0.2 blend keeps the 82% compatible rate and gains two exact matches. Pass `triad_weight=1.0` to `analyze_song` (or edit `KEY_TRIAD_WEIGHT`) to use the triad-only key.

## Non hip-hop control batch

A second blind batch tests ten non-hip-hop tracks from the Juesswork stash. The same stash is mostly hip hop, so this batch covers pop, R&B, funk, soul, dance, indie folk and electronic tracks.

| Case | Genre | Artist - Title | Tag BPM | Tag key |
|---|---|---|---:|---|
| case_01 | soul / alternative pop | Gnarls Barkley - Crazy | 112 | 4B |
| case_02 | pop / R&B ballad | Rihanna - Diamonds | 92 | 10A |
| case_03 | funk / pop | Bruno Mars - 24K Magic | 107 | 3B |
| case_04 | synth-funk / pop | The Weeknd - Can't Feel My Face | 108 | 8A |
| case_05 | pop | Billie Eilish - Everything I Wanted | 120 | 11A |
| case_06 | dance-pop | Ariana Grande - No Tears Left To Cry | 122 | 8B |
| case_07 | indie folk | Taylor Swift - Exile | 76 | 2B |
| case_08 | electropop / R&B | Timbaland - The Way I Are | 115 | 2A |
| case_09 | R&B / soul | Kali Uchis - After The Storm | 79 | 9A |
| case_10 | dance-pop | Rihanna - Disturbia | 125 | 10A |

Method changes for this batch:

- Search uses `ytsearch8`, filters candidates by title words and duration closeness to the acapella, then tries up to five candidates. One 432 Hz re-upload and one wrong-artist candidate were rejected by the filter; downloads succeeded for all ten tracks.
- The same blind procedure runs: opaque `case_XX` WAV, `-map_metadata -1`, Demucs `htdemucs`, `analyze_song(use_db=False)`.
- Duration gaps: Disturbia acapella 304.8 s against a 239 s original (different edit, kept and flagged), Diamonds 239.7 s against 225 s, Exile 273.6 s against 280 s, Can't Feel My Face 225 s against 218 s.

Full-stem blind results:

| Case | Tag BPM | Pred BPM | BPM ±2 | Tag key | Pred key | Exact | Compatible |
|---|---:|---:|---|---|---|---|---|
| case_01 | 112 | 112.00 | yes | 4B | 5A | no | no |
| case_02 | 92 | 92.00 | yes | 10A | 10B | no | yes |
| case_03 | 107 | 106.35 | yes | 3B | 5B | no | no |
| case_04 | 108 | 107.94 | yes | 8A | 8A | yes | yes |
| case_05 | 120 | 119.47 | yes | 11A | 11B | no | yes |
| case_06 | 122 | 122.03 | yes | 8B | 8A | no | yes |
| case_07 | 76 | 152.12 | no (double) | 2B | 2B | yes | yes |
| case_08 | 115 | 114.31 | yes | 2A | 1A | no | yes |
| case_09 | 79 | 157.55 | no (double) | 9A | 12B | no | no |
| case_10 | 125 | 124.98 | yes | 10A | 10B | no | yes |

| Metric | Score |
|---|---:|
| BPM within ±2 | 8/10 = 80% |
| BPM within ±2 after half/double equivalence | 10/10 = 100% |
| Key exact | 2/10 = 20% |
| Key Camelot-compatible | 7/10 = 70% |
| Raw acapella `vocal_key` baseline, exact | 3/10 = 30% |
| Raw acapella `vocal_key` baseline, compatible | 5/10 = 50% |

Aligned-pair check on the same ten tracks (shared start, length, grid and cues):

| Metric | Full stems | Aligned pairs |
|---|---:|---:|
| BPM within ±1 of shared grid BPM | - | 9/10 = 90% |
| BPM within ±2 of tag | 8/10 = 80% | 8/10 = 80% |
| First downbeat at 0.0 s | - | 10/10 |
| Downbeat count within 1 bar | - | 10/10 |
| Key exact | 2/10 = 20% | 2/10 = 20% |
| Key Camelot-compatible | 7/10 = 70% | 7/10 = 70% |

Findings:

- Both BPM misses are octave errors on slow songs: Exile (tag 76, detected 152.1) and After The Storm (tag 79, detected 157.5). Octave-equivalent BPM is 10/10. Half-time detection for slow ballads is the main tempo weakness outside hip hop.
- Key accuracy on pop/R&B does not improve over hip hop: exact 2/10, compatible 7/10. Cases 02 and 06 are triad-only exact calls (10A and 8B) that the 0.2 blend overrides to compatible neighbours.
- Grid drift is common outside hip hop: residual medians are above 100 ms on case_03 (144 ms), case_05 (108 ms), case_08 (106 ms) and case_09 (479 ms). The reported grid is a constant-tempo fit, so Zero beat sync will drift on those tracks; the sidecar stores the residuals.
- DTW pair alignment for case_08 (Timbaland) matched only 129 s of the 199 s acapella with slope 0.53, so its canonical pair is truncated. Its usable part still matches the tag.
- Lead-vocal pitch key on the raw acapella (`vocal_key` only) scores 3/10 exact, 5/10 compatible, below the harmonic-stem path (7/10 compatible) and the triad-only path.

## Files and reproducibility

The control metadata comes from the Juesswork stash on this machine. The downloaded audio and the `blind_key.json` mapping are not committed because the tracks are copyrighted. The steps above reproduce the run with any local copy of the stash and `yt-dlp`, Demucs, and the Python dependencies in `requirements.txt`.
