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


# ---------------------------------------------------------------------------
# Smart Score ("Умный партитурист"): vocal ABC generated from the lyrics
# themselves. Experiment #7 proved the model SINGS when the abc field holds a
# vocal melody (baritone range, quarter notes, K: header) - and PLAYS instead
# when it holds a transcription of an instrumental minus (run #6). So we stop
# transcribing the minus and compose the vocal line ourselves: syllables ->
# bar-grid rhythm -> stepwise melody from the detected key scale, chorus
# lifted by a third, verses anchored to the tonic.
# ---------------------------------------------------------------------------

_PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_MAJOR_STEPS = (0, 2, 4, 5, 7, 9, 11)
_MINOR_STEPS = (0, 2, 3, 5, 7, 8, 10)
_LIFT_UP_RE = re.compile(r"chorus|припев|рефрен|hook|финал|finale|outro", re.I)
# Sections that get the densified syllable grid (eighth notes even when a
# quarter grid would fit). Choruses/hooks only - outro keeps its recitative
# pacing and verses keep their quarter-note arch (the experiment #7 shape).
_DENSE_RE = re.compile(r"chorus|припев|рефрен|hook", re.I)
_LIFT_MID_RE = re.compile(r"bridge|бридж|pre|пред|инструмент|instrumental", re.I)
_DEG_MIN, _DEG_MAX = -1, 6
# Gentle arch within a third of the line's base degree - the exact shape of
# the hand-written ABC from experiment #7 that made the model sing.
_LINE_PATTERN = (0, 1, 2, 1, 0, 1, 2, 1)


