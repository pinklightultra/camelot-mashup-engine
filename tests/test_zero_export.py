import json
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import zero_export as ze
import camelot_mashup as cm


class TestZeroExport(unittest.TestCase):
    def test_zero_key_enum(self):
        # Spot-check against zdj_library_key_t enum in zero-sdk zdj_library.h
        self.assertEqual(ze.zero_key_enum("6A"), 24)   # GM / ZDJ_LIBRARY_KEY_GM
        self.assertEqual(ze.zero_key_enum("1A"), 4)    # ABM
        self.assertEqual(ze.zero_key_enum("4B"), 3)    # AB
        self.assertEqual(ze.zero_key_enum("1B"), 5)    # B
        self.assertEqual(ze.zero_key_enum("11B"), 1)   # A
        self.assertEqual(ze.zero_key_enum("8A"), 2)    # AM
        self.assertEqual(ze.zero_key_enum("8B"), 9)    # C
        self.assertEqual(ze.zero_key_enum("10B"), 11)  # D
        self.assertEqual(ze.zero_key_enum("11A"), 22)  # FSM
        self.assertEqual(ze.zero_key_enum("bogus"), 0)

    def test_compute_zero_grid_synthetic(self):
        # 120 BPM, first downbeat at 0.5s, 16 bars
        dbs = 0.5 + np.arange(16) * 2.0
        analysis = {"bpm": 120, "downbeats": list(dbs)}
        g = ze.compute_zero_grid(analysis)
        self.assertAlmostEqual(g["bpm"], 120.0, places=3)
        self.assertEqual(g["beat_grid_start_sample"], int(round(0.5 * 44100)))
        self.assertTrue(g["has_beat_grid"])
        self.assertLessEqual(g["grid_residual_max_ms"], 0.01)
        # Verify against Zero's own math:
        # samples_per_bar = sr*60 / (bpm/4); sample = start + bar*samples_per_bar
        spb = 44100 * 60.0 / (g["bpm"] / 4.0)
        for i, t in enumerate(dbs):
            self.assertAlmostEqual(g["beat_grid_start_sample"] + i * spb,
                                   t * 44100, delta=1.0)

    def test_write_zero_wav_and_export(self):
        sr_in = 22050
        t = np.arange(int(2.0 * sr_in)) / sr_in
        mix = (0.4 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
        dbs = 0.25 + np.arange(8) * 2.0  # 120 BPM
        analysis = {"bpm": 120, "key": "6A", "downbeats": list(dbs)}

        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            entry = ze.export_for_zero(
                mix, sr_in, analysis, out,
                title="Test Mashup", artist="Tester", album="Zero Mashups",
                genre="Mashup", year=2026, filename="test_mashup.wav",
                device_music_dir="/media/usb0/ZeroMashups",
            )
            import soundfile as sf
            info = sf.info(str(out / "test_mashup.wav"))
            self.assertEqual(info.samplerate, 44100)
            self.assertEqual(info.channels, 2)
            self.assertEqual(info.subtype, "PCM_16")
            self.assertEqual(info.frames, entry["length_in_samples"])
            self.assertEqual(entry["length_in_samples"], int(round(2.0 * 44100)))
            self.assertTrue((out / "zero.db").exists())
            self.assertTrue((out / "rekordbox.xml").exists())
            self.assertTrue((out / "manifest.json").exists())

            # zero.db schema/value checks
            db = sqlite3.connect(str(out / "zero.db"))
            db.row_factory = sqlite3.Row
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for tbl in ["Audio_Data_Entity", "Catalog_Data_Entity", "Curation_Data_Entity",
                        "Performance_Data_Entity", "Song_Entity", "Library_Entity",
                        "Library_Config_Entity", "Setting_Entity", "Data_Source_Entity",
                        "Cuepoint_Entity", "Playlist_Entity", "Tag_Entity",
                        "Version_Entity", "Migration_Entity", "Menu_Query", "Playlist_Links"]:
                self.assertIn(tbl, tables, tbl)
            perf = dict(db.execute("SELECT * FROM Performance_Data_Entity").fetchone())
            self.assertEqual(perf["key"], 24)
            self.assertAlmostEqual(perf["bpm"], 120.0, places=2)
            self.assertEqual(perf["has_beat_grid"], 1)
            self.assertEqual(perf["beat_grid_start_sample"], int(round(0.25 * 44100)))
            self.assertEqual(perf["length_in_samples"], entry["length_in_samples"])
            self.assertEqual(perf["data_source_entity_id"], "zero")
            self.assertEqual(perf["cuepoint_links"], "")
            audio = dict(db.execute("SELECT * FROM Audio_Data_Entity").fetchone())
            self.assertEqual(audio["filepath"], "/media/usb0/ZeroMashups/test_mashup.wav")
            self.assertEqual(audio["av_sample_rate"], 44100)
            self.assertEqual(audio["av_channel_count"], 2)
            self.assertEqual(audio["av_codec_id"], 65536)
            song = dict(db.execute("SELECT * FROM Song_Entity").fetchone())
            self.assertEqual(song["analysis_state"], 5)
            self.assertEqual(song["audio_data_entity_id"], audio["entity_id"])
            self.assertEqual(song["performance_data_entity_id"], perf["entity_id"])
            cat = dict(db.execute("SELECT * FROM Catalog_Data_Entity").fetchone())
            self.assertEqual(cat["title"], "Test Mashup")
            # song linked into library's Song_Links table
            lib = dict(db.execute("SELECT * FROM Library_Entity").fetchone())
            links = list(db.execute(f"SELECT entity_id FROM '{lib['song_links']}'"))
            self.assertEqual(len(links), 1)
            self.assertEqual(links[0][0], song["entity_id"])
            # playlist table + row
            pl_link = db.execute("SELECT table_name, display_name FROM Playlist_Links").fetchone()
            self.assertIsNotNone(pl_link)
            self.assertEqual(pl_link[1], "Zero Mashups")
            pl_rows = list(db.execute(f"SELECT entity_id, num FROM '{pl_link[0]}'"))
            self.assertEqual(len(pl_rows), 1)
            self.assertEqual(pl_rows[0][0], song["entity_id"])
            self.assertEqual(pl_rows[0][1], 0)
            # cuepoints
            cps = list(db.execute("SELECT * FROM Cuepoint_Entity ORDER BY num"))
            self.assertEqual(len(cps), 2)
            self.assertEqual(cps[0]["performance_entity_id"], perf["entity_id"])
            # Menu_Query populated via same SELECT as SDK
            mq = db.execute("SELECT count(*) FROM Menu_Query").fetchone()[0]
            self.assertEqual(mq, 1)
            db.close()

            # Rekordbox XML structural checks (zdj_fs_path_is_rb_xml_library)
            root = ET.parse(str(out / "rekordbox.xml")).getroot()
            self.assertEqual(root.tag, "DJ_PLAYLISTS")
            self.assertIsNotNone(root.find("PRODUCT"))
            coll = root.find("COLLECTION")
            self.assertIsNotNone(coll)
            tr = coll.find("TRACK")
            self.assertEqual(tr.get("Name"), "Test Mashup")
            self.assertEqual(tr.get("Tonality"), "6A")
            self.assertEqual(float(tr.get("AverageBpm")), 120.0)
            self.assertIn("file://localhost/media/usb0/ZeroMashups/test_mashup.wav",
                          tr.get("Location"))
            tempo = tr.find("TEMPO")
            self.assertIsNotNone(tempo)
            self.assertEqual(tempo.get("Metro"), "4/4")
            self.assertEqual(len(tr.findall("POSITION_MARK")), 2)

            # manifest JSON round-trips
            man = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(man["title"], "Test Mashup")
            self.assertIn("grid_drift_warning", man)
            self.assertIsInstance(man["grid_drift_warning"], bool)

    def test_id3_normalize_and_read(self):
        self.assertEqual(cm.normalize_camelot_key("6a"), "6A")
        self.assertEqual(cm.normalize_camelot_key("Gm"), "6A")
        self.assertEqual(cm.normalize_camelot_key("F#m"), "11A")
        self.assertEqual(cm.normalize_camelot_key("Abmin"), "1A")
        self.assertEqual(cm.normalize_camelot_key("G#maj"), "4B")
        self.assertEqual(cm.normalize_camelot_key("bogus"), None)

        sr = 16000
        t = np.arange(int(1.0 * sr)) / sr
        y = (0.2 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "tagged.wav"
            import soundfile as sf
            sf.write(str(p), y, sr, subtype="PCM_16")
            from mutagen.wave import WAVE
            from mutagen.id3 import TBPM, TKEY
            w = WAVE(str(p))
            w.add_tags()
            w.tags.add(TBPM(encoding=3, text="127"))
            w.tags.add(TKEY(encoding=3, text="6A"))
            w.save()
            b, k = cm.read_id3_hints(p)
            self.assertEqual(b, 127.0)
            self.assertEqual(k, "6A")

    def test_zero_export_prefers_id3_tags_and_writes_tags(self):
        sr_in = 22050
        t = np.arange(int(1.0 * sr_in)) / sr_in
        mix = (0.3 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
        bpm = 127.0
        bar = 240.0 / bpm
        dbs = 0.5 + np.arange(8) * bar
        analysis = {
            "bpm": 129, "key": "9B",            # intentionally wrong detections
            "id3_bpm": 127.0, "id3_key": "6A",   # ID3 truth
            "downbeats": list(dbs),
        }
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            e = ze.export_for_zero(mix, sr_in, analysis, out, title="ID3 Test",
                                   filename="id3_test.wav")
            self.assertEqual(e["bpm"], 127.0)
            self.assertEqual(e["bpm_source"], "id3_bpm")
            self.assertEqual(e["camelot"], "6A")
            self.assertEqual(e["key"], 24)
            self.assertLessEqual(e["grid_residual_max_ms"], 1.0)
            # exported WAV carries ID3 tags for Zero's 'id3' data source
            from mutagen.wave import WAVE
            w = WAVE(str(out / "id3_test.wav"))
            self.assertIsNotNone(w.tags)
            tags = {k: str(v) for k, v in w.tags.items()}
            self.assertEqual(tags["TKEY"], "6A")
            self.assertEqual(tags["TBPM"], "127")
            # zero.db stores the ID3-derived key/bpm
            db = sqlite3.connect(str(out / "zero.db"))
            perf = db.execute("SELECT key, bpm FROM Performance_Data_Entity").fetchone()
            self.assertEqual(perf[0], 24)
            self.assertAlmostEqual(perf[1], 127.0, places=2)
            db.close()


if __name__ == "__main__":
    unittest.main()
