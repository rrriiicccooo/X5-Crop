"""Original transverse contacts and full, overlapping scanner protection."""

from dataclasses import replace
import math
from types import SimpleNamespace as Row
import unittest

import numpy as np

from x5crop.domain import EvidenceState, FiniteInterval as Span
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_clipped_optical_ordinals import _rgb_bytes
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_profile_height import measure_profile_height
from x5crop.detection.photo_geometry.native_profile_scan import measure_profile_scan
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import CrossFitStatus
from x5crop.detection.photo_geometry.template_family_membership import MembershipState
from x5crop.detection.photo_geometry.template_model import SourceFrameWidthAuthorityBasis
from x5crop.detection.photo_geometry.template_strip_output import strip_history_bounds, strip_supports


def budget(visits=10**8):
    return NativeCompartmentBudget("source", "lane", available_value_visits=visits,
                                   persistent_input_bytes=0, maximum_temporary_bytes=10**8)


class ProfileScanTest(unittest.TestCase):
    def setUp(self):
        self.source = np.full((1200, 186, 3), 60000, dtype=np.uint16)
        self.source[20:-20, 34:-34] = 6000
        self.source[320:580, 46:-46] = 18000
        self.query = Row(query_id="profile", lane_id="lane", boundary_axis=BoundaryAxis.X,
                         trace_positions_px=(45, 70, 115, 140))
        self.template = Row(count=4, direction=1, frame_width_px=Span(230., 280.), pitch_px=Span(280., 310.),
                            frame_height_px=Span(80., 100.))
        side = Row(prefix_depth=34, outer_depths=(33, 36),
                   outward_rgb_minimum=(55000,)*3, outward_rgb_maximum=(62000,)*3)
        self.walls = tuple(Row(first=t-6, support=Span(t-6.5, t+5.5), sides=(side, side),
                               material=np.ones((12, 186), dtype=bool)) for t in (300, 600, 900))
        self.blocks = tuple(_rgb_bytes(self.source[w.first:w.first+12]) for w in self.walls)
        self.traces = tuple(range(390, 511, 20))
        self.width = Row(sites=(), evidence=True)
        self.kernels = 6, 10, 2

    def height(self, work, replay=None):
        hull = np.column_stack((np.eye(3), np.full(3, -8000.)))
        lower = np.full(6, 55000)
        rails = lower, lower+10000, lower[:3], lower[:3]
        partition = Row(compartments=(None, Row(source_normal_extent_px=Span(294., 606.))))
        return measure_profile_height(self.source if replay is None else None, self.source.shape[:2], self.query,
            self.template, partition, self.traces, self.walls, self.blocks, hull, self.kernels, rails, self.width,
            work, replay)

    def scan(self, work, replay=None):
        return measure_profile_scan(self.source if replay is None else None, self.source.shape[:2], self.query,
                                    self.template, self.walls, self.height(budget()), self.kernels, work, replay)

    def test_independent_paired_chords_keep_fringe_and_tilt(self):
        work = budget()
        measured = self.height(work)
        self.assertEqual(len(measured.rays), 13)
        self.assertEqual(len(measured.observation_ids), 2)
        self.assertAlmostEqual(measured.measured_height_px.minimum, 82.-9*math.tan(math.radians(4)))
        self.assertEqual(measured.measured_height_px.maximum, 100.)
        replay = budget()
        self.assertEqual(self.height(replay, measured), measured)
        self.assertEqual(work.steps, replay.steps)
        self.assertIsNone(self.height(budget(sum(s.value_visit_bound for s in work.steps)-1)))
        with self.assertRaises(ValueError):
            self.height(budget(), replace(measured, rays=measured.rays[1:]))
        with self.assertRaises(ValueError):
            self.height(budget(), replace(measured, measured_height_px=Span(90., 100.)))
        self.width.sites = (Row(role_index=2, cut=380),)
        self.assertIsNone(self.height(budget()))

    def test_midpoints_cannot_replace_the_original_pairs(self):
        for t in self.traces[:3]:
            self.source[t-4:t+5, 34:70] = 6000
        height = self.height(budget())
        self.assertGreaterEqual(sum(r.top.position_px is not None for r in height.rays if r.trace < 450), 2)
        self.assertIsNone(height.measured_height_px)
        self.assertIsNone(self.scan(budget()))

    def test_complete_scan_overlaps_and_replays(self):
        work = budget()
        read = self.scan(work)
        p = read.protection
        self.assertEqual(p.intervals[0], (Span(17.5, 305.5), Span(31.5, 153.5)))
        self.assertEqual(p.intervals[1][0], Span(293.5, 605.5))
        self.assertEqual(p.intervals[-1][0].maximum, 1181.5)
        replay = budget()
        self.assertEqual(self.scan(replay, read), read)
        self.assertEqual(work.steps, replay.steps)
        self.assertEqual(len(read.sections), 4)
        self.assertIsNone(self.scan(budget(sum(s.value_visit_bound for s in work.steps[:-1])-1)))
        limited = budget(sum(s.value_visit_bound for s in work.steps)-1)
        self.assertEqual(self.scan(limited), replace(read, sections=()))
        self.assertFalse(limited.exhausted)
        with self.assertRaises(ValueError):
            self.scan(budget(), replace(read, borders=read.borders[:3]))
        with self.assertRaises(ValueError):
            replace(p, intervals=((Span(17.5, 300.), p.intervals[0][1]), *p.intervals[1:]))
        # One isolated original pixel outside the film still expands
        # the protected envelope even though it cannot form a new rim.
        self.source[620, 31] = 30000
        affected = self.scan(budget())
        self.assertEqual(affected.protection.intervals[1][1].minimum, 28.5)
        self.assertEqual(affected.sections[1].material.minimum, 28.5)
        self.assertEqual(affected.sections[2].material.minimum, 28.5)
        self.assertEqual(affected.sections[0], read.sections[0])
        self.source[620, 1] = 30000
        self.assertIsNone(self.scan(budget()).protection)

    def test_disconnected_wall_or_terminal_with_no_film_cannot_supply_the_scan(self):
        self.walls[1].material[4, 34:39] = False
        self.assertIsNone(self.scan(budget()).protection)
        self.walls[1].material[:] = True
        self.source[-100:, 91] = 60000
        self.assertIsNone(self.scan(budget()).protection)

    def test_unbound_historical_extent_is_not_clipped_to_the_strip(self):
        scan = self.scan(budget()).protection
        model = tuple(Span(x, x+1) for (s, _) in scan.intervals for x in (s.minimum, s.maximum-1))
        fit = Row(template=self.template, role_bindings=(None,)*8, model_full_role_intervals_px=model)
        prior = Row(template=self.template, role_bindings=(None,)*8,
                    model_full_role_intervals_px=(Span(11., 12.), *model[1:]))
        self.assertEqual(strip_history_bounds(scan, (prior, fit), ())[0].minimum, 8.)
        prior.model_full_role_intervals_px = (Span(1., 4.), *model[1:])
        self.assertFalse(strip_history_bounds(scan, (prior, fit), ()))

    def test_full_coverage_does_not_repair_missing_member_or_width_authority(self):
        scan = self.scan(budget()).protection
        fit = Row(template=self.template, role_bindings=(
            Row(canonical_position_px=20), None, None, Row(canonical_position_px=580), None, None, None,
            Row(canonical_position_px=1170)))
        supported, complete = EvidenceState.SUPPORTED, MembershipState.COMPLETE
        direct = Row(state=supported, aperture_domain_required_role_indices=(), supported_role_indices=(0, 3, 7))
        phase = Row(best=fit, direct_role_binding_authority=direct)
        width = Row(state=supported, matches_placement=lambda f: f is fit,
                    basis=SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE)
        pair = Row(direct_pair=True, boundary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR,
                   longitudinal_projection_authority=Row(state=supported), conditional_family_ids=(),
                   measurement_scope_id=None)
        cross = Row(status=CrossFitStatus.RESOLVED, best=pair, runner_up=None, failure_kind=None,
                    enclosing_output_members=(), guarded_vetoes=(),
                    aperture_aspect_ratio_authority=Row(blocks_cross_resolution=False))
        context = Row(competition=cross, membership_state=complete, membership_scope_states=(complete, complete),
                      membership_projection_complete=True, local_refinements_closed=False,
                      source_scan_geometry="same", initial_source_scan_geometry="same", terminal_protection=None)
        self.assertTrue(strip_supports(scan, phase, context, width))
        for obj, field, change in (
            (context, "membership_scope_states", (complete, MembershipState.SEARCH_BOUND_EXCEEDED)),
            (context, "membership_projection_complete", False),
            (context, "source_scan_geometry", "changed"),
            (direct, "aperture_domain_required_role_indices", (3,)),
            (width, "state", EvidenceState.UNAVAILABLE),
            (pair, "boundary_use", OutputBoundaryUse.APERTURE_PAIR),
            (cross, "runner_up", pair),
            (fit.role_bindings[3], "canonical_position_px", 637),
        ):
            with self.subTest(field=field):
                original = getattr(obj, field)
                setattr(obj, field, change)
                self.assertFalse(strip_supports(scan, phase, context, width))
                setattr(obj, field, original)
