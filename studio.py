import asyncio
import ctypes
import email
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import time
import traceback
import uuid
import webbrowser
import threading
import aiohttp
import uvicorn
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from planner import parse_bpm as _plan_bpm, plan_durations, section_duration
import benchmark as _benchmark
import environment_check as _envcheck
import eq as _eq
import keydetect as _keydetect
import profiles as _profiles
import songproject as _songproj
import repair as _repair
import store as _store

YUE_BASE = "http://127.0.0.1:8087"
ACE_BASE = os.environ.get("ACE_BASE", "http://127.0.0.1:8089")
ENGINE_TIMEOUT_S = float(os.environ.get("ENGINE_TIMEOUT_S", "1800"))
VRAM_MIN_FREE_MI = float(os.environ.get("VRAM_MIN_FREE_MI", "1500"))
VRAM_WAIT_S = float(os.environ.get("VRAM_WAIT_S", "90"))
_PROFILE = {"name": _profiles.normalize(os.environ.get("ENGINE_PROFILE"))}
_VRAM_PEAK = _profiles.PeakMeter()

def _profile():
    return _profiles.get_profile(_PROFILE["name"])

def _chunk_cap():
    return float(_profile()["chunk_cap"])

def _breather_every():
    return int(_profile()["breather_every"])

def _logs_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")

def _engine_log_oom(engine="yue"):
    """Scan the engine log tail for CUDA OOM lines ([] when clean/no log)."""
    fname = _profiles.ENGINE_LOG_FILES.get(engine, "")
    if not fname:
        return []
    return _profiles.scan_oom(_profiles.read_log_tail(os.path.join(_logs_dir(), fname)))
YUE_PORT = 8087
ENGINE_BREATHER_EVERY_N = int(os.environ.get("ENGINE_BREATHER_EVERY_N", "4"))
ENGINE_RESTART_HEALTH_S = float(os.environ.get("ENGINE_RESTART_HEALTH_S", "300"))
_ENGINE_LOCK = asyncio.Lock()
_ENGINE_RESTARTS = {"count": 0}

async def _vram_guard(what):
    """Wait for enough free VRAM before a heavy engine job.
    Silent pass-through when nvidia-smi is unavailable (no GPU data)."""
    first = True
    deadline = time.monotonic() + VRAM_WAIT_S
    while True:
        gpu, vram = _nvidia_info()
        if not vram or vram[1] <= 0:
            return
        used, total = vram
        free = total - used
        need = _profile()["min_free_mi"]
        if free >= need:
            if not first:
                print(f"[VRAM] {what}: {free:.0f} MiB free — go")
            return
        if first:
            print(f"[VRAM] {what}: only {free:.0f}/{total:.0f} MiB free (need {need:.0f}), waiting up to {VRAM_WAIT_S:.0f}s...")
            first = False
        if time.monotonic() >= deadline:
            print(f"[VRAM] {what}: still low after {VRAM_WAIT_S:.0f}s — trying anyway")
            return
        await asyncio.sleep(2.0)

def _poll_deadline():
    return time.monotonic() + ENGINE_TIMEOUT_S

def _poll_check(deadline, what):
    if time.monotonic() > deadline:
        raise RuntimeError(f"{what}: engine timeout after {ENGINE_TIMEOUT_S:.0f}s (stuck or crashed)")

def _launcher_mod():
    """Import launcher.py for its helpers (port cleanup, pid checks).
    Returns None when studio runs standalone (no launcher in sys.path)."""
    try:
        import launcher
        return launcher
    except Exception:
        return None

def _yue_launch_cmd():
    """(cmd, cwd) to spawn the yue engine, from launcher's spec or a fallback."""
    lm = _launcher_mod()
    if lm is not None:
        try:
            spc = lm.spec_yue()
            return list(spc["cmd"]), spc.get("cwd", os.getcwd())
        except Exception:
            pass
    base = os.path.dirname(os.path.abspath(__file__))
    for name in ("yue2-server.exe", "yue-server.exe"):
        exe = os.path.join(base, "engine_win", name)
        if os.path.exists(exe):
            cmd = [exe,
                   "--model", "models/YuE2-3B-Q8_0.gguf",
                   "--vae", "models/YuE2-Vae-F32.gguf",
                   "--tokenizer", "models/yue2-mothersuperior-realaudio-tokenizer-v4-Q8_0.gguf",
                   "--transcriber", "models/SheetSage2-Q8_0.gguf",
                   "--max-seq", "12288",
                   "--port", str(YUE_PORT)]
            return cmd, base
    return None, None

def _launcher_pid_alive():
    """True if launcher.py is running (it supervises and revives the engine)."""
    lm = _launcher_mod()
    if lm is None:
        return False
    pf = os.path.join(getattr(lm, "LOG_DIR", "logs"), "launcher.pid")
    try:
        with open(pf) as f:
            pid = int(f.read().strip())
    except Exception:
        return False
    try:
        return bool(lm._alive(pid))
    except Exception:
        return False

def _kill_yue_port():
    """Kill whatever listens on the yue port (launcher helper or raw fallback)."""
    lm = _launcher_mod()
    if lm is not None:
        try:
            lm._free_port(YUE_PORT)
            return
        except Exception:
            pass
    try:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano", "-p", "tcp"],
                                 capture_output=True, text=True, timeout=10).stdout
            pids = set()
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[3].upper() == "LISTENING" \
                        and parts[1].endswith(f":{YUE_PORT}"):
                    pids.add(parts[4])
            for pid in pids:
                subprocess.run(["taskkill", "/F", "/PID", pid],
                               capture_output=True, timeout=10)
        else:
            out = subprocess.run(["lsof", "-t", "-i", f"tcp:{YUE_PORT}"],
                                 capture_output=True, text=True, timeout=10).stdout
            for pid in {p.strip() for p in out.split() if p.strip().isdigit()}:
                os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass

async def _wait_engine_health(wait_s=None):
    """Poll :8087/health until 200 or deadline. Heartbeat every 30s."""
    wait_s = ENGINE_RESTART_HEALTH_S if wait_s is None else wait_s
    deadline = time.monotonic() + wait_s
    t0 = time.monotonic()
    last_beat = t0
    while time.monotonic() < deadline:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(f"{YUE_BASE}/health",
                                       timeout=aiohttp.ClientTimeout(total=3)) as resp:
                    if resp.status == 200:
                        return True
        except Exception:
            pass
        now = time.monotonic()
        if now - last_beat >= 30.0:
            last_beat = now
            print(f"[Engine] waiting for yue health... ({int(now - t0)}s/{int(wait_s)}s)")
        await asyncio.sleep(2.0)
    return False

def _spawn_yue():
    """Standalone-mode fallback: launch the engine ourselves (no launcher)."""
    cmd, cwd = _yue_launch_cmd()
    if not cmd or (not cmd[0].startswith(sys.executable) and not os.path.exists(cmd[0])):
        print("[Engine] cannot relaunch: engine executable not found in engine_win/")
        return False
    log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    log = open(os.path.join(log_dir, "yue2_cuda_engine.log"), "ab", buffering=0)
    log.write(f"\n===== studio restart {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n".encode())
    try:
        subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL)
    except Exception as e:
        print(f"[Engine] engine spawn failed: {e}")
        return False
    print(f"[Engine] spawned yue engine (standalone mode): {cmd[0]}")
    return True

async def engine_restart(reason=""):
    """Kill the yue engine and wait until it answers /health again.

    With the launcher alive it detects the death and revives the engine itself;
    standalone studio spawns the engine process directly. Never raises.
    """
    async with _ENGINE_LOCK:
        _ENGINE_RESTARTS["count"] += 1
        n = _ENGINE_RESTARTS["count"]
        print(f"[Engine] restart #{n} ({reason}): stopping yue engine on port {YUE_PORT}...")
        supervised = _launcher_pid_alive()
        if supervised:
            print("[Engine] launcher is alive - it will revive the engine automatically")
        _kill_yue_port()
        if await _wait_engine_health(15.0):
            print(f"[Engine] restart #{n}: engine healthy again (fast revive)")
            return True
        if not supervised and not _spawn_yue():
            return False
        ok = await _wait_engine_health()
        print(f"[Engine] restart #{n}: {'OK' if ok else 'FAILED (no health response)'}")
        return ok
OUTPUT_DIR = os.path.abspath("output")
DB_FILE = os.path.join(OUTPUT_DIR, "tracks.json")
os.makedirs(OUTPUT_DIR, exist_ok=True)

app = FastAPI(title="Suno Local Studio")
app.mount("/output", StaticFiles(directory=OUTPUT_DIR), name="output")
templates = Jinja2Templates(directory="templates")
ACTIVE_JOBS = {}
_CURRENT_JOB = list()
_GLOBAL_LOG = list()

import sqlite3
JOBS_DB = os.path.join(OUTPUT_DIR, "jobs.db")

def _jobs_db():
    con = sqlite3.connect(JOBS_DB)
    con.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, data TEXT, updated REAL)")
    return con

def _jobs_snapshot():
    """Persist ACTIVE_JOBS to SQLite so the queue survives a studio restart."""
    try:
        with _jobs_db() as con:
            now = time.time()
            for jid, j in list(ACTIVE_JOBS.items()):
                slim = {k: v for k, v in j.items() if k != "log"}
                con.execute("INSERT OR REPLACE INTO jobs (id, data, updated) VALUES (?,?,?)",
                            (jid, json.dumps(slim, ensure_ascii=False), now))
            for (jid,) in con.execute("SELECT id FROM jobs").fetchall():
                if jid not in ACTIVE_JOBS:
                    con.execute("DELETE FROM jobs WHERE id=?", (jid,))
    except Exception as e:
        print(f"[Jobs warn] snapshot: {e}")

def _jobs_restore():
    """On startup: unfinished jobs from the previous run become 'Прервано'."""
    try:
        with _jobs_db() as con:
            rows = con.execute("SELECT id, data FROM jobs").fetchall()
            con.execute("DELETE FROM jobs")
        for jid, raw in rows:
            try:
                j = json.loads(raw)
            except Exception:
                continue
            j["stage"] = "Прервано перезапуском студии"
            j["failed_at"] = time.time()
            ACTIVE_JOBS[jid] = j
        if rows:
            print(f"[Jobs] restored {len(rows)} interrupted job(s) as 'Прервано'")
    except Exception as e:
        print(f"[Jobs warn] restore: {e}")

async def _jobs_persist_loop():
    while True:
        await asyncio.sleep(4)
        await asyncio.to_thread(_jobs_snapshot)

class _Tee:
    def write(self, s):
        try:
            sys.__stdout__.write(s)
            if _CURRENT_JOB and s.strip():
                job = ACTIVE_JOBS.get(_CURRENT_JOB[-1])
                if job is not None:
                    job.setdefault("log", []).append(s.rstrip("\n"))
                _GLOBAL_LOG.append(f"[{time.strftime('%H:%M:%S')}] {s.rstrip()}")
                if len(_GLOBAL_LOG) > 4000:
                    del _GLOBAL_LOG[:2000]
        except Exception:
            pass
        return len(s)

    def flush(self):
        try:
            sys.__stdout__.flush()
        except Exception:
            pass

    def isatty(self):
        try:
            return sys.__stdout__.isatty()
        except Exception:
            return False

    @property
    def encoding(self):
        return getattr(sys.__stdout__, "encoding", "utf-8")

sys.stdout = _Tee()

