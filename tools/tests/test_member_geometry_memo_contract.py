"""Exact numeric reuse must leave each member with its own output and projection identities."""

from dataclasses import replace
import math
from types import SimpleNamespace
import unittest

from tools.tests.output_fixture_support import _placement, native_output, translated_h
from tools.regression.phase_output_validation import _check_projection_ledger
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.template_phase_output import _MemberGeometryMemo


class MemberGeometryReuseTest(unittest.TestCase):
    def setUp(self):
        self.placement = _placement()
        self.other = replace(self.placement, placement_id='placement:another')
        self.original = native_output(self.placement)
        self.memo = _MemberGeometryMemo()

    def test_rebound_output_equals_independent_cold_projection(self):
        self.memo.retain(self.placement, (), (self.original,))
        outputs, charge = self.memo.lookup(self.other, (), 100000)
        self.assertGreater(charge, 0)
        self.assertEqual(65536 - charge, self.memo.remaining)
        self.assertEqual((native_output(self.other),), outputs)
        self.assertNotEqual(self.original.envelope.projection_id, outputs[0].envelope.projection_id)
        self.assertEqual(self.placement.placement_id, self.original.envelope.placement_id)

    def test_other_cross_or_protection_does_not_hit(self):
        self.memo.retain(self.placement, (), (self.original,))
        self.assertFalse(self.memo.lookup(translated_h(self.placement, 1.), (), 100000)[0])
        self.assertFalse(self.memo.lookup(self.other, (FiniteInterval(1., 2.),), 100000)[0])

    def test_no_rounding_or_signed_zero_equivalence_in_measured_cells(self):
        self.memo.retain(self.placement, (FiniteInterval(0., 1.),), (self.original,))
        for cell in (FiniteInterval(-0., 1.), FiniteInterval(0., math.nextafter(1., 2.))):
            self.assertFalse(self.memo.lookup(self.other, (cell,), 100000)[0])

    def test_partial_output_and_exhausted_comparison_are_not_hits(self):
        self.memo.retain(self.placement, (), ())
        self.assertEqual(((), 0), self.memo.lookup(self.other, (), 65536))
        self.memo.retain(self.placement, (), (self.original,))
        self.assertEqual(((), 0), self.memo.lookup(self.other, (), 0))
        self.assertEqual(((), 0), self.memo.lookup(self.other, (), 1))
        self.memo.remaining = 1
        self.assertEqual(((), 1), self.memo.lookup(self.other, (), 100000))
        self.assertEqual(((), 0), self.memo.lookup(self.other, (), 65536))

    def test_report_cannot_turn_a_first_projection_into_a_hit(self):
        work = SimpleNamespace(reused_projection_count=1, projection_count=0,
            projection_comparison_units=1, projection_extreme_count=0)
        member = SimpleNamespace(work=work, placement=self.placement, raster_protection=None,
            optical_original_outputs=(self.original,), separated_protection=object(), gaps=())
        with self.assertRaisesRegex(ValueError, 'paid parent'):
            _check_projection_ledger((member,), None)
        work.reused_projection_count = 0
        work.projection_comparison_units = 0
        work.projection_count = 1
        with self.assertRaisesRegex(ValueError, 'charge'):
            _check_projection_ledger((member,), None)
        work.projection_extreme_count = self.original.envelope.extreme_evaluation_count
        _check_projection_ledger((member,), None)
