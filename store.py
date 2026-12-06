"""SQLite-backed track library (roadmap #6).

Source of truth: output/tracks.db (WAL, atomic transactions, corrupt rows are
skipped instead of nuking the library). The legacy tracks.json is imported once
and renamed to .migrated; JSON stays available as an export format only.
"""

import json
import os
import sqlite3

_SCHEMA = """CREATE TABLE IF NOT EXISTS tracks (
    ord INTEGER PRIMARY KEY,
    id TEXT NOT NULL,
    data TEXT NOT NULL)"""


def _read_json_list(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[Store] cannot read {path}: {e}")
        return []


def _connect(db):
    os.makedirs(os.path.dirname(db) or ".", exist_ok=True)
    con = sqlite3.connect(db, timeout=15.0)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute(_SCHEMA)
    return con


def load(db, legacy_json=None, migrate=True):
    """Tracks ordered by insertion; migrates legacy tracks.json once."""
    con = None
    try:
        con = _connect(db)
        rows = con.execute("SELECT data FROM tracks ORDER BY ord").fetchall()
    except Exception as e:
        print(f"[Store] load failed ({e}) - legacy fallback")
        return _read_json_list(legacy_json) if legacy_json else []
    finally:
        if con is not None:
            con.close()
    out = []
    for (raw,) in rows:
        try:
            out.append(json.loads(raw))
        except Exception:
            print("[Store] corrupt row skipped")
    if out or not migrate or not legacy_json or not os.path.exists(legacy_json):
        return out
    data = _read_json_list(legacy_json)
    if not data:
        return out
    save(db, data)
    try:
        os.replace(legacy_json, legacy_json + ".migrated")
    except Exception:
        pass
    print(f"[Store] migrated {len(data)} tracks from {legacy_json} -> {db}")
    return data


def save(db, tracks):
    con = _connect(db)
    try:
        with con:
            con.execute("DELETE FROM tracks")
            con.executemany(
                "INSERT INTO tracks (ord, id, data) VALUES (?, ?, ?)",
                [(i, str(t.get("id", f"row{i}")), json.dumps(t, ensure_ascii=False))
                 for i, t in enumerate(tracks)])
    finally:
        con.close()


def export_json(db, legacy_json=None):
    return json.dumps(load(db, legacy_json), ensure_ascii=False, indent=2)
