
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import profiles  # noqa: E402
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


class ProfilesModuleTest(unittest.TestCase):
    def test_five_profiles_with_required_keys(self):
        self.assertEqual(set(profiles.PROFILES),
                         {"quality", "balanced", "low_vram", "long_song", "hybrid"})
        for name, p in profiles.PROFILES.items():
            for key in ("title", "max_seq", "chunk_cap", "breather_every", "min_free_mi"):
                self.assertIn(key, p, f"{name}.{key} missing")

    def test_low_vram_is_stricter(self):
        low = profiles.PROFILES["low_vram"]
        bal = profiles.PROFILES["balanced"]
        self.assertLess(low["chunk_cap"], bal["chunk_cap"])
        self.assertGreater(low["min_free_mi"], bal["min_free_mi"])
        self.assertLess(low["breather_every"], bal["breather_every"])
        self.assertLess(low["max_seq"], bal["max_seq"])

    def test_normalize_falls_back_to_default(self):
        self.assertEqual(profiles.normalize("LOW-VRAM"), "low_vram")
        self.assertEqual(profiles.normalize("Balanced"), "balanced")
        self.assertEqual(profiles.normalize("nope"), profiles.DEFAULT_PROFILE)
        self.assertEqual(profiles.normalize(""), profiles.DEFAULT_PROFILE)
        self.assertEqual(profiles.normalize(None), profiles.DEFAULT_PROFILE)

    def test_get_profile_returns_copy(self):
        p = profiles.get_profile("low_vram")
        p["chunk_cap"] = 999.0
        self.assertEqual(profiles.PROFILES["low_vram"]["chunk_cap"], 60.0)

    def test_scan_oom_variants(self):
        log = "\n".join([
            "loading model ok",
            "ggml_backend_cuda_buffer_from_host: failed to allocate buffer",
            "CUDA error: out of memory",
            "synth finished",
        ])
        hits = profiles.scan_oom(log)
        self.assertEqual(len(hits), 2)
        self.assertFalse(profiles.scan_oom("all good, room to spare"))

    def test_read_log_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "e.log")
            with open(p, "w", encoding="utf-8") as f:
                f.write("x" * 100 + "\nOOM line\n")
            self.assertIn("OOM line", profiles.read_log_tail(p))
            self.assertNotIn("OOM line", profiles.read_log_tail(p, tail_bytes=4))
            self.assertEqual(profiles.read_log_tail(os.path.join(tmp, "missing.log")), "")


class ProfilesApiTest(unittest.TestCase):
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

    def setUp(self):
        studio._PROFILE["name"] = profiles.DEFAULT_PROFILE

    def tearDown(self):
        studio._PROFILE["name"] = profiles.DEFAULT_PROFILE

    def test_get_lists_all_and_current(self):
        d = self.client.get("/api/profiles").json()
        self.assertEqual(d["current"], "balanced")
        self.assertEqual({p["name"] for p in d["profiles"]}, set(profiles.PROFILES))

    def test_set_and_effect_on_knobs(self):
        r = self.client.post("/api/profiles", json={"name": "low_vram"}).json()
        self.assertTrue(r["ok"])
        self.assertEqual(r["current"], "low_vram")
        self.assertEqual(studio._chunk_cap(), 60.0)
        self.assertEqual(studio._breather_every(), 2)
        self.assertEqual(studio._profile()["min_free_mi"], 2500.0)
        d = self.client.get("/api/profiles").json()
        self.assertEqual(d["current"], "low_vram")

    def test_set_unknown_keeps_current(self):
        r = self.client.post("/api/profiles", json={"name": "turbo"}).json()
        self.assertFalse(r["ok"])
        self.assertEqual(r["current"], "balanced")

    def test_sysload_includes_peak_and_profile(self):
        d = self.client.get("/api/sysload").json()
        self.assertIn("vram_peak", d)
        self.assertIn("peak_mi", d["vram_peak"])
        self.assertEqual(d["profile"], "balanced")

    def test_vram_endpoint(self):
        d = self.client.get("/api/vram").json()
        self.assertIn("peak", d)
        self.assertEqual(d["profile"], "balanced")
        self.assertIsInstance(d["oom_yue"], list)

    def test_peak_meter(self):
        m = profiles.PeakMeter()
        self.assertEqual(m.update(3000, "10:00"), 3000.0)
        self.assertEqual(m.update(2000), 3000.0)
        self.assertEqual(m.update(3500, "10:05"), 3500.0)
        self.assertEqual(m.as_dict(), {"peak_mi": 3500, "at": "10:05"})

    def test_engine_log_oom_scans_logs_dir(self):
        logs = studio._logs_dir()
        os.makedirs(logs, exist_ok=True)
        lp = os.path.join(logs, profiles.ENGINE_LOG_FILES["yue"])
        with open(lp, "w", encoding="utf-8") as f:
            f.write("job ok\n")
        self.assertEqual(studio._engine_log_oom("yue"), [])
        with open(lp, "a", encoding="utf-8") as f:
            f.write("CUDA error: out of memory\n")
        hits = studio._engine_log_oom("yue")
        self.assertEqual(len(hits), 1)
        self.assertEqual(studio._engine_log_oom("unknown-engine"), [])
        os.remove(lp)


if __name__ == "__main__":
    unittest.main()
