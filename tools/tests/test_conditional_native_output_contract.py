"""A historical owner must prove every native photo leaf before qualification."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests.test_photo_frame_output_replay_contract import _fixture, _produce
from x5crop.domain import EvidenceState
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.template_frame_width import SourceFrameWidthAuthorityPlacementScope
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_phase_native_output import (
    ConditionalNativeFramePreparation, NativePhaseOutputFailure,
)
from x5crop.run_local_identity import source_identity_scope


class ConditionalNativeOutputContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Original, independently measured native domains include a partial
        # first edge and a W calibrated from the other two complete frames.
        cls.case = _fixture(partial=True)
        cls.parent, _attempt = _produce(cls.case)
        if not cls.parent.complete:
            raise AssertionError(cls.parent.failure_kind)
        original = cls.case.prepared
        cls.phase = SimpleNamespace(**{
            **vars(original.phase_competition),
            'status': PhaseFitStatus.UNRESOLVED,
            'registered_direct_observation_ids': (),
            'competition_scopes': (), 'competition_scope_evaluations': (),
        })
        cls.width = replace(original.source_frame_width_authority,
            authority_id='conditional-native-test:own-width',
            placement_scope=SourceFrameWidthAuthorityPlacementScope.RETAINED_UNRESOLVED_PROPOSAL)
        cls.lane = SimpleNamespace(**{
            **vars(original),
            'phase_input': SimpleNamespace(**vars(original.phase_input), template=cls.phase.template,
                observations=original.sequence_edges),
            'source_scan_geometry': cls.case.source,
            'height_axis': BoundaryAxis.Y, 'layout': 'horizontal',
        })
        cls.global_context = SimpleNamespace(cross_input=original.cross_input,
            competition=original.cross_competition, source_scan_geometry=cls.case.source)

    def _build(self, *, lane=None, work=6_000_000, memory=2_000_000_000):
        prep = ConditionalNativeFramePreparation(self.lane if lane is None else lane,
            self.parent, source_output_count=3)
        with source_identity_scope(reserved_ids=(self.case.source.geometry_id,
                *(scope.scope_id for scope in self.parent.frame_scopes))):
            proof = prep.build('conditional-native-test:history', 7,
                phase=self.phase, width=self.width, global_context=self.global_context,
                available_work_units=work, maximum_temporary_bytes=memory)
        return prep, proof

    def test_own_unresolved_history_can_prove_complete_photo_sets_without_selecting_phase(self):
        _prep, proof = self._build()
        self.assertEqual(proof.state, EvidenceState.SUPPORTED, proof.detail)
        self.assertEqual(self.phase.status, PhaseFitStatus.UNRESOLVED)
        self.assertIs(proof.context.own_width_authority, self.width)
        self.assertEqual(proof.context.measurement_scopes, self.parent.frame_scopes)
        self.assertEqual(proof.parent_member_counts,
            tuple(len(item.member_fits) for item in self.parent.assessments))
        self.assertEqual(tuple(map(len,proof.frame_member_indices)),proof.parent_member_counts)
        self.assertEqual(tuple(index for indices in proof.frame_member_indices for index in indices),
            tuple(range(len(proof.placements))))
        self.assertEqual(len(proof.output_footprints),3)
        self.assertTrue(all(output.budget_supported for output in proof.output_footprints))
        self.assertEqual(proof.work.numeric_reuse_count,3)
        self.assertEqual(proof.work.projection_count,len(proof.placements))
        self.assertLessEqual(proof.work.work_units,6_000_000)
        self.assertLessEqual(proof.work.peak_temporary_bytes,2_000_000_000)

    def test_missing_source_width_parent_cannot_borrow_the_member_width(self):
        lane = SimpleNamespace(**{**vars(self.lane),'source_frame_width_authority':None})
        _prep, proof = self._build(lane=lane)
        self.assertEqual(proof.failure_kind,NativePhaseOutputFailure.NATIVE_INPUTS_UNAVAILABLE)
        self.assertEqual(proof.state,EvidenceState.UNAVAILABLE)
        self.assertFalse(proof.placements)

    def test_no_remaining_work_stops_before_native_domain_or_output_materialization(self):
        module = 'x5crop.detection.photo_geometry.template_phase_native_output'
        with patch(f'{module}.native_photo_frame_domains') as domains, \
                patch(f'{module}.compose_format_placement') as compose:
            _prep, proof = self._build(work=0)
        domains.assert_not_called()
        compose.assert_not_called()
        self.assertEqual(proof.failure_kind,NativePhaseOutputFailure.WORK_BOUND_EXCEEDED)
        self.assertFalse(proof.placements)
        self.assertEqual(proof.work.work_units,0)

    def test_no_remaining_memory_stops_before_any_numeric_proof(self):
        module = 'x5crop.detection.photo_geometry.template_phase_native_output'
        with patch(f'{module}.reuse_frame_cross_numbers') as reuse, \
                patch(f'{module}.native_photo_frame_domains') as domains:
            _prep, proof = self._build(memory=0)
        reuse.assert_not_called()
        domains.assert_not_called()
        self.assertEqual(proof.failure_kind,NativePhaseOutputFailure.MEMORY_BOUND_EXCEEDED)
        self.assertFalse(proof.placements)

    def test_complete_output_ledger_rejects_an_omitted_leaf_or_forged_success(self):
        _prep, proof = self._build()
        self.assertEqual(proof.state,EvidenceState.SUPPORTED,proof.detail)
        with self.assertRaises(ValueError):
            replace(proof,placements=proof.placements[:-1])
        with self.assertRaises(ValueError):
            replace(proof,output_footprints=proof.output_footprints[:-1])
        with self.assertRaises(ValueError):
            replace(proof,parent_member_counts=(0,*proof.parent_member_counts[1:]))
        _prep, unavailable = self._build(work=0)
        with self.assertRaises(ValueError):
            replace(unavailable,failure_kind=None)

    def test_output_forecast_refuses_before_composing_any_new_placement(self):
        module = 'x5crop.detection.photo_geometry.template_photo_frame_output_work'
        owner = 'x5crop.detection.photo_geometry.template_phase_native_output'
        with patch(f'{module}.photo_frame_compose_work_bound',return_value=6_000_001), \
                patch(f'{owner}.compose_format_placement') as compose:
            _prep, proof = self._build()
        compose.assert_not_called()
        self.assertEqual(proof.failure_kind,NativePhaseOutputFailure.WORK_BOUND_EXCEEDED)
        self.assertFalse(proof.placements)
        self.assertEqual(proof.work.composition_count,0)


if __name__ == '__main__':
    unittest.main()
