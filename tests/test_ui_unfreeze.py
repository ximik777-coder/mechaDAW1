"""Delete-endpoint contract + UI-unfreeze regression (Stage 28.1).

The desktop shell used to call the backend synchronously on the Qt UI thread
(timeline/spectrum/engines/generate), freezing the window for up to 6-8 s.
The backend /api/tracks/{id} delete used to swallow file-removal errors, so a
locked wav vanished from the library but stayed on disk with no explanation.
"""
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


class DeleteTrackEndpointTest(unittest.TestCase):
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

    def _add_track(self, tid="delme"):
        fname = f"{tid}-final.wav"
        sf.write(os.path.join(self.out, fname), _tone(), SR, subtype="FLOAT")
        studio.save_tracks([{
            "id": tid, "title": "Deletable", "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest", "abc": "", "seed": "", "format": "WAV 32-bit float",
            "duration": 2.0, "version": 0, "url": f"/output/{fname}", "filename": fname,
            "chunks": [], "qc": [],
        }])

    def test_delete_reports_found_and_file_removed(self):
        self._add_track("delme1")
        self.assertTrue(os.path.exists(os.path.join(self.out, "delme1-final.wav")))
        r = self.client.delete("/api/tracks/delme1")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["found"])
        self.assertTrue(body["file_removed"])
        self.assertEqual(body["file_error"], "")
        self.assertFalse(os.path.exists(os.path.join(self.out, "delme1-final.wav")))
        self.assertEqual(studio.load_tracks(), [])

    def test_delete_unknown_track_reports_not_found(self):
        self._add_track("delme2")
        r = self.client.delete("/api/tracks/no-such-id")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["found"])
        self.assertFalse(body["file_removed"])
        # the existing track must survive a delete of a wrong id
        self.assertEqual([t["id"] for t in studio.load_tracks()], ["delme2"])

    def test_delete_missing_file_still_removes_entry(self):
        self._add_track("delme3")
        os.remove(os.path.join(self.out, "delme3-final.wav"))
        r = self.client.delete("/api/tracks/delme3")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["found"])
        self.assertTrue(body["file_removed"])  # nothing to remove -> no error
        self.assertEqual(studio.load_tracks(), [])

    def test_clear_tracks_reports_counts(self):
        self._add_track("clr1")
        prev = studio.load_tracks()
        fname = "clr2-final.wav"
        sf.write(os.path.join(self.out, fname), _tone(), SR, subtype="FLOAT")
        studio.save_tracks(prev + [{
            "id": "clr2", "title": "Deletable 2", "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest", "abc": "", "seed": "", "format": "WAV 32-bit float",
            "duration": 2.0, "version": 0, "url": f"/output/{fname}", "filename": fname,
            "chunks": [], "qc": [],
        }])
        r = self.client.delete("/api/tracks")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["removed"], 2)
        self.assertEqual(body["locked"], 0)
        self.assertEqual(studio.load_tracks(), [])


if __name__ == "__main__":
    unittest.main()
