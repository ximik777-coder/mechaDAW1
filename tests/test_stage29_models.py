import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "desktop"))

import download_all as dl  # noqa: E402
from widgets_pro import fmt_bytes, knob_angle, spectrum_points  # noqa: E402


class ModelsRegistryTest(unittest.TestCase):
    def test_components_cover_all_downloads(self):
        dests = {d for c in dl.COMPONENTS.values() for _u, d in c["files"]}
        for _url, dest in dl.downloads:
            self.assertIn(dest, dests)
        self.assertEqual(dl.COMPONENTS["ace"]["port"], 8089)
        self.assertFalse(dl.COMPONENTS["ace"]["required"])

    def test_status_empty_root_reports_missing_required(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = {s["name"]: s for s in dl.all_status(tmp)}
            self.assertFalse(st["yue2"]["installed"])
            self.assertEqual(st["yue2"]["present"], 0)
            missing = dl.missing_required(tmp)
            self.assertIn("YuE2-3B GGUF", missing)
            self.assertNotIn("ACE-Step 1.5 GGUF", missing)

    def test_status_present_file_without_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            for _u, dest in dl.COMPONENTS["yue2"]["files"]:
                path = os.path.join(tmp, *dest.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(b"\0" * 20000)
            s = dl.component_status("yue2", tmp)
            self.assertTrue(s["installed"])
            self.assertFalse(s["verified"])
            self.assertEqual(s["bytes"], 40000)

    def test_fetch_progress_cancel(self):
        import threading
        ev = threading.Event()
        ev.set()

        class _Resp:
            status = 200
            headers = {"Content-Length": "10"}

            def read(self, _n):
                return b"x" * 10

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        orig = dl.urllib.request.urlopen
        dl.urllib.request.urlopen = lambda *a, **k: _Resp()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(dl.DownloadCancelled):
                    dl.fetch_progress("http://x/f", "models/f.gguf", cancel=ev, root=tmp)
                self.assertFalse(os.path.exists(os.path.join(tmp, "models", "f.gguf")))
        finally:
            dl.urllib.request.urlopen = orig


class ProWidgetHelpersTest(unittest.TestCase):
    def test_fmt_bytes(self):
        self.assertEqual(fmt_bytes(512), "512 B")
        self.assertEqual(fmt_bytes(3 * 2**30), "3.0 GB")

    def test_knob_angle_range(self):
        self.assertAlmostEqual(knob_angle(-120, -120, 120), 225.0)
        self.assertAlmostEqual(knob_angle(120, -120, 120), -45.0)
        self.assertAlmostEqual(knob_angle(0, -120, 120), 90.0)

    def test_spectrum_points_db_scale(self):
        pts = spectrum_points([1.0, 0.001], 100, 61)
        self.assertEqual(len(pts), 2)
        self.assertAlmostEqual(pts[0][1], 0.0)
        self.assertAlmostEqual(pts[1][1], 0.0 + 60 * 1.0, delta=0.5)
        self.assertEqual(spectrum_points([], 100, 50), [])


if __name__ == "__main__":
    unittest.main()
