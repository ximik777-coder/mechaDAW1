import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402


async def _healthy(wait_s=None):
    return True


class BreatherHelpersTest(unittest.TestCase):
    def test_bump_and_reset(self):
        studio._breather_reset()
        self.assertEqual(studio._breather_count(), 0)
        self.assertEqual(studio._breather_bump(), 1)
        self.assertEqual(studio._breather_bump(), 2)
        self.assertEqual(studio._breather_count(), 2)
        studio._breather_reset()
        self.assertEqual(studio._breather_count(), 0)

    def test_breather_every_follows_profile(self):
        self.assertEqual(studio._breather_every(),
                         int(studio._profiles.get_profile(studio._PROFILE["name"])["breather_every"]))


class BreatherEndpointTest(unittest.TestCase):
    def test_engines_reports_breather_state(self):
        studio._breather_reset()
        studio._breather_bump()
        with mock.patch.object(studio, "_gpu_stats", return_value=(None, [])), \
             mock.patch.object(studio, "_pidfile_pid", return_value=0):
            d = asyncio.run(studio.api_engines())
        self.assertEqual(d["chunks_since_restart"], 1)
        self.assertEqual(d["breather_every"], studio._breather_every())
        self.assertEqual(d["engine_restarts"], studio._ENGINE_RESTARTS["count"])


class BreatherRestartResetTest(unittest.TestCase):
    def test_engine_restart_resets_counter(self):
        studio._breather_reset()
        studio._breather_bump()
        studio._breather_bump()
        self.assertEqual(studio._breather_count(), 2)
        before = studio._ENGINE_RESTARTS["count"]
        with mock.patch.object(studio, "_launcher_pid_alive", return_value=False), \
             mock.patch.object(studio, "_kill_yue_port"), \
             mock.patch.object(studio, "_wait_engine_health", side_effect=_healthy), \
             mock.patch.object(studio, "_spawn_yue", return_value=True):
            ok = asyncio.run(studio.engine_restart("test"))
        self.assertTrue(ok)
        self.assertEqual(studio._breather_count(), 0)
        self.assertEqual(studio._ENGINE_RESTARTS["count"], before + 1)


if __name__ == "__main__":
    unittest.main()
