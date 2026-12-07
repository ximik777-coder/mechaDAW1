"""Stage 25.5 tests: zombie-job cleanup.

Restored (interrupted by restart) jobs must be marked dead, must never be
re-persisted to jobs.db (so a restart actually clears them), and must be
purged from ACTIVE_JOBS after a short TTL instead of lingering 15 minutes.
"""

import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402
import re

import version  # noqa: E402


class _JobsDbCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._orig_db = studio.JOBS_DB
        studio.JOBS_DB = os.path.join(self.tmp, "jobs.db")
        studio.ACTIVE_JOBS.clear()

    def tearDown(self):
        studio.ACTIVE_JOBS.clear()
        studio.JOBS_DB = self._orig_db

    def _seed(self, jid, title="zombie"):
        with studio._jobs_db() as con:
            con.execute("INSERT OR REPLACE INTO jobs (id, data, updated) VALUES (?,?,?)",
                        (jid, json.dumps({"id": jid, "title": title, "stage": "Кусок 2/8"}, ensure_ascii=False),
                         time.time()))


class ZombieRestoreTest(_JobsDbCase):
    def test_restore_marks_dead(self):
        self._seed("zz1")
        studio._jobs_restore()
        self.assertIn("zz1", studio.ACTIVE_JOBS)
        j = studio.ACTIVE_JOBS["zz1"]
        self.assertTrue(j.get("dead"))
        self.assertIn("Прервано", j["stage"])
        self.assertTrue(j.get("failed_at"))

    def test_dead_jobs_not_repersisted(self):
        self._seed("zz2")
        studio._jobs_restore()
        studio._jobs_snapshot()
        with sqlite3.connect(studio.JOBS_DB) as con:
            rows = con.execute("SELECT id FROM jobs").fetchall()
        self.assertEqual(rows, [])

    def test_live_jobs_still_persisted(self):
        studio.ACTIVE_JOBS["live1"] = {"id": "live1", "title": "t", "stage": "Кусок 1/8"}
        studio._jobs_snapshot()
        with sqlite3.connect(studio.JOBS_DB) as con:
            rows = con.execute("SELECT id FROM jobs").fetchall()
        self.assertEqual([r[0] for r in rows], ["live1"])


class ZombiePurgeTest(_JobsDbCase):
    def test_dead_purged_after_short_ttl(self):
        now = time.time()
        studio.ACTIVE_JOBS["old_dead"] = {"id": "old_dead", "dead": True, "failed_at": now - 120}
        studio.ACTIVE_JOBS["fresh_dead"] = {"id": "fresh_dead", "dead": True, "failed_at": now - 30}
        studio._purge_dead_jobs()
        self.assertNotIn("old_dead", studio.ACTIVE_JOBS)
        self.assertIn("fresh_dead", studio.ACTIVE_JOBS)

    def test_failed_keeps_long_ttl(self):
        now = time.time()
        studio.ACTIVE_JOBS["recent_fail"] = {"id": "recent_fail", "failed_at": now - 120}
        studio.ACTIVE_JOBS["ancient_fail"] = {"id": "ancient_fail", "failed_at": now - 1000}
        studio._purge_dead_jobs()
        self.assertIn("recent_fail", studio.ACTIVE_JOBS)
        self.assertNotIn("ancient_fail", studio.ACTIVE_JOBS)

    def test_active_jobs_untouched(self):
        studio.ACTIVE_JOBS["running"] = {"id": "running", "stage": "Кусок 3/8"}
        studio._purge_dead_jobs()
        self.assertIn("running", studio.ACTIVE_JOBS)


class VersionBumpTest(unittest.TestCase):
    def test_version_matches_dev_pattern(self):
        self.assertRegex(version.STUDIO_VERSION, r"2\.1\.0-dev\.\d+\.\d+")


if __name__ == "__main__":
    unittest.main()