def _dump_job_log(job, local_id):
    try:
        lines = job.get("log") or []
        path = os.path.join(OUTPUT_DIR, f"log_{local_id}.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"Suno Local Studio — журнал задачи {local_id}\n")
            f.write(f"Название: {job.get('title', '')}\nСтиль: {job.get('style', '')}\n")
            f.write(f"Записан: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write("=" * 60 + "\n")
            f.write(("\n".join(lines) or "(вывод пуст)") + "\n")
        with open(os.path.join(OUTPUT_DIR, "studio_log.txt"), "a", encoding="utf-8") as f:
            f.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} | задача {local_id} | {job.get('title', '')} =====\n")
            f.write("\n".join(lines) + "\n")
    except Exception:
        pass

def _tracks_db():
    return os.path.join(OUTPUT_DIR, "tracks.db")

def load_tracks():
    """SQLite library (output/tracks.db); legacy tracks.json migrates once."""
    return _store.load(_tracks_db(), DB_FILE)

def save_tracks(tracks):
    _store.save(_tracks_db(), tracks)

import io
import numpy as np
import soundfile as sf


import re

def soft_limit(data, threshold=0.92, ceiling=0.99):
    out = data.copy()
    absd = np.abs(out)
    over = absd > threshold
    if np.any(over):
        sign = np.sign(out[over])
        exc = absd[over] - threshold
        out[over] = sign * (threshold + (ceiling - threshold) * (1.0 - np.exp(-exc / max(1e-6, ceiling - threshold))))
    return np.clip(out, -1.0, 1.0)

def _moving_average(x, win):
    if win <= 1 or len(x) <= win:
        return x.astype(np.float64).copy()
    c = np.cumsum(np.insert(x.astype(np.float64), 0, 0.0))
    ma = (c[win:] - c[:-win]) / win
    pad_l = win // 2
    pad_r = len(x) - len(ma) - pad_l
    return np.concatenate([np.full(pad_l, ma[0]), ma, np.full(pad_r, ma[-1])])

def trim_parasitic_tail(data, sr):
    if data.ndim == 1:
        data = data[:, None]
    rms = np.sqrt(np.mean(data**2, axis=1))
    win = int(0.5 * sr)
    n = len(data)
    if n < win * 4:
        return data
    r = _moving_average(rms, win)
    peak = float(r.max())
    if peak <= 1e-6:
        return data
    tail_zone = int(0.7 * n)
    if float(np.mean(r[n - int(0.5 * sr):])) < 0.25 * peak:
        return data
    j = n - 1
    while j > tail_zone and r[j] > 0.3 * peak:
        j -= 1
    loud_start = j + 1
    loud_len = (n - loud_start) / sr
    look = int(4.0 * sr)
    pre = r[max(tail_zone, loud_start - look):loud_start]
    gap_ok = len(pre) > 0 and float(np.mean(pre)) < 0.3 * peak
    if gap_ok and 3.0 <= loud_len <= 30.0:
        fade_len = min(int(2.5 * sr), n - loud_start)
        out = data[:loud_start + fade_len].copy()
        out[loud_start:loud_start + fade_len] *= np.linspace(1.0, 0.0, fade_len)[:, None]
        print(f"[Postprocess] trimmed parasitic tail: {loud_len:.1f}s after quiet gap")
        return out
    return data

def _trim_fade_tail(data, sr, keep=0.35, min_tail=1.5):
    if data.ndim == 1:
        data = data[:, None]
    rms = np.sqrt(np.mean(data**2, axis=1))
    win = int(0.5 * sr)
    n = len(data)
    if n < win * 4:
        return data
    r = _moving_average(rms, win)
    peak = float(r.max())
    if peak <= 1e-6:
        return data
    idx = np.where(r >= keep * peak)[0]
    if not len(idx):
        return data
    cut = int(idx[-1]) + 1
    if cut >= n or n - cut < int(min_tail * sr):
        return data
    print(f"[Super] trimmed fade tail before tokenize: {(n - cut) / sr:.1f}s")
    return data[:cut]

def de_ess(data, sr, lo=5000.0, hi=9000.0, strength=0.5, max_db=-8.0):
    n_fft = 2048
    hop = n_fft // 2
    if len(data) < n_fft * 2:
        return data
    win = np.hanning(n_fft)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    band = (freqs >= lo) & (freqs <= hi)
    pad = n_fft // 2
    g_floor = 10.0 ** (max_db / 20.0)
    eps = 1e-10
    out = np.zeros_like(data)
    for ch in range(data.shape[1]):
        x = np.pad(data[:, ch], (pad, pad))
        n_frames = 1 + (len(x) - n_fft) // hop
        idx = np.arange(n_fft)[None, :] + hop * np.arange(n_frames)[:, None]
        frames = x[idx] * win
        S = np.fft.rfft(frames, axis=1)
        mag = np.abs(S)
        e_band = (mag[:, band] ** 2).sum(axis=1)
        e_tot = (mag ** 2).sum(axis=1) + eps
        ratio = e_band / e_tot
        base = float(np.median(ratio)) + eps
        hi_t = max(0.12, base * 4.0)
        excess = np.clip((ratio - hi_t) / (hi_t * 2.0 + eps), 0.0, 1.0)
        g = 1.0 - strength * excess * (1.0 - g_floor)
        g = np.convolve(g, np.ones(9) / 9.0, mode="same")
        S[:, band] *= g[:, None]
        frames_r = np.fft.irfft(S, n_fft, axis=1)
        y = np.zeros(len(x))
        wsum = np.zeros(len(x))
        w2 = win ** 2
        for i in range(n_frames):
            s = i * hop
            y[s:s + n_fft] += frames_r[i] * win
            wsum[s:s + n_fft] += w2
        out[:, ch] = (y / np.maximum(wsum, eps))[pad:pad + len(data[:, ch])]
    return out

def _parse_bpm(style: str = "", abc: str = "") -> float:
    m = re.search(r"Q:\s*\d+/\d+\s*=\s*(\d+(?:\.\d+)?)", abc or "")
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*bpm", style or "", re.I)
    try:
        v = float(m.group(1))
        if 30.0 <= v <= 300.0:
            return v
    except Exception:
        pass
    return 120.0

def _snap_beat(pos: int, sr: int, bpm: float, div: int = 2) -> int:
    step = int(round(60.0 / max(30.0, bpm) / div * sr))
    if step <= 0:
        return pos
    return int(round(pos / step)) * step

def _binding_window(avail_s: float) -> float:
    return max(2.0, min(8.0, avail_s - 2.5))

def smooth_seams(data, sr, bpm: float = 120.0, positions=None):
    """Blend ONLY at explicit seam positions (sample indices).
    Full-track RMS scanning removed: loudness jumps are usually musical
    accents (kicks, chorus entries), not seams. Real seams are chunk
    boundaries handled by glue_chunks crossfades."""
    if not positions:
        return 0
    n = len(data)
    w = int(0.15 * sr)
    done, last = 0, -(10 ** 9)
    for pos in sorted(int(p) for p in positions):
        j = _snap_beat(pos, sr, bpm, div=2)
        if j - w < 0 or j + w > n:
            continue
        if j - last < 2 * w:
            continue
        last = j
        seg_prev = data[j - w:j]
        seg_next = data[j:j + w]
        t = np.linspace(0.0, 1.0, w)[:, None]
        data[j:j + w] = seg_next * np.sin(t * np.pi / 2) + seg_prev * np.cos(t * np.pi / 2)
        done += 1
    return done

def postprocess_audio(audio_bytes: bytes, ext: str, bpm: float = 120.0):
    try:
        if audio_bytes[:4] == b"RIFF" and len(audio_bytes) > 44:
            import struct
            b = bytearray(audio_bytes)
            struct.pack_into("<I", b, 4, len(b) - 8)
            pos = b.find(b"data")
            if pos != -1 and pos + 8 <= len(b):
                struct.pack_into("<I", b, pos + 4, len(b) - pos - 8)
            audio_bytes = bytes(b)
        data, sr = sf.read(io.BytesIO(audio_bytes), always_2d=True)
        data = trim_parasitic_tail(data, sr)
        # Artificial mirror-tile tail removed: repeated pre-tail audio sounded
        # unnatural; a clean fade is the honest way to end a track.
        fade_len = min(int(3.5 * sr), len(data) // 4)
        if fade_len > 0:
            data[-fade_len:] *= np.linspace(1.0, 0.0, fade_len)[:, None]

        data = soft_limit(de_ess(data, sr))

        buf = io.BytesIO()
        if ext == "wav":
            sf.write(buf, data, sr, format="WAV", subtype="FLOAT")
        else:
            sf.write(buf, data, sr, format="FLAC", subtype="PCM_24")
            ext = "flac"
        return buf.getvalue(), ext
    except Exception as e:
        print(f"[Postprocess warn] {e} | ext={ext}, {len(audio_bytes)} bytes, head={audio_bytes[:12]!r}")
        return audio_bytes, ext

def _sniff_audio(p: bytes) -> bool:
    if p[:4] in (b"RIFF", b"RF64", b"fLaC", b"OggS", b"FORM"):
        return True
    if p[:3] == b"ID3":
        return True
    return len(p) > 2 and p[0] == 0xFF and (p[1] & 0xE0) == 0xE0

def parse_multipart(raw_bytes, content_type):
    msg_bytes = b"Content-Type: " + content_type.encode("utf-8") + b"\r\n\r\n" + raw_bytes
    msg = email.message_from_bytes(msg_bytes)
    results = list()
    skipped = list()
    meta = {}
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if ctype == "application/json" and payload:
            try:
                meta = json.loads(payload.decode("utf-8"))
            except Exception:
                meta = {}
        elif payload and (ctype.startswith("audio/") or ctype == "application/octet-stream" or payload[:4] == b"RIFF"):
            if not _sniff_audio(payload):
                skipped.append(f"ctype={ctype}, {len(payload)} bytes, head={payload[:12]!r}")
                continue
            ext = "wav" if ("wav" in ctype or payload[:4] == b"RIFF") else "mp3"
            results.append({"meta": meta, "audio": payload, "ext": ext})
            meta = {}
    if skipped:
        print(f"[Parse] skipped {len(skipped)} non-audio part(s): " + "; ".join(skipped[:5]))
    return results

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(request=request, name="create.html", context={})

@app.get("/api/health")
async def check_health():
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{YUE_BASE}/health", timeout=2) as resp:
                if resp.status == 200:
                    return {"status": "online", "gpu": "NVIDIA RTX 3050 CUDA"}
    except Exception:
        pass
    return {"status": "offline", "gpu": "Сервер движка не отвечает"}

@app.get("/api/tracks")
async def api_tracks():
    now = time.time()
    for k in [k for k, v in ACTIVE_JOBS.items() if v.get("failed_at") and now - v["failed_at"] > 900]:
        ACTIVE_JOBS.pop(k, None)
    return {"tracks": load_tracks(), "active_jobs": list(ACTIVE_JOBS.values())}

@app.post("/api/tracks/{track_id}/like")
async def toggle_like(track_id: str):
    tracks = load_tracks()
    for t in tracks:
        if t["id"] == track_id:
            t["liked"] = not t.get("liked", False)
            break
    save_tracks(tracks)
    return {"ok": True}

def _waveform_peaks(fpath, buckets=240):
    """Downsampled abs-peak envelope (0..1) for the DAW timeline widget."""
    try:
        data, _sr = sf.read(fpath, dtype="float32", always_2d=True)
        n = len(data)
        if n == 0:
            return [0.0] * buckets
        mono = np.abs(data).max(axis=1)
        idx = np.linspace(0, n, buckets + 1).astype(int)
        peaks = [float(mono[idx[i]:max(idx[i + 1], idx[i] + 1)].max()) for i in range(buckets)]
        m = max(peaks) or 1.0
        return [round(p / m, 4) for p in peaks]
    except Exception:
        return []

@app.get("/api/tracks/{track_id}/timeline")
async def api_timeline(track_id: str):
    """Chunks with waveform peaks + BPM for the DAW timeline."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="track not found")
    bpm = _parse_bpm(t.get("style", ""), t.get("abc", ""))
    out, pos = list(), 0.0
    for c in (t.get("chunks") or []):
        if not str(c.get("chunk", "")).lstrip("-").isdigit():
            continue
        fname = os.path.basename(str(c.get("url", "")))
        fpath = os.path.join(OUTPUT_DIR, fname)
        if not fname or not os.path.exists(fpath):
            continue
        try:
            dur = float(sf.info(fpath).duration)
        except Exception:
            continue
        out.append({"chunk": int(c["chunk"]), "tag": c.get("tag", ""), "url": c.get("url", ""),
                    "start": round(pos, 3), "dur": round(dur, 3),
                    "peaks": await asyncio.to_thread(_waveform_peaks, fpath)})
        pos += dur
    return {"id": track_id, "bpm": bpm, "beats_per_bar": 4,
            "duration": round(pos, 3), "chunks": out}

@app.get("/api/tracks/{track_id}/spectrum")
async def api_spectrum(track_id: str):
    """Log-spaced band magnitudes (0..1) of the final WAV for the EQ display."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="track not found")
    fpath = os.path.join(OUTPUT_DIR, t.get("filename", ""))
    bands = await asyncio.to_thread(_spectrum_bands, fpath, 48)
    return {"id": track_id, "bands": bands}

def _track_audio_files(t):
    """(label, basename) for the final WAV and every chunk WAV of a track."""
    files = []
    final = os.path.basename(str(t.get("url", "")))
    if final and os.path.exists(os.path.join(OUTPUT_DIR, final)):
        files.append(("final", final))
    for c in (t.get("chunks") or []):
        u = os.path.basename(str(c.get("url", "")))
        raw = str(c.get("chunk", ""))
        where = int(raw) if raw.lstrip("-").isdigit() else raw or "?"
        if u and u != final and os.path.exists(os.path.join(OUTPUT_DIR, u)):
            files.append((f"chunk {where}", u))
    return files


@app.get("/api/tracks/{track_id}/repair")
async def api_repair_scan(track_id: str):
    """Audio Repair Engine: detect clicks / clipping / dropouts with timestamps."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="track not found")
    results = []
    for where, u in _track_audio_files(t):
        try:
            data, sr = sf.read(os.path.join(OUTPUT_DIR, u), always_2d=True)
        except Exception:
            continue
        for issue in await asyncio.to_thread(_repair.scan, data, sr):
            issue["where"] = str(where)
            issue["file"] = u
            results.append(issue)
    return {"id": track_id, "issues": results[:200]}


@app.post("/api/tracks/{track_id}/repair")
async def api_repair_apply(track_id: str, body: dict):
    """Declick the final WAV at the given times -> creates a new -vN version."""
    times_raw = body.get("times") or []
    try:
        times = sorted({max(0.0, float(x)) for x in times_raw})
    except Exception:
        return {"ok": False, "error": "bad times"}
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        return {"ok": False, "error": "track not found"}
    fname = os.path.basename(str(t.get("url", "")))
    fpath = os.path.join(OUTPUT_DIR, fname)
    if not fname or not os.path.exists(fpath):
        return {"ok": False, "error": "\u0444\u0430\u0439\u043b \u0444\u0438\u043d\u0430\u043b\u0430 \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d"}
    data, sr = sf.read(fpath, always_2d=True)
    if not times:
        return {"ok": False, "error": "\u043d\u0435\u0442 \u0434\u0435\u0444\u0435\u043a\u0442\u043e\u0432 \u0434\u043b\u044f \u043f\u043e\u0447\u0438\u043d\u043a\u0438"}
    fixed = data
    for tt in times:
        fixed = await asyncio.to_thread(_repair.declick, fixed, sr, tt)
    ver = int(t.get("version", 0) or 0) + 1
    nname = f"{track_id}-v{ver}.wav"
    while os.path.exists(os.path.join(OUTPUT_DIR, nname)):
        ver += 1
        nname = f"{track_id}-v{ver}.wav"
    with open(os.path.join(OUTPUT_DIR, nname), "wb") as f:
        sf.write(f, fixed, sr, format="WAV", subtype="FLOAT")
    t["version"] = ver
    t["filename"] = nname
    t["url"] = f"/output/{nname}"
    t["duration"] = int(round(sf.info(os.path.join(OUTPUT_DIR, nname)).duration))
    rep = t.setdefault("repairs", [])
    rep.append({"at": time.strftime("%H:%M"), "times": [round(x, 3) for x in times],
                "file": nname})
    save_tracks(tracks)
    print(f"[Repair] {track_id}: declick x{len(times)} at {[round(x, 2) for x in times]} -> v{ver}")
    return {"ok": True, "url": t["url"], "version": ver, "fixed": len(times)}

@app.get("/api/tracks/{track_id}/ab")
async def api_ab_list(track_id: str):
    """Repaint A/B bench: list pending repainted-chunk candidates of a track."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="track not found")
    cands = []
    for c in tracks:
        o = c.get("origin") or {}
        if o.get("parent") == track_id and not o.get("accepted") and not o.get("rejected"):
            cands.append({
                "id": c.get("id", ""),
                "title": c.get("title", ""),
                "chunk": o.get("chunk"),
                "url": o.get("url", ""),
                "parent_chunk_url": o.get("parent_chunk_url", ""),
                "seed": c.get("seed", ""),
                "duration": c.get("duration"),
                "at": o.get("at", ""),
            })
    return {"id": track_id, "candidates": cands}

@app.post("/api/tracks/{track_id}/ab")
async def api_ab_decide(track_id: str, body: dict):
    """Accept a repainted chunk into the parent track (with backup + re-glue) or reject it."""
    child_id = str(body.get("track_b", ""))
    decision = str(body.get("decision", ""))
    tracks = load_tracks()
    parent = next((x for x in tracks if x["id"] == track_id), None)
    if not parent:
        return {"ok": False, "error": "track not found"}
    child = next((x for x in tracks if x["id"] == child_id and (x.get("origin") or {}).get("parent") == track_id), None)
    if not child:
        return {"ok": False, "error": "A/B candidate not found"}
    o = child.setdefault("origin", {})
    if decision == "reject":
        o["rejected"] = True
        o["decided_at"] = time.strftime("%H:%M")
        save_tracks(tracks)
        print(f"[A/B] {track_id}: rejected repaint of chunk {o.get('chunk')} ({child_id})")
        return {"ok": True, "decision": "reject", "chunk": o.get("chunk")}
    if decision != "accept":
        return {"ok": False, "error": "decision must be accept or reject"}
    try:
        n = int(o.get("chunk", 0))
    except Exception:
        return {"ok": False, "error": "bad chunk number"}
    cfile = os.path.basename(str(o.get("url", "")))
    pentry = next((c for c in (parent.get("chunks") or []) if str(c.get("chunk", "")).lstrip("-").isdigit() and int(c["chunk"]) == n), None)
    pfile = os.path.basename(str(pentry.get("url", ""))) if pentry else ""
    if not cfile or not pfile or not os.path.exists(os.path.join(OUTPUT_DIR, cfile)) \
            or not os.path.exists(os.path.join(OUTPUT_DIR, pfile)):
        return {"ok": False, "error": "файлы кусков не найдены"}
    ppath = os.path.join(OUTPUT_DIR, pfile)
    backup = f"{os.path.splitext(ppath)[0]}-ab-bak.wav"
    if not os.path.exists(backup):
        shutil.copy2(ppath, backup)
    shutil.copy2(os.path.join(OUTPUT_DIR, cfile), ppath)
    print(f"[A/B] {track_id}: chunk {n} <- {cfile} (backup: {os.path.basename(backup)})")
    res = await api_rebuild({"track_id": track_id})
    if not res.get("ok"):
        return res
    tracks = load_tracks()
    child = next((x for x in tracks if x["id"] == child_id), None)
    parent = next((x for x in tracks if x["id"] == track_id), None)
    if child is not None:
        child.setdefault("origin", {})["accepted"] = True
        child["origin"]["decided_at"] = time.strftime("%H:%M")
    if parent is not None:
        rep = parent.setdefault("ab", [])
        rep.append({"chunk": n, "child": child_id, "version": res.get("version"),
                    "backup": os.path.basename(backup), "at": time.strftime("%H:%M")})
    save_tracks(tracks)
    return {"ok": True, "decision": "accept", "chunk": n, "url": res.get("url"), "version": res.get("version")}

def _spectrum_bands(fpath, bands=48):
    out = [0.0] * bands
    try:
        data, sr = sf.read(fpath, dtype="float32", always_2d=True)
    except Exception:
        return out
    mono = data.mean(axis=1)
    step = max(1, len(mono) // (1 << 16))
    seg = mono[::step][: 1 << 16]
    if len(seg) < 256:
        return out
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    freqs = np.fft.rfftfreq(len(seg), 1.0 / sr)
    f_lo, f_hi = 30.0, min(16000.0, sr / 2.0)
    edges = np.geomspace(f_lo, f_hi, bands + 1)
    m = 1e-9
    for i in range(bands):
        sel = (freqs >= edges[i]) & (freqs < edges[i + 1])
        if sel.any():
            m = max(m, float(spec[sel].max()))
    for i in range(bands):
        sel = (freqs >= edges[i]) & (freqs < edges[i + 1])
        v = float(spec[sel].max()) / m if sel.any() else 0.0
        out[i] = round(max(0.0, min(1.0, (v ** 0.5))), 4)
    return out

@app.get("/api/tracks/{track_id}/score")
async def api_score_get(track_id: str):
    """ABC score text for the desktop score editor (file wins over meta)."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="track not found")
    fpath = os.path.join(OUTPUT_DIR, f"{track_id}-score.abc")
    if os.path.exists(fpath):
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                return {"id": track_id, "abc": f.read(), "source": "file"}
        except Exception:
            pass
    return {"id": track_id, "abc": t.get("abc", ""), "source": "meta"}

@app.post("/api/tracks/{track_id}/score")
async def api_score_save(track_id: str, body: dict):
    """Save an edited ABC score: output/<id>-score.abc + track meta."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        return {"ok": False, "error": "track not found"}
    abc = str(body.get("abc", ""))
    if not abc.strip():
        return {"ok": False, "error": "пустая партитура"}
    fpath = os.path.join(OUTPUT_DIR, f"{track_id}-score.abc")
    tmp = fpath + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(abc if abc.endswith("\n") else abc + "\n")
    os.replace(tmp, fpath)
    t["abc"] = abc
    save_tracks(tracks)
    return {"ok": True, "url": f"/output/{track_id}-score.abc"}

@app.post("/api/rebuild")
async def api_rebuild(body: dict):
    """Constructor: re-glue existing chunk WAVs in a new order / with drops.
    Old final WAV stays on disk as a backup; a versioned -vN.wav is created."""
    track_id = str(body.get("track_id", ""))
    try:
        order = [int(x) for x in (body.get("order") or [])]
    except Exception:
        order = list()
    try:
        drop = {int(x) for x in (body.get("drop") or [])}
    except Exception:
        drop = set()
    try:
        gains_raw = {int(k): max(0.0, min(2.0, float(v))) for k, v in (body.get("gains") or {}).items()}
    except Exception:
        gains_raw = {}
    try:
        fade_in = max(0.0, min(10.0, float(body.get("fade_in", 0.0))))
    except Exception:
        fade_in = 0.0
    try:
        fade_out = max(0.0, min(10.0, float(body.get("fade_out", 0.0))))
    except Exception:
        fade_out = 0.0
    eq_raw = body.get("eq") or {}
    eq_l, eq_m, eq_h = _eq.clamp_gains(eq_raw.get("low", 0), eq_raw.get("mid", 0), eq_raw.get("high", 0))
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        return {"ok": False, "error": "track not found"}
    by_no = {int(c["chunk"]): c for c in (t.get("chunks") or []) if str(c.get("chunk", "")).lstrip("-").isdigit()}
    if not by_no:
        return {"ok": False, "error": "\u0443 \u0442\u0440\u0435\u043a\u0430 \u043d\u0435\u0442 \u043a\u0443\u0441\u043a\u043e\u0432 \u0434\u043b\u044f \u0441\u0431\u043e\u0440\u043a\u0438"}
    no_drop = sorted(n for n in by_no if n not in drop)
    if not no_drop:
        return {"ok": False, "error": "\u043d\u0435\u043b\u044c\u0437\u044f \u0438\u0441\u043a\u043b\u044e\u0447\u0438\u0442\u044c \u0432\u0441\u0435 \u043a\u0443\u0441\u043a\u0438"}
    if order:
        seq = [n for n in order if n in by_no and n not in drop]
        seq += [n for n in no_drop if n not in seq]  # keep missed ones at the end
    else:
        seq = no_drop
    buffers, sr_ref = None, None
    loaded = list()
    for n in seq:
        fname = os.path.basename(str(by_no[n].get("url", "")))
        fpath = os.path.join(OUTPUT_DIR, fname)
        if not fname or not os.path.exists(fpath):
            print(f"[Rebuild] chunk {n} file missing: {fpath}")
            continue
        data, sr = sf.read(fpath, always_2d=True)
        loaded.append((n, data))
        if sr_ref is None:
            sr_ref = sr
    if len(loaded) < 1:
        return {"ok": False, "error": "\u0444\u0430\u0439\u043b\u044b \u043a\u0443\u0441\u043a\u043e\u0432 \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u044b"}
    seq = [n for n, _ in loaded]
    bufs = list()
    for n, data in loaded:
        if sr != sr_ref:
            data, sr = _fit_sample_rate(data, sr, sr_ref)
        g = gains_raw.get(n, 1.0)
        if g != 1.0:
            data = data * np.float32(g)
        bufs.append(data.astype(np.float32))
    abc = t.get("abc", "")
    bpm = _parse_bpm(t.get("style", ""), abc)
    xf = 0.6 if abc else 0.4
    glued = await asyncio.to_thread(glue_chunks, bufs, sr_ref, xf, bpm)
    glued = await asyncio.to_thread(_trim_silence_gaps, glued, sr_ref, bpm=bpm)
    glued = await asyncio.to_thread(_trim_loop_tail, glued, sr_ref)
    glued = await asyncio.to_thread(_final_fade, glued, sr_ref)
    if fade_in > 0:
        n_in = min(len(glued), max(1, int(fade_in * sr_ref)))
        ramp = np.linspace(0.0, 1.0, n_in, dtype=np.float32)[:, None]
        glued[:n_in] = (glued[:n_in] * ramp).astype(np.float32)
    if fade_out > 0:
        n_out = min(len(glued), max(1, int(fade_out * sr_ref)))
        ramp = np.linspace(1.0, 0.0, n_out, dtype=np.float32)[:, None]
        glued[-n_out:] = (glued[-n_out:] * ramp).astype(np.float32)
    if not _eq.is_neutral(eq_l, eq_m, eq_h):
        glued = await asyncio.to_thread(_eq.apply, glued, sr_ref, eq_l, eq_m, eq_h)
        print(f"[Rebuild] EQ applied: low={eq_l:+.1f} mid={eq_m:+.1f} high={eq_h:+.1f} dB")
    glued = await asyncio.to_thread(lambda g: soft_limit(de_ess(g, sr_ref)), glued)
    ver = int(t.get("version", 0) or 0) + 1
    nname = f"{track_id}-v{ver}.wav"
    while os.path.exists(os.path.join(OUTPUT_DIR, nname)):
        ver += 1
        nname = f"{track_id}-v{ver}.wav"
    with open(os.path.join(OUTPUT_DIR, nname), "wb") as f:
        sf.write(f, glued, sr_ref, format="WAV", subtype="FLOAT")
    dur = int(round(sf.info(os.path.join(OUTPUT_DIR, nname)).duration))
    t["version"] = ver
    t["filename"] = nname
    t["url"] = f"/output/{nname}"
    t["duration"] = dur
    t["rebuild"] = {"order": seq, "dropped": sorted(drop), "gains": {str(k): v for k, v in gains_raw.items() if v != 1.0},
                    "fade_in": fade_in, "fade_out": fade_out,
                    "eq": {"low": eq_l, "mid": eq_m, "high": eq_h} if not _eq.is_neutral(eq_l, eq_m, eq_h) else None,
                    "at": time.strftime("%H:%M")}
    save_tracks(tracks)
    print(f"[Rebuild] {track_id}: order={seq}, dropped={sorted(drop)}, gains={gains_raw or '{}'}, fades={fade_in}/{fade_out}, eq={eq_l:+.1f}/{eq_m:+.1f}/{eq_h:+.1f}, version=v{ver}, {dur}s")
    return {"ok": True, "url": t["url"], "order": seq, "dropped": sorted(drop), "version": ver, "duration": dur}

@app.get("/api/tracks/export")
async def api_tracks_export():
    """Full library as downloadable JSON (SQLite stays the source of truth)."""
    from fastapi.responses import Response
    body = _store.export_json(_tracks_db(), DB_FILE)
    return Response(content=body, media_type="application/json",
                    headers={"Content-Disposition": "attachment; filename=tracks-export.json"})

@app.delete("/api/tracks/{track_id}")
async def delete_track(track_id: str):
    tracks = load_tracks()
    kept = list()
    for t in tracks:
        if t["id"] == track_id:
            fpath = os.path.join(OUTPUT_DIR, t.get("filename", ""))
            if os.path.exists(fpath):
                try:
                    os.remove(fpath)
                except Exception:
                    pass
        else:
            kept.append(t)
    save_tracks(kept)
    return {"ok": True}

@app.delete("/api/tracks")
async def clear_tracks():
    tracks = load_tracks()
    for t in tracks:
        fpath = os.path.join(OUTPUT_DIR, t.get("filename", ""))
        if os.path.exists(fpath):
            try:
                os.remove(fpath)
            except Exception:
                pass
    save_tracks(list())
    return {"ok": True}

@app.post("/api/tokenize")
async def tokenize_audio(file: UploadFile = File(...)):
    data = await file.read()
    form = aiohttp.FormData()
    form.add_field("audio", data, filename=file.filename or "audio.mp3", content_type=file.content_type or "audio/mpeg")
    async with aiohttp.ClientSession() as session:
        async with session.post(f"{YUE_BASE}/tokenize", data=form) as resp:
            if resp.status != 200:
                raise HTTPException(status_code=400, detail=await resp.text())
            job = await resp.json()
            job_id = job["id"]
        dl = _poll_deadline()
        while True:
            _poll_check(dl, "tokenize")
            await asyncio.sleep(0.5)
            async with session.get(f"{YUE_BASE}/job?id={job_id}") as st_resp:
                st = await st_resp.json()
                if st.get("status") == "done":
                    break
                if st.get("status") in ("failed", "cancelled"):
                    raise HTTPException(status_code=500, detail="Ошибка токенизации")
        async with session.get(f"{YUE_BASE}/job?id={job_id}&result=1") as res_resp:
            raw = await res_resp.read()
            ctype = res_resp.headers.get("Content-Type", "")
            msg = email.message_from_bytes(b"Content-Type: " + ctype.encode("utf-8") + b"\r\n\r\n" + raw)
            for part in msg.walk():
                if part.get_content_type() == "application/json":
                    payload = json.loads(part.get_payload(decode=True).decode("utf-8"))
                    return {"codes": payload.get("codes", "")}
    return {"codes": ""}

_BAD_SECTION_RE = re.compile(r"instrumental|solo|hook|гитар|инструментал|проигрыш", re.I)

_TAG_RU_EN = {
    "интро": "Intro",
    "куплет": "Verse",
    "припев": "Chorus",
    "пре-припев": "Pre-Chorus",
    "предприпев": "Pre-Chorus",
    "бридж": "Bridge",
    "финал": "Final Chorus",
    "аутро": "Outro",
    "проигрыш": "Interlude",
    "инструментал": "Instrumental",
    "конец": "End",
    "затухание": "Fade Out",
}

_STYLE_GENRE = [
    (r"киберпанк|cyberpunk", "dark cyberpunk industrial rock"),
    (r"метал|metal", "heavy metal"),
    (r"панк|punk", "punk rock"),
    (r"фолк|folk", "folk"),
    (r"рэп|\bреп\b|rap", "rap-rock"),
    (r"электрон|синт|electro|synth", "synthwave electronic"),
    (r"джаз|jazz", "jazz"),
    (r"баллад|ballad", "cinematic ballad"),
    (r"поп|pop", "melodic pop"),
    (r"рок|rock", "rock"),
]
_STYLE_VOICE = [
    (r"девушк|женск|женщин|female|girl", "expressive husky female vocals in Russian"),
    (r"мужск|мужчин|мужской|male", "warm male vocals in Russian"),
]
_STYLE_QUALITY = "tight groove, wide stereo image, crisp studio master, zero background clicks"

def _expand_style(style: str) -> str:
    s = (style or "").strip()
    if not s:
        return f"melodic pop, expressive husky female vocals in Russian, 120 BPM steady pulse, {_STYLE_QUALITY}"
    if len(s) > 120 or (re.search(r"\d+\s*bpm", s, re.I) and re.search(r"vocals?|вокал", s, re.I)):
        return s
    low = s.lower()
    genre = next((repl for pat, repl in _STYLE_GENRE if re.search(pat, low)), "cinematic rock")
    voice = next((repl for pat, repl in _STYLE_VOICE if re.search(pat, low)), "expressive husky female vocals in Russian")
    tempo = "128 BPM driving pulse" if re.search(r"киберпанк|cyberpunk|электрон|синт|synth|рок|rock|панк|punk|метал|metal|рэп|rap", low) else "120 BPM steady pulse"
    return f"{genre}, {voice}, {tempo}, warm mid-range, {_STYLE_QUALITY}"

def _norm_tag(tag: str) -> str:
    t = tag.split(":", 1)[0].strip()
    low = t.lower()
    if low in _TAG_RU_EN:
        return _TAG_RU_EN[low]
    parts = low.split(None, 1)
    if len(parts) == 2 and parts[0] in _TAG_RU_EN and any(c.isdigit() for c in parts[1]):
        return f"{_TAG_RU_EN[parts[0]]} {parts[1].strip()}"
    return t

def _split_sections(lyrics: str, max_secs: int = 12):
    sections, cur_tag, cur = list(), None, list()
    for ln in lyrics.strip().splitlines():
        m = re.match(r"^\s*\[(.+?)\]\s*$", ln)
        if m:
            if cur and "\n".join(cur).strip():
                sections.append((cur_tag or "Verse", "\n".join(cur).strip()))
            cur_tag, cur = _norm_tag(m.group(1)), list()
        else:
            cur.append(ln)
    if cur and "\n".join(cur).strip():
        sections.append((cur_tag or "Verse", "\n".join(cur).strip()))
    if len(sections) < 2:
        paras = [p.strip() for p in re.split(r"\n\s*\n", lyrics.strip()) if p.strip()]
        if len(paras) > 1:
            sections = _auto_tag_stanzas(paras)
    if len(sections) == 1:
        text = sections[0][1]
        sents = re.split(r"(?<=[.!?…])\s+", text)
        if len(sents) < 2:
            words = text.split()
            sents = [" ".join(words[i:i + 12]) for i in range(0, len(words), 12)]
        groups, cur2, cnt = list(), list(), 0
        for s in sents:
            cur2.append(s)
            cnt += len(s.split())
            if cnt >= 40:
                groups.append(" ".join(cur2))
                cur2, cnt = list(), 0
        if cur2:
            if groups and cnt < 12:
                groups[-1] += " " + " ".join(cur2)
            else:
                groups.append(" ".join(cur2))
        if len(groups) > 1:
            sections = [("Verse", g) for g in groups]
    sections = [s for s in sections if not (_BAD_SECTION_RE.search(s[0]) and len(s[1].split()) < 12)]
    return sections[:max_secs]

def _auto_tag_stanzas(paras):
    def norm_lines(p):
        return [re.sub(r"[^a-zа-яё0-9 ]", "", ln.strip().lower()) for ln in p.splitlines() if ln.strip()]
    seqs = [norm_lines(p) for p in paras]
    chorus_ids = set()
    for i in range(len(paras)):
        for j in range(i + 1, len(paras)):
            n = min(3, len(seqs[i]), len(seqs[j]))
            if n >= 3 and seqs[i][:n] == seqs[j][:n]:
                chorus_ids.update((i, j))
    out, verse_no = list(), 0
    for i, p in enumerate(paras):
        lines = [ln for ln in p.splitlines() if ln.strip()]
        if not lines:
            continue
        if len(lines) <= 2 and len(p.split()) <= 8 and _BAD_SECTION_RE.search(p):
            continue
        if i in chorus_ids:
            if i == len(paras) - 1 and len(lines) > 4:
                def _cpl(a, b):
                    n = 0
                    for x, y in zip(a, b):
                        if x != y:
                            break
                        n += 1
                    return n
                cp = max((_cpl(seqs[i], seqs[j]) for j in chorus_ids if j != i), default=0)
                tail = lines[cp:]
                if cp >= 3 and 0 < len(tail) <= 3:
                    out.append(("Chorus", "\n".join(lines[:cp])))
                    out.append(("Outro", "\n".join(tail)))
                    continue
            out.append(("Chorus", p))
        elif i == 0 and len(lines) <= 3:
            out.append(("Intro", p))
        elif i == len(paras) - 1 and len(lines) <= 3:
            out.append(("Outro", p))
        else:
            verse_no += 1
            out.append((f"Verse {verse_no}", p))
    return out

def _rms_env(data, sr, win_s: float):
    w = max(1, int(win_s * sr))
    n = len(data) // w
    if n < 1:
        return np.zeros(1)
    return np.sqrt(np.mean(np.mean(data[:n * w] ** 2, axis=1).reshape(n, w), axis=1))

def _fade_out_pos(b, sr, ov):
    search = min(int(1.2 * sr), max(len(b) - ov, 1))
    tail = b[len(b) - search:]
    env = _rms_env(tail, sr, 0.1)
    k = int(np.argmin(env)) if len(env) else 0
    pos = len(b) - search + int(k * search / max(1, len(env)))
    return max(0, min(pos, len(b) - ov))

def _fade_in_pos(b, sr, ov):
    search = min(int(1.2 * sr), max(len(b) - ov, 1))
    head = b[:search]
    env = _rms_env(head, sr, 0.1)
    if len(env) < 2:
        return 0
    onset = int((int(np.argmax(np.diff(env))) + 1) * search / len(env))
    return max(0, min(onset - ov, len(b) - ov))

def _chunk_is_dead(data, sr) -> bool:
    env = _rms_env(data, sr, 0.5)
    if len(env) < 4:
        return False
    if float(np.max(env)) < 0.02:
        return True
    if float(np.mean(env < 0.015)) > 0.55 and float(np.mean(env > 0.05)) < 0.1:
        return True
    if float(np.mean(np.abs(data) > 0.99)) > 0.08:
        return True
    tail = data[-int(0.3 * sr):]
    tail_rms = float(np.sqrt(np.mean(tail**2)))
    return tail_rms > 0.6 * float(np.max(env))

def _detect_stutter(data, sr, min_run_s=0.5, min_rms=0.004):
    """QC hint: 'stuck sample' stutter - a short fragment repeats
    sample-identically for > min_run_s. Sliding 0.5 s windows: FFT
    autocorrelation finds a repeat period (5..160 ms, corr > 0.995), then a
    sample-exactness residual (mean |x[t+L]-x[t]| < 3e-4) verifies it - a
    residual sustained tones never pass. Never auto-fixes. Returns up to 6
    timestamps (seconds)."""
    if data.ndim == 1:
        data = data[:, None]
    mono = data.mean(axis=1).astype(np.float64)
    W = int(0.5 * sr)
    H = W // 2
    if len(mono) < W + int(min_run_s * sr):
        return []
    lag_lo, lag_hi = max(2, int(0.005 * sr)), min(W - 2, int(0.16 * sr))
    nfft = 1 << (2 * W - 1).bit_length()
    flags = list()
    for s in range(0, len(mono) - W + 1, H):
        seg = mono[s:s + W]
        if float(np.sqrt(np.mean(seg ** 2))) < min_rms:
            continue
        seg0 = seg - seg.mean()
        F = np.fft.rfft(seg0, nfft)
        ac = np.fft.irfft(F * np.conj(F))[:W]
        lags = np.arange(lag_lo, lag_hi)
        cc = ac[lags] / (W - lags) * (W / (ac[0] + 1e-12))
        k = int(np.argmax(cc)) + lag_lo
        if cc[k - lag_lo] > 0.995 and float(np.mean(np.abs(seg[k:] - seg[:-k]))) < 3e-4:
            flags.append(s)
    times, i = list(), 0
    while i < len(flags):
        j = i
        while j + 1 < len(flags) and flags[j + 1] - flags[j] <= H:
            j += 1
        if (flags[j] - flags[i]) / sr + W / sr >= min_run_s:
            times.append(round((flags[i] + flags[j] + W) / 2.0 / sr, 1))
        i = j + 1
    return times[:6]

def _trim_loop_tail(data, sr):
    env = _rms_env(data, sr, 0.1)
    n = len(env)
    tail_len = min(n, 200)
    seg = env[-tail_len:]
    if n < 100:
        return data
    best_p, best_c = 0, 0.0
    for p in range(20, 80):
        a, b = seg[p:], seg[:-p]
        if len(a) < 50:
            break
        c = float(np.corrcoef(a, b)[0, 1])
        if c > best_c:
            best_p, best_c = p, c
    if best_c > 0.9:
        best_p = min(p for p in range(20, 80) if p <= len(seg) - 50 and float(np.corrcoef(seg[p:], seg[:-p])[0, 1]) >= best_c - 0.02)
        cut = len(data) - best_p * int(0.1 * sr) * 2
        if cut > len(data) * 0.5:
            print(f"[Postprocess] loop tail detected (period {best_p * 0.1:.1f}s, corr {best_c:.2f}): trimmed {(len(data) - cut) / sr:.1f}s")
            return data[:cut]
    return data

def _final_fade(data, sr, dur=2.0):
    n = int(dur * sr)
    if len(data) <= n:
        return data
    out = data.copy()
    out[-n:] *= np.linspace(1.0, 0.0, n)[:, None]
    return out

def _trim_silence_gaps(data, sr, win_s=0.1, max_gap=3.0, rel=0.03, bpm=120.0):
    """Gentle silence compression: only long quiet runs (> max_gap) are
    shortened, from the middle of the run, on the eighth-note beat grid, on
    zero crossings, joined with equal-power 40 ms fades. Pauses under max_gap,
    reverb tails and musical rests are never touched."""
    if data.ndim == 1:
        data = data[:, None]
    mono = data.mean(axis=1)
    win = max(1, int(win_s * sr))
    n = len(mono) // win
    if n < 10:
        return data
    env = np.sqrt((mono[:n * win].reshape(n, win) ** 2).mean(axis=1))
    thr = max(rel * float(np.percentile(env, 95)), 1e-4)
    quiet = env < thr
    beat = 60.0 / max(30.0, float(bpm)) / 2.0
    grid = max(2.0, beat * sr)
    keep = max(grid, int(max_gap / beat) * grid)
    xf = max(1, int(0.04 * sr))
    edge = max(xf + 1, int(0.05 * sr))

    def _zc(x):
        x = int(x)
        lo, hi = max(1, x - 200), min(len(mono) - 2, x + 200)
        if hi - lo < 4:
            return x
        seg = mono[lo:hi]
        zc = np.where(np.diff(np.signbit(seg)))[0]
        return lo + int(zc[np.argmin(np.abs(zc - (x - lo)))]) if len(zc) else x

    cuts = list()
    i = 0
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            run = (j - i) * win
            if run > keep + 2 * win:
                remove = int((run - keep) / grid) * grid
                if remove >= grid:
                    a = int(round((i * win + keep / 2) / grid)) * grid
                    b = a + remove
                    if a > edge and b < len(data) - edge and b - a > 2 * xf:
                        cuts.append((_zc(a), _zc(b)))
            i = j
        else:
            i += 1
    cuts = cuts[:16]
    if not cuts:
        return data
    cuts = [(a, b) for a, b in cuts if b > a + 2 * xf]
    if not cuts:
        return data
    segs, junctions, prev, pos = list(), list(), 0, 0
    for a, b in cuts:
        left = data[prev:a]
        segs.append(left)
        pos += len(left)
        junctions.append(pos)
        prev = b
    segs.append(data[prev:])
    glued = np.concatenate(segs, axis=0)
    for p in junctions:
        fo = min(xf, p)
        if fo > 0:
            glued[p - fo:p] *= np.cos(np.linspace(0.0, np.pi / 2, fo))[:, None]
        fi = min(xf, len(glued) - p)
        if fi > 0:
            glued[p:p + fi] *= np.sin(np.linspace(0.0, np.pi / 2, fi))[:, None]
    print(f"[Postprocess] silence gaps compressed: {len(cuts)} splice(s) on beat grid "
          f"({beat:.2f}s), {int(sum(b - a for a, b in cuts) / sr)}s removed, equal-power fade-joined")
    return glued

def _split_long_sections(sections, style, max_lines=4):
    out = list()
    for tag, text in sections:
        lines = [l for l in text.splitlines() if l.strip()]
        dur = section_duration(tag, text, _plan_bpm(style), floor=25.0, cap=_chunk_cap())
        if len(lines) <= max_lines or dur <= 30.0:
            out.append((tag, text))
            continue
        parts = [lines[i:i + max_lines] for i in range(0, len(lines), max_lines)]
        for j, p in enumerate(parts):
            out.append((f"{tag} {j + 1}/{len(parts)}", "\n".join(p)))
    return out

def glue_chunks(buffers, sr, xf: float = 0.4, bpm: float = 120.0):
    nch = max(b.shape[1] for b in buffers)
    base = max(1, int(xf * sr))
    min_b = min(len(b) for b in buffers)
    ov = max(1, min(base, min_b))
    # adaptive: longer crossfade when boundary contrast is high (loud<->quiet)
    try:
        ratio_max = 1.0
        for k in range(len(buffers) - 1):
            tail = buffers[k][-base:]
            head = buffers[k + 1][:base]
            e1 = float(np.sqrt(np.mean(tail.astype(np.float64) ** 2)) + 1e-9)
            e2 = float(np.sqrt(np.mean(head.astype(np.float64) ** 2)) + 1e-9)
            ratio_max = max(ratio_max, max(e1, e2) / min(e1, e2))
        scale = min(2.0, 0.75 + 0.25 * ratio_max)
        ov = max(1, min(int(0.9 * sr), min_b, int(base * scale)))
    except Exception:
        pass
    pieces = list()
    for b in buffers:
        if b.shape[1] < nch:
            b = np.concatenate([b, np.repeat(b[:, -1:], nch - b.shape[1], axis=1)], axis=1)
        pieces.append(b.astype(np.float64))
    fo = [_snap_beat(_fade_out_pos(pieces[k], sr, ov), sr, bpm, div=2) for k in range(len(pieces) - 1)]
    fo = [max(1, min(f, len(pieces[k]) - ov)) for k, f in enumerate(fo)]
    fi = [min(_fade_in_pos(pieces[k + 1], sr, ov), fo[k] - 1) for k in range(len(pieces) - 1)]
    total = max(1, sum(fo[k] - fi[k] for k in range(len(pieces) - 1)) + len(pieces[-1]))
    out = np.zeros((total, nch))
    pos = 0
    for k, b in enumerate(pieces):
        L = len(b)
        w = np.ones((L, 1))
        if k < len(pieces) - 1:
            w[fo[k]:] = 0.0
            w[fo[k]:fo[k] + ov] = np.cos(np.linspace(0.0, np.pi / 2, ov))[:, None]
        if k > 0:
            w[:fi[k - 1]] = 0.0
            w[fi[k - 1]:fi[k - 1] + ov] = np.sin(np.linspace(0.0, np.pi / 2, ov))[:, None]
        out[pos:pos + L] += b * w
        if k < len(pieces) - 1:
            pos += fo[k] - fi[k]
    return out

def _fit_sample_rate(data, sr, target_sr):
    """Band-limited resampler (windowed-sinc, Kaiser 8.6), anti-aliased on
    downscale, unity DC gain. Replaces linear interpolation (no aliasing,
    true duration)."""
    if sr == target_sr:
        return data, sr
    if data.ndim == 1:
        data = data[:, None]
    src = data.astype(np.float64)
    n = len(src)
    ratio = target_sr / float(sr)
    n_out = max(1, int(round(n * ratio)))
    cut = min(1.0, ratio) * 0.94
    half = max(8, int(round(16.0 / max(min(1.0, ratio), 0.125))))
    taps = np.arange(-half, half + 1, dtype=np.int64)
    win = np.kaiser(2 * half + 1, 8.6)
    step = sr / float(target_sr)
    out = np.empty((n_out, src.shape[1]), dtype=np.float32)
    blk = 1 << 15
    for s in range(0, n_out, blk):
        e = min(n_out, s + blk)
        t = np.arange(s, e, dtype=np.float64) * step
        i0 = np.floor(t).astype(np.int64)
        frac = t - i0
        idx = np.clip(i0[:, None] + taps[None, :], 0, n - 1)
        k = taps[None, :].astype(np.float64) - frac[:, None]
        h = np.sinc(cut * k) * cut * win[None, :]
        h /= h.sum(axis=1, keepdims=True)
        out[s:e] = np.einsum("bkc,bk->bc", src[idx], h).astype(np.float32)
    return out, target_sr

async def _yue_synth(session, payload):
    await _vram_guard("yue synth")
    async with session.post(f"{YUE_BASE}/synth", json=payload) as resp:
        if resp.status != 200:
            raise RuntimeError(f"synth failed: {resp.status}")
        yue_id = (await resp.json())["id"]
    dl = _poll_deadline()
    while True:
        _poll_check(dl, "synth")
        await asyncio.sleep(0.5)
        async with session.get(f"{YUE_BASE}/job?id={yue_id}") as st_resp:
            st = await st_resp.json()
            if st.get("status") == "done":
                break
            if st.get("status") in ("failed", "cancelled"):
                oom = _engine_log_oom("yue")
                if oom:
                    print(f"[VRAM] OOM in engine log: {oom[-1]}")
                    print("[VRAM] restarting yue engine to release memory...")
                    try:
                        await engine_restart("OOM detected in engine log")
                    except Exception as e:
                        print(f"[VRAM] OOM restart failed ({e})")
                    raise RuntimeError("engine job failed (CUDA OOM — движок перезапущен, попробуй профиль Low VRAM)")
                raise RuntimeError("engine job failed")
    async with session.get(f"{YUE_BASE}/job?id={yue_id}&result=1") as res_resp:
        raw = await res_resp.read()
        items = parse_multipart(raw, res_resp.headers.get("Content-Type", ""))
    items = [i for i in items if i["ext"] == "wav"] or items[:1]
    if not items:
        raise RuntimeError("engine returned no audio")
    return items[0]["audio"]

async def _yue_tokenize(session, audio_bytes) -> str:
    try:
        form = aiohttp.FormData()
        form.add_field("audio", audio_bytes, filename="ref.wav", content_type="audio/wav")
        async with session.post(f"{YUE_BASE}/tokenize", data=form) as resp:
            if resp.status != 200:
                print(f"[!!] tokenize: HTTP {resp.status} from /tokenize (no tokenizer route? check the --tokenizer flag on yue-server)")
                return ""
            jid = (await resp.json())["id"]
        dl = _poll_deadline()
        while True:
            _poll_check(dl, "tokenize")
            await asyncio.sleep(0.5)
            async with session.get(f"{YUE_BASE}/job?id={jid}") as st_resp:
                st = await st_resp.json()
                if st.get("status") == "done":
                    break
                if st.get("status") in ("failed", "cancelled"):
                    print("[!!] tokenize job FAILED in engine - binding will be OFF (vocals float, genre drifts)")
                    print("     Top cause: models/MERT-v2-FullSong-Q8_0.gguf missing - the tokenizer GGUF expects it beside it.")
                    print("     Check the yue-server console for '[Tokenizer] FATAL: ... expects ... beside it', then re-run download_all.py")
                    return ""
        async with session.get(f"{YUE_BASE}/job?id={jid}&result=1") as res_resp:
            raw = await res_resp.read()
            ctype = res_resp.headers.get("Content-Type", "")
        msg = email.message_from_bytes(b"Content-Type: " + ctype.encode("utf-8") + b"\r\n\r\n" + raw)
        for part in msg.walk():
            if part.get_content_type() == "application/json":
                codes = json.loads(part.get_payload(decode=True).decode("utf-8")).get("codes", "")
                if codes:
                    print(f"[Super] tokenize: {len([x for x in codes.split(',') if x.strip()])} codes")
                else:
                    print("[!!] tokenize: engine returned empty codes")
                return codes
        print(f"[!!] tokenize: no application/json part in engine answer (ctypes: {[p.get_content_type() for p in msg.walk()]})")
    except Exception as e:
        print(f"[Super] tokenize unavailable: {e}")
    return ""

async def _ace_minus(session, caption, duration):
    """Instrumental minus from acestep.cpp (ACE-Step 1.5).

    The server is synchronous: POST /synth answers with multipart/mixed
    (audio + latent parts) after the full render, so this needs the long
    ENGINE_TIMEOUT_S instead of the old /job polling API.
    """
    await _vram_guard("ace minus")
    payload = {"caption": caption, "lyrics": "[Instrumental]", "duration": round(float(duration), 1), "output_format": "wav32", "lm_batch_size": 1, "synth_batch_size": 1, "seed": -1}
    await _vram_guard("ace minus")
    print(f"[ACE] /synth: dur={duration:.0f}s (LM + DiT render, can take a while - no progress until done)")
    async with session.post(f"{ACE_BASE}/synth", json=payload,
                            timeout=aiohttp.ClientTimeout(total=ENGINE_TIMEOUT_S)) as resp:
        if resp.status != 200:
            raise RuntimeError(f"ace synth failed: {resp.status}")
        raw = await resp.read()
    items = parse_multipart(raw, resp.headers.get("Content-Type", ""))
    wav_items = [i for i in items if i["ext"] == "wav"]
    if not wav_items:
        raise RuntimeError("ace returned no audio")
    return wav_items[0]["audio"]

async def _yue_tokenize_long(session, audio_bytes, part_s=100.0):
    data, sr = sf.read(io.BytesIO(audio_bytes), always_2d=True)
    part = int(part_s * sr)
    codes_parts = list()
    for off in range(0, len(data) - sr // 2, part):
        piece = data[off:off + part]
        buf = io.BytesIO()
        sf.write(buf, piece, sr, format="WAV", subtype="FLOAT")
        c = await _yue_tokenize(session, buf.getvalue())
        if not c:
            print(f"[Super] long tokenize: part {len(codes_parts) + 1} failed at {off / sr:.0f}s")
            return ""
        codes_parts.append(c)
    codes = ",".join(codes_parts)
    print(f"[Super] long tokenize: {len(codes_parts)} parts, {len([x for x in codes.split(',') if x.strip()])} codes")
    return codes

def _slim_wav(audio_bytes, mono_16k=False):
    data, sr = sf.read(io.BytesIO(audio_bytes), always_2d=True)
    if mono_16k:
        step = max(1, int(round(sr / 16000.0)))
        data = data[::step]
        sr = sr // step
        if data.shape[1] > 1:
            data = data.mean(axis=1, keepdims=True)
    elif data.shape[1] > 1:
        data = data.mean(axis=1, keepdims=True)
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()

async def _yue_transcribe(session, audio_bytes):
    for slim in (False, True):
        payload = _slim_wav(audio_bytes, mono_16k=slim)
        form = aiohttp.FormData()
        form.add_field("audio", payload, filename="minus.wav", content_type="audio/wav")
        async with session.post(f"{YUE_BASE}/transcribe", data=form) as resp:
            if resp.status == 413:
                print(f"[Super] transcribe: 413 payload too large ({len(payload) // 1024 // 1024} MB), retrying smaller")
                continue
            if resp.status != 200:
                raise RuntimeError(f"transcribe failed: {resp.status}")
            job = await resp.json()
            job_id = job["id"]
            break
    else:
        raise RuntimeError("transcribe failed: 413")
    dl = _poll_deadline()
    while True:
        _poll_check(dl, "transcribe")
        await asyncio.sleep(1.0)
        async with session.get(f"{YUE_BASE}/job?id={job_id}") as st_resp:
            st = await st_resp.json()
            if st.get("status") == "done":
                break
            if st.get("status") in ("failed", "cancelled"):
                raise RuntimeError("transcribe job failed")
    async with session.get(f"{YUE_BASE}/job?id={job_id}&result=1") as res_resp:
        raw = await res_resp.read()
        ctype = res_resp.headers.get("Content-Type", "")
        msg = email.message_from_bytes(b"Content-Type: " + ctype.encode("utf-8") + b"\r\n\r\n" + raw)
        for part in msg.walk():
            if part.get_content_type() == "application/json":
                payload = json.loads(part.get_payload(decode=True).decode("utf-8"))
                return (payload.get("abc") or "").strip()
    return ""

_yue_synth_base = _yue_synth

async def _yue_synth(session, payload):
    """Timed wrapper: records synth duration to the benchmark event log."""
    t0 = time.perf_counter()
    ok = True
    try:
        return await _yue_synth_base(session, payload)
    except Exception:
        ok = False
        raise
    finally:
        await asyncio.to_thread(
            _benchmark.record_event, _logs_dir(), "synth",
            time.perf_counter() - t0, _PROFILE["name"],
            {"ok": ok, "duration": float(payload.get("duration") or 0.0)})

_yue_tokenize_long_base = _yue_tokenize_long

async def _yue_tokenize_long(session, audio_bytes, part_s=100.0):
    t0 = time.perf_counter()
    try:
        return await _yue_tokenize_long_base(session, audio_bytes, part_s)
    finally:
        await asyncio.to_thread(
            _benchmark.record_event, _logs_dir(), "tokenize",
            time.perf_counter() - t0, _PROFILE["name"])

_ace_minus_base = _ace_minus

async def _ace_minus(session, caption, duration):
    t0 = time.perf_counter()
    ok = True
    try:
        return await _ace_minus_base(session, caption, duration)
    except Exception:
        ok = False
        raise
    finally:
        await asyncio.to_thread(
            _benchmark.record_event, _logs_dir(), "minus",
            time.perf_counter() - t0, _PROFILE["name"],
            {"ok": ok, "duration": float(duration or 0.0)})

_yue_transcribe_base = _yue_transcribe

async def _yue_transcribe(session, audio_bytes):
    t0 = time.perf_counter()
    try:
        return await _yue_transcribe_base(session, audio_bytes)
    finally:
        await asyncio.to_thread(
            _benchmark.record_event, _logs_dir(), "transcribe",
            time.perf_counter() - t0, _PROFILE["name"])

def _abc_duration(abc):
    qpm, beats, body, bars = 120.0, 4.0, False, 0
    for ln in abc.splitlines():
        if not body and len(ln) >= 2 and ln[0].isalpha() and ln[1] == ":":
            m = re.match(r"Q:\s*\d+/\d+\s*=\s*(\d+(?:\.\d+)?)", ln)
            if m:
                qpm = float(m.group(1))
            else:
                m = re.match(r"Q:\s*(\d+(?:\.\d+)?)", ln)
                if m:
                    qpm = float(m.group(1))
            m = re.match(r"M:\s*(\d+)\s*/\s*\d+", ln)
            if m:
                beats = max(2.0, float(m.group(1)))
            continue
        body = True
        if ln.strip().startswith("%"):
            continue
        bars += ln.count("|")
    return bars * beats * 60.0 / max(30.0, qpm)

def _abc_slice(abc, start_s, dur_s):
    lines = abc.splitlines()
    header, body = list(), list()
    for ln in lines:
        if not body and len(ln) >= 2 and ln[0].isalpha() and ln[1] == ":":
            header.append(ln)
        else:
            body.append(ln)
    qpm, beats = 120.0, 4.0
    for ln in header:
        m = re.match(r"Q:\s*\d+/\d+\s*=\s*(\d+(?:\.\d+)?)", ln)
        if m:
            qpm = float(m.group(1))
        else:
            m = re.match(r"Q:\s*(\d+(?:\.\d+)?)", ln)
            if m:
                qpm = float(m.group(1))
        m = re.match(r"M:\s*(\d+)\s*/\s*\d+", ln)
        if m:
            beats = max(2.0, float(m.group(1)))
    sec_per_bar = beats * 60.0 / max(30.0, qpm)
    out, t, started = list(), 0.0, False
    for ln in body:
        if "|" not in ln:
            if started:
                out.append(ln)
            continue
        line_dur = max(1.0, ln.count("|") * sec_per_bar)
        if not started and t + line_dur > start_s:
            started = True
        if started:
            out.append(ln)
        t += line_dur
        if started and t >= start_s + dur_s:
            break
    if not out:
        return ""
    return "\n".join(header + out) + "\n"

async def _run_super_job(local_id, title, style, lyrics, body):
    steps = int(body.get("steps", 48))
    try:
        seed = int(body.get("seed") or 0)
    except Exception:
        seed = 0
    sections = _split_long_sections(_split_sections(lyrics), style)
    ext_codes = (body.get("source_tokens") or "").strip()
    user_abc_plan = (body.get("abc") or "").strip()
    sec_durs = plan_durations(sections, style, abc=user_abc_plan)
    plan_bpm = _plan_bpm(style, user_abc_plan)
    print("[Planner] {:.0f} bpm, {} sections: {}".format(
        plan_bpm, len(sections), ", ".join(f"{d:.1f}s" for d in sec_durs)))
    minus_name = None
    abc_score = ""
    minus_key = None
    job = ACTIVE_JOBS[local_id] = {"id": local_id, "yue_id": "", "title": f"{title} 🏆", "style": style, "stage": f"План: {len(sections)} кусков", "started": time.time()}
    _CURRENT_JOB.append(local_id)
    try:
        async with aiohttp.ClientSession() as session:
            user_abc = (body.get("abc") or "").strip()
            if user_abc:
                abc_score = user_abc
                print(f"[Super] custom score mode (MIDI-first): {len(user_abc.splitlines())} lines, skipping ACE minus and transcribe")
            m_dur = -1.0
            if body.get("ace_minus") and not ext_codes and sections and not user_abc:
                total_dur = min(sum(sec_durs) + 10.0, 570.0)
                ace_cap = re.sub(r"[a-z\u0430-\u044f\u0451\-]*\s*vocal[a-z\u0430-\u044f\u0451]*(\s+(in|на)\s+[a-z\u0430-\u044f\u0451]+)?", "", style, flags=re.I)
                ace_cap = re.sub(r"\s*,\s*", ", ", ace_cap).strip(" ,;")
                ace_cap = (ace_cap + ", " if ace_cap else "") + "instrumental, no vocals"
                ACTIVE_JOBS[local_id]["stage"] = f"🧟 Гибрид: минус от ACE-Step ({int(total_dur)}s)"
                print(f"[Super] ACE hybrid: minus caption='{ace_cap}' dur={total_dur:.0f}s")
                try:
                    minus = await _ace_minus(session, ace_cap, total_dur)
                except RuntimeError as e:
                    print(f"[Super] ACE minus failed at {total_dur:.0f}s ({e}), retrying with 300s cap")
                    total_dur = min(total_dur, 300.0)
                    minus = await _ace_minus(session, ace_cap, total_dur)
                mdata, msr = sf.read(io.BytesIO(minus), always_2d=True)
                mdata = trim_parasitic_tail(mdata, msr)
                mdata = _trim_fade_tail(mdata, msr)
                mbuf = io.BytesIO()
                sf.write(mbuf, mdata, msr, format="WAV", subtype="FLOAT")
                minus = mbuf.getvalue()
                try:
                    m_dur = sf.info(io.BytesIO(minus)).duration
                except Exception:
                    m_dur = -1.0
                minus_name = f"{uuid.uuid4().hex[:10]}-ace-minus.wav"
                with open(os.path.join(OUTPUT_DIR, minus_name), "wb") as f:
                    f.write(minus)
                print(f"[Super] ACE minus ready: {m_dur:.1f}s, saved output/{minus_name}")
                try:
                    minus_key = await asyncio.to_thread(
                        _keydetect.detect_key_file, os.path.join(OUTPUT_DIR, minus_name))
                except Exception:
                    minus_key = None
                if minus_key:
                    print(f"[Super] minus key: {minus_key['name']} (conf {minus_key['confidence']:.2f})")
                ACTIVE_JOBS[local_id]["stage"] = "🧟 Гибрид: разбор нот минуса (SheetSage2)"
                try:
                    abc_score = await _yue_transcribe(session, minus)
                except Exception as e:
                    print(f"[Super] transcribe failed ({e}); falling back to token binding")
                if abc_score:
                    print(f"[Super] cover mode: score ready, {len(abc_score.splitlines())} lines")
                else:
                    ACTIVE_JOBS[local_id]["stage"] = "🧟 Гибрид: токенизация минуса"
                    ext_codes = await _yue_tokenize_long(session, minus)
                    if not ext_codes:
                        print("[Super] ACE minus tokenize failed, falling back to YuE2 minus per chunk")
            if abc_score:
                if minus_key:
                    abc_score, _kch = _keydetect.abc_ensure_key(
                        abc_score, (minus_key["tonic"], minus_key["mode"]))
                    if _kch:
                        print(f"[Super] K: header injected from minus key ({minus_key['name']})")
                try:
                    with open(os.path.join(OUTPUT_DIR, f"{local_id}-score.abc"), "w", encoding="utf-8") as f:
                        f.write(abc_score.rstrip() + "\n")
                    print(f"[Super] score saved: output/{local_id}-score.abc")
                except Exception as e:
                    print(f"[Super] score save failed: {e}")
            ace_minus_file = minus_name if body.get("ace_minus") else None
            chunks, sr_ref, qc, sec_lens = list(), None, list(), [0.0]
            if abc_score:
                score_dur = _abc_duration(abc_score)
                avail = max(0.0, m_dur - 5.0) if m_dur > 0 else max(0.0, score_dur - 3.0)
                total = sum(sec_durs)
                if total > avail > 0:
                    sec_durs = [d * avail / total for d in sec_durs]
                    src = "external minus" if m_dur > 0 else f"score ({score_dur:.0f}s)"
                    print(f"[Super] {src} shorter than lyrics plan ({avail:.0f}s < {total:.0f}s): sections scaled x{avail / total:.2f}")
            elif ext_codes:
                avail = len([x for x in ext_codes.split(",") if x.strip()]) / 25.0 - 5.0
                total = sum(sec_durs)
                if total > avail > 0:
                    sec_durs = [d * avail / total for d in sec_durs]
                    print(f"[Super] external minus shorter than lyrics plan ({avail:.0f}s < {total:.0f}s): sections scaled x{avail / total:.2f}")
            minus_len_s = len([x for x in ext_codes.split(",") if x.strip()]) / 25.0 if ext_codes else 0.0
            bpm = _parse_bpm(style, abc_score)
            if abc_score:
                windows, w_off, w_idx = list(), 0.0, list()
                for i, d in enumerate(sec_durs):
                    if w_idx and (sum(sec_durs[j] for j in w_idx) + d > 100.0 or len(w_idx) >= 3):
                        windows.append((w_off, sum(sec_durs[j] for j in w_idx), w_idx))
                        w_off += sum(sec_durs[j] for j in w_idx)
                        w_idx = list()
                    w_idx.append(i)
                if w_idx:
                    windows.append((w_off, sum(sec_durs[j] for j in w_idx), w_idx))
                for wi, (w_off, w_dur, w_idx2) in enumerate(windows):
                    if local_id not in ACTIVE_JOBS:
                        return
                    frag = _abc_slice(abc_score, w_off, w_dur)
                    if not frag:
                        print(f"[Super] cover window {wi + 1}: empty abc fragment, skipped")
                        continue
                    w_tags = " + ".join(sections[j][0] for j in w_idx2)
                    sec_lyr = "\n".join(f"[{sections[j][0]}]\n{sections[j][1]}" for j in w_idx2) + "\n[Fade Out]\n[End]"
                    ACTIVE_JOBS[local_id]["stage"] = f"Кусок {wi + 1}/{len(windows)} ({w_tags}): вокал по нотам"
                    vp = {"style": style, "lyrics": sec_lyr, "abc": frag, "cot": "full", "duration": w_dur + 2.5, "steps": steps, "lm_batch_size": 1, "synth_batch_size": 1, "output_format": "wav32"}
                    if seed > 0:
                        vp["seed"] = seed
                        vp["lm_seed"] = seed
                    voc = await _yue_synth(session, vp)
                    if local_id not in ACTIVE_JOBS:
                        return
                    data, sr = sf.read(io.BytesIO(voc), always_2d=True)
                    retried = False
                    if _chunk_is_dead(data, sr):
                        ACTIVE_JOBS[local_id]["stage"] = f"Кусок {wi + 1}/{len(windows)} ({w_tags}): брак, перегенерация"
                        voc = await _yue_synth(session, vp)
                        if local_id not in ACTIVE_JOBS:
                            return
                        data, sr = sf.read(io.BytesIO(voc), always_2d=True)
                        retried = True
                    if sr_ref is None:
                        sr_ref = sr
                    else:
                        data, sr = _fit_sample_rate(data, sr, sr_ref)
                    data = trim_parasitic_tail(data, sr)
                    n_seams = 0  # real seams handled by glue_chunks crossfade at boundaries
                    qc.append({"chunk": len(qc) + 1, "tag": w_tags, "seams": n_seams, "ref": True, "retry": retried, "w_off": w_off, "w_dur": w_dur, "lyr": sec_lyr, "dur": w_dur + 2.5})
                    chunks.append(data.astype(np.float32))
            chunks_since_restart = 0
            for i, (tag, text) in enumerate(() if abc_score else sections):
                if local_id not in ACTIVE_JOBS:
                    return
                if _breather_every() > 0 and chunks_since_restart >= _breather_every():
                    print(f"[Super] preventive engine breather: {chunks_since_restart} chunks since last restart")
                    ACTIVE_JOBS[local_id]["stage"] = "Передышка движка: перезапуск yue-server..."
                    try:
                        await engine_restart(f"preventive breather after {chunks_since_restart} chunks")
                    except Exception as e:
                        print(f"[Super] preventive restart failed ({e}) - continuing anyway")
                    chunks_since_restart = 0
                qc_why = "ok"
                sec_lyr = f"[{tag}]\n{text}"
                sec_dur = sec_durs[i]
                inst, codes = None, ""
                if ext_codes:
                    n_all = len([x for x in ext_codes.split(",") if x.strip()])
                    off = sec_lens[-1]
                    avail = n_all / 25.0 - off
                    if avail < 7.5:
                        print(f"[Super] external minus exhausted at {off:.1f}s, chunk {i + 1}/{len(sections)} skipped")
                        break
                    voc_dur = max(5.0, min(sec_dur - 2.5, avail - 2.5))
                    codes = ext_codes
                else:
                    ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): минус"
                    inst = await _yue_synth(session, {"style": style, "lyrics": "[Instrumental]", "cot": "full", "duration": sec_dur, "steps": steps, "lm_batch_size": 1, "synth_batch_size": 1, "output_format": "wav32"})
                    if local_id not in ACTIVE_JOBS:
                        return
                    try:
                        inst_dur_dbg = sf.info(io.BytesIO(inst)).duration
                    except Exception:
                        inst_dur_dbg = -1.0
                    cap_inst = inst_dur_dbg - 2.5 if inst_dur_dbg > 0 else sec_dur
                    voc_dur = max(10.0, min(sec_dur, cap_inst))
                    print(f"[Super] chunk {i + 1} ({tag}): inst={inst_dur_dbg:.1f}s sec={sec_dur:.1f}s voc_dur={voc_dur:.1f}s")
                    ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): токенизация"
                    codes = await _yue_tokenize(session, inst)
                    if codes:
                        n_codes = len([x for x in codes.split(",") if x.strip()])
                        voc_dur = max(10.0, min(voc_dur, n_codes / 25.0 - 2.5))
                        print(f"[Super] chunk {i + 1} ({tag}): codes={n_codes} voc_dur={voc_dur:.1f}s")
                    else:
                        print(f"[!!] chunk {i + 1} ({tag}): binding OFF - no source codes, vocal will float (genre may drift)")
                src_start = sec_lens[-1]
                if inst is not None:
                    window = _binding_window(inst_dur_dbg if inst_dur_dbg > 0 else sec_dur)
                    voc_dur = max(10.0, sec_dur - window)
                else:
                    window = _binding_window(avail)
                    voc_dur = max(5.0, min(sec_dur - window, avail - window - 2.5))
                if codes:
                    sec_lens.append(src_start + window)
                    total_dur = window + voc_dur
                    src_end = src_start + window
                else:
                    sec_lens.append(src_start + voc_dur)
                    total_dur = voc_dur
                    src_end = src_start + voc_dur
                ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): вокал"
                vp = {"style": style, "lyrics": sec_lyr + "\n[Fade Out]\n[End]", "cot": "full", "duration": total_dur, "steps": steps, "lm_batch_size": 1, "synth_batch_size": 1, "output_format": "wav32"}
                if seed > 0:
                    vp["seed"] = seed
                    vp["lm_seed"] = seed
                if codes:
                    vp.update({"source_tokens": codes, "source_start": src_start, "source_end": src_end})
                try:
                    voc = await _yue_synth(session, vp)
                except RuntimeError as e:
                    if not codes:
                        raise
                    n_codes_dbg = len([x for x in codes.split(",") if x.strip()])
                    print(f"[Super] chunk {i + 1}: vocal with binding failed ({e}); codes={n_codes_dbg}, voc_dur={voc_dur:.1f}s; breather 5s, second chance with binding")
                    ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): второй шанс привязки"
                    await _vram_guard("binding second chance")
                    await asyncio.sleep(5.0)
                    try:
                        voc = await _yue_synth(session, vp)
                        print(f"[Super] chunk {i + 1}: binding OK on second chance")
                        qc_why = "binding ok on 2nd try"
                    except RuntimeError as e2:
                        print(f"[Super] chunk {i + 1}: binding failed twice ({e2}) - engine breather, then third try WITH binding")
                        ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): перезапуск движка"
                        ok_re = False
                        try:
                            ok_re = await engine_restart(f"binding failed 2x at chunk {i + 1}")
                        except Exception as e_re:
                            print(f"[Super] engine restart failed ({e_re})")
                        chunks_since_restart = 0
                        if ok_re:
                            ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): третья попытка привязки"
                            try:
                                voc = await _yue_synth(session, vp)
                                print(f"[Super] chunk {i + 1}: binding OK after engine restart")
                                qc_why = "binding ok after engine restart"
                            except RuntimeError as e3:
                                print(f"[Super] chunk {i + 1}: binding failed after restart ({e3}) - fallback without tokens")
                        if not qc_why.startswith("binding"):
                            print(f"[Super] chunk {i + 1}: falling back to vocal without source tokens")
                            ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): вокал без привязки"
                            vp2 = dict(vp)
                            vp2.pop("source_tokens", None)
                            vp2.pop("source_start", None)
                            vp2.pop("source_end", None)
                            vp2["duration"] = sec_dur
                            vp2["cot"] = "full"
                            voc = await _yue_synth(session, vp2)
                            vp = vp2
                            codes = ""
                            qc_why = "fallback: binding failed 3x"
                if local_id not in ACTIVE_JOBS:
                    return
                data, sr = sf.read(io.BytesIO(voc), always_2d=True)
                retried = False
                if _chunk_is_dead(data, sr):
                    ACTIVE_JOBS[local_id]["stage"] = f"Кусок {i + 1}/{len(sections)} ({tag}): брак, перегенерация"
                    voc = await _yue_synth(session, vp)
                    if local_id not in ACTIVE_JOBS:
                        return
                    data, sr = sf.read(io.BytesIO(voc), always_2d=True)
                    retried = True
                data, sr = sf.read(io.BytesIO(voc), always_2d=True)
                if sr_ref is None:
                    sr_ref = sr
                else:
                    data, sr = _fit_sample_rate(data, sr, sr_ref)
                data = trim_parasitic_tail(data, sr)
                n_seams = 0  # real seams handled by glue_chunks crossfade at boundaries
                qc.append({"chunk": i + 1, "tag": tag, "seams": n_seams, "ref": bool(codes), "retry": retried, "why": qc_why, "lyr": vp.get("lyrics", ""), "dur": vp.get("duration", 30.0)})
                chunks.append(data.astype(np.float32))
                chunks_since_restart += 1
            if not chunks:
                raise RuntimeError("нет кусков")
            glued = await asyncio.to_thread(glue_chunks, chunks, sr_ref, 0.6 if abc_score else 0.4, bpm)
            print(f"[Super] glued {len(chunks)} chunks, {len(chunks) - 1} beat-aligned crossfade seam(s) at real boundaries only")
            glued = await asyncio.to_thread(_trim_silence_gaps, glued, sr_ref, bpm=bpm)
            glued = await asyncio.to_thread(_trim_loop_tail, glued, sr_ref)
            glued = await asyncio.to_thread(_final_fade, glued, sr_ref)
            glued = await asyncio.to_thread(lambda g: soft_limit(de_ess(g, sr_ref)), glued)
            buf = io.BytesIO()
            sf.write(buf, glued, sr_ref, format="WAV", subtype="FLOAT")
            tid = uuid.uuid4().hex[:10]
            fname = f"{tid}.wav"
            with open(os.path.join(OUTPUT_DIR, fname), "wb") as f:
                f.write(buf.getvalue())
            chunk_files = list()
            for d, q in zip(chunks, qc):
                cfname = f"{tid}-chunk{q['chunk']}.wav"
                with open(os.path.join(OUTPUT_DIR, cfname), "wb") as f:
                    sf.write(f, d, sr_ref, format="WAV", subtype="FLOAT")
                st = await asyncio.to_thread(_detect_stutter, d, sr_ref)
                if st:
                    q["stutter"] = st
                    q["why"] = (q.get("why", "ok") + "; " if q.get("why", "ok") != "ok" else "") \
                        + "статтер@" + ",".join(f"{t:.1f}s" for t in st)
                    print(f"[QC] chunk {q['chunk']}: possible stutter at {st}s")
                chunk_files.append({"tag": q["tag"], "url": f"/output/{cfname}", "chunk": q["chunk"]})
            if abc_score:
                chunk_files.insert(0, {"tag": "\U0001f3bc \u041f\u0430\u0440\u0442\u0438\u0442\u0443\u0440\u0430", "url": f"/output/{local_id}-score.abc"})
            if ace_minus_file:
                chunk_files.insert(1, {"tag": "🧟 ACE минус", "url": f"/output/{ace_minus_file}"})
            if not minus_key:
                try:
                    minus_key = _keydetect.detect_key(glued, sr_ref)
                except Exception:
                    minus_key = None
            if minus_key:
                print(f"[Super] track key: {minus_key['name']}")
            duration = int(round(sf.info(os.path.join(OUTPUT_DIR, fname)).duration))
            tracks = load_tracks()
            tracks.insert(0, {
                "id": tid,
                "title": f"{title} 🏆",
                "style": style,
                "lyrics": lyrics,
                "filename": fname,
                "url": f"/output/{fname}",
                "format": "WAV",
                "duration": duration,
                "created_at": time.strftime("%H:%M"),
                "liked": False,
                "cover": random.choice([
                    "linear-gradient(135deg, #f59e0b, #ef4444)",
                    "linear-gradient(135deg, #8b5cf6, #ec4899)",
                    "linear-gradient(135deg, #10b981, #f97316)",
                ]),
                "semantic_tokens": "",
                "abc": abc_score,
                "key": minus_key["name"] if minus_key else "",
                "seed": seed if seed > 0 else "",
                "qc": qc,
                "chunks": chunk_files,
            })
            save_tracks(tracks)
            print(f"[Super] done: {len(chunks)} chunks generated, qc={qc}")
    except Exception as e:
        traceback.print_exc()
        print(f"[Super] {e}")
        if local_id in ACTIVE_JOBS:
            ACTIVE_JOBS[local_id]["stage"] = f"Ошибка: {e}"
            ACTIVE_JOBS[local_id]["failed_at"] = time.time()
            await asyncio.sleep(10)
    finally:
        _dump_job_log(job, local_id)
        if _CURRENT_JOB and _CURRENT_JOB[-1] == local_id:
            _CURRENT_JOB.pop()
        ACTIVE_JOBS.pop(local_id, None)

