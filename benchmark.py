"""benchmark.py - Benchmark Manager (roadmap #7).

Engine operations (synth / minus / tokenize) are timed in studio.py and
appended as JSONL events to logs/benchmark_events.jsonl. This module turns
the event log + track library into a benchmark report:

    {"at", "profile", "vram_peak", "ops": {kind: {count, avg_s, max_s, total_s}},
     "by_profile": {profile: {...}}, "qc": {chunks, bound, fallbacks, ...}}

Reports are saved to logs/benchmark_<timestamp>.json.
"""

import json
import os
import time
from collections import defaultdict

EVENTS_FILE = "benchmark_events.jsonl"


def record_event(logs_dir, kind, dur_s, profile="", extra=None):
    """Append one timed operation to the JSONL event log (never raises)."""
    try:
        os.makedirs(logs_dir, exist_ok=True)
        ev = {"kind": kind, "dur_s": round(float(dur_s), 2),
              "profile": profile or "", "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        if extra:
            ev.update(extra)
        with open(os.path.join(logs_dir, EVENTS_FILE), "a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    except Exception:
        pass


def load_events(logs_dir):
    try:
        with open(os.path.join(logs_dir, EVENTS_FILE), encoding="utf-8") as f:
            rows = []
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    continue
            return rows
    except Exception:
        return []


def _agg(durations):
    if not durations:
        return {"count": 0, "avg_s": 0.0, "max_s": 0.0, "total_s": 0.0}
    return {"count": len(durations), "avg_s": round(sum(durations) / len(durations), 2),
            "max_s": round(max(durations), 2), "total_s": round(sum(durations), 1)}


def summarize(events, tracks=None, vram_peak=None, profile="", at=None):
    """Aggregate events (+ optional track QC stats) into a benchmark report."""
    ops = defaultdict(list)
    by_profile = defaultdict(list)
    for ev in events:
        dur = ev.get("dur_s")
        if not isinstance(dur, (int, float)) or dur < 0:
            continue
        ops[ev.get("kind", "?")].append(float(dur))
        by_profile[ev.get("profile", "")].append(float(dur))
    report = {
        "at": at or time.strftime("%Y-%m-%d %H:%M:%S"),
        "profile": profile or "",
        "vram_peak": vram_peak or {},
        "ops": {k: _agg(v) for k, v in sorted(ops.items())},
        "by_profile": {k: _agg(v) for k, v in sorted(by_profile.items()) if k},
    }
    qc = {"tracks": 0, "chunks": 0, "bound": 0, "fallbacks": 0,
          "retries": 0, "stutters": 0, "audio_s": 0.0}
    for t in tracks or []:
        qc["tracks"] += 1
        qc["audio_s"] += float(t.get("duration") or 0)
        for q in t.get("qc") or []:
            qc["chunks"] += 1
            if q.get("ref"):
                qc["bound"] += 1
            else:
                qc["fallbacks"] += 1
            if q.get("retry"):
                qc["retries"] += 1
            if q.get("stutter"):
                qc["stutters"] += 1
    chunks = qc["chunks"]
    qc["ref_rate"] = round(qc["bound"] / chunks, 2) if chunks else None
    qc["audio_s"] = round(qc["audio_s"], 1)
    report["qc"] = qc
    return report


def save_report(logs_dir, report):
    """Write logs/benchmark_<YYYYmmdd-HHMMSS>.json; returns path or ''. """
    try:
        os.makedirs(logs_dir, exist_ok=True)
        path = os.path.join(logs_dir, f"benchmark_{time.strftime('%Y%m%d-%H%M%S')}.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        return path
    except Exception:
        return ""


def format_report(r):
    lines = [f"Бенчмарк {r.get('at', '')} (профиль: {r.get('profile') or '-'})"]
    vp = r.get("vram_peak") or {}
    if vp.get("peak_mi"):
        lines.append(f"Пик VRAM: {vp['peak_mi']:.0f} MiB @ {vp.get('at', '-')}")
    for kind, a in (r.get("ops") or {}).items():
        lines.append(f"{kind}: {a['count']}x, avg {a['avg_s']}s, max {a['max_s']}s, всего {a['total_s']}s")
    for prof, a in (r.get("by_profile") or {}).items():
        lines.append(f"  профиль {prof}: {a['count']}x, avg {a['avg_s']}s")
    qc = r.get("qc") or {}
    lines.append(f"Треки: {qc.get('tracks', 0)}, куски: {qc.get('chunks', 0)}, "
                 f"привязок: {qc.get('bound', 0)}, fallback: {qc.get('fallbacks', 0)}"
                 + (f" (ref-rate {qc['ref_rate']:.0%})" if qc.get("ref_rate") is not None else ""))
    lines.append(f"Повторов: {qc.get('retries', 0)}, стуттеров: {qc.get('stutters', 0)}, "
                 f"аудио всего: {qc.get('audio_s', 0)}s")
    return "\n".join(lines)
