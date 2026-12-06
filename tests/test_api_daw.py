"""Stage 3 DAW API tests: timeline waveform endpoint, rebuild gains,
engines dashboard, terminate safety."""

import os
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402


def _make_wav(path, sr=22050, seconds=1.0, freq=440.0):
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False)
    data = (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sf.write(path, data, sr, subtype="FLOAT")


class DawApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")

        cls.w1 = os.path.join(cls.out, "a-chunk1.wav")
        cls.w2 = os.path.join(cls.out, "a-chunk2.wav")
        _make_wav(cls.w1, seconds=1.0)
        _make_wav(cls.w2, seconds=2.0, freq=220.0)

        cls.track = {
            "id": "dawtest01",
            "title": "DAW Test",
            "style": "cyberpunk-rock, 96 bpm",
            "lyrics": "[Verse]\ntest",
            "abc": "",
            "seed": "",
            "format": "WAV 32-bit float",
            "duration": 3.0,
            "version": 0,
            "url": "/output/a-glued.wav",
            "filename": "a-glued.wav",
            "liked": False,
            "chunks": [
                {"chunk": 1, "tag": "INTRO", "url": "/output/a-chunk1.wav"},
                {"chunk": 2, "tag": "VERSE", "url": "/output/a-chunk2.wav"},
            ],
            "qc": [],
        }
        studio.save_tracks([cls.track])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_timeline_peaks_and_bpm(self):
        r = self.client.get("/api/tracks/dawtest01/timeline")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["bpm"], 96.0)
        self.assertEqual(d["beats_per_bar"], 4)
        self.assertEqual(len(d["chunks"]), 2)
        c1, c2 = d["chunks"]
        self.assertEqual(len(c1["peaks"]), 240)
        self.assertTrue(all(0.0 <= p <= 1.0 for p in c1["peaks"]))
        self.assertEqual(c1["start"], 0.0)
        self.assertAlmostEqual(c2["start"], c1["dur"], places=2)
        self.assertAlmostEqual(d["duration"], c1["dur"] + c2["dur"], places=2)
        self.assertEqual(c1["tag"], "INTRO")

    def test_timeline_missing_track_404(self):
        self.assertEqual(self.client.get("/api/tracks/nope/timeline").status_code, 404)

    def test_rebuild_with_gains(self):
        r = self.client.post("/api/rebuild", json={
            "track_id": "dawtest01", "order": [1, 2], "drop": [],
            "gains": {"1": 0.5, "2": 1.0}})
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["version"], 1)
        nname = d["url"].split("/")[-1]
        self.assertTrue(os.path.exists(os.path.join(self.out, nname)))
        tracks = studio.load_tracks()
        t = next(x for x in tracks if x["id"] == "dawtest01")
        self.assertEqual(t["rebuild"]["gains"], {"1": 0.5})
        info1 = sf.info(self.w1)
        info_new = sf.info(os.path.join(self.out, nname))
        self.assertAlmostEqual(info_new.duration, info1.duration + sf.info(self.w2).duration, delta=2.0)

    def test_engines_structure(self):
        r = self.client.get("/api/engines")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        names = [e["name"] for e in d["engines"]]
        self.assertEqual(names, ["YuE2 CUDA Engine", "ACE-Step Engine", "MiniMax Engine", "Studio"])
        for e in d["engines"]:
            self.assertIn("port", e)
            self.assertIn("healthy", e)
            self.assertIn("pid", e)
        self.assertIn("gpu", d)
        self.assertIn("gpu_procs", d)

    def test_terminate_safety(self):
        self.assertEqual(self.client.post("/api/engine/terminate", json={"pid": 0}).status_code, 400)
        self.assertEqual(self.client.post("/api/engine/terminate", json={"pid": os.getpid()}).status_code, 400)
        self.assertEqual(self.client.post("/api/engine/terminate", json={"pid": 999999}).status_code, 403)


if __name__ == "__main__":
    unittest.main()
