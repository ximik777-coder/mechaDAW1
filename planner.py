"""Song Planner (Stage 1.5): musical duration planning before generation.

Replaces the old vowel-count heuristic (0.5 s per vowel) with a
syllable / BPM / bar-grid model, so every section gets enough room on the
beat grid and vocal phrases stop being cut mid-word ("мороз на ст...").

Model per section:
    duration = base + syllables * beat * SYL_BEATS + lines * beat * LINE_BREATH
    (SYL_BEATS 1.25 = ~17% more room per syllable than the old 0.5 s heuristic,
    because the engine tends to sing slower than the raw syllable rate)
    duration = ceil(duration / bar) * bar        # snap to the bar grid
    duration = clamp(floor, cap)

Env overrides: PLANNER_SYL_BEATS (default 1.25), PLANNER_LINE_BREATH (1.0).
"""

import math
import os
import re

BEATS_PER_BAR = 4.0
SYL_BEATS = float(os.environ.get("PLANNER_SYL_BEATS", "1.25"))
LINE_BREATH_BEATS = float(os.environ.get("PLANNER_LINE_BREATH", "1.0"))
# MS13 breathing caesura: one full bar of music room after every sung section
# (except the last), so phrases never end exactly at a chunk seam.
BREATH_BAR = os.environ.get("PLANNER_BREATH_BAR", "1") != "0"

_CYR_VOWEL_RE = re.compile(r"[аеёиоуыэюя]", re.I)
_LATIN_GROUP_RE = re.compile(r"[aeiouy]+", re.I)
_WORD_RE = re.compile(r"[А-Яа-яЁёA-Za-z]+")
_CYR_ANY_RE = re.compile(r"[А-Яа-яЁё]")
_TAG_RE = re.compile(r"\[[^\]]*\]")


def count_syllables(text):
    """Syllables in sung text. Bracketed tags ([Verse], [Fade Out]) are not sung.

    Cyrillic: every vowel letter is a syllable nucleus (по-ёт = 2).
    Latin: vowel groups are one nucleus each (night = 1, every = 2).
    """
    text = _TAG_RE.sub(" ", text or "")
    n = 0
    for word in _WORD_RE.findall(text):
        if _CYR_ANY_RE.search(word):
            n += len(_CYR_VOWEL_RE.findall(word))
        else:
            n += len(_LATIN_GROUP_RE.findall(word))
    return n


def parse_bpm(style="", abc=""):
    """Tempo: ABC Q: line wins, then '<N> bpm' in the style, else 120."""
    m = re.search(r"Q:\s*\d+/\d+\s*=\s*(\d+(?:\.\d+)?)", abc or "")
    if not m:
        m = re.search(r"(\d{2,3}(?:\.\d+)?)\s*bpm", style or "", re.I)
    try:
        v = float(m.group(1))
        if 30.0 <= v <= 300.0:
            return v
    except Exception:
        pass
    return 120.0


def bar_seconds(bpm):
    """Length of one 4/4 bar in seconds."""
    return BEATS_PER_BAR * 60.0 / max(30.0, bpm)


def section_duration(tag, text, bpm, first=False, floor=25.0, cap=90.0,
                     first_base=11.0, base=4.0, followed_by=False):
    """Planned duration (seconds) for one section, snapped to whole bars.

    first_base is extra intro room for the opening section (engine needs a
    moment before the vocal enters), base is breathing room afterwards.
    """
    base_s = first_base if first else base
    if not text or text.strip() == "[Instrumental]":
        dur = base_s
    else:
        syl = count_syllables(text)
        lines = len([l for l in text.splitlines() if l.strip()])
        spb = 60.0 / max(30.0, bpm)
        dur = base_s + syl * spb * SYL_BEATS + lines * spb * LINE_BREATH_BEATS
    bar = bar_seconds(bpm)
    dur = max(1, math.ceil(dur / bar - 1e-6)) * bar
    if BREATH_BAR and followed_by and text and text.strip() != "[Instrumental]":
        dur += bar
    return float(max(floor, min(dur, cap)))


def plan_durations(sections, style, abc="", floor=25.0, cap=90.0,
                   first_base=11.0, base=4.0):
    """Durations for all (tag, text) sections of a song."""
    bpm = parse_bpm(style, abc)
    return [section_duration(tag, text, bpm, first=(i == 0), floor=floor,
                             cap=cap, first_base=first_base, base=base,
                             followed_by=(i < len(sections) - 1))
            for i, (tag, text) in enumerate(sections)]
