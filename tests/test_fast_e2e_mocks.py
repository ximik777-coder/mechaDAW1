"""Fast mock end-to-end tests: the whole generation pipeline with fake
engines (no GPU, no network, instant synthetic WAVs).

Covers the QA checklist:
1. Super-mode 8-chunk run + preventive engine breather (ENGINE_BREATHER_EVERY_N).
2. Stuck chunk (engine timeout) and binding failures - studio must degrade,
   restart the engine, fall back, or fail the job - never hang forever.
3. Glue/resample edge cases: mixed sample rates (44.1k vs 48k), mono vs
   stereo, chunks shorter than the crossfade, clipping gain.
4. Planner traps: untagged text, empty sections, giant sections, BPM
   conflict between style and ABC, odd meters.
5. Hybrid relay ACE -> SheetSage -> YuE2 with strictly sequential engine use.
"""

import asyncio
import io
import os
import sys
import tempfile
import time
import unittest
import uuid

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402
from audioops import _fit_sample_rate, glue_chunks, soft_limit  # noqa: E402
from planner import parse_bpm  # noqa: E402

ABC = ("X:1\nM:4/4\nQ:1/4=120\nK:Am\n"
       "|: A2 c2 e2 c2 | B2 d2 f2 d2 | c2 e2 g2 e2 | A4 A4 |\n")

LYRICS_8 = "\n".join(f"[{tag}]\nночной неон течёт по венам города\nстрочки рвутся как провода"
                     for tag in ["Verse", "Pre-Chorus", "Chorus", "Verse",
                                 "Pre-Chorus", "Chorus", "Bridge", "Outro"])


def _wav(sr=44100, dur=3.0, ch=1, amp=0.4):
    """Synthetic chunk: loud noise with a quiet tail -> passes _chunk_is_dead,
    never triggers the sample-exact stutter detector."""
    n = int(sr * dur)
    rng = np.random.default_rng(42)
    x = amp * rng.standard_normal(n)
    k = int(0.8 * n)
    env = np.ones(n)
    env[k:] = np.linspace(1.0, 0.05, n - k)
    x = x * env
    x = x[:, None] if ch == 1 else np.stack([x, x], axis=1)
    buf = io.BytesIO()
    sf.write(buf, x.astype(np.float32), sr, format="WAV", subtype="FLOAT")
    return buf.getvalue()


class _Fake:
    """Instant fake engine cluster (yue2 8087 / ace 8089 / minimax 8090)."""

    def __init__(self):
        self.calls = []
        self.restarts = 0
        self.fail_sub = None
        self.fail_left = 0
        self.minus_sr = 44100
        self.voc_sr = 44100
        self.abc = ABC

    async def synth(self, session, payload):
        lyr = str(payload.get("lyrics", ""))
        if "source_tokens" in payload:
            self.calls.append(("vocal_bound", lyr, bool(payload.get("abc"))))
        elif lyr.strip() == "[Instrumental]":
            self.calls.append(("minus", lyr, bool(payload.get("abc"))))
        else:
            self.calls.append(("vocal", lyr, bool(payload.get("abc"))))
        if self.fail_sub and self.fail_sub in lyr and self.fail_left > 0:
            self.fail_left -= 1
            raise RuntimeError("engine timeout after 1800s (stuck or crashed)")
        if lyr.strip() == "[Instrumental]":
            return _wav(sr=self.minus_sr, dur=5.0)
        return _wav(sr=self.voc_sr, dur=3.0)

    async def tokenize(self, session, audio_bytes, part_s=100.0):
        self.calls.append(("tokenize", "", False))
        return ",".join(str(i % 97) for i in range(1000))

    async def transcribe(self, session, audio_bytes):
        self.calls.append(("transcribe", "", False))
        return self.abc

    async def ace_minus(self, session, caption, duration):
        self.calls.append(("ace", caption, False))
        return _wav(sr=self.minus_sr, dur=40.0, ch=2)

    def names(self):
        return [c[0] for c in self.calls]


class _MockCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        studio._ENGINE_BREATHER["chunks"] = 0
        self.fk = _Fake()
        self.saved = []
        self.breather_every = 0
        self.last_job = {}
        self._orig = {}

        def setp(name, val):
            self._orig[name] = getattr(studio, name)
            setattr(studio, name, val)

        setp("OUTPUT_DIR", self.tmp)
        setp("_yue_synth", self.fk.synth)
        setp("_yue_tokenize", self.fk.tokenize)
        setp("_yue_tokenize_long", self.fk.tokenize)
        setp("_yue_transcribe", self.fk.transcribe)
        setp("_ace_minus", self.fk.ace_minus)
        setp("_mm_minus", self.fk.ace_minus)

        async def _restart(reason=""):
            self.fk.restarts += 1
            self.fk.calls.append(("restart", reason, False))
            return True
        setp("engine_restart", _restart)

        async def _guard(what):
            return None
        setp("_vram_guard", _guard)

        setp("load_tracks", lambda: list(self.saved))

        def _save(tracks):
            self.saved = tracks
        setp("save_tracks", _save)

        setp("_breather_every", lambda: self.breather_every)
        setp("_dump_job_log", lambda job, lid: self.last_job.update(dict(job)))

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(studio, k, v)

    def run_super(self, lyrics, style="dark cyberpunk industrial rock, 128 bpm, female vocals",
                  body=None, title="Mock"):
        local_id = uuid.uuid4().hex[:10]
        t0 = time.monotonic()
        asyncio.run(studio._run_super_job(local_id, title, style, lyrics, body or {}))
        return time.monotonic() - t0


