"""Drift DJ Zero (drift-dj/zero-sdk) export for Camelot mashup renders.

Reference facts taken from zero-sdk (https://github.com/drift-dj/zero-sdk):

* Audio: device runs a 32-bit float 44.1 kHz pipeline; supported library audio
  formats are mp3/wav/aif/aiff/flac/aac/m4a/ogg (zdj_fs_path_is_audio_filename).
* Beat grid math (src/signal/math/zdj_signal_math.c and
  src/signal/pipeline/node/audio/decode/addr/zdj_decode_addr.c):
      bars_per_minute = bpm / 4.0                (4/4 assumed by firmware)
      samples_per_bar = sample_rate * 60.0 / bars_per_minute
      beatgrid_coord(coord) = (coord - beat_grid_start_sample) / samples_per_bar
  Beatgrid coordinates are in BARS (a quarter note = 0.25 bars).
* Performance_Data_Entity fields (src/library/zdj_library.c):
      length_in_samples, key (zdj_library_key_t enum int), bpm REAL,
      has_beat_grid INT, beat_grid_start_sample INT, cuepoint_links TEXT
* Library DB: /media/internal/library/v1/zero.db
  (schema created by zdj_library_create_db_tables in src/library/zdj_library.c).
  The developer "Install Library" panel copies a selected `zero.db` plus sibling
  `playback_waveform/` and `thumb_waveform/` dirs to the library dir and reboots.
  It does not copy audio files; filepaths in Audio_Data_Entity must already be
  valid paths on the device.
* Rekordbox XML external library import is detected by
  zdj_fs_path_is_rb_xml_library: requires root DJ_PLAYLISTS with PRODUCT and
  COLLECTION children. `zdj_library_get_key_for_id3` accepts Camelot codes
  such as "6a"/"4b"/"11b" as well as "Gm"/"Abmin" etc.

This module turns an engine render into:
  * <name>.wav           44.1 kHz stereo stereo PCM_16 WAV
  * zero.db              SQLite library matching the SDK schema (single song)
  * rekordbox.xml        external Rekordbox-XML import file
  * manifest.json        all exported metadata
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

import config as cfgmod

ZERO_SR = 44100
GRID_DRIFT_WARN_MEDIAN_MS = float(cfgmod.DEFAULTS["grid_drift_warn_median_ms"])
GRID_DRIFT_WARN_MAX_MS = float(cfgmod.DEFAULTS["grid_drift_warn_max_ms"])

# zdj_library_key_t enum order from zero-sdk/src/library/zdj_library.h
# (value, Chromatic name, Camelot code) -- see zdj_library_key_match.
CAMELOT_TO_ZERO_KEY = {
    "11B": 1,   # ZDJ_LIBRARY_KEY_A
    "8A": 2,    # ZDJ_LIBRARY_KEY_AM
    "4B": 3,    # ZDJ_LIBRARY_KEY_AB
    "1A": 4,    # ZDJ_LIBRARY_KEY_ABM
    "1B": 5,    # ZDJ_LIBRARY_KEY_B
    "10A": 6,   # ZDJ_LIBRARY_KEY_BM
    "6B": 7,    # ZDJ_LIBRARY_KEY_BB
    "3A": 8,    # ZDJ_LIBRARY_KEY_BBM
    "8B": 9,    # ZDJ_LIBRARY_KEY_C
    "5A": 10,   # ZDJ_LIBRARY_KEY_CM
    "10B": 11,  # ZDJ_LIBRARY_KEY_D
    "7A": 12,   # ZDJ_LIBRARY_KEY_DM
    "3B": 13,   # ZDJ_LIBRARY_KEY_DB
    "12A": 14,  # ZDJ_LIBRARY_KEY_DBM
    "12B": 15,  # ZDJ_LIBRARY_KEY_E
    "9A": 16,   # ZDJ_LIBRARY_KEY_EM
    "5B": 17,   # ZDJ_LIBRARY_KEY_EB
    "2A": 18,   # ZDJ_LIBRARY_KEY_EBM
    "7B": 19,   # ZDJ_LIBRARY_KEY_F
    "4A": 20,   # ZDJ_LIBRARY_KEY_FM
    "2B": 21,   # ZDJ_LIBRARY_KEY_FS
    "11A": 22,  # ZDJ_LIBRARY_KEY_FSM
    "9B": 23,   # ZDJ_LIBRARY_KEY_G
    "6A": 24,   # ZDJ_LIBRARY_KEY_GM
    "ANY": 25,
}


def _uuid_hex() -> str:
    return uuid.uuid4().hex  # 32 hex chars, matches zdj_library_put_uuid()


def zero_key_enum(camelot: str | None) -> int:
    """Map a Camelot code (e.g. '6A') to Zero's zdj_library_key_t enum int."""
    if not camelot:
        return 0
    return int(CAMELOT_TO_ZERO_KEY.get(str(camelot).strip().upper(), 0))