def _abc_note_name(midi):
    """MIDI number -> ABC note name (C = middle C / midi 60)."""
    pc = _PITCH_NAMES[midi % 12]
    if midi >= 72:
        name = pc[0].lower() + pc[1:]
        name += "'" * ((midi - 72) // 12)
    elif midi >= 60:
        name = pc
    else:
        name = pc + "," * (1 + (59 - midi) // 12)
    return name


def _tonic_midi(key):
    """Tonic pitch class placed in the baritone register (center ~A3 / midi 57)."""
    tonic = str(key[0]).strip()
    pc = _PITCH_NAMES.index(tonic) if tonic in _PITCH_NAMES else 9
    return 57 + ((pc - 9) % 12)


def _section_lift(tag):
    """Register lift per section type: chorus +2 (a third), bridge +1, verse 0."""
    tag = str(tag or "")
    if _LIFT_UP_RE.search(tag):
        return 2
    if _LIFT_MID_RE.search(tag):
        return 1
    return 0


def _line_degrees(n, start, end):
    """Stepwise arch contour of n scale degrees from start to end.

    The line rises at most a third above its base and returns - the same
    quarter-note arch as the hand-written score of experiment #7 (f0 224 Hz,
    model followed the Dm scale note for note).
    """
    n = max(1, int(n))
    seq = [start + _LINE_PATTERN[i % len(_LINE_PATTERN)] for i in range(n)]
    seq[-1] = end
    return [max(_DEG_MIN, min(_DEG_MAX, d)) for d in seq]


def _deg_to_midi(deg, tonic_midi, steps):
    octave, idx = divmod(int(deg), 7)
    return tonic_midi + 12 * octave + steps[idx]


def _alloc_bars(syls, bars):
    """Distribute `bars` across lines proportionally to their syllable counts."""
    total = sum(syls) or 1
    alloc = [max(1, int(round(bars * s / total))) for s in syls]
    diff = bars - sum(alloc)
    i = 0
    while diff != 0 and alloc:
        j = i % len(alloc)
        if diff > 0:
            alloc[j] += 1
            diff -= 1
        elif alloc[j] > 1:
            alloc[j] -= 1
            diff += 1
        i += 1
    return alloc


_VOWELS_RE = re.compile(r"[аеёиоуыэюяaeiouy]", re.I)
_CYR_RE = re.compile(r"[а-яё]", re.I)
_ACCENT = "!>!"


def melody_cot_on() -> bool:
    """Stage 29 Melody-CoT (Qwen-Music arXiv:2607.11699): expressive contour,
    passing tones, stress syncopation and slurs. PLANNER_MELODY_COT=0 restores
    the plain Stage 28.8 arch."""
    return os.environ.get("PLANNER_MELODY_COT", "1") not in ("0", "false", "False")


def _chorus_lift_degrees():
    """Chorus register lift: a third (+2 degrees, default) or an octave (+7)
    with PLANNER_CHORUS_LIFT=octave."""
    return 7 if os.environ.get("PLANNER_CHORUS_LIFT", "third").lower() == "octave" else 2


def stressed_syllables(line):
    """Indices of stressed syllables in a lyric line (heuristic).

    Russian words: penultimate syllable for 2+ syllables (the most common
    stress slot for the lexicon of song lyrics); latin words: first syllable.
    One-syllable words are stressed only when they are content-length (3+
    letters), so prepositions/particles stay unaccented.
    """
    out, pos = [], 0
    for word in re.findall(r"[\w'-]+", str(line or "")):
        n = len(_VOWELS_RE.findall(word))
        if n == 0:
            continue
        if n == 1:
            if len(word) >= 3:
                out.append(pos)
        elif _CYR_RE.search(word):
            out.append(pos + n - 2)
        else:
            out.append(pos)
        pos += n
    return out


def _cot_contour(n, base, end, peak, steps_up=True):
    """Expressive arch of n degrees: stepwise climb (passing tones) from base
    to base+peak at ~60% of the line, then a stepwise descent to `end`.
    Consecutive degrees never jump more than one scale step except the
    final cadence, which is approached by step whenever there is room."""
    n = max(1, int(n))
    if n == 1:
        return [end]
    top = base + peak
    apex = max(1, int(round((n - 1) * 0.6)))
    seq = []
    for i in range(n):
        if i <= apex:
            target = base + (top - base) * i / apex
        else:
            frac = (i - apex) / max(1, (n - 1 - apex))
            target = top + (end - top) * frac
        seq.append(int(round(target)))
    seq[-1] = end
    for i in range(1, n):  # smooth: at most one scale step per note
        if seq[i] - seq[i - 1] > 1:
            seq[i] = seq[i - 1] + 1
        elif seq[i - 1] - seq[i] > 1 and i != n - 1:
            seq[i] = seq[i - 1] - 1
    # upper neighbour tones break up repeated-note plateaus (no monotone runs)
    for i in range(1, n - 2):
        if i % 4 == 1 and seq[i - 1] == seq[i] == seq[i + 1]:
            seq[i] += 1
    # approach the cadence by step (passing tones down to the final note)
    j = n - 2
    while j >= 0 and abs(seq[j] - seq[j + 1]) > 1:
        seq[j] = seq[j + 1] + (1 if seq[j] > seq[j + 1] else -1)
        j -= 1
    return seq


def _note_stress(n_notes, n_syl, stresses):
    """Map stressed syllable indices onto note indices of the line."""
    if n_syl <= 0:
        return set()
    return {min(n_notes - 1, int(round(s * n_notes / n_syl))) for s in stresses}


def build_vocal_score(tag, text, dur_s, bpm, key):
    """Compose a one-section vocal ABC from the lyrics (Smart Score + Melody-CoT).

    key = (tonic, mode) e.g. ("D", "minor") - typically from keydetect of the
    minus. Every lyric line becomes a group of whole bars on the 4/4 grid;
    syllables map to quarter notes (4/bar) or eighth notes (8/bar). With
    Melody-CoT on (default) each line follows an expressive arch with smooth
    passing tones, stressed syllables are accented (and anticipated by an
    eighth on the dense grid = syncopation), melismatic line endings are
    slurred, and chorus sections sit a third (or an octave) above the verse.
    The final line always closes on the bare tonic.
    """
    tonic = str(key[0]).strip() or "C"
    mode = "minor" if str(key[1]).lower().startswith("m") and not str(key[1]).lower().startswith("maj") else "major"
    steps = _MINOR_STEPS if mode == "minor" else _MAJOR_STEPS
    tonic_midi = _tonic_midi(key)
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]
    if not lines:
        return ""
    syls = [max(1, count_syllables(ln)) for ln in lines]
    bar = bar_seconds(bpm)
    bars = max(2, int(round(max(float(dur_s), 1.0) / max(0.5, bar))))
    n_per_bar = 4 if sum(syls) <= 4 * bars else 8
    # Run #8 (chorus chunks 4/7, qc dur 30.5 s): a quarter grid sang all 4
    # lines in ~16 s and left ~14 s of silent slack - the model filled it with
    # english house ad-libs ("Hey yeah yeah baby") and a looped truncated
    # chorus. Densify chorus/hook sections to the eighth grid even when a
    # quarter grid would fit: more phonetic anchors per second, no silent
    # slack for hallucinated fills. Kill-switch: PLANNER_DENSE_CHORUS=0.
    if (n_per_bar == 4 and sum(syls) <= 8 * bars
            and os.environ.get("PLANNER_DENSE_CHORUS", "1") != "0"
            and _DENSE_RE.search(str(tag or ""))):
        n_per_bar = 8
    suffix = "" if n_per_bar == 4 else "/2"
    lift = _section_lift(tag)
    cot = melody_cot_on()
    deg_max = _DEG_MAX
    if cot and lift == 2:
        lift = _chorus_lift_degrees()
        deg_max = _DEG_MAX if lift == 2 else lift + 2
    alloc = _alloc_bars(syls, bars)
    out = [f"X:1", "M:4/4", "L:1/4", f"Q:1/4={int(round(max(30.0, bpm)))}",
           f"K:{tonic}{'' if mode == 'major' else 'm'}"]
    for li, (line, nbar) in enumerate(zip(lines, alloc)):
        last_line = li == len(lines) - 1
        end_deg = 0 if last_line else lift
        n = nbar * n_per_bar
        if cot:
            peak = 3 if lift >= 2 else 2
            degs = _cot_contour(n, lift, end_deg, peak)
            degs = [max(0, min(deg_max, d)) for d in degs]
            if last_line:
                degs[-1] = 0
        else:
            degs = _line_degrees(n, lift, end_deg)
        prefix = [""] * n
        close = [""] * n
        if cot:
            stressed = _note_stress(n, syls[li], stressed_syllables(line))
            for i in sorted(stressed):
                if n_per_bar == 8 and i % 2 == 0 and 0 < i < n - 1 and (i - 1) not in stressed:
                    degs[i - 1] = degs[i]  # anticipation by an eighth
                    prefix[i - 1] = _ACCENT
                elif i < n - 1:
                    prefix[i] = _ACCENT
            if n > syls[li] and n >= 4:
                a, b = n - 3, n - 2  # melisma before the cadence note
                prefix[a] = "(" + prefix[a]
                close[b] = ")"
        notes = [prefix[i] + _abc_note_name(_deg_to_midi(d, tonic_midi, steps)) + suffix + close[i]
                 for i, d in enumerate(degs)]
        if last_line:
            notes[-1] = _abc_note_name(_deg_to_midi(0, tonic_midi, steps)) + suffix
        for b in range(nbar):
            chunk_notes = notes[b * n_per_bar:(b + 1) * n_per_bar]
            while len(chunk_notes) < n_per_bar:
                chunk_notes.append(_abc_note_name(tonic_midi) + suffix)
            out.append("|" + " ".join(chunk_notes) + "|")
    return "\n".join(out) + "\n"


def smart_scores(sections, sec_durs, bpm, key):
    """Vocal ABC for every (tag, text) section of a song (Smart Score)."""
    out = list()
    for (tag, text), dur in zip(sections, sec_durs):
        try:
            out.append(build_vocal_score(tag, text, dur, bpm, key))
        except Exception:
            out.append("")
    return out
