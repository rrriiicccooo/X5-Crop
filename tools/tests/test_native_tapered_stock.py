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
from x5crop.detection.photo_geometry.native_tapered_stock import (
    _separate_from_neighbor, _shared_extent, measure_tapered_gap, split_tapered_interval,
)
from x5crop.detection.photo_geometry.observation_types import (
    BoundaryEdgeMeasurementBasis as Edge, SeparatorBandMeasurementBasis as Band, SeparatorMaterialPolarity,
)


def budget(visits=10**8):
    return NativeCompartmentBudget('scan', 'lane', available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class TaperedStockTest(unittest.TestCase):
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
                    measurement_basis=Edge.CROSS_HEIGHT_AGGREGATE if j else Edge.DIRECT_TRACE,
                    polarity=polarity, physical_line_region=PhysicalLineRegion(50., ((float(x), 0.),)),
                    canonical_position_px=x, full_direction_interval_degrees=Span(-1., 1.),
                    full_position_interval_px=position, effective_full_position_interval_px=position,
                    reference_trace_px=50., position_protection_interval_px=None, sequence_connection_constraint=None)
                for k, t in zip(peaks, traces, strict=True):
                    self.raw[k] = Row(transition_id=k, query_id='original', polarity=polarity,
                                      trace_coordinate_px=t, physical_position_interval_px=position)
            self.bands.append(Row(observation_id=Id(f'gap:{j}'), transition_ids=tuple(ids),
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
