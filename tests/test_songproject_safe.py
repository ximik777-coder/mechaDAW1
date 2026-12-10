# -*- coding: utf-8 -*-
"""Этап 28.9 — emoji-титулы больше не ломают автосборку проекта.

Прогон №7 (лог 40d642b4): трек «... поехал 🏆» -> "[Project] auto-build
failed: [WinError 123]" — эмодзи и служебные символы Windows в компонентах
пути. Титул в библиотеке остаётся как есть; всё, что становится ПУТЬ,
проходит через songproject.safe_name.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import songproject


def test_safe_name_strips_emoji_and_illegal():
    assert songproject.safe_name("Ключ на старт поехал 🏆") == "Ключ на старт поехал _"
    for ch in '<>:"/\\|?*':
        assert ch not in songproject.safe_name(f"a{ch}b")
    assert songproject.safe_name("...") == "part"
    assert songproject.safe_name("") == "part"


def test_safe_name_keeps_normal_titles():
    assert songproject.safe_name("Меха-станция v2") == "Меха-станция v2"


def test_build_with_emoji_title(tmp_path):
    """Полная сборка проекта с эмодзи-титулом не падает (WinError 123)."""
    out = tmp_path / "output"
    out.mkdir()
    (out / "abc123.wav").write_bytes(b"RIFF")
    track = {"id": "abc123", "title": "поедем 🏆 дубль №1", "lyrics": "[Verse]\nтест",
             "style": "rock", "url": "abc123.wav", "chunks": [], "version": 0}
    pdir = songproject.build(track, str(out))
    assert os.path.isdir(pdir)
    assert os.path.isfile(os.path.join(pdir, "project.json"))
