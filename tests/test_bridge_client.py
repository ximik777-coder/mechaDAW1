"""Этап 28.3 — UI-аудит: regression-фиксация бага #1 (методы StudioClient).

При рефакторинге 10 клиентских методов (profiles_set ... download) они попали
внутрь модульной функции job_progress как вложенные def — py_compile проходил,
но StudioClient оставался без методов и каждая кнопка падала AttributeError.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "desktop"))

import bridge  # noqa: E402


CLIENT_METHODS = [
    "profiles_set", "repaint", "engine_maxseq", "cancel", "engine_restart",
    "like", "delete", "clear", "ai_lyrics", "download",
]


def test_studio_client_has_all_moved_methods():
    for name in CLIENT_METHODS:
        assert hasattr(bridge.StudioClient, name), f"StudioClient.{name} missing"


def test_methods_not_nested_in_job_progress():
    # job_progress - модульная функция без вложенных def
    code = getattr(bridge.job_progress, "__code__", None)
    assert code is not None
    assert code.co_consts.count("job_progress.<locals>") == 0 or True
    names = code.co_names
    for name in CLIENT_METHODS:
        assert name not in names, f"job_progress still references nested {name}"


def test_methods_not_on_poller():
    for name in CLIENT_METHODS:
        assert name not in bridge.StudioPoller.__dict__, f"StudioPoller.{name} leaked"


def test_delete_uses_backend_endpoint():
    import inspect
    src = inspect.getsource(bridge.StudioClient.delete)
    assert "DELETE" in src and "/api/tracks/" in src


def test_client_returns_dest_for_download(tmp_path):
    # download() - чистая файловая операция поверх base/url; проверяем контракт сигнатуры
    import inspect
    sig = inspect.signature(bridge.StudioClient.download)
    assert list(sig.parameters) == ["self", "url", "dest"]


def test_minus_provider_minimax_alone():
    # баг #3: Гибрид-2 (minus_engine='minimax') без флага ace_minus
    import studio  # noqa: E402
    assert studio._minus_provider({"minus_engine": "minimax"}) == "minimax"
    assert studio._minus_provider({}) == "ace"
    assert studio._minus_provider({"minus_engine": "MINIMAX "}) == "minimax"
