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

from desktop.bridge import StudioClient, StudioError  # noqa: E402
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
        self.assertIn("[Parse] skipped 1 non-audio part(s)", line)
        self.assertIn("benign", line)
        self.assertNotIn("ctype=", line)
        self.assertNotIn("bytes", line)


if __name__ == "__main__":
    unittest.main()