def compute_zero_grid(inst_analysis: dict, sr: int = ZERO_SR,
                      bpm_override: float | None = None) -> dict:
    """Derive Zero beatgrid fields from the target instrumental's downbeats.

    BPM priority: explicit bpm_override -> ID3 TBPM (inst_analysis['id3_bpm'])
    -> linear fit of downbeat index -> time -> inst_analysis['bpm'].
    Zero's beatgrid is a single BPM + start sample (4/4 assumed by firmware).
    Residuals are reported against the chosen constant BPM.
    """
    dbs = np.asarray(inst_analysis.get("downbeats") or [], dtype=np.float64)
    start_s = float(dbs[0]) if len(dbs) else 0.0
    idx = np.arange(len(dbs), dtype=np.float64)

    fit_bpm = None
    if len(dbs) >= 4:
        slope, _intercept = np.polyfit(idx, dbs, 1)
        if slope > 0.1:
            fit_bpm = 240.0 / float(slope)

    bpm = None
    source = "unknown"
    if bpm_override is not None and float(bpm_override) > 0:
        bpm, source = float(bpm_override), "override"
    elif inst_analysis.get("id3_bpm"):
        bpm, source = float(inst_analysis["id3_bpm"]), "id3_bpm"
    elif fit_bpm:
        bpm, source = fit_bpm, "downbeat_fit"
    elif inst_analysis.get("bpm"):
        bpm, source = float(inst_analysis["bpm"]), "analysis_bpm"
    if not bpm:
        bpm = 0.0

    resid_ms = []
    if bpm > 0 and len(dbs):
        bar = 240.0 / bpm
        resid_ms = np.abs(dbs - (start_s + idx * bar)) * 1000.0

    return {
        "bpm": round(float(bpm), 4),
        "bpm_source": source,
        "fit_bpm": round(float(fit_bpm), 4) if fit_bpm else None,
        "beat_grid_start_sample": int(round(max(0.0, start_s) * sr)),
        "has_beat_grid": bool(bpm > 0.0),
        "beats_per_bar": 4,
        "grid_residual_median_ms": round(float(np.median(resid_ms)), 2) if len(resid_ms) else 0.0,
        "grid_residual_max_ms": round(float(np.max(resid_ms)), 2) if len(resid_ms) else 0.0,
    }


def write_zero_wav(mix: np.ndarray, sr: int, out_path: Path) -> dict:
    """Resample/reformat a mix for Zero: 44.1 kHz stereo PCM_16 WAV."""
    import librosa
    import soundfile as sf

    x = np.asarray(mix, dtype=np.float32)
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    if int(sr) != ZERO_SR:
        x = librosa.resample(x, orig_sr=int(sr), target_sr=ZERO_SR, axis=0).astype(np.float32)
    pk = float(np.max(np.abs(x))) if len(x) else 0.0
    if pk > 0.999:
        x = (x * (0.99 / pk)).astype(np.float32)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), x, ZERO_SR, subtype="PCM_16")
    n = int(x.shape[0])
    return {
        "local_path": str(out_path),
        "sample_rate": ZERO_SR,
        "channels": 2,
        "length_in_samples": n,
        "duration_sec": round(n / float(ZERO_SR), 4),
        "av_codec_id": 65536,       # AV_CODEC_ID_PCM_S16LE
        "av_sample_format": 1,      # AV_SAMPLE_FMT_S16
        "peak": round(float(np.max(np.abs(x))), 4),
    }


