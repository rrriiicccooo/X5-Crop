"""A disappearing gap has no raster barrier, terminal, or positive role authority."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId as Id
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryEvidenceState
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_material_compartments import (
    NativeCompartmentUnassignedWitness, NativeMaterialCompartment, NativeMaterialPartition,
)
from x5crop.detection.photo_geometry.native_partition_scene_inventory import clear_wall_traces
from x5crop.detection.photo_geometry.native_tapered_stock import (
    _separate_from_neighbor, _shared_extent, measure_tapered_gap, split_tapered_interval,
)
from x5crop.detection.photo_geometry.native_tapered_faces import (
    ReversedFaceConflict, measure_tapered_faces, refute_reversed_face, reversed_raw_face,
)
from x5crop.detection.photo_geometry.template_model import (
    SeparatorRelation, SeparatorRelationKind, SequenceBindingUse as Use,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis as Edge, SeparatorBandMeasurementBasis as Band, SeparatorMaterialPolarity,
)


def budget(visits=10**8):
    return NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class TaperedStockTest(unittest.TestCase):
    def test_wall_contact_protects_both_photos_but_does_not_move_other_measured_traces(self):
        def part(i, lo, hi):
            span = Span(lo, hi)
            return NativeMaterialCompartment(i, span, tuple((t, span) for t in (10, 20, 30)), ())

        original = (part(1, 0, 90), part(2, 110, 190), part(3, 200, 320), part(4, 280, 400))
        broad = (part(1, 0, 115), part(2, 85, 190), part(3, 200, 330), part(4, 270, 400))
        cells = ((Box(8, 85, 10, 115), 0), (Box(22, 85, 23, 115), 1), (Box(9, 270, 12, 330), 0))
        shared = ((42, 1), (77, 1), (81, 3))
        pending = tuple(NativeCompartmentUnassignedWitness(i, sides)
                        for i, sides in enumerate(((1,), (2,), (3, 4))))
        read = Row(geometry=NativeMaterialPartition(original, ()), shared_wall_cells=shared)
        full = NativeMaterialPartition(broad, pending)
        # The first two traces touch a shared cell within the guard (including equality).
        # The interrupted third seam never supplies a clear trace.
        self.assertEqual(clear_wall_traces(read, full, cells, Row(ordinal=3), 2),
                         ((1, 30, Span(0, 90)), (2, 30, Span(110, 190))))
        self.assertEqual(full, NativeMaterialPartition(broad, pending))
        self.assertFalse(clear_wall_traces(read, full, cells, Row(ordinal=3), 8))
        with self.assertRaises(ValueError):
            clear_wall_traces(read, replace(full, unassigned=pending[:-1]), cells, Row(ordinal=3), 2)

    def setUp(self):
        self.source = np.full((500, 101, 3), 1000, dtype=np.uint16)
        self.traces = (10, 30, 50, 70, 90)
        self.query = Row(trace_positions_px=self.traces)
        self.template = Row(count=4, direction=1, frame_width_px=Span(100., 115.))
        self.stock = Row(planes=((1., 0., 0., -1000.),))
        self.runs = ((244, 264), (369, 389))
        self.bands, self.edges, self.raw = [], {}, {}
        for j, traces in enumerate((self.traces, self.traces[::2])):
            ids = []
            keys = []
            for x, polarity in ((120, -1), (129, 1)):
                obs = Id(f'face:{j}:{x}')
                keys.append(obs)
                peaks = tuple(Id(f'p:{j}:{x}:{t}') for t in traces)
                ids.extend(peaks)
                position = Span(x-.5, x+.5)
                self.edges[obs] = Row(observation_id=obs, transition_ids=peaks, trace_coordinates_px=traces,
                    evidence_state=BoundaryEvidenceState.SUPPORT, raw_evidence_group_id=None,
                    measurement_basis=Edge.CROSS_HEIGHT_AGGREGATE if j else Edge.DIRECT_TRACE,
                    polarity=polarity, physical_line_region=PhysicalLineRegion(50., ((float(x), 0.),)),
                    canonical_position_px=x, full_direction_interval_degrees=Span(-1., 1.),
                    full_position_interval_px=position, effective_full_position_interval_px=position,
                    reference_trace_px=50., position_protection_interval_px=None, sequence_connection_constraint=None)
                for k, t in zip(peaks, traces, strict=True):
                    self.raw[k] = Row(transition_id=k, query_id='original', polarity=polarity,
                                      trace_coordinate_px=t, physical_position_interval_px=position)
            self.bands.append(Row(observation_id=Id(f'gap:{j}'), transition_ids=tuple(ids),
                material_support_region_count=2+j, material_regions=(),
                left_edge_observation_id=keys[0], right_edge_observation_id=keys[1],
                evidence_state=BoundaryEvidenceState.SUPPORT, material_polarity=SeparatorMaterialPolarity.DARK,
                measurement_basis=Band.CROSS_HEIGHT_AGGREGATE if j else Band.DIRECT_TRACE, gap_interval_px=Span(7., 11.)))

    def read(self, replay=None, visits=10**8):
        work = budget(visits)
        gap = measure_tapered_gap(self.source if replay is None else None, self.source.shape[:2],
            self.query, self.template, self.runs, ((10, 251, 255),), self.stock, self.bands, self.edges, self.raw,
            4, 1, 30., work, None if replay is None else Row(gap=replay))
        return gap, work

    def test_repeat_colors_must_match_including_every_shared_pixel(self):
        gap, paid = self.read()
        self.assertEqual(gap.ordinal, 1)
        self.assertEqual(len(gap.cores), self.template.count-2)
        checked, work = self.read(gap)
        self.assertEqual((checked, work.steps), (gap, paid.steps))
        self.assertIsNone(self.read(visits=sum(s.value_visit_bound for s in paid.steps)-1)[0])
        altered = replace(gap, original_rgb_hex='0000'+gap.original_rgb_hex[4:])
        self.assertIsNone(self.read(altered)[0])
        self.source[121:129, 70] = 65535
        self.assertIsNone(self.read()[0])

    def signed(self, gap, saved=None, visits=10**8):
        work = budget(visits)
        rails = (np.full(6, 46000), np.full(6, 65535), np.full(3, 50000), np.full(3, 52000))
        faces = measure_tapered_faces(self.source if saved is None else None, self.source.shape[:2],
            self.query, gap, self.bands, self.edges, self.raw, (4, 8, 1), self.stock, rails, work, saved)
        return faces, work.steps

    def signed_gap(self):
        self.source.fill(12000)
        self.source[120:129] = 1000
        return self.read()[0]

    def test_local_strips_require_real_pixels_in_each_region_and_both_exterior_kernels(self):
        gap = self.signed_gap()
        faces, steps = self.signed(gap)
        self.assertTrue(faces.confirmed)
        self.assertEqual(faces.traces, self.traces)
        self.assertEqual(self.signed(gap, faces), (faces, steps))
        self.assertIsNone(self.signed(gap, visits=sum(s.value_visit_bound for s in steps)-1)[0])
        with self.assertRaises(ValueError):
            self.signed(replace(gap, original_rgb_hex='0000'+gap.original_rgb_hex[4:]), faces)
        self.source[120:129, 49] = 12000
        self.assertFalse(self.signed(gap)[0].confirmed)
        self.source[120:129, 49] = 1000
        self.source[130:134, 51] = 1000
        self.assertFalse(self.signed(gap)[0].confirmed)
        self.source[130:138, 51] = 65535
        self.assertFalse(self.signed(gap)[0].confirmed)
        self.source[130:138, 51] = 12000
        self.source[124, 49:52] = 12000
        with self.assertRaises(ValueError):
            self.signed(gap)
        self.assertFalse(self.signed(self.read()[0])[0].confirmed)

    def test_alternate_direct_pair_shared_peaks_or_unmatched_projection_cannot_assign_sides(self):
        gap = self.signed_gap()
        other = Row(**vars(self.bands[0]))
        other.observation_id = Id('other')
        other.right_edge_observation_id = Id('another')
        self.bands.append(other)
        self.assertIsNone(self.signed(gap)[0])
        self.bands.pop()
        self.edges['extra'] = Row(transition_ids=(Id('p:0:129:10'),), physical_line_region=None)
        self.assertIsNone(self.signed(gap)[0])
        self.edges.pop('extra')
        self.raw['p:0:120:50'].physical_position_interval_px = Span(110., 111.)
        self.assertIsNone(self.signed(gap)[0])

    def test_reversed_identity_requires_an_unchanged_direct_anchor_in_every_variant(self):
        gap = self.signed_gap()
        faces, _ = self.signed(gap)
        taper = Row(gap=gap, faces=faces, chains=((1, 2, 3, 4),))
        divider = Row(direction=1, connected_optical=Row(tapered_stock=taper))
        left, right = faces.direct_pair

        def fit(a, b):
            def binding(key):
                if key is None:
                    return None
                line = Row(observation_id=key, physical_line_region=self.edges[key].physical_line_region,
                           physical_position_offset_px=Span.exact(0.), sequence_connection_constraint=None)
                return Row(observation_id=key, use=Use.PHASE_ANCHOR, line_evidence=line)
            return Row(template=self.template, role_bindings=(None, binding(a), binding(b))+(None,)*5,
                       adjacency_relations=())

        def check(*fits, limit=10**5):
            return refute_reversed_face(divider, fits, self.edges, limit)

        bad = fit(right, None)
        claim, cost = check(bad)
        self.assertEqual((claim.observation_id, claim.role_index), (right, 1))
        self.assertIsNone(check(bad, limit=cost-1)[0])
        self.assertEqual(check(fit(None, left))[0].role_index, 2)
        self.assertIsNone(check(fit(left, right))[0])
        self.assertIsNone(check(bad, fit(None, left))[0])
        later = fit(right, None)
        later.role_bindings[1].use = Use.LOCAL_REFINEMENT
        self.assertIsNone(check(bad, later)[0])
        order = (1, left, right)
        self.assertTrue(reversed_raw_face(order, 1, self.edges[right], later.role_bindings[1]))
        self.assertFalse(reversed_raw_face(order, 2, self.edges[right], later.role_bindings[1]))
        later.role_bindings[1].use = Use.PHASE_ANCHOR
        later.role_bindings[1].line_evidence.physical_position_offset_px = Span(-1., 1.)
        self.assertIsNone(check(bad, later)[0])
        self.assertFalse(reversed_raw_face(order, 1, self.edges[right], later.role_bindings[1]))
        later = fit(right, None)
        nominal = SeparatorRelation(1, SeparatorRelationKind.NOMINAL, Span.exact(0.), 0.)
        measured = SeparatorRelation(2, SeparatorRelationKind.NORMAL, Span.exact(0.), 0.,
            Id('band'), Id('end'), Id('start'), Span(2., 8.), 5.)
        later.adjacency_relations = (nominal, measured)
        self.assertEqual(check(bad, later)[0], claim)
        later.adjacency_relations = (replace(measured, relation_ordinal=1),)
        self.assertIsNone(check(bad, later)[0])
        later.adjacency_relations = (nominal, replace(measured, end_edge_observation_id=right))
        self.assertIsNone(check(bad, later)[0])
        later.adjacency_relations = (object(),)
        self.assertIsNone(check(bad, later)[0])
        taper.faces = replace(faces, confirmed=False)
        self.assertIsNone(check(bad)[0])
        with self.assertRaises(ValueError):
            ReversedFaceConflict(1, left, 1, faces.direct_pair, gap.band_ids)

    def test_no_other_query_wrong_sign_missing_region_or_disjoint_lines(self):
        point = self.raw['p:0:120:30']
        point.query_id = 'other'
        self.assertIsNone(self.read()[0])
        point.query_id = 'original'
        point.polarity = 1
        self.assertIsNone(self.read()[0])
        point.polarity = -1
        peer = self.edges['face:1:129']
        peer.physical_line_region = PhysicalLineRegion(50., ((130., 0.),))
        self.assertIsNone(self.read()[0])
        peer.physical_line_region = PhysicalLineRegion(50., ((129., 0.),))
        self.bands[1].transition_ids = tuple(k for k in self.bands[1].transition_ids if not k.endswith(':50'))
        self.assertIsNone(self.read()[0])

    def test_count_and_all_registered_bands_are_required(self):
        self.template.count = 3
        self.assertIsNone(self.read()[0])
        self.template.count = 4
        self.bands.append(self.bands[0])
        self.assertIsNone(self.read()[0])
        self.bands.pop()
        self.bands.pop()
        self.assertIsNone(self.read()[0])

    def test_unmeasured_tips_and_crossing_cells_are_protected_on_both_sides(self):
        gap, _ = self.read()
        self.assertLess(gap.shared.minimum, 119.)
        self.assertGreater(gap.shared.maximum, 130.)
        inner = _shared_extent(gap.paired_bounds, gap.line_bounds, 101, 49., 51.)
        self.assertLess(inner.maximum, gap.shared.maximum)
        original = Span(-.5, 245.)
        pieces = tuple(NativeMaterialCompartment(i, original, ((50, original),), (0, 1, 2) if i == 1 else ())
                       for i in range(1, 4))
        geometry = NativeMaterialPartition(pieces, (NativeCompartmentUnassignedWitness(3, (2,)),))
        cells = tuple((str(i), Box(48, top, 53, top+10)) for i, top in enumerate((50, 118, 196, 250)))
        self.assertIsNone(split_tapered_interval(geometry, gap, cells, 101, budget(1)))
        result = split_tapered_interval(geometry, gap, cells, 101, budget())
        a, b, c, d = result.compartments
        self.assertEqual((a.witness_indices, b.witness_indices), ((0,), (2,)))
        self.assertEqual((a.source_normal_extent_px.maximum, b.source_normal_extent_px.minimum),
                         (gap.shared.maximum, gap.shared.minimum))
        self.assertEqual((c.ordinal, d.ordinal), (3, 4))
        self.assertEqual(tuple(w.intersected_ordinals for w in result.unassigned), ((1, 2), (3,)))
        self.assertEqual(geometry.compartments, pieces)

    def test_secondary_site_must_be_out_of_reach_of_both_neighbors(self):
        def ray(ordinal, top):
            return Row(ordinal=ordinal, cell=Box(48, top, 53, top+4))
        chains = ((ray(1, 10), ray(2, 169)), (ray(1, 23), ray(2, 185)))
        def separated(o, top):
            return _separate_from_neighbor(ray(o, top), chains, 1, self.template.frame_width_px, 2, 101)
        self.assertTrue(separated(1, 34))
        self.assertTrue(separated(2, 159))
        self.assertFalse(separated(1, 56))
        self.assertFalse(separated(2, 138))

    def test_remote_extrema_protect_tips_without_relabeling_distant_cells(self):
        rows = tuple((t, Span(110., 120.)) for t in (10, 50, 90))
        projections = ((-.5, Span(97., 120.)), (10., Span(100., 120.)),
                       (50., Span(108., 122.)), (90., Span(108., 130.)), (100.5, Span(108., 135.)))
        self.assertEqual(_shared_extent(rows, projections, 101), Span(97., 135.))
        inner = _shared_extent(rows, projections, 101, 30., 70.)
        self.assertEqual(inner, Span(104., 126.))
        with self.assertRaises(ValueError):
            _shared_extent(rows, projections, 100)
