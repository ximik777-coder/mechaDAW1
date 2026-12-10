# -*- coding: utf-8 -*-
"""
Этап 28.5 — плеер не играет и не качает длинные FLOAT-мастера.

Мастер 465 с @ wav32 FLOAT = ~178 МБ: Windows Media Foundation (QMediaPlayer)
часто отказывается играть 32-bit float WAV, а 60-секундный таймаут скачивания
падал на занятой генерации. Решение: ленивый PCM-16 дабл на сервере
(/api/tracks/<id>/playfile, мастер не трогается) + таймаут 900 с.
"""
import os
import sys
import tempfile

import numpy as np
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "desktop"))
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def _wav_float(path, sr=48000, sec=1.0):
    t = np.arange(int(sr * sec)) / sr
    data = np.stack([0.3 * np.sin(2 * np.pi * 440 * t)] * 2, axis=1).astype(np.float32)
    sf.write(path, data, sr, format="WAV", subtype="FLOAT")
    return path


class TestPlayfile:
    def test_converts_float_master_to_pcm16(self):
        with tempfile.TemporaryDirectory() as tmp:
            _wav_float(os.path.join(tmp, "abc123.wav"))
            tracks = [{"id": "abc123", "title": "T", "url": "/output/abc123.wav"}]
            orig_dir, orig_load = studio.OUTPUT_DIR, studio.load_tracks
            studio.OUTPUT_DIR, studio.load_tracks = tmp, (lambda: tracks)
            try:
                with TestClient(studio.app) as client:
                    r = client.get("/api/tracks/abc123/playfile")
                    assert r.status_code == 200, r.text
                    url = r.json()["url"]
                    assert url.endswith("-play.wav")
                    play_path = os.path.join(tmp, os.path.basename(url))
                    assert os.path.exists(play_path)
                    info = sf.info(play_path)
                    assert info.subtype == "PCM_16", "дабл обязана быть 16-bit PCM"
                    assert abs(info.duration - 1.0) < 0.05
                    # мастер не тронут
                    assert sf.info(os.path.join(tmp, "abc123.wav")).subtype == "FLOAT"
            finally:
                studio.OUTPUT_DIR, studio.load_tracks = orig_dir, orig_load

    def test_cached_copy_not_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            _wav_float(os.path.join(tmp, "abc124.wav"))
            tracks = [{"id": "abc124", "title": "T", "url": "/output/abc124.wav"}]
            orig_dir, orig_load = studio.OUTPUT_DIR, studio.load_tracks
            studio.OUTPUT_DIR, studio.load_tracks = tmp, (lambda: tracks)
            try:
                with TestClient(studio.app) as client:
                    u1 = client.get("/api/tracks/abc124/playfile").json()["url"]
                    p1 = os.path.join(tmp, os.path.basename(u1))
                    mtime1 = os.path.getmtime(p1)
                    u2 = client.get("/api/tracks/abc124/playfile").json()["url"]
                    assert u1 == u2
                    assert os.path.getmtime(p1) == mtime1, "дабл должна кэшироваться"
            finally:
                studio.OUTPUT_DIR, studio.load_tracks = orig_dir, orig_load

    def test_unknown_track_404(self):
        orig_load = studio.load_tracks
        studio.load_tracks = lambda: []
        try:
            with TestClient(studio.app) as client:
                r = client.get("/api/tracks/ghost/playfile")
                assert r.status_code == 404
        finally:
            studio.load_tracks = orig_load

    def test_missing_master_file_404(self):
        with tempfile.TemporaryDirectory() as tmp:
            tracks = [{"id": "noffile", "title": "T", "url": "/output/noffile.wav"}]
            orig_dir, orig_load = studio.OUTPUT_DIR, studio.load_tracks
            studio.OUTPUT_DIR, studio.load_tracks = tmp, (lambda: tracks)
            try:
                with TestClient(studio.app) as client:
                    assert client.get("/api/tracks/noffile/playfile").status_code == 404
            finally:
                studio.OUTPUT_DIR, studio.load_tracks = orig_dir, orig_load


def test_bridge_has_playfile_and_long_download_timeout():
    import bridge
    assert hasattr(bridge.StudioClient, "playfile"), "метод playfile в StudioClient"
    import inspect
    src = inspect.getsource(bridge.StudioClient.download)
    assert "timeout=900" in src, "таймаут скачивания должен быть 900 с"


def test_play_sel_uses_playfile_with_master_fallback():
    import inspect
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "desktop", "suno_app.py"), encoding="utf-8") as f:
        src = f.read()
    assert "self.client.playfile(tid)" in src
    assert "play_url(master_url)" in src, "фолбэк на мастер при сбое playfile"
