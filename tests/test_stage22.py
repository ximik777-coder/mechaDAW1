import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import studio  # noqa: E402

ABC = "X:1\nM:4/4\nQ:1/4=120\nK:Am\n" + "|C C |C C |\n" * 4


class AbcUnfoldTest(unittest.TestCase):
    def test_header_kept_once_body_repeated(self):
        out = studio._abc_unfold(ABC, 3)
        lines = out.strip().splitlines()
        self.assertEqual(lines[0], "X:1")
        hdr = [ln for ln in lines if len(ln) >= 2 and ln[1] == ":"]
        self.assertEqual(hdr, ["X:1", "M:4/4", "Q:1/4=120", "K:Am"])
        body = [ln for ln in lines if "|" in ln]
        self.assertEqual(len(body), 12)

    def test_duration_scales(self):
        d0 = studio._abc_duration(ABC)
        d2 = studio._abc_duration(studio._abc_unfold(ABC, 2))
        self.assertAlmostEqual(d2, d0 * 2, delta=0.1)

    def test_noop_cases(self):
        self.assertEqual(studio._abc_unfold(ABC, 1), ABC)
        self.assertEqual(studio._abc_unfold(ABC, 0), ABC)
        self.assertEqual(studio._abc_unfold("", 5), "")
        self.assertEqual(studio._abc_unfold("X:1\nK:Am\n", 4), "X:1\nK:Am\n")

    def test_slice_across_repeat_boundary(self):
        unfolded = studio._abc_unfold(ABC, 3)
        frag = studio._abc_slice(unfolded, studio._abc_duration(ABC) + 1.0, 3.0)
        self.assertTrue(frag.strip())
        self.assertTrue(frag.strip().startswith("X:1"))


if __name__ == "__main__":
    unittest.main()
