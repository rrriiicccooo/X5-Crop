"""Independent scene membership and fixed-size projection at a measured stock wall."""

from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, PositionSource
from x5crop.detection.photo_geometry.native_guarded_divider_scenes import _positive_scene
from x5crop.detection.photo_geometry.native_paired_roles import DividerScenePair
from x5crop.detection.photo_geometry.template_feasible_geometry import _divider_scene_limits
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameInterpretationScope, resolved_frame_dividers,
)


class DividerScenePairTest(unittest.TestCase):
    def test_whole_patch_requires_original_texture_stock_and_scanner_separation(self):
        pixels = np.random.default_rng(42).integers(12000, 52000, (16, 16, 3), dtype=np.uint16)
        stock = np.full((16, 3), 8000)
        scanner = np.full(3, 60000)
        planes = np.array([[1., 0., 0., -8500.]])
        self.assertTrue(_positive_scene(pixels, stock, scanner, planes))
        self.assertFalse(_positive_scene(np.full_like(pixels, 20000), stock, scanner, planes))
        for sample in ((8500, 20000, 30000), (35000, 60000, 24000), (6000, 6000, 6000)):
            altered = pixels.copy()
            altered[2, 3] = sample
            self.assertFalse(_positive_scene(altered, stock, scanner, planes))
        stock[3] = 55000
        self.assertFalse(_positive_scene(pixels, stock, scanner, planes))

    def examples(self, direction=1):
        def cells(y):
            return tuple((Box(x, y, x+4, y+4), ObservationId(f"cell:{x}:{y}")) for x in (12, 55, 88))
        pair = DividerScenePair(1, (ObservationId("negative"), ObservationId("positive")), cells(155), cells(210))
        roles = Record(direction=direction, divider_scene_pairs=(pair,))
        divider = Record(lane_id="lane", width_axis=BoundaryAxis.Y, source_shape=(400, 100),
            partition=Record(compartments=(1, 2), unassigned=()), roles=roles,
            dividers=(Record(plan=Record(exterior_kernels=(10, 20, 2))),))
        domain = Record(frame_ordinal=1, source_extent=Record(width=100, height=400))
        fit = Record(role_bindings=(None,)*4, template=Record(direction=direction),
                     calibrated_nominal_grid_fit_state=object(), adjacency_relations=())

        def edge(y):
            return Record(canonical_position_px=y, reference_trace_px=50., position_source=PositionSource.INFERRED_SEQUENCE,
                          line_evidence=None, line=Record(support_projection_px=FiniteInterval(5., 95.)))

        def frame(a, b):
            start, end = (edge(y) for y in (a, b)[::direction])
            return Record(start=start, end=end)

        placement = Record(photo_frame_measurement_scope=Record(domain=domain), sequence_fit=fit,
            frames=(frame(10., 165.), frame(200., 355.))[::direction], lane_id="lane", width_axis=BoundaryAxis.Y,
            global_lattice_authority=None, output_slot_count=2)
        return placement, divider

    def test_one_sided_limits_follow_the_frame_ordinal_and_actual_direction(self):
        for sign in (1, -1):
            placement, divider = self.examples(sign)
            limits = ((0., -1., -149.5), (1., 0., 218.5))
            for ordinal, expected in enumerate(limits[::sign], 1):
                placement.photo_frame_measurement_scope.domain.frame_ordinal = ordinal
                self.assertEqual(_divider_scene_limits(placement, divider),
                                 ((expected[0], expected[1], expected[2]) if sign > 0 else
                                  (expected[1], expected[0], expected[2]),))

    def test_grid_cannot_take_a_bound_photo_a_foreign_source_or_a_one_sided_cell_set(self):
        placement, divider = self.examples()
        placement.sequence_fit.role_bindings = (object(), None, None, None)
        self.assertFalse(_divider_scene_limits(placement, divider))
        placement.sequence_fit.role_bindings = (None,)*4
        placement.frames[0].end.reference_trace_px = 90.
        self.assertFalse(_divider_scene_limits(placement, divider))
        placement.frames[0].end.reference_trace_px = 50.
        placement.frames[0].end.canonical_position_px = 120.
        with self.assertRaises(ValueError):
            _divider_scene_limits(placement, divider)
        divider.lane_id = "another"
        with self.assertRaises(ValueError):
            _divider_scene_limits(placement, divider)

    def test_complete_resolved_frame_batch_only(self):
        _, divider = self.examples()
        for scope in PhotoFrameInterpretationScope:
            batch = Record(complete=True, interpretation_scope=scope)
            self.assertIs(resolved_frame_dividers(batch, divider),
                          divider if scope == PhotoFrameInterpretationScope.RESOLVED_PHASE else None)
            batch.complete = False
            self.assertIsNone(resolved_frame_dividers(batch, divider))
