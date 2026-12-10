"""Launcher autopilot (Stage 28.2): VRAM-wait, resilient engine start, honest pidfiles.

The engine used to crash silently on the CUDA self-test when restarted before
the Windows driver released VRAM, and one failed start killed the whole
launcher (a live studio was left without an engine, UI: 'движок не запущен').
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import launcher  # noqa: E402


class PidfileTest(unittest.TestCase):
    def test_clear_pidfile_removes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            spc = {"name": "YuE2 CUDA Engine"}
            self.assertTrue(launcher._pidfile_path(spc).endswith("yue2_cuda_engine.pid"))
            with mock.patch.object(launcher, "LOG_DIR", tmp):
                pf = launcher._pidfile_path(spc)
                with open(pf, "w") as f:
                    f.write("123")
                launcher._clear_pidfile(spc)
                self.assertFalse(os.path.exists(pf))
                # second call must not raise
                launcher._clear_pidfile(spc)


class WaitVramFreeTest(unittest.TestCase):
    def test_returns_immediately_when_gpu_free(self):
        with mock.patch.object(launcher, "_vram_used_mib", return_value=624):
            t0 = launcher.time.monotonic()
            launcher.wait_vram_free(max_wait_s=10)
            self.assertLess(launcher.time.monotonic() - t0, 5)

    def test_returns_immediately_without_nvidia_smi(self):
        with mock.patch.object(launcher.shutil, "which", return_value=None):
            launcher.wait_vram_free(max_wait_s=10)  # must not raise / not wait

    def test_waits_until_vram_released(self):
        samples = iter([4000, 3000, 800])
        sleeps = []
        with mock.patch.object(launcher, "_vram_used_mib", lambda: next(samples)), \
             mock.patch.object(launcher.shutil, "which", return_value="/usr/bin/nvidia-smi"), \
             mock.patch.object(launcher.time, "sleep", sleeps.append):
            launcher.wait_vram_free(max_wait_s=90)
        self.assertGreaterEqual(len(sleeps), 1)


class StartEngineResilientTest(unittest.TestCase):
    def _run(self, fail_times):
        results = [False] * fail_times + [True]
        started = []

        def fake_start_proc(spc):
            started.append(spc["name"])
            return mock.sentinel.proc

        with mock.patch.object(launcher, "start_proc", fake_start_proc), \
             mock.patch.object(launcher, "wait_health",
                               lambda *a, **k: results[len(started) - 1]), \
             mock.patch.object(launcher, "_free_port", lambda *_: None), \
             mock.patch.object(launcher, "_clear_pidfile", lambda *_: None), \
             mock.patch.object(launcher, "wait_vram_free", lambda *_: None):
            proc, healthy = launcher.start_engine_resilient(
                {"name": "YuE2 CUDA Engine", "port": 8087, "path": "/health"})
        return proc, healthy, started

    def test_first_try_healthy(self):
        proc, healthy, started = self._run(0)
        self.assertTrue(healthy)
        self.assertIs(proc, mock.sentinel.proc)
        self.assertEqual(started, ["YuE2 CUDA Engine"])

    def test_retries_after_silent_crash(self):
        proc, healthy, started = self._run(1)
        self.assertTrue(healthy)
        self.assertEqual(len(started), 2)

    def test_gives_up_after_three_attempts(self):
        proc, healthy, started = self._run(3)
        self.assertFalse(healthy)
        self.assertIsNone(proc)
        self.assertEqual(len(started), 3)


if __name__ == "__main__":
    unittest.main()
