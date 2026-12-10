# -*- coding: utf-8 -*-
"""
Этап 28.7 — «Поючий якорь»: партитура вместо токенов в Супер-режиме.

Прогон №4 (лог d83a3ae4): движок ПРИНЯЛ все 16 биндингов (ref: True), но не
спел ни одного куплета — каждый кусок стал клоном «начала песни». Сравнение
payload'ов поле-за-полем показало:

  abc-путь (Кенниживи, ПОЁТ):  {"style", "lyrics", "abc": <партитура>, "cot": "full", ...} — source_tokens НЕТ вовсе;
  super-путь (МОЛЧИТ):         {"style", "lyrics", "cot": "full", "source_tokens": <коды минуса>, ...}

Единственный путь, доказанно поющий текст — передача партитуры в поле "abc".
Фикс: в Супер-режиме минус каждого куска транскрибируется в ABC (SheetSage2,
тот же механизм, что в Гибриде) и передаётся вокалу как якорь. Токенный
биндинг остаётся фолбэком (транскрипция не удалась / SUPER_CHUNK_ABC=0).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def test_env_switch_present_and_default_on():
    """SUPER_CHUNK_ABC существует и включён по умолчанию."""
    src = _read("studio.py")
    assert 'os.environ.get("SUPER_CHUNK_ABC", "1")' in src
    assert "def _super_chunk_abc()" in src


def test_abc_passed_in_vocal_payload():
    """Якорь партитурой уходит в payload вокала."""
    src = _read("studio.py")
    assert 'vp["abc"] = chunk_abc' in src, "партитура куска должна передаваться в поле abc"
    assert "score anchor ready" in src, "лог должен фиксировать готовность партитуры"


def test_abc_excludes_token_binding():
    """Партитура и токенный биндинг взаимоисключающие (elif)."""
    src = _read("studio.py")
    abc_pos = src.index('vp["abc"] = chunk_abc')
    tok_pos = src.index('vp.update({"source_tokens": codes')
    between = src[abc_pos:tok_pos]
    assert "elif codes:" in between, "между abc-якорем и токенным биндингом обязан стоять elif"


def test_transcribe_before_tokenize_with_fallback():
    """Сначала транскрипция; при неудаче — токенизация как раньше."""
    src = _read("studio.py")
    tr_pos = src.index("await _yue_transcribe(session, inst)")
    tk_pos = src.index("codes = await _yue_tokenize(session, inst)")
    # _yue_tokenize вызывается минимум дважды в файле; в super-ветке — после transcribe
    assert tr_pos < tk_pos
    assert "token binding fallback" in src


def test_key_injection_from_minus():
    """K-заголовок партитуры приводится к тональности минуса (как в cover mode)."""
    src = _read("studio.py")
    assert "_keydetect.abc_ensure_key(chunk_abc" in src


def test_cover_mode_duration_parity():
    """Длительность abc-куска = sec_dur + 2.5 — как в cover mode (w_dur + 2.5)."""
    src = _read("studio.py")
    assert 'vp["duration"] = round(sec_dur + 2.5, 2)' in src


def test_qc_anchor_field():
    """qc различает якоря: score / tokens / none; ref учитывает партитуру."""
    src = _read("studio.py")
    assert '"anchor": qc_anchor' in src
    assert '"ref": bool(chunk_abc or codes)' in src
    assert 'qc_anchor = "score-vocal" if smart_used else "score"' in src
    assert 'qc_anchor = "tokens"' in src
    assert 'qc_anchor = "none"' in src


def test_timeline_math_untouched():
    """Fix B (28.4) и относительный оффсет (28.6) не тронуты."""
    src = _read("studio.py")
    assert "sec_lens.append(src_start + total_dur)" in src
    assert "bind_start = 0.0 if inst is not None else src_start" in src
    assert '"source_start": bind_start' in src
