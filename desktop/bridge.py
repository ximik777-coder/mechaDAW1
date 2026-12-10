#!/usr/bin/env python3
"""Pure-python client for the Suno Local FastAPI backend (studio.py).

No Qt here on purpose: this module is fully testable headless.
The PySide6 UI (suno_app.py) uses it for every request.
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request


class StudioError(RuntimeError):
    pass


class StudioClient:
    def __init__(self, base=None, timeout=15):
        self.base = (base or os.environ.get("STUDIO_URL") or "http://127.0.0.1:8088").rstrip("/")
        self.timeout = timeout

    def _req(self, method, path, body=None, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:300]
                j = json.loads(detail)
                detail = j.get("detail") or detail
            except Exception:
                pass
            raise StudioError(f"HTTP {e.code} {path}: {detail or e.reason}") from None
        except urllib.error.URLError as e:
            raise StudioError(
                f"Бэкенд не отвечает ({e.reason}). Запусти: python launcher.py") from None
        except OSError as e:
            raise StudioError(f"Ошибка соединения: {e}") from None
        if raw:
            return payload
        if not payload:
            return {}
        try:
            return json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise StudioError(f"Мусорный ответ от бэкенда {path}: {e}") from None

    # --- status ---
    def health(self):
        return self._req("GET", "/api/health")

    def online(self):
        try:
            return self.health().get("status") == "online"
        except Exception:
            return False

    def sysload(self):
        return self._req("GET", "/api/sysload")

    def engines(self):
        return self._req("GET", "/api/engines")

    def timeline(self, track_id):
        return self._req("GET", f"/api/tracks/{track_id}/timeline")

    def score_get(self, track_id):
        return self._req("GET", f"/api/tracks/{track_id}/score")

    def score_save(self, track_id, abc):
        return self._req("POST", f"/api/tracks/{track_id}/score", {"abc": abc})

    def spectrum(self, track_id):
        return self._req("GET", f"/api/tracks/{track_id}/spectrum")

    def terminate(self, pid):
        return self._req("POST", "/api/engine/terminate", {"pid": int(pid)})

    def tracks(self):
        d = self._req("GET", "/api/tracks")
        return d.get("tracks", []), d.get("active_jobs", [])

    # --- actions ---
    def generate(self, payload):
        return self._req("POST", "/api/generate", payload)

    def rebuild(self, track_id, order, drop, gains=None, fade_in=0.0, fade_out=0.0, eq=None):
        body = {"track_id": track_id, "order": order, "drop": list(drop),
                "fade_in": float(fade_in), "fade_out": float(fade_out)}
        if gains:
            body["gains"] = {str(k): float(v) for k, v in gains.items() if float(v) != 1.0}
        if eq:
            body["eq"] = {k: float(v) for k, v in eq.items()}
        return self._req("POST", "/api/rebuild", body)

    def repair_scan(self, track_id):
        return self._req("GET", f"/api/tracks/{track_id}/repair")

    def repair_apply(self, track_id, times):
        return self._req("POST", f"/api/tracks/{track_id}/repair", {"times": list(times)})

    def ab_list(self, track_id):
        return self._req("GET", f"/api/tracks/{track_id}/ab")

    def ab_decide(self, track_id, track_b, decision):
        return self._req("POST", f"/api/tracks/{track_id}/ab",
                         {"track_b": track_b, "decision": decision})

    def project_build(self, track_id):
        return self._req("POST", f"/api/tracks/{track_id}/project")

    def project_get(self, track_id):
        return self._req("GET", f"/api/tracks/{track_id}/project")

    def envcheck(self, verify_hash=False):
        return self._req("GET", f"/api/envcheck{'?hash=1' if verify_hash else ''}")

    def benchmark(self):
        return self._req("GET", "/api/benchmark")

    # --- Stage 29: Engines & Models Manager ---
    def models_status(self):
        return self._req("GET", "/api/models/status")

    def models_download(self, component="all", force=False):
        return self._req("POST", "/api/models/download",
                         {"component": component, "force": bool(force)})

    def models_progress(self):
        return self._req("GET", "/api/models/progress")

    def models_cancel(self):
        return self._req("POST", "/api/models/cancel")

    def profiles(self):
        return self._req("GET", "/api/profiles")

    def vram(self):
        return self._req("GET", "/api/vram")

    def profiles_get(self):
        return self._req("GET", "/api/profiles")

    def profiles_set(self, name):
        return self._req("POST", "/api/profiles", {"name": name})

    def repaint(self, track_id, chunk, seed="", lyrics="", abc=""):
        return self._req("POST", "/api/repaint",
                         {"track_id": track_id, "chunk": chunk, "seed": seed,
                          "lyrics": lyrics, "abc": abc})

    def engine_maxseq(self, value):
        """Hot-switch the yue --max-seq context window (engine restarts)."""
        old = self.timeout
        self.timeout = 330
        try:
            return self._req("POST", "/api/engine/maxseq", {"value": int(value)})
        finally:
            self.timeout = old

    def cancel(self, job_id):
        return self._req("POST", f"/api/cancel/{job_id}")

    def engine_restart(self):
        """Restart yue-server via the backend. Model reload takes minutes."""
        old = self.timeout
        self.timeout = 330
        try:
            return self._req("POST", "/api/engine/restart")
        finally:
            self.timeout = old

    def like(self, track_id):
        return self._req("POST", f"/api/tracks/{track_id}/like")

    def delete(self, track_id):
        return self._req("DELETE", f"/api/tracks/{track_id}")

    def clear(self):
        return self._req("DELETE", "/api/tracks")

    def ai_lyrics(self, topic, style):
        return self._req("POST", "/api/ai_lyrics", {"topic": topic, "style": style})

    def playfile(self, track_id):
        """PCM-16 play copy URL (converted on the server, cached)."""
        return self._req("GET", f"/api/tracks/{track_id}/playfile")

    # --- files ---
    def download(self, url, dest):
        """Download /output/... file to dest path. Returns dest.

        Long masters (7+ min wav32 = ~180 MB) need more than 60 s when the
        studio is busy generating, so the socket timeout is generous.
        """
        if url.startswith("/"):
            url = self.base + url
        with urllib.request.urlopen(url, timeout=900) as r, open(dest, "wb") as f:
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
        return dest

def job_progress(stage):
    """Progress percent (0-100) parsed from a job stage string, or None.

    Backend stages look like 'Кусок 3/8 (Verse): вокал', 'План: 8 кусков',
    '🕷 Гибрид: ...', 'Ошибка: ...'. None means 'busy, unknown progress'.
    """
    if not stage:
        return None
    m = re.search(r"Кусок\s+(\d+)\s*/\s*(\d+)", str(stage))
    if m and int(m.group(2)) > 0:
        return max(2, min(100, int(int(m.group(1)) * 100 / int(m.group(2)))))
    if "Ошибка" in str(stage):
        return None
    if "План" in str(stage):
        return 3
    if "Гибрид" in str(stage):
        return 5
    return None




class StudioPoller:
    """Background poller so the Qt UI thread never blocks on HTTP.

    Collects tracks/jobs, sysload and (less often) engine info into a
    snapshot dict; the UI reads snapshot() from a 1 s timer and only paints.
    """

    def __init__(self, client, interval=2.5):
        self.client = client
        self.interval = interval
        self._lock = threading.Lock()
        self._data = {"tracks": None, "jobs": None, "sys": None, "engines": None, "ts": 0.0}
        self._stop = threading.Event()
        self._kick = threading.Event()
        self._thread = None

    def snapshot(self):
        with self._lock:
            return dict(self._data)

    def kick(self):
        self._kick.set()

    def start(self):
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._kick.set()

    def _tick(self, eng_tick, last_eng, eng_fails):
        """One poller tick. Returns (snapshot, new_last_eng, new_eng_fails).

        Engines are polled every 6th tick (~15 s). Between polls and during
        transient HTTP failures the last known engine state is carried over
        instead of None, so the status bar stops flickering 'движок упал/не
        запущен' every 2.5 s. Two consecutive failed engine polls (~30 s)
        mean the endpoint is really unreachable -> state drops to None.
        """
        d = {"ts": time.time()}
        try:
            d["tracks"], d["jobs"] = self.client.tracks()
        except Exception:
            d["tracks"], d["jobs"] = None, None
        try:
            d["sys"] = self.client.sysload()
        except Exception:
            d["sys"] = None
        eng_tick += 1
        if eng_tick % 6 == 1:
            try:
                last_eng = self.client.engines()
                eng_fails = 0
            except Exception:
                eng_fails += 1
                if eng_fails >= 2:
                    last_eng = None
        d["engines"] = last_eng
        return d, last_eng, eng_fails

    def _loop(self):
        eng_tick = 0
        last_eng = None
        eng_fails = 0
        while not self._stop.is_set():
            self._kick.wait(self.interval)
            self._kick.clear()
            if self._stop.is_set():
                break
            d, last_eng, eng_fails = self._tick(eng_tick, last_eng, eng_fails)
            with self._lock:
                self._data = d


