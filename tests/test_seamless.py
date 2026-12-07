# -*- coding: utf-8 -*-
"""Этап 26 — seamless-сшивка кусков (RMS match + Matching EQ + фазовый
микро-сдвиг ≤15 мс + equal-power кроссфейд). Чистый numpy, без scipy."""
import os
import unittest
from unittest import mock

import numpy as np

import audioops

SR = 44100


def _tone(freq=220.0, dur=1.0, amp=0.5, sr=SR):
    t = np.arange(int(sr * dur)) / sr
    return amp * np.sin(2 * np.pi * freq * t)


class SeamlessStitchTest(unittest.TestCase):
    def test_length_and_equal_power_fade(self):
        a = _tone(dur=1.0)
        b = _tone(freq=330.0, dur=1.0)
        out = audioops.seamless_stitch_chunks(a, b, SR, fade_ms=80)
        fade = int(SR * 0.08)
        self.assertEqual(len(out), len(a) + len(b) - fade)
        self.assertTrue(np.isfinite(out).all())

    def test_mono_and_stereo_shapes(self):
        a = _tone(dur=0.5)
        b = _tone(freq=300.0, dur=0.5)
        m = audioops.seamless_stitch_chunks(a, b, SR)
        self.assertEqual(m.ndim, 1)
        st = audioops.seamless_stitch_chunks(
            np.stack([a, a], axis=1), np.stack([b, b], axis=1), SR)
        self.assertEqual(st.ndim, 2)
        self.assertEqual(st.shape[1], 2)

    def test_tiny_chunks_fall_back_to_concat(self):
        a = _tone(dur=0.0001, sr=SR)
        b = _tone(freq=300.0, dur=0.0001, sr=SR)
        out = audioops.seamless_stitch_chunks(a, b, SR, fade_ms=80)
        self.assertEqual(len(out), len(a) + len(b))
        self.assertTrue(np.isfinite(out).all())

    def test_short_chunks_crossfade_not_concat(self):
        a = _tone(dur=0.001)
        b = _tone(freq=300.0, dur=0.001)
        out = audioops.seamless_stitch_chunks(a, b, SR, fade_ms=80)
        fade = min(int(SR * 0.08), len(a) // 2, len(b) // 2)
        self.assertEqual(len(out), len(a) + len(b) - fade)
        self.assertTrue(np.isfinite(out).all())

    def test_empty_chunks(self):
        b = _tone(dur=0.5)
        self.assertEqual(len(audioops.seamless_stitch_chunks(np.zeros(0), b, SR)), len(b))
        a = _tone(dur=0.5)
        self.assertEqual(len(audioops.seamless_stitch_chunks(a, np.zeros(0), SR)), len(a))

    def test_condition_trim_is_micro(self):
        x = _tone(dur=1.0)
        a = x[:SR // 2]
        b = np.concatenate([np.zeros(300), x[SR // 2:-300]])
        cond = audioops._seamless_condition(a[:, None], b[:, None], SR)
        self.assertLessEqual(len(b) - len(cond), int(SR * 0.015))
        self.assertGreater(abs(cond[0, 0]), 1e-3)

    def test_rms_match_tames_boundary_jump(self):
        rng = np.random.default_rng(1)
        a = (0.6 * rng.standard_normal((SR, 2))).astype(np.float64)
        b = (0.12 * rng.standard_normal((SR, 2))).astype(np.float64)
        cond = audioops._seamless_condition(a, b, SR)
        rms_before = float(np.sqrt(np.mean(b[:SR // 4] ** 2)))
        rms_after = float(np.sqrt(np.mean(cond[:SR // 4] ** 2)))
        self.assertGreater(rms_after / (rms_before + 1e-9), 1.5)
        self.assertTrue(np.isfinite(cond).all())

    def test_condition_respects_gain_clip(self):
        base = np.random.default_rng(2).standard_normal((SR, 1))
        a = (1.0 * base).astype(np.float64)
        b = (0.01 * base).astype(np.float64)
        cond = audioops._seamless_condition(a, b, SR)
        gain = float(np.sqrt(np.mean(cond[:SR // 4] ** 2)) /
                     np.sqrt(np.mean(b[:SR // 4] ** 2) + 1e-12))
        self.assertLessEqual(gain, 2.2)
        self.assertGreaterEqual(gain, 1.4)

    def test_stft_roundtrip(self):
        x = _tone(dur=0.5)
        Z = audioops._stft_mag(x)
        y = audioops._stft_apply(Z, len(x))
        self.assertEqual(len(y), len(x))
        self.assertLess(float(np.max(np.abs(y - x))), 0.05)


class GlueSeamlessTest(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.bufs = [rng.standard_normal((SR * 2, 2)) * (0.5 if i % 2 else 0.2)
                     for i in range(8)]

    def test_glue_seamless_8_chunks_finite(self):
        out = audioops.glue_chunks(self.bufs, SR, bpm=120.0, seamless=True)
        self.assertTrue(np.isfinite(out).all())
        self.assertGreater(len(out), SR)
        self.assertEqual(out.shape[1], 2)

    def test_glue_seamless_off_matches_old_path(self):
        with mock.patch.dict(os.environ, {"AUDIOOPS_SEAMLESS": "0"}):
            out_env = audioops.glue_chunks(self.bufs, SR, bpm=120.0)
        out_arg = audioops.glue_chunks(self.bufs, SR, bpm=120.0, seamless=False)
        np.testing.assert_array_equal(out_env, out_arg)

    def test_glue_seamless_fallback_on_error(self):
        def boom(*args, **kwargs):
            raise RuntimeError("EQ exploded")
        with mock.patch.object(audioops, "_seamless_condition", boom):
            out = audioops.glue_chunks(self.bufs, SR, bpm=120.0, seamless=True)
        self.assertTrue(np.isfinite(out).all())

    def test_glue_seamless_mono(self):
        mono = [b[:, :1].copy() for b in self.bufs]
        out = audioops.glue_chunks(mono, SR, bpm=120.0, seamless=True)
        self.assertTrue(np.isfinite(out).all())

    def test_glue_seamless_with_micro_chunk(self):
        bufs = self.bufs[:6] + [self.bufs[6][:441]] + [self.bufs[7]]
        out = audioops.glue_chunks(bufs, SR, bpm=120.0, seamless=True)
        self.assertTrue(np.isfinite(out).all())


if __name__ == "__main__":
    unittest.main()
