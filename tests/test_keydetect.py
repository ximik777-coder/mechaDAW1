import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import keydetect as kd  # noqa: E402
import studio  # noqa: E402

SR = 22050


def _chord(freqs, seconds=1.2, amp=0.3):
    t = np.arange(int(SR * seconds)) / SR
    x = sum(amp * np.sin(2 * np.pi * f * t) for f in freqs)
    return x.astype(np.float32)


CMAJ = _chord([261.63, 329.63, 392.0], 1.2) + _chord([523.25], 1.2)
AMIN = _chord([220.0, 261.63, 329.63], 1.2) + _chord([440.0], 1.2)


class KeyDetectModuleTest(unittest.TestCase):
    def test_detect_c_major(self):
        k = kd.detect_key(CMAJ, SR)
        self.assertEqual(k["tonic"], "C")
        self.assertEqual(k["mode"], "major")
        self.assertGreater(k["confidence"], 0.2)

    def test_detect_a_minor(self):
        k = kd.detect_key(AMIN, SR)
        self.assertEqual(k["tonic"], "A")
        self.assertEqual(k["mode"], "minor")

    def test_detect_silence_returns_none(self):
        self.assertIsNone(kd.detect_key(np.zeros(SR, dtype=np.float32), SR))

    def test_detect_key_file_roundtrip(self):
        tmp = tempfile.mkdtemp()
        try:
            p = os.path.join(tmp, "x.wav")
            sf.write(p, np.stack([CMAJ, CMAJ], axis=1), SR, subtype="FLOAT")
            k = kd.detect_key_file(p)
            self.assertEqual(k["tonic"], "C")
            self.assertIsNone(kd.detect_key_file(os.path.join(tmp, "nope.wav")))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_parse_key_variants(self):
        self.assertEqual(kd.parse_key("Am"), ("A", "minor"))
        self.assertEqual(kd.parse_key("C major"), ("C", "major"))
        self.assertEqual(kd.parse_key("F#m"), ("F#", "minor"))
        self.assertEqual(kd.parse_key("Bb"), ("A#", "major"))
        self.assertIsNone(kd.parse_key(""))
        self.assertIsNone(kd.parse_key("no key here 123"))

    def test_compatible_circle_of_fifths(self):
        C, Am, G, Fis = ("C", "major"), ("A", "minor"), ("G", "major"), ("F#", "major")
        self.assertTrue(kd.compatible(C, C))
        self.assertTrue(kd.compatible(C, Am))
        self.assertTrue(kd.compatible(C, G))
        self.assertFalse(kd.compatible(C, Fis))
        self.assertTrue(kd.compatible(None, C))

    def test_abc_ensure_key_inserts_after_header(self):
        abc = "X:1\nM:4/4\nQ:1/4=128\n|cdef gabc|\n"
        out, changed = kd.abc_ensure_key(abc, ("C", "major"))
        self.assertTrue(changed)
        self.assertIn("K: C", out)
        self.assertTrue(out.index("K: C") < out.index("|cdef"))

    def test_abc_ensure_key_respects_existing(self):
        abc = "X:1\nK: Am\nM:4/4\n|cdef|\n"
        out, changed = kd.abc_ensure_key(abc, ("C", "major"))
        self.assertFalse(changed)
        self.assertEqual(out, abc)

    def test_parse_abc_key(self):
        self.assertEqual(kd.parse_abc_key("X:1\nK: Am\n|cd|\n"), ("A", "minor"))
        self.assertEqual(kd.parse_abc_key("X:1\nK: C\n|cd|\n"), ("C", "major"))
        self.assertIsNone(kd.parse_abc_key("X:1\nM:4/4\n|cd|\n"))


class KeyCheckApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        sf.write(os.path.join(cls.out, "kc1-chunk1.wav"), CMAJ, SR, subtype="FLOAT")
        sf.write(os.path.join(cls.out, "kc1-chunk2.wav"), CMAJ, SR, subtype="FLOAT")
        sf.write(os.path.join(cls.out, "kc1.wav"), CMAJ, SR, subtype="FLOAT")
        studio.save_tracks([{
            "id": "kc1", "title": "Key Test", "key": "C major",
            "chunks": [
                {"tag": "Verse", "url": "/output/kc1-chunk1.wav", "chunk": 1},
                {"tag": "Chorus", "url": "/output/kc1-chunk2.wav", "chunk": 2},
                {"tag": "Score", "url": "/output/kc1-score.abc"},
            ],
        }])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_keycheck_404(self):
        r = self.client.get("/api/tracks/nope/keycheck")
        self.assertEqual(r.status_code, 404)

    def test_keycheck_detects_chunks(self):
        d = self.client.get("/api/tracks/kc1/keycheck").json()
        self.assertEqual(d["key"], "C major")
        self.assertEqual(len(d["chunks"]), 2)
        for row in d["chunks"]:
            self.assertEqual(row["key"], "C major")
        self.assertTrue(d["all_ok"])


if __name__ == "__main__":
    unittest.main()
