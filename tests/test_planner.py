import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from planner import (count_syllables, parse_bpm, plan_durations,
                     section_duration)


class TestSyllables(unittest.TestCase):
    def test_russian(self):
        self.assertEqual(count_syllables("мороз"), 2)
        self.assertEqual(count_syllables("ночная тишина"), 6)
        self.assertEqual(count_syllables("поёт"), 2)

    def test_english_vowel_groups(self):
        self.assertEqual(count_syllables("night"), 1)
        self.assertEqual(count_syllables("happy"), 2)

    def test_tags_are_not_sung(self):
        self.assertEqual(count_syllables("[Verse]\nмороз"), 2)
        self.assertEqual(count_syllables("[Fade Out]\n[End]"), 0)

    def test_empty(self):
        self.assertEqual(count_syllables(""), 0)


class TestBpm(unittest.TestCase):
    def test_from_style(self):
        self.assertEqual(parse_bpm("dark industrial, 128 bpm"), 128.0)

    def test_abc_wins(self):
        self.assertEqual(parse_bpm("rock, 128 bpm", "X:1\nQ:1/4=96\nK:Am"), 96.0)

    def test_default(self):
        self.assertEqual(parse_bpm("no tempo here"), 120.0)


class TestDuration(unittest.TestCase):
    def test_bar_grid_120(self):
        d = section_duration("[Verse]", "мороз", 120.0, first=False, floor=0.0)
        self.assertAlmostEqual(d % 2.0, 0.0)
        self.assertAlmostEqual(d, 6.0)

    def test_floor(self):
        d = section_duration("[Verse]", "мороз", 120.0, first=False)
        self.assertEqual(d, 25.0)

    def test_cap(self):
        long_text = "\n".join(["ла ла ла ла ла ла ла ла"] * 20)
        d = section_duration("[Verse]", long_text, 120.0)
        self.assertEqual(d, 90.0)

    def test_first_section_gets_intro_room(self):
        slow = section_duration("[Verse]", "мороз", 120.0, first=True, floor=0.0)
        fast = section_duration("[Verse]", "мороз", 120.0, first=False, floor=0.0)
        self.assertGreater(slow, fast)

    def test_instrumental(self):
        d = section_duration("[Intro]", "[Instrumental]", 120.0, first=True, floor=0.0)
        self.assertAlmostEqual(d, 12.0)


class TestPlan(unittest.TestCase):
    def test_plan_shape_and_order(self):
        secs = [("Verse", "небольшой текст"), ("Chorus", "ещё немного текста поём вместе")]
        ds = plan_durations(secs, "rock, 120 bpm")
        self.assertEqual(len(ds), 2)
        self.assertEqual(ds[0], 25.0)
        self.assertEqual(ds[1], 25.0)

    def test_abc_tempo_used(self):
        secs = [("Verse", "\n".join(["ла ла ла ла"] * 8))]
        fast = plan_durations(secs, "rock, 200 bpm")[0]
        slow = plan_durations(secs, "rock, 60 bpm")[0]
        self.assertGreater(slow, fast)


if __name__ == "__main__":
    unittest.main()
