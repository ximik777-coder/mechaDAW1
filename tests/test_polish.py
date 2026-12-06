import os
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402

SR = 22050


def _tone(seconds=2.0, freq=220.0, amp=0.4):
    t = np.arange(int(SR * seconds)) / SR
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class StyleKeyHintTest(unittest.TestCase):
    def test_empty_and_none(self):
        self.assertEqual(studio._style_with_key("rock", None), "rock")
        self.assertEqual(studio._style_with_key("rock", {}), "rock")
        self.assertEqual(studio._style_with_key("rock", {"name": ""}), "rock")

    def test_appends_key(self):
        self.assertEqual(studio._style_with_key("rock, 120 bpm", {"name": "A minor"}),
                         "rock, 120 bpm, A minor key")

    def test_strips_trailing_separator(self):
        self.assertEqual(studio._style_with_key("rock, ", {"name": "C major"}),
                         "rock, C major key")


class AbAcceptProjectRebuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _make(self, parent_id="plshp", child_id="plshc"):
        p1, p2, nc = _tone(2.0, 440.0), _tone(2.0, 550.0), _tone(2.0, 660.0)
        sf.write(os.path.join(self.out, f"{parent_id}-chunk1.wav"), p1, SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{parent_id}-chunk2.wav"), p2, SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{parent_id}-final.wav"), np.concatenate([p1, p2]), SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{child_id}-chunk2.wav"), nc, SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{child_id}-final.wav"), nc, SR, subtype="FLOAT")
        parent = {
            "id": parent_id, "title": "Polish Parent", "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest", "abc": "", "seed": "", "format": "WAV 32-bit float",
            "duration": 4.0, "version": 0, "url": f"/output/{parent_id}-final.wav",
            "filename": f"{parent_id}-final.wav",
            "chunks": [
                {"chunk": 1, "tag": "INTRO", "url": f"/output/{parent_id}-chunk1.wav"},
                {"chunk": 2, "tag": "VERSE", "url": f"/output/{parent_id}-chunk2.wav"},
            ],
            "qc": [],
        }
        child = {
            "id": child_id, "title": "Polish Parent (repaint 2)", "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest", "abc": "", "seed": "777", "format": "WAV 32-bit float",
            "duration": 2.0, "version": 0, "url": f"/output/{child_id}-final.wav",
            "filename": f"{child_id}-final.wav",
            "chunks": [{"chunk": 2, "tag": "VERSE", "url": f"/output/{child_id}-chunk2.wav"}],
            "qc": [],
            "origin": {"parent": parent_id, "chunk": 2, "url": f"/output/{child_id}-chunk2.wav",
                       "parent_chunk_url": f"/output/{parent_id}-chunk2.wav",
                       "accepted": False, "rejected": False, "at": "12:00"},
        }
        studio.save_tracks([parent, child])

    def test_accept_rebuilds_project_bundle(self):
        self._make("plshp", "plshc")
        r = self.client.post("/api/tracks/plshp/ab", json={"track_b": "plshc", "decision": "accept"})
        d = r.json()
        self.assertTrue(d.get("ok"), d)
        pdir = os.path.join(self.out, "projects", "plshp")
        self.assertTrue(os.path.isdir(pdir))
        self.assertTrue(os.path.exists(os.path.join(pdir, "project.json")))


if __name__ == "__main__":
    unittest.main()
