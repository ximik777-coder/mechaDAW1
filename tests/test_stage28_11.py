"""Stage 28.11: fixes for the four defects of run #8 (log 144bbf61).

(a) vocal tail reserve (Verse 1 amputated at 01:11 "Гра...");
(b) is a prompt fix (style field), not code;
(c) dense chorus syllable grid (english ad-libs in the free slack);
(d) per-seam LUFS match logging (silent glue).
"""
import io
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _dur_tokens(bar):
    """Note tokens of a bar with Melody-CoT slurs ( ) and !x! decorations
    stripped - the grid contract is about durations, not ornaments."""
    import re
    return [re.sub(r"!+[^!]*!|[()]", "", n) for n in bar.strip("|").split()]


def _read(name):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(here, name), "r", encoding="utf-8") as f:
        return f.read()


# --- (c) dense chorus grid -------------------------------------------------

def test_chorus_gets_dense_eighth_grid():
    """Chorus with slack (quarters would fit) is densified to eighth notes."""
    import planner
    abc = planner.build_vocal_score(
        "Chorus", "Меха станция курс на свет\nСквозь ночь и пустоту в ответ",
        30.0, 120.0, ("D", "minor"))
    bars = [ln for ln in abc.splitlines() if ln.startswith("|")]
    assert bars
    for bar in bars:
        notes = _dur_tokens(bar)
        assert len(notes) == 8, f"chorus bar must hold 8 eighth notes: {bar}"
        assert all(n.endswith("/2") for n in notes), bar


def test_verse_keeps_quarter_grid():
    """Verses keep the experiment #7 quarter-note arch (no densification)."""
    import planner
    abc = planner.build_vocal_score(
        "Verse 1", "Меха станция курс на свет\nСквозь ночь и пустоту в ответ",
        30.0, 120.0, ("D", "minor"))
    bars = [ln for ln in abc.splitlines() if ln.startswith("|")]
    assert bars
    for bar in bars:
        notes = _dur_tokens(bar)
        assert len(notes) == 4, f"verse bar must hold 4 quarter notes: {bar}"
        assert all(not n.endswith("/2") for n in notes), bar


def test_outro_not_densified():
    """Outro keeps its recitative pacing - _DENSE_RE covers choruses only."""
    import planner
    abc = planner.build_vocal_score(
        "Outro", "Орбита устойчива стыков не слышно\nЗемля на проводе",
        30.0, 120.0, ("D", "minor"))
    bars = [ln for ln in abc.splitlines() if ln.startswith("|")]
    assert bars
    for bar in bars:
        assert len(bar.strip("|").split()) == 4, bar


def test_dense_chorus_kill_switch(monkeypatch):
    """PLANNER_DENSE_CHORUS=0 restores the pure quarter grid for choruses."""
    import planner
    monkeypatch.setenv("PLANNER_DENSE_CHORUS", "0")
    abc = planner.build_vocal_score(
        "Chorus", "Меха станция курс на свет\nСквозь ночь и пустоту в ответ",
        30.0, 120.0, ("D", "minor"))
    bars = [ln for ln in abc.splitlines() if ln.startswith("|")]
    assert bars
    for bar in bars:
        assert len(bar.strip("|").split()) == 4, bar


# --- (a) vocal tail reserve ------------------------------------------------

def test_studio_tail_reserve_contract():
    """studio.py extends the vocal request by SUPER_TAIL_RESERVE past the
    timeline advance (self-generated minus only) - run #8 chunk 2 fix."""
    src = _read("studio.py")
    assert "SUPER_TAIL_RESERVE" in src
    assert "vp_dur" in src
    assert '"duration": vp_dur' in src
    assert "_tail if inst is not None else 0.0" in src
    # timeline must NOT drift: sec_lens still advances by total_dur
    assert "sec_lens.append(src_start + total_dur)" in src


# --- (d) LUFS seam match + log ---------------------------------------------

def test_match_seam_loudness_raises_quiet_neighbor_and_logs(capsys):
    """match_seam_loudness boosts a quiet chunk head toward the loud tail and
    now prints the applied gain (run #8 defect (d): silent glue)."""
    import audioops
    sr = 22050
    t = np.arange(int(3.0 * sr)) / sr
    loud = 0.5 * np.sin(2 * np.pi * 220.0 * t)[:, None] * np.ones((1, 2))
    quiet = 0.05 * np.sin(2 * np.pi * 220.0 * t)[:, None] * np.ones((1, 2))
    out = audioops.match_seam_loudness(loud, quiet, sr)
    head_lufs_before = audioops.lufs(quiet[: int(2.0 * sr)], sr)
    head_lufs_after = audioops.lufs(out[: int(2.0 * sr)], sr)
    # 20 dB difference -> gain clipped to the default max_gain_db=2.0 cap
    assert head_lufs_after > head_lufs_before + 1.0
    log = capsys.readouterr().out
    assert "seam loudness match" in log, "LUFS match must be observable in the log"
    assert "dB" in log


def test_match_seam_loudness_quiet_change_not_logged(capsys):
    """Tiny (<0.05 dB) difference: no gain, no log spam."""
    import audioops
    sr = 22050
    t = np.arange(int(3.0 * sr)) / sr
    a = 0.5 * np.sin(2 * np.pi * 220.0 * t)[:, None] * np.ones((1, 2))
    out = audioops.match_seam_loudness(a, a.copy(), sr)
    assert out is not None
    assert "seam loudness match" not in capsys.readouterr().out
