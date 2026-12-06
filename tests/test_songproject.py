
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import songproject  # noqa: E402
import studio  # noqa: E402

SR = 22050


def _tone(seconds=1.0, freq=220.0):
    t = np.arange(int(SR * seconds)) / SR
    return (0.3 * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _track(tid="sp01"):
    return {
        "id": tid,
        "title": "Project Test",
        "style": "cyber rock, 128 bpm",
        "lyrics": "[Verse]\nline one\nline two\n\n[Chorus]\nbig line here",
        "abc": "X:1\nM:4/4\nQ:1/4=128\nK:Am\n",
        "seed": "4242",
        "format": "WAV 32-bit float",
        "duration": 3.0,
        "version": 1,
        "url": f"/output/{tid}-v1.wav",
        "filename": f"{tid}-v1.wav",
        "chunks": [
            {"chunk": 1, "tag": "INTRO", "url": f"/output/{tid}-chunk1.wav"},
            {"chunk": 2, "tag": "VERSE", "url": f"/output/{tid}-chunk2.wav"},
        ],
        "qc": [{"chunk": 1, "tag": "INTRO", "ref": True, "dur": 30.0}],
        "repairs": [{"at": "10:00", "times": [1.5], "file": f"{tid}-v1.wav"}],
        "ab": [{"chunk": 2, "child": "child01", "version": 1, "at": "10:05"}],
    }


class SongProjectModuleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = self._tmp.name
        for i in (1, 2):
            sf.write(os.path.join(self.out, f"sp01-chunk{i}.wav"), _tone(1.0, 220 * i), SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, "sp01-v1.wav"), _tone(2.0), SR, subtype="FLOAT")
        sf.write(os.path.join(self.out, "sp01.wav"), _tone(2.0, 110), SR, subtype="FLOAT")
        with open(os.path.join(self.out, "sp01-score.abc"), "w", encoding="utf-8") as f:
            f.write("X:1\nQ:1/4=128\n")

    def tearDown(self):
        self._tmp.cleanup()

    def test_build_creates_structure(self):
        pdir = songproject.build(_track(), self.out)
        rels = songproject.list_files(pdir)
        for must in ("project.json", "lyrics.txt", "style.txt", "score.abc", "song_plan.json",
                     "chunks/chunk1-INTRO.wav", "chunks/chunk2-VERSE.wav",
                     "versions/v1.wav", "versions/v0.wav",
                     "reports/qc_report.json", "reports/generation_log.txt"):
            self.assertIn(must, rels, must)
        with open(os.path.join(pdir, "project.json"), encoding="utf-8") as f:
            meta = json.load(f)
        self.assertEqual(meta["seed"], "4242")
        self.assertEqual(meta["bpm"], 128)
        self.assertEqual(meta["version"], 1)
        self.assertEqual(len(meta["chunks"]), 2)
        self.assertEqual(meta["origin"], {})
        with open(os.path.join(pdir, "reports", "generation_log.txt"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("[repair 10:00]", log)
        self.assertIn("[ab 10:05]", log)

    def test_plan_from_lyrics(self):
        plan = songproject.make_plan(_track())
        self.assertEqual(plan["bpm"], 128)
        tags = [s["tag"] for s in plan["sections"]]
        self.assertEqual(tags, ["Verse", "Chorus"])
        self.assertTrue(all(s["dur_s"] and s["dur_s"] > 0 for s in plan["sections"]))
        self.assertGreater(plan["total_s"], 0)

    def test_abc_from_file_when_meta_empty(self):
        t = _track()
        t["abc"] = ""
        pdir = songproject.build(t, self.out)
        with open(os.path.join(pdir, "score.abc"), encoding="utf-8") as f:
            self.assertIn("X:1", f.read())

    def test_rebuild_is_idempotent(self):
        songproject.build(_track(), self.out)
        pdir = songproject.build(_track(), self.out)
        self.assertTrue(os.path.exists(os.path.join(pdir, "project.json")))
        self.assertEqual(len(songproject.list_files(pdir)), len(set(songproject.list_files(pdir))))

    def test_missing_files_do_not_crash(self):
        t = _track("spEmpty")
        pdir = songproject.build(t, self.out)
        rels = songproject.list_files(pdir)
        self.assertIn("project.json", rels)
        self.assertNotIn("versions/v0.wav", rels)

    def test_zip_bytes(self):
        pdir = songproject.build(_track(), self.out)
        zf = zipfile.ZipFile(io.BytesIO(songproject.zip_bytes(pdir)))
        names = zf.namelist()
        self.assertTrue(any(n.endswith("project.json") for n in names))
        self.assertTrue(any("chunks/" in n for n in names))


class SongProjectApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        sf.write(os.path.join(cls.out, "spapi-final.wav"), _tone(2.0), SR, subtype="FLOAT")
        studio.save_tracks([_track("spapi")])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_build_404(self):
        r = self.client.post("/api/tracks/nope/project")
        self.assertEqual(r.status_code, 404)

    def test_get_404_before_build(self):
        r = self.client.get("/api/tracks/spfresh/project")
        self.assertEqual(r.status_code, 404)

    def test_build_then_get_and_download(self):
        d = self.client.post("/api/tracks/spapi/project").json()
        self.assertTrue(d["ok"])
        self.assertIn("project.json", d["files"])
        d2 = self.client.get("/api/tracks/spapi/project").json()
        self.assertTrue(d2["ok"])
        self.assertEqual(d2["meta"]["id"], "spapi")
        r = self.client.get("/api/tracks/spapi/project/download")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/zip")
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        self.assertTrue(any(n.endswith("project.json") for n in zf.namelist()))


if __name__ == "__main__":
    unittest.main()
