"""Stage 8 tests: 3-band EQ (curve math, STFT apply, rebuild integration)."""

import math
import os
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import eq  # noqa: E402
import studio  # noqa: E402


def _rms(x):
    return float(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def _sine(sr, seconds, freq):
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False)
    return (0.5 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class EqCurveTest(unittest.TestCase):
    def test_curve_at_band_centres(self):
        g = eq.gain_curve(np.array([50.0, 1000.0, 12000.0]), -12.0, 0.0, 6.0)
        self.assertAlmostEqual(g[0], -11.5, delta=0.3)
        self.assertAlmostEqual(g[1], -0.35, delta=0.05)
        self.assertAlmostEqual(g[2], 5.4, delta=0.2)

    def test_neutral_curve_is_zero(self):
        f = np.array([30.0, 250.0, 1000.0, 4000.0, 20000.0])
        self.assertTrue(np.allclose(eq.gain_curve(f, 0.0, 0.0, 0.0), 0.0, atol=1e-9))

    def test_clamp_gains(self):
        self.assertEqual(eq.clamp_gains(99, -99, "abc"), (12.0, -12.0, 0.0))
        self.assertEqual(eq.clamp_gains(-3.5, 1.5, 12.0), (-3.5, 1.5, 12.0))

    def test_is_neutral(self):
        self.assertTrue(eq.is_neutral(0.0, 0.0, 0.0))
        self.assertFalse(eq.is_neutral(0.0, 0.0, 0.1))

    def test_apply_low_cut_on_sine(self):
        sr = 22050
        x = _sine(sr, 2.0, 100.0)
        y = eq.apply(x, sr, -12.0, 0.0, 0.0)
        drop = 20.0 * math.log10(_rms(y) / _rms(x))
        expected = eq.gain_curve(np.array([100.0]), -12.0, 0.0, 0.0)[0]
        self.assertAlmostEqual(drop, expected, delta=1.2)

    def test_apply_high_boost_on_sine(self):
        sr = 22050
        x = _sine(sr, 2.0, 8000.0)
        y = eq.apply(x, sr, 0.0, 0.0, 6.0)
        rise = 20.0 * math.log10(_rms(y) / _rms(x))
        expected = eq.gain_curve(np.array([8000.0]), 0.0, 0.0, 6.0)[0]
        self.assertAlmostEqual(rise, expected, delta=1.2)

    def test_apply_neutral_returns_input(self):
        x = _sine(22050, 0.5, 440.0)
        self.assertIs(eq.apply(x, 22050, 0.0, 0.0, 0.0), x)

    def test_apply_stereo_shape_kept(self):
        sr = 22050
        t = np.linspace(0.0, 1.0, sr, endpoint=False)
        x = np.stack([0.4 * np.sin(2 * np.pi * 100 * t),
                      0.4 * np.sin(2 * np.pi * 100 * t + 0.5)], axis=1).astype(np.float32)
        y = eq.apply(x, sr, -12.0, 0.0, 0.0)
        self.assertEqual(y.shape, x.shape)
        self.assertLess(_rms(y[:, 0]), _rms(x[:, 0]))


class EqRebuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        cls.w1 = os.path.join(cls.out, "eq-chunk1.wav")
        sf.write(cls.w1, _sine(22050, 2.0, 220.0), 22050, subtype="FLOAT")
        cls.track = {
            "id": "eqtest01",
            "title": "EQ Test",
            "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest",
            "abc": "",
            "seed": "",
            "format": "WAV 32-bit float",
            "duration": 2.0,
            "version": 0,
            "url": "/output/eq-final.wav",
            "filename": "eq-final.wav",
            "chunks": [{"chunk": 1, "tag": "INTRO", "url": "/output/eq-chunk1.wav"}],
            "qc": [],
        }
        studio.save_tracks([cls.track])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_rebuild_with_eq_records_and_clamps(self):
        r = self.client.post("/api/rebuild", json={
            "track_id": "eqtest01", "order": [1], "drop": [],
            "eq": {"low": -99, "mid": 0, "high": 99}}).json()
        self.assertTrue(r["ok"])
        self.assertGreaterEqual(r["version"], 1)
        fpath = os.path.join(self.out, f"eqtest01-v{r['version']}.wav")
        self.assertTrue(os.path.exists(fpath))
        tracks = studio.load_tracks()
        eqd = tracks[0]["rebuild"]["eq"]
        self.assertEqual(eqd, {"low": -12.0, "mid": 0.0, "high": 12.0})

    def test_rebuild_without_eq_records_none(self):
        r = self.client.post("/api/rebuild", json={
            "track_id": "eqtest01", "order": [1], "drop": []}).json()
        self.assertTrue(r["ok"])
        tracks = studio.load_tracks()
        self.assertIsNone(tracks[0]["rebuild"]["eq"])

    def test_rebuild_eq_changes_audio(self):
        r = self.client.post("/api/rebuild", json={
            "track_id": "eqtest01", "order": [1], "drop": [],
            "eq": {"low": -12, "mid": 0, "high": 0}}).json()
        self.assertTrue(r["ok"])
        before, _ = sf.read(os.path.join(self.out, "eq-chunk1.wav"), dtype="float32")
        after, _ = sf.read(os.path.join(self.out, "eqtest01-v1.wav"), dtype="float32")
        self.assertLess(_rms(after), _rms(before))


if __name__ == "__main__":
    unittest.main()