async def _run_repaint_job(local_id, track_id, chunk_no, seed):
    job = ACTIVE_JOBS[local_id] = {"id": local_id, "yue_id": "", "title": f"Repaint {chunk_no}", "style": "", "started": time.time()}
    _CURRENT_JOB.append(local_id)
    try:
        tracks = load_tracks()
        t = next((x for x in tracks if x.get("id") == track_id), None)
        if not t:
            raise RuntimeError("track not found")
        q = next((x for x in (t.get("qc") or []) if x.get("chunk") == chunk_no), None)
        if not q:
            raise RuntimeError("chunk not found in track qc")
        abc = t.get("abc") or ""
        n_chunks = len([c for c in (t.get("chunks") or []) if c.get("chunk")])
        job["style"] = t.get("style", "")
        async with aiohttp.ClientSession() as session:
            ACTIVE_JOBS[local_id]["stage"] = f"Кусок {chunk_no}/{n_chunks}: вокал (repaint)"
            if abc and q.get("w_dur"):
                frag = _abc_slice(abc, float(q.get("w_off") or 0.0), float(q["w_dur"]))
                if not frag:
                    raise RuntimeError("пустой фрагмент партитуры")
                vp = {"style": t.get("style", ""), "lyrics": q.get("lyr") or f"[{q.get('tag', '')}]", "abc": frag, "cot": "full", "duration": float(q.get("dur") or (float(q["w_dur"]) + 2.5)), "steps": 48, "lm_batch_size": 1, "synth_batch_size": 1, "output_format": "wav32"}
            else:
                lyr = q.get("lyr") or f"[{q.get('tag', '')}]\n[Fade Out]\n[End]"
                vp = {"style": t.get("style", ""), "lyrics": lyr, "cot": "full", "duration": float(q.get("dur") or 30.0), "steps": 48, "lm_batch_size": 1, "synth_batch_size": 1, "output_format": "wav32"}
            if seed and seed > 0:
                vp["seed"] = seed
                vp["lm_seed"] = seed
            voc = await _yue_synth(session, vp)
            ACTIVE_JOBS[local_id]["stage"] = f"Кусок {chunk_no}/{n_chunks}: склейка (repaint)"
            data, sr = sf.read(io.BytesIO(voc), always_2d=True)
            if _chunk_is_dead(data, sr):
                ACTIVE_JOBS[local_id]["stage"] = f"Кусок {chunk_no}/{n_chunks}: брак, перегенерация"
                voc = await _yue_synth(session, vp)
                data, sr = sf.read(io.BytesIO(voc), always_2d=True)
            data = trim_parasitic_tail(data, sr)
            bpm = _parse_bpm(t.get("style", ""), abc)
            sr_ref = None
            new_chunk = None
            buffers = list()
            ordered = sorted((c for c in (t.get("chunks") or []) if c.get("chunk")), key=lambda c: c["chunk"])
            for c in ordered:
                cpath = os.path.join(OUTPUT_DIR, os.path.basename(c["url"]))
                d, s = sf.read(cpath, always_2d=True)
                if sr_ref is None:
                    sr_ref = s
                if s != sr_ref:
                    d, s = _fit_sample_rate(d, s, sr_ref)
                if c["chunk"] == chunk_no:
                    nd = data
                    if nd.shape[1] != d.shape[1]:
                        nd = nd.mean(axis=1, keepdims=True) if nd.shape[1] > 1 else np.repeat(nd, d.shape[1], axis=1)
                    nd, _ = _fit_sample_rate(nd, sr, sr_ref)
                    new_chunk = nd.astype(np.float32)
                    buffers.append(new_chunk)
                else:
                    buffers.append(d.astype(np.float32))
            if not buffers or new_chunk is None:
                raise RuntimeError("нет кусков для склейки")
            glued = await asyncio.to_thread(glue_chunks, buffers, sr_ref, 0.4, bpm)
            glued = await asyncio.to_thread(_trim_silence_gaps, glued, sr_ref, bpm=bpm)
            glued = await asyncio.to_thread(_trim_loop_tail, glued, sr_ref)
            glued = await asyncio.to_thread(_final_fade, glued, sr_ref)
            glued = await asyncio.to_thread(lambda g: soft_limit(de_ess(g, sr_ref)), glued)
            buf = io.BytesIO()
            sf.write(buf, glued, sr_ref, format="WAV", subtype="FLOAT")
            tid = uuid.uuid4().hex[:10]
            fname = f"{tid}.wav"
            with open(os.path.join(OUTPUT_DIR, fname), "wb") as f:
                f.write(buf.getvalue())
            cfname = f"{tid}-chunk{chunk_no}.wav"
            with open(os.path.join(OUTPUT_DIR, cfname), "wb") as f:
                sf.write(f, new_chunk, sr_ref, format="WAV", subtype="FLOAT")
            parent_chunk_url = next((c.get("url", "") for c in (t.get("chunks") or []) if c.get("chunk") == chunk_no), "")
            chunk_files = list()
            for c in (t.get("chunks") or []):
                if c.get("chunk") == chunk_no:
                    chunk_files.append({"tag": c.get("tag", ""), "url": f"/output/{cfname}", "chunk": chunk_no})
                else:
                    chunk_files.append(dict(c))
            qc_new = [dict(x) for x in (t.get("qc") or [])]
            for x in qc_new:
                if x.get("chunk") == chunk_no:
                    x["repainted"] = True
            duration = int(round(sf.info(os.path.join(OUTPUT_DIR, fname)).duration))
            tracks.insert(0, {
                "id": tid,
                "title": f"{t.get('title', '')} (repaint {chunk_no})",
                "style": t.get("style", ""),
                "lyrics": t.get("lyrics", ""),
                "filename": fname,
                "url": f"/output/{fname}",
                "format": "WAV",
                "duration": duration,
                "created_at": time.strftime("%H:%M"),
                "liked": False,
                "cover": t.get("cover") or random.choice([
                    "linear-gradient(135deg, #f59e0b, #ef4444)",
                    "linear-gradient(135deg, #8b5cf6, #ec4899)",
                    "linear-gradient(135deg, #10b981, #f97316)",
                ]),
                "semantic_tokens": t.get("semantic_tokens", ""),
                "abc": t.get("abc", ""),
                "key": t.get("key", ""),
                "seed": seed if seed and seed > 0 else t.get("seed", ""),
                "qc": qc_new,
                "chunks": chunk_files,
                "origin": {
                    "parent": track_id,
                    "chunk": chunk_no,
                    "url": f"/output/{cfname}",
                    "parent_chunk_url": parent_chunk_url,
                    "accepted": False,
                    "rejected": False,
                    "at": time.strftime("%H:%M"),
                },
            })
            save_tracks(tracks)
            print(f"[Repaint] done: chunk {chunk_no} of {track_id} -> {tid}")
    except Exception as e:
        traceback.print_exc()
        print(f"[Repaint] {e}")
        if local_id in ACTIVE_JOBS:
            ACTIVE_JOBS[local_id]["stage"] = f"Ошибка: {e}"
            ACTIVE_JOBS[local_id]["failed_at"] = time.time()
            await asyncio.sleep(10)
    finally:
        _dump_job_log(job, local_id)
        if _CURRENT_JOB and _CURRENT_JOB[-1] == local_id:
            _CURRENT_JOB.pop()
        ACTIVE_JOBS.pop(local_id, None)

