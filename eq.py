"""Three-band EQ (low shelf / mid peak / high shelf), pure numpy.

No scipy: filtering is done with an STFT overlap-add — a smooth gain curve is
applied to each frequency bin of Hann-windowed frames. Good enough for broad
musical shelving, memory-bounded (per-channel processing), no new deps.
"""

import numpy as np

LOW_HZ = 250.0
MID_HZ = 1000.0
HIGH_HZ = 4000.0
FRAME = 8192
HOP = FRAME // 2
EQ_MIN_DB = -12.0
EQ_MAX_DB = 12.0


def clamp_gains(low_db, mid_db, high_db):
    """Clamp slider dB values into the supported range, as floats."""
    def _one(v):
        try:
            return max(EQ_MIN_DB, min(EQ_MAX_DB, float(v)))
        except Exception:
            return 0.0
    return _one(low_db), _one(mid_db), _one(high_db)


def is_neutral(low_db, mid_db, high_db):
    return abs(low_db) < 1e-3 and abs(mid_db) < 1e-3 and abs(high_db) < 1e-3


def gain_curve(freqs, low_db, mid_db, high_db):
    """Smooth EQ response in dB for the given frequency array."""
    f = np.asarray(freqs, dtype=np.float64)
    f = np.maximum(f, 1e-3)
    low = low_db / (1.0 + (f / LOW_HZ) ** 2)
    mid = mid_db * np.exp(-((np.log2(f / MID_HZ)) ** 2) / (2.0 * 1.0))
    high = high_db / (1.0 + (HIGH_HZ / f) ** 2)
    return low + mid + high


def apply(data, sr, low_db, mid_db, high_db):
    """Apply the EQ to a float32 mono/stereo array; returns a new array."""
    low_db, mid_db, high_db = clamp_gains(low_db, mid_db, high_db)
    if is_neutral(low_db, mid_db, high_db):
        return data
    x = np.asarray(data, dtype=np.float32)
    mono = x.ndim == 1
    if mono:
        x = x[:, None]
    n = len(x)
    if n < HOP:
        return data
    freqs = np.fft.rfftfreq(FRAME, 1.0 / sr)
    scale = (10.0 ** (gain_curve(freqs, low_db, mid_db, high_db) / 20.0)).astype(np.float32)
    win = np.hanning(FRAME).astype(np.float32)
    pad = FRAME - HOP
    out = np.zeros_like(x)
    wsum = np.zeros((n, 1), dtype=np.float32)
    for ch in range(x.shape[1]):
        xp = np.concatenate([x[pad:0:-1, ch], x[:, ch], x[-1:-pad - 1:-1, ch]]).astype(np.float32)
        acc = np.zeros(n + 2 * pad, dtype=np.float32)
        wacc = np.zeros(n + 2 * pad, dtype=np.float32)
        for i in range(0, len(xp) - FRAME + 1, HOP):
            spec = np.fft.rfft(xp[i:i + FRAME] * win)
            spec = spec * scale
            seg = np.fft.irfft(spec, n=FRAME).astype(np.float32) * win
            acc[i:i + FRAME] += seg
            wacc[i:i + FRAME] += win * win
        res = acc[pad:pad + n] / np.maximum(wacc[pad:pad + n], 1e-6)
        out[:, ch] = res
    return out[:, 0] if mono else out
