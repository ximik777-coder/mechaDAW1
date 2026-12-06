"""Stage 4 tests: honest resampler, gentle beat-grid silence trim,
stutter QC detector, safe zip extraction + sha256 helpers."""

import io
import os
import sys
import tempfile
import unittest
import zipfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402
import download_all  # noqa: E402


def _sine(sr, seconds, freq=440.0, amp=0.3):
    t = np.linspace(0.0, seconds, int(sr * seconds), endpoint=False)
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)[:, None]


class TestResampler(unittest.TestCase):
    def test_duration_preserved(self):
        d, sr = studio._fit_sample_rate(_sine(44100, 2.0), 44100, 22050)
        self.assertEqual(sr, 22050)
        self.assertAlmostEqual(len(d) / sr, 2.0, delta=0.002)

    def test_upsample_duration(self):
        d, sr = studio._fit_sample_rate(_sine(22050, 1.5), 22050, 44100)
        self.assertEqual(sr, 44100)
        self.assertAlmostEqual(len(d) / sr, 1.5, delta=0.002)

    def test_unity_gain_dc(self):
        d, _ = studio._fit_sample_rate(np.full((44100, 2), 0.5, dtype=np.float32), 44100, 22050)
        self.assertLess(abs(float(d.mean()) - 0.5), 0.01)

    def test_shape_correlation(self):
        ref = _sine(44100, 1.0)[::2]
        d, _ = studio._fit_sample_rate(_sine(44100, 1.0), 44100, 22050)
        n = min(len(ref), len(d))
        c = float(np.corrcoef(ref[:n, 0], d[:n, 0])[0, 1])
        self.assertGreater(c, 0.99)

    def test_same_sr_noop(self):
        src = _sine(44100, 0.5)
        d, sr = studio._fit_sample_rate(src, 44100, 44100)
        self.assertIs(d, src)
        self.assertEqual(sr, 44100)


class TestGentleTrim(unittest.TestCase):
    def _song_with_gap(self, sr, gap_s, bpm=120.0):
        music = _sine(sr, 10.0, freq=220.0, amp=0.3)
        silence = np.zeros((int(gap_s * sr), 1), dtype=np.float32)
        return np.concatenate([music, silence, music], axis=0), bpm

    def test_long_gap_shortened_on_grid(self):
        sr = 22050
        data, bpm = self._song_with_gap(sr, gap_s=6.0)
        out = studio._trim_silence_gaps(data.copy(), sr, bpm=bpm)
        removed = (len(data) - len(out)) / sr
        self.assertGreater(removed, 2.0)
        self.assertLess(removed, 3.5)

    def test_short_musical_pause_untouched(self):
        sr = 22050
        data, bpm = self._song_with_gap(sr, gap_s=1.5)
        out = studio._trim_silence_gaps(data.copy(), sr, bpm=bpm)
        self.assertEqual(len(out), len(data))

    def test_no_silence_untouched(self):
        sr = 22050
        data = _sine(sr, 8.0)
        out = studio._trim_silence_gaps(data.copy(), sr, bpm=120.0)
        self.assertEqual(len(out), len(data))

    def test_kept_silence_on_beat_grid(self):
        sr = 22050
        data, bpm = self._song_with_gap(sr, gap_s=9.0, bpm=120.0)
        out = studio._trim_silence_gaps(data.copy(), sr, bpm=bpm)
        removed = (len(data) - len(out)) / sr
        beat = 60.0 / bpm / 2.0
        self.assertAlmostEqual(removed % beat, 0.0, delta=0.05)


class TestStutterDetector(unittest.TestCase):
    def test_detects_stutter(self):
        sr = 22050
        music = _sine(sr, 1.0, freq=317.0)
        rng = np.random.RandomState(7)
        buf = (0.4 * rng.randn(int(0.03 * sr))).astype(np.float32)[:, None]
        stuck = np.tile(buf, (25, 1))
        data = np.concatenate([music, stuck, music], axis=0)
        times = studio._detect_stutter(data, sr)
        self.assertTrue(times)
        self.assertTrue(any(0.9 <= t <= 1.9 for t in times))

    def test_clean_music_not_flagged(self):
        sr = 22050
        t = np.linspace(0.0, 3.0, int(sr * 3.0), endpoint=False)
        vib = 0.3 * np.sin(2 * np.pi * 220 * t * (1 + 0.01 * np.sin(2 * np.pi * 5 * t)))
        data = vib.astype(np.float32)[:, None]
        self.assertEqual(studio._detect_stutter(data, sr), [])

    def test_silence_not_flagged(self):
        sr = 22050
        self.assertEqual(studio._detect_stutter(np.zeros((sr * 3, 1), dtype=np.float32), sr), [])


class TestDownloadSafety(unittest.TestCase):
    def test_safe_extract_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            evil = io.BytesIO()
            with zipfile.ZipFile(evil, "w") as z:
                z.writestr("../evil.txt", "boom")
            evil.seek(0)
            with zipfile.ZipFile(evil) as z:
                with self.assertRaises(RuntimeError):
                    download_all.safe_extract(z, tmp)
            self.assertFalse(os.path.exists(os.path.join(os.path.dirname(tmp), "evil.txt")))

    def test_safe_extract_normal(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = io.BytesIO()
            with zipfile.ZipFile(good, "w") as z:
                z.writestr("sub/ok.txt", "fine")
            good.seek(0)
            with zipfile.ZipFile(good) as z:
                download_all.safe_extract(z, tmp)
            self.assertTrue(os.path.exists(os.path.join(tmp, "sub", "ok.txt")))

    def test_sha256_known_vector(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "x.bin")
            with open(p, "wb") as f:
                f.write(b"hello world")
            self.assertEqual(download_all.sha256_of(p),
                             "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9")

    def test_manifest_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.getcwd()
            os.chdir(tmp)
            try:
                self.assertEqual(download_all._manifest_load(), {})
                download_all._manifest_save({"a": "b"})
                self.assertEqual(download_all._manifest_load(), {"a": "b"})
            finally:
                os.chdir(old)


class TestJobsPersistence(unittest.TestCase):
    def test_snapshot_restore(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            old_db = studio.JOBS_DB
            studio.JOBS_DB = os.path.join(tmp, "jobs.db")
            try:
                studio.ACTIVE_JOBS["t1"] = {"id": "t1", "title": "Song", "stage": "Кусок 2/8: вокал"}
                studio._jobs_snapshot()
                studio.ACTIVE_JOBS.clear()
                studio._jobs_restore()
                j = studio.ACTIVE_JOBS.get("t1")
                self.assertIsNotNone(j)
                self.assertEqual(j["stage"], "Прервано перезапуском студии")
                self.assertIn("failed_at", j)
                self.assertEqual(j["title"], "Song")
                studio.ACTIVE_JOBS.clear()
            finally:
                studio.JOBS_DB = old_db


if __name__ == "__main__":
    unittest.main()