def write_wav_id3(path, entry: dict) -> bool:
    """Write ID3 tags into the WAV container (TBPM/TKEY/TIT2/TPE1/...).

    Zero has an 'id3' data source (ZDJ_LIBRARY_DATA_SOURCE_ID3) and its key
    parser accepts Camelot codes in TKEY; TBPM carries the BPM.
    """
    try:
        from mutagen.wave import WAVE
        from mutagen.id3 import TIT2, TPE1, TALB, TCON, TBPM, TKEY, TDRC, COMM
    except Exception:
        return False
    try:
        w = WAVE(str(path))
        if w.tags is None:
            w.add_tags()
        w.tags.add(TIT2(encoding=3, text=str(entry.get("title") or "")))
        w.tags.add(TPE1(encoding=3, text=str(entry.get("artist") or "")))
        if entry.get("album"):
            w.tags.add(TALB(encoding=3, text=str(entry.get("album"))))
        if entry.get("genre"):
            w.tags.add(TCON(encoding=3, text=str(entry.get("genre"))))
        if entry.get("bpm"):
            w.tags.add(TBPM(encoding=3, text=f'{float(entry["bpm"]):g}'))
        if entry.get("camelot"):
            w.tags.add(TKEY(encoding=3, text=str(entry.get("camelot"))))
        if entry.get("year"):
            w.tags.add(TDRC(encoding=3, text=str(entry.get("year"))))
        comm = f'Camelot {entry.get("camelot", "")} | {float(entry.get("bpm") or 0):g} BPM | Zero export'
        w.tags.add(COMM(encoding=3, lang="eng", desc="", text=comm))
        w.save()
        return True
    except Exception:
        return False


# ---- Rekordbox XML (Zero external-library import format) -------------------

def _location_url(path: str) -> str:
    from urllib.parse import quote
    p = str(path).replace("\\", "/")
    if not p.startswith("/"):
        p = "/" + p
    return "file://localhost" + quote(p, safe="/:")


def write_rekordbox_xml(entries: list, xml_path: Path, playlist_name: str = "Zero Mashups") -> None:
    """Write a Rekordbox-style XML with TRACK, TEMPO, POSITION_MARK and PLAYLIST."""
    root = ET.Element("DJ_PLAYLISTS", {"Version": "1.0.0"})
    ET.SubElement(root, "PRODUCT", {"Name": "rekordbox", "Version": "6.6.4", "Company": "AlphaTheta"})
    coll = ET.SubElement(root, "COLLECTION", {"Entries": str(len(entries))})
    playlists_el = ET.SubElement(root, "PLAYLISTS")
    node_root = ET.SubElement(playlists_el, "NODE", {"Type": "0", "Name": "ROOT", "Count": "1"})
    node_pl = ET.SubElement(node_root, "NODE", {"Name": playlist_name, "Type": "1",
                                               "KeyType": "0", "Entries": str(len(entries))})
    for i, e in enumerate(entries, 1):
        total_time = int(round(float(e.get("duration_sec") or 0.0)))
        tr = ET.SubElement(coll, "TRACK", {
            "TrackID": str(i),
            "Name": str(e.get("title") or ""),
            "Artist": str(e.get("artist") or ""),
            "Album": str(e.get("album") or ""),
            "Genre": str(e.get("genre") or ""),
            "Year": str(int(e.get("year") or 0)),
            "TotalTime": str(total_time),
            "AverageBpm": f"{float(e.get('bpm') or 0.0):.2f}",
            "Tonality": str(e.get("camelot") or ""),
            "Location": _location_url(e.get("filepath") or ""),
        })
        ET.SubElement(tr, "TEMPO", {
            "Inizio": f"{float(e.get('beat_grid_start_sample') or 0) / float(ZERO_SR):.3f}",
            "Bpm": f"{float(e.get('bpm') or 0.0):.2f}",
            "Metro": "4/4",
            "Battito": "1",
        })
        for cp in (e.get("cuepoints") or []):
            ET.SubElement(tr, "POSITION_MARK", {
                "Name": str(cp.get("name") or ""),
                "Type": "0",
                "Start": f"{float(cp.get('sample') or 0) / float(ZERO_SR):.3f}",
                "Num": str(int(cp.get("num") or 0)),
            })
        ET.SubElement(node_pl, "TRACK", {"Key": str(i)})
    ET.indent(root, space="  ")
    tree = ET.ElementTree(root)
    xml_path = Path(xml_path)
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(xml_path), encoding="UTF-8", xml_declaration=True)