async def _run_job(local_id, title, payload):
    job = ACTIVE_JOBS[local_id] = {"id": local_id, "yue_id": "", "title": title, "style": payload.get("style", ""), "started": time.time()}
    _CURRENT_JOB.append(local_id)
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(f"{YUE_BASE}/synth", json=payload) as resp:
                if resp.status != 200:
                    ACTIVE_JOBS.pop(local_id, None)
                    return
                res = await resp.json()
                yue_id = res["id"]
                ACTIVE_JOBS[local_id]["yue_id"] = yue_id
            dl = _poll_deadline()
            while True:
                _poll_check(dl, "engine job")
                await asyncio.sleep(0.5)
                if local_id not in ACTIVE_JOBS:
                    return
                async with session.get(f"{YUE_BASE}/job?id={yue_id}") as st_resp:
                    st = await st_resp.json()
                    if st.get("status") == "done":
                        break
                    if st.get("status") in ("failed", "cancelled"):
                        ACTIVE_JOBS.pop(local_id, None)
                        return
            async with session.get(f"{YUE_BASE}/job?id={yue_id}&result=1") as res_resp:
                raw_bytes = await res_resp.read()
                ctype = res_resp.headers.get("Content-Type", "")

        items = parse_multipart(raw_bytes, ctype)
        items = [i for i in items if i["ext"] == "wav"] or items[:1]
        tracks = load_tracks()
        grads = [
            "linear-gradient(135deg, #f97316, #db2777)",
            "linear-gradient(135deg, #8b5cf6, #06b6d4)",
            "linear-gradient(135deg, #10b981, #3b82f6)",
            "linear-gradient(135deg, #ec4899, #8b5cf6)",
        ]
        bpm = _parse_bpm(payload.get("style", ""), payload.get("abc", ""))
        for idx, item in enumerate(items):
            tid = uuid.uuid4().hex[:10]
            ext = item["ext"]
            fname = f"{tid}.{ext}"
            clean_audio, clean_ext = postprocess_audio(item["audio"], ext, bpm)
            fname = f"{tid}.{clean_ext}"
            ext = clean_ext
            fpath = os.path.join(OUTPUT_DIR, fname)
            with open(fpath, "wb") as f:
                f.write(clean_audio)
            try:
                duration = int(round(sf.info(fpath).duration))
            except Exception:
                duration = int(payload.get("duration", 270))
            nkey = None
            try:
                nkey = await asyncio.to_thread(_keydetect.detect_key_file, fpath)
            except Exception:
                nkey = None
            meta = item["meta"]
            ver = f" (v{idx + 1})" if len(items) > 1 else ""
            tracks.insert(0, {
                "id": tid,
                "title": f"{title}{ver}",
                "style": payload.get("style", ""),
                "lyrics": payload.get("lyrics", ""),
                "filename": fname,
                "url": f"/output/{fname}",
                "format": ext.upper(),
                "duration": duration,
                "created_at": time.strftime("%H:%M"),
                "liked": False,
                "cover": random.choice(grads),
                "semantic_tokens": meta.get("semantic_tokens", ""),
                "abc": meta.get("abc", ""),
                "key": nkey["name"] if nkey else "",
                "seed": payload.get("seed", ""),
            })
        save_tracks(tracks)
    except Exception as e:
        traceback.print_exc()
        print(f"[Error] {e}")
    finally:
        _dump_job_log(job, local_id)
        if _CURRENT_JOB and _CURRENT_JOB[-1] == local_id:
            _CURRENT_JOB.pop()
        ACTIVE_JOBS.pop(local_id, None)

