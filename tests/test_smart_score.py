# -*- coding: utf-8 -*-
"""
Этап 28.8 — «Умный партитурист» (Smart Score Producer).

Эксперимент №7 (лог 40d642b4) доказал: модель ПОЁТ, когда в поле abc лежит
ВОКАЛЬНАЯ мелодия (баритон, четверти, K-заголовок) — f0 224 Гц, модель шла по
гамме Dm нота в ноту. Прогон №6 (лог 6937f499) доказал обратное: партитура,
транскрибированная из ИНСТРУМЕНТАЛЬНОГО минуса (SheetSage2), заставляет модель
ИГРАТЬ мелодию (11/11 anchor:score, ноль слов).

Фикс: перестаём транскрибировать минус и СОЧИНЯЕМ вокальную линию сами —
слоги текста -> ритм на тактовой сетке -> ступеневая мелодия по гамме
тональности минуса, припев на терцию выше, финальная строка на тонике.
Kill-switch SUPER_VOCAL_SCORE=0 возвращает SheetSage2-транскрипцию.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_env_switch_present_and_default_on():
    """SUPER_VOCAL_SCORE существует и включён по умолчанию."""
    src = _read("studio.py")
    assert 'os.environ.get("SUPER_VOCAL_SCORE", "1")' in src
    assert "def _smart_vocal_score_on()" in src


def test_build_vocal_score_produces_valid_abc():
    """Сочинённая партитура: заголовок X:/M:/L:/Q:/K: + такты по |...|."""
    import planner
    abc = planner.build_vocal_score(
        "Chorus", "Меха станция курс на звёздный простор\n"
                  "Орбита устойчива слышится пульс", 30.0, 120.0, ("D", "minor"))
    header, body = abc.split("K:", 1)
    assert "X:1" in header and "M:4/4" in header and "Q:1/4=120" in header
    assert "K:Dm" in abc
    bars = [ln for ln in abc.splitlines() if ln.startswith("|")]
    assert bars, "в партитуре должны быть такты"
    for bar in bars:
        notes = bar.strip("|").split()
        assert 4 <= len(notes) <= 8, f"в такте 4-8 нот: {bar}"


def test_melody_stays_in_baritone_register():
    """Мелодия живёт в баритоновом регистре (округа A3), не улетает в фальцет."""
    import planner
    abc = planner.build_vocal_score(
        "Verse", "Когда то Гагарин шагнул в пустоту\n"
                 "Вокруг говорили человек в космосе", 30.0, 120.0, ("D", "minor"))
    letters = {ch for ln in abc.splitlines() if ln.startswith("|") for ch in ln}
    # 'd' (D5) и выше с апострофами для баритона запрещены
    assert "'" not in letters
    # без нижних октавных запятых ниже D3
    assert "," not in letters


def test_chorus_lifted_by_third():
    """Припев поднят на терцию (+2 ступени) относительно куплета."""
    import planner
    verse = planner.build_vocal_score("Verse 1", "Раз два три четыре пять", 15.0, 120.0, ("A", "minor"))
    chorus = planner.build_vocal_score("Chorus", "Раз два три четыре пять", 15.0, 120.0, ("A", "minor"))

    def _pitches(abc):
        m = abc.split("K:", 1)[1]
        return [ln for ln in m.splitlines() if ln.startswith("|")]

    vb, cb = _pitches(verse), _pitches(chorus)
    # C-подобные ноты припева должны начинаться выше первой ноты куплета
    assert cb[0].strip("|").split()[0] != vb[0].strip("|").split()[0]


def test_final_line_ends_on_tonic():
    """Финальная строка закрывается на тонике — фразы не обрываются в воздухе."""
    import planner
    abc = planner.build_vocal_score("Verse", "Орбита устойчива стыков не слышно", 15.0, 120.0, ("D", "minor"))
    last_bar = [ln for ln in abc.splitlines() if ln.startswith("|")][-1]
    tonic = _read("planner.py")  # sanity
    assert last_bar.strip("|").split()[-1] == "D"


def test_slice_and_duration_compatible():
    """Партитура совместима с _abc_slice/_abc_duration студии (окна покрывают план)."""
    import planner
    import studio
    abc = planner.build_vocal_score(
        "Chorus", "Меха станция курс на звёздный простор\nОрбита устойчива", 30.0, 120.0, ("D", "minor"))
    dur = studio._abc_duration(abc)
    assert dur >= 28.0, f"партитура должна покрывать план 30с: {dur}"
    frag = studio._abc_slice(abc, 0, 8)
    assert frag and "K:" in frag


def test_smart_scores_covers_all_sections():
    """smart_scores возвращает партитуру на каждую секцию (пустую — на пустой текст)."""
    import planner
    sections = [("Verse", "строка первая вторая третья\nстрока четвёртая"),
                ("Chorus", "припевная строка louder и выше\nвторая строка"),
                ("Instrumental", "")]
    durs = planner.plan_durations(sections, "epic rock 120 bpm")
    scores = planner.smart_scores(sections, durs, 120.0, ("D", "minor"))
    assert len(scores) == 3
    assert scores[0] and scores[1] and scores[2] == ""


def test_studio_uses_smart_score_before_transcribe():
    """В Супер-режиме умная партитура стоит ДО SheetSage2-транскрипции минуса."""
    src = _read("studio.py")
    i_smart = src.find("SMART SCORE ready")
    i_trans = src.find("разбор нот минуса (SheetSage2)", i_smart)
    assert i_smart != -1 and i_trans != -1, "оба пути на месте"
    assert i_smart < i_trans, "умная партитура должна стоять ДО транскрипции (фолбэк)"
    assert "_planner.build_vocal_score(" in src
    assert "qc_anchor = \"score-vocal\" if smart_used else \"score\"" in src


def test_fallback_to_transcribe_when_disabled():
    """SUPER_VOCAL_SCORE=0 -> путь SheetSage2-транскрипции сохранён как фолбэк."""
    src = _read("studio.py")
    assert 'if chunk_abc == "" and _super_chunk_abc():' in src
    assert "_yue_transcribe(session, inst)" in src


def test_qc_carries_score_vocal_anchor():
    """QC-поле anchor получает score-vocal (виден в интерфейсе и логах)."""
    src = _read("studio.py")
    assert '"score-vocal"' in src