# ---- Zero library v1 SQLite database (zero.db) -----------------------------

_ZERO_TABLE_SQL = [
    "CREATE TABLE 'Audio_Data_Entity' ( 'entity_id' TEXT NOT NULL, 'song_entity_id' TEXT, 'data_source_entity_id' TEXT, 'filepath' TEXT, 'file_checksum' TEXT, 'has_procedural_edit' INT, 'procedural_edit_filepath' TEXT, 'av_codec_id' INT, 'av_stream_index' INT, 'av_sample_rate' INT, 'av_sample_format' INT, 'av_channel_count' INT, 'duration_sec' REAL, 'duration_pcm' INT, 'timebase' REAL, 'error' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Catalog_Data_Entity' ('entity_id' TEXT NOT NULL, 'song_entity_id' TEXT, 'data_source_entity_id' TEXT, 'title' TEXT, 'artist' TEXT, 'album' TEXT, 'label' TEXT, 'genre' TEXT, 'year' INT, 'error' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Curation_Data_Entity' ('entity_id' TEXT NOT NULL, 'parent_entity_id' TEXT, 'data_source_entity_id' TEXT, 'tag_links' TEXT, 'playlist_links' TEXT, 'error' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Performance_Data_Entity' ('entity_id' TEXT NOT NULL, 'song_entity_id' TEXT, 'data_source_entity_id' TEXT, 'length_in_samples' INT, 'key' INT, 'bpm' REAL, 'has_beat_grid' INT, 'beat_grid_start_sample' INT, 'cuepoint_links' TEXT, 'error' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Song_Entity' ('entity_id' TEXT NOT NULL, 'origin_id' TEXT, 'catalog_data_entity_id' TEXT, 'performance_data_entity_id' TEXT, 'curation_data_entity_id' TEXT, 'audio_data_entity_id' TEXT, 'analysis_state' INT, 'analysis_progress' REAL, 'has_error' INT, 'error_flags' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Library_Entity' ('entity_id' TEXT NOT NULL, 'name' TEXT, 'song_links' TEXT, 'playlist_links' TEXT, 'curation_data_links' TEXT, 'setting_links' TEXT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Library_Config_Entity' ('entity_id' TEXT NOT NULL, 'entity_counter' INT, 'current_lib_entity_id' TEXT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Setting_Entity' ('entity_id' TEXT NOT NULL, 'library_entity_id' TEXT, 'type' INT, 'i_val' INT, 'b_val' INT, 'f_val' REAL, 'c_val' TEXT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Data_Source_Entity' ('entity_id' TEXT NOT NULL, 'name' TEXT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Cuepoint_Entity' ('entity_id' TEXT NOT NULL, 'performance_entity_id' TEXT, 'name' TEXT, 'num' INT, 'sample' INT, 'is_loop' INT, 'loop_len' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Playlist_Entity' ('entity_id' TEXT NOT NULL, 'name' TEXT, 'ordered_song_links' TEXT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Tag_Entity' ('entity_id' TEXT NOT NULL, 'name' TEXT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Version_Entity' ('entity_id' TEXT NOT NULL, 'major' INT, 'minor' INT, 'hotfix' INT, 'state' INT, 'substate' INT, PRIMARY KEY('entity_id'))",
    "CREATE TABLE 'Migration_Entity' ('entity_id' TEXT NOT NULL, 'src_major' INT, 'src_minor' INT, 'src_hotfix' INT, 'dst_major' INT, 'dst_minor' INT, 'dst_hotfix' INT, 'state' INT, 'substate' INT, PRIMARY KEY('entity_id'))",
]


