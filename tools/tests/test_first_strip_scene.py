"""The first picture can outlive a retired anchor without replacing the member."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState, BoundaryRole
from x5crop.detection.photo_geometry.native_first_strip_scene import (
    FirstStripScene, _reaches_probe, refute_retired_end,
)
from x5crop.detection.photo_geometry.native_guarded_scene_aperture import _scene_root
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_strip_completion import strip_recovery_plan


class FirstStripSceneContractTest(unittest.TestCase):
    def test_connection_cannot_cross_stock_or_lose_a_single_ray(self):
        box = Box(10, 100, 40, 125)
        boxes = tuple(Box(left, 102, left+3, 106) for left in (12, 21, 31))
        traces = (15, 22, 34)
        pixels = np.full((25, 30, 3), 1000, dtype=np.uint16)
        excluded = np.zeros(pixels.shape[:2], dtype=bool)
        def supported():
            core = _scene_root(pixels, box, boxes, 300, 2000, excluded=excluded)
            return _reaches_probe(core, box, traces, 8, 2)
        self.assertTrue(supported())
        excluded[10] = True
        self.assertFalse(supported())
        excluded[:] = False
        pixels[18, 12] = 0
        self.assertFalse(supported())
        pixels[18, 12] = 1000
        pixels[3, 3] = 2000
        self.assertFalse(supported())

    def test_retirement_checks_the_full_model_all_original_peaks_and_both_guards(self):
        keys = tuple(ObservationId(f'peak:{i}') for i in range(3))
        traces = (10, 20, 30, 40, 50)
        reading = FirstStripScene(Box(5, 60, 56, 80), '0'*(51*20*12),
            tuple(ObservationId(f'parent:{i}') for i in range(3)), ObservationId('wall-1'), traces, True)
        bounds = tuple((t, FiniteInterval(0., 100.)) for t in traces)
        parts = (Row(original_trace_bounds=bounds),)*6
        positions = {k:(t, FiniteInterval(45., 48.)) for k, t in zip(keys, traces[2:], strict=True)}
        roles = Row(direction=1, compartments=parts, positions_by_transition=positions)
        span = FiniteInterval(44., 49.)
        angle = FiniteInterval(-1., 1.)
        region = PhysicalLineRegion(30., ((45., -.01), (48., .01)))
        key = ObservationId('old-ending')
        edge = Row(observation_id=key, polarity=-1, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            evidence_state=BoundaryEvidenceState.SUPPORT, qualified_anchor_roles=(BoundaryRole.END,),
            trace_coordinates_px=traces[2:], transition_ids=keys, full_position_interval_px=span,
            full_direction_interval_degrees=angle, physical_line_region=region, reference_trace_px=30.,
            effective_full_position_interval_px=span, position_protection_interval_px=span, sequence_connection_constraint=None)
        line = Row(observation_id=key, reference_trace_px=30., physical_line_region=region,
            physical_position_offset_px=FiniteInterval.exact(0.), fit_direction_interval_degrees=angle,
            sequence_connection_constraint=None)
        binding = Row(observation_id=key, line_evidence=line, use=SequenceBindingUse.PHASE_ANCHOR,
                      full_position_interval_px=span)
        fit = Row(template=Row(direction=1, count=6), role_bindings=(None, binding),
                  model_full_role_intervals_px=(None, span))
        def check(limit=50000):
            return refute_retired_end(reading, roles, (fit,), edge, 11, limit)
        retired, cost = check()
        self.assertIsNotNone(retired)
        self.assertIsNone(check(cost-1)[0])
        touching = FiniteInterval(44., 55.5)
        for obj, field, value in ((fit, 'model_full_role_intervals_px', (None, touching)),
                (edge, 'position_protection_interval_px', touching), (binding, 'full_position_interval_px', touching),
                (line, 'physical_position_offset_px', FiniteInterval.exact(1.)),
                (binding, 'use', SequenceBindingUse.LOCAL_REFINEMENT)):
            with patch.object(obj, field, value):
                self.assertIsNone(check()[0])
        with patch.dict(positions, {keys[-1]: (50, touching)}):
            self.assertIsNone(check()[0])
        with self.assertRaises(ValueError):
            replace(retired, original_extent=touching)
        reading = replace(reading, confirmed=False)
        self.assertIsNone(check()[0])

    def test_first_ending_can_only_come_from_the_measured_pair_next_to_its_original_start(self):
        bands = tuple(Row(observation_id=f'band{i}', left_edge_observation_id=f'end{i}',
            right_edge_observation_id=f'start{i+1}', gap_interval_px=FiniteInterval(4., 10.)) for i in range(1, 6))
        divider = Row(signed_strip_order=True, roles=Row(direction=1), partition=Row(unassigned=()),
            connected_optical=Row(paired_strip=Row(band_ids=tuple(b.observation_id for b in bands))))
        end = Row(band_id='band1', observation_id='old')
        def plan(*, peer='start2', retiring='old', first=None):
            ids = [f'{side}{i}' for i in range(1, 7) for side in ('start', 'end')]
            ids[1:3] = first, peer
            ids[6:8] = None, None
            fit = Row(template=Row(count=6, direction=1), frame_width_inference=None,
                role_bindings=tuple(Row(observation_id=k) if k else None for k in ids),
                bound_observation_ids=tuple(k for k in ids if k))
            return strip_recovery_plan(fit, divider, bands, {(1, retiring)}, first_end=end)
        self.assertEqual(plan()[1], ((1, 'end1'), (6, 'start4'), (7, 'end4')))
        self.assertEqual(plan(first='end1')[1], ((6, 'start4'), (7, 'end4')))
        self.assertIsNone(plan(peer='start3'))
        self.assertIsNone(plan(retiring='other'))
        self.assertIsNone(plan(first='existing'))
