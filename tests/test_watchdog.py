# -*- coding: utf-8 -*-
"""Этап 25.6 — «Полевой логгер» (watchdog): JSON-строки в logs/watchdog.log,
маркеры JOB FAILED, ротация файла. Последние ~20 строк должны показывать
точную причину зависания (таймаут порта, нехватка VRAM, застрявший этап)."""
import asyncio
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import studio


class WatchdogLineTest(unittest.TestCase):
    def setUp(self):
        self._jobs = dict(studio.ACTIVE_JOBS)
        studio.ACTIVE_JOBS.clear()
        self._restarts = studio._ENGINE_RESTARTS["count"]
        studio._ENGINE_BREATHER["chunks"] = 2
        studio._ENGINE_RESTARTS["count"] = 3

    def tearDown(self):
        studio.ACTIVE_JOBS.clear()
        studio.ACTIVE_JOBS.update(self._jobs)
        studio._ENGINE_RESTARTS["count"] = self._restarts
        studio._ENGINE_BREATHER["chunks"] = 0

    def test_line_is_parseable_json_with_core_keys(self):
        line = studio._watchdog_line(now=1700000000.0)
        d = json.loads(line)
        for key in ("ts", "jobs", "vram", "gpu_pct", "restarts", "breather", "oom", "warn"):
            self.assertIn(key, d)
        self.assertEqual(d["restarts"], 3)
        self.assertEqual(d["breather"], 2)

    def test_line_reflects_active_jobs_with_stage_and_age(self):
        studio.ACTIVE_JOBS["abc123"] = {
            "stage": "Chunk 3/8: вокал",
            "started": time.time() - 65,
        }
        d = json.loads(studio._watchdog_line())
        self.assertEqual(len(d["jobs"]), 1)
        job = d["jobs"][0]
        self.assertEqual(job["id"], "abc123")
        self.assertEqual(job["stage"], "Chunk 3/8: вокал")
        self.assertGreaterEqual(job["age_s"], 60)

    def test_line_empty_when_no_jobs(self):
        d = json.loads(studio._watchdog_line())
        self.assertEqual(d["jobs"], [])

    def test_vram_ceiling_sets_warn(self):
        studio.ACTIVE_JOBS["x"] = {"stage": "Chunk 1", "started": time.time()}
        studio._ENGINE_RESTARTS["count"] = 0
        with mock.patch.object(studio, "_nvidia_info", return_value=(None, (8100.0, 8192.0))), \
             mock.patch.object(studio, "_engine_log_oom", return_value=[]):
            d = json.loads(studio._watchdog_line())
        self.assertEqual(d["warn"], ["vram ceiling: 8100/8192 MB (>=95%) — движок может упасть по OOM"])

    def test_no_warn_when_vram_healthy(self):
        studio._ENGINE_RESTARTS["count"] = 0
        with mock.patch.object(studio, "_nvidia_info", return_value=(None, (3000.0, 8192.0))), \
             mock.patch.object(studio, "_engine_log_oom", return_value=[]):
            d = json.loads(studio._watchdog_line())
        self.assertEqual(d["warn"], [])

    def test_failed_marker_is_appended_and_parseable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sub", "watchdog.log")
            with mock.patch.object(studio, "_watchdog_path", return_value=path):
                studio._watchdog_failed("job42", "TimeoutError: engine 8087")
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn("[Watchdog]", lines[0])
        self.assertIn("JOB FAILED id=job42", lines[0])
        self.assertIn("TimeoutError", lines[0])


class WatchdogRotateTest(unittest.TestCase):
    def test_write_appends_and_rotates(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "watchdog.log")
            old_max, old_keep = studio.WATCHDOG_MAX_BYTES, studio.WATCHDOG_KEEP_LINES
            studio.WATCHDOG_MAX_BYTES = 2000
            studio.WATCHDOG_KEEP_LINES = 5
            try:
                for i in range(50):
                    studio._watchdog_write(path, [json.dumps({"i": i, "pad": "x" * 40})])
            finally:
                studio.WATCHDOG_MAX_BYTES, studio.WATCHDOG_KEEP_LINES = old_max, old_keep
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
            self.assertEqual(json.loads(lines[-1])["i"], 49)
            self.assertLess(len(lines), 50)
            self.assertLessEqual(os.path.getsize(path), studio.WATCHDOG_MAX_BYTES)
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_small_file_is_not_rotated(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "watchdog.log")
            studio._watchdog_write(path, ["a", "b"])
            studio._watchdog_write(path, ["c"])
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read().splitlines(), ["a", "b", "c"])


class WatchdogLoopTest(unittest.TestCase):
    def test_loop_writes_lines_then_is_cancellable(self):
        async def run():
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "watchdog.log")
                old = studio.WATCHDOG_INTERVAL_S
                studio.WATCHDOG_INTERVAL_S = 0.01
                try:
                    task = asyncio.create_task(studio._watchdog_loop(path))
                    await asyncio.sleep(0.15)
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                finally:
                    studio.WATCHDOG_INTERVAL_S = old
                with open(path, encoding="utf-8") as f:
                    lines = f.read().splitlines()
                self.assertGreaterEqual(len(lines), 2)
                json.loads(lines[-1])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
