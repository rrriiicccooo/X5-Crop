"""Independent stock evidence must close both faces without altering an existing role."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval as Span, ObservationId
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_film_material import paired_stock_color_planes
from x5crop.detection.photo_geometry.native_raster_divider_contact import RasterDividerContact, RasterDividerWall
from x5crop.detection.photo_geometry.native_raster_stock_extension import (
    StockSeparation, balanced_stock_limits, measure_raster_stock_extensions, plan_stock_pairs,
)


class StockExtensionTest(unittest.TestCase):
    def setUp(self):
        self.traces = (6, 14, 22)
        self.rgb = np.full((160, 32, 3), 130, np.uint16)
        self.palette = (62001, 62002, 62003)
        self.rgb[:, -5:] = self.palette
        self.planes = np.asarray(paired_stock_color_planes(self.rgb[:1, 0].astype(float)))
        contact = RasterDividerContact((70, 80), False, self.palette, ((0, 5, 0),) * 10)
        self.wall = RasterDividerWall(70, np.ones((10, 32), dtype=bool), contact)
        self.roles = Row(compartments=(Row(witness_indices=(0, 1, 2), source_normal_extent_px=Span(-.5, 69.5)),
                                       Row(witness_indices=(3, 4, 5), source_normal_extent_px=Span(79.5, 159.5))),
            original_witnesses=tuple((Box(x, y, x+1, y+1), region) for y in (27, 104)
                                     for region, x in enumerate(self.traces)))
        band = Row(material_support_region_count=3, observation_id=ObservationId('stock'))
        raw = {}
        def edge(name, position, polarity):
            ids = tuple(ObservationId(f'{name}-{t}') for t in self.traces)
            for key, trace in zip(ids, self.traces, strict=True):
                raw[key] = Row(trace_coordinate_px=trace, physical_position_interval_px=Span.exact(position),
                               polarity=polarity)
            return Row(observation_id=ObservationId(name), trace_coordinates_px=self.traces, transition_ids=ids,
                full_direction_interval_degrees=Span.exact(0.), reference_trace_px=14., polarity=polarity,
                effective_full_position_interval_px=Span.exact(position),
                physical_line_region=PhysicalLineRegion(14., ((position, 0.),)))
        self.pair = (0, band, edge('left', 56., -1), edge('right', 92., 1), 75)
        self.raw = raw

    def read(self, *, saved=None, visits=10**7):
        work = NativeCompartmentBudget('source', 'lane', available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=10**7)
        pairs = plan_stock_pairs(self.rgb.shape[1], self.traces, (self.pair,), (self.wall,), ((55, 95),),
                                 self.raw, (3, 5, 2), work)
        return measure_raster_stock_extensions(self.rgb if saved is None else None, self.rgb.shape[:2],
            self.traces, pairs, (self.wall.contact,), (3, 5, 2),
            self.planes, self.roles, work, replay=saved)

    def test_both_wings_require_the_original_scanner_and_the_same_photos(self):
        read, = self.read()
        self.assertEqual(read.separation, Span(66.5, 82.5))
        self.assertEqual(self.read(saved=(read,)), (read,))
        with self.assertRaises(ValueError):
            self.read(saved=(replace(read, separation=Span(64., 83.)),))
        self.assertFalse(self.read(visits=1))
        self.rgb[80:83, -5:] = (64000, 64000, 64000)
        self.assertIsNone(self.read()[0].separation)
        self.rgb[80:83, -5:] = self.palette
        self.roles.original_witnesses = ((Box(6, 67, 7, 68), 0), *self.roles.original_witnesses[1:])
        self.assertIsNone(self.read()[0].separation)

    def test_opposite_peak_or_corner_intersecting_the_wall_vetoes_the_read(self):
        left = self.pair[2]
        point = self.raw[left.transition_ids[0]]
        point.polarity = 1
        self.assertFalse(self.read())
        point.polarity = -1
        left.full_direction_interval_degrees = Span(-45., 0.)
        self.assertFalse(self.read())
        left.full_direction_interval_degrees = Span.exact(0.)
        point.physical_position_interval_px = Span(54., 69.)
        self.assertFalse(self.read())

    def test_only_registered_wider_side_can_shrink_and_never_below_the_target(self):
        pair = self.pair[2:4]
        ext = StockSeparation(0, tuple(p.observation_id for p in pair), Span(66.5, 82.5))
        measured = (Span(0., 69.5), Span(79.5, 149.))
        prior = (Span(1., 65.), Span(84., 148.))
        for order in (1, -1):
            fit = Row(template=Row(direction=order), role_bindings=(None, *pair, None)[::order])
            def restrict(anchors, target):
                return balanced_stock_limits(measured, anchors, fit, (ext,), target)
            self.assertEqual(restrict(prior, 67.), (Span(0., 67.5), Span(81.5, 149.)))
            self.assertEqual(restrict(prior, 70.), measured)
            self.assertEqual(restrict((Span(8., 68.), Span(80., 140.)), 60.), measured)
            fit.role_bindings = (None, None, None, None)
            self.assertEqual(restrict(prior, 60.), measured)
