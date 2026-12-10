"""Audio DSP pipeline: limiting, trimming, de-ess, seam smoothing, gluing, resampling.

Pure numpy/soundfile layer extracted from studio.py (Stage 17, roadmap #10).
No FastAPI, no engine HTTP - functions take arrays/bytes and return arrays/bytes.
"""

import io
import os
import re

import numpy as np
import soundfile as sf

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
        if os.environ.get("AUDIOOPS_TRUEPEAK", "1") != "0":
            try:
                data = true_peak_limit(data, sr)
            except Exception:
                pass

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


def _stft_mag(x, n_fft: int = 2048, hop: int = 512):
    """Pure-numpy STFT (Hann window), returns complex rfft frames."""
    x = np.asarray(x, dtype=np.float64).ravel()
    if len(x) < n_fft:
        x = np.pad(x, (0, n_fft - len(x)))
    else:
        cover = ((len(x) - n_fft) // hop + 1) * hop + n_fft
        if cover > len(x):
            x = np.pad(x, (0, cover - len(x)))
    win = np.hanning(n_fft)
    frames = 1 + (len(x) - n_fft) // hop
    Z = np.empty((n_fft // 2 + 1, frames), dtype=np.complex128)
    for i in range(frames):
        Z[:, i] = np.fft.rfft(x[i * hop:i * hop + n_fft] * win)
    return Z


def _stft_apply(Z, length: int, n_fft: int = 2048, hop: int = 512):
    """Inverse STFT via weighted overlap-add (gain-masked spectrogram -> samples)."""
    win = np.hanning(n_fft)
    out = np.zeros((Z.shape[1] - 1) * hop + n_fft)
    wsum = np.zeros_like(out)
    for i in range(Z.shape[1]):
        seg = np.fft.irfft(Z[:, i], n_fft) * win
        out[i * hop:i * hop + n_fft] += seg
        wsum[i * hop:i * hop + n_fft] += win ** 2
    m = wsum > 1e-12
    out[m] /= wsum[m]
    return out[:length] if length else out


def _smooth_curve(curve, k: int = 9):
    k = max(1, int(k) | 1)
    kern = np.ones(k) / k
    pad = k // 2
    return np.convolve(np.pad(curve, pad, mode="edge"), kern, mode="valid")


def _cep_envelope(env, sr, lifter_ms: float = 2.2):
    """Cepstrally-lifted spectral envelope (DS4): smooth formant envelope of a
    magnitude spectrum via real-cepstrum low-quefrency liftering."""
    try:
        n = len(env)
        cep = np.fft.irfft(np.log(np.asarray(env, dtype=np.float64) + 1e-10))
        L = max(4, int(lifter_ms / 1000.0 * sr))
        mask = np.zeros(len(cep))
        mask[:L] = 1.0
        mask[-L:] = 1.0
        out = np.exp(np.real(np.fft.rfft(cep * mask)))
        return np.clip(out[:n], 1e-6, 1e6)
    except Exception:
        return np.asarray(env, dtype=np.float64)


def _seamless_condition(a, b, sr, match_window_ms: int = 1500):
    """Condition b's head against a's tail for a seamless seam.

    Step 1: RMS matching (gain ratio clipped to 0.7..1.4, ramping to unity
    over <=4 s).  Step 2: Matching EQ via STFT (spectral ratio clipped to
    0.65..1.5, smoothed, fading to unity over <=2 s).  Step 3: micro
    phase-align (cross-correlation, trim <=15 ms).  Returns conditioned b.
    Raises nothing by itself; callers wrap in try/except for fallback.
    """
    match_samples = min(int(sr * match_window_ms / 1000), len(a), len(b))
    if match_samples < 1024:
        return b
    tail_a = a[-match_samples:]
    rms_a = float(np.sqrt(np.mean(tail_a.astype(np.float64) ** 2)) + 1e-8)
    rms_b = float(np.sqrt(np.mean(b[:match_samples].astype(np.float64) ** 2)) + 1e-8)
    gain_ratio = float(np.clip(rms_a / rms_b, 0.7, 1.4))
    gain_curve = np.linspace(gain_ratio, 1.0, min(len(b), sr * 4))[:, None]
    b = b.copy()
    b[:len(gain_curve)] *= gain_curve
    n_fft = 2048
    apply_len = min(len(b), sr * 2)
    for ch in range(a.shape[1]):
        Z_a = _stft_mag(tail_a[:, ch], n_fft)
        Z_b = _stft_mag(b[:match_samples, ch], n_fft)
        env_a = np.mean(np.abs(Z_a), axis=1) + 1e-6
        env_b = np.mean(np.abs(Z_b), axis=1) + 1e-6
        env_a = _cep_envelope(env_a, sr)
        env_b = _cep_envelope(env_b, sr)
        eq = np.clip(env_a / env_b, 0.65, 1.5)
        eq = _smooth_curve(eq, 9)
        Z_t = _stft_mag(b[:apply_len, ch], n_fft)
        blend = np.linspace(1.0, 0.0, Z_t.shape[1])[None, :]
        Z_t = Z_t * (eq[:, None] * blend + (1.0 - blend))
        b[:apply_len, ch] = _stft_apply(Z_t, apply_len, n_fft)
    fade_hint = max(16, int(sr * 0.04))
    search_win = min(fade_hint, int(sr * 0.015), len(a) // 2, len(b) // 2)
    if search_win >= 8 and len(b) > fade_hint + search_win:
        ref = np.mean(a[-fade_hint:-fade_hint + search_win], axis=1)
        cand = np.mean(b[:fade_hint + search_win], axis=1)
        corr = np.correlate(cand, ref, mode="valid")
        band = min(search_win + 1, len(corr))
        best = int(np.argmax(corr[:band]))
        if 0 < best < len(b):
            b = b[best:]
    return b


def seamless_stitch_chunks(chunk_a, chunk_b, sr: int = 44100, fade_ms: int = 80,
                           match_window_ms: int = 1500):
    """Seamless stitch of two chunks (RMS match + Matching EQ + phase align
    + equal-power crossfade).  Pure numpy; falls back to plain concatenation
    when chunks are too small for the fade."""
    if len(chunk_a) == 0:
        return chunk_b
    if len(chunk_b) == 0:
        return chunk_a
    is_mono = chunk_a.ndim == 1
    a = chunk_a[:, None] if is_mono else chunk_a.astype(np.float64).copy()
    b = chunk_b[:, None] if is_mono else chunk_b.astype(np.float64).copy()
    fade = min(int(sr * fade_ms / 1000), len(a) // 2, len(b) // 2)
    if fade < 16:
        out = np.vstack([a, b])
        return out[:, 0] if is_mono else out
    try:
        b = _seamless_condition(a, b, sr, match_window_ms)
    except Exception:
        pass
    fade = min(fade, len(a), len(b))
    if fade < 16:
        out = np.vstack([a, b])
        return out[:, 0] if is_mono else out
    t = np.linspace(0.0, np.pi / 2, fade)[:, None]
    cross = a[-fade:] * np.cos(t) + b[:fade] * np.sin(t)
    result = np.vstack([a[:-fade], cross, b[fade:]])
    return result[:, 0] if is_mono else result


def glue_chunks(buffers, sr, xf: float = 0.4, bpm: float = 120.0, seamless: bool = True):
    buffers = list(buffers)
    if os.environ.get("AUDIOOPS_WSOLA", "1") != "0":
        try:
            buffers, _bpm_rep = match_chunk_bpm(buffers, sr, bpm)
        except Exception:
            pass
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
    if seamless and os.environ.get("AUDIOOPS_SEAMLESS", "1") != "0":
        for k in range(len(pieces) - 1):
            try:
                pieces[k + 1] = _seamless_condition(pieces[k], pieces[k + 1], sr)
                if os.environ.get("AUDIOOPS_LUFS", "1") != "0":
                    pieces[k + 1] = match_seam_loudness(pieces[k], pieces[k + 1], sr)
                _seam_qc_report(pieces[k], pieces[k + 1], sr, k + 1, bpm)
            except Exception as e:
                print(f"[Glue] seamless seam {k + 1} skipped: {e}")
                break
    fo = [_snap_beat(_fade_out_pos(pieces[k], sr, ov), sr, bpm, div=2) for k in range(len(pieces) - 1)]
    fo = [max(1, min(f, len(pieces[k]) - ov)) for k, f in enumerate(fo)]
    fi = [min(_fade_in_pos(pieces[k + 1], sr, ov), fo[k] - 1) for k in range(len(pieces) - 1)]
    fi = [max(0, min(f, len(pieces[k + 1]) - ov)) for k, f in enumerate(fi)]
    if os.environ.get("AUDIOOPS_ZC", "1") != "0":
        fo = [_snap_zc(pieces[k], f, sr) for k, f in enumerate(fo)]
        fo = [max(1, min(f, len(pieces[k]) - ov)) for k, f in enumerate(fo)]
        fi = [_snap_zc(pieces[k + 1], f, sr) for k, f in enumerate(fi)]
        fi = [max(0, min(f, len(pieces[k + 1]) - ov)) for k, f in enumerate(fi)]
    advances = [max(0, fo[k] - fi[k]) for k in range(len(pieces) - 1)]
    end = sum(advances) + len(pieces[-1])
    need = 0
    pos = 0
    for k, b in enumerate(pieces):
        need = max(need, pos + len(b))
        if k < len(pieces) - 1:
            pos += advances[k]
    out = np.zeros((max(end, need), nch))
    pos = 0
    for k, b in enumerate(pieces):
        L = len(b)
        w = np.ones((L, 1))
        if k < len(pieces) - 1:
            w[fo[k]:] = 0.0
            n_r = max(1, min(ov, L - fo[k]))
            w[fo[k]:fo[k] + n_r] = np.cos(np.linspace(0.0, np.pi / 2, n_r))[:, None]
        if k > 0:
            w[:fi[k - 1]] = 0.0
            n_r = max(1, min(ov, L - fi[k - 1]))
            w[fi[k - 1]:fi[k - 1] + n_r] = np.sin(np.linspace(0.0, np.pi / 2, n_r))[:, None]
        out[pos:pos + L] += b * w
        if k < len(pieces) - 1:
            pos += advances[k]
    return out[:end]

def _rbj_highshelf(f0, gain_db, q, sr):
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * np.pi * f0 / sr
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2.0 * q)
    sq = 2.0 * np.sqrt(A) * alpha
    a0 = (A + 1) - (A - 1) * cw + sq
    return (
        (A * ((A + 1) + (A - 1) * cw + sq) / a0,
         -2.0 * A * ((A - 1) + (A + 1) * cw) / a0,
         A * ((A + 1) + (A - 1) * cw - sq) / a0),
        (1.0, 2.0 * ((A - 1) - (A + 1) * cw) / a0,
         ((A + 1) - (A - 1) * cw - sq) / a0),
    )


def _rbj_highpass(f0, q, sr):
    w0 = 2.0 * np.pi * f0 / sr
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2.0 * q)
    a0 = 1.0 + alpha
    return (
        ((1.0 + cw) / 2.0 / a0, -(1.0 + cw) / a0, (1.0 + cw) / 2.0 / a0),
        (1.0, -2.0 * cw / a0, (1.0 - alpha) / a0),
    )


def _fft_biquad(x, sr, b, a):
    """Exact IIR biquad frequency response applied via FFT (pure numpy)."""
    if x.ndim == 1:
        x = x[:, None]
    out = np.empty_like(x, dtype=np.float64)
    n = len(x)
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    z = np.exp(-2j * np.pi * freqs / sr)
    H = (b[0] + b[1] * z + b[2] * z ** 2) / (a[0] + a[1] * z + a[2] * z ** 2)
    for ch in range(x.shape[1]):
        X = np.fft.rfft(x[:, ch])
        out[:, ch] = np.fft.irfft(X * H, n)
    return out


def lufs(data, sr):
    """Integrated K-weighted loudness (ITU-R BS.1770-style, pure numpy).

    RLB high-pass (~38 Hz) + high shelf (+4 dB @ ~1.5 kHz), 400 ms blocks
    with 75% overlap, absolute (-70 LUFS) and relative (-10 LU) gating.
    """
    if data.ndim == 1:
        data = data[:, None]
    x = data.astype(np.float64)
    b1, a1 = _rbj_highshelf(1500.0, 3.999, 0.7071, sr)
    b2, a2 = _rbj_highpass(38.0, 0.5, sr)
    y = _fft_biquad(_fft_biquad(x, sr, b1, a1), sr, b2, a2)
    block = max(1, int(0.4 * sr))
    hop = max(1, int(0.1 * sr))
    n = len(y)
    if n < block:
        ms = float(np.mean(y ** 2)) * y.shape[1]
    else:
        starts = np.arange(0, n - block + 1, hop)
        blocks = np.stack([y[s:s + block] for s in starts])
        ms = (blocks ** 2).mean(axis=1).sum(axis=1)
    ms = np.atleast_1d(ms)
    with np.errstate(divide="ignore"):
        j = -0.691 + 10.0 * np.log10(np.maximum(ms, 1e-12))
    g1 = j > -70.0
    if not np.any(g1):
        return -70.0
    rel = -0.691 + 10.0 * np.log10(max(float(np.mean(ms[g1])), 1e-12)) - 10.0
    g2 = j > rel
    if not np.any(g2):
        return -70.0
    return float(-0.691 + 10.0 * np.log10(max(float(np.mean(ms[g2])), 1e-12)))


def match_seam_loudness(a, b, sr, window_s=2.0, max_gain_db=2.0):
    """LUFS loudness match of b's head against a's tail (T12/MS10).

    Perceptual (K-weighted) gain, clipped to +/- max_gain_db, ramping back to
    unity over <=4 s. Returns conditioned b; never raises for bad input."""
    try:
        w = min(int(window_s * sr), len(a), len(b))
        if w < int(0.5 * sr):
            return b
        l_a = lufs(a[-w:], sr)
        l_b = lufs(b[:w], sr)
        if not (np.isfinite(l_a) and np.isfinite(l_b)):
            return b
        g_db = float(np.clip(l_a - l_b, -max_gain_db, max_gain_db))
        if abs(g_db) < 0.05:
            return b
        g = 10.0 ** (g_db / 20.0)
        ramp = np.linspace(g, 1.0, min(len(b), sr * 4))[:, None]
        b = b.copy()
        b[:len(ramp)] *= ramp
        # Run #8 defect (d): sections sounded at different vocal levels and the
        # log was silent about it - make the per-seam match observable.
        print(f"[Glue] seam loudness match: {g_db:+.1f} dB (lufs {l_b:.1f} -> {l_a:.1f})")
        return b
    except Exception:
        return b


def estimate_bpm(data, sr, lo=60.0, hi=200.0):
    """Real tempo from audio: spectral-flux onset envelope + FFT autocorrelation.

    Returns (bpm, confidence). conf < ~0.35 means 'no reliable tempo'."""
    if data.ndim == 1:
        data = data[:, None]
    mono = data.mean(axis=1).astype(np.float64)
    n_fft, hop = 1024, 512
    if len(mono) < n_fft * 4:
        return 0.0, 0.0
    win = np.hanning(n_fft)
    n_frames = (len(mono) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n_frames)[:, None]
    mag = np.abs(np.fft.rfft(mono[idx] * win, axis=1))
    env = np.maximum(0.0, np.diff(mag, axis=0)).sum(axis=1)
    env = env - env.mean()
    if float(np.std(env)) < 1e-9:
        return 0.0, 0.0
    N = 1 << (2 * len(env) - 1).bit_length()
    F = np.fft.rfft(env, N)
    ac = np.fft.irfft(F * np.conj(F))[:len(env)]
    ac /= (ac[0] + 1e-12)
    fps = sr / float(hop)
    lag_lo = max(2, int(fps * 60.0 / hi))
    lag_hi = min(len(ac) - 2, int(fps * 60.0 / lo))
    if lag_hi <= lag_lo:
        return 0.0, 0.0
    lags = np.arange(lag_lo, lag_hi + 1)
    k = int(np.argmax(ac[lags])) + lag_lo
    # octave correction: prefer the double tempo when its support is nearly
    # as strong (a click/half-note train correlates equally at k and k/2)
    while k // 2 >= lag_lo:
        k2 = k // 2
        lo2 = max(lag_lo, k2 - 2)
        hi2 = min(len(ac) - 1, k2 + 2)
        local = ac[lo2:hi2 + 1]
        if float(local.max()) >= 0.85 * float(ac[k]):
            k = lo2 + int(np.argmax(local))
        else:
            break
    bpm = 60.0 * fps / k
    if 1 < k < len(ac) - 1:
        y0, y1, y2 = ac[k - 1], ac[k], ac[k + 1]
        denom = (y0 - 2.0 * y1 + y2)
        if abs(denom) > 1e-12:
            d = 0.5 * (y0 - y2) / denom
            if abs(d) <= 1.0:
                bpm = 60.0 * fps / (k + d)
    return float(np.clip(bpm, lo, hi)), float(ac[k])


def wsola_stretch(data, sr, factor):
    """WSOLA time-stretch (pure numpy). factor > 1 = longer (slower tempo).

    Micro-stretch workhorse for T9/MS8 tempo drift correction (|factor| is
    expected within 0.97..1.03). Similarity search on the mono mix, identical
    offsets applied to every channel."""
    is_mono = data.ndim == 1
    x = (data[:, None] if is_mono else data).astype(np.float64)
    n, nch = x.shape
    if abs(factor - 1.0) < 1e-4 or n < int(0.12 * sr) or not (0.5 <= factor <= 2.0):
        return data.copy()
    frame = int(0.064 * sr)
    ha = max(1, int(0.010 * sr))
    tol = int(0.008 * sr)
    overlap = frame - ha
    mono = x.mean(axis=1)
    out_len = int(round(n * factor))
    out = np.zeros((out_len + frame, nch))
    wsum = np.zeros(out_len + frame)
    win = np.hanning(frame)
    w2 = win ** 2
    step = max(1, tol // 8)
    prev_d = None
    out_pos = 0
    k = 0
    while out_pos < out_len:
        p_nom = int(round(k * ha * factor))
        if p_nom + frame + tol >= n:
            break
        lo = max(0, p_nom - tol)
        hi = min(n - frame, p_nom + tol)
        d = p_nom
        if prev_d is not None and hi > lo:
            e0 = prev_d + ha
            exp = mono[e0:e0 + overlap]
            if len(exp) >= 16 and float(np.std(exp)) > 1e-7:
                e_e = float(np.dot(exp, exp)) + 1e-12
                best_c, best_d = -np.inf, p_nom
                for cs in range(lo, hi + 1, step):
                    cand = mono[cs:cs + overlap]
                    c = float(np.dot(cand, exp)) / (np.sqrt(float(np.dot(cand, cand)) * e_e) + 1e-12)
                    if c > best_c:
                        best_c, best_d = c, cs
                d = best_d
        out[out_pos:out_pos + frame] += x[d:d + frame] * win[:, None]
        wsum[out_pos:out_pos + frame] += w2
        prev_d = d
        out_pos += ha
        k += 1
    m = wsum > 1e-9
    out[m] /= wsum[m][:, None] if out.ndim == 2 else wsum[m]
    out = out[:out_len]
    if not np.isfinite(out).all():
        return data.copy()
    return out[:, 0] if is_mono else out.astype(np.float32)


def match_chunk_bpm(chunks, sr, bpm, tol=0.03, min_len_s=5.0):
    """T9/MS8: measure each chunk's real BPM; micro-stretch (WSOLA) chunks
    within tol of the beat grid, report bigger drift for repaint (no fix).
    Returns (chunks, reports)."""
    out, rep = list(), list()
    for i, c in enumerate(chunks):
        try:
            if bpm <= 0 or c is None or len(c) < int(min_len_s * sr):
                out.append(c)
                rep.append(None)
                continue
            est, conf = estimate_bpm(c, sr)
            if conf < 0.35 or est <= 0:
                out.append(c)
                rep.append(None)
                continue
            r = est / float(bpm)
            while r < 0.75:
                r *= 2.0
            while r >= 1.5:
                r /= 2.0
            drift = r - 1.0
            if abs(drift) <= tol:
                factor = r
                out.append(wsola_stretch(c, sr, factor))
                rep.append({"chunk": i, "est_bpm": round(est, 1), "drift": round(drift, 4),
                            "stretched": round(factor, 4)})
                print(f"[Glue] bpm match chunk {i + 1}: {est:.1f} -> {bpm:.1f} (wsola x{factor:.4f})")
            else:
                out.append(c)
                rep.append({"chunk": i, "est_bpm": round(est, 1), "drift": round(drift, 4),
                            "stretched": False})
                print(f"[Glue] bpm drift chunk {i + 1}: {est:.1f} vs grid {bpm:.1f} "
                      f"({drift * 100:+.1f}%) — repaint recommended")
        except Exception:
            out.append(c)
            rep.append(None)
    return out, rep


def _snap_zc(x, pos, sr, search_ms=10.0):
    """Snap a seam position to the nearest zero crossing (+/- search_ms)."""
    try:
        mono = x.mean(axis=1) if x.ndim > 1 else x
        rad = int(search_ms / 1000.0 * sr)
        lo = max(1, int(pos) - rad)
        hi = min(len(mono) - 2, int(pos) + rad)
        if hi - lo < 4:
            return int(pos)
        seg = mono[lo:hi]
        zc = np.where(np.diff(np.signbit(seg)))[0]
        if not len(zc):
            return int(pos)
        return int(lo + zc[int(np.argmin(np.abs(lo + zc - pos)))])
    except Exception:
        return int(pos)


def seam_qc(a, b, sr, bpm=None):
    """Two-level seam quality check (T13/DS15): spectral similarity, phase
    coherence and loudness jump across the prospective seam a|b."""
    res = {"ok": True, "spec": None, "phase": None, "rms_db": None, "drift": None}
    try:
        w = min(int(1.0 * sr), len(a), len(b))
        if w < int(0.25 * sr):
            return res
        ta = a[-w:].mean(axis=1) if a.ndim > 1 else a[-w:]
        hb = b[:w].mean(axis=1) if b.ndim > 1 else b[:w]
        Fa = _stft_mag(ta)
        Fb = _stft_mag(hb)
        m = min(Fa.shape[1], Fb.shape[1])
        ea = np.abs(Fa[:, :m]).mean(axis=1)
        eb = np.abs(Fb[:, :m]).mean(axis=1)
        res["spec"] = round(float(np.dot(ea, eb) /
                                  (np.linalg.norm(ea) * np.linalg.norm(eb) + 1e-12)), 3)
        rms_a = float(np.sqrt(np.mean(ta ** 2)) + 1e-12)
        rms_b = float(np.sqrt(np.mean(hb ** 2)) + 1e-12)
        res["rms_db"] = round(20.0 * float(np.log10(rms_b / rms_a)), 2)
        ca = ta - ta.mean()
        cb = hb - hb.mean()
        cc = np.correlate(cb, ca, "full")
        res["phase"] = round(float(np.max(np.abs(cc)) /
                                   (np.linalg.norm(ca) * np.linalg.norm(cb) + 1e-12)), 3)
        if bpm and bpm > 0:
            est, conf = estimate_bpm(np.vstack([a[-int(8 * sr):], b[:int(8 * sr)]])
                                     if a.ndim > 1 else
                                     np.concatenate([a[-int(8 * sr):], b[:int(8 * sr)]]), sr)
            if conf >= 0.35 and est > 0:
                res["drift"] = round(est / float(bpm) - 1.0, 4)
        res["ok"] = bool((res["spec"] is None or res["spec"] >= 0.6)
                         and (res["rms_db"] is None or abs(res["rms_db"]) <= 6.0))
    except Exception:
        res["ok"] = True
    return res


def _seam_qc_report(a, b, sr, n, bpm):
    try:
        qc = seam_qc(a, b, sr, bpm)
        if not qc["ok"]:
            print(f"[Glue] seam QC warn {n}: spec={qc['spec']} rms={qc['rms_db']} dB "
                  f"phase={qc['phase']} — возможно, нужен repaint соседних кусков")
        return qc
    except Exception:
        return None


def feather_stitch(a, b, sr, fade_ms=80, max_tries=3):
    """Feathered splice (T13/DS15): stitch with QC verification, retrying with
    a doubled feather (crossfade) when the seam does not pass. Returns
    (result, qc, fade_ms_used)."""
    out = seamless_stitch_chunks(a, b, sr, fade_ms=fade_ms)
    qc = None
    for i in range(max_tries):
        f = fade_ms * (2 ** i)
        out = seamless_stitch_chunks(a, b, sr, fade_ms=f)
        mid = len(a) - f // 2
        pre = out[max(0, mid - int(1.0 * sr)):mid]
        post = out[mid:mid + int(1.0 * sr)]
        qc = seam_qc(pre, post, sr)
        if qc["ok"]:
            return out, qc, f
    return out, qc, fade_ms * (2 ** (max_tries - 1))


def true_peak_limit(data, sr, ceiling_db=-1.0, oversample=4):
    """Honest ISP true-peak ceiling (T15/MS14): measure inter-sample peaks via
    4x oversampling, apply a single linear gain so TP never exceeds ceiling."""
    try:
        target = 10.0 ** (ceiling_db / 20.0)
        up, _ = _fit_sample_rate(data, sr, sr * int(oversample))
        tp = float(np.max(np.abs(up))) if up.size else 0.0
        if tp <= 0.0 or tp <= target:
            return data
        g = target / tp
        print(f"[Postprocess] true-peak x{oversample}: {20.0 * np.log10(tp):.2f} dBTP "
              f"-> gain {20.0 * np.log10(g):.2f} dB")
        return (data * np.float32(g)).astype(data.dtype, copy=False)
    except Exception:
        return data


BAND_SRC_LO, BAND_SRC_HI = 6000.0, 11000.0
BAND_AIR_LO, BAND_AIR_HI = 11000.0, 20000.0


def band_refiner_enabled() -> bool:
    """Stage 29 kill-switch: AUDIOOPS_BAND_REFINER=0 disables the air-band refiner."""
    return os.environ.get("AUDIOOPS_BAND_REFINER", "1") not in ("0", "false", "False", "off")


def _band_mask(freqs, lo, hi, taper_hz):
    """Raised-cosine band-pass mask in the FFT domain (no ringing edges)."""
    m = np.zeros_like(freqs)
    full = (freqs >= lo) & (freqs <= hi)
    m[full] = 1.0
    if taper_hz > 0:
        rise = (freqs >= lo - taper_hz) & (freqs < lo)
        m[rise] = 0.5 - 0.5 * np.cos(np.pi * (freqs[rise] - (lo - taper_hz)) / taper_hz)
        fall = (freqs > hi) & (freqs <= hi + taper_hz)
        m[fall] = 0.5 + 0.5 * np.cos(np.pi * (freqs[fall] - hi) / taper_hz)
    return m


def band_mode_refiner(audio, sr, amount=0.12, drive=3.0, enabled=None):
    """Qwen-Music "Band-Mode" style air-band refiner (Stage 29, pure numpy).

    Vocoder-based engines (YuE2 / ACE-Step) roll off above ~11 kHz, which
    sounds dull next to a commercial master. We isolate the 6-11 kHz band,
    push it through a gentle asymmetric tanh saturator (odd + even
    harmonics land at 12-33 kHz), keep only the 11-20 kHz part of the
    generated harmonics, match it to `amount` x the source band RMS and
    blend it back. The dry signal is untouched below 11 kHz, so seams that
    were stitched before stay sample-identical in the audible core.

    Returns the input unchanged when disabled, too short, silent, or when the
    sample rate has no room for an air band (Nyquist < 12 kHz).
    """
    if enabled is None:
        enabled = band_refiner_enabled()
    if not enabled:
        return audio
    try:
        x = np.asarray(audio)
        if x.size == 0 or sr / 2.0 <= BAND_SRC_HI + 1000.0:
            return audio
        mono_in = x.ndim == 1
        xf = x.astype(np.float64)
        if mono_in:
            xf = xf[:, None]
        n = xf.shape[0]
        if n < 2048:
            return audio
        freqs = np.fft.rfftfreq(n, 1.0 / sr)
        src_mask = _band_mask(freqs, BAND_SRC_LO, BAND_SRC_HI, 500.0)
        air_hi = min(BAND_AIR_HI, sr / 2.0 - 200.0)
        air_mask = _band_mask(freqs, BAND_AIR_LO, air_hi, 400.0)
        out = xf.copy()
        for ch in range(xf.shape[1]):
            X = np.fft.rfft(xf[:, ch])
            band = np.fft.irfft(X * src_mask, n)
            b_rms = float(np.sqrt(np.mean(band ** 2)))
            if b_rms < 1e-6:
                continue
            bn = band / (b_rms * 4.0)
            sat = np.tanh(drive * (bn + 0.2 * bn * bn)) / drive
            harm = np.fft.irfft(np.fft.rfft(sat - bn) * air_mask, n)
            h_rms = float(np.sqrt(np.mean(harm ** 2)))
            if h_rms < 1e-9:
                continue
            out[:, ch] += harm * (amount * b_rms / h_rms)
        out = out[:, 0] if mono_in else out
        return out.astype(x.dtype if np.issubdtype(x.dtype, np.floating) else np.float32,
                          copy=False)
    except Exception as e:
        print(f"[BandRefiner] skipped: {e}")
        return audio


def master_bus(data, sr):
    """Final master chain shared by generation, repaint and rebuild:
    de-ess -> band-mode air refiner -> soft limiter."""
    return soft_limit(band_mode_refiner(de_ess(data, sr), sr))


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
