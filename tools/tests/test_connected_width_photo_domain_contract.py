"""A correlated native W hull locates sampling, without authorizing a boundary."""

from dataclasses import replace
import unittest

from tools.tests import test_connected_native_frame_width_contract as connected_fixture
from tools.tests.template_test_support import phase_edge
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, WorkspaceExtent
from x5crop.detection.photo_geometry.line_observations import PhysicalLineRegion
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis, DirectRoleAuthorityFact,
)
from x5crop.detection.photo_geometry.template_frame_width import calibrate_source_frame_width
from x5crop.detection.photo_geometry.template_model import (
    SequenceBindingUse, SourceFrameWidthAuthorityBasis, phase_lattice_fit_cache_bytes,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import native_photo_frame_domains


def _fixture():
    original = connected_fixture.ConnectedNativeFrameWidthContractTest._chain_fixture()
    phase = original['phase']
    old = phase.best
    template = replace(old.template, count=3)
    added = phase_edge('connected-domain:third-start', 280.0)
    edges = tuple(replace(edge, canonical_direction_degrees=0.0,
        fit_direction_interval_degrees=FiniteInterval.exact(0.0),
        full_direction_interval_degrees=FiniteInterval.exact(0.0),
        physical_line_region=PhysicalLineRegion(edge.reference_trace_px,
            ((edge.full_position_interval_px.minimum, 0.0),
             (edge.full_position_interval_px.maximum, 0.0))))
        for edge in (*original['edges'], added))
    added = edges[-1]
    native = replace(old.role_bindings[0], observation_id=added.observation_id,
        evidence_group_id=added.observation_id, use=SequenceBindingUse.LOCAL_REFINEMENT,
        canonical_position_px=280.0, fit_position_interval_px=added.fit_position_interval_px,
        full_position_interval_px=added.full_position_interval_px, line_evidence=None)
    fit = replace(old, template=template,
        role_bindings=(*old.role_bindings, native, None),
        model_role_positions_px=(*old.model_role_positions_px, 280.0, 380.0),
        model_role_intervals_px=(*old.model_role_intervals_px,
            added.fit_position_interval_px, FiniteInterval(379.8, 380.2)),
        model_full_role_intervals_px=(*old.model_full_role_intervals_px,
            added.full_position_interval_px, FiniteInterval(379.8, 380.2)))
    fact = DirectRoleAuthorityFact(4, 3, BoundaryRole.START, added.observation_id,
        added.observation_id, 3, (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,), (),
        EvidenceState.SUPPORTED)
    direct = replace(phase.direct_role_binding_authority,
        facts=(*phase.direct_role_binding_authority.facts, fact))
    phase = replace(phase, template=template, best=fit, direct_role_binding_authority=direct,
        receipt=replace(phase.receipt, role_count=6, observation_count=len(edges),
            peak_temporary_bytes=max(phase.receipt.peak_temporary_bytes,
                phase_lattice_fit_cache_bytes(6, phase.receipt.lattice_fit_cache_peak_entry_count))))
    _source, width = calibrate_source_frame_width(original['source'], phase, edges, original['bands'])
    assert width.basis == SourceFrameWidthAuthorityBasis.CONNECTED_COMPLETE_FRAMES
    return fit, direct, edges, width


def _domains(fit, direct, edges, width, axis=BoundaryAxis.X):
    return native_photo_frame_domains(fit, direct, edges, source_extent=WorkspaceExtent(500, 500),
        width_axis=axis, source_width_authority=width)


class ConnectedWidthPhotoDomainContractTest(unittest.TestCase):
    def test_other_complete_frames_supply_the_full_hull_only_for_sampling(self):
        fit, direct, edges, width = _fixture()
        for axis in (BoundaryAxis.X, BoundaryAxis.Y):
            domains = _domains(fit, direct, edges, width, axis)
            self.assertEqual(len(domains), 3)
            target = domains[2]
            self.assertIs(target.source_width_authority, width)
            self.assertEqual(width.supporting_frame_ordinals, (1, 2))
            low, high = target.projected_boundaries_px
            self.assertEqual(high, FiniteInterval(low.minimum+width.width_px.minimum,
                low.maximum+width.width_px.maximum))
            self.assertGreater(width.width_px.maximum-width.width_px.minimum, 0.0)
            self.assertIsNone(fit.role_bindings[5])
            self.assertNotIn(5, tuple(f.role_index for f in direct.facts))
            self.assertTrue(all(domain.common_interior_px is not None for domain in domains))
            self.assertLess(domains[1].common_interior_px.maximum, target.common_interior_px.minimum)

    def test_a_missing_actual_anchor_cannot_be_replaced_by_the_width(self):
        fit, direct, edges, width = _fixture()
        weak = replace(direct.facts[-1], bases=(), state=EvidenceState.UNAVAILABLE,
            independent_support_region_count=1)
        direct = replace(direct, state=EvidenceState.UNAVAILABLE,
            facts=(*direct.facts[:-1], weak), unsupported_role_indices=(4,), reason='no native coordinate')
        self.assertEqual(_domains(fit, direct, edges, width), ())

    def test_a_donor_frame_cannot_use_its_own_width_to_restore_a_weak_side(self):
        fit, direct, edges, width = _fixture()
        facts = tuple(replace(fact, bases=(), state=EvidenceState.UNAVAILABLE,
            independent_support_region_count=1) if fact.role_index == 3 else fact for fact in direct.facts)
        direct = replace(direct, state=EvidenceState.UNAVAILABLE, facts=facts,
            unsupported_role_indices=(3,), reason='donor side no longer authorized')
        self.assertEqual(_domains(fit, direct, edges, width), ())

    def test_foreign_offset_and_missing_connected_proof_are_rejected(self):
        fit, direct, edges, width = _fixture()
        foreign = replace(width, placement_integer_slot_offset=width.placement_integer_slot_offset+1)
        self.assertEqual(_domains(fit, direct, edges, foreign), ())
        with self.assertRaisesRegex(ValueError, 'connected source W requires'):
            replace(width, connected_native_evidence=None)


if __name__ == '__main__':
    unittest.main()