@app.post("/api/generate")
async def generate_song(request: Request):
    body = await request.json()

    def _num(v, lo, hi, dflt):
        try:
            return max(lo, min(hi, float(v)))
        except Exception:
            return float(dflt)

    title = ((body.get("title") or "").strip() or "Без названия")[:200]
    style = _expand_style((body.get("style") or "").strip())[:2000]
    lyrics = ((body.get("lyrics") or "").strip())[:20000]
    abc_in = ((body.get("abc") or "").strip())[:40000]
    if body.get("instrumental"):
        lyrics = "[Instrumental]"
    elif not lyrics:
        lyrics = "[Verse]\nНочной город светит огнями\nКузька звучит между нами\n[Chorus]\nМы летим сквозь этот ритм\nВся планета с нами спит"

    if not body.get("instrumental"):
        if "[Fade Out]" not in lyrics and "[End]" not in lyrics:
            lyrics = lyrics + "\n[Fade Out]\n[End]"
    req_dur = _num(body.get("duration", 240), 10.0, 600.0, 240.0)
    if body.get("auto_duration", True) and not body.get("instrumental"):
        req_dur = section_duration("", lyrics, _plan_bpm(style), first=True,
                                   floor=60.0, cap=300.0, first_base=11.0, base=11.0)

    if body.get("super_mode"):
        local_id = uuid.uuid4().hex[:8]
        asyncio.create_task(_run_super_job(local_id, title, style, lyrics, body))
        return {"job_id": local_id}

    payload = {
        "style": style,
        "lyrics": lyrics,
        "cot": "full",
        "duration": req_dur,
        "steps": int(_num(body.get("steps", 48), 8, 128, 48)),
        "lm_batch_size": int(_num(body.get("batch_size", 1), 1, 2, 1)),
        "synth_batch_size": 1,
        "output_format": body.get("output_format", "wav32")
                          if body.get("output_format") in ("mp3", "wav16", "wav24", "wav32") else "wav32",
    }
    seed = int(_num(body.get("seed") or 0, 0, 2**31 - 1, 0))
    if seed > 0:
        payload["seed"] = seed
        payload["lm_seed"] = seed
    if abc_in:
        payload["abc"] = abc_in
    if body.get("semantic_tokens"):
        payload["semantic_tokens"] = str(body["semantic_tokens"])[:200000]
    if body.get("source_tokens"):
        payload["source_tokens"] = str(body["source_tokens"])[:200000]
        payload["source_start"] = _num(body.get("source_start", 0), 0.0, 600.0, 0.0)
        payload["source_end"] = _num(body.get("source_end", -1), -1.0, 600.0, -1.0)

    local_id = uuid.uuid4().hex[:8]
    asyncio.create_task(_run_job(local_id, title, payload))
    return {"job_id": local_id}

