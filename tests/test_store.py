"""Stage 10 tests: SQLite track library (roundtrip, migration, export API)."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import store  # noqa: E402
import studio  # noqa: E402


def _track(tid):
    return {"id": tid, "title": f"T {tid}", "style": "rock", "qc": [], "chunks": []}


class StoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self._tmp.name, "tracks.db")
        self.legacy = os.path.join(self._tmp.name, "tracks.json")

    def tearDown(self):
        self._tmp.cleanup()

    def test_roundtrip_preserves_order(self):
        tracks = [_track(f"id{i}") for i in range(5)]
        store.save(self.db, tracks)
        loaded = store.load(self.db)
        self.assertEqual([t["id"] for t in loaded], [f"id{i}" for i in range(5)])

    def test_save_replaces_not_appends(self):
        store.save(self.db, [_track("a")])
        store.save(self.db, [_track("b")])
        loaded = store.load(self.db)
        self.assertEqual([t["id"] for t in loaded], ["b"])

    def test_load_empty_missing(self):
        self.assertEqual(store.load(self.db), [])

    def test_migration_from_legacy_json(self):
        with open(self.legacy, "w", encoding="utf-8") as f:
            json.dump([_track("old1"), _track("old2")], f)
        data = store.load(self.db, self.legacy)
        self.assertEqual([t["id"] for t in data], ["old1", "old2"])
        self.assertFalse(os.path.exists(self.legacy))
        self.assertTrue(os.path.exists(self.legacy + ".migrated"))
        again = store.load(self.db, self.legacy)
        self.assertEqual([t["id"] for t in again], ["old1", "old2"])

    def test_corrupt_row_skipped(self):
        store.save(self.db, [_track("a"), _track("b")])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE tracks SET data='{broken' WHERE id='a'")
        con.commit()
        con.close()
        loaded = store.load(self.db)
        self.assertEqual([t["id"] for t in loaded], ["b"])

    def test_corrupt_legacy_falls_back_empty(self):
        with open(self.legacy, "w", encoding="utf-8") as f:
            f.write("{not json")
        self.assertEqual(store.load(self.db, self.legacy), [])


class TracksExportApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.out = os.path.join(cls._tmp.name, "output")
        os.makedirs(cls.out, exist_ok=True)
        studio.OUTPUT_DIR = cls.out
        studio.DB_FILE = os.path.join(cls.out, "tracks.json")
        studio.save_tracks([_track("exp1")])
        cls.client = TestClient(studio.app)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_export_endpoint(self):
        r = self.client.get("/api/tracks/export")
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.content.decode("utf-8"))
        self.assertEqual([t["id"] for t in data], ["exp1"])
        self.assertIn("attachment", r.headers.get("content-disposition", ""))

    def test_library_uses_sqlite_file(self):
        self.assertTrue(os.path.exists(os.path.join(self.out, "tracks.db")))


if __name__ == "__main__":
    unittest.main()
