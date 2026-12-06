import asyncio
import io as _io
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import launcher  # noqa: E402
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def _wav_bytes(sr=22050, sec=0.5):
    t = np.arange(int(sr * sec)) / sr
    data = np.stack([0.25 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
    buf = _io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="FLOAT")
    return buf.getvalue()


ABC = "X:1\nM:4/4\nQ:1/4=120\nK:Am\n" + "|C C |C C |\n" * 4


class MaxSeqTest(unittest.TestCase):
    def tearDown(self):
        studio.MAX_SEQ_OVERRIDE["v"] = ""

    def test_launcher_default_12288(self):
        cmd = launcher.yue_cmd()
        i = cmd.index("--max-seq")
        self.assertEqual(cmd[i + 1], "12288")

    def test_launcher_env_override(self):
        import importlib
        old = os.environ.get("YUE_MAX_SEQ")
        os.environ["YUE_MAX_SEQ"] = "8192"
        try:
            importlib.reload(launcher)
            cmd = launcher.yue_cmd()
            i = cmd.index("--max-seq")
            self.assertEqual(cmd[i + 1], "8192")
        finally:
            if old is None:
                os.environ.pop("YUE_MAX_SEQ", None)
            else:
                os.environ["YUE_MAX_SEQ"] = old
            importlib.reload(launcher)

    def test_apply_max_seq_replaces_and_appends(self):
        studio.MAX_SEQ_OVERRIDE["v"] = "16384"
        cmd = studio._apply_max_seq(["exe", "--max-seq", "12288", "--port", "8087"])
        self.assertEqual(cmd[cmd.index("--max-seq") + 1], "16384")
        cmd2 = studio._apply_max_seq(["exe", "--port", "8087"])
        self.assertEqual(cmd2[cmd2.index("--max-seq") + 1], "16384")

    def test_launch_cmd_applies_override(self):
        studio.MAX_SEQ_OVERRIDE["v"] = "8192"
        try:
            cmd, _cwd = studio._yue_launch_cmd()
            if cmd is None:
                self.skipTest("no engine executable in sandbox")
            self.assertEqual(cmd[cmd.index("--max-seq") + 1], "8192")
        finally:
            studio.MAX_SEQ_OVERRIDE["v"] = ""

    def test_endpoint_validation_and_apply(self):
        old_restart = studio.engine_restart

        async def fake_restart(reason=""):
            return True

        studio.engine_restart = fake_restart
        try:
            with TestClient(studio.app) as cl:
                r = cl.post("/api/engine/maxseq", json={"value": 999}).json()
                self.assertFalse(r.get("ok"))
                r = cl.post("/api/engine/maxseq", json={"value": 16384}).json()
                self.assertTrue(r.get("ok"))
                self.assertEqual(r.get("max_seq"), "16384")
                self.assertEqual(studio.MAX_SEQ_OVERRIDE["v"], "16384")
                r = cl.get("/api/engines").json()
                self.assertEqual(r.get("max_seq"), "16384")
        finally:
            studio.engine_restart = old_restart
            studio.MAX_SEQ_OVERRIDE["v"] = ""


class RepaintOverrideTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_out, self.old_db = studio.OUTPUT_DIR, studio.DB_FILE
        studio.OUTPUT_DIR = self.tmp
        studio.DB_FILE = os.path.join(self.tmp, "tracks.json")
        self.captured = list()
        self.old_synth = studio._yue_synth

        async def fake_synth(session, payload):
            self.captured.append(dict(payload))
            return _wav_bytes()

        studio._yue_synth = fake_synth
        tid = "tid123"
        for n in (1, 2):
            with open(os.path.join(self.tmp, f"chunk{n}.wav"), "wb") as f:
                f.write(_wav_bytes())
        track = {
            "id": tid, "title": "Song", "style": "cyberpunk rock, 120 bpm",
            "lyrics": "[Verse]\nold text", "abc": ABC,
            "chunks": [
                {"tag": "Verse", "url": "/output/chunk1.wav", "chunk": 1},
                {"tag": "Chorus", "url": "/output/chunk2.wav", "chunk": 2},
            ],
            "qc": [
                {"chunk": 1, "tag": "Verse", "lyr": "old text", "w_off": 0.0, "w_dur": 2.0, "dur": 3.0},
                {"chunk": 2, "tag": "Chorus", "lyr": "hook text", "w_off": 2.0, "w_dur": 2.0, "dur": 3.0},
            ],
        }
        studio.save_tracks([track])
        self.tid = tid

    def tearDown(self):
        studio._yue_synth = self.old_synth
        studio.OUTPUT_DIR, studio.DB_FILE = self.old_out, self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_lyrics_override_reaches_payload(self):
        asyncio.run(studio._run_repaint_job("job1", self.tid, 1, 0,
                                            lyrics_override="новый текст куска"))
        self.assertTrue(self.captured)
        self.assertEqual(self.captured[0]["lyrics"], "новый текст куска")
        tracks = studio.load_tracks()
        new = [t for t in tracks if "(repaint 1)" in t.get("title", "")]
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["chunks"][0]["tag"], "Verse")

    def test_abc_override_replaces_slicing_source(self):
        my_abc = "X:1\nM:4/4\nQ:1/4=100\nK:Am\n|Z Z |Z Z |\n"
        asyncio.run(studio._run_repaint_job("job2", self.tid, 2, 0,
                                            lyrics_override="", abc_override=my_abc))
        self.assertTrue(self.captured)
        self.assertIn("Z Z", self.captured[0]["abc"])
        self.assertNotIn("C C", self.captured[0]["abc"])

    def test_no_override_uses_stored(self):
        asyncio.run(studio._run_repaint_job("job3", self.tid, 1, 0))
        self.assertTrue(self.captured)
        self.assertEqual(self.captured[0]["lyrics"], "old text")
        self.assertIn("C C", self.captured[0]["abc"])

    def test_endpoint_accepts_overrides(self):
        with TestClient(studio.app) as cl:
            r = cl.post("/api/repaint", json={"track_id": "nope", "chunk": 9}).json()
            self.assertIn("error", r)
            r = cl.post("/api/repaint",
                        json={"track_id": self.tid, "chunk": 1, "seed": 7,
                              "lyrics": "правка", "abc": ""}).json()
            self.assertIn("job_id", r)


if __name__ == "__main__":
    unittest.main()
