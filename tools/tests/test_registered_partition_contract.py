"""Measured film-base cells may bound a missing face without moving an observed edge."""

from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.model import PositionSource
from x5crop.detection.photo_geometry.template_feasible_geometry import _direct_sequence_solutions
from x5crop.detection.photo_geometry.template_model import SeparatorRelation, SeparatorRelationKind
from x5crop.detection.photo_geometry.template_nominal_grid_authority import _minimum_anchor_error
from x5crop.detection.photo_geometry.template_output import _measured_opposite_extent
from x5crop.detection.photo_geometry.template_phase_output import (
    connected_partition_limits, partition_fit_cost, partition_fit_limits, registered_opposite_support,
)


class RegisteredPartitionTest(unittest.TestCase):
    def test_connected_scene_refit_preserves_open_ends_and_every_measured_position(self):
        spans = tuple(FiniteInterval(x, x+100.) for x in (0., 110., 220.))
        parts = tuple(Record(source_normal_extent_px=s, original_trace_bounds=tuple(
            (t, s) for t in (0, 50, 100))) for s in spans)
        bounds = tuple(Record(extent=Box(10, x+5, 90, x+95)) for x in (0, 110, 220))
        optical = Record(scene_bounds=bounds, divider_rgb_hex=('a', 'b'), connected_rails=object(),
                         partition_scenes=object())
        for direction in (1, -1):
            divider = Record(connected_optical=optical, partition=Record(unassigned=()),
                roles=Record(connected_scene_sides=True, compartments=parts, direction=direction,
                             optical_grid_limits=(), scan_end_faces=None))
            edge = Record(full_position_interval_px=FiniteInterval(90., 98.))
            fit = Record(role_bindings=(None, edge, None, None, None, None)[::direction],
                phase_lattice_fit=Record(integer_slot_offset=0, authority=Record(cycle_origin_px=0.)),
                template=Record(count=3, direction=direction, pitch_px=FiniteInterval.exact(110.),
                                frame_width_px=FiniteInterval.exact(100.)),
                adjacency_relations=(), calibrated_nominal_grid_fit_state=None,
                model_full_role_intervals_px=(FiniteInterval(-40., 360.),)*6)
            result = connected_partition_limits(divider, fit)[::direction]
            self.assertLess(result[0].minimum, -40.)
            self.assertGreater(result[2].maximum, 360.)
            self.assertEqual(result[1], spans[1])
            divider.partition.unassigned = ('missing',)
            self.assertFalse(connected_partition_limits(divider, fit))
            divider.partition.unassigned = ()
            edge.full_position_interval_px = FiniteInterval(90., 101.)
            self.assertFalse(connected_partition_limits(divider, fit))

    def test_all_direct_positions_and_exterior_overrun_survive_in_both_directions(self):
        spans = tuple(FiniteInterval(x, x+100.) for x in (0., 110., 220.))
        zero = FiniteInterval.exact(0.)
        measured = SeparatorRelation(1, SeparatorRelationKind.NORMAL, zero, 0.,
            ObservationId("band"), ObservationId("end"), ObservationId("start"), FiniteInterval.exact(10.), 10.)
        nominal = SeparatorRelation(2, SeparatorRelationKind.NOMINAL, zero, 0.)
        for direction in (1, -1):
            parts = tuple(Record(source_normal_extent_px=s, original_trace_bounds=tuple(
                (t, s) for t in (0, 50, 100))) for s in spans)
            ends = Record(photo_limits=spans, shared_contacts=())
            raster = Record(ends=ends, scene_parents=tuple(range(9)))
            divider = Record(connected_optical=Record(raster_texture=raster),
                roles=Record(compartments=parts, direction=direction, optical_grid_limits=()),
                partition=Record(compartments=parts, unassigned=()))
            fit = Record(role_bindings=(None,)*6, phase_lattice_fit=Record(integer_slot_offset=0,
                authority=Record(cycle_origin_px=0.)), template=Record(count=3, direction=direction,
                pitch_px=FiniteInterval.exact(110.), frame_width_px=FiniteInterval.exact(100.)))

            def limits():
                return partition_fit_limits(divider, fit, (measured, nominal))

            self.assertGreater(partition_fit_cost(divider, fit), 0)
            result = limits()
            self.assertLess(result[::direction][0].minimum, 0.)
            self.assertGreater(result[::direction][-1].maximum, 320.)
            self.assertEqual(registered_opposite_support(divider, result, 2), (spans[1], FiniteInterval(0., 100.)))
            self.assertFalse(partition_fit_limits(divider, fit, (nominal,)))
            ends.shared_contacts = (1,)
            self.assertFalse(limits())
            ends.shared_contacts = ()
            ends.photo_limits = (spans[0], FiniteInterval(100., 210.), spans[2])
            self.assertFalse(limits())
            ends.photo_limits = spans
            fit.role_bindings = (None, None, Record(full_position_interval_px=FiniteInterval(109., 120.)), None, None, None)
            self.assertFalse(limits())
            fit.role_bindings = (None,)*6
            parts[1].original_trace_bounds = parts[1].original_trace_bounds[1:]
            self.assertFalse(limits())

    def test_only_the_translated_opposite_uses_the_cell_and_keeps_corner_tilt(self):
        boundary = Record(position_source=PositionSource.INFERRED_SEQUENCE, canonical_position_px=140.,
            reference_trace_px=50., line_evidence=Record(physical_position_offset_px=FiniteInterval(90., 100.)))
        extent = FiniteInterval(80., 220.)

        def project():
            return _measured_opposite_extent(boundary, extent, .1, FiniteInterval(105., 195.),
                FiniteInterval(0., 100.), (FiniteInterval(100., 200.), FiniteInterval(10., 90.)))

        self.assertEqual(project(), FiniteInterval(99., 201.))
        boundary.reference_trace_px = 10.
        self.assertEqual(project(), extent)
        boundary.reference_trace_px = 50.
        boundary.position_source = PositionSource.OBSERVED_TRANSITION
        self.assertEqual(project(), extent)
        boundary.position_source = PositionSource.INFERRED_SEQUENCE
        boundary.line_evidence.physical_position_offset_px = FiniteInterval.exact(0.)
        self.assertEqual(project(), extent)

    def test_direct_anchor_extremes_cannot_be_trimmed_by_a_measured_cell(self):
        for sign in (1, -1):
            direct = Record(position_source=PositionSource.OBSERVED_TRANSITION, reference_trace_px=50.,
                full_position_interval_px=FiniteInterval(200., 210.))
            opposite = Record(position_source=PositionSource.INFERRED_SEQUENCE, reference_trace_px=50.,
                canonical_position_px=105.)
            start, end = (opposite, direct)[::sign]
            placement = Record(frames=(Record(start=start, end=end),), sequence_fit=Record(
                template=Record(direction=sign), pitch_fit=Record(frame_width_px=FiniteInterval(90., 110.))))

            def project(cell):
                vertices, _ = _direct_sequence_solutions(placement, 0, measured_cell=cell)
                return tuple(v[::sign] for v in vertices)

            full = project(None)
            self.assertEqual(min(x for x, y in full), 90.)
            restricted = project(FiniteInterval(100., 220.))
            self.assertEqual(min(x for x, y in restricted), 100.)
            self.assertEqual({y for x, y in restricted}, {200., 210.})
            opposite.canonical_position_px = 115.
            self.assertEqual(project(FiniteInterval(115., 220.)), full)
            opposite.canonical_position_px = 105.
            opposite.reference_trace_px = 51.
            self.assertEqual(project(FiniteInterval(100., 220.)), full)

    def test_minimax_representative_obeys_hard_limits(self):
        expression = Record(constant=0., coefficients=np.array([1.]))
        anchors = tuple(Record(role_index=0, coordinate_px=x) for x in (20., 80.))
        for cap, expected in ((100., 50.), (40., 40.)):
            point = _minimum_anchor_error([np.array([1.])], [cap], ((0., 100.),), (expression,), anchors)
            self.assertEqual(tuple(point), (expected,))
