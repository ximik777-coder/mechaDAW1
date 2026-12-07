import contextlib
import io as _io
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import audioops  # noqa: E402
import launcher  # noqa: E402
import songproject  # noqa: E402
import studio  # noqa: E402


class ModularSplitTest(unittest.TestCase):
    def test_audioops_exports(self):
        for name in ("soft_limit", "trim_parasitic_tail", "de_ess", "smooth_seams",
                     "postprocess_audio", "glue_chunks", "_fit_sample_rate",
                     "_detect_stutter", "_trim_silence_gaps", "_waveform_peaks",
                     "_spectrum_bands"):
            self.assertTrue(hasattr(audioops, name), name)

    def test_studio_reuses_audioops(self):
        self.assertIs(studio.postprocess_audio, audioops.postprocess_audio)
        self.assertIs(studio.glue_chunks, audioops.glue_chunks)
        self.assertIs(studio._trim_silence_gaps, audioops._trim_silence_gaps)
        self.assertIs(studio._detect_stutter, audioops._detect_stutter)

    def test_audioops_dsp_smoke(self):
        sr = 22050
        t = np.arange(sr) / sr
        data = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        limited = audioops.soft_limit(np.full_like(data, 1.5))
        self.assertLessEqual(float(np.max(np.abs(limited))), 1.0)
        stereo = np.stack([data, data], axis=1)
        glued = audioops.glue_chunks([stereo, stereo], sr, xf=0.1)
        self.assertGreater(len(glued), int(sr * 0.99))
        self.assertTrue(np.isfinite(glued).all())
        self.assertEqual(glued.ndim, 2)

    def test_postprocess_roundtrip(self):
        sr = 22050
        t = np.arange(sr) / sr
        data = np.stack([0.2 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
        buf = _io.BytesIO()
        sf.write(buf, data, sr, format="WAV")
        out, out_ext = audioops.postprocess_audio(buf.getvalue(), "wav", bpm=120.0)
        self.assertIsInstance(out, bytes)
        self.assertGreater(len(out), 0)
        self.assertEqual(out_ext, "wav")


class LauncherDeepCheckTest(unittest.TestCase):
    def test_deep_check_runs_and_gates_result(self):
        class FakeEnv:
            @staticmethod
            def run_checks():
                return {"ok": True, "checks": [], "at": "t"}

            @staticmethod
            def format_report(res):
                return "DEEP_OK"

        specs = [{"name": "yue", "cmd": None, "port": 8087, "required": False, "models": []},
                 {"name": "ace", "cmd": None, "port": 8089, "required": False, "models": []},
                 {"name": "studio", "cmd": None, "port": 8088, "required": False, "models": []}]
        orig = launcher._envcheck
        launcher._envcheck = FakeEnv
        try:
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = launcher.cmd_check(specs)
        finally:
            launcher._envcheck = orig
        self.assertEqual(rc, 0)
        self.assertIn("DEEP_OK", buf.getvalue())
        self.assertIn("RESULT: READY", buf.getvalue())

    def test_deep_check_failure_fails_result(self):
        class BadEnv:
            @staticmethod
            def run_checks():
                raise RuntimeError("boom")

        specs = [{"name": "yue", "cmd": None, "port": 8087, "required": False, "models": []}]
        orig = launcher._envcheck
        launcher._envcheck = BadEnv
        try:
            buf = _io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = launcher.cmd_check(specs)
        finally:
            launcher._envcheck = orig
        self.assertEqual(rc, 1)
        self.assertIn("deep diagnostics failed", buf.getvalue())


class AutoProjectBuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.old_out = studio.OUTPUT_DIR
        studio.OUTPUT_DIR = self.tmp

    def tearDown(self):
        studio.OUTPUT_DIR = self.old_out
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_songproj_build_from_track_meta(self):
        sr = 22050
        t = np.arange(sr) / sr
        wav = os.path.join(self.tmp, "song.wav")
        sf.write(wav, np.stack([0.2 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32), sr)
        track = {"id": "modtest1", "title": "Mod Test", "style": "rock",
                 "lyrics": "[Verse]\nla la\n[Chorus]\nhey hey",
                 "filename": "song.wav", "url": "/output/song.wav", "duration": 1,
                 "chunks": [{"file": "song.wav", "duration": 1}]}
        pdir = songproject.build(track, self.tmp, 90.0)
        self.assertTrue(os.path.isdir(pdir))
        self.assertTrue(os.path.exists(os.path.join(pdir, "project.json")))


if __name__ == "__main__":
    unittest.main()