class SuperEightChunksTest(_MockCase):
    def test_8_chunks_fast_with_breather(self):
        self.breather_every = 3
        elapsed = self.run_super(LYRICS_8)
        track = self.saved[0]
        qc = track["qc"]
        self.assertEqual(len(qc), 8)
        self.assertTrue(all(q["ref"] for q in qc))
        self.assertLess(elapsed, 20.0)
        self.assertEqual(self.fk.restarts, 2)
        self.assertNotIn("fallback", " ".join(q.get("why", "") for q in qc))
        self.assertGreater(track["duration"], 0)

    def test_breather_disabled_zero(self):
        self.breather_every = 0
        self.run_super(LYRICS_8)
        self.assertEqual(self.fk.restarts, 0)
        self.assertEqual(len(self.saved[0]["qc"]), 8)


class FailureResilienceTest(_MockCase):
    LYRICS = ("[Verse]\nпервый кусок поёт нормально\nи второй тоже живой\n"
              "[Verse]\nвторой кусок тоже ok\nпродолжаем\n"
              "[Bridge]\nмост ломается здесь злой\nдвижок зависает\n"
              "[Chorus]\nфинал уже не важен\nтут всё хорошо\n")

    def test_flaky_engine_recovers_after_restart(self):
        self.fk.fail_sub = "мост"
        self.fk.fail_left = 2
        elapsed = self.run_super(self.LYRICS)
        qc = self.saved[0]["qc"]
        self.assertEqual(len(qc), 4)
        self.assertEqual(self.fk.restarts, 1)
        self.assertIn("engine restart", qc[2]["why"])
        self.assertTrue(all(q["ref"] for q in qc))
        self.assertLess(elapsed, 30.0)

    def test_dead_engine_fails_job_no_hang(self):
        self.fk.fail_sub = "мост"
        self.fk.fail_left = 10 ** 9
        elapsed = self.run_super(self.LYRICS)
        self.assertLess(elapsed, 60.0)
        self.assertFalse(self.saved)
        self.assertTrue(str(self.last_job.get("stage", "")).startswith("Ошибка"))
        self.assertTrue(self.last_job.get("failed_at"))

    def test_engine_death_mid_song_is_runtime_error_boundary(self):
        self.fk.fail_sub = "кусок"
        self.fk.fail_left = 10 ** 9
        elapsed = self.run_super("[Verse]\nэто первый кусок текста\nещё строка\n"
                                 "[Chorus]\nэто второй кусок текста\nещё строка\n")
        self.assertLess(elapsed, 60.0)
        self.assertTrue(str(self.last_job.get("stage", "")).startswith("Ошибка"))


class GlueResampleEdgeTest(unittest.TestCase):
    def test_resample_44100_to_48000_stereo(self):
        mono = _wav(sr=44100, dur=2.0, ch=1)
        data, sr = sf.read(io.BytesIO(mono), always_2d=True)
        out, osr = _fit_sample_rate(data, sr, 48000)
        self.assertEqual(osr, 48000)
        self.assertEqual(out.shape[1], data.shape[1])
        self.assertAlmostEqual(len(out) / osr, len(data) / sr, delta=0.01)
        self.assertFalse(np.isnan(out).any())

    def test_resample_48000_to_44100(self):
        data = np.zeros((48000, 2), dtype=np.float32)
        data[:, 0] = 0.3
        out, osr = _fit_sample_rate(data, 48000, 44100)
        self.assertEqual(osr, 44100)
        self.assertAlmostEqual(len(out) / osr, 1.0, delta=0.01)
        self.assertFalse(np.isnan(out).any())

    def test_glue_chunk_shorter_than_crossfade(self):
        tiny = np.full((int(0.03 * 44100), 1), 0.3, dtype=np.float32)
        big, _ = sf.read(io.BytesIO(_wav(sr=44100, dur=3.0, ch=1)), always_2d=True)
        out = glue_chunks([tiny, big], 44100, xf=0.4)
        self.assertGreater(len(out), 0)
        self.assertFalse(np.isnan(out).any())

    def test_glue_two_micro_chunks(self):
        a = np.full((int(0.03 * 44100), 1), 0.3, dtype=np.float32)
        b = np.full((int(0.02 * 44100), 1), 0.2, dtype=np.float32)
        # regression: beat-snapped fade pos could round to 0 and crash the glue
        out = glue_chunks([a, b], 44100, xf=0.4)
        self.assertGreater(len(out), 0)
        self.assertFalse(np.isnan(out).any())

    def test_glue_mixed_channels_mono_stereo(self):
        mono = np.full((44100, 1), 0.2, dtype=np.float32)
        stereo = np.full((88200, 2), 0.2, dtype=np.float32)
        out = glue_chunks([mono, stereo], 44100, xf=0.4)
        self.assertEqual(out.shape[1], 2)
        self.assertFalse(np.isnan(out).any())

    def test_soft_limit_tames_clipping_gain(self):
        data = np.full((44100, 2), 2.0, dtype=np.float32)
        out = soft_limit(data)
        self.assertLessEqual(float(np.max(np.abs(out))), 0.99 + 1e-6)
        self.assertFalse(np.isnan(out).any())


