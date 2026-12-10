# -*- coding: utf-8 -*-
"""
Этап 28.6 — «Золотая нить 2: привязка».

Корень провала биндинга в прогонах №2 и №3: в Супер-режиме с самогенерированным
минусом коды токенизируются ЗАНОВО для каждого куска (поток длиной ~30 c),
а в payload улетал ГЛОБАЛЬНЫЙ оффсет таймлайна (36 c, 70 c, 199 c...).
yue2-cpp получает просьбу привязаться за концом потока токенов и молча
отвечает пустым телом {} -> цепочка «2 попытки -> рестарт -> fallback без
токенов» на КАЖДОМ куске (лог 5fa29edf: куски 2-16 все `binding failed 3x`,
лог 0bea2878: первый кусок, чей оффсет вылез за длину своих кодов).

Доказательство по логам (коды/25 = секунды потока):
  прогон №2: куски 1-4 оффсеты 0/8/16/24 < ~34 c -> ref: True;
             кусок 5 оффсет 32 > 25 c (625 кодов) -> {}.
  прогон №3: кусок 1 оффсет 0 < 36 c -> ref: True;
             кусок 2 оффсет 36 > 34 c (850 кодов) -> {}, и далее все.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


# ------------------------------------------------------------- P0 fix ----

def test_binding_offset_is_relative_in_self_minus_branch():
    """В ветке самогенерированного минуса биндинг всегда от 0.0."""
    src = _read("studio.py")
    assert "bind_start = 0.0 if inst is not None else src_start" in src, \
        "биндинг к собственному минусу обязан начинаться от начала потока кодов (0.0)"
    assert '"source_start": bind_start' in src, \
        "в payload движка должен уходить относительный bind_start, а не глобальный src_start"
    assert '"source_start": src_start' not in src, \
        "глобальный оффсет больше не должен уходить в payload напрямую"


def test_sec_lens_still_accumulates_global_timeline():
    """Fix B (Этап 28.4) не откатываем: sec_lens копит полную длину куска."""
    src = _read("studio.py")
    assert "sec_lens.append(src_start + total_dur)" in src
    assert "sec_lens.append(src_start + window)" not in src


def test_external_minus_branch_keeps_accumulated_offset():
    """Ветка внешнего минуса легитимно биндится по накопленному оффсету:
    там один непрерывный поток кодов на весь трек."""
    src = _read("studio.py")
    assert "bind_start = 0.0 if inst is not None else src_start" in src
    # ext_codes-ветка продолжает использовать sec_lens[-1] как оффсет
    assert "off = sec_lens[-1]" in src


def test_binding_offset_math_run3():
    """Численная репетиция прогона №3: старый код вёл к отказу со 2-го куска,
    новый биндится от нуля всегда."""
    window = 8.0
    # (кусок, кодов, глобальная позиция)
    chunks = [(1, 900, 0.0), (2, 850, 36.0), (3, 850, 70.0), (7, 900, 199.0), (16, 625, 454.0)]
    for n, codes, global_pos in chunks:
        codes_s = codes / 25.0
        old_start, old_end = global_pos, global_pos + window
        new_start, new_end = 0.0, window
        # старый код: оффсет за концом потока -> движок отвечает {}
        if n > 1:
            assert old_end > codes_s, f"кусок {n}: старый оффсет должен был вылезти за коды"
        # новый код: окно биндинга всегда внутри потока кодов
        assert new_end <= codes_s + 0.5 or codes_s >= window, f"кусок {n}: новое окно должно быть валидным"
        assert new_start == 0.0


# ------------------------------------------------------- P1 diagnostics ----

def test_engine_hint_on_empty_fail_body():
    """Пустое тело {} от движка дополняется арифметикой биндинга."""
    src = _read("engines.py")
    assert "offset beyond the token stream is the usual cause" in src
    assert 'codes_s = n_tok / 25.0' in src
    assert '{hint}' in src, "подсказка должна попадать в текст RuntimeError"


def test_hint_math():
    """Подсказка срабатывает на данных прогона №3 (кусок 2)."""
    n_tok = 850
    codes_s = n_tok / 25.0
    ss, se = 36.0, 44.0
    assert ss > 0.5 and se > codes_s + 0.5, "окно 36-44 c при кодах 34 c должно помечаться как выход за поток"
    # и не срабатывает на здоровом биндинге (кусок 1)
    ss1, se1 = 0.0, 8.0
    assert not (ss1 > 0.5 or se1 > codes_s + 0.5)
