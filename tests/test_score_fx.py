"""Stage 7 makeover tests: ABC score API, spectrum endpoint, rebuild fades."""

import os
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "desktop"))
from theme import clip_color, cover_pair  # noqa: E402


def _make_wav(path, sr=22050, seconds=1.0, freq=440.0):
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False)
    data = (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sf.write(path, data, sr, subtype="FLOAT")


class ScoreFxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")

        cls.w1 = os.path.join(cls.out, "fx-chunk1.wav")
        _make_wav(cls.w1, seconds=2.0)
        cls.track = {
            "id": "fxtest01",
            "title": "FX Test",
            "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest",
            "abc": "X:1\nK:Am",
            "seed": "",
            "format": "WAV 32-bit float",
            "duration": 2.0,
            "version": 0,
            "url": "/output/fx-final.wav",
            "filename": "fx-final.wav",
            "chunks": [{"chunk": 1, "tag": "INTRO", "url": "/output/fx-chunk1.wav"}],
            "qc": [],
        }
        studio.save_tracks([cls.track])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_score_get_404(self):
        r = self.client.get("/api/tracks/nope/score")
        self.assertEqual(r.status_code, 404)

    def test_score_get_meta(self):
        d = self.client.get("/api/tracks/fxtest01/score").json()
        self.assertEqual(d["source"], "meta")
        self.assertIn("X:1", d["abc"])

    def test_score_save_writes_file_and_meta(self):
        r = self.client.post("/api/tracks/fxtest01/score",
                             json={"abc": "X:1\nM:4/4\nK:C"}).json()
        self.assertTrue(r["ok"])
        fpath = os.path.join(self.out, "fxtest01-score.abc")
        self.assertTrue(os.path.exists(fpath))
        with open(fpath, "r", encoding="utf-8") as f:
            self.assertIn("M:4/4", f.read())
        tracks = studio.load_tracks()
        self.assertIn("M:4/4", tracks[0]["abc"])
        d = self.client.get("/api/tracks/fxtest01/score").json()
        self.assertEqual(d["source"], "file")

    def test_spectrum_bands(self):
        d = self.client.get("/api/tracks/fxtest01/spectrum").json()
        bands = d["bands"]
        self.assertEqual(len(bands), 48)
        self.assertTrue(all(0.0 <= v <= 1.0 for v in bands))
        r = self.client.get("/api/tracks/nope/spectrum")
        self.assertEqual(r.status_code, 404)

    def test_rebuild_fades(self):
        r = self.client.post("/api/rebuild", json={
            "track_id": "fxtest01", "order": [1], "drop": [],
            "fade_in": 0.5, "fade_out": 0.5}).json()
        self.assertTrue(r["ok"])
        self.assertEqual(r["version"], 1)
        fpath = os.path.join(self.out, "fxtest01-v1.wav")
        self.assertTrue(os.path.exists(fpath))
        data, _sr = sf.read(fpath, dtype="float32")
        self.assertLess(float(np.abs(data[:100]).max()), 0.05)
        self.assertLess(float(np.abs(data[-100:]).max()), 0.05)
        tracks = studio.load_tracks()
        self.assertEqual(tracks[0]["rebuild"]["fade_in"], 0.5)

    def test_clip_color_by_section(self):
        self.assertEqual(clip_color("chorus 1"), "#9B7BE0")
        self.assertEqual(clip_color("VERSE").lower(), "#10b981")
        self.assertEqual(clip_color("Intro"), "#14B8A6")
        self.assertEqual(clip_color("Outro"), "#5B84B1")
        self.assertEqual(clip_color("Pre-Chorus"), "#C6A15B")
        self.assertEqual(clip_color("Кусок 9", 2), "#9B7BE0")

    def test_cover_pair_deterministic(self):
        self.assertEqual(cover_pair("abc"), cover_pair("abc"))
        self.assertNotEqual(cover_pair("abc"), cover_pair("xyz"))


if __name__ == "__main__":
    unittest.main()
