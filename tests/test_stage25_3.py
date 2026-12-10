"""Stage 25.3 tests: version stamp, health version field, bridge error
wrapping (Create button silent no-op fix), terse parse-noise line."""

import contextlib
import io
import os
import sys
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402
import version  # noqa: E402

import time as _time  # noqa: E402

from desktop.bridge import (StudioClient, StudioError, StudioPoller,  # noqa: E402
                            job_progress)
from engines import parse_multipart  # noqa: E402


class VersionStampTest(unittest.TestCase):
    def test_version_is_nonempty_string(self):
        self.assertIsInstance(version.STUDIO_VERSION, str)
        self.assertTrue(version.STUDIO_VERSION)

    def test_studio_uses_shared_version(self):
        self.assertEqual(studio.STUDIO_VERSION, version.STUDIO_VERSION)


class HealthVersionTest(unittest.TestCase):
    def test_health_reports_version(self):
        from fastapi.testclient import TestClient
        client = TestClient(studio.app)
        r = client.get("/api/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json().get("version"), version.STUDIO_VERSION)


class _FakeHttpError(urllib.error.HTTPError):
    def __init__(self, code, body):
        super().__init__("http://x", code, "err", hdrs=None, fp=io.BytesIO(body.encode()))


class BridgeErrorWrappingTest(unittest.TestCase):
    def setUp(self):
        self.c = StudioClient(base="http://127.0.0.1:9")

    def test_connection_refused_becomes_studio_error(self):
        def boom(req, timeout):
            raise urllib.error.URLError("Connection refused")
        orig = urllib.request.urlopen
        urllib.request.urlopen = boom
        try:
            with self.assertRaises(StudioError) as cm:
                self.c.health()
        finally:
            urllib.request.urlopen = orig
        self.assertIn("Бэкенд не отвечает", str(cm.exception))

    def test_http_error_detail_is_surfaced(self):
        def boom(req, timeout):
            raise _FakeHttpError(422, '{"detail": "bad payload"}')
        orig = urllib.request.urlopen
        urllib.request.urlopen = boom
        try:
            with self.assertRaises(StudioError) as cm:
                self.c.health()
        finally:
            urllib.request.urlopen = orig
        self.assertIn("422", str(cm.exception))
        self.assertIn("bad payload", str(cm.exception))

    def test_socket_error_becomes_studio_error(self):
        def boom(req, timeout):
            raise OSError("timed out")
        orig = urllib.request.urlopen
        urllib.request.urlopen = boom
        try:
            with self.assertRaises(StudioError):
                self.c.health()
        finally:
            urllib.request.urlopen = orig

    def test_success_path_unchanged(self):
        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        orig = urllib.request.urlopen
        urllib.request.urlopen = lambda req, timeout: FakeResp(b'{"status": "online"}')
        try:
            self.assertEqual(self.c.health(), {"status": "online"})
        finally:
            urllib.request.urlopen = orig


class ParseNoiseTest(unittest.TestCase):
    def test_non_audio_part_short_benign_line(self):
        raw = (b"--sep\r\nContent-Type: application/octet-stream\r\n\r\n"
               b"\x80\x9f\xc3\xffnot-audio\r\n--sep--\r\n")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            out = parse_multipart(raw, "multipart/mixed; boundary=sep")
        self.assertEqual(out, [])
        line = buf.getvalue().strip()
        # Golden thread diagnostics: one [Parse warn] line per skipped blob
        # with float32 stats, so raw PCM and metadata blobs tell themselves
        # apart in the log without any disassembly.
        self.assertIn("[Parse warn] skipped non-audio part:", line)
        self.assertIn("ctype=application/octet-stream", line)
        self.assertIn("bytes", line)


class JobProgressTest(unittest.TestCase):
    def test_chunk_stage_to_percent(self):
        self.assertEqual(job_progress("Кусок 3/8 (Verse): вокал"), 37)
        self.assertEqual(job_progress("Кусок 8/8 (Chorus): вокал"), 100)

    def test_known_stages(self):
        self.assertEqual(job_progress("План: 8 кусков"), 3)
        self.assertEqual(job_progress("🕷 Гибрид: минус от ACE-Step (300s)"), 5)

    def test_unknown_and_error(self):
        self.assertIsNone(job_progress(""))
        self.assertIsNone(job_progress("Ошибка: boom"))
        self.assertIsNone(job_progress("Передышка движка: перезапуск yue-server..."))


class _FakeClient:
    def __init__(self):
        self.n = 0

    def tracks(self):
        self.n += 1
        return [{"id": 1, "title": "t"}], []

    def sysload(self):
        return {"cpu": 5}

    def engines(self):
        return {"engines": [{"name": "YuE2 CUDA Engine", "healthy": True}]}


class StudioPollerTest(unittest.TestCase):
    def test_snapshot_fills_from_background_thread(self):
        c = _FakeClient()
        p = StudioPoller(c, interval=0.02)
        p.start()
        try:
            deadline = _time.monotonic() + 5.0
            while _time.monotonic() < deadline:
                d = p.snapshot()
                if d.get("tracks"):
                    break
                _time.sleep(0.02)
            d = p.snapshot()
            self.assertEqual(d["tracks"], [{"id": 1, "title": "t"}])
            self.assertEqual(d["jobs"], [])
            self.assertEqual(d["sys"], {"cpu": 5})
            self.assertTrue(d["ts"] > 0)
        finally:
            p.stop()

    def test_offline_backend_keeps_none(self):
        class Dead:
            def tracks(self):
                raise RuntimeError("no")

            def sysload(self):
                raise RuntimeError("no")

            def engines(self):
                raise RuntimeError("no")

        p = StudioPoller(Dead(), interval=0.02)
        p.start()
        try:
            deadline = _time.monotonic() + 5.0
            while _time.monotonic() < deadline and p.snapshot().get("ts") == 0.0:
                _time.sleep(0.02)
            d = p.snapshot()
            self.assertIsNone(d["tracks"])
            self.assertIsNone(d["sys"])
        finally:
            p.stop()

    def test_kick_fetches_immediately(self):
        c = _FakeClient()
        p = StudioPoller(c, interval=3600.0)
        p.start()
        try:
            p.kick()
            deadline = _time.monotonic() + 5.0
            while _time.monotonic() < deadline and p.snapshot().get("ts") == 0.0:
                _time.sleep(0.02)
            self.assertGreater(c.n, 0)
        finally:
            p.stop()


if __name__ == "__main__":
    unittest.main()
