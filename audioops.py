"""Audio DSP pipeline: limiting, trimming, de-ess, seam smoothing, gluing, resampling.

Pure numpy/soundfile layer extracted from studio.py (Stage 17, roadmap #10).
No FastAPI, no engine HTTP - functions take arrays/bytes and return arrays/bytes.
"""

import io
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