def write_zero_db(entries: list, db_path: Path,
                  library_name: str = "Zero Mashups",
                  playlist_name: str = "Zero Mashups") -> None:
    """Create a fresh Zero library v1 SQLite DB containing `entries`.

    `entries` need: title, artist, album, label, genre, year, filepath (device
    path!), length_in_samples, duration_sec, sample_rate, channels, codec_id,
    sample_format, checksum, bpm, key (enum int), has_beat_grid,
    beat_grid_start_sample, cuepoints[ {name,num,sample,is_loop,loop_len} ].
    """
    db_path = Path(db_path)
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(db_path))
    cur = db.cursor()
    for stmt in _ZERO_TABLE_SQL:
        cur.execute(stmt)

    lib_eid = _uuid_hex()
    cur.execute("INSERT INTO Data_Source_Entity VALUES('zero', 'Zero Edits')")
    cur.execute("INSERT INTO Data_Source_Entity VALUES('id3', 'ID3 Data')")
    cur.execute("INSERT INTO Library_Config_Entity VALUES(?,?,?)", (_uuid_hex(), 0, lib_eid))
    cur.execute(
        "INSERT INTO Library_Entity VALUES(?,?,?,?,?,?)",
        (lib_eid, library_name, f"Song_Links_{lib_eid}", "Playlist_Links",
         f"Curation_Data_Links_{lib_eid}", f"Setting_Links_{lib_eid}"),
    )
    cur.execute(f"CREATE TABLE 'Song_Links_{lib_eid}' ( 'entity_id' TEXT NOT NULL, PRIMARY KEY('entity_id'))")
    cur.execute("CREATE TABLE 'Playlist_Links' ( 'table_name' TEXT NOT NULL, 'display_name' TEXT, PRIMARY KEY('table_name'))")
    cur.execute(f"CREATE TABLE 'Curation_Data_Links_{lib_eid}' ( 'entity_id' TEXT NOT NULL, PRIMARY KEY('entity_id'))")

    # settings (mirror sdj_library_new defaults + show playlist/albums/labels)
    for stype, ival, bval in [(0, 0, 1), (1, 0, 1), (2, 0, 1), (3, 0, 1),
                              (4, 0, 1), (5, 0, 0), (6, 0, 1), (7, 0, 0)]:
        cur.execute(
            "INSERT INTO Setting_Entity VALUES(?,?,?,?,?,?,?)",
            (_uuid_hex(), lib_eid, stype, ival, bval, 0.0, ""),
        )

    playlist_table = f"Playlist_{_uuid_hex()}"
    if playlist_name:
        cur.execute("INSERT INTO Playlist_Links(table_name, display_name) VALUES(?,?)",
                    (playlist_table, playlist_name))
        cur.execute(f"CREATE TABLE '{playlist_table}' ( 'entity_id' TEXT NOT NULL, 'num' INTEGER, PRIMARY KEY('entity_id'))")

    for i, e in enumerate(entries):
        song_eid = _uuid_hex()
        audio_eid = _uuid_hex()
        cat_eid = _uuid_hex()
        perf_eid = _uuid_hex()
        cur_eid = _uuid_hex()

        cur.execute(
            "INSERT INTO Audio_Data_Entity VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (audio_eid, song_eid, "zero", str(e.get("filepath") or ""),
             str(e.get("checksum") or ""), 0, "",
             int(e.get("codec_id") or 65536), 0,
             int(e.get("sample_rate") or ZERO_SR), int(e.get("sample_format") or 1),
             int(e.get("channels") or 2), float(e.get("duration_sec") or 0.0),
             int(e.get("length_in_samples") or 0), 1.0, 0),
        )
        cur.execute(
            "INSERT INTO Catalog_Data_Entity VALUES(?,?,?,?,?,?,?,?,?,?)",
            (cat_eid, song_eid, "zero", str(e.get("title") or ""),
             str(e.get("artist") or ""), str(e.get("album") or ""),
             str(e.get("label") or ""), str(e.get("genre") or ""),
             int(e.get("year") or 0), 0),
        )
        cur.execute(
            "INSERT INTO Curation_Data_Entity VALUES(?,?,?,?,?,?)",
            (cur_eid, song_eid, "zero", "", "", 0),
        )
        cur.execute(
            "INSERT INTO Performance_Data_Entity VALUES(?,?,?,?,?,?,?,?,?,?)",
            (perf_eid, song_eid, "zero", int(e.get("length_in_samples") or 0),
             int(e.get("key") or 0), float(e.get("bpm") or 0.0),
             1 if e.get("has_beat_grid") else 0,
             int(e.get("beat_grid_start_sample") or 0), "", 0),
        )
        cur.execute(
            "INSERT INTO Song_Entity VALUES(?,?,?,?,?,?,?,?,?,?)",
            (song_eid, str(e.get("origin_id") or ""), cat_eid, perf_eid,
             cur_eid, audio_eid, 5, 1.0, 0, 0),
        )
        cur.execute(f"INSERT INTO Song_Links_{lib_eid} VALUES(?)", (song_eid,))
        cur.execute(f"INSERT INTO Curation_Data_Links_{lib_eid} VALUES(?)", (cur_eid,))
        cur.execute(f"INSERT INTO '{playlist_table}' VALUES(?, ?)", (song_eid, i))

        for num, cp in enumerate(e.get("cuepoints") or []):
            cur.execute(
                "INSERT INTO Cuepoint_Entity VALUES(?,?,?,?,?,?,?)",
                (_uuid_hex(), perf_eid, str(cp.get("name") or ""),
                 int(cp.get("num", num)), int(cp.get("sample") or 0),
                 1 if cp.get("is_loop") else 0, int(cp.get("loop_len") or 0)),
            )

    # Menu_Query (same SELECT as zdj_library_refresh_menu_query_table)
    cur.execute("""
        CREATE TABLE 'Menu_Query' (
            'song_entity_id' TEXT NOT NULL, 'artist' TEXT, 'title' TEXT,
            'genre' TEXT, 'year' INTEGER, 'filepath' TEXT, 'bpm' REAL,
            'key' INTEGER, 'has_error' INTEGER, 'error_flags' INTEGER
        )""")
    cur.execute("""
        INSERT INTO Menu_Query (song_entity_id, artist, title, genre, year,
            filepath, bpm, key, has_error, error_flags)
        SELECT s.entity_id, cat.artist, cat.title, cat.genre, cat.year,
            a.filepath, perf.bpm, perf.key, s.has_error, s.error_flags
        FROM Song_Entity s
        LEFT JOIN Audio_Data_Entity a ON s.entity_id = a.song_entity_id
        LEFT JOIN Catalog_Data_Entity cat ON s.entity_id = cat.song_entity_id
        LEFT JOIN Performance_Data_Entity perf ON s.entity_id = perf.song_entity_id
    """)
    db.commit()
    db.close()


