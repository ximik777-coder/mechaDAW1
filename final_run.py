#!/usr/bin/env python3
"""Final full-run checker for Suno Local Studio (Stage 5).

Turns the agreed acceptance targets into an automatic verdict:

  1. 8+ chunks generated, every chunk bound to the backing track (ref: True)
  2. song length 4-8 minutes
  3. no fallback chunks (binding survived the whole run)
  4. no stutter flags from the QC detector
  5. all chunk files exist on disk

Usage:
  python final_run.py --list            quick status of every track
  python final_run.py --report          verdict for the newest track
  python final_run.py --report <id>     verdict for a specific track id
"""

import argparse
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "output")
DB = os.path.join(OUT, "tracks.json")

MIN_CHUNKS = 8
MIN_DUR, MAX_DUR = 240, 480

HINTS = {
    "chunks": "Текст коротковат для 8 секций - добавь куплет/бридж или режь длинные секции.",
    "ref": "Привязка отвалилась. Проверь токенайзер + MERT в models/ (README, Супер-режим) и лог [Super] - "
           "движок мог 'выдохнуться': уменьши ENGINE_BREATHER_EVERY_N (напр. 3).",
    "dur": "Длительность вне 4-8 минут: Song Planner считает по слогам - длинный текст = длиннее песня.",
    "fallback": "Есть fallback-куски (без привязки). Движку нужен передых: ENGINE_BREATHER_EVERY_N=3 "
                "или кнопка '🔄 Движок' между прогонами.",
    "stutter": "Движок 'заикается' на куске(ах) - перегенерируй только их: двойной клик по QC-строке (repaint).",
    "files": "Файлы кусков отсутствуют в output/ - не удалял вручную?",
}


def load_tracks():
    try:
        import store
        data = store.load(os.path.join(OUT, "tracks.db"), DB, migrate=False)
        if data:
            return data
    except Exception:
        pass
    for path in (DB, DB + ".bak"):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, list):
                    return data
            except Exception:
                continue
    return []


def _chunk_real_dur(track, url):
    f = os.path.join(OUT, os.path.basename(url or ""))
    try:
        import soundfile as sf
        return float(sf.info(f).duration)
    except Exception:
        return None


def build_report(track, file_check=True):
    """Pure verdict builder (unit-tested): rows + criteria for one track."""
    qc = track.get("qc") or []
    chunks_meta = {c.get("chunk"): c for c in (track.get("chunks") or []) if c.get("chunk") is not None}
    rows = list()
    for q in qc:
        n = q.get("chunk")
        meta = chunks_meta.get(n, {})
        real = _chunk_real_dur(track, meta.get("url")) if file_check else None
        f_ok = True
        if file_check and meta.get("url"):
            f_ok = os.path.exists(os.path.join(OUT, os.path.basename(meta["url"])))
        rows.append({
            "chunk": n,
            "tag": q.get("tag", meta.get("tag", "")),
            "dur": real if real is not None else float(q.get("dur") or 0.0),
            "ref": bool(q.get("ref")),
            "why": q.get("why", "ok"),
            "stutter": q.get("stutter") or [],
            "file_ok": f_ok,
        })
    total = float(track.get("duration") or 0.0) or sum(r["dur"] for r in rows)
    stut = [r["chunk"] for r in rows if r["stutter"]]
    fback = [r["chunk"] for r in rows if r["why"].startswith("fallback")]
    refs = [r["chunk"] for r in rows if not r["ref"]]
    files_bad = [r["chunk"] for r in rows if not r["file_ok"]]
    criteria = [
        (len(rows) >= MIN_CHUNKS, "chunks",
         f"кусков: {len(rows)} (цель ≥ {MIN_CHUNKS})"),
        (bool(rows) and not refs, "ref",
         f"привязка: {len(rows) - len(refs)}/{len(rows)} ref:True"
         + (f", отвалились куски {refs}" if refs else "")),
        (MIN_DUR <= total <= MAX_DUR, "dur",
         f"длительность: {int(total // 60)}:{int(total % 60):02d} (цель 4-8 мин)"),
        (not fback, "fallback",
         "fallback-кусков нет" if not fback else f"fallback на кусках {fback}"),
        (not stut, "stutter",
         "статтеров нет" if not stut else f"статтер на кусках {stut}"),
        (not files_bad, "files",
         "файлы кусков на месте" if not files_bad else f"нет файлов кусков {files_bad}"),
    ]
    return {
        "id": track.get("id"),
        "title": track.get("title", ""),
        "rows": rows,
        "criteria": [{"ok": ok, "key": key, "text": text} for ok, key, text in criteria],
        "passed": all(ok for ok, _, _ in criteria),
    }


def print_report(rep):
    print(f"\n=== Вердикт: «{rep['title']}» ({rep['id']}) ===")
    if not rep["rows"]:
        print("У трека нет QC-кусков - это не супер-прогон (report работает для Супер-режима).")
        return
    print(f"{'Кусок':<6}{'Секция':<22}{'Длит.':>7}  {'Привязка':<10}{'Статтер':<9}Примечание")
    for r in rep["rows"]:
        ref = "ref: True 🟢" if r["ref"] else "fallback 🔴"
        st = ",".join(f"{t:.0f}s" for t in r["stutter"]) if r["stutter"] else "-"
        extra = r["why"] if r["why"] != "ok" else ""
        print(f"{r['chunk']:<6}{r['tag'][:20]:<22}{r['dur']:>6.1f}s  {ref:<10}{st:<9}{extra}")
    print("-" * 70)
    for c in rep["criteria"]:
        print(f"  {'✅' if c['ok'] else '❌'} {c['text']}")
    if rep["passed"]:
        print("\n🏆 ЦЕЛЬ ДОСТИГНУТА: полный прогон чистый. Можно наносить на страницу v2.0!")
    else:
        print("\n⚠️ До цели не дотянули:")
        for c in rep["criteria"]:
            if not c["ok"]:
                print(f"   - {HINTS.get(c['key'], '')}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Final full-run verdict (Stage 5)")
    ap.add_argument("--report", nargs="?", const="__newest__", metavar="TRACK_ID",
                    help="verdict for the newest (or given) track")
    ap.add_argument("--list", action="store_true", help="quick status of all tracks")
    a = ap.parse_args(argv)

    if not a.report and not a.list:
        ap.print_help()
        return 1
    tracks = load_tracks()
    if not tracks:
        print("Библиотека пуста (output/tracks.json не найден) - сначала сделай прогон.")
        return 1

    if a.list:
        print(f"{'id':<12}{'кусков':>7}{'ref':>6}{'длит.':>9}  название")
        for t in tracks:
            qc = t.get("qc") or []
            refs = sum(1 for q in qc if q.get("ref"))
            d = int(t.get("duration") or 0)
            print(f"{t.get('id', ''):<12}{len(qc):>7}{refs:>6}{d // 60:>7}:{d % 60:02d}  {t.get('title', '')}")
        return 0

    tid = a.report
    t = next((x for x in tracks if x.get("id") == tid), None) \
        if tid != "__newest__" else (tracks[0] if tracks else None)
    if not t:
        print(f"Трек {tid} не найден. Список: python final_run.py --list")
        return 1
    print_report(build_report(t))
    return 0 if build_report(t)["passed"] else 2


if __name__ == "__main__":
    sys.exit(main())
