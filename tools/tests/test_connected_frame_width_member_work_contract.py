"""Member receipts preserve native-chain work on success and raw failure."""

from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.tests.test_connected_frame_width_report_contract import _fixture
from tools.tests import test_template_phase_membership_contract as membership_fixture
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.regression.report_validation import _read_common_proof
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_frame_width import (
    SourceFrameWidthAuthorityBasis, SourceFrameWidthAuthorityFailureKind,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitResult, TemplatePhaseInput
from x5crop.detection.photo_geometry.template_phase_output import (
    PhaseMemberOutputGap, assess_phase_member_output,
)
from x5crop.domain import EvidenceState, PositiveInterval
from x5crop.formats import FramePhysicalSpec


def _member_attempt(*, alias_raw_parents=False):
    _, raw_lane, _, _ = _fixture()
    phase = _read_common_proof(raw_lane["phase_competition"], PhaseFitResult)
    phase_input = _read_common_proof(raw_lane["phase_input"], TemplatePhaseInput)
    if alias_raw_parents:
        edges = list(phase_input.observations)
        edges[2] = replace(edges[2], transition_ids=edges[0].transition_ids)
        phase_input = replace(phase_input, observations=tuple(edges))
    helper = membership_fixture.TemplatePhaseMembershipContractTest()
    member = helper._member(phase.best, 0)
    receipt = replace(helper._receipt(hypotheses=1), observation_count=4,
                      role_count=4, direct_observation_count=4)
    scope = helper._scope(phase.best.template, (member,), receipt)
    scale = PositiveInterval.exact(10.0)
    source = shared_source_geometry(FramePhysicalSpec(10.0, 24.0, None),
        width_scale_px_per_mm=scale, height_scale_px_per_mm=scale)
    lane = SimpleNamespace(phase_competition=phase, phase_input=phase_input,
        source_scan_geometry=source, base_cross_registration=None,
        lane=SimpleNamespace(scan_canvas=SimpleNamespace(axis_scales=SimpleNamespace(
            width_axis_px_per_mm=scale, height_axis_px_per_mm=scale))))
    return assess_phase_member_output(lane, scope, member,
        maximum_photo_support_temporary_bytes=10_000_000)


class ConnectedFrameWidthMemberWorkContractTest(unittest.TestCase):
    def _assert_attempt_is_charged(self, proof):
        self.assertEqual(proof.gaps, (PhaseMemberOutputGap.CROSS_CONTEXT_UNAVAILABLE,))
        body = proof.source_frame_width_authority.connected_native_evidence
        self.assertIsNotNone(body)
        self.assertGreater(body.value_visit_bound, 0)
        self.assertGreater(proof.work.registered_fact_check_bound, body.value_visit_bound)
        self.assertGreater(proof.work.peak_temporary_bytes, body.retained_byte_bound)

    def test_successful_chain_work_survives_following_member_assessments(self):
        proof = _member_attempt()
        self.assertEqual(proof.source_frame_width_authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(proof.source_frame_width_authority.basis,
                         SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES)
        self._assert_attempt_is_charged(proof)

    def test_failed_raw_chain_work_survives_following_member_assessments(self):
        proof = _member_attempt(alias_raw_parents=True)
        self.assertEqual(proof.source_frame_width_authority.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(proof.source_frame_width_authority.failure_kind,
                         SourceFrameWidthAuthorityFailureKind.CONNECTED_NATIVE_CHAIN_UNAVAILABLE)
        self._assert_attempt_is_charged(proof)


if __name__ == "__main__":
    unittest.main()
