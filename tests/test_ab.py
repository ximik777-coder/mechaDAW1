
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


class ABApiTest(unittest.TestCase):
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

    def _make(self, parent_id="abp1", child_id="abc1"):
        p1 = _tone(2.0, 440.0)
        p2 = _tone(2.0, 550.0)
        nc = _tone(2.0, 660.0)
        sf.write(os.path.join(self.out, f"{parent_id}-chunk1.wav"), p1, SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{parent_id}-chunk2.wav"), p2, SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{parent_id}-final.wav"), np.concatenate([p1, p2]), SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{child_id}-chunk2.wav"), nc, SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, f"{child_id}-final.wav"), nc, SR, subtype="FLOAT")
        parent = {
            "id": parent_id,
            "title": "AB Parent",
            "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest",
            "abc": "",
            "seed": "",
            "format": "WAV 32-bit float",
            "duration": 4.0,
            "version": 0,
            "url": f"/output/{parent_id}-final.wav",
            "filename": f"{parent_id}-final.wav",
            "chunks": [
                {"chunk": 1, "tag": "INTRO", "url": f"/output/{parent_id}-chunk1.wav"},
                {"chunk": 2, "tag": "VERSE", "url": f"/output/{parent_id}-chunk2.wav"},
            ],
            "qc": [],
        }
        child = {
            "id": child_id,
            "title": "AB Parent (repaint 2)",
            "style": "rock, 120 bpm",
            "lyrics": "[Verse]\ntest",
            "abc": "",
            "seed": "777",
            "format": "WAV 32-bit float",
            "duration": 2.0,
            "version": 0,
            "url": f"/output/{child_id}-final.wav",
            "filename": f"{child_id}-final.wav",
            "chunks": [{"chunk": 2, "tag": "VERSE", "url": f"/output/{child_id}-chunk2.wav"}],
            "qc": [],
            "origin": {
                "parent": parent_id,
                "chunk": 2,
                "url": f"/output/{child_id}-chunk2.wav",
                "parent_chunk_url": f"/output/{parent_id}-chunk2.wav",
                "accepted": False,
                "rejected": False,
                "at": "12:00",
            },
        }
        studio.save_tracks([parent, child])
        return parent, child

    def test_list_404(self):
        r = self.client.get("/api/tracks/nope/ab")
        self.assertEqual(r.status_code, 404)

    def test_list_shows_pending_candidate(self):
        self._make("ablist", "ablistc")
        d = self.client.get("/api/tracks/ablist/ab").json()
        cands = d["candidates"]
        self.assertEqual(len(cands), 1)
        c = cands[0]
        self.assertEqual(c["id"], "ablistc")
        self.assertEqual(c["chunk"], 2)
        self.assertEqual(c["url"], "/output/ablistc-chunk2.wav")
        self.assertEqual(c["parent_chunk_url"], "/output/ablist-chunk2.wav")

    def test_decide_unknown_candidate(self):
        self._make("abunk", "abunkc")
        r = self.client.post("/api/tracks/abunk/ab", json={"track_b": "nope", "decision": "reject"})
        d = r.json()
        self.assertFalse(d.get("ok"))

    def test_decide_bad_decision(self):
        self._make("abbad", "abbadc")
        r = self.client.post("/api/tracks/abbad/ab", json={"track_b": "abbadc", "decision": "maybe"})
        d = r.json()
        self.assertFalse(d.get("ok"))

    def test_reject_marks_candidate(self):
        self._make("abrej", "abrejc")
        ppath = os.path.join(self.out, "abrej-chunk2.wav")
        with open(ppath, "rb") as fh:
            before = fh.read()
        r = self.client.post("/api/tracks/abrej/ab", json={"track_b": "abrejc", "decision": "reject"})
        d = r.json()
        self.assertTrue(d.get("ok"))
        self.assertEqual(d.get("decision"), "reject")
        with open(ppath, "rb") as fh:
            self.assertEqual(fh.read(), before)
        tracks = studio.load_tracks()
        child = next(x for x in tracks if x["id"] == "abrejc")
        self.assertTrue(child["origin"]["rejected"])
        d2 = self.client.get("/api/tracks/abrej/ab").json()
        self.assertEqual(d2["candidates"], [])

    def test_accept_replaces_chunk_and_reglues(self):
        self._make("abacc", "abaccc")
        ppath = os.path.join(self.out, "abacc-chunk2.wav")
        cpath = os.path.join(self.out, "abaccc-chunk2.wav")
        child_audio, sr_c = sf.read(cpath, always_2d=True)
        r = self.client.post("/api/tracks/abacc/ab", json={"track_b": "abaccc", "decision": "accept"})
        d = r.json()
        self.assertTrue(d.get("ok"), d)
        self.assertEqual(d.get("chunk"), 2)
        self.assertEqual(d.get("version"), 1)
        got, sr_p = sf.read(ppath, always_2d=True)
        self.assertEqual(sr_p, sr_c)
        self.assertEqual(got.shape, child_audio.shape)
        np.testing.assert_allclose(got, child_audio, atol=1e-6)
        bak = os.path.join(self.out, "abacc-chunk2-ab-bak.wav")
        self.assertTrue(os.path.exists(bak))
        bdata, _ = sf.read(bak, always_2d=True)
        self.assertEqual(bdata.shape[0], int(2.0 * SR))
        new_final = os.path.join(self.out, "abacc-v1.wav")
        self.assertTrue(os.path.exists(new_final))
        self.assertGreater(sf.info(new_final).duration, 2.0)
        tracks = studio.load_tracks()
        parent = next(x for x in tracks if x["id"] == "abacc")
        child = next(x for x in tracks if x["id"] == "abaccc")
        self.assertTrue(child["origin"]["accepted"])
        self.assertEqual(parent["url"], "/output/abacc-v1.wav")
        self.assertEqual(parent.get("ab", [])[0]["child"], "abaccc")
        self.assertEqual(parent.get("ab", [])[0]["chunk"], 2)
        d2 = self.client.get("/api/tracks/abacc/ab").json()
        self.assertEqual(d2["candidates"], [])


if __name__ == "__main__":
    unittest.main()
