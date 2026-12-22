"""Verify the terminal mask, retained photo material and both sides of a registered interior line."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_paired_roles import interior_width_conflict
from x5crop.detection.photo_geometry.native_projected_scan import _all_inside, _terminal, ProjectedScanProtection
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from tools.tests.template_test_support import phase_edge


class ProjectedScanTest(unittest.TestCase):
    def test_terminal_covers_every_departure_and_requires_signed_overlap(self):
        mask = np.ones((30, 40), dtype=bool)
        mask[17:, 8:32] = False
        field = Record(columns=(10, 82), transverse=FiniteInterval(5.5, 33.5))
        depths = ((16, 18),)*3

        def read(signed=depths):
            return _terminal(mask, field, 100, (10, 20, 30), signed, 2, 8)

        self.assertEqual(read(), 84.5)
        self.assertIsNone(read(((16, 18), (18, 19), (16, 18))))
        mask[13, 21] = False
        self.assertEqual(read(), 88.5)
        mask[-1, 32] = False
        self.assertIsNone(read())
        mask[-1, 32] = True
        field.columns = (10, 77)
        self.assertIsNone(read())

    def test_leading_cut_cannot_remove_other_witnesses_or_measured_cells(self):
        spans = tuple((FiniteInterval(x, x+100.), FiniteInterval(0., 40.)) for x in (10., 100.))
        items = tuple((Box(10, x, 20, x+4),) for x in (1, 50, 150))
        roles = Record(compartments=(Record(ordinal=1, witness_indices=(0, 1)),
                                     Record(ordinal=2, witness_indices=(2,))), original_witnesses=items)
        row = tuple(Record(ordinal=i, cell=items[i][0]) for i in (1, 2))
        site = Record(role_index=2, positive=row[1].cell)
        texture = Record(projected_width=Record(sites=(site,)), confirmed=row,
                         projected_ends=Record(chains=(row, row)), connected_scene=Record(sites=row[1:]))
        self.assertTrue(_all_inside(spans, roles, texture, (0,)))
        for cuts in ((), (0, 1), (0, 2), (1,)):
            self.assertFalse(_all_inside(spans, roles, texture, cuts))
        site.positive = Box(10, 100, 20, 110)
        self.assertFalse(_all_inside(spans, roles, texture, (0,)))

    def test_partial_line_requires_all_peaks_opposite_models_and_corner_clearance(self):
        normal = FiniteInterval(0., 40.)
        spans = tuple((FiniteInterval(x, x+160.), normal) for x in (0., 130., 260., 390.))
        walls = tuple(FiniteInterval(x, x+30.) for x in (130., 260., 390.))
        width = Record(source_id="source", lane_id="lane", separator_material_ids=(ObservationId("width"),))
        scan = ProjectedScanProtection("source", "lane", BoundaryAxis.X, (580, 41), spans, walls,
            (ObservationId("top"), ObservationId("bottom")), FiniteInterval(32., 36.), width,
            (0,), ObservationId("end"), 5)
        with self.assertRaises(ValueError):
            replace(scan, walls=(FiniteInterval(131., 160.), *walls[1:]))
        traces = (5, 10, 15, 20, 25, 30, 35)
        ids = tuple(ObservationId(f"peak:{t}") for t in traces[:4])
        part = Record(ordinal=2, source_normal_extent_px=FiniteInterval(160., 260.),
                      original_trace_bounds=tuple((t, FiniteInterval(160., 260.)) for t in traces))
        angle = FiniteInterval(-1., 1.)
        for index, x, far, limit in ((3, 213., 90., 125.), (2, 207., 330., 295.)):
            region = PhysicalLineRegion(20., ((x, 0.),))
            edge = replace(phase_edge("edge", x), reference_trace_px=20., transition_ids=ids,
                trace_coordinates_px=traces[:4], physical_line_region=region, canonical_direction_degrees=0.,
                fit_direction_interval_degrees=angle, full_direction_interval_degrees=angle)
            raw = {k: (t, FiniteInterval(x-.1, x+.1)) for k, t in zip(ids, traces[:4], strict=True)}
            roles = Record(direction=1, compartments=(None, part, None, None), original_scene_rays=(object(),),
                positions_by_transition=raw, paired_scene_parents=tuple(range(12)))
            line = Record(observation_id=edge.observation_id, reference_trace_px=20., physical_line_region=region,
                sequence_connection_constraint=None, physical_position_offset_px=FiniteInterval.exact(0.),
                fit_direction_interval_degrees=angle)
            binding = Record(observation_id=edge.observation_id, use=SequenceBindingUse.PHASE_ANCHOR,
                             line_evidence=line, full_position_interval_px=edge.full_position_interval_px)
            bindings = [None]*8
            bindings[index] = binding

            def check(opposite=far, minimum=110., budget=100000):
                models = [FiniteInterval(0., 550.)]*8
                models[index] = edge.full_position_interval_px
                models[index ^ 1] = FiniteInterval.exact(opposite)
                w = PositiveInterval(minimum, 120.)
                fit = Record(template=Record(count=4, direction=1, frame_width_px=w),
                             pitch_fit=Record(frame_width_px=w), role_bindings=tuple(bindings),
                             model_full_role_intervals_px=tuple(models), adjacency_relations=())
                return interior_width_conflict(roles, (fit,), edge, index, guard=5, work_limit=budget,
                                               raster_height=41, projected=scan)

            conflict, charge = check()
            self.assertEqual(conflict.crossing.traces, traces[:4])
            self.assertEqual(conflict.source_extent_px, spans[1][0])
            self.assertIsNone(check(budget=charge-1)[0])
            self.assertIsNone(check(opposite=limit)[0])
            self.assertIsNone(check(minimum=89.)[0])
            raw[ids[0]] = (5, FiniteInterval(x-35., x+35.))
            self.assertIsNone(check()[0])
            del raw[ids[0]]
            self.assertIsNone(check()[0])
