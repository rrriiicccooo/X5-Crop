"""Verify the terminal mask, retained photo material and both sides of a registered interior line."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_paired_roles import interior_width_conflict
from x5crop.detection.photo_geometry.native_projected_band import StockCrossing, stock_crossing
from x5crop.detection.photo_geometry.native_projected_scan import (
    _all_inside, _observed_positions, _terminal, ProjectedScanProtection,
)
from x5crop.detection.photo_geometry.observation_types import BoundaryEdgeMeasurementBasis as Basis
from x5crop.detection.photo_geometry.native_projected_wall import WallScene, _core, _wall_projection
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_photo_frame_collection import PhotoFrameInterpretationScope
from x5crop.detection.photo_geometry.template_projected_output import projected_originals, projected_transverse
from x5crop.detection.photo_geometry.template_strip_output import StripMemberProtection, strip_review_only
from tools.tests.template_test_support import phase_edge


class ProjectedScanTest(unittest.TestCase):
    def test_crossing_requires_one_thick_path_both_registered_contacts_and_unfilled_pixels(self):
        original = np.ones((16, 420), dtype=bool)
        wall = Record(first=15, material=original, support=FiniteInterval(17.5, 27.5),
                      original_stock_columns=(3, 417))
        good = np.ones(10, dtype=bool)

        def path(contacts=(good, good)):
            return stock_crossing(wall, (55, 210, 350), 3, 2, contacts, 6)

        crossing = path()
        self.assertEqual(crossing.field, FiniteInterval(14.5, 30.5))
        self.assertEqual(crossing.exterior(FiniteInterval(0., 418.)), crossing.field)
        self.assertIsNone(crossing.exterior(FiniteInterval(4., 418.)))
        self.assertIsNone(path((good, np.arange(10) % 2 == 0)))
        original[:, 150:165] = False
        original[6, 150:165] = True
        self.assertIsNone(path())
        original[:] = True
        original[:, 31:49] = False
        original[6, 31:49] = True
        extended = path()
        self.assertLess(extended.exterior(FiniteInterval(0., 418.)).minimum, crossing.field.minimum)
        original[:] = True
        original[7:9, 3:417] = False
        self.assertIsNone(path())
        original[:] = True
        original[:, 3:7] = False
        self.assertIsNone(path())

    def test_original_positions_include_aggregate_peaks_and_require_matching_parent_trace(self):
        edge, other = ObservationId("direct"), ObservationId("support")
        direct = Record(observation_id=edge, transition_ids=(1,), trace_coordinates_px=(8,),
                        sequence_connection_constraint=None, measurement_basis=Basis.DIRECT_WITH_AGGREGATE,
                        aggregate_support_id=other)
        additional = Record(observation_id=other, transition_ids=(2,), trace_coordinates_px=(14,))
        peaks = {i: Record(transition_id=i, trace_coordinate_px=t, physical_position_interval_px=FiniteInterval(a, b))
                 for i, t, a, b in ((1, 8, 22., 28.), (2, 14, 21., 29.))}
        work = Record(reserve=lambda *a, **kw: True)

        def read():
            return _observed_positions((direct,), {edge: direct, other: additional}, peaks, work)

        self.assertEqual(read(), ((edge, FiniteInterval(21., 29.)),))
        peaks[2].trace_coordinate_px += 1
        self.assertFalse(read())
        peaks.pop(2)
        self.assertFalse(read())

    def test_transverse_keeps_both_full_readings_even_outside_the_visible_strip(self):
        peak = Record(trace_coordinates_px=(13,), trace_position_intervals_px=(FiniteInterval(10., 42.),),
                      full_interval_px=FiniteInterval(11., 38.))
        before = Record(trace_coordinates_px=(1,), trace_position_intervals_px=(FiniteInterval(1., 4.),),
                        full_interval_px=FiniteInterval(-2., 6.))
        context = Record(competition=Record(best=Record(direct_bindings=(peak,)),
                                            runner_up=Record(direct_bindings=(before,))))
        self.assertEqual(projected_transverse(self.scan(), context), FiniteInterval(-2., 42.))
        before.trace_position_intervals_px = ()
        self.assertIsNone(projected_transverse(self.scan(), context))

    def test_walls_raw_peaks_source_domain_and_both_canonical_axes_are_binding(self):
        scan = self.scan()
        band = scan.intervals[0][1]
        crossings = tuple(StockCrossing(FiniteInterval(a, a+30.), FiniteInterval(a+6., a+24.), band, 3)
                          for a in (0., 130., 260., 390.))
        scan = replace(scan, crossings=crossings, original_positions=((scan.scanner_edge, FiniteInterval(545., 551.)),))
        with self.assertRaises(ValueError):
            replace(scan, crossings=crossings[:-1])
        with self.assertRaises(ValueError):
            replace(scan, original_positions=scan.original_positions * 2)
        fixed = object()
        placement = Record(width_axis=scan.width_axis, lane_id=scan.lane_id, placement_id="fit",
            source_scan_geometry=Record(fixed_output_size=fixed), sequence_fit=Record(template=Record(direction=1, count=4)))
        originals = tuple(Record(lane_ordinal=i, fixed_size=fixed, source_authority_supported=True,
            source_extent=Record(width=580, height=41), sampling_authority_box=Box(0, 0, 580, 41),
            native_compartment_protection=None, balanced_review_width=False, saturation_facts=(), compartment_window=None,
            sequence_direction=1, width_axis=scan.width_axis, enclosing_support_aperture_risk=None,
            envelope=Record(placement_id="fit", lane_id=scan.lane_id, canonical_source_footprint=((x+4., 2.),)),
            mandatory_source_footprint=((x, 1.), (x+150., 39.), (x+150., 1.)))
            for i, x in enumerate((0., 130., 260., 390.), 1))
        guard = StripMemberProtection(scan, (*scan.chambers[:-1], FiniteInterval(390., 551.)),
            tuple(row.mandatory_source_footprint for row in originals), transverse=band)
        self.assertTrue(projected_originals(scan, placement, originals, guard.intervals))
        self.assertFalse(replace(guard, original_lengths=scan.chambers).intervals)
        self.assertFalse(replace(guard, transverse=FiniteInterval(1., 40.)).intervals)
        self.assertFalse(replace(guard, original_lengths=(FiniteInterval(1., 160.), *scan.chambers[1:])).intervals)
        for point in ((161., 2.), (4., 40.1)):
            originals[0].envelope.canonical_source_footprint = (point,)
            self.assertFalse(projected_originals(scan, placement, originals, guard.intervals))
        originals[0].envelope.canonical_source_footprint = ((4., 2.),)
        originals[0].mandatory_source_footprint = ((-.6, 3.),)
        self.assertFalse(projected_originals(scan, placement, originals, guard.intervals))

    def test_wall_core_preserves_two_guards_and_stays_in_the_original_read(self):
        b = Box(12, 102, 19, 127)
        self.assertEqual(_core(b, 100, False, 30, 6, 3), Box(12, 112, 19, 115))
        self.assertEqual(_core(b, 130, True, 30, 6, 3), Box(12, 115, 19, 118))
        self.assertIsNone(_core(b, 100, False, 25, 6, 3))
        self.assertIsNone(_core(b, 130, True, 30, 13, 3))
        self.assertIsNone(_core(b, 103, False, 30, 6, 3))

    def test_direct_peak_conflict_needs_the_exact_trace_a_second_region_and_every_model(self):
        traces = (0, 10, 20, 30, 40, 50, 60)
        site = WallScene(50, ObservationId("original"), Box(48, 80, 53, 85), True, 2)
        yes, wide = FiniteInterval(100., 102.), FiniteInterval(79., 102.)

        def check(pairs, model=yes, scene=site):
            return _wall_projection(scene, False, 30., model, pairs, traces, .01, .07, 5)

        self.assertIsNone(check(((10, wide), (40, wide), (50, yes))))
        self.assertIsNone(check(((10, yes), (30, yes), (50, wide))))
        self.assertIsNone(check(((10, yes), (30, wide), (50, yes)), model=wide))
        self.assertIsNone(check(((10, yes), (30, wide), (50, FiniteInterval(112., 113.)))))
        span, forcing = check(((10, yes), (30, wide), (50, yes)))
        self.assertEqual(forcing, (10, 50))
        self.assertGreater(span.minimum, 94.5)
        self.assertEqual(check(((10, yes), (30, yes), (50, yes)))[1], ())
        outside = replace(site, trace=150, cell=Box(148, 80, 153, 85))
        self.assertIsNone(check(((10, yes), (30, yes), (50, yes)), scene=outside))
        high_site = replace(site, cell=Box(48, 119, 53, 124))
        high = _wall_projection(high_site, True, 30., yes,
            ((10, yes), (30, FiniteInterval(100., 125.)), (50, yes)), traces, .01, .07, 5)
        self.assertEqual(high[1], (10, 50))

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

    def scan(self):
        normal = FiniteInterval(0., 40.)
        spans = tuple((FiniteInterval(x, x+160.), normal) for x in (0., 130., 260., 390.))
        walls = tuple(FiniteInterval(x, x+30.) for x in (130., 260., 390.))
        width = Record(source_id="source", lane_id="lane", separator_material_ids=(ObservationId("width"),))
        scan = ProjectedScanProtection("source", "lane", BoundaryAxis.X, (580, 41), spans, walls,
            (ObservationId("top"), ObservationId("bottom")), FiniteInterval(32., 36.), width,
            (0,), ObservationId("end"), 5)
        return scan

    def test_failed_review_height_does_not_block_a_complete_independent_scan(self):
        scan = self.scan()
        divider = Record(source_id="source", lane_id="lane", direction=1, width_axis=BoundaryAxis.X,
                         partition=Record(unassigned=()), roles=Record(compartments=(None,)*4),
                         source_shape=scan.source_shape, connected_optical=Record(projected_scan=Record(protection=scan)))
        common = Record(placement_id="h", budget_supported=False, photo_frame_cross=Record(
            interpretation_scope=PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW))
        authority = Record(placement_id="h", state=EvidenceState.SUPPORTED)
        self.assertTrue(strip_review_only(divider, common, authority))
        common.budget_supported = True
        self.assertFalse(strip_review_only(divider, common, authority))
        common.budget_supported = False
        authority.placement_id = "other"
        self.assertFalse(strip_review_only(divider, common, authority))
        authority.placement_id = "h"
        divider.partition.unassigned = (1,)
        self.assertFalse(strip_review_only(divider, common, authority))
        divider.partition.unassigned = ()
        divider.width_axis = BoundaryAxis.Y
        self.assertFalse(strip_review_only(divider, common, authority))

    def test_partial_line_requires_all_peaks_opposite_models_and_corner_clearance(self):
        scan = self.scan()
        with self.assertRaises(ValueError):
            replace(scan, walls=(FiniteInterval(131., 160.), *scan.walls[1:]))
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
            self.assertEqual(conflict.source_extent_px, scan.intervals[1][0])
            self.assertIsNone(check(budget=charge-1)[0])
            self.assertIsNone(check(opposite=limit)[0])
            self.assertIsNone(check(minimum=89.)[0])
            raw[ids[0]] = (5, FiniteInterval(x-35., x+35.))
            self.assertIsNone(check()[0])
            del raw[ids[0]]
            self.assertIsNone(check()[0])
