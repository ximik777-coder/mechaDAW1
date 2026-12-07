"""Audio Repair Engine (roadmap #1): detect defects first, fix only by button.

Pure numpy. Detectors return a list of issues:
  {"type": "click"|"clip"|"dropout", "t": seconds, "dur": seconds, "conf": 0..1}
The only automatic-safe repair is `declick` — a median-filter patch around an
impulse, crossfaded into the surrounding audio (never touches music elsewhere).
"""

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


def _median1d(a, k):
    """Sliding median via per-offset stacking (k is odd)."""
    if k % 2 == 0:
        k += 1
    pad = k // 2
    ap = np.pad(a, pad, mode="edge")
    stack = np.stack([ap[i:i + len(a)] for i in range(k)])
    return np.median(stack, axis=0).astype(np.float32)
