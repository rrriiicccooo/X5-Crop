from __future__ import annotations

import random
import unittest

from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.local_width_intervals import (
    LocalWidthIntervalIndex,
    local_width_interval_index_peak_bytes,
)


class LocalWidthIntervalIndexContractTest(unittest.TestCase):
    def test_nested_intervals_keep_every_possible_identity(self):
        intervals = (FiniteInterval(-10, 20), FiniteInterval(1, 2),
                     FiniteInterval(3, 4), FiniteInterval(1, 2))
        index = LocalWidthIntervalIndex(intervals)
        self.assertEqual(index.overlapping(FiniteInterval(1, 2)), (3, None))
        self.assertEqual(index.overlapping(FiniteInterval(3, 4)), (2, None))
        self.assertEqual(index.overlapping(FiniteInterval(10, 11)), (1, 0))
        self.assertEqual(index.overlapping(FiniteInterval(30, 31)), (0, None))
        self.assertEqual(index.intervals, intervals)

    def test_endpoint_contact_is_inclusive_without_expanding_intervals(self):
        index = LocalWidthIntervalIndex((FiniteInterval(0, 2), FiniteInterval(4, 6)))
        self.assertEqual(index.overlapping(FiniteInterval(2, 2)), (1, 0))
        self.assertEqual(index.overlapping(FiniteInterval(4, 4)), (1, 1))
        self.assertEqual(index.overlapping(FiniteInterval(2, 4)), (2, None))
        self.assertEqual(index.overlapping(FiniteInterval(2.00000001, 3.99999999)), (0, None))

    def test_empty_index_has_no_candidate(self):
        self.assertEqual(LocalWidthIntervalIndex(()).overlapping(FiniteInterval(-1, 1)), (0, None))

    def test_reservation_precedes_reading_interval_values(self):
        with self.assertRaises(MemoryError):
            LocalWidthIntervalIndex((object(),), maximum_temporary_bytes=0)
        intervals = (FiniteInterval(1, 2),)
        bound = local_width_interval_index_peak_bytes(1)
        with self.assertRaises(MemoryError):
            LocalWidthIntervalIndex(intervals, maximum_temporary_bytes=bound - 1)
        self.assertEqual(LocalWidthIntervalIndex(intervals, bound).peak_temporary_bytes, bound)

    def test_count_and_limit_types_are_strict(self):
        for value in (True, -1, 1.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                local_width_interval_index_peak_bytes(value)
        for value in (True, -1, 1.0):
            with self.subTest(value=value), self.assertRaises(ValueError):
                LocalWidthIntervalIndex((), value)
        with self.assertRaises(TypeError):
            LocalWidthIntervalIndex([])
        with self.assertRaises(TypeError):
            LocalWidthIntervalIndex((object(),))
        with self.assertRaises(TypeError):
            LocalWidthIntervalIndex(()).overlapping((0, 1))

    def test_index_matches_independent_full_interval_enumeration(self):
        generator = random.Random(20261202)
        for count in (1, 2, 3, 7, 31, 128):
            intervals = tuple(FiniteInterval(start, start + generator.uniform(0, 100))
                              for start in (generator.uniform(-200, 200) for _ in range(count)))
            index = LocalWidthIntervalIndex(intervals,
                maximum_temporary_bytes=local_width_interval_index_peak_bytes(count))
            for _ in range(100):
                start = generator.uniform(-250, 250)
                domain = FiniteInterval(start, start + generator.uniform(0, 200))
                expected = [position for position, interval in enumerate(intervals)
                            if max(interval.minimum, domain.minimum)
                            <= min(interval.maximum, domain.maximum)]
                self.assertEqual(index.overlapping(domain),
                    (len(expected), expected[0] if len(expected) == 1 else None))


if __name__ == "__main__":
    unittest.main()
