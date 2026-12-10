"""Pure physical ledgers for an unchanged enclosing-support parent."""
from dataclasses import FrozenInstanceError, replace
import math
from types import SimpleNamespace
import unittest

from x5crop.domain import FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import (
    PhysicalLineRegion, PhotoBoundaryObservation, RobustLineFitReceipt, SourceCoordinateLine,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.native_support_connection_model import (
    NativeSupportConnectionConstraint, physical_trace_interval_envelope, registered_neighbour_intervals,
)
from x5crop.detection.photo_geometry.robust_line_fit import physical_line_region

QUERY, PARENT = (0, 10, 20, 30, 40), (10, 20, 30)
RAW, EXTENT = (FiniteInterval(14.5, 15.5),) * 3, WorkspaceExtent(100, 100)


def connection(interior=None):
    parent = PhotoBoundaryObservation(
        ObservationId('parent'), BoundaryRole.BOTTOM,
        SourceCoordinateLine(0., 1., 15., FiniteInterval(10., 30.), BoundaryAxis.X),
        RAW[0], 0., FiniteInterval(-3., 3.), 3, 3, 3, 1.,
        tuple(ObservationId(f'transition:{t}') for t in PARENT),
        RobustLineFitReceipt('scipy_least_squares_huber', True, 1, 1, 0., 0.),
        source_spanning_continuous=True, trace_coordinates_px=PARENT,
        trace_position_intervals_px=RAW,
        physical_line_region=physical_line_region(tuple(zip(PARENT, RAW)), .05, 20.),
    )
    neighbour = registered_neighbour_intervals(QUERY, PARENT, interior)
    dense = tuple(t for low, high in neighbour for t in range(low, high))
    traces = tuple(sorted(set((*PARENT, *dense))))
    return NativeSupportConnectionConstraint('connection:parent', parent, 'scope', 'source', EXTENT,
        BoundaryAxis.Y, 'query', QUERY, PARENT, neighbour, traces, (RAW[0],) * len(traces),
        (15,) * len(dense), interior)


def binding(c, **changes):
    p = c.original_observation
    values = dict(observation_id=p.observation_id, role=p.role, evidence='direct',
        conditional_family_ids=(), native_continuity_constraint=None, coarse_native_constraint=None,
        measurement_scope_id=c.measurement_scope_id, physical_line_region=p.physical_line_region,
        trace_coordinates_px=PARENT, trace_position_intervals_px=RAW,
        independent_support_region_count=3, source_spanning_continuous=True, role_authorized=False)
    values.update(changes)
    return SimpleNamespace(**values)


def scope(c, **changes):
    query = SimpleNamespace(query_id=changes.pop('query_id', c.query_id),
        boundary_axis=changes.pop('axis', c.boundary_axis),
        trace_positions_px=changes.pop('query_traces', QUERY))
    return SimpleNamespace(scope_id=changes.pop('scope_id', c.measurement_scope_id),
        domain=SimpleNamespace(source_extent=changes.pop('source_extent', EXTENT),
                               common_interior_px=changes.pop('common_interior_px', c.scope_interior_px)),
        original_top_query=query, original_bottom_query=query,
        registered_trace_coordinates_px=changes.pop('registered', PARENT))


def extrema(ledger, direction):
    a, b = direction
    values = tuple(a * trace + b * endpoint for trace, interval in ledger
                   for endpoint in (interval.minimum, interval.maximum))
    return min(values), max(values)


class NativeSupportConnectionModelContractTest(unittest.TestCase):
    def test_neighbours_are_immediate_and_source_bounded(self):
        self.assertEqual(registered_neighbour_intervals((*QUERY, 50), PARENT), ((0, 11), (30, 41)))
        self.assertEqual(registered_neighbour_intervals((0, 10, 20), (0, 20)), ())
        self.assertEqual(registered_neighbour_intervals((0, 10, 20), (0, 10)), ((10, 21),))
        for query, parent in (((0, 10, 10, 20), (10, 20)), ((0, 20), (10, 20))):
            with self.assertRaises(ValueError):
                registered_neighbour_intervals(query, parent)

    def test_neighbours_cover_only_new_rows_inside_the_same_photo(self):
        interior = FiniteInterval(3.75, 34.2)
        c = connection(interior)
        self.assertEqual(c.trace_intervals_px, ((4, 11), (30, 35)))
        self.assertEqual(c.trace_coordinates_px, tuple(range(4, 11)) + (20,) + tuple(range(30, 35)))
        self.assertEqual(c.dense_peak_source_coordinates_px, (15,) * 12)
        self.assertTrue(c.matches_scope(scope(c)))
        self.assertFalse(c.matches_scope(scope(c, common_interior_px=FiniteInterval(3.8, 34.2))))
        self.assertEqual(registered_neighbour_intervals(QUERY, PARENT, FiniteInterval(10., 30.)), ())
        with self.assertRaises(ValueError):
            replace(c, scope_interior_px=None)
        with self.assertRaises(ValueError):
            registered_neighbour_intervals(QUERY, PARENT, FiniteInterval(10.5, 34.2))

    def test_exact_envelope_keeps_linear_extrema_and_degenerate_domains(self):
        ledger = tuple(zip((0, 1, 2, 3), (FiniteInterval(.3, .9), FiniteInterval(1.1, 1.6),
                        FiniteInterval(.7, 2.2), FiniteInterval(1., 1.5))))
        envelope = physical_trace_interval_envelope(tuple(t for t, _ in ledger), tuple(v for _, v in ledger))
        for direction in ((-3., 2.), (0., 1.), (1., 0.), (.25, -1.5)):
            self.assertEqual(extrema(ledger, direction), extrema(envelope, direction))
        point = (FiniteInterval.exact(3.25),)
        self.assertEqual(physical_trace_interval_envelope((7,), point), ((7, point[0]),))
        segment = tuple(FiniteInterval.exact(v) for v in (1., 3., 5.))
        self.assertEqual(tuple(t for t, _ in physical_trace_interval_envelope((0, 1, 2), segment)), (0, 2))
        flat = (FiniteInterval(3.25, 4.75),) * 3
        self.assertEqual(extrema(tuple(zip((0, 1, 2), flat)), (2., -1.)),
                         extrema(physical_trace_interval_envelope((0, 1, 2), flat), (2., -1.)))
        near = tuple(FiniteInterval.exact(v) for v in (.3, math.nextafter(.3, math.inf), .3))
        self.assertIn((1, near[1]), physical_trace_interval_envelope((0, 1, 2), near))

    def test_complete_parent_and_dense_ledger_cannot_be_dropped(self):
        c = connection()
        self.assertEqual(c.trace_coordinates_px, tuple(range(11)) + (20,) + tuple(range(30, 41)))
        self.assertEqual(c.dense_peak_source_coordinates_px, (15,) * 22)
        positions = list(c.trace_position_intervals_px)
        positions[10] = FiniteInterval(15., 16.)
        for changes in ({'trace_coordinates_px': c.trace_coordinates_px[:-1]},
                {'trace_intervals_px': ((0, 11), (30, 40))},
                {'dense_peak_source_coordinates_px': c.dense_peak_source_coordinates_px[:-1]},
                {'trace_position_intervals_px': tuple(positions)},
                {'parent_registered_trace_coordinates_px': QUERY}):
            with self.assertRaises(ValueError):
                replace(c, **changes)

    def test_parent_scope_and_source_mismatches_never_grant_a_role(self):
        c = connection()
        b = binding(c)
        self.assertTrue(c.matches_binding(b))
        self.assertFalse(b.role_authorized)
        self.assertFalse(hasattr(c, 'role_authorized'))
        for changes in ({'observation_id': ObservationId('other')}, {'role': BoundaryRole.TOP},
                {'evidence': 'indirect'}, {'conditional_family_ids': ('family',)},
                {'native_continuity_constraint': object()}, {'coarse_native_constraint': object()},
                {'measurement_scope_id': 'other'}, {'trace_coordinates_px': (10, 20)},
                {'trace_position_intervals_px': RAW[:2]}, {'independent_support_region_count': 2},
                {'source_spanning_continuous': False}):
            self.assertFalse(c.matches_binding(binding(c, **changes)))
        self.assertTrue(c.matches_scope(scope(c)))
        for changes in ({'scope_id': 'other'}, {'source_extent': WorkspaceExtent(99, 100)},
                {'query_id': 'other'}, {'axis': BoundaryAxis.X}, {'query_traces': (0, 10, 20, 30, 41)},
                {'registered': (10, 20, 31)}, {'registered': (10, 20)}):
            self.assertFalse(c.matches_scope(scope(c, **changes)))
        self.assertEqual((b.role_authorized, c.original_observation.trace_coordinates_px), (False, PARENT))
        with self.assertRaises(FrozenInstanceError):
            c.query_id = 'other'

    def test_partial_span_cannot_use_compaction_and_empty_joint_is_unavailable(self):
        c = connection()
        self.assertIsInstance(c.physical_line_region, PhysicalLineRegion)
        self.assertTrue(c.whole_span_is_covered(FiniteInterval(0., 40.)))
        for span in (None, FiniteInterval(.1, 40.), FiniteInterval(0., 39.9)):
            self.assertFalse(c.whole_span_is_covered(span))
        positions, origins = list(c.trace_position_intervals_px), list(c.dense_peak_source_coordinates_px)
        positions[0], origins[0] = FiniteInterval(49.5, 50.5), 50
        empty = replace(c, trace_position_intervals_px=tuple(positions),
                        dense_peak_source_coordinates_px=tuple(origins))
        with self.assertRaises(ValueError):
            empty.physical_line_region


if __name__ == '__main__':
    unittest.main()
