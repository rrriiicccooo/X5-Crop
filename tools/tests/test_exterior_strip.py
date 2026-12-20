"""Keep the scanner opening separate from photo support and preserve every ambiguous wall."""

from dataclasses import replace
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval as Span
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_exterior_strip import (
    ExteriorStripProtection, _last_column, _opening, _wall_intervals,
)
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_phase_output import CommonPhaseOutput, _common_phase_boundary_use
from x5crop.detection.photo_geometry.template_strip_output import (
    StripMemberProtection, enclosing_obligations, strip_history_bounds, strip_witnesses_covered,
)


class ExteriorStripTests(unittest.TestCase):
    def setUp(self):
        self.normal = Span(5., 155.)
        self.scan = ExteriorStripProtection("source", "lane", BoundaryAxis.X, (800, 160),
            tuple((Span(i, i+154.), self.normal) for i in (278., 430., 580.)), ("top", "bottom"), Span(120., 140.),
            2, Span(280., 284.), Span(701., 725.), (Span(421., 434.), Span(572., 585.)), (1, 3), (1,))

    def test_opening_needs_a_single_wide_path_and_every_original_pixel(self):
        mask = np.zeros((32, 160), bool)
        mask[3:27] = True
        cells = (Box(40, 110, 55, 120), Box(80, 112, 90, 122))
        self.assertTrue(_opening(mask, 100, cells, 6, 2))
        mask[14, 51] = False
        self.assertFalse(_opening(mask, 100, cells, 6, 2))
        mask[14, 51] = True
        mask[4:27, 60] = False
        self.assertFalse(_opening(mask, 100, cells, 6, 2))
        mask[4:27, 60] = True
        mask[14] = False
        self.assertFalse(_opening(mask, 100, cells, 6, 2))
        mask[14] = True
        mask[:, -1] = False
        self.assertFalse(_opening(mask, 100, cells, 6, 2))

    def test_no_credit_for_a_cell_outside_the_opening_or_on_a_thin_spur(self):
        mask = np.zeros((40, 160), bool)
        mask[:12] = True
        mask[25:29, 20:50] = True
        mask[:25, 30] = True
        self.assertFalse(_opening(mask, 100, (Box(20, 125, 50, 129),), 6, 2))
        mask[22:34, 20:50] = True
        self.assertFalse(_opening(mask, 100, (Box(20, 125, 50, 129),), 6, 2))
        self.assertFalse(_opening(mask, 100, (Box(20, 98, 50, 105),), 6, 2))

    def test_opposite_wall_obligation_only_retires_across_a_separate_through_component(self):
        mask = np.ones((62, 100), bool)
        wall = Row(first=150, material=mask)
        parts = (Row(source_normal_extent_px=Span(-.5, 166.5)), Row(source_normal_extent_px=Span(195.5, 410.5)))
        scene = Row(geometry=Row(compartments=parts))
        witnesses = ((Box(15, 154, 30, 166), 0), (Box(30, 196, 45, 208), 1))
        partition = Row(unassigned=(Row(witness_index=0, intersected_ordinals=(1,)),
                                    Row(witness_index=1, intersected_ordinals=(2,))))

        def bounds():
            return _wall_intervals((wall,), scene, partition, witnesses, (6, 12, 2))

        self.assertEqual(bounds(), ([[-.5, 166.5], [195.5, 410.5]], (1,)))
        mask[18:44, 50] = False
        self.assertEqual(bounds(), ([[-.5, 207.5], [153.5, 410.5]], ()))
        mask[:] = True
        partition.unassigned[1].intersected_ordinals = (1, 2)
        self.assertEqual(bounds(), ((), ()))

    def test_tail_keeps_the_last_non_background_pixel_even_on_one_channel(self):
        limits = np.full((50, 2, 3), 60000)
        limits[0, 0, 0] = 49999

        def last():
            return _last_column(limits, 720, (50000,)*3, (61000,)*3, 6, 12)

        self.assertEqual(last(), 721)
        limits[20, 1, 2] = 61001
        self.assertEqual(last(), 741)
        limits[28, 0, 2] = 49999
        self.assertIsNone(last())
        limits[28, 0, 2] = 62000
        self.assertIsNone(last())

    def test_stale_entry_or_repeated_exterior_identity_is_invalid(self):
        with self.assertRaises(ValueError):
            replace(self.scan, exterior_indices=(3, 3))
        with self.assertRaises(ValueError):
            replace(self.scan, entry=Span(100., 105.))
        with self.assertRaises(ValueError):
            replace(self.scan, divided_walls=(3,))

    def test_full_original_enclosing_polygon_is_indispensable(self):
        rows = tuple(Row(mandatory_source_footprint=((x.minimum-3, 4.), (x.maximum+2, 156.)))
                     for x, _ in self.scan.intervals)
        approval = Row(state=EvidenceState.SUPPORTED)
        placement = Row(enclosing_support_aperture_authority=approval, native_support_connections=(),
                        native_support_protections=(), photo_frame_measurement_scope=None)
        lengths = tuple(x for x, _ in self.scan.intervals)
        originals = enclosing_obligations(self.scan, placement, rows)
        proof = StripMemberProtection(self.scan, lengths, (), originals)
        self.assertEqual(proof.intervals[0], (Span(275., 434.), Span(4., 156.)))
        self.assertFalse(replace(proof, alternate_mandatory=originals).intervals)
        self.assertFalse(replace(proof, enclosing_mandatory=originals[:-1]).intervals)
        approval.state = EvidenceState.UNAVAILABLE
        self.assertFalse(enclosing_obligations(self.scan, placement, rows))

    def test_selected_enclosing_aperture_summary_follows_the_output(self):
        divider = Row(connected_optical=Row(exterior_strip=Row(protection=self.scan)))
        use = _common_phase_boundary_use(divider)
        self.assertEqual(use, OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
        authority = Row(state=EvidenceState.SUPPORTED)
        selection = Row(output_footprints=(Row(boundary_use=use),), proof=Row(guarded_enclosing=None),
                        placements=(Row(enclosing_support_aperture_authority=authority),))
        self.assertIs(CommonPhaseOutput.enclosing_support_aperture_authority.fget(selection), authority)
        divider.connected_optical.exterior_strip.protection = None
        self.assertEqual(_common_phase_boundary_use(divider), OutputBoundaryUse.APERTURE_PAIR)

    def test_retired_end_keeps_its_tilt_and_cannot_move_to_another_frame(self):
        line = Row(observation_id="end", reference_trace_px=80., fit_direction_interval_degrees=Span(0., 0.),
                   physical_line_region=PhysicalLineRegion(80., ((719., .25),)),
                   physical_position_offset_px=Span.exact(0.), sequence_connection_constraint=None)
        edge = Row(observation_id="end", canonical_position_px=719., full_position_interval_px=Span(716., 722.),
                   line_evidence=line)
        fit = Row(template=1, role_bindings=(None,)*6)
        old = Row(template=1, role_bindings=(None,)*5+(edge,))
        self.assertEqual(strip_history_bounds(self.scan, (old, fit), ())[-1].maximum, 737.75)
        edge.canonical_position_px = 726.
        self.assertFalse(strip_history_bounds(self.scan, (old, fit), ()))
        edge.canonical_position_px = 719.
        old.role_bindings = (None,)*4+(edge, None)
        self.assertFalse(strip_history_bounds(self.scan, (old, fit), ()))

    def test_both_chains_still_require_all_confirmed_cells_in_their_own_frame(self):
        item = Row(ordinal=1, cell=Box(50, 300, 60, 310))
        divider = Row(strip_width_order=Row(confirmed=(item,)), partition=Row(unassigned=()))
        self.assertTrue(strip_witnesses_covered(self.scan, divider))
        item.ordinal = 2
        self.assertFalse(strip_witnesses_covered(self.scan, divider))
