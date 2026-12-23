# BPM and Key Detection: Double-Blind Control Test

## Goal

Measure how often `camelot_mashup.analyze_song` recovers the BPM and Camelot key of real full tracks when it has no label hints.

## Control group

Ground truth comes from the Juesswork Acapella Stash (Vol. 1-3). Each acapella filename carries the BPM and key of the original track, for example `112 BPM (G Maj) - Eminem - Without Me.mp3`, which normalizes to `112 BPM`, `9B`. Twelve tracks were selected across three volumes and a range of tempos.

## Method

1. Download the full original track from YouTube with `yt-dlp` using `ytsearch1:<artist> <title> audio`.
2. Convert each download to 44.1 kHz stereo WAV with `-map_metadata -1`, then assign a random opaque ID (`case_01` ...). The filenames carry no artist, title, BPM or key.
3. Separate each WAV with Demucs (`htdemucs`) into `vocals`, `drums`, `bass`, `other`.
4. Run `analyze_song(song, use_db=False)` on folders named only `case_XX`. No MusicBrainz lookup, no folder-name tags, no ID3 tags. BPM comes from `drum_tempo` on the drum stem and key from the vocal histogram plus chroma cross-vote.
5. Save predictions by opaque ID. Load the ground-truth file only after every prediction was written, then compare.

## Coverage

Twelve tracks were selected. Three downloads failed because the available YouTube results are DRM-protected, leaving nine scored cases. Failed cases: MF DOOM - 2 Stings, Sage The Gemini - Gas Pedal, LL Cool J - Headsprung.

## Results

| Case | Track | GT BPM | Pred BPM | BPM ±2 | GT key | Pred key | Exact key | Compatible key |
|---|---|---:|---:|---|---|---|---|---|
| case_01 | Soulja Boy - Turn My Swag On | 150 | 152 | yes | 2A | 1B | no | no |
| case_02 | Iggy Azalea - Bounce | 126 | 123 | no | 3B | 2A | no | no |
| case_03 | Summer Walker - Tonight | 106 | 108 | yes | 3B | 4B | no | yes |
| case_05 | Ying Yang Twins - Salt Shaker | 101 | 103 | yes | 1B | 2A | no | no |
| case_06 | Eminem - Without Me | 112 | 112 | yes | 9B | 9B | yes | yes |
| case_07 | YNW Melly - Mixed Personalities | 150 | 152 | yes | 10B | 10B | yes | yes |
| case_08 | Post Malone - Congratulations | 123 | 123 | yes | 2B | 3A | no | no |
| case_10 | 50 Cent - Many Men | 108 | 108 | yes | 11A | 1B | no | no |
| case_12 | J. Cole - Lights Please | 83 | 112 | no | 9B | 9B | yes | yes |

| Metric | Score |
|---|---:|
| BPM within ±2 BPM | 7/9 = 78% |
| BPM within ±2 after half/double equivalence | 7/9 = 78% |
| Key exact Camelot match | 3/9 = 33% |
| Key Camelot-compatible match (same, adjacent, relative) | 4/9 = 44% |

"Compatible" means the same Camelot code, same mode with a wheel distance of 1, or relative major/minor.

## Reading the misses

- case_02 (Bounce): predicted 123 against 126. A 3 BPM miss just outside the ±2 window.
- case_12 (Lights Please): the downloaded YouTube video runs 266 s against 241 s for the acapella, so it may be a different edit. The tempo label also does not sit at a half or double ratio of the prediction (83 against 112).
- Key detection is the weaker side. The engine's key path is tuned for a vocal stem with sustained pitch; rap vocals have speech-like pitch contours and a sparse pitch histogram. Several misses land one or two Camelot steps or a relative mode away.

## Aligned-pair check

To remove edit and offset differences, each Juesswork acapella was time-aligned to the original instrumental:

1. DTW (chroma-CENS) maps the acapella to the instrumental's vocal stem timeline.
2. The acapella is warped onto the instrumental timeline, then both sides are trimmed to the same first and last instrumental downbeat. Sample 0, length, beat grid and cue points (`Bar 1`, `Bar 9`, ..., `End`) are identical for the acapella and instrumental.
3. `analyze_song(use_db=False)` runs blind on the trimmed pair stems. No ID3, filename or database hints.

| Case | Grid BPM | Pred BPM | dBPM | Tag BPM | First downbeat s | Downbeats | Pred key | Tag key |
|---|---:|---:|---:|---:|---:|---|---|---|
| case_01 | 149.79 | 152 | +2.2 | 150 | 1.486 | 112/113 | 1B | 2A |
| case_02 | 126.05 | 123 | -3.0 | 126 | 0.0 | 86/87 | 5A | 3B |
| case_03 | 106.56 | 108 | +1.4 | 106 | 0.0 | 67/67 | 4B | 3B |
| case_05 | 101.83 | 103 | +1.2 | 101 | 0.0 | 86/87 | 9A | 1B |
| case_06 | 112.35 | 112 | -0.3 | 112 | 0.0 | 116/117 | 12A | 9B |
| case_07 | 149.80 | 152 | +2.2 | 150 | 0.0 | 129/129 | 10B | 10B |
| case_08 | 123.05 | 123 | -0.0 | 123 | 0.0 | 103/104 | 3A | 2B |
| case_10 | 107.67 | 108 | +0.3 | 108 | 0.557 | 97/97 | 1B | 11A |
| case_12 | 111.14 | 112 | +0.9 | 83 | 0.209 | 114/115 | 9B | 9B |

| Metric | Score |
|---|---:|
| BPM within ±2 of Juesswork tag | 7/9 = 78% |
| BPM within ±1 of shared grid BPM | 4/9 = 44% |
| First downbeat at 0.0 s | 6/9 |
| Downbeat count within 1 of shared grid | 9/9 |
| Key exact vs tag | 2/9 = 22% |
| Key Camelot-compatible vs tag | 3/9 = 33% |

Additional key runs on the same cases:

| Input | Key exact | Key compatible |
|---|---:|---:|
| Demucs vocal stem aligned to acapella | 3/9 = 33% | 5/9 = 56% |
| Raw Juesswork acapella | 2/9 = 22% | 3/9 = 33% |
| Blind full stems (original run) | 3/9 = 33% | 4/9 = 44% |

Findings:

- Aligning start/end and cue points does not improve key accuracy. The key estimator (`vocal_key` pyin histogram plus chroma cross-vote) is the weak side on rap and pop vocals regardless of whether the input is a clean acapella or a Demucs stem.
- BPM agrees with the tag in 7 of 9 cases. The engine's reported BPM (`drum_tempo`, integer) and its downbeat grid (`extract_beat_grid`, median downbeat spacing) differ by 0.3-3.0 BPM, so the reported BPM and the exported beat grid are not exactly the same tempo.
- Downbeat grid phase is preserved after trimming: first detected downbeat is 0.0 s in 6 of 9 cases and within 1.5 s in the rest; downbeat counts match the shared grid within 1 bar in all 9 cases.

## Files and reproducibility

The control metadata comes from the Juesswork stash on this machine. The downloaded audio and the `blind_key.json` mapping are not committed because the tracks are copyrighted. The steps above reproduce the run with any local copy of the stash and `yt-dlp`, Demucs, and the Python dependencies in `requirements.txt`.
