"""Dark minima may schedule reads. Only full independent scene chains may rule out an order."""

from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.domain import Box, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_connected_divider_ordinals import ConnectedDividerOrdinalRead
from x5crop.detection.photo_geometry.native_guarded_scene_rays import GuardedSceneRay
from x5crop.detection.photo_geometry.native_material_compartments import (
    NativeMaterialCompartment, NativeMaterialPartition,
)
from x5crop.detection.photo_geometry.native_sustained_stock import (
    SustainedStockRead, _expand_partition, _possible_cells, _read_extremes, _single_schedule,
    stripe_workspace, sustained_stock_plan,
)


class SustainedStockTest(unittest.TestCase):
    query = NS(trace_positions_px=(2, 10, 18), boundary_axis_scale_px_per_mm=PositiveInterval(19., 20.))
    template = NS(frame_width_px=PositiveInterval(100., 110.), count=3)
    spans = ((120, 164), (200, 220), (254, 298))
    cores = ((140, 160), (270, 290))

    @staticmethod
    def budget(limit=10**8):
        return NativeCompartmentBudget('source', 'lane', available_value_visits=limit,
                                       maximum_temporary_bytes=10**8, persistent_input_bytes=0)

    def test_minimum_is_sustained_registered_and_all_rows_original(self):
        intervals = ((50, 160),)
        self.assertIsNone(stripe_workspace(self.query, intervals, self.budget(1)))
        self.assertIsNone(stripe_workspace(self.query, intervals*2, self.budget()))
        profile = stripe_workspace(self.query, intervals, self.budget())
        def measure(windows=((10, 144, 150),), limit=10**8):
            return sustained_stock_plan(self.query, (420, 20), self.template,
                self.spans, windows, 2, 50, profile, 65, self.budget(limit))
        self.assertFalse(measure())
        profile[:] = 36000
        profile[:, 10] = 0
        profile[0, 20:30] = 55000
        profile[1:, 20:30] = 8000
        profile[:, 85:95] = 9000
        self.assertEqual(measure(), ((self.spans[0], self.spans[2]), self.cores))
        self.assertFalse(measure(((2, 144, 148), (10, 160, 162))))
        self.assertFalse(measure(limit=1))
        profile[0, 54] = 2*65535+1
        self.assertFalse(measure())

    def test_both_extrema_must_agree_and_the_read_must_span_the_strip(self):
        width = self.template.frame_width_px
        def schedule(sites):
            return _single_schedule(sites, 3, width, 65)
        self.assertEqual(schedule(self.cores), self.cores)
        self.assertFalse(schedule(self.cores[:1]))
        self.assertFalse(schedule(((100, 120), *self.cores)))
        self.assertFalse(schedule((*self.cores, (400, 420))))
        self.assertFalse(schedule((self.cores[0], (401, 421))))

    @staticmethod
    def chains():
        return tuple(tuple(GuardedSceneRay(i, 10, ObservationId(f"cell:{y}"),
            Box(8, y, 13, y+5), 1, "00", True) for i, y in enumerate(rows, 1))
            for rows in ((10, 150, 290), (30, 170, 310)))

    def test_independent_cells_no_new_exterior_or_positive_role_authority(self):
        first, last = self.chains()
        read = SustainedStockRead(self.spans, self.cores, ("00",)*6, (first, last))
        for changed in (first, (replace(last[0], separate_from_stock=False), *last[1:]),
                        (replace(last[0], scene_parent_id=first[0].scene_parent_id), *last[1:])):
            with self.assertRaises(ValueError):
                replace(read, chains=(first, changed))
        with self.assertRaises(ValueError):
            replace(read, cores=((130, 170), self.cores[1]))
        with self.assertRaises(ValueError):
            replace(read, runs=self.spans[::-1])
        optical = ConnectedDividerOrdinalRead(NS(observation_id='donor'), '00', ('00', '00'), ((), ()), None,
            bounded_scene_read=NS(), ordered_literal_origins=('donor',), sustained_stock=read)
        with self.assertRaises(ValueError):
            replace(optical, exact_exterior_anchors=(NS(trace_px=1),))
        with self.assertRaises(ValueError):
            replace(optical, terminal_width=NS())

    def test_keep_full_tilted_reach_on_each_trace_and_reject_an_extra_photo(self):
        old = FiniteInterval(-120., 45.)
        part = NativeMaterialCompartment(1, old, ((2, old), (10, FiniteInterval(4., 200.))), (0,))
        partition = NativeMaterialPartition((part,), ())
        a, b = (chain[0] for chain in self.chains())
        expanded = _expand_partition(partition, ((a,), (b,)), 100.).compartments[0]
        self.assertEqual(expanded.source_normal_extent_px, FiniteInterval(-120., 114.5))
        self.assertEqual(expanded.original_trace_bounds[1][1], FiniteInterval(-70.5, 200.))
        extra = replace(b, cell=Box(8, 116, 13, 121))
        self.assertIsNone(_expand_partition(partition, ((a,), (extra,)), 100.))

    def test_lazy_search_replays_each_patch_once_and_never_uses_an_unpaid_prefix(self):
        first, last = self.chains()
        rays = {r.cell: r for r in first+last}
        cells = tuple((r.scene_parent_id, r.cell) for pair in zip(first, last) for r in pair)
        parts = tuple(NS(ordinal=i+1, witness_indices=(2*i, 2*i+1)) for i in range(3))
        args = parts, cells, self.query.trace_positions_px
        groups = _possible_cells(*args, 110.)
        self.assertFalse(_possible_cells(*args, 135.))
        seen = set()
        def read(batch, saved):
            boxes = [r[3] for r in batch]
            self.assertTrue(seen.isdisjoint(boxes))
            seen.update(boxes)
            colors = tuple(str(b.top) for b in boxes)
            if saved is not None:
                self.assertEqual(saved, colors)
            return colors, [rays[b] for b in boxes]
        actual = _read_extremes(groups, 110., self.query, read, None)
        self.assertEqual(seen, set(rays))
        seen.clear()
        self.assertEqual(_read_extremes(groups, 110., self.query, read, NS(original_cells=actual[0])), actual)
        seen.clear()
        with self.assertRaises(ValueError):
            _read_extremes(groups, 110., self.query, read, NS(original_cells=(*actual[0], '00')))
        self.assertIsNone(_read_extremes(groups, 110., self.query, lambda *_: None, None))
