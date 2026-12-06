"""Stage 5 tests: final full-run verdict builder."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import final_run  # noqa: E402


def _track(n_chunks=8, dur=330.0, refs=None, why="ok", stutter=None):
    refs = refs if refs is not None else [True] * n_chunks
    stutter = stutter or {}
    return {
        "id": "fin0001",
        "title": "Final Run",
        "duration": dur,
        "chunks": [{"chunk": i + 1, "tag": "VERSE", "url": f"/output/x-chunk{i + 1}.wav"}
                   for i in range(n_chunks)],
        "qc": [{"chunk": i + 1, "tag": "VERSE", "ref": refs[i], "why": why, "dur": dur / n_chunks,
                **({"stutter": stutter[i + 1]} if (i + 1) in stutter else {})}
               for i in range(n_chunks)],
    }


class TestVerdictPass(unittest.TestCase):
    def test_clean_full_run_passes(self):
        rep = final_run.build_report(_track(), file_check=False)
        self.assertTrue(rep["passed"])
        self.assertEqual(len(rep["rows"]), 8)
        for c in rep["criteria"]:
            self.assertTrue(c["ok"], c["text"])

    def test_exact_bounds(self):
        rep = final_run.build_report(_track(dur=240.0), file_check=False)
        self.assertTrue(rep["passed"])


class TestVerdictFail(unittest.TestCase):
    def test_too_few_chunks(self):
        rep = final_run.build_report(_track(n_chunks=5), file_check=False)
        self.assertFalse(rep["passed"])
        keys = {c["key"] for c in rep["criteria"] if not c["ok"]}
        self.assertIn("chunks", keys)

    def test_fallback_and_ref(self):
        refs = [True] * 4 + [False] * 4
        rep = final_run.build_report(_track(refs=refs, why="fallback: binding failed 3x"),
                                     file_check=False)
        keys = {c["key"] for c in rep["criteria"] if not c["ok"]}
        self.assertIn("ref", keys)
        self.assertIn("fallback", keys)

    def test_stutter_flagged(self):
        rep = final_run.build_report(_track(stutter={3: [12.0]}), file_check=False)
        keys = {c["key"] for c in rep["criteria"] if not c["ok"]}
        self.assertIn("stutter", keys)

    def test_duration_out_of_range(self):
        for d in (120.0, 600.0):
            rep = final_run.build_report(_track(dur=d), file_check=False)
            keys = {c["key"] for c in rep["criteria"] if not c["ok"]}
            self.assertIn("dur", keys)


class TestCli(unittest.TestCase):
    def test_list_and_report_smoke(self):
        old_lt = final_run.load_tracks
        old_br = final_run.build_report
        final_run.load_tracks = lambda: [_track()]
        final_run.build_report = lambda t, file_check=True: old_br(t, file_check=False)
        try:
            self.assertEqual(final_run.main(["--list"]), 0)
            self.assertEqual(final_run.main(["--report"]), 0)
            self.assertEqual(final_run.main(["--report", "fin0001"]), 0)
            self.assertEqual(final_run.main(["--report", "nope"]), 1)
        finally:
            final_run.load_tracks = old_lt
            final_run.build_report = old_br


if __name__ == "__main__":
    unittest.main()
