"""Family records retain numerical buffers only while recovery can use them."""

from __future__ import annotations

import gc
from dataclasses import replace
import unittest
from unittest.mock import patch
import weakref

from tools.tests.photo_geometry_support import make_side_measurement_set
from x5crop.domain import FiniteInterval, PositiveInterval
from x5crop.detection.photo_geometry import boundary_fitting
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.robust_line_fit import fit_transition_line
from x5crop.run_local_identity import source_identity_scope


class FamilyFitRetentionContractTest(unittest.TestCase):
    def setUp(self) -> None:
        fit_transition_line.cache_clear()
        self.addCleanup(fit_transition_line.cache_clear)

    def _fit(self, coordinates: tuple[float, ...]):
        measurement = make_side_measurement_set(tuple((value,) for value in coordinates))
        residual_buffers = []

        def observe_fit(*args, **kwargs):
            fitted = fit_transition_line(*args, **kwargs)
            residual_buffers.append(weakref.ref(fitted.residuals))
            return fitted

        with patch.object(boundary_fitting, "fit_transition_line", side_effect=observe_fit):
            family = boundary_fitting.fit_boundary_family(
                measurement,
                transition_ids=tuple(item.transition_id for item in measurement.transitions),
                role=BoundaryRole.TOP,
                source_axis_long=BoundaryAxis.Y,
                boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0),
            )
        self.assertEqual(len(residual_buffers), 1)
        # The source-local numerical memo has its own lifetime. Once it releases
        # an entry, only a family that still needs recovery may keep it alive.
        fit_transition_line.cache_clear()
        gc.collect()
        return measurement, family, residual_buffers[0]

    def test_complete_family_outlives_released_numerical_buffers(self) -> None:
        measurement, family, residual_buffer = self._fit((100.0,) * 11)

        self.assertIsNone(residual_buffer())
        canonical = family.canonical_observation
        self.assertIsNotNone(canonical)
        self.assertEqual(
            set(canonical.transition_ids),
            {item.transition_id for item in measurement.transitions},
        )
        proposal, receipt = boundary_fitting.complete_boundary_family_proposal(family)
        self.assertIsNone(proposal)
        self.assertIs(receipt, family.receipt)
        self.assertEqual(set(receipt.robust_retained_transition_ids), set(canonical.transition_ids))

    def test_indexed_union_keeps_input_order_and_never_crosses_measurements(self):
        measurement = make_side_measurement_set(tuple((100.0 + i*.1,) for i in range(11)))
        ids = tuple(p.transition_id for p in reversed(measurement.transitions))
        index = boundary_fitting.BoundaryTransitionIndex(measurement)
        self.assertEqual(index.select(measurement, ids, source_order=True), measurement.transitions)
        self.assertEqual(index.select(measurement, ids, source_order=False), measurement.transitions[::-1])
        with self.assertRaises(ValueError):
            index.select(replace(measurement), ids, source_order=True)
        args = dict(transition_ids=ids, role=BoundaryRole.TOP, source_axis_long=BoundaryAxis.Y,
                    boundary_axis_scale_px_per_mm=PositiveInterval.exact(10.0))
        with source_identity_scope():
            ordinary = boundary_fitting.fit_boundary_family(measurement, **args)
        with source_identity_scope():
            indexed = boundary_fitting.fit_boundary_family(measurement, transition_index=index, **args)
        self.assertIsNotNone(ordinary.canonical_observation)
        self.assertEqual(ordinary.receipt, indexed.receipt)
        self.assertEqual(ordinary.canonical_observation, indexed.canonical_observation)

    def test_incomplete_family_preserves_buffers_and_complete_recovery(self) -> None:
        measurement, family, residual_buffer = self._fit((100.0,) * 9 + (102.0,) * 2)

        self.assertIsNone(family.canonical_observation)
        self.assertIsNotNone(residual_buffer())
        self.assertLess(len(family.receipt.robust_retained_transition_ids), len(measurement.transitions))
        proposal, receipt = boundary_fitting.complete_boundary_family_proposal(family)
        self.assertIsNotNone(proposal)
        self.assertEqual(
            set(proposal.transition_ids),
            {item.transition_id for item in measurement.transitions},
        )
        self.assertIsNotNone(receipt.constrained_evaluation.solution)
        self.assertEqual(
            receipt.robust_retained_transition_ids,
            family.receipt.robust_retained_transition_ids,
        )

    def test_native_path_reuses_partial_run_and_fits_all_exact_intervals(self) -> None:
        measurement = make_side_measurement_set(((100.0,),) * 7 + ((102.5,),) * 4)
        measured = FiniteInterval(100.0, 105.0)
        measurement = replace(measurement, transitions=(
            *measurement.transitions[:7], *(replace(item, localization_interval_px=measured,
                physical_position_interval_px=measured) for item in measurement.transitions[7:])))
        raw = tuple(sorted((item.transition_id for item in measurement.transitions), key=str))
        scale = PositiveInterval.exact(10.0)
        with source_identity_scope():
            original = boundary_fitting.fit_format_bound_boundary_observation(
                measurement, transition_ids=raw, role=BoundaryRole.TOP,
                source_axis_long=BoundaryAxis.Y, boundary_axis_scale_px_per_mm=scale)
            self.assertLess(set(original.transition_ids), set(raw))
            with patch.object(boundary_fitting, 'fit_transition_line',
                              side_effect=AssertionError('repeated original robust fit')):
                fitted, receipt = boundary_fitting.fit_registered_native_path(
                    measurement, transition_ids=raw, original=original,
                    source_axis_long=BoundaryAxis.Y, boundary_axis_scale_px_per_mm=scale)
        self.assertNotEqual(fitted.observation_id, original.observation_id)
        self.assertEqual(fitted.transition_ids, raw)
        self.assertTrue(fitted.source_spanning_continuous)
        self.assertEqual(fitted.independent_support_region_count, 3)
        self.assertEqual(receipt.robust_retained_transition_ids, original.transition_ids)
        self.assertEqual(receipt.robust_fit_receipt, original.fit_receipt)
        solution = receipt.constrained_evaluation.solution
        self.assertIsNotNone(solution)
        for item in measurement.transitions:
            self.assertTrue(item.physical_position_interval_px.contains(
                solution.intercept + solution.slope * item.trace_coordinate_px, epsilon=1e-9))

    def test_native_path_rejects_union_with_only_padded_feasibility(self) -> None:
        measurement, family, _ = self._fit((100.0,) * 9 + (102.0,) * 2)
        raw = tuple(item.transition_id for item in measurement.transitions)
        scale = PositiveInterval.exact(10.0)
        with source_identity_scope():
            original = boundary_fitting.fit_format_bound_boundary_observation(
                measurement, transition_ids=raw, role=BoundaryRole.TOP,
                source_axis_long=BoundaryAxis.Y, boundary_axis_scale_px_per_mm=scale)
            padded, _ = boundary_fitting.complete_boundary_family_proposal(family)
            exact, receipt = boundary_fitting.fit_registered_native_path(
                measurement, transition_ids=raw, original=original,
                source_axis_long=BoundaryAxis.Y, boundary_axis_scale_px_per_mm=scale)
        self.assertIsNotNone(padded)
        self.assertIsNone(exact)
        self.assertIsNone(receipt.constrained_evaluation.solution)
        self.assertEqual(receipt.constrained_evaluation.failure_kind.value, 'physical_region_unavailable')


if __name__ == "__main__":
    unittest.main()
