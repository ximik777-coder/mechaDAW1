# -*- coding: utf-8 -*-
"""
Этап 27 — «Звук и ум» из сравнения 4 ИИ-документов:
T9/М8  измерение реального BPM + WSOLA-микрокоррекция дрейфа темпа,
T12/М10 K-weighted LUFS согласование стыков,
T10    robust декликер (2-я разность + MAD + Эрмит),
T13/П15 seam QC + feather-рестitch,
T14    предиктивный VramForecaster (EWMA + Шухарт),
М13    дыхательная цезура в планировщике,
T15/М14 true-peak oversample x4,
П4     кепстральное согласование огибающих, zero-crossing align.
"""
import json
import os
import sys
import unittest
from unittest import mock

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import audioops
import repair
import studio
from planner import section_duration, plan_durations

SR = 22050


def _click_track(seconds=10.0, bpm=120.0, amp=0.5, sr=SR):
    t = np.arange(int(sr * seconds)) / sr
    x = np.zeros_like(t)
    step = 60.0 / bpm
    for k in range(int(seconds / step)):
        i = int(k * step * sr)
        if i + 400 < len(x):
            x[i:i + 400] = amp * np.exp(-np.arange(400) / 100.0)
    return x.astype(np.float32)


def _tone(seconds=3.0, freq=220.0, amp=0.3, sr=SR):
    t = np.arange(int(sr * seconds)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


class EstimateBpmTest(unittest.TestCase):
    def test_click_track_120(self):
        bpm, conf = audioops.estimate_bpm(_click_track(bpm=120.0)[:, None], SR)
        self.assertGreater(conf, 0.5)
        # metronome ambiguity: any octave is a valid answer
        self.assertTrue(min(abs(bpm - 120.0), abs(bpm - 60.0)) < 5.0, bpm)

    def test_click_track_140(self):
        bpm, conf = audioops.estimate_bpm(_click_track(bpm=140.0)[:, None], SR)
        self.assertGreater(conf, 0.5)
        self.assertTrue(min(abs(bpm - 140.0), abs(bpm - 70.0)) < 5.0, bpm)

    def test_octave_fold_in_match(self):
        chunks = [_click_track(bpm=120.0)[:, None]]
        out, rep = audioops.match_chunk_bpm(chunks, SR, 120.0, tol=0.03)
        self.assertIsNotNone(rep[0])
        self.assertLess(abs(rep[0]["drift"]), 0.03)

    def test_short_or_silent_returns_zero(self):
        self.assertEqual(audioops.estimate_bpm(np.zeros((1000, 2)), SR), (0.0, 0.0))
        self.assertEqual(audioops.estimate_bpm(_tone(0.05)[:, None], SR), (0.0, 0.0))


class WsolaTest(unittest.TestCase):
    def test_length_and_finite(self):
        x = _tone(4.0)[:, None]
        y = audioops.wsola_stretch(x, SR, 1.02)
        self.assertEqual(len(y), int(round(len(x) * 1.02)))
        self.assertTrue(np.isfinite(y).all())

    def test_mono_and_stereo(self):
        mono = _tone(2.0)
        st = np.repeat(_tone(2.0)[:, None], 2, axis=1).astype(np.float32)
        self.assertEqual(audioops.wsola_stretch(mono, SR, 1.01).ndim, 1)
        self.assertEqual(audioops.wsola_stretch(st, SR, 1.01).shape[1], 2)

    def test_identity_factor_is_noop(self):
        x = _tone(2.0)
        np.testing.assert_array_equal(audioops.wsola_stretch(x, SR, 1.0), x)

    def test_extreme_factor_returns_copy(self):
        x = _tone(2.0)
        np.testing.assert_array_equal(audioops.wsola_stretch(x, SR, 3.0), x)

    def test_short_signal_untouched(self):
        x = _tone(0.05)
        np.testing.assert_array_equal(audioops.wsola_stretch(x, SR, 1.02), x)


class LufsTest(unittest.TestCase):
    def test_4x_amplitude_is_12_lu(self):
        rng = np.random.default_rng(7)
        a = (0.05 * rng.standard_normal((SR * 3, 2))).astype(np.float32)
        b = (0.20 * rng.standard_normal((SR * 3, 2))).astype(np.float32)
        delta = audioops.lufs(b, SR) - audioops.lufs(a, SR)
        self.assertAlmostEqual(delta, 12.04, delta=0.7)

    def test_silence_floor(self):
        self.assertLessEqual(audioops.lufs(np.zeros((SR, 2)), SR), -69.0)


class SeamLoudnessTest(unittest.TestCase):
    def test_loud_head_pulled_down(self):
        a = _tone(3.0, amp=0.1)[:, None]
        b = _tone(3.0, freq=330.0, amp=0.5)[:, None]
        out = audioops.match_seam_loudness(a, b, SR)
        g = float(np.sqrt(np.mean(out[:SR] ** 2) / np.mean(b[:SR] ** 2)))
        self.assertLess(g, 0.95)
        self.assertGreater(g, 0.7)

    def test_gain_clipped(self):
        a = _tone(3.0, amp=0.02)[:, None]
        b = _tone(3.0, freq=330.0, amp=0.6)[:, None]
        out = audioops.match_seam_loudness(a, b, SR, max_gain_db=2.0)
        g = float(np.sqrt(np.mean(out[:SR] ** 2) / np.mean(b[:SR] ** 2)))
        self.assertGreater(g, 0.75)
        self.assertLess(g, 0.85)

    def test_short_signals_untouched(self):
        a = _tone(0.2)[:, None]
        b = _tone(0.2)[:, None]
        np.testing.assert_array_equal(audioops.match_seam_loudness(a, b, SR), b)


class MatchChunkBpmTest(unittest.TestCase):
    def test_within_tol_stretched(self):
        chunks = [_click_track(bpm=122.0)[:, None]]  # drift +1.7%
        out, rep = audioops.match_chunk_bpm(chunks, SR, 120.0, tol=0.03)
        self.assertIsNotNone(rep[0])
        self.assertTrue(rep[0]["stretched"])
        self.assertAlmostEqual(len(out[0]), int(round(len(chunks[0]) * 122.0 / 120.0)), delta=4000)

    def test_beyond_tol_reported_not_fixed(self):
        chunks = [_click_track(bpm=150.0)[:, None]]  # drift +25%
        out, rep = audioops.match_chunk_bpm(chunks, SR, 120.0, tol=0.03)
        self.assertEqual(len(out[0]), len(chunks[0]))
        self.assertFalse(rep[0]["stretched"])

    def test_short_chunks_untouched(self):
        c = _tone(1.0)[:, None]
        out, rep = audioops.match_chunk_bpm([c], SR, 120.0)
        self.assertEqual(len(out[0]), len(c))
        self.assertIsNone(rep[0])

    def test_zero_bpm_untouched(self):
        c = _tone(6.0)[:, None]
        out, rep = audioops.match_chunk_bpm([c], SR, 0.0)
        self.assertEqual(len(out[0]), len(c))


class TruePeakTest(unittest.TestCase):
    def _tp_db(self, x, sr):
        up, _ = audioops._fit_sample_rate(x, sr, sr * 4)
        return 20.0 * float(np.log10(np.max(np.abs(up)) + 1e-12))

    def test_limiter_engages(self):
        x = (_tone(1.0, amp=1.2))[:, None]
        out = audioops.true_peak_limit(x, SR, ceiling_db=-1.0)
        self.assertLessEqual(self._tp_db(out, SR), -0.95)

    def test_quiet_untouched(self):
        x = (_tone(1.0, amp=0.2))[:, None]
        out = audioops.true_peak_limit(x, SR, ceiling_db=-1.0)
        np.testing.assert_array_equal(out, x)


class SeamQcTest(unittest.TestCase):
    def test_matching_seam_ok(self):
        a = _tone(2.0)[:, None]
        b = _tone(2.0)[:, None]
        self.assertTrue(audioops.seam_qc(a, b, SR)["ok"])

    def test_loudness_jump_flagged(self):
        a = _tone(2.0, amp=0.1)[:, None]
        b = _tone(2.0, freq=440.0, amp=0.6)[:, None]
        qc = audioops.seam_qc(a, b, SR)
        self.assertFalse(qc["ok"])
        self.assertIsNotNone(qc["rms_db"])

    def test_short_passes(self):
        self.assertTrue(audioops.seam_qc(_tone(0.1)[:, None], _tone(0.1)[:, None], SR)["ok"])

    def test_feather_stitch_contract(self):
        a = _tone(2.0)[:, None]
        b = _tone(2.0, freq=330.0)[:, None]
        out, qc, fade = audioops.feather_stitch(a, b, SR, fade_ms=80)
        self.assertGreaterEqual(fade, 80)
        self.assertLessEqual(fade, 80 * 4)
        self.assertTrue(np.isfinite(out).all())
        self.assertIsInstance(qc, dict)


class ZcAndCepstrumTest(unittest.TestCase):
    def test_snap_zc_lands_on_zero_crossing(self):
        x = _tone(1.0)[:, None]
        mono = x.mean(axis=1)
        pos = 12345
        snapped = audioops._snap_zc(x, pos, SR)
        self.assertLessEqual(abs(snapped - pos), int(0.01 * SR))
        self.assertLess(abs(mono[snapped]), abs(mono[pos]) + 1e-6)

    def test_cep_envelope_positive_and_same_len(self):
        env = np.abs(np.random.default_rng(3).standard_normal(1025)) + 0.1
        out = audioops._cep_envelope(env, SR)
        self.assertEqual(len(out), len(env))
        self.assertTrue(np.isfinite(out).all())
        self.assertTrue((out > 0).all())


class BreathCezuraTest(unittest.TestCase):
    def test_followed_by_adds_one_bar(self):
        base = section_duration("[Verse]", "ла ла ла", 120.0, floor=0.0)
        with_breath = section_duration("[Verse]", "ла ла ла", 120.0, floor=0.0,
                                       followed_by=True)
        self.assertAlmostEqual(with_breath - base, 2.0)

    def test_last_section_no_breath(self):
        self.assertAlmostEqual(
            section_duration("[Verse]", "ла ла ла", 120.0, floor=0.0), 8.0)

    def test_instrumental_no_breath(self):
        self.assertAlmostEqual(
            section_duration("[Intro]", "[Instrumental]", 120.0, first=True,
                             floor=0.0, followed_by=True), 12.0)

    def test_plan_durations_still_floored(self):
        ds = plan_durations([("Verse", "небольшой текст"), ("Chorus", "ещё текст поём")],
                            "rock, 120 bpm")
        self.assertEqual(ds, [25.0, 25.0])

    def test_kill_switch(self):
        old = __import__("planner").BREATH_BAR
        try:
            __import__("planner").BREATH_BAR = False
            self.assertAlmostEqual(
                section_duration("[Verse]", "ла ла ла", 120.0, floor=0.0,
                                 followed_by=True), 8.0)
        finally:
            __import__("planner").BREATH_BAR = old


class RobustDeclickTest(unittest.TestCase):
    def test_clean_tone_not_flagged(self):
        self.assertEqual(repair.detect_clicks_robust(_tone(3.0, amp=0.4), SR), [])

    def test_click_found_and_fixed(self):
        x = _tone(2.0, amp=0.4)
        x[5000] = 0.9
        issues = repair.detect_clicks_robust(x, SR)
        self.assertEqual(len(issues), 1)
        y = repair.declick(x, SR, issues[0]["t"])
        self.assertEqual(repair.detect_clicks_robust(y, SR), [])
        self.assertEqual(repair.detect_clicks(y, SR), [])

    def test_scan_dedup_single_spike(self):
        x = _tone(2.0, amp=0.4)
        x[5000] = 0.9
        issues = repair.scan(x, SR)
        clicks = [i for i in issues if i["type"] == "click"]
        self.assertEqual(len(clicks), 1)


class VramForecasterTest(unittest.TestCase):
    def setUp(self):
        self._samples = list(studio._VRAM_FORECAST["samples"])
        studio._VRAM_FORECAST["samples"] = []

    def tearDown(self):
        studio._VRAM_FORECAST["samples"] = self._samples

    def test_not_enough_history(self):
        eta, trend = studio.vram_forecast_update(0.5)
        self.assertIsNone(eta)
        self.assertFalse(trend)

    def test_flat_history_no_warning(self):
        for _ in range(25):
            eta, _ = studio.vram_forecast_update(0.5)
        self.assertIsNone(eta)

    def test_rising_trend_projects_eta(self):
        for i in range(25):
            eta, trend = studio.vram_forecast_update(0.60 + i * 0.004)
        self.assertIsNotNone(eta)
        self.assertTrue(trend)
        self.assertGreater(eta, 0.0)

    def test_watchdog_line_has_eta_key(self):
        with mock.patch.object(studio, "_nvidia_info", return_value=(None, (4096.0, 8192.0))), \
             mock.patch.object(studio, "_engine_log_oom", return_value=[]):
            d = json.loads(studio._watchdog_line())
        self.assertIn("vram_eta_min", d)


class PostprocessTruePeakTest(unittest.TestCase):
    def test_loud_wav_gets_true_peak_ceiling(self):
        import io
        import soundfile as sf
        sr = 22050
        x = np.zeros((sr * 5, 2), dtype=np.float32)
        x[:, 0] = _tone(5.0, amp=1.2)
        x[:, 1] = x[:, 0]
        buf = io.BytesIO()
        sf.write(buf, x, sr, format="WAV", subtype="FLOAT")
        out_bytes, ext = audioops.postprocess_audio(buf.getvalue(), "wav", bpm=120.0)
        data, _ = sf.read(io.BytesIO(out_bytes), always_2d=True)
        up, _ = audioops._fit_sample_rate(data, sr, sr * 4)
        tp_db = 20.0 * float(np.log10(np.max(np.abs(up)) + 1e-12))
        self.assertLessEqual(tp_db, -0.9)
        self.assertEqual(ext, "wav")


if __name__ == "__main__":
    unittest.main()
