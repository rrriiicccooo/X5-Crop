"""One measured exposure may contradict one face role, without granting the other."""

from dataclasses import replace
from types import SimpleNamespace as Row
from unittest import TestCase

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_single_scene import _uniform_span, measure_single_scene
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis


class SingleSceneDirectionTest(TestCase):
    def setUp(self):
        self.rgb = np.full((280, 180, 3), 900, dtype=np.uint16)
        self.rgb[:144] = 100
        self.shape = self.rgb.shape[:2]
        self.query = Row(lane_id="lane", boundary_axis=BoundaryAxis.Y, trace_positions_px=(8, 90, 172),
                         boundary_axis_scale_px_per_mm=FiniteInterval.exact(40.))
        self.template = Row(count=1, direction=1, frame_width_px=FiniteInterval(100., 120.),
                            gap_prior_px=FiniteInterval(10., 20.))
        self.cells = []
        # Four registered subcells on each axis, with gradients in both directions.
        y, x = np.indices((16, 16))
        tile = 5000 + ((x // 4 - 1)**2 + (y // 4 - 1)**2) * 6000
        for top in (160, 236):
            for left in (16, 82, 144):
                box = Box(left, top, left + 16, top + 16)
                self.rgb[top:top + 16, left:left + 16] = tile[:, :, None]
                self.cells.append(Row(observation_id=ObservationId(f"body:{left}:{top}"), source_cells=(box,)))
        self.occupancy = Row(lane_id="lane", occupied_cell_count=len(self.cells), observations=self.cells)
        self.raw = {ObservationId(str(t)): Row(transition_id=ObservationId(str(t)), query_id="query",
            trace_coordinate_px=t, peak_source=object(),
            polarity=1, physical_position_interval_px=FiniteInterval(143., 146.)) for t in self.query.trace_positions_px}
        self.edge = Row(observation_id=ObservationId("opening"), transition_ids=tuple(self.raw), polarity=1,
            trace_coordinates_px=self.query.trace_positions_px, measurement_basis=BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
            full_direction_interval_degrees=FiniteInterval.exact(0.), physical_line_region=object(),
            qualified_anchor_roles=(BoundaryRole.START, BoundaryRole.END))

    def measure(self, *, saved=None, visits=4_000_000, edges=None):
        work = NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                      persistent_input_bytes=0, maximum_temporary_bytes=4_000_000)
        return measure_single_scene(self.rgb if saved is None else None, self.shape, self.query, self.occupancy,
            edges or (self.edge,), self.raw, self.template, work, replay=saved)

    def test_positive_evidence_is_bounded_to_the_registered_edge_and_replays(self):
        result = self.measure()
        self.assertIsNotNone(result)
        scene, partition, roles = result
        self.assertEqual(scene.uniform_interval, (0, 144))
        self.assertEqual(roles.single_scene_contact, (self.edge.observation_id, True))
        self.assertEqual(len(roles.verified_terminal_scenes), 3)
        self.assertEqual(partition.compartments[0].source_normal_extent_px, FiniteInterval(-.5, 279.5))
        self.assertEqual(self.measure(saved=scene), result)
        with self.assertRaisesRegex(ValueError, "texture cells"):
            self.measure(saved=replace(scene, textures=scene.textures[::-1]))
        self.assertIsNone(self.measure(edges=(self.edge, self.edge)))
        self.assertIsNone(self.measure(visits=0))
        self.template.count = 2
        self.assertIsNone(self.measure())

    def test_mirror_changes_only_the_measured_side(self):
        self.rgb = self.rgb[::-1]
        for row in self.cells:
            box, = row.source_cells
            row.source_cells = (Box(box.left, 280 - box.bottom, box.right, 280 - box.top),)
        for ray in self.raw.values():
            ray.physical_position_interval_px = FiniteInterval(133., 136.)
        scene, _, roles = self.measure()
        self.assertFalse(scene.scene_after)
        self.assertEqual(roles.single_scene_contact, (self.edge.observation_id, False))

    def test_constant_region_alone_or_a_one_dimensional_edge_cannot_refute_a_role(self):
        self.rgb[160:176, 16:32] = 1000
        self.rgb[160:176, 24:32] = 50000
        self.assertIsNone(self.measure())
        self.cells.pop(0)
        self.assertIsNone(self.measure())

    def test_partial_rays_competing_plateaus_and_foreign_parents_are_rejected(self):
        rows = np.full((310, 5, 3), 100, dtype=np.uint16)
        rows[150:] = 200
        self.assertIsNone(_uniform_span(rows, 120))
        rows[60, 2, 1] += 1
        self.assertEqual(_uniform_span(rows, 120), (150, 310))
        self.cells[-1].observation_id = self.cells[0].observation_id
        self.assertIsNone(self.measure())
        self.cells[-1].observation_id = ObservationId("replacement")
        next(iter(self.raw.values())).query_id = "other"
        self.assertIsNone(self.measure())
