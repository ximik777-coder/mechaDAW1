"""keydetect.py - musical key detection from audio and ABC key plumbing (roadmap #5).

Pure numpy: short-time FFT -> chroma vector (12 pitch classes) -> correlation
with Krumhansl-Schmuckler major/minor profiles -> best key + confidence.
Also: circle-of-fifths compatibility between two keys and K: line handling
for ABC scores.
"""

import io
import re

import numpy as np

PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
PITCH_INDEX = {p: i for i, p in enumerate(PITCHES)}
# Circle of fifths position per pitch class (C=0, G=1, D=2, ... F=-1).
FIFTHS = {"C": 0, "G": 1, "D": 2, "A": 3, "E": 4, "B": 5,
          "F#": 6, "C#": -5, "F": -1, "A#": -2, "D#": -3, "G#": -4}
RELATIVE = {("C", "major"): "A", ("A", "minor"): "C"}

KRUMHANSL_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09,
                            2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
KRUMHANSL_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53,
                            2.54, 4.75, 3.98, 2.69, 3.34, 3.17])

A4_MIDI = 69.0
MAX_DETECT_S = 120.0
FRAME_S = 0.5


def _mono(data):
    a = np.asarray(data, dtype=np.float32)
    if a.ndim == 2:
        a = a.mean(axis=1)
    return a


def chroma(data, sr):
    """Return 12-dim normalized chroma vector (energy per pitch class)."""
    x = _mono(data)
    if x.size < 2048:
        return np.zeros(12, dtype=np.float64)
    frame = max(int(FRAME_S * sr), 2048)
    hop = frame
    acc = np.zeros(12, dtype=np.float64)
    freqs = np.fft.rfftfreq(frame, d=1.0 / sr)
    pc_of_bin = np.full(freqs.shape, -1, dtype=np.int32)
    audible = (freqs >= 55.0) & (freqs <= 2000.0)
    midi = 12.0 * np.log2(np.maximum(freqs[audible], 1e-9) / 440.0) + 69.0
    pc_of_bin[audible] = np.mod(np.round(midi).astype(np.int64), 12)
    for start in range(0, max(1, x.size - frame + 1), hop):
        seg = x[start:start + frame]
        if seg.size < frame:
            seg = np.pad(seg, (0, frame - seg.size))
        spec = np.abs(np.fft.rfft(seg * np.hanning(frame)))
        mags = np.bincount(pc_of_bin[audible],
                           weights=spec[audible], minlength=12)
        acc += mags
    total = acc.sum()
    if total <= 0:
        return np.zeros(12, dtype=np.float64)
    return acc / total


def _corr(a, b):
    if a.std() < 1e-12 or b.std() < 1e-12:
        return 0.0
    return float(np.corrcoef(a, b)[0, 1])


def detect_key(data, sr):
    """Return {"tonic", "mode", "name", "confidence"} or None on silence."""
    c = chroma(data, sr)
    if c.sum() <= 0:
        return None
    best, best_r = None, -2.0
    second = -2.0
    for tonic in PITCHES:
        rot = PITCH_INDEX[tonic]
        for mode, prof in (("major", KRUMHANSL_MAJOR), ("minor", KRUMHANSL_MINOR)):
            r = _corr(c, np.roll(prof, rot))
            if r > best_r:
                second, best_r, best = best_r, r, (tonic, mode)
            elif r > second:
                second = r
    tonic, mode = best
    gap = max(0.0, best_r - max(second, 0.0))
    conf = max(best_r, 0.0) * 0.7 + min(1.0, gap * 3.0) * 0.3
    return {"tonic": tonic, "mode": mode,
            "name": f"{tonic} {mode}", "confidence": round(min(1.0, conf), 2)}


def detect_key_file(path, max_s=MAX_DETECT_S):
    """Detect key of a WAV file (up to first max_s seconds). None if unreadable."""
    import soundfile as sf
    try:
        info = sf.info(path)
        sr = info.samplerate
        frames = min(info.frames, int(max_s * sr))
        data, _ = sf.read(path, frames=frames, always_2d=True)
        return detect_key(data, sr)
    except Exception:
        return None


def _norm_tonic(t):
    t = (t or "").strip()
    fixes = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#"}
    return fixes.get(t, t)


def parse_key(text):
    """Parse a standalone key string: 'Am', 'A minor', 'C major', 'F#m', 'Bb'
    -> (tonic, mode), or None. Free text is not searched on purpose."""
    if not text:
        return None
    m = re.fullmatch(r"\s*([A-G][#b]?)\s*(maj|major|m|min|minor)?\s*",
                     str(text), re.I)
    if not m:
        return None
    tonic = _norm_tonic(m.group(1).upper() if len(m.group(1)) == 1
                        else m.group(1)[0].upper() + m.group(1)[1:])
    if tonic not in FIFTHS:
        return None
    tail = (m.group(2) or "").lower()
    mode = "minor" if tail.startswith(("m", "min")) and not tail.startswith("maj") else "major"
    if tail in ("m", "min", "minor"):
        mode = "minor"
    return (tonic, mode)


def fifths_pos(key):
    tonic, mode = key
    pos = FIFTHS[tonic]
    if mode == "minor":
        pos -= 3
    return pos


def compatible(k1, k2):
    """True if two (tonic, mode) keys can sit in one song:
    same key, relative major/minor, or neighbours on the circle of fifths."""
    if not k1 or not k2:
        return True
    p1, p2 = fifths_pos(k1), fifths_pos(k2)
    d = abs(p1 - p2)
    d = min(d, 12 - d)
    return d <= 1


KEY_RE_ABC = re.compile(r"^K:\s*(.+?)\s*$", re.M)


def parse_abc_key(abc):
    """Return (tonic, mode) from the K: header of an ABC score, or None."""
    m = KEY_RE_ABC.search(abc or "")
    if not m:
        return None
    raw = m.group(1)
    tonic = re.match(r"([A-G][#b]?)(m|min|minor|major|maj|M|Maj)?(?=\s|$|\d)", raw)
    if not tonic:
        return None
    suffix = (tonic.group(2) or "").lower()
    mode = "minor" if suffix in ("m", "min", "minor") else "major"
    t = _norm_tonic(tonic.group(1).upper())
    if t not in FIFTHS:
        return None
    return (t, mode)


def abc_ensure_key(abc, key):
    """Insert 'K: <key>' into an ABC header when K: is missing; never touches
    a score that already declares its key. Returns (abc, changed)."""
    if not abc or not key:
        return abc, False
    if KEY_RE_ABC.search(abc):
        return abc, False
    tonic, mode = key
    kline = f"K: {tonic}{'' if mode == 'major' else 'm'}"
    lines = abc.splitlines()
    out = list()
    inserted = False
    for ln in lines:
        out.append(ln)
        if not inserted and re.match(r"^[A-Za-z]:", ln) and not ln.startswith("K:"):
            after_header = out
            idx = len(after_header) - 1
            nxt = lines[idx + 1] if idx + 1 < len(lines) else ""
            if not (nxt and re.match(r"^[A-Za-z]:", nxt)):
                out.append(kline)
                inserted = True
    if not inserted:
        out.append(kline)
    return "\n".join(out) + ("\n" if abc.endswith("\n") else ""), True