# ---- Top-level export ------------------------------------------------------

def prepare_zero_entry(
    mix: np.ndarray,
    sr: int,
    inst_analysis: dict,
    out_dir: Path,
    *,
    title: str,
    artist: str = "Mashup",
    album: str = "Zero Mashups",
    genre: str = "Mashup",
    label: str = "",
    year: int = 0,
    camelot: str | None = None,
    filename: str | None = None,
    device_music_dir: str = "/media/usb0/ZeroMashups",
    cuepoints: list | None = None,
    bpm: float | None = None,
) -> dict:
    """Write the 44.1k stereo WAV and build a Zero library entry dict."""
    import hashlib

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if (c.isalnum() or c in "-_ .") else "_" for c in title).strip() or "mashup"
    wav_name = filename or (safe.replace(" ", "_") + ".wav")
    if not wav_name.lower().endswith(".wav"):
        wav_name += ".wav"

    audio = write_zero_wav(mix, sr, out_dir / wav_name)
    grid = compute_zero_grid(inst_analysis, ZERO_SR, bpm_override=bpm)
    key_code = camelot or inst_analysis.get("id3_key") or inst_analysis.get("key")
    zero_key = zero_key_enum(key_code)

    cps = []
    if cuepoints:
        for i, cp in enumerate(cuepoints):
            if isinstance(cp, dict):
                cps.append({"name": str(cp.get("name", "")), "num": int(cp.get("num", i)),
                            "sample": int(cp.get("sample", 0)),
                            "is_loop": int(bool(cp.get("is_loop", False))),
                            "loop_len": int(cp.get("loop_len", 0))})
            else:
                cps.append({"name": "", "num": i, "sample": int(cp), "is_loop": 0, "loop_len": 0})
    else:
        cps = [{"name": "Bar 1", "num": 0, "sample": int(grid["beat_grid_start_sample"]),
                "is_loop": 0, "loop_len": 0},
               {"name": "Cue 1", "num": 1, "sample": 0, "is_loop": 0, "loop_len": 0}]

    local_audio = Path(audio["local_path"])
    h = hashlib.sha256()
    with open(local_audio, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)

    entry = {
        "title": title, "artist": artist, "album": album, "label": label,
        "genre": genre, "year": int(year),
        "camelot": str(key_code or ""), "key": zero_key,
        "bpm": grid["bpm"],
        "bpm_source": grid.get("bpm_source"),
        "id3_bpm": inst_analysis.get("id3_bpm"),
        "id3_key": inst_analysis.get("id3_key"),
        "has_beat_grid": grid["has_beat_grid"],
        "beat_grid_start_sample": grid["beat_grid_start_sample"],
        "grid_residual_median_ms": grid["grid_residual_median_ms"],
        "grid_residual_max_ms": grid["grid_residual_max_ms"],
        "grid_drift_warning": bool(
            float(grid.get("grid_residual_median_ms") or 0.0) > float(cfgmod.get("grid_drift_warn_median_ms")) or
            float(grid.get("grid_residual_max_ms") or 0.0) > float(cfgmod.get("grid_drift_warn_max_ms"))),
        "length_in_samples": audio["length_in_samples"],
        "duration_sec": audio["duration_sec"],
        "sample_rate": audio["sample_rate"], "channels": audio["channels"],
        "codec_id": audio["av_codec_id"], "sample_format": audio["av_sample_format"],
        "checksum": h.hexdigest(),
        "peak": audio["peak"],
        "local_audio_path": str(local_audio),
        "filepath": str(Path(device_music_dir) / wav_name).replace("\\", "/"),
        "cuepoints": cps,
    }
    write_wav_id3(local_audio, entry)
    return entry


