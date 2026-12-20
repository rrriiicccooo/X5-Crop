from dataclasses import replace
from types import SimpleNamespace as NS
import unittest

import numpy as np

from x5crop.configuration.model import ResolvedSlotCount, SlotCountAuthority
from x5crop.domain import Box, EvidenceState, FiniteInterval, ObservationId
from x5crop.detection.photo_geometry.content_topology import build_content_topology_index
from x5crop.detection.photo_geometry.content_veto import content_veto_assessment
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget
from x5crop.detection.photo_geometry.native_neighboring_output import (
    neighboring_scopes_complete, preceding_clearance, reserve_neighboring_scope,
)
from x5crop.detection.photo_geometry.native_scoped_optical_coverage import NeighboringExterior, ScopedOpticalCoverage
from x5crop.detection.photo_geometry.native_strip_scan import strip_prefixes
from x5crop.detection.photo_geometry.template_cross_model import CrossFailureKind, CrossFitStatus
from x5crop.detection.photo_geometry.template_family_membership import MembershipState
from x5crop.detection.photo_geometry.template_model import SequenceBindingUse
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind, PhotoFrameInterpretationScope,
)
from tools.tests.measurement_fixture_support import make_observation
from tools.tests.test_content_veto_contract import make_content_placement, make_frame, required_footprints


