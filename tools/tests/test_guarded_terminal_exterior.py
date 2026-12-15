"""Scanner contacts constrain the visible film without granting a scanner-height aperture."""

from dataclasses import replace
from types import SimpleNamespace as Record
import unittest

import numpy as np

from x5crop.domain import Box, EvidenceState, FiniteInterval as Interval
from x5crop.detection.photo_geometry.model import BoundaryRole, NATIVE_CODE
from x5crop.detection.photo_geometry.native_guarded_leader import GuardedLeaderFrame
from x5crop.detection.photo_geometry.native_guarded_terminal_exterior import (
    TerminalRailContact, _literal, _verify_rail_columns, _width_domains,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack
from x5crop.detection.photo_geometry.output_model import OutputBoundaryUse
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence, CrossFitStatus
from x5crop.detection.photo_geometry.template_family_membership import MembershipState
from x5crop.detection.photo_geometry.template_terminal_exterior import _separated


def _cross():
    contacts = tuple(tuple(TerminalRailContact(t, (x,), Interval.exact(y)) for t in range(9))
                     for x, y in ((20.5, 32.), (130.5, 117.)))
    bindings = tuple(Record(observation_id=key, role=role, role_authorized=True, evidence=CrossEvidence.DIRECT,
                            trace_position_intervals_px=(Interval(x-1., x+1.),)*9,
                            trace_coordinates_px=tuple(range(9)), independent_support_region_count=3)
                     for role, key, x in ((BoundaryRole.TOP, 'top', 20.5), (BoundaryRole.BOTTOM, 'bottom', 130.5)))
    pair = Record(direct_bindings=bindings, direct_pair=True, boundary_use=OutputBoundaryUse.APERTURE_PAIR,
                  height_compatibility_px=Interval(105., 115.))
    competition = Record(best=pair, runner_up=None, status=CrossFitStatus.RESOLVED,
                         aperture_aspect_ratio_authority=Record(state=EvidenceState.UNAVAILABLE, blocks_cross_resolution=False))
    return Record(competition=competition, initial_source_scan_geometry=Record(height_state=Record(observation_ids=())),
                  local_refinements_closed=False, solver_top_observation_ids=('top',), solver_bottom_observation_ids=('bottom',),
                  registration_observation_ids=('top', 'bottom'), membership_projection_complete=True,
                  membership_state=MembershipState.COMPLETE, membership_scope_states=(MembershipState.COMPLETE,)), contacts


def _confirmed(context, rows):
    return _separated(context, rows, 2, Interval(81., 90.))


class GuardedTerminalExteriorTests(unittest.TestCase):
    def test_both_sides_require_original_registration_at_every_observed_ray(self):
        context, rows = _cross()
        self.assertTrue(_confirmed(context, rows))
        for key, value in (('registration_observation_ids', ('bottom',)), ('solver_top_observation_ids', ()),
                           ('solver_bottom_observation_ids', ('bottom', 'top')), ('local_refinements_closed', True),
                           ('membership_projection_complete', False), ('membership_scope_states', ())):
            changed = Record(**{**vars(context), key: value})
            self.assertFalse(_confirmed(changed, rows), key)
        top, bottom = rows
        self.assertFalse(_confirmed(context, ((replace(top[0], scanner_cuts_px=(5.,)), *top[1:]), bottom)))
        self.assertFalse(_confirmed(context, (top, (*bottom[:-1], replace(bottom[-1], trace=9)))))
        self.assertFalse(_separated(context, rows, 2, Interval(90., 105.)))

    def test_a_single_conflicting_inner_edge_or_missing_region_blocks_the_remeasurement(self):
        context, (top, bottom) = _cross()
        for side, value in ((0, 23.5), (1, 127.5)):
            rows = [top, bottom]
            rows[side] = (replace(rows[side][0], inner_position_px=Interval.exact(value)), *rows[side][1:])
            self.assertFalse(_confirmed(context, rows))
        damaged = tuple(replace(t, inner_position_px=None) if t.trace >= 6 else t for t in top)
        self.assertFalse(_confirmed(context, (damaged, bottom)))
        context.competition.runner_up = context.competition.best
        self.assertFalse(_confirmed(context, (top, bottom)))

    def test_separated_extrema_do_not_replace_like_column_width_or_joint_feasibility(self):
        frames = tuple(GuardedLeaderFrame(Interval(x, x+10), Interval(x+95, x+108), Interval(x+1, x+106),
                                          Interval(0, 20), Interval(x, x+108)) for x in (0, 120, 240))
        cells = tuple((Box(column, x+offset, column+3, x+offset+3), 0, 'origin')
                      for x in (0, 120, 240) for column, offset in ((1, 2), (10, 103)))
        parts = tuple(Record(witness_indices=(i, i+1)) for i in (0, 2, 4))
        pair = Record(width_px=Interval(95, 107))
        guarded = Record(terminal_width_evidence=Record(pairs=(pair, pair)), measured_leader=Record(frames=frames),
                         partition=Record(compartments=parts), original_content_cells=cells)
        whole, aligned = _width_domains(guarded, Interval.exact(120))
        self.assertEqual(whole, Interval(105, 107))
        self.assertTrue(aligned.contains(99))
        pair.width_px = Interval(95, 102)
        self.assertIsNone(_width_domains(guarded, Interval.exact(120))[0])
        guarded.original_content_cells = tuple((Box(1, b.top, 4, b.bottom), r, p) for b, r, p in cells)
        self.assertIsNone(_width_domains(guarded, Interval.exact(120))[1])

    def test_isolated_scanner_blemish_cannot_hide_a_second_change_or_real_content(self):
        column = np.full((50, 3), 65535, dtype=np.uint16)
        column[30:] = 1000
        column[5, 2] = column[13, 2] = 65000
        palette = Record(rgb_minimum=(65534, 65534, 64000), rgb_maximum=(65535,)*3)
        mask = np.ones((26, 9), dtype=bool)
        mask[:, 4] = np.all(column[:26] >= 65535-NATIVE_CODE, axis=1)
        def extent():
            return _literal(column, (26, 34), (4, 8, 2), mask, 4, palette)
        self.assertEqual(extent(), 13)
        mask[6, 3] = False
        self.assertEqual(extent(), 0)
        mask[6, 3] = True
        column[5, 2] = 2000
        self.assertEqual(extent(), 0)
        column[5, 2] = 65000
        column[30:] = 65535
        self.assertEqual(extent(), 0)

    def test_mask_replay_checks_pixels_after_first_departure_and_overlapping_raw_rgb(self):
        column = np.full((7, 3), 65535, dtype='<u2')
        column[2] = 0
        mask = np.all(column >= 65535-NATIVE_CODE, axis=1)[:, None]
        raw = column.tobytes().hex()
        join = Record(original_coordinate=0, oriented_source_rgb=column)
        guarded = Record(divider_reads=(Record(joins=(join, join)),))
        rail = Record(original_join_rgb=(raw, raw))
        read = Record(original_column_hex=raw)
        attempt = Record(rails=(rail, rail), rays=(), supplemental_rays=(Record(trace=0, top=read, bottom=read),))
        def verify():
            return _verify_rail_columns(guarded, attempt, ((_pack(mask),),)*2, ((7, 8),)*2, (0, 1), 0)
        _, compare = verify()
        other = column.copy()
        other[4, 0] -= 1
        with self.assertRaisesRegex(ValueError, 'overlapping original RGB'):
            compare(0, 0, other)
        mask[4] = False
        with self.assertRaisesRegex(ValueError, 'exterior mask'):
            verify()
