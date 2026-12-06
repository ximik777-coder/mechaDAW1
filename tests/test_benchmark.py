import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import benchmark as bm  # noqa: E402
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class BenchmarkModuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_record_and_load_events(self):
        bm.record_event(self.tmp, "synth", 12.34, "balanced", {"duration": 90.0, "ok": True})
        bm.record_event(self.tmp, "minus", 40.0, "hybrid", {"ok": False})
        ev = bm.load_events(self.tmp)
        self.assertEqual(len(ev), 2)
        self.assertEqual(ev[0]["kind"], "synth")
        self.assertEqual(ev[0]["dur_s"], 12.34)
        self.assertEqual(ev[0]["profile"], "balanced")
        self.assertEqual(ev[0]["duration"], 90.0)
        self.assertEqual(ev[1]["ok"], False)

    def test_record_event_never_raises(self):
        bm.record_event(os.path.join(self.tmp, "no", "such", "dir"), "synth", 1.0)
        bm.record_event(self.tmp, "synth", "not-a-number")

    def test_load_events_missing_file(self):
        self.assertEqual(bm.load_events(self.tmp), [])

    def test_summarize_ops_and_profiles(self):
        events = [
            {"kind": "synth", "dur_s": 10.0, "profile": "balanced"},
            {"kind": "synth", "dur_s": 20.0, "profile": "balanced"},
            {"kind": "synth", "dur_s": 60.0, "profile": "low_vram"},
            {"kind": "minus", "dur_s": 100.0, "profile": "hybrid"},
            {"kind": "?", "dur_s": "bad"},
        ]
        r = bm.summarize(events, profile="balanced")
        self.assertEqual(r["ops"]["synth"]["count"], 3)
        self.assertEqual(r["ops"]["synth"]["avg_s"], 30.0)
        self.assertEqual(r["ops"]["synth"]["max_s"], 60.0)
        self.assertEqual(r["ops"]["minus"]["total_s"], 100.0)
        self.assertEqual(r["by_profile"]["low_vram"]["count"], 1)
        self.assertNotIn("", r["by_profile"])

    def test_summarize_qc_stats(self):
        tracks = [
            {"duration": 240, "qc": [{"ref": True}, {"ref": True, "retry": True},
                                     {"ref": False}, {"ref": True, "stutter": [3.2]}]},
            {"duration": 120},
        ]
        r = bm.summarize([], tracks)
        qc = r["qc"]
        self.assertEqual(qc["tracks"], 2)
        self.assertEqual(qc["chunks"], 4)
        self.assertEqual(qc["bound"], 3)
        self.assertEqual(qc["fallbacks"], 1)
        self.assertEqual(qc["retries"], 1)
        self.assertEqual(qc["stutters"], 1)
        self.assertEqual(qc["ref_rate"], 0.75)
        self.assertEqual(qc["audio_s"], 360.0)

    def test_save_report_writes_json(self):
        r = bm.summarize([{"kind": "synth", "dur_s": 5.0, "profile": "balanced"}])
        path = bm.save_report(self.tmp, r)
        self.assertTrue(path and os.path.exists(path))
        with open(path, encoding="utf-8") as f:
            loaded = json.load(f)
        self.assertEqual(loaded["ops"]["synth"]["count"], 1)

    def test_format_report_sections(self):
        r = bm.summarize([{"kind": "synth", "dur_s": 5.0, "profile": "balanced"}],
                         [{"duration": 90, "qc": [{"ref": True}]}],
                         vram_peak={"peak_mi": 6123.0, "at": "12:00"})
        text = bm.format_report(r)
        self.assertIn("synth:", text)
        self.assertIn("Пик VRAM", text)
        self.assertIn("ref-rate 100%", text)
        self.assertIn("Бенчмарк", text)


class BenchmarkApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        studio.save_tracks([{"id": "bm01", "title": "Bench", "duration": 90,
                             "qc": [{"chunk": 1, "ref": True, "dur": 90}]}])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_benchmark_endpoint(self):
        r = self.client.get("/api/benchmark")
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertIn("ops", d)
        self.assertIn("qc", d)
        self.assertIn("saved", d)
        self.assertEqual(d["qc"]["tracks"], 1)
        self.assertEqual(d["qc"]["ref_rate"], 1.0)
        self.assertTrue(d["saved"] and os.path.exists(d["saved"]))


if __name__ == "__main__":
    unittest.main()
