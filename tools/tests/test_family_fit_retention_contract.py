"""Family records retain numerical buffers only while recovery can use them."""

from __future__ import annotations

import gc
import unittest
from unittest.mock import patch
import weakref

from tools.tests.photo_geometry_support import make_side_measurement_set
from x5crop.domain import PositiveInterval
from x5crop.detection.photo_geometry import boundary_fitting
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.robust_line_fit import fit_transition_line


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


if __name__ == "__main__":
    unittest.main()