class NeighboringOutputTest(unittest.TestCase):
    @staticmethod
    def end(position=36.):
        line = NS(physical_line_region=NS(project=lambda _: FiniteInterval.exact(position)),
                  physical_position_offset_px=FiniteInterval.exact(0.), reference_trace_px=15.,
                  sequence_connection_constraint=None)
        return NS(use=SequenceBindingUse.PHASE_ANCHOR, line_evidence=line,
                  full_position_interval_px=FiniteInterval.exact(36.), observation_id=ObservationId("edge:1"))

    def test_crossing_is_not_a_first_photo_only_if_all_rows_and_original_count_agree(self):
        frames = (make_frame(10., 20.), make_frame(26., 36.), make_frame(42., 52.))
        placement = make_content_placement(frames)
        footprints = required_footprints(frames)
        content = build_content_topology_index(make_observation(Box(7, 12, 15, 17)), layout="horizontal")
        count = ResolvedSlotCount("holder", 4, 3, SlotCountAuthority.USER_EXPLICIT)
        end = self.end()
        fit = NS(template=NS(frame_width_px=FiniteInterval(17., 20.)), role_bindings=(None, end))
        proof = NS(phase=NS(best=fit), placement=placement, width=NS(width_px=FiniteInterval(18., 19.)),
            outputs=tuple(NS(required_source_footprint=p) for p in footprints), optical_original_outputs=footprints,
            scoped_optical_attempt=NS(coverage=NS(neighboring=NS(guard=2))))
        qualification = NS(state=EvidenceState.SUPPORTED, evidence=proof)

        def assess(slots=count):
            return content_veto_assessment(placement, footprints, content, primary_qualification=qualification,
                                           resolved_slot_count=slots)

        result = assess()
        self.assertFalse(result.vetoed)
        self.assertEqual(result.preceding_content.crossing_row_count, 5)
        self.assertEqual(len(result.preceding_content.observation_ids), 1)
        for unavailable in (None, replace(count, holder_full_count=3),
                            ResolvedSlotCount("holder", 3, 3, SlotCountAuthority.MATCHED_HOLDER_DEFAULT)):
            self.assertTrue(assess(unavailable).vetoed)
        qualification.state = EvidenceState.UNAVAILABLE
        self.assertTrue(assess().vetoed)
        qualification.state = EvidenceState.SUPPORTED
        proof.outputs = proof.outputs[::-1]
        self.assertTrue(assess().vetoed)
        proof.outputs = proof.outputs[::-1]
        fit.role_bindings = (None, self.end(position=33.))
        self.assertTrue(assess().vetoed)
        fit.role_bindings = (None, end)
        proof.width.width_px = FiniteInterval(18., 23.)
        self.assertTrue(assess().vetoed)
        proof.width.width_px = FiniteInterval(18., 19.)
        proof.scoped_optical_attempt.coverage.neighboring = None
        self.assertTrue(assess().vetoed)

    def test_a_single_far_corner_or_wider_inward_support_prevents_separation(self):
        index = NS(coordinate_minimum=np.array([15., 15.]), coordinate_maximum=np.array([16., 60.]),
                   support_depth_px=np.array([1., 1.]))
        width = FiniteInterval(18., 20.)

        def gap(*mask):
            return preceding_clearance(self.end(), width, width, index, np.array(mask), np.array([10., 10.]), 2)

        self.assertGreater(gap(True, False), 0.)
        self.assertIsNone(gap(True, True))
        index.support_depth_px[0] = 4.
        self.assertIsNone(gap(True, False))

    def test_unexplained_column_is_kept_and_prefix_evidence_replays(self):
        rgb = np.full((44, 130, 3), 50000, dtype=np.uint16)
        rgb[7, 64, 2] = 0
        args = (130, (49000,)*3, (51000,)*3, (14, 16), 0, 130, (13, 12), 2)
        masks, inset = strip_prefixes(rgb, *args, None)
        self.assertEqual(inset, (5, 10))
        self.assertEqual(strip_prefixes(None, *args, masks), (masks, inset))
        with self.assertRaises(ValueError):
            strip_prefixes(None, *args, (masks[0][:-1], masks[1]))
        band = FiniteInterval(4.5, 33.5)
        exterior = NeighboringExterior((("a",), ("b",)), ("c", "d"), band, 2)
        measured = ScopedOpticalCoverage(((FiniteInterval(2., 30.), band),)*3, masks, (), exterior)
        with self.assertRaises(ValueError):
            replace(measured, neighboring=replace(exterior, visible_band=FiniteInterval(6., 32.)))
        with self.assertRaises(ValueError):
            replace(measured, prefix_masks=((), masks[1]))

    def test_unfinished_registration_or_other_interpretation_never_supplies_coverage(self):
        complete = MembershipState.COMPLETE
        reg = NS(registered=NS(membership_receipt=NS(state=complete, scopes=())))
        cross = NS(status=CrossFitStatus.UNRESOLVED, failure_kind=CrossFailureKind.PHYSICAL_GROUP_UNAVAILABLE,
                   aperture_aspect_ratio_authority=NS(blocks_cross_resolution=False))
        domains = tuple(NS(frame_ordinal=i) for i in (1, 2, 3))
        frame = NS(interpretation_scope=PhotoFrameInterpretationScope.RESOLVED_PHASE,
                   failure_kind=PhotoFrameCrossFailureKind.MEMBER_AUTHORITY_UNAVAILABLE,
                   registrations=(reg,)*3, assessments=(NS(competition=cross),)*3)
        self.assertTrue(neighboring_scopes_complete(frame, domains))
        self.assertFalse(neighboring_scopes_complete(frame, domains[::-1]))
        frame.interpretation_scope = PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW
        self.assertFalse(neighboring_scopes_complete(frame, domains))
        frame.interpretation_scope = PhotoFrameInterpretationScope.RESOLVED_PHASE
        reg.registered.membership_receipt.scopes = (NS(state=None),)
        self.assertFalse(neighboring_scopes_complete(frame, domains))
        reg.registered.membership_receipt.scopes = ()
        frame.registrations = frame.registrations[:-1]
        self.assertFalse(neighboring_scopes_complete(frame, domains))
        budget = NativeCompartmentBudget("source", "lane", available_value_visits=10**5,
            persistent_input_bytes=0, maximum_temporary_bytes=10**6)
        self.assertFalse(reserve_neighboring_scope(domains, 1000, budget))
        self.assertFalse(budget.steps)
