"""Load profiles + VRAM Guardian helpers for Suno Local Studio.

Pure python, no engine calls: the studio imports runtime knobs from here,
tests run it headless. A profile changes only verified engine parameters
(max-seq hint, chunk length cap, preventive-restart interval, VRAM reserve).
"""

import os

ENGINE_LOG_FILES = {
    "yue": "yue2_cuda_engine.log",
    "ace": "ace_step_engine.log",
}

PROFILES = {
    "quality": {
        "title": "Quality — максимум качества",
        "max_seq": 12288,
        "chunk_cap": 90.0,
        "breather_every": 4,
        "min_free_mi": 1500.0,
    },
    "balanced": {
        "title": "Balanced — по умолчанию",
        "max_seq": 12288,
        "chunk_cap": 80.0,
        "breather_every": 4,
        "min_free_mi": 1500.0,
    },
    "low_vram": {
        "title": "Low VRAM — 8 ГБ впритык",
        "max_seq": 8192,
        "chunk_cap": 60.0,
        "breather_every": 2,
        "min_free_mi": 2500.0,
    },
    "long_song": {
        "title": "Long Song — длинные песни 8+ кусков",
        "max_seq": 12288,
        "chunk_cap": 90.0,
        "breather_every": 3,
        "min_free_mi": 1500.0,
    },
    "hybrid": {
        "title": "Hybrid — ACE-Step + YuE2 по очереди",
        "max_seq": 12288,
        "chunk_cap": 90.0,
        "breather_every": 3,
        "min_free_mi": 2500.0,
    },
}

DEFAULT_PROFILE = "balanced"

OOM_PATTERNS = (
    "out of memory",
    "out_of_memory",
    "cuda error",
    "cudamalloc failed",
    "failed to allocate",
    "ggml_backend_alloc",
    "ggml_backend_cuda_buffer",
)


def profile_names():
    return list(PROFILES)


def normalize(name):
    n = str(name or "").strip().lower().replace("-", "_").replace(" ", "_")
    return n if n in PROFILES else DEFAULT_PROFILE


def get_profile(name=None):
    return dict(PROFILES[normalize(name)])


def scan_oom(text):
    """Return engine-log lines that look like a CUDA OOM ([] if none)."""
    hits = list()
    for line in str(text or "").splitlines():
        low = line.lower()
        if any(p in low for p in OOM_PATTERNS):
            hits.append(line.strip())
    return hits


def read_log_tail(path, tail_bytes=65536):
    """Last tail_bytes of a log file as text ([]-safe: '' when unreadable)."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            if size > tail_bytes:
                f.seek(size - tail_bytes)
            return f.read().decode("utf-8", errors="replace")
    except Exception:
        return ""


class PeakMeter:
    """Tracks peak VRAM usage (MiB) across updates."""

    def __init__(self):
        self.mi = 0.0
        self.at = ""

    def update(self, used_mi, at=""):
        try:
            used_mi = float(used_mi or 0)
        except Exception:
            return self.mi
        if used_mi > self.mi:
            self.mi = used_mi
            self.at = at or ""
        return self.mi

    def as_dict(self):
        return {"peak_mi": round(self.mi), "at": self.at}