@app.post("/api/repaint")
async def repaint_chunk(request: Request):
    body = await request.json()
    track_id = (body.get("track_id") or "").strip()
    try:
        chunk_no = int(body.get("chunk") or 0)
    except Exception:
        chunk_no = 0
    try:
        seed = int(body.get("seed") or 0)
    except Exception:
        seed = 0
    if not track_id or chunk_no <= 0:
        return {"error": "нужны track_id и номер куска"}
    tracks = load_tracks()
    t = next((x for x in tracks if x.get("id") == track_id), None)
    if not t or not any(c.get("chunk") == chunk_no for c in (t.get("chunks") or [])):
        return {"error": "кусок не найден (repaint доступен для супер-режима)"}
    local_id = uuid.uuid4().hex[:8]
    asyncio.create_task(_run_repaint_job(local_id, track_id, chunk_no, seed))
    return {"job_id": local_id}

@app.post("/api/ai_lyrics")
async def ai_lyrics(request: Request):
    body = await request.json()
    topic = (body.get("topic") or "").strip()
    style = (body.get("style") or "").strip()
    if not topic:
        return {"error": "опиши тему песни"}
    model = os.environ.get("OLLAMA_MODEL", "llama3.2")
    prompt = (f"Напиши текст песни на русском языке. Тема: {topic}. Стиль: {style or 'любой'}. "
              "Структура: [Verse], [Chorus], [Bridge], [Outro]; куплеты по 4 строки, припев цепкий и повторяемый. "
              "Без пояснений и вступлений — только текст песни с тегами секций в квадратных скобках.")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post("http://127.0.0.1:11434/api/generate", json={"model": model, "prompt": prompt, "stream": False}, timeout=aiohttp.ClientTimeout(total=180)) as resp:
                if resp.status != 200:
                    return {"error": f"Ollama вернула {resp.status} (модель {model})"}
                text = ((await resp.json()).get("response") or "").strip()
        if not text:
            return {"error": "Ollama вернула пустой текст"}
        return {"lyrics": text}
    except Exception:
        return {"error": f"Ollama не отвечает на localhost:11434. Установи ollama.com и сделай: ollama pull {model}"}