def export_for_zero(
    mix: np.ndarray,
    sr: int,
    inst_analysis: dict,
    out_dir: Path,
    *,
    title: str,
    artist: str = "Mashup",
    album: str = "Zero Mashups",
    genre: str = "Mashup",
    label: str = "",
    year: int = 0,
    camelot: str | None = None,
    filename: str | None = None,
    device_music_dir: str = "/media/usb0/ZeroMashups",
    cuepoints: list | None = None,
    bpm: float | None = None,
    playlist_name: str = "Zero Mashups",
) -> dict:
    """Export one rendered mix as a Zero-ready package (audio + zero.db + XML)."""
    entry = prepare_zero_entry(
        mix, sr, inst_analysis, out_dir,
        title=title, artist=artist, album=album, genre=genre, label=label,
        year=year, camelot=camelot, filename=filename,
        device_music_dir=device_music_dir, cuepoints=cuepoints, bpm=bpm,
    )
    write_zero_db([entry], Path(out_dir) / "zero.db",
                  library_name=album or "Zero Mashups", playlist_name=playlist_name)
    write_rekordbox_xml([entry], Path(out_dir) / "rekordbox.xml", playlist_name=playlist_name)
    (Path(out_dir) / "manifest.json").write_text(json.dumps(entry, indent=2), encoding="utf-8")
    return entry


