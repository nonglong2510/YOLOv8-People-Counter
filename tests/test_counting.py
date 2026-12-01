import unittest

from ai_human_detected.counting import CountingLine, LineCrossingCounter


class CountingLineTests(unittest.TestCase):
    def test_requires_valid_coordinates_endpoints_and_inside_side(self):
        invalid_lines = (
            (2, 0.2, 0.5, 0.8, 1),
            (0.5, 0.2, 0.5, 0.22, 1),
            (0.2, 0.2, 0.8, 0.8, 0),
        )
        for values in invalid_lines:
            with self.subTest(values=values), self.assertRaises(ValueError):
                CountingLine(*values)

    def test_counts_only_confirmed_side_changes_as_entry_or_exit(self):
        line = CountingLine(0.5, 0.2, 0.5, 0.8, inside_sign=1)
        counter = LineCrossingCounter(line)

        self.assertEqual(counter.update({1: (224, 120)}, 320, 240, 0.0), [])
        self.assertEqual(counter.update({1: (224, 120)}, 320, 240, 0.1), [])
        self.assertEqual(counter.update({1: (96, 120)}, 320, 240, 0.2), [])
        self.assertEqual(counter.update({1: (96, 120)}, 320, 240, 0.3), ["entry"])
        self.assertEqual(counter.update({1: (224, 120)}, 320, 240, 0.4), [])
        self.assertEqual(counter.update({1: (224, 120)}, 320, 240, 0.5), ["exit"])

    def test_line_proximity_and_missing_track_timeout_do_not_create_crossings(self):
        counter = LineCrossingCounter(
            CountingLine(0.5, 0.2, 0.5, 0.8, inside_sign=1),
            track_timeout_seconds=1,
        )
        counter.update({5: (224, 120)}, 320, 240, 0.0)
        counter.update({5: (224, 120)}, 320, 240, 0.1)
        self.assertEqual(counter.update({5: (160, 120)}, 320, 240, 0.2), [])
        self.assertEqual(counter.update({}, 320, 240, 2.0), [])
        self.assertEqual(counter.update({5: (96, 120)}, 320, 240, 2.1), [])
        self.assertEqual(counter.update({5: (96, 120)}, 320, 240, 2.2), [])

    def test_motion_outside_the_segment_is_not_counted(self):
        counter = LineCrossingCounter(
            CountingLine(0.5, 0.2, 0.5, 0.8, inside_sign=1)
        )

        for current_time, x in enumerate((224, 224, 96, 96)):
            self.assertEqual(
                counter.update({3: (x, 20)}, 320, 240, current_time / 10),
                [],
            )

    def test_deadband_breaks_consecutive_side_confirmation(self):
        counter = LineCrossingCounter(
            CountingLine(0.5, 0.2, 0.5, 0.8, inside_sign=1)
        )
        counter.update({1: (224, 120)}, 320, 240, 0.0)
        counter.update({1: (224, 120)}, 320, 240, 0.1)

        self.assertEqual(counter.update({1: (96, 120)}, 320, 240, 0.2), [])
        self.assertEqual(counter.update({1: (160, 120)}, 320, 240, 0.3), [])
        self.assertEqual(counter.update({1: (96, 120)}, 320, 240, 0.4), [])
        self.assertEqual(counter.update({1: (96, 120)}, 320, 240, 0.5), ["entry"])


if __name__ == "__main__":
    unittest.main()
