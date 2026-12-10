"""Audio Repair Engine (roadmap #1): detect defects first, fix only by button.

Pure numpy. Detectors return a list of issues:
  {"type": "click"|"clip"|"dropout", "t": seconds, "dur": seconds, "conf": 0..1}
The only automatic-safe repair is `declick` — a median-filter patch around an
impulse, crossfaded into the surrounding audio (never touches music elsewhere).
"""

import os
import re

import numpy as np

CLICK_MIN = 0.18
CLICK_RATIO = 8.0
CLIP_LEVEL = 0.995
CLIP_MIN_RUN = 3
DROP_WIN_S = 0.05
DROP_MIN_S = 0.25
DROP_DEPTH = 0.02


def _rms_win(x, win):
    n = len(x)
    if n <= win:
        return np.array([np.sqrt(np.mean(x ** 2))]) if n else np.zeros(1)
    m = n // win
    return np.sqrt(np.mean(x[:m * win].reshape(m, win) ** 2, axis=1))


def detect_clicks(data, sr):
    """Impulsive jumps: |diff| far above the local RMS level."""
    x = np.asarray(data, dtype=np.float32)
    if x.ndim > 1:
        x = x[:, 0]
    if len(x) < 64:
        return []
    win = max(64, sr // 20)
    d = np.abs(np.diff(x))
    loc = _rms_win(d, win)
    if float(loc.max()) <= 0:
        return []
    thr = np.maximum(CLICK_MIN, CLICK_RATIO * loc[np.minimum(np.arange(len(d)) // win, len(loc) - 1)])
    cand = np.where(d > thr)[0]
    merged = []
    for i in cand:
        if merged and i - merged[-1][0] < win // 8:
            if d[i] > merged[-1][1]:
                merged[-1] = (int(i), float(d[i]))
            continue
        merged.append((int(i), float(d[i])))
    issues = []
    for i, mag in merged:
        conf = min(1.0, mag / (CLICK_MIN * 4.0))
        if conf < 0.5:
            continue
        issues.append({"type": "click", "t": round(i / sr, 3), "dur": 0.01,
                       "conf": round(conf, 2)})
    return issues


def detect_clipping(data, sr):
    x = np.asarray(data, dtype=np.float32)
    if x.ndim > 1:
        x = x[:, 0]
    if len(x) < 16:
        return []
    flat = np.abs(x) >= CLIP_LEVEL
    issues = []
    start = None
    for i, v in enumerate(flat):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if i - start >= CLIP_MIN_RUN:
                issues.append({"type": "clip", "t": round(start / sr, 3),
                               "dur": round((i - start) / sr, 3), "conf": 1.0})
            start = None
    if start is not None and len(x) - start >= CLIP_MIN_RUN:
        issues.append({"type": "clip", "t": round(start / sr, 3),
                       "dur": round((len(x) - start) / sr, 3), "conf": 1.0})
    return issues


def detect_dropouts(data, sr):
    """Windows of near-silence that are much quieter than the surrounding music."""
    x = np.asarray(data, dtype=np.float32)
    if x.ndim > 1:
        x = x[:, 0]
    win = max(16, int(DROP_WIN_S * sr))
    if len(x) < win * 3:
        return []
    env = _rms_win(x, win)
    ref = float(np.percentile(env, 95))
    if ref <= 1e-6:
        return []
    quiet = env < ref * DROP_DEPTH
    issues = []
    run = None
    for i, q in enumerate(quiet):
        if q and run is None:
            run = i
        elif not q and run is not None:
            dur = (i - run) * win / sr
            if dur >= DROP_MIN_S and run > 0 and i < len(env) - 1:
                issues.append({"type": "dropout", "t": round(run * win / sr, 3),
                               "dur": round(dur, 3), "conf": 0.9})
            run = None
    if run is not None and run > 0 and (len(env) - run) * win / sr >= DROP_MIN_S:
        issues.append({"type": "dropout", "t": round(run * win / sr, 3),
                       "dur": round((len(env) - run) * win / sr, 3), "conf": 0.9})
    return issues


def scan(data, sr):
    """All defects, sorted by time. Plain-ratio and robust-MAD click detectors
    are merged (duplicates within 10 ms collapse into one)."""
    issues = (detect_clipping(data, sr) + detect_clicks(data, sr)
              + detect_clicks_robust(data, sr) + detect_dropouts(data, sr))
    issues.sort(key=lambda d: d["t"])
    dedup = []
    for d in issues:
        if dedup and d["type"] == "click" and dedup[-1]["type"] == "click" \
                and abs(d["t"] - dedup[-1]["t"]) < 0.01:
            continue
        dedup.append(d)
    return dedup


def detect_clicks_robust(data, sr, z=6.0, floor=0.18):
    """T10: robust click detector — second difference + MAD (median absolute
    deviation) threshold. Immune to loudness swings that fool the plain
    |diff|/RMS ratio; catches micro-spikes the ratio detector misses."""
    x = np.asarray(data, dtype=np.float32)
    if x.ndim > 1:
        x = x[:, 0]
    if len(x) < 64:
        return []
    d2 = np.abs(np.diff(x, n=2)).astype(np.float64)
    med = float(np.median(d2))
    mad = float(np.median(np.abs(d2 - med))) * 1.4826 + 1e-9
    thr = max(floor, z * mad)
    cand = np.where(d2 > thr)[0]
    if not len(cand):
        return []
    merged = []
    for i in cand:
        i = int(i) + 1
        if merged and i - merged[-1][0] < sr // 160:
            if d2[i - 1] > merged[-1][1]:
                merged[-1] = (int(i), float(d2[i - 1]))
            continue
        merged.append((int(i), float(d2[i - 1])))
    issues = []
    for i, mag in merged:
        conf = min(1.0, mag / (thr * 3.0))
        if conf < 0.5:
            continue
        issues.append({"type": "click", "t": round(i / sr, 3), "dur": 0.01,
                       "conf": round(conf, 2), "det": "mad"})
    return issues


def _hermite_patch(seg):
    """Cubic Hermite (Catmull-Rom style) interpolation across the span."""
    n = len(seg)
    if n < 5:
        return np.linspace(seg[0], seg[-1], n)
    p0, p1 = float(seg[0]), float(seg[-1])
    m0 = float(seg[1] - seg[0])
    m1 = float(seg[-1] - seg[-2])
    u = np.linspace(0.0, 1.0, n)
    h00 = 2 * u ** 3 - 3 * u ** 2 + 1
    h10 = u ** 3 - 2 * u ** 2 + u
    h01 = -2 * u ** 3 + 3 * u ** 2
    h11 = u ** 3 - u ** 2
    return h00 * p0 + h10 * (n - 1) * m0 + h01 * p1 + h11 * (n - 1) * m1


def declick(data, sr, t, span_s=0.012):
    """Median-filter patch around time t, crossfaded into the signal."""
    x = np.asarray(data, dtype=np.float32).copy()
    c = int(t * sr)
    half = max(2, int(span_s * sr / 2))
    lo = max(0, c - half)
    hi = min(len(x), c + half)
    if hi - lo < 5:
        return x
    if x.ndim == 1:
        seg = x[lo:hi]
        k = 9 if hi - lo >= 9 else (hi - lo) | 1
        med = _median1d(seg, k)
        herm = _hermite_patch(seg.astype(np.float64))
        patch = (0.5 * med + 0.5 * herm).astype(np.float32)
        n = len(seg)
        edge = min(n // 2, max(1, int(0.002 * sr)))
        w = np.ones(n, dtype=np.float32)
        ramp = np.linspace(0.0, 1.0, edge, dtype=np.float32)
        w[:edge] = ramp
        w[-edge:] = ramp[::-1]
        x[lo:hi] = patch * w + seg * (1.0 - w)
    else:
        for ch in range(x.shape[1]):
            x[:, ch] = declick(x[:, ch], sr, t, span_s)
    return x


# ---------------------------------------------------------------------------
# Stage 29: GSPO-Critic (Qwen-Music arXiv:2607.11699, group sequence policy
# optimisation reward re-used as an offline critic). One scalar reward per
# generated chunk, so the studio can auto-repaint weak chunks with a fresh
# seed instead of waiting for the user to hear them.
#   continuity - no stutter loops / dropouts / clicks
#   pitch      - vocal f0 sits on the target ABC scale / notes
#   rms        - loudness envelope is stable (no pumping, no collapse)
# ---------------------------------------------------------------------------

GSPO_W_CONT, GSPO_W_PITCH, GSPO_W_RMS = 0.45, 0.35, 0.20
_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
_MAJ = (0, 2, 4, 5, 7, 9, 11)
_MIN = (0, 2, 3, 5, 7, 8, 10)
_ABC_NOTE_RE = re.compile(r"([\^_=]*)([A-Ga-g])")


def gspo_threshold():
    try:
        return float(os.environ.get("GSPO_THRESHOLD", "0.55"))
    except ValueError:
        return 0.55


def abc_target_pcs(abc):
    """Pitch classes the vocal should sit on: key scale from K: plus every note
    (with ^/_ accidentals) written in the ABC body. Empty set = no target."""
    pcs = set()
    if not abc:
        return pcs
    body = []
    for line in str(abc).splitlines():
        s = line.strip()
        m = re.match(r"^K:\s*([A-G])([#b]?)\s*(m(?!aj)|min|minor)?", s, re.I)
        if m:
            tonic = (_PC[m.group(1).upper()] + (1 if m.group(2) == "#" else -1 if m.group(2) == "b" else 0)) % 12
            steps = _MIN if m.group(3) else _MAJ
            pcs.update((tonic + st) % 12 for st in steps)
            continue
        if re.match(r"^[A-Za-z]:", s) or s.startswith("%"):
            continue
        body.append(re.sub(r'"[^"]*"', " ", s))
    for acc, note in _ABC_NOTE_RE.findall(" ".join(body)):
        pc = _PC[note.upper()]
        pc += acc.count("^") - acc.count("_")
        pcs.add(pc % 12)
    return pcs


def estimate_f0(data, sr, fmin=80.0, fmax=700.0, frame=2048, max_frames=600,
                voicing=0.55):
    """Frame-wise f0 via normalised FFT autocorrelation. Returns an array of
    f0 (Hz) for voiced frames only."""
    x = np.asarray(data, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if len(x) < frame * 2 or sr <= 0:
        return np.zeros(0)
    hop = max(frame // 2, (len(x) - frame) // max_frames)
    starts = np.arange(0, len(x) - frame, hop)
    if not len(starts):
        return np.zeros(0)
    frames = np.stack([x[s:s + frame] for s in starts])
    frames = frames - frames.mean(axis=1, keepdims=True)
    energy = np.sqrt(np.mean(frames ** 2, axis=1))
    loud = energy > max(1e-4, 0.1 * float(np.percentile(energy, 90)))
    frames = frames[loud] * np.hanning(frame)[None, :]
    if not len(frames):
        return np.zeros(0)
    F = np.fft.rfft(frames, 2 * frame, axis=1)
    ac = np.fft.irfft(np.abs(F) ** 2, axis=1)[:, :frame]
    ac /= np.maximum(ac[:, :1], 1e-12)
    lo = max(2, int(sr / fmax))
    hi = min(frame - 2, int(sr / fmin))
    if hi <= lo:
        return np.zeros(0)
    seg = ac[:, lo:hi]
    k = np.argmax(seg, axis=1)
    peak = seg[np.arange(len(seg)), k]
    lag = (k + lo).astype(np.float64)
    ok = peak >= voicing
    return sr / lag[ok]


def _pitch_alignment(data, sr, pcs, tol_cents=50.0):
    if not pcs:
        return None, 0
    f0 = estimate_f0(data, sr)
    if len(f0) < 5:
        return None, int(len(f0))
    midi = 69.0 + 12.0 * np.log2(f0 / 440.0)
    pc = np.mod(midi, 12.0)
    targets = np.array(sorted(pcs), dtype=np.float64)
    d = np.abs(pc[:, None] - targets[None, :])
    d = np.minimum(d, 12.0 - d).min(axis=1)
    return float(np.mean(d * 100.0 <= tol_cents)), int(len(f0))


def _rms_stability(data, sr, win_s=0.2):
    x = np.asarray(data, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    win = max(16, int(win_s * sr))
    env = _rms_win(x, win)
    ref = float(np.percentile(env, 95)) if len(env) else 0.0
    if ref <= 1e-5:
        return 0.0
    active = env[env > ref * 0.05]
    if len(active) < 3:
        return 0.5
    db = 20.0 * np.log10(np.maximum(active, 1e-9))
    spread = float(np.std(db))
    jumps = float(np.mean(np.abs(np.diff(db)) > 12.0))
    return float(np.clip(1.0 - max(0.0, spread - 6.0) / 12.0 - jumps * 2.0, 0.0, 1.0))


def gspo_chunk_score(audio, sr, abc_score="", stutter=None):
    """Weighted quality reward for one generated chunk (0..1, higher = better).

    `stutter` may be a precomputed list of stutter timestamps (audioops
    _detect_stutter); when None it is computed here. Missing ABC or an
    unvoiced chunk drops the pitch term and renormalises the weights, so an
    instrumental chunk is never punished for having no melody.
    """
    x = np.asarray(audio, dtype=np.float32)
    if x.size == 0 or sr <= 0:
        return {"score": 0.0, "continuity": 0.0, "pitch": None, "rms": 0.0,
                "voiced": 0, "stutter": [], "ok": False}
    if stutter is None:
        try:
            from audioops import _detect_stutter
            stutter = _detect_stutter(x if x.ndim > 1 else x[:, None], sr)
        except Exception:
            stutter = []
    stutter = list(stutter or [])
    drops = detect_dropouts(x, sr)
    clicks = detect_clicks_robust(x, sr)
    continuity = max(0.0, 1.0 - 0.25 * len(stutter) - 0.12 * len(drops)
                     - 0.02 * min(len(clicks), 10))
    pitch, voiced = _pitch_alignment(x, sr, abc_target_pcs(abc_score))
    rms = _rms_stability(x, sr)
    if pitch is None:
        tot = GSPO_W_CONT + GSPO_W_RMS
        score = (GSPO_W_CONT * continuity + GSPO_W_RMS * rms) / tot
    else:
        score = GSPO_W_CONT * continuity + GSPO_W_PITCH * pitch + GSPO_W_RMS * rms
    score = round(float(np.clip(score, 0.0, 1.0)), 3)
    return {"score": score, "continuity": round(continuity, 3),
            "pitch": None if pitch is None else round(pitch, 3),
            "rms": round(rms, 3), "voiced": voiced, "stutter": stutter,
            "ok": score >= gspo_threshold()}


def _median1d(a, k):
    """Sliding median via per-offset stacking (k is odd)."""
    if k % 2 == 0:
        k += 1
    pad = k // 2
    ap = np.pad(a, pad, mode="edge")
    stack = np.stack([ap[i:i + len(a)] for i in range(k)])
    return np.median(stack, axis=0).astype(np.float32)
