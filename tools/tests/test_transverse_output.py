"""Counterexamples for size, slot and complete visible-raster protection."""

from types import SimpleNamespace as Row
import unittest

from x5crop.domain import Box, FiniteInterval as Span
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_interior_pair import _consistent_chords
from x5crop.detection.photo_geometry.native_interior_pair_conflict import covers_interior_pair
from x5crop.detection.photo_geometry.native_separated_rim import (
    _Rim, _transverse_chords, _transverse_chord_height,
)
from x5crop.detection.photo_geometry.template_bracketed_output import anchored_grid_span
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse


def _ray(x, top=100., bottom=400.):
    def side(value):
        contact = None if value is None else Row(position_px=Span.exact(value))
        return Row(contact=contact, budget_limited=False)
    return Row(trace=x, top=side(top), bottom=side(bottom))


class TransverseHeightTest(unittest.TestCase):
    def setUp(self):
        self.traces = tuple(range(0, 801, 100))
        self.original = tuple(_ray(x, bottom=400. if 100 <= x <= 700 else None) for x in self.traces)
        self.extra = tuple(_ray(x, bottom=400. if 100 < x < 700 else None)
                           for x in _transverse_chords(self.traces, 11))

    def height(self):
        return _transverse_chord_height(self.original, self.extra, Row(frame_height_px=Span(280., 320.)),
                                        _Rim((5, 11, 1), 120, 500))

    def test_all_broad_patches_are_disjoint_and_unpaired_sides_keep_their_vote(self):
        positions = sorted(self.traces + tuple(r.trace for r in self.extra))
        self.assertGreaterEqual(min(b-a for a, b in zip(positions, positions[1:])), 11)
        self.assertTrue(self.height().contains(300.))
        self.original[0].top.contact.position_px = Span.exact(150.)
        self.assertIsNone(self.height())

    def test_no_incomplete_lattice_or_large_hole_between_the_pairs(self):
        full = self.extra
        self.extra = full[:-1]
        self.assertIsNone(self.height())
        self.extra = full
        for ray in self.original+self.extra:
            if 340 < ray.trace < 460:
                ray.bottom.contact = None
        self.assertIsNone(self.height())

    def test_no_size_from_dense_supplements_alone_or_one_missing_region(self):
        originals = self.original
        self.original = tuple(_ray(x, bottom=None) for x in self.traces)
        self.assertIsNone(self.height())
        self.original = originals
        for ray in self.original+self.extra:
            if ray.trace > 535:
                ray.bottom.contact = None
        self.assertIsNone(self.height())

    def test_incomplete_first_photo_can_contradict_the_second(self):
        rim = Row(attempts=(Row(original_rays=self.original, supplemental_rays=()),))
        other = Row(measured_height_px=Span(298., 302.))
        self.assertTrue(_consistent_chords(rim, other, 1))
        self.original[1].bottom.contact.position_px = Span.exact(405.)
        self.assertFalse(_consistent_chords(rim, other, 1))


class TransverseProtectionTest(unittest.TestCase):
    def test_shared_cell_is_required_in_both_outputs_even_if_it_only_intersects_one_ordinal(self):
        def window(a, b):
            polygon = ((a, 0), (a, 60), (b, 60), (b, 0))
            return Row(requested_source_footprint=polygon, required_source_footprint=polygon)

        def cell(x):
            return Row(cell=Box(10, x, 20, x+10))

        roles = Row(compartments=(1, 2), original_witnesses=((Box(10, 95, 15, 107), 1),))
        pair = Row(first_ordinal=4, opposite_rims=(), measured_transverse_rim=Row())
        stock = Row(cores=((90, 100),), chains=((cell(10), cell(120)), (cell(50), cell(160))))
        optical = Row(interior_pair=pair, sustained_stock=stock, bounded_scene_read=Row(shared_wall_cells=((71, 1),)))
        d = Row(direction=1, width_axis=BoundaryAxis.X, connected_optical=optical, roles=roles,
                partition=Row(unassigned=(Row(witness_index=0, intersected_ordinals=(2,)),)))
        p = Row(common_outputs=(window(0, 107), window(94, 200)))
        self.assertTrue(covers_interior_pair(p, d))
        for left, right in ((106, 94), (107, 95)):
            p.common_outputs = window(0, left), window(right, 200)
            self.assertFalse(covers_interior_pair(p, d))

    def test_same_pitch_never_overwrites_an_observation_or_an_independent_advance(self):
        def anchor(name, x):
            return Row(observation_id=name, use=SequenceBindingUse.PHASE_ANCHOR,
                       full_position_interval_px=Span(x-2., x+2.))
        grid = Row(phase_anchor_role_indices=(0, 5), phase_anchor_observation_ids=("a", "b"),
                   retained_direct_constraint_rank=2)
        fit = Row(template=Row(direction=1, roles=tuple(Row(slot_index=i//2) for i in range(6))),
                  role_bindings=(anchor("a", 10), None, None, None, None, anchor("b", 300)),
                  calibrated_nominal_grid_fit_state=grid, phase_lattice_fit=Row(direction=1),
                  pitch_fit=Row(pitch_interval_px=Span(99., 101.)), adjacency_relations=(),
                  model_role_positions_px=[10., 100., 110., 200., 210., 300.])
        broad = Span(0., 400.)
        for i, mid in ((2, 110.), (3, 200.)):
            span = anchored_grid_span(fit, i, broad, end_index=5)
            self.assertAlmostEqual(span.minimum, mid-3., places=5)
            self.assertAlmostEqual(span.maximum, mid+3., places=5)
        self.assertIs(anchored_grid_span(fit, 5, broad, end_index=5), broad)
        fit.model_role_positions_px[3] = 230.
        self.assertIsNone(anchored_grid_span(fit, 3, broad, end_index=5))
        fit.adjacency_relations = (Row(),)
        self.assertIs(anchored_grid_span(fit, 3, broad, end_index=5), broad)