def _main(argv=None):
    import argparse
    import soundfile as sf

    try:
        cfg = cfgmod.load_config()
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description="Export a Camelot mashup render for Drift DJ Zero")
    ap.add_argument("--render", required=True, type=Path, help="rendered mix WAV (any sr)")
    ap.add_argument("--analysis", required=True, type=Path, help="instrumental analysis sidecar JSON")
    ap.add_argument("--outdir", required=True, type=Path)
    ap.add_argument("--title", default="Mashup")
    ap.add_argument("--artist", default="Mashup")
    ap.add_argument("--album", default="Zero Mashups")
    ap.add_argument("--genre", default="Mashup")
    ap.add_argument("--year", type=int, default=0)
    ap.add_argument("--camelot", default=None, help="Camelot key code (default: from analysis)")
    ap.add_argument("--bpm", type=float, default=None, help="override bpm")
    ap.add_argument("--id3-source", default=None,
                    help="optional track file to read TBPM/TKEY ID3 tags from (overrides analysis bpm/key)")
    ap.add_argument("--device-music-dir", default=cfg["zero_device_music_dir"],
                    help="path on the Zero where the audio file will live (USB default)")
    ap.add_argument("--playlist", default=cfg["zero_playlist"])
    ap.add_argument("--filename", default=None)
    args = ap.parse_args(argv)

    if not args.render.exists() or not args.render.is_file():
        print(f"error: render file not found: {args.render}", file=sys.stderr)
        return 2
    if not args.analysis.exists() or not args.analysis.is_file():
        print(f"error: analysis file not found: {args.analysis}", file=sys.stderr)
        return 2
    try:
        y, sr = sf.read(str(args.render), dtype="float32")
    except Exception as e:
        print(f"error: cannot read render audio {args.render}: {e}", file=sys.stderr)
        return 2
    if len(y) == 0:
        print(f"error: render audio is empty: {args.render}", file=sys.stderr)
        return 2
    if y.ndim > 1:
        y = y.mean(axis=1)
    try:
        analysis = json.loads(args.analysis.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"error: cannot read analysis JSON {args.analysis}: {e}", file=sys.stderr)
        return 2
    if not isinstance(analysis, dict):
        print(f"error: analysis JSON must be an object: {args.analysis}", file=sys.stderr)
        return 2
    if not (analysis.get("bpm") or analysis.get("id3_bpm")):
        print(f"error: analysis JSON has no bpm field: {args.analysis}", file=sys.stderr)
        return 2
    try:
        if args.id3_source:
            import camelot_mashup as _cm
            _b, _k = _cm.read_id3_hints(args.id3_source)
            if _b:
                analysis["id3_bpm"] = _b
            if _k:
                analysis["id3_key"] = _k
            if _b and args.bpm is None:
                args.bpm = _b
            if _k and args.camelot is None:
                args.camelot = _k
        entry = export_for_zero(
            y, sr, analysis, args.outdir,
            title=args.title, artist=args.artist, album=args.album,
            genre=args.genre, year=args.year, camelot=args.camelot,
            filename=args.filename, device_music_dir=args.device_music_dir,
            bpm=args.bpm, playlist_name=args.playlist,
        )
    except cfgmod.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"error: zero export failed: {e}", file=sys.stderr)
        return 1
    print(json.dumps(entry, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