@app.post("/api/engine/restart")
async def api_engine_restart():
    if ACTIVE_JOBS:
        raise HTTPException(status_code=409, detail="generation in progress - cancel jobs first")
    ok = await engine_restart("manual (UI button)")
    return {"ok": bool(ok), "restarts_total": _ENGINE_RESTARTS["count"]}

@app.post("/api/cancel/{local_id}")
async def cancel_job(local_id: str):
    job = ACTIVE_JOBS.pop(local_id, None)
    if job and job.get("yue_id"):
        try:
            async with aiohttp.ClientSession() as session:
                await session.post(f"{YUE_BASE}/job?id={job['yue_id']}&cancel=1")
        except Exception:
            pass
    return {"ok": True}

_CPU_TIMES = {"t": 0.0, "idle": 0, "total": 0}
_NV_CACHE = {"t": 0.0, "gpu": None, "vram": None}

def _cpu_percent():
    try:
        import psutil
        return float(psutil.cpu_percent())
    except Exception:
        pass
    if os.name != "nt":
        return None
    try:
        idle = ctypes.c_ulonglong()
        kernel = ctypes.c_ulonglong()
        user = ctypes.c_ulonglong()
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        idle_v, total_v = idle.value, kernel.value + user.value
        now = time.time()
        prev = _CPU_TIMES
        if prev["total"] and now > prev["t"]:
            d_total, d_idle = total_v - prev["total"], idle_v - prev["idle"]
            if d_total > 0:
                prev.update(t=now, idle=idle_v, total=total_v)
                return max(0.0, min(100.0, (d_total - d_idle) * 100.0 / d_total))
        prev.update(t=now, idle=idle_v, total=total_v)
    except Exception:
        pass
    return None

