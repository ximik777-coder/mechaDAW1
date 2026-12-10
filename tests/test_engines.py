import asyncio
import io as _io
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engines  # noqa: E402
import studio  # noqa: E402


def _wav_bytes(sr=22050, sec=0.3):
    t = np.arange(int(sr * sec)) / sr
    data = np.stack([0.2 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
    buf = _io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="FLOAT")
    return buf.getvalue()


def _multipart_wav(wav, boundary="sep"):
    return (f"--{boundary}\r\nContent-Type: audio/wav\r\n\r\n".encode() + wav +
            f"\r\n--{boundary}--\r\n".encode())


class FakeResp:
    def __init__(self, raw=None, ct="", js=None, status=200):
        self._raw, self.headers, self._js, self.status = raw, {"Content-Type": ct}, js, status

    async def read(self):
        return self._raw

    async def json(self):
        if self._js is not None:
            return self._js
        import json as _json
        return _json.loads(self._raw.decode("utf-8"))

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class SynthSession:
    """Fake aiohttp session: POST /synth -> job id, GET /job -> poll states."""

    def __init__(self, states=("running", "done"), wav=None, result_raw=None):
        self.states = list(states)
        self.wav = wav if wav is not None else _wav_bytes()
        self.result_raw = result_raw if result_raw is not None else _multipart_wav(self.wav)
        self.urls = list()

    def post(self, url, json=None, timeout=None, data=None):
        self.urls.append(("POST", url))
        return FakeResp(js={"id": "job1"})

    def get(self, url):
        self.urls.append(("GET", url))
        if "result=1" in url:
            return FakeResp(raw=self.result_raw, ct="multipart/mixed; boundary=sep")
        st = self.states.pop(0) if self.states else "done"
        return FakeResp(js={"status": st})


class ParseMultipartTest(unittest.TestCase):
    def test_extracts_wav(self):
        wav = _wav_bytes()
        out = engines.parse_multipart(_multipart_wav(wav), "multipart/mixed; boundary=sep")
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["ext"], "wav")
        self.assertEqual(out[0]["audio"], wav)

    def test_studio_reexport_identity(self):
        self.assertIs(studio.parse_multipart, engines.parse_multipart)
        self.assertIs(studio._slim_wav, engines.slim_wav)


class YueSynthTest(unittest.TestCase):
    def test_happy_path_returns_wav(self):
        wav = _wav_bytes()
        sess = SynthSession(states=("running", "done"), wav=wav)
        out = asyncio.run(engines.yue_synth(sess, "http://127.0.0.1:8087", {}, 60.0))
        self.assertEqual(out, wav)
        self.assertIn(("POST", "http://127.0.0.1:8087/synth"), sess.urls)

    def test_failed_job_raises_with_engine_detail(self):
        sess = SynthSession(states=("failed",))
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(engines.yue_synth(sess, "http://x", {}, 60.0))
        msg = str(cm.exception)
        self.assertTrue(msg.startswith("engine job failed"), msg)
        # Golden thread diagnostics: payload shape is always logged
        self.assertIn("[payload: steps=", msg)
        self.assertIn("source_tokens=False", msg)

    def test_failed_job_oom_triggers_restart_callback(self):
        sess = SynthSession(states=("failed",))
        calls = []

        async def on_oom():
            calls.append(1)

        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(engines.yue_synth(sess, "http://x", {}, 60.0,
                                          log_oom=lambda: ["OOM line"],
                                          on_oom=on_oom))
        self.assertIn("CUDA OOM", str(cm.exception))
        self.assertEqual(calls, [1])

    def test_synth_status_error(self):
        class BadSession:
            def post(self, url, json=None, timeout=None):
                return FakeResp(js={}, status=500)
        with self.assertRaises(RuntimeError):
            asyncio.run(engines.yue_synth(BadSession(), "http://x", {}, 60.0))


class SyncSession:
    """Fake session for the synchronous /synth servers (acestep.cpp, audio.cpp)."""

    def __init__(self, raw, ct="multipart/mixed; boundary=sep"):
        self._raw, self._ct = raw, ct
        self.urls = list()

    def post(self, url, json=None, timeout=None):
        self.urls.append(("POST", url))
        return FakeResp(raw=self._raw, ct=self._ct)


class AceMmMinusTest(unittest.TestCase):
    def test_ace_minus(self):
        wav = _wav_bytes()
        sess = SyncSession(_multipart_wav(wav))
        out = asyncio.run(engines.ace_minus(sess, "http://127.0.0.1:8089", "rock", 30.0, 600.0))
        self.assertEqual(out, wav)
        self.assertIn(("POST", "http://127.0.0.1:8089/synth"), sess.urls)

    def test_mm_minus_custom_path(self):
        wav = _wav_bytes()
        sess = SyncSession(_multipart_wav(wav))
        out = asyncio.run(engines.mm_minus(sess, "http://127.0.0.1:8090", "/synth", "rock", 30.0, 600.0))
        self.assertEqual(out, wav)
        self.assertIn(("POST", "http://127.0.0.1:8090/synth"), sess.urls)

    def test_mm_minus_no_audio_raises(self):
        raw = b"--sep\r\nContent-Type: application/json\r\n\r\n{}\r\n--sep--\r\n"
        sess = SyncSession(raw)
        with self.assertRaises(RuntimeError):
            asyncio.run(engines.mm_minus(sess, "http://x", "/synth", "r", 10.0, 60.0))


class SlimAndTranscribeTest(unittest.TestCase):
    def test_slim_wav_mono_pcm16(self):
        wav = _wav_bytes()
        out = engines.slim_wav(wav, mono_16k=True)
        data, sr = sf.read(_io.BytesIO(out), always_2d=True)
        self.assertEqual(data.shape[1], 1)
        self.assertEqual(sr, 22050)

    def test_transcribe_returns_abc(self):
        import json as _json
        raw = (b"--sep\r\nContent-Type: application/json\r\n\r\n"
               + _json.dumps({"abc": "X:1\nK:Am"}).encode() + b"\r\n--sep--\r\n")
        sess = SynthSession(states=("done",), result_raw=raw)
        abc = asyncio.run(engines.yue_transcribe(sess, "http://x", 60.0, _wav_bytes()))
        self.assertEqual(abc, "X:1\nK:Am")


if __name__ == "__main__":
    unittest.main()
