import asyncio
import contextlib
import json
import io as _io
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import environment_check as envcheck  # noqa: E402
import launcher  # noqa: E402
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def _wav_bytes(sr=22050, sec=0.3):
    t = np.arange(int(sr * sec)) / sr
    data = np.stack([0.2 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
    import io as _b
    buf = _b.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="FLOAT")
    return buf.getvalue()


class FakeResp:
    def __init__(self, raw, ct):
        self._raw, self.headers = raw, {"Content-Type": ct}
        self.status = 200

    async def read(self):
        return self._raw

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FakeSession:
    def __init__(self, raw, ct="multipart/mixed; boundary=sep"):
        self._raw, self._ct = raw, ct
        self.urls = list()

    def post(self, url, json=None, timeout=None):
        self.urls.append(url)
        return FakeResp(self._raw, self._ct)


class MinusProviderTest(unittest.TestCase):
    def test_default_is_ace(self):
        self.assertEqual(studio._minus_provider({}), "ace")
        self.assertEqual(studio._minus_provider({"ace_minus": True}), "ace")
        self.assertEqual(studio._minus_provider({"ace_minus": True, "minus_engine": "minimax"}), "minimax")
        self.assertEqual(studio._minus_provider({"ace_minus": True, "minus_engine": " MINIMAX "}), "minimax")
        # Этап 28.3 (аудит #3): Гибрид-2 работает без флага ace_minus
        self.assertEqual(studio._minus_provider({"ace_minus": False, "minus_engine": "minimax"}), "minimax")
        self.assertEqual(studio._minus_provider({"minus_engine": "minimax"}), "minimax")

    def test_mm_base_defaults(self):
        self.assertEqual(studio.MM_BASE, "http://127.0.0.1:8090")
        self.assertEqual(studio.MM_SYNTH_PATH, "/synth")


class MmMinusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_logs = studio._logs_dir
        studio._logs_dir = lambda: self.tmp

    def tearDown(self):
        studio._logs_dir = self.old_logs
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_mm_minus_parses_multipart_wav(self):
        wav = _wav_bytes()
        raw = (b"--sep\r\nContent-Type: audio/wav\r\n\r\n" + wav +
               b"\r\n--sep--\r\n")
        sess = FakeSession(raw)
        out = asyncio.run(studio._mm_minus(sess, "rock, instrumental", 30.0))
        self.assertEqual(out, wav)
        self.assertEqual(sess.urls[0], "http://127.0.0.1:8090/synth")
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "benchmark_events.jsonl")))
        with open(os.path.join(self.tmp, "benchmark_events.jsonl"), encoding="utf-8") as f:
            ev = [json.loads(l) for l in f.read().splitlines() if l.strip()]
        self.assertTrue(any(e.get("kind") == "minimax" and e.get("ok") is True for e in ev))

    def test_mm_minus_raises_without_audio(self):
        raw = b"--sep\r\nContent-Type: application/json\r\n\r\n{}\r\n--sep--\r\n"
        with self.assertRaises(RuntimeError):
            asyncio.run(studio._mm_minus(FakeSession(raw), "x", 10.0))

    def test_mm_minus_wraps_benchmark_fail(self):
        class BoomSession:
            def post(self, url, json=None, timeout=None):
                raise RuntimeError("conn refused")
        with self.assertRaises(RuntimeError):
            asyncio.run(studio._mm_minus(BoomSession(), "x", 10.0))
        with open(os.path.join(self.tmp, "benchmark_events.jsonl"), encoding="utf-8") as f:
            ev = [json.loads(l) for l in f.read().splitlines() if l.strip()]
        self.assertTrue(any(e.get("kind") == "minimax" and e.get("ok") is False for e in ev))


class EnginesAndSpecTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_out, self.old_db = studio.OUTPUT_DIR, studio.DB_FILE
        studio.OUTPUT_DIR = self.tmp
        studio.DB_FILE = os.path.join(self.tmp, "tracks.json")

    def tearDown(self):
        studio.OUTPUT_DIR, studio.DB_FILE = self.old_out, self.old_db
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_api_engines_lists_minimax(self):
        with TestClient(studio.app) as client:
            r = client.get("/api/engines")
            self.assertEqual(r.status_code, 200)
            names = [e["name"] for e in r.json()["engines"]]
            self.assertIn("MiniMax Engine", names)
            mm = next(e for e in r.json()["engines"] if e["name"] == "MiniMax Engine")
            self.assertEqual(mm["port"], 8090)
            self.assertFalse(mm["healthy"])

    def test_launcher_spec_minimax(self):
        spc = launcher.spec_minimax()
        self.assertEqual(spc["port"], 8090)
        self.assertFalse(spc["required"])
        self.assertTrue(spc["exe"].endswith(os.path.join("minimax", "audio-server.exe")))
        self.assertIn("--model", spc["cmd"])
        self.assertIn(f"models/{launcher.MINIMAX_MODEL}", spc["cmd"])
        self.assertIn("minimax", launcher.MINIMAX_MODEL.lower())
        self.assertTrue(spc["models"][0].startswith("minimax/models/"))

    def test_envcheck_knows_minimax(self):
        names = [e["name"] for e in envcheck.ENGINES]
        self.assertIn("minimax", names)
        self.assertIn(8090, envcheck.check_ports.__defaults__[0])
        self.assertIn(8090, envcheck.run_checks.__defaults__[-1])


if __name__ == "__main__":
    unittest.main()
