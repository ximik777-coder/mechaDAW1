# -*- coding: utf-8 -*-
"""
Этап 28.4 — «Контрольный прогон №3»: три фикса из сводного аудита 8 ИИ.

Fix A (P0): StudioPoller._loop затирал состояние движков None на 5 из 6 тиков
            -> статус-бар мигал «движок упал/не запущен» каждые 2.5 с.
Fix B (P0): в Супер-режиме timeline привязки (sec_lens) двигался только на
            window (8 c) вместо полной длины куска (window + voc_dur ~ 23-25 c)
            -> позиция привязки уползала на ~15-17 с за кусок, на 5-м куске
            binding failed (лог 0bea2878 прогона №2).
Fix C (P1): /api/generate не имел замка: двойной клик = две параллельные
            задачи = CUDA OOM на 8 ГБ VRAM. Теперь 409.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "desktop"))

import bridge  # noqa: E402
import studio  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


# ---------------------------------------------------------------- Fix B ----

def _read_studio_src():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "studio.py"), encoding="utf-8") as f:
        return f.read()


def test_sec_lens_advances_by_full_chunk_span():
    """Timeline привязки должен двигаться на window + voc_dur, а не на window."""
    src = _read_studio_src()
    assert "sec_lens.append(src_start + total_dur)" in src, \
        "codes-ветка Супер-режима обязана двигать timeline на полную длину куска"
    assert "sec_lens.append(src_start + window)" not in src, \
        "старый дрейфующий вариант (только window) не должен остаться"


def test_binding_drift_math_documented():
    """Численная проверка масштаба дрейфа, который чинит Fix B.

    window=8 c, voc_dur=17 c -> кусок реально занимает 25 c таймлайна.
    Старый код двигал привязку на 8 c: к 5-му куску позиция уползала на 68 с.
    Новый код накапливает полные 25 c за кусок — дрейф нулевой.
    """
    window, voc = 8.0, 17.0
    total = window + voc
    old_pos, new_pos, real_pos = 0.0, 0.0, 0.0
    for _ in range(5):
        old_pos += window
        new_pos += total
        real_pos += total
    assert abs(new_pos - real_pos) < 1e-9, "новая формула не должна дрейфовать"
    assert old_pos < real_pos - 50.0, "старая формула должна уползать минимум на ~50 c за 5 кусков"
    # и позиция привязки всегда остаётся внутри реального минуса
    assert new_pos == real_pos


def test_binding_debug_log_present():
    """Прогон №3 должен оставить в логе строку привязки по каждому куску.

    Этап 28.6: в строке показывается относительный оффсет биндинга (bind_start)
    и глобальная позиция (src_start) - см. tests/test_binding_offset.py.
    """
    src = _read_studio_src()
    assert 'binding {bind_start:.1f}-{src_end:.1f}s' in src
    assert "global pos {src_start:.1f}s" in src
    assert "next chunk at" in src


# ---------------------------------------------------------------- Fix A ----

class _FakeClient:
    """tracks/sysload всегда ОК; engines управляется сценарием."""

    def __init__(self, engines_fn):
        self._fn = engines_fn

    def tracks(self):
        return [], []

    def sysload(self):
        return {}

    def engines(self):
        return self._fn()


def _poller(engines_fn):
    return bridge.StudioPoller(_FakeClient(engines_fn), interval=1.0)


def test_poller_engines_sticky_across_non_refresh_ticks():
    """Тики без опроса движков (5 из 6) несут последнее известное состояние."""
    calls = []

    def engines():
        calls.append(1)
        return {"engines": [{"healthy": True, "alive": True}]}

    p = _poller(engines)
    d, last_eng, fails = p._tick(0, None, 0)          # тик 1: опрос движков
    assert last_eng is not None and fails == 0
    d, last_eng, fails = p._tick(1, last_eng, fails)  # тик 2: без опроса
    assert d["engines"] is not None, "engines не должен сбрасываться в None между опросами"
    d, last_eng, fails = p._tick(5, last_eng, fails)  # тик 6: снова без опроса
    assert d["engines"] is not None
    assert len(calls) == 1, "на промежуточных тиках движки опрашиваться не должны"


def test_poller_engines_survives_single_failed_poll():
    """Один неудачный опрос движков (~сетевой чих) не роняет статус."""
    calls = []

    def engines():
        calls.append(1)
        if len(calls) == 1:
            return {"engines": [{"healthy": True, "alive": True}]}
        raise RuntimeError("transient hiccup")

    p = _poller(engines)
    d, last_eng, fails = p._tick(0, None, 0)
    assert last_eng is not None
    d, last_eng, fails = p._tick(6, last_eng, fails)  # первый провал
    assert d["engines"] is not None, "после одного провала статус держится"
    assert fails == 1
    d, last_eng, fails = p._tick(12, last_eng, fails)  # второй провал подряд
    assert d["engines"] is None, "два провала подряд (~30 c) = движок реально недоступен"


def test_poller_engines_recovers_after_failure():
    """После восстановления движка статус снова обновляется."""
    calls = []

    def engines():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("down")
        return {"engines": [{"healthy": True, "alive": True}]}

    p = _poller(engines)
    _, last_eng, fails = p._tick(0, None, 0)   # ok
    _, last_eng, fails = p._tick(6, last_eng, fails)   # fail (sticky)
    _, last_eng, fails = p._tick(12, last_eng, fails)  # ok снова
    assert last_eng is not None and fails == 0


# ---------------------------------------------------------------- Fix C ----

def test_generate_lock_returns_409_while_job_running():
    """Активная задача (без failed_at) -> второй /api/generate = 409."""
    fake = {"id": "zomb001", "yue_id": "", "title": "Тест-задача",
            "style": "", "stage": "Кусок 1/8", "started": 0.0}
    studio.ACTIVE_JOBS[fake["id"]] = fake
    try:
        with TestClient(studio.app) as client:
            r = client.post("/api/generate", json={"title": "Второй"})
            assert r.status_code == 409, r.text
            assert "Уже идёт генерация" in r.json()["detail"]
    finally:
        studio.ACTIVE_JOBS.pop(fake["id"], None)


def test_generate_lock_ignores_failed_and_dead_jobs():
    """Упавшие задачи висят в ACTIVE_JOBS только для UI — они не блокируют."""
    failed = {"id": "dead0001", "yue_id": "", "title": "Упавшая",
              "stage": "Ошибка: test", "started": 0.0, "failed_at": 1.0, "dead": True}
    zombie = {"id": "dead0002", "yue_id": "", "title": "Зомби",
              "stage": "Прервано", "started": 0.0, "failed_at": 1.0}
    studio.ACTIVE_JOBS[failed["id"]] = failed
    studio.ACTIVE_JOBS[zombie["id"]] = zombie
    created = []

    async def _noop(*a, **k):
        return None

    orig_run = studio._run_job
    orig_task = asyncio.create_task
    studio._run_job = _noop
    asyncio.create_task = (lambda coro, **k: (coro.close(), created.append(1))[1])
    try:
        with TestClient(studio.app) as client:
            r = client.post("/api/generate", json={"title": "Новая задача"})
            assert r.status_code == 200, r.text
            assert r.json().get("job_id")
            assert created, "задача должна быть запущена, когда нет активных"
    finally:
        asyncio.create_task = orig_task
        studio._run_job = orig_run
        studio.ACTIVE_JOBS.pop(failed["id"], None)
        studio.ACTIVE_JOBS.pop(zombie["id"], None)
        # подчистить задачу, созданную тестом
        for jid in [j for j in list(studio.ACTIVE_JOBS) if isinstance(j, str)]:
            pass  # _noop ничего не добавляет, активных задач нет
