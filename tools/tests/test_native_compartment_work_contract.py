"""Native source stages share the original value and live storage limits."""

from dataclasses import replace
import unittest

from x5crop.detection.photo_geometry.native_compartment_work import (
    NativeCompartmentBudget,
    NativeCompartmentStage,
)


class NativeCompartmentWorkContractTest(unittest.TestCase):
    def test_stages_cannot_reuse_prior_allowances(self):
        budget = NativeCompartmentBudget("source", "lane", available_value_visits=100,
            persistent_input_bytes=10, maximum_temporary_bytes=100)
        self.assertTrue(budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, 45, 60, retain=20))
        self.assertTrue(budget.reserve(NativeCompartmentStage.FILM_REFERENCE, 35, 50, retain=10))
        self.assertFalse(budget.reserve(NativeCompartmentStage.FILM_MATERIAL, 21, 40))
        self.assertFalse(budget.reserve(NativeCompartmentStage.FILM_MATERIAL, 20, 61))
        self.assertTrue(budget.exhausted)
        work = budget.work(retained_bytes=0)
        self.assertEqual(work.value_visit_bound, 80)
        self.assertEqual(work.source_peak_bytes, 80)
        self.assertEqual(work.retained_bytes, 0)
        with self.assertRaisesRegex(ValueError, "complete storage"):
            replace(work, retained_bytes=10)

    def test_started_steps_cannot_hide_earlier_live_bodies(self):
        budget = NativeCompartmentBudget("source", "lane", available_value_visits=200,
            persistent_input_bytes=10, maximum_temporary_bytes=200)
        self.assertTrue(budget.reserve(NativeCompartmentStage.SOURCE_EXTERIOR, 40, 50, retain=40))
        self.assertTrue(budget.reserve(NativeCompartmentStage.FILM_REFERENCE, 50, 100, retain=30))
        work = budget.work(retained_bytes=70)
        first, second = work.steps
        self.assertEqual(work.source_peak_bytes, 150)
        with self.assertRaisesRegex(ValueError, "earlier measurements"):
            replace(work, steps=(first, replace(second, live_byte_bound=60)))