def _ram_info():
    try:
        import psutil
        vm = psutil.virtual_memory()
        return vm.used, vm.total, vm.percent
    except Exception:
        pass
    if os.name != "nt":
        return None
    try:
        class _MemStat(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = _MemStat()
        st.dwLength = ctypes.sizeof(_MemStat)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            used = st.ullTotalPhys - st.ullAvailPhys
            return used, st.ullTotalPhys, used * 100.0 / st.ullTotalPhys
    except Exception:
        pass
    return None

def _nvidia_info():
    now = time.time()
    if _NV_CACHE["t"] and now - _NV_CACHE["t"] < 1.0:
        return _NV_CACHE["gpu"], _NV_CACHE["vram"]
    gpu = vram = None
    exe = shutil.which("nvidia-smi") or (r"C:\\Windows\\System32\\nvidia-smi.exe" if os.name == "nt" else None)
    if exe and os.path.exists(exe):
        try:
            out = subprocess.run([exe, "--query-gpu=utilization.gpu,memory.used,memory.total", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=2).stdout
            parts = out.strip().splitlines()[0].split(",")
            gpu = float(parts[0])
            vram = (float(parts[1]), float(parts[2]))
            _VRAM_PEAK.update(vram[0], time.strftime("%H:%M"))
        except Exception:
            pass
    _NV_CACHE.update(t=now, gpu=gpu, vram=vram)
    return gpu, vram

def _pid_alive(pid):
    if pid <= 0:
        return False
    lm = _launcher_mod()
    if lm is not None:
        try:
            return bool(lm._alive(int(pid)))
        except Exception:
            pass
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x00100000, False, int(pid))
            if not h:
                return False
            k.CloseHandle(h)
            return True
        except Exception:
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False

def _pidfile_pid(name):
    """Engine pid from launcher's pid file (logs/<name_with_underscores>.pid)."""
    pf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs",
                      name.lower().replace(" ", "_") + ".pid")
    try:
        with open(pf) as f:
            return int(f.read().strip())
    except Exception:
        return 0

def _gpu_stats():
    """(gpu_dict | None, compute processes[]) - graceful without nvidia-smi."""
    exe = shutil.which("nvidia-smi") or (r"C:\Windows\System32\nvidia-smi.exe" if os.name == "nt" else None)
    gpu, procs = None, list()
    if not exe:
        return None, procs
    try:
        out = subprocess.run([exe, "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,power.limit",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=4).stdout
        p = [x.strip() for x in out.strip().splitlines()[0].split(",")]
        def f(v):
            try:
                return float(v)
            except Exception:
                return -1.0
        gpu = {"util": f(p[0]), "used_mi": f(p[1]), "total_mi": f(p[2]),
               "temp_c": f(p[3]), "power_w": f(p[4]), "power_limit_w": f(p[5])}
    except Exception:
        gpu = None
    try:
        out = subprocess.run([exe, "--query-compute-apps=pid,process_name,used_memory",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=4).stdout
        for line in out.strip().splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 3 and parts[0].isdigit():
                procs.append({"pid": int(parts[0]), "name": os.path.basename(parts[1]),
                              "mem_mi": float(parts[2])})
    except Exception:
        pass
    return gpu, procs

@app.get("/api/engines")
async def api_engines():
    specs = (("YuE2 CUDA Engine", 8087, "/health"),
             ("ACE-Step Engine", 8089, "/health"),
             ("Studio", 8088, "/api/health"))
    engines = list()
    for name, port, path in specs:
        healthy = False
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(f"http://127.0.0.1:{port}{path}",
                                       timeout=aiohttp.ClientTimeout(total=2)) as resp:
                    healthy = resp.status == 200
        except Exception:
            pass
        pid = _pidfile_pid(name)
        engines.append({"name": name, "port": port, "healthy": healthy,
                        "pid": pid, "alive": _pid_alive(pid)})
    gpu, procs = await asyncio.to_thread(_gpu_stats)
    return {"engines": engines, "gpu": gpu, "gpu_procs": procs}

@app.post("/api/engine/terminate")
async def api_engine_terminate(body: dict):
    """Kill a known engine process only (pid files + GPU compute apps)."""
    try:
        pid = int(body.get("pid") or 0)
    except Exception:
        pid = 0
    if pid <= 0:
        raise HTTPException(status_code=400, detail="pid required")
    if pid == os.getpid():
        raise HTTPException(status_code=400, detail="refusing to kill the studio itself")
    known = set()
    for name in ("YuE2 CUDA Engine", "ACE-Step Engine", "Studio"):
        p = _pidfile_pid(name)
        if p:
            known.add(p)
    try:
        _gpu, procs = await asyncio.to_thread(_gpu_stats)
        known.update(p["pid"] for p in procs)
    except Exception:
        pass
    if pid not in known:
        raise HTTPException(status_code=403, detail="pid is not a known engine process")
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True, timeout=10)
        else:
            os.kill(pid, signal.SIGKILL)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"kill failed: {e}")
    return {"ok": True, "pid": pid}

@app.get("/api/profiles")
async def api_profiles_get():
    return {
        "current": _PROFILE["name"],
        "profiles": [dict(name=k, **v) for k, v in _profiles.PROFILES.items()],
    }

@app.post("/api/profiles")
async def api_profiles_set(body: dict):
    name = _profiles.normalize(str(body.get("name", "")))
    if str(body.get("name", "")).strip().lower() not in _profiles.PROFILES:
        return {"ok": False, "error": "unknown profile", "current": _PROFILE["name"]}
    changed = name != _PROFILE["name"]
    _PROFILE["name"] = name
    if changed:
        print(f"[Profile] active: {name} (cap {_profile()['chunk_cap']:.0f}s, breather {_profile()['breather_every']}, reserve {_profile()['min_free_mi']:.0f} MiB)")
    return {"ok": True, "current": name}

@app.get("/api/vram")
async def api_vram():
    gpu, vram = _nvidia_info()
    return {
        "used_mi": vram[0] if vram else None,
        "total_mi": vram[1] if vram else None,
        "peak": _VRAM_PEAK.as_dict(),
        "reserve_mi": _profile()["min_free_mi"],
        "profile": _PROFILE["name"],
        "oom_yue": _engine_log_oom("yue")[-3:],
    }

@app.post("/api/tracks/{track_id}/project")
async def api_project_build(track_id: str):
    """Song Project: (re)build output/projects/<id>/ with score, lyrics, chunks, versions, reports."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="track not found")
    pdir = await asyncio.to_thread(_songproj.build, t, OUTPUT_DIR, _chunk_cap())
    files = await asyncio.to_thread(_songproj.list_files, pdir)
    print(f"[Project] built {track_id}: {len(files)} files in output/projects/{track_id}/")
    return {"ok": True, "id": track_id, "path": pdir, "files": files}

@app.get("/api/tracks/{track_id}/project")
async def api_project_get(track_id: str):
    pdir = _songproj.project_dir(track_id, OUTPUT_DIR)
    if not os.path.isdir(pdir):
        raise HTTPException(status_code=404, detail="project not built yet - use POST first")
    files = await asyncio.to_thread(_songproj.list_files, pdir)
    meta = {}
    try:
        with open(os.path.join(pdir, "project.json"), encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        pass
    return {"ok": True, "id": track_id, "path": pdir, "files": files, "meta": meta}

@app.get("/api/tracks/{track_id}/project/download")
async def api_project_download(track_id: str):
    pdir = _songproj.project_dir(track_id, OUTPUT_DIR)
    if not os.path.isdir(pdir):
        raise HTTPException(status_code=404, detail="project not built yet - use POST first")
    data = await asyncio.to_thread(_songproj.zip_bytes, pdir)
    from fastapi.responses import Response
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f"attachment; filename={track_id}-project.zip"})

@app.get("/api/tracks/{track_id}/keycheck")
async def api_keycheck(track_id: str):
    """Key detection per chunk + neighbour compatibility (roadmap #5)."""
    tracks = load_tracks()
    t = next((x for x in tracks if x["id"] == track_id), None)
    if not t:
        raise HTTPException(status_code=404, detail="unknown track")

    def _work():
        rows = list()
        for c in t.get("chunks") or []:
            cfname = os.path.basename(str(c.get("url", "")))
            if not cfname.endswith(".wav"):
                continue
            pth = os.path.join(OUTPUT_DIR, cfname)
            if not os.path.exists(pth):
                continue
            k = _keydetect.detect_key_file(pth)
            rows.append({"chunk": c.get("chunk"), "key": (k or {}).get("name", "")})
        for a, b in zip(rows, rows[1:]):
            ka = _keydetect.parse_key(a["key"])
            kb = _keydetect.parse_key(b["key"])
            a["next_ok"] = _keydetect.compatible(ka, kb)
        return rows

    rows = await asyncio.to_thread(_work)
    return {"id": track_id, "key": t.get("key", ""), "chunks": rows,
            "all_ok": all(r.get("next_ok", True) for r in rows)}

@app.get("/api/benchmark")
async def api_benchmark():
    """Benchmark report: engine op timings + QC stats -> JSON + logs/benchmark_<ts>.json."""
    tracks = await asyncio.to_thread(load_tracks)
    events = await asyncio.to_thread(_benchmark.load_events, _logs_dir())
    rep = _benchmark.summarize(events, tracks, _VRAM_PEAK.as_dict(), _PROFILE["name"])
    path = await asyncio.to_thread(_benchmark.save_report, _logs_dir(), rep)
    rep["saved"] = path
    print(f"[Benchmark] report: {len(events)} events, saved {path or '(failed)'}")
    return rep

@app.get("/api/envcheck")
async def api_envcheck(hash: int = 0):
    """Diagnostics before/at studio start (roadmap #9).

    hash=1 also verifies model sha256 against models_manifest.json (slow on GGUF).
    """
    base = os.path.dirname(os.path.abspath(__file__))
    res = await asyncio.to_thread(
        _envcheck.run_checks, base_dir=base, verify_hash=bool(hash), own_ports=(8088,))
    if not res.get("ok"):
        print("[EnvCheck] problems found:")
        for c in res["checks"]:
            if c["status"] == "fail":
                print(f"  [XX] {c['name']}: {c['detail']} | fix: {c.get('fix', '')}")
    return res


@app.get("/api/sysload")
async def api_sysload():
    cpu = _cpu_percent()
    ram = _ram_info()
    gpu, vram = _nvidia_info()
    return {
        "cpu": round(cpu) if cpu is not None else None,
        "ram": {"used_gb": round(ram[0] / 2**30, 1), "total_gb": round(ram[1] / 2**30, 1), "pct": round(ram[2])} if ram else None,
        "gpu": int(gpu) if gpu is not None else None,
        "vram": {"used_gb": round(vram[0] / 1024, 1), "total_gb": round(vram[1] / 1024, 1), "pct": round(vram[0] * 100.0 / vram[1])} if vram else None,
        "vram_peak": _VRAM_PEAK.as_dict(),
        "profile": _PROFILE["name"],
    }

@app.on_event("startup")
async def _startup_jobs():
    await asyncio.to_thread(_jobs_restore)
    asyncio.create_task(_jobs_persist_loop())

def open_browser():
    if os.environ.get("STUDIO_NO_BROWSER"):
        return
    time.sleep(1.5)
    webbrowser.open("http://127.0.0.1:8088")

if __name__ == "__main__":
    threading.Thread(target=open_browser, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=8088, log_level="warning")
