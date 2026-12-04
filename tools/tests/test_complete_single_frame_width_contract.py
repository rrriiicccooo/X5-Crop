from __future__ import annotations

from dataclasses import replace
from copy import deepcopy
import unittest

from tools.tests.template_test_support import phase_edge, phase_template
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_aspect_ratio import (
    apply_inferred_aperture_height,
    consume_aperture_aspect_ratio_for_cross,
    derive_aperture_aspect_ratio_authority,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
)
from x5crop.detection.photo_geometry.template_frame_width import (
    apply_correlated_frame_width_inference,
    apply_placement_source_frame_width,
    calibrate_source_frame_width,
    complete_frame_width_observations,
    SourceFrameWidthAuthorityFailureKind,
)
from x5crop.detection.photo_geometry.template_lattice_authority import (
    direct_role_constraint_rank,
)
from x5crop.detection.photo_geometry.template_model import (
    OverlapRelation,
    SequenceBindingUse,
    SourceFrameWidthAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_overlap import (
    OverlapEdgePairObservation,
)
from x5crop.detection.photo_geometry.template_phase_competition import (
    fit_template_phase,
)
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.formats import ApertureAspectRatioSpec, FramePhysicalSpec


class CompleteSingleFrameWidthContractTest(unittest.TestCase):
    """The sole requested Frame may measure W, but cannot widen authority."""

    @staticmethod
    def _source(
        *,
        width_scale: PositiveInterval = PositiveInterval(9.0, 11.0),
        aperture: ApertureAspectRatioSpec | None = None,
        frame_width_mm: float = 10.0,
    ) -> SourceScanGeometry:
        frame = FramePhysicalSpec(
            frame_width_mm,
            24.0,
            None,
            aperture_aspect_ratio=aperture,
        )
        return shared_source_geometry(
            frame,
            width_scale_px_per_mm=width_scale,
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

    @staticmethod
    def _phase_fixture(
        *,
        count: int = 1,
        missing_role_indices: tuple[int, ...] = (),
        local_role_indices: tuple[int, ...] = (0,),
        unsupported_role_indices: tuple[int, ...] = (),
        partial_role_indices: tuple[int, ...] = (),
        same_evidence_group: bool = False,
        overlap: bool = False,
    ):
        coordinates = ((40.0, 140.0) if count == 1 else (
            (40.0, 140.0, 130.0, 230.0)
            if overlap
            else (40.0, 140.0, 160.0, 260.0)
        ))
        observations = tuple(
            phase_edge(f"single-frame:{index}", coordinate)
            for index, coordinate in enumerate(coordinates)
        )
        overlap_pairs = ()
        if overlap:
            overlap_pairs = (
                OverlapEdgePairObservation(
                    observation_id=ObservationId("single-frame:overlap"),
                    end_edge_observation_id=observations[1].observation_id,
                    next_start_edge_observation_id=observations[2].observation_id,
                    signed_gap_interval_px=FiniteInterval.exact(-10.0),
                    canonical_signed_gap_px=-10.0,
                    end_authority_bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
                    next_start_authority_bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
                ),
            )
        phase = fit_template_phase(
            observations,
            phase_template(count),
            overlap_edge_pair_observations=overlap_pairs,
        )
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        for role_index in missing_role_indices:
            bindings[role_index] = None
        for role_index in local_role_indices:
            if bindings[role_index] is not None:
                bindings[role_index] = replace(
                    bindings[role_index],
                    use=SequenceBindingUse.LOCAL_REFINEMENT,
                )
        if same_evidence_group:
            shared = ObservationId("single-frame:shared-group")
            for role_index, binding in enumerate(bindings):
                if binding is not None:
                    bindings[role_index] = replace(
                        binding,
                        evidence_group_id=shared,
                    )
        fit = replace(
            phase.best,
            role_bindings=tuple(bindings),
            phase_support_coverage=1.0,
        )
        facts = []
        for role_index, binding in enumerate(fit.role_bindings):
            if binding is None:
                continue
            if role_index in unsupported_role_indices:
                bases = ()
                state = EvidenceState.UNAVAILABLE
                support_regions = 1
                traces = ()
            elif role_index in partial_role_indices:
                bases = (DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,)
                state = EvidenceState.SUPPORTED
                support_regions = 2
                traces = (0, 10, 20)
            else:
                bases = (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
                state = EvidenceState.SUPPORTED
                support_regions = 3
                traces = ()
            facts.append(
                DirectRoleAuthorityFact(
                    role_index=role_index,
                    lane_ordinal=role_index // 2 + 1,
                    role=(
                        BoundaryRole.START
                        if role_index % 2 == 0
                        else BoundaryRole.END
                    ),
                    observation_id=binding.observation_id,
                    evidence_group_id=binding.evidence_group_id,
                    independent_support_region_count=support_regions,
                    bases=bases,
                    blocking_material_conflict_ids=(),
                    state=state,
                    trace_coordinates_px=traces,
                )
            )
        direct_state = (
            EvidenceState.UNAVAILABLE
            if any(fact.state != EvidenceState.SUPPORTED for fact in facts)
            else EvidenceState.SUPPORTED
        )
        direct = DirectRoleBindingAuthority(
            state=direct_state,
            facts=tuple(facts),
            unsupported_role_indices=tuple(
                fact.role_index
                for fact in facts
                if fact.state != EvidenceState.SUPPORTED
            ),
            reason=(
                None
                if direct_state == EvidenceState.SUPPORTED
                else "single-frame fixture has unavailable direct role authority"
            ),
        )
        return replace(
            phase,
            best=fit,
            direct_role_binding_authority=direct,
        ), observations

    @classmethod
    def _valid_single_frame(cls):
        phase, observations = cls._phase_fixture()
        source = cls._source()
        return phase, observations, source

    @staticmethod
    def _assert_not_single_frame_authority(testcase, authority):
        testcase.assertEqual(authority.state, EvidenceState.UNAVAILABLE)
        testcase.assertEqual(
            authority.failure_kind,
            SourceFrameWidthAuthorityFailureKind.SOURCE_WIDTH_CLOSURE_UNAVAILABLE,
        )
        testcase.assertNotEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME,
        )
        testcase.assertIsNone(authority.width_px)

    def test_one_native_frame_closes_w_with_local_and_phase_roles_below_rank_three(
        self,
    ) -> None:
        phase, observations, source = self._valid_single_frame()
        assert phase.best is not None
        original = phase.best
        original_runner = phase.runner_up
        original_rank = direct_role_constraint_rank(original)
        self.assertLess(original_rank, 3)
        self.assertEqual(
            tuple(binding.use for binding in original.role_bindings),
            (SequenceBindingUse.LOCAL_REFINEMENT, SequenceBindingUse.PHASE_ANCHOR),
        )
        assert phase.direct_role_binding_authority is not None
        self.assertTrue(
            all(
                fact.has_topology_independent_coordinate_authority
                for fact in phase.direct_role_binding_authority.facts
            )
        )
        self.assertNotEqual(
            original.role_bindings[0].evidence_group_id,
            original.role_bindings[1].evidence_group_id,
        )

        calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME,
        )
        self.assertEqual(authority.supporting_frame_ordinals, (1,))
        self.assertEqual(authority.supporting_constraint_ids, ())
        self.assertEqual(len(authority.observation_ids), 2)
        self.assertEqual(
            authority.observation_ids,
            tuple(sorted((observations[0].observation_id, observations[1].observation_id), key=str)),
        )
        self.assertEqual(
            authority.placement_phase_anchor_observation_ids,
            (None, observations[1].observation_id),
        )
        self.assertEqual(
            authority.supporting_role_observation_ids,
            (observations[0].observation_id, observations[1].observation_id),
        )
        self.assertAlmostEqual(authority.width_px.minimum, 99.6)
        self.assertAlmostEqual(authority.width_px.maximum, 100.4)
        self.assertAlmostEqual(authority.canonical_width_px, 100.0)
        self.assertEqual(calibrated.width_state.observation_ids, authority.observation_ids)
        self.assertEqual(phase.status, PhaseFitStatus.RESOLVED)
        self.assertEqual(phase.runner_up, original_runner)
        self.assertEqual(direct_role_constraint_rank(phase.best), original_rank)

    def test_single_frame_w_uses_raw_native_intersection_and_freezes_placement_identity(
        self,
    ) -> None:
        phase, observations, source = self._valid_single_frame()
        assert phase.best is not None
        measured, incomplete = complete_frame_width_observations(
            phase,
            observations,
            source.width_state.extent_projection_px(),
        )
        self.assertFalse(incomplete)
        self.assertEqual(len(measured), 1)
        ordinal, pair = measured[0]
        self.assertEqual(ordinal, 1)
        self.assertEqual(pair.start_observation_id, observations[0].observation_id)
        self.assertEqual(pair.end_observation_id, observations[1].observation_id)
        self.assertAlmostEqual(pair.width_px.minimum, 99.6)
        self.assertAlmostEqual(pair.width_px.maximum, 100.4)

        _calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )
        self.assertTrue(authority.matches_placement(phase.best))
        selected = apply_placement_source_frame_width(phase, authority)
        assert selected.best is not None
        self.assertEqual(selected.status, phase.status)
        self.assertEqual(selected.runner_up, phase.runner_up)
        self.assertEqual(selected.best.binding_observation_ids, phase.best.binding_observation_ids)
        self.assertEqual(
            tuple(binding.use for binding in selected.best.role_bindings),
            tuple(binding.use for binding in phase.best.role_bindings),
        )
        changed_anchor = list(selected.best.role_bindings)
        assert changed_anchor[0] is not None
        changed_anchor[0] = replace(
            changed_anchor[0],
            use=SequenceBindingUse.PHASE_ANCHOR,
        )
        self.assertFalse(
            authority.matches_placement(
                replace(selected.best, role_bindings=tuple(changed_anchor))
            )
        )

    def test_count_two_with_one_unobserved_frame_cannot_use_single_frame_basis(
        self,
    ) -> None:
        phase, observations = self._phase_fixture(
            count=2,
            missing_role_indices=(3,),
            local_role_indices=(0,),
        )
        _calibrated, authority = calibrate_source_frame_width(
            self._source(),
            phase,
            observations,
        )
        self._assert_not_single_frame_authority(self, authority)

    def test_missing_unsupported_partial_same_group_and_physical_conflict_do_not_promote(
        self,
    ) -> None:
        cases = (
            (
                "missing_end",
                dict(missing_role_indices=(1,), local_role_indices=()),
                self._source(),
            ),
            ("unsupported_end", dict(unsupported_role_indices=(1,)), self._source()),
            ("partial_end", dict(partial_role_indices=(1,)), self._source()),
            ("same_evidence_group", dict(same_evidence_group=True), self._source()),
            (
                "no_physical_intersection",
                {},
                self._source(frame_width_mm=2.0),
            ),
        )
        for name, kwargs, source in cases:
            with self.subTest(name=name):
                phase, observations = self._phase_fixture(**kwargs)
                _calibrated, authority = calibrate_source_frame_width(
                    source,
                    phase,
                    observations,
                )
                self._assert_not_single_frame_authority(self, authority)

    def test_overlap_frame_is_not_a_complete_native_width_pair(self) -> None:
        phase, observations = self._phase_fixture(count=2, overlap=True)
        self.assertTrue(
            any(isinstance(relation, OverlapRelation) for relation in phase.best.adjacency_relations)
        )
        _calibrated, authority = calibrate_source_frame_width(
            self._source(),
            phase,
            observations,
        )
        self._assert_not_single_frame_authority(self, authority)

    def test_complete_single_basis_cannot_forge_multiple_frames_or_missing_role_inference(
        self,
    ) -> None:
        phase, observations, source = self._valid_single_frame()
        _calibrated, authority = calibrate_source_frame_width(source, phase, observations)
        assert phase.best is not None
        with self.assertRaises(ValueError):
            replace(authority, supporting_frame_ordinals=(1, 2))
        with self.assertRaises(ValueError):
            replace(
                authority,
                observation_ids=tuple(
                    sorted((*authority.observation_ids, ObservationId("single-frame:extra")), key=str)
                ),
            )
        missing = list(phase.best.role_bindings)
        missing[0] = None
        missing_fit = replace(phase.best, role_bindings=tuple(missing))
        self.assertFalse(authority.matches_placement(missing_fit))
        with self.assertRaises(ValueError):
            apply_correlated_frame_width_inference(
                missing_fit,
                source_frame_width_authority=authority,
            )

    def test_complete_single_w_feeds_calibrated_ratio_h_without_rank_and_basis_tampering_rejects(
        self,
    ) -> None:
        aperture = ApertureAspectRatioSpec(
            "single-frame-aspect",
            0.40,
            0.45,
            2,
            2,
        )
        phase, observations = self._phase_fixture()
        source = self._source(aperture=aperture)
        calibrated, width_authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )
        ratio = derive_aperture_aspect_ratio_authority(calibrated, width_authority)
        self.assertEqual(ratio.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            ratio.width_authority_basis,
            SourceFrameWidthAuthorityBasis.COMPLETE_SINGLE_FRAME,
        )
        self.assertEqual(ratio.width_observation_ids, width_authority.observation_ids)
        self.assertEqual(ratio.independent_constraint_rank, 0)
        consumed = consume_aperture_aspect_ratio_for_cross(ratio)
        narrowed = apply_inferred_aperture_height(calibrated, consumed)
        self.assertEqual(narrowed.width_state.observation_ids, width_authority.observation_ids)
        self.assertEqual(consumed.independent_constraint_rank, 0)

        # The first real CLI probe reached the current report reader before
        # failing on the old three-ID/schema guards. Exercise those consumers
        # with the serialized production facts, including two-ID forgeries.
        from x5crop.report.read_models import typed_read_model
        from tools.regression.report_sequence_validation import _validate_source_frame_width_authority
        from tools.regression.report_validation import _read_common_proof, _validate_aperture_aspect_ratio_authority
        raw_width = typed_read_model(width_authority)
        raw_ratio = typed_read_model(ratio)
        _validate_source_frame_width_authority(raw_width, read_proof=_read_common_proof)
        _validate_aperture_aspect_ratio_authority(raw_ratio)
        for changed_basis in (None, 'independent_complete_frames', 'direct_lattice_closure'):
            altered = dict(raw_ratio, width_authority_basis=changed_basis)
            with self.subTest(report_basis=changed_basis), self.assertRaises(ValueError):
                _validate_aperture_aspect_ratio_authority(altered)
        omitted = dict(raw_ratio)
        omitted.pop('width_authority_basis')
        with self.assertRaises(ValueError):
            _validate_aperture_aspect_ratio_authority(omitted)
        extra_frame = deepcopy(raw_width)
        extra_frame['placement_phase_anchor_observation_ids'] += [None, None]
        extra_frame['supporting_role_observation_ids'] += [None, None]
        with self.assertRaises(ValueError):
            _validate_source_frame_width_authority(extra_frame, read_proof=_read_common_proof)

        with self.assertRaises(ValueError):
            replace(ratio, width_authority_basis=None)
        with self.assertRaises(ValueError):
            replace(
                ratio,
                width_authority_basis=SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
            )
        with self.assertRaises(ValueError):
            replace(
                ratio,
                width_authority_basis=SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES,
                width_observation_ids=(
                    ObservationId("ordinary-donor-a"),
                    ObservationId("ordinary-donor-b"),
                ),
            )


if __name__ == "__main__":
    unittest.main()
