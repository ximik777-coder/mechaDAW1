"""Stage 9 tests: Audio Repair Engine (detectors, declick, scan/apply API)."""

import os
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import repair  # noqa: E402
import studio  # noqa: E402

SR = 22050


def _tone(seconds=2.0, freq=220.0, amp=0.4):
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class RepairDetectorTest(unittest.TestCase):
    def test_clean_tone_has_no_issues(self):
        self.assertEqual(repair.scan(_tone(), SR), [])

    def test_click_detected_and_fixed(self):
        x = _tone()
        x[1000] = 0.9
        issues = repair.detect_clicks(x, SR)
        self.assertEqual(len(issues), 1)
        self.assertAlmostEqual(issues[0]["t"], 1000 / SR, delta=0.002)
        self.assertEqual(issues[0]["type"], "click")
        y = repair.declick(x, SR, issues[0]["t"])
        self.assertEqual(repair.detect_clicks(y, SR), [])
        self.assertAlmostEqual(float(np.sqrt(np.mean(y.astype(np.float64) ** 2))),
                               float(np.sqrt(np.mean(x.astype(np.float64) ** 2))),
                               delta=0.01)

    def test_smooth_attack_not_flagged(self):
        x = _tone()
        for i in range(5000, 5030):
            x[i] = x[5000] + (i - 5000) * (0.4 / 30)
        self.assertEqual(repair.detect_clicks(x, SR), [])

    def test_clipping_detected(self):
        x = _tone()
        x[5000:5020] = 1.0
        issues = repair.detect_clipping(x, SR)
        self.assertEqual(len(issues), 1)
        self.assertAlmostEqual(issues[0]["t"], 5000 / SR, delta=0.002)
        self.assertEqual(issues[0]["conf"], 1.0)

    def test_dropout_detected(self):
        x = _tone()
        x[30000:int(30000 + 0.5 * SR)] = 0.0
        issues = repair.detect_dropouts(x, SR)
        self.assertEqual(len(issues), 1)
        self.assertAlmostEqual(issues[0]["t"], 30000 / SR, delta=0.15)
        self.assertEqual(issues[0]["type"], "dropout")

    def test_scan_sorted_by_time(self):
        x = _tone(seconds=3.0)
        x[1000] = 0.9
        x[50000] = -0.9
        issues = repair.scan(x, SR)
        ts = [i["t"] for i in issues]
        self.assertEqual(ts, sorted(ts))
        self.assertGreaterEqual(len(issues), 2)


class RepairApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        x = _tone(2.0)
        x[1000] = 0.9
        sf.write(os.path.join(cls.out, "rep-chunk1.wav"), x, SR, subtype="FLOAT")
        sf.write(os.path.join(cls.out, "rep-final.wav"), x, SR, subtype="FLOAT")
        cls.track = {
            "id": "reptest01",
            "title": "Repair Test",
            "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest",
            "abc": "",
            "seed": "",
            "format": "WAV 32-bit float",
            "duration": 2.0,
            "version": 0,
            "url": "/output/rep-final.wav",
            "filename": "rep-final.wav",
            "chunks": [{"chunk": 1, "tag": "INTRO", "url": "/output/rep-chunk1.wav"}],
            "qc": [],
        }
        studio.save_tracks([cls.track])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_scan_404(self):
        r = self.client.get("/api/tracks/nope/repair")
        self.assertEqual(r.status_code, 404)

    def test_scan_finds_clicks_in_final_and_chunk(self):
        d = self.client.get("/api/tracks/reptest01/repair").json()
        clicks = [i for i in d["issues"] if i["type"] == "click"]
        wheres = {i["where"] for i in clicks}
        self.assertIn("chunk 1", wheres)
        self.assertTrue(wheres <= {"final", "chunk 1"})
        self.assertGreaterEqual(len(clicks), 1)

    def test_apply_declick_creates_version(self):
        d = self.client.get("/api/tracks/reptest01/repair").json()
        times = [i["t"] for i in d["issues"] if i["type"] == "click" and i["where"] == "final"]
        r = self.client.post("/api/tracks/reptest01/repair", json={"times": times}).json()
        self.assertTrue(r["ok"])
        self.assertGreaterEqual(r["version"], 1)
        self.assertEqual(r["fixed"], len(times))
        fpath = os.path.join(self.out, f"reptest01-v{r['version']}.wav")
        self.assertTrue(os.path.exists(fpath))
        data, _sr = sf.read(fpath, dtype="float32")
        self.assertEqual(repair.detect_clicks(data, SR), [])
        tracks = studio.load_tracks()
        self.assertEqual(tracks[0]["filename"], f"reptest01-v{r['version']}.wav")
        self.assertEqual(len(tracks[0]["repairs"]), 1)
        d2 = self.client.get("/api/tracks/reptest01/repair").json()
        final_clicks = [i for i in d2["issues"] if i["where"] == "final" and i["type"] == "click"]
        self.assertEqual(final_clicks, [])

    def test_apply_empty_times_rejected(self):
        r = self.client.post("/api/tracks/reptest01/repair", json={"times": []}).json()
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