class PlannerTrapTest(unittest.TestCase):
    def test_untagged_text_gets_auto_sections(self):
        secs = studio._split_sections("первый абзац текста песни\n\n"
                                      "второй абзац текста песни\n\n"
                                      "третий абзац текста песни")
        self.assertGreaterEqual(len(secs), 2)
        self.assertTrue(all(text.strip() for _, text in secs))

    def test_empty_sections_are_dropped(self):
        secs = studio._split_sections("[Intro]\n\n[Verse]\nтекст куплета есть\n\n[Chorus]\n")
        self.assertTrue(secs)
        self.assertTrue(all(text.strip() for _, text in secs))

    def test_giant_section_is_split(self):
        lines = "\n".join(f"строка номер {i} длинная и напевная" for i in range(12))
        parts = studio._split_long_sections([("Verse", lines)], "rock, 120 bpm")
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(text.splitlines()) <= 4 for _, text in parts))

    def test_bpm_conflict_abc_wins(self):
        self.assertEqual(parse_bpm("140 bpm", "Q:1/4=80"), 80.0)
        self.assertEqual(parse_bpm("140 bpm", ""), 140.0)
        self.assertEqual(parse_bpm("", ""), 120.0)

    def test_odd_meter_abc_no_crash(self):
        abc = "X:1\nM:7/8\nQ:1/4=90\nK:Am\n|: A2 c2 B2 e | c2 B2 A2 :|\n"
        d = studio._abc_duration(abc)
        self.assertGreater(d, 0.0)
        frag = studio._abc_slice(abc, 0.0, 2.0)
        self.assertTrue(frag)

    def test_unfoldable_short_score(self):
        short = "X:1\nM:4/4\nQ:1/4=120\nK:Am\n|: A2 c2 e2 c2 :|\n"
        n = studio._abc_unfold(short, 3)
        self.assertEqual(n.count("A2 c2"), 3 * short.count("A2 c2"))
        self.assertAlmostEqual(studio._abc_duration(n), 3.0 * studio._abc_duration(short), places=6)


class HybridRelayTest(_MockCase):
    LYRICS = "\n".join(f"[{tag}]\nгибридный текст строки напевной\nвторая строка тоже"
                       for tag in ["Verse", "Pre-Chorus", "Chorus", "Verse"])

    def test_hybrid_sequential_ace_transcribe_yue(self):
        body = {"ace_minus": True, "style": "dark cyberpunk industrial rock, 128 bpm"}
        elapsed = self.run_super(self.LYRICS, body=body, title="Hybrid")
        names = self.fk.names()
        self.assertEqual(names[0], "ace")
        self.assertEqual(names[1], "transcribe")
        self.assertIn("vocal", names)
        self.assertNotIn("minus", names)
        self.assertNotIn("tokenize", names)
        first_vocal = next(c for c in self.fk.calls if c[0].startswith("vocal"))
        self.assertTrue(first_vocal[2], "cover vocal must carry an ABC fragment")
        track = self.saved[0]
        self.assertTrue(all(q["ref"] for q in track["qc"]))
        self.assertIn("X:1", track.get("abc", ""))
        self.assertTrue(any("ace-minus" in c["url"] for c in track["chunks"]))
        self.assertLess(elapsed, 20.0)

    def test_hybrid_short_minus_scales_sections(self):
        body = {"ace_minus": True}
        self.fk.ace_minus_d = None
        self.run_super(self.LYRICS, body=body, title="HybridShort")
        track = self.saved[0]
        self.assertTrue(track["qc"])
        self.assertTrue(all(q["ref"] for q in track["qc"]))


if __name__ == "__main__":
    unittest.main()
