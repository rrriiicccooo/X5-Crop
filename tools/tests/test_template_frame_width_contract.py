from __future__ import annotations

from dataclasses import replace
import unittest

from tools.tests.template_test_support import (
    phase_edge,
    phase_separator,
    phase_sequence_measurement,
    phase_template,
    placement_compose,
    placement_cross,
    placement_direction,
    placement_sequence,
    placement_template,
    unavailable_nominal_grid_prior,
)
from tools.tests.source_scale_fixture_support import shared_source_geometry
from x5crop.detection.photo_geometry.template_contact import observe_contact_edges
from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
from x5crop.detection.photo_geometry.template_frame_width import (
    apply_correlated_frame_width_inference,
    apply_placement_source_frame_width,
    assess_placement_source_frame_width_topology,
    calibrate_source_frame_width,
    SourceFrameWidthAuthority,
    SourceFrameWidthAuthorityFailureKind,
    SourceFrameWidthAuthorityPlacementScope,
)
from x5crop.detection.photo_geometry.model import BoundaryRole
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
    DirectRoleAuthorityFact,
    DirectRoleBindingAuthority,
    assess_direct_role_binding_authority,
)
from x5crop.detection.photo_geometry.template_adjacency_coverage import (
    AdjacencyCoverageState,
    AdjacencyObservationCoverage,
    AdjacencyTraceCoverage,
)
from x5crop.detection.photo_geometry.template_adjacency_topology import observe_adjacency_continuity
from x5crop.detection.photo_geometry.template_model import (
    FrameWidthInferenceFailureKind,
    SeparatorRelation,
    SeparatorRelationKind,
    SequenceBindingUse,
    SourceFrameWidthAuthorityBasis,
    adjacency_prefix_intervals,
    measured_separator_relation_kind,
    realize_adjacency_relations,
    template_role_interval,
)
from x5crop.detection.photo_geometry.template_lattice_authority import (
    assess_global_lattice_authority,
    direct_role_constraint_rank,
)
from x5crop.detection.photo_geometry.template_outer_frame_authority import assess_outer_frame_observation_authority
from x5crop.domain import EvidenceState, FiniteInterval, ObservationId, PositiveInterval
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_phase_model import (
    GlobalLatticeAuthorityEvidence,
    PhaseFailureKind,
    PhaseFitStatus,
    SourceFrameWidthTopologyFailureKind,
    TemplatePhaseInput,
)
from x5crop.formats import FramePhysicalSpec


class TemplateFrameWidthContractTest(unittest.TestCase):
    @staticmethod
    def _independent_width_authority(
        fit,
        observation_ids: tuple[ObservationId, ...],
        *,
        supporting_frame_ordinals: tuple[int, ...] = (1, 2),
    ) -> SourceFrameWidthAuthority:
        return SourceFrameWidthAuthority(
            authority_id="test-independent-source-width",
            state=EvidenceState.SUPPORTED,
            placement_scope=(
                SourceFrameWidthAuthorityPlacementScope.RESOLVED_PLACEMENT
            ),
            placement_integer_slot_offset=(
                fit.phase_lattice_fit.integer_slot_offset
            ),
            placement_phase_anchor_observation_ids=tuple(
                binding.observation_id
                if binding is not None
                and binding.use == SequenceBindingUse.PHASE_ANCHOR
                else None
                for binding in fit.role_bindings
            ),
            supporting_role_observation_ids=tuple(
                binding.observation_id
                if binding is not None
                and binding.observation_id in set(observation_ids)
                else None
                for binding in fit.role_bindings
            ),
            basis=(
                SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
            ),
            supporting_frame_ordinals=supporting_frame_ordinals,
            supporting_constraint_ids=(),
            width_px=FiniteInterval(
                fit.pitch_fit.frame_width_px.minimum,
                fit.pitch_fit.frame_width_px.maximum,
            ),
            canonical_width_px=fit.pitch_fit.canonical_frame_width_px,
            observation_ids=observation_ids,
            failure_kind=None,
            reason=None,
        )

    @classmethod
    def _source_width_topology_fixture(
        cls,
        previous_end_interval: FiniteInterval,
    ):
        observations = tuple(
            phase_edge(f"source-width-topology:{index}", coordinate)
            for index, coordinate in enumerate(
                (40.0, 140.0, 160.0, 260.0, 280.0, 380.0, 400.0, 500.0)
            )
        )
        phase = fit_template_phase(observations, phase_template(4))
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        assert bindings[3] is not None and bindings[4] is not None
        bindings[3] = replace(
            bindings[3],
            canonical_position_px=previous_end_interval.center,
            fit_position_interval_px=previous_end_interval,
            full_position_interval_px=previous_end_interval,
        )
        bindings[4] = None
        selected = replace(
            phase.best,
            role_bindings=tuple(bindings),
        )
        phase = replace(phase, best=selected)
        authority = cls._independent_width_authority(
            selected,
            tuple(
                observations[index].observation_id
                for index in (0, 1, 6, 7)
            ),
            supporting_frame_ordinals=(1, 4),
        )
        return phase, authority

    @staticmethod
    def _apply_width_and_topology(phase, authority):
        selected = apply_placement_source_frame_width(phase, authority)
        assert selected.best is not None
        inferred = apply_correlated_frame_width_inference(
            selected.best,
            source_frame_width_authority=authority,
        )
        return assess_placement_source_frame_width_topology(
            replace(selected, best=inferred),
            authority,
        )

    def test_source_width_inference_preserves_normal_adjacency_for_full_interval(
        self,
    ) -> None:
        phase, authority = self._source_width_topology_fixture(
            FiniteInterval(259.8, 260.2)
        )

        selected = self._apply_width_and_topology(phase, authority)

        self.assertEqual(selected.status, PhaseFitStatus.RESOLVED)
        assessment = selected.source_frame_width_topology_assessment
        assert assessment is not None
        self.assertEqual(assessment.state, EvidenceState.SUPPORTED)
        self.assertIsNone(assessment.failure_kind)
        self.assertEqual(len(assessment.facts), 1)
        self.assertEqual(assessment.facts[0].relation_ordinal, 2)
        self.assertEqual(assessment.facts[0].inferred_role_indices, (4,))
        self.assertGreaterEqual(
            assessment.facts[0].signed_gap_interval_px.minimum,
            0.0,
        )

    def test_source_width_inference_cannot_choose_a_favorable_normal_state(
        self,
    ) -> None:
        phase, authority = self._source_width_topology_fixture(
            FiniteInterval(270.0, 290.0)
        )

        selected = self._apply_width_and_topology(phase, authority)

        self.assertEqual(selected.status, PhaseFitStatus.UNRESOLVED)
        self.assertEqual(
            selected.failure_kind,
            PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED,
        )
        assessment = selected.source_frame_width_topology_assessment
        assert assessment is not None
        self.assertEqual(assessment.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(
            assessment.failure_kind,
            SourceFrameWidthTopologyFailureKind.NORMAL_ADJACENCY_UNRESOLVED,
        )
        self.assertLess(assessment.facts[0].signed_gap_interval_px.minimum, 0.0)
        self.assertGreater(
            assessment.facts[0].signed_gap_interval_px.maximum,
            0.0,
        )

    def test_topology_consumes_placement_intersection_not_raw_measurement(self) -> None:
        phase, authority = self._source_width_topology_fixture(
            FiniteInterval(269.8, 270.2)
        )
        authority = replace(
            authority, width_px=FiniteInterval(80.0, 120.0),
            canonical_width_px=110.0,
        )

        selected = self._apply_width_and_topology(phase, authority)

        self.assertEqual(selected.status, PhaseFitStatus.RESOLVED)
        assessment = selected.source_frame_width_topology_assessment
        assert assessment is not None and selected.best is not None
        self.assertEqual(assessment.state, EvidenceState.SUPPORTED)
        self.assertGreater(assessment.facts[0].signed_gap_interval_px.minimum, 0.0)
        self.assertLess(selected.best.pitch_fit.frame_width_px.maximum, 110.0)
        self.assertEqual(authority.width_px, FiniteInterval(80.0, 120.0))

    def test_source_width_inference_reports_certain_unproved_overlap(
        self,
    ) -> None:
        phase, authority = self._source_width_topology_fixture(
            FiniteInterval(285.0, 295.0)
        )

        selected = self._apply_width_and_topology(phase, authority)

        self.assertEqual(selected.status, PhaseFitStatus.UNRESOLVED)
        self.assertEqual(
            selected.failure_kind,
            PhaseFailureKind.ADJACENCY_TOPOLOGY_UNRESOLVED,
        )
        assessment = selected.source_frame_width_topology_assessment
        assert assessment is not None
        self.assertEqual(assessment.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            assessment.failure_kind,
            SourceFrameWidthTopologyFailureKind.NORMAL_ADJACENCY_CONTRADICTED,
        )
        self.assertLess(assessment.facts[0].signed_gap_interval_px.maximum, 0.0)

    def test_grid_only_frame_does_not_claim_opposite_width_topology(
        self,
    ) -> None:
        phase, _authority = self._source_width_topology_fixture(
            FiniteInterval(259.8, 260.2)
        )
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        bindings[5] = None
        fit = replace(phase.best, role_bindings=tuple(bindings))
        phase = replace(phase, best=fit)
        authority = self._independent_width_authority(
            fit,
            tuple(
                binding.observation_id
                for index in (0, 1, 6, 7)
                if (binding := fit.role_bindings[index]) is not None
            ),
            supporting_frame_ordinals=(1, 4),
        )
        selected = apply_placement_source_frame_width(phase, authority)
        assert selected.best is not None
        inferred = apply_correlated_frame_width_inference(
            selected.best,
            source_frame_width_authority=authority,
        )

        assessed = assess_placement_source_frame_width_topology(
            replace(selected, best=inferred),
            authority,
        )

        self.assertIsNone(inferred.frame_width_inference)
        self.assertEqual(assessed.status, PhaseFitStatus.RESOLVED)
        topology = assessed.source_frame_width_topology_assessment
        assert topology is not None
        self.assertEqual(topology.state, EvidenceState.SUPPORTED)
        self.assertFalse(topology.facts)

    def test_grid_neighbour_does_not_turn_correlated_marginals_into_counterevidence(self) -> None:
        phase, authority = self._source_width_topology_fixture(
            FiniteInterval(270.0, 290.0)
        )
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        bindings[2] = bindings[3] = None
        fit = replace(
            phase.best, role_bindings=tuple(bindings), phase_support_coverage=1.0,
        )
        authority = self._independent_width_authority(
            fit, authority.observation_ids, supporting_frame_ordinals=(1, 4),
        )

        selected = self._apply_width_and_topology(replace(phase, best=fit), authority)

        self.assertEqual(selected.status, phase.status)
        assert selected.best is not None
        self.assertEqual(selected.best.completely_unobserved_frame_ordinals, (2,))
        self.assertEqual(selected.best.frame_width_inference.inferred_role_indices, (4,))
        topology = selected.source_frame_width_topology_assessment
        assert topology is not None
        self.assertFalse(topology.facts)
        self.assertEqual(selected.adjacency_observation_coverage, phase.adjacency_observation_coverage)

    @staticmethod
    def _with_selected_width_prerequisites(phase, observations):
        assert phase.best is not None
        facts = tuple(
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
                independent_support_region_count=3,
                bases=(DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,),
                blocking_material_conflict_ids=(),
                state=EvidenceState.SUPPORTED,
            )
            for role_index, binding in enumerate(phase.best.role_bindings)
            if binding is not None
        )
        direct = DirectRoleBindingAuthority(
            state=EvidenceState.SUPPORTED,
            facts=facts,
            unsupported_role_indices=(),
            reason=None,
        )
        phase_input = TemplatePhaseInput(
            observations=observations,
            separator_bands=(),
            template=phase.template,
            calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(phase.template),
            scale_px_per_mm=None,
            holder_span_px=None,
            phase_authority_px=None,
        )
        lattice = assess_global_lattice_authority(
            phase.best,
            phase_input,
            direct_role_authority=direct,
        )
        return replace(
            phase,
            direct_role_binding_authority=direct,
            global_lattice_authority=lattice,
        )

    @classmethod
    def _with_rank_two_selected_width_prerequisites(
        cls,
        phase,
        observations,
    ):
        assert phase.best is not None
        retained_phase_anchor = False
        bindings = []
        for binding in phase.best.role_bindings:
            if binding is None:
                bindings.append(None)
            elif not retained_phase_anchor:
                retained_phase_anchor = True
                bindings.append(binding)
            else:
                bindings.append(
                    replace(binding, use=SequenceBindingUse.LOCAL_REFINEMENT)
                )
        selected = replace(
            phase,
            best=replace(
                phase.best,
                role_bindings=tuple(bindings),
                phase_support_coverage=1.0,
            ),
        )
        selected = cls._with_selected_width_prerequisites(
            selected,
            observations,
        )
        assert selected.best is not None
        direct = selected.direct_role_binding_authority
        assert direct is not None
        phase_input = TemplatePhaseInput(
            observations=observations,
            separator_bands=(),
            template=selected.template,
            calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(selected.template),
            scale_px_per_mm=None,
            holder_span_px=None,
            phase_authority_px=None,
            global_lattice_evidence=GlobalLatticeAuthorityEvidence(
                pitch_observation_ids=(observations[-1].observation_id,),
            ),
        )
        lattice = assess_global_lattice_authority(
            selected.best,
            phase_input,
            direct_role_authority=direct,
        )
        if lattice.joint_constraint_rank != 2:
            raise AssertionError("rank-two source-W test fixture is invalid")
        return replace(
            selected,
            global_lattice_authority=lattice,
            outer_frame_observation_authority=(
                assess_outer_frame_observation_authority(selected.best)
            ),
        )

    @staticmethod
    def _local_role_fixture(*, local: bool = True):
        template = placement_template(4)
        original = placement_sequence(template)
        bindings = list(original.role_bindings)
        assert bindings[4] is not None
        if local:
            bindings[4] = replace(
                bindings[4],
                use=SequenceBindingUse.LOCAL_REFINEMENT,
            )
        fit = replace(original, role_bindings=tuple(bindings))
        observations = tuple(
            replace(
                phase_edge(f"sequence:{index}", coordinate),
                qualified_anchor_roles=(
                    BoundaryRole.START
                    if index % 2 == 0
                    else BoundaryRole.END,
                ),
                trace_coordinates_px=(
                    (10, 20) if index == 4 else (0, 10, 20)
                ),
                support_fraction=(2.0 / 3.0 if index == 4 else 1.0),
                continuous_support_fraction=(
                    2.0 / 3.0 if index == 4 else 1.0
                ),
            )
            for index, coordinate in enumerate(
                original.model_role_positions_px
            )
        )
        facts = tuple(
            DirectRoleAuthorityFact(
                role_index=index,
                lane_ordinal=index // 2 + 1,
                role=(
                    BoundaryRole.START
                    if index % 2 == 0
                    else BoundaryRole.END
                ),
                observation_id=ObservationId(f"sequence:{index}"),
                evidence_group_id=ObservationId(f"sequence:{index}"),
                independent_support_region_count=(2 if index == 4 else 3),
                bases=(
                    ()
                    if index == 4
                    else (DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE,)
                ),
                blocking_material_conflict_ids=(),
                state=(
                    EvidenceState.UNAVAILABLE
                    if index == 4
                    else EvidenceState.SUPPORTED
                ),
            )
            for index in range(8)
        )
        authority = DirectRoleBindingAuthority(
            state=EvidenceState.UNAVAILABLE,
            facts=facts,
            unsupported_role_indices=(4,),
            reason="role 4 has no coordinate authority",
        )
        return fit, observations, authority

    def test_lattice_rank_counts_one_row_per_physical_evidence_group(
        self,
    ) -> None:
        observations = (
            phase_edge("rank-group:start:1", 40.0),
            phase_edge("rank-group:end:1", 140.0),
            phase_edge("rank-group:start:2", 160.0),
            phase_edge("rank-group:end:2", 260.0),
        )
        phase = fit_template_phase(observations, phase_template(2))
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        assert all(binding is not None for binding in bindings)
        shared_group = ObservationId("rank-group:shared-separator")
        bindings[1] = replace(bindings[1], evidence_group_id=shared_group)
        bindings[2] = replace(bindings[2], evidence_group_id=shared_group)
        bindings[3] = None
        correlated = replace(
            phase.best,
            role_bindings=tuple(bindings),
            phase_support_coverage=2.0,
        )

        self.assertEqual(direct_role_constraint_rank(correlated), 2)
        bindings[3] = phase.best.role_bindings[3]
        independent = replace(correlated, role_bindings=tuple(bindings))
        self.assertEqual(direct_role_constraint_rank(independent), 3)

    def test_non_adjacent_direct_frames_close_one_source_width_hull(self) -> None:
        observations = (
            phase_edge("frame-1-start", 40.0),
            phase_edge("frame-1-end", 139.0),
            phase_edge("frame-3-start", 280.0),
            phase_edge("frame-3-end", 381.0),
        )
        template = replace(
            phase_template(3),
            frame_width_px=PositiveInterval(99.0, 101.0),
            nominal_gap_px=FiniteInterval(19.0, 21.0),
        )
        phase = fit_template_phase(observations, template)
        self.assertEqual(phase.status, PhaseFitStatus.RESOLVED)
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        phase = self._with_selected_width_prerequisites(phase, observations)
        calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        width = calibrated.width_state.extent_projection_px()
        self.assertAlmostEqual(width.minimum, 98.6)
        self.assertAlmostEqual(width.maximum, 101.4)
        self.assertEqual(len(calibrated.width_state.observation_ids), 4)
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
        )
        self.assertEqual(len(authority.supporting_constraint_ids), 4)
        self.assertEqual(authority.supporting_frame_ordinals, (1, 3))
        self.assertEqual(
            authority.observation_ids,
            calibrated.width_state.observation_ids,
        )
        self.assertEqual(
            authority.observation_ids,
            tuple(sorted(authority.observation_ids, key=str)),
        )
        selected = apply_placement_source_frame_width(phase, authority)
        assert selected.best is not None and phase.best is not None
        self.assertEqual(selected.runner_up, phase.runner_up)
        self.assertEqual(
            selected.best.binding_observation_ids,
            phase.best.binding_observation_ids,
        )
        for selected_position, original_position in zip(
            selected.best.model_role_positions_px,
            phase.best.model_role_positions_px,
            strict=True,
        ):
            self.assertAlmostEqual(selected_position, original_position)
        self.assertGreaterEqual(
            selected.best.pitch_fit.frame_width_px.minimum,
            width.minimum,
        )
        self.assertLessEqual(
            selected.best.pitch_fit.frame_width_px.maximum,
            width.maximum,
        )
        self.assertLessEqual(
            selected.best.pitch_fit.frame_width_px.minimum,
            selected.best.pitch_fit.canonical_frame_width_px,
        )
        self.assertGreaterEqual(
            selected.best.pitch_fit.frame_width_px.maximum,
            selected.best.pitch_fit.canonical_frame_width_px,
        )

    def test_complete_frames_and_direct_lattice_reconcile_one_source_width(
        self,
    ) -> None:
        observations = (
            phase_edge("a-frame-1-start", 40.0),
            phase_edge("b-frame-1-end", 140.0),
            phase_edge("c-frame-3-start", 280.0),
            replace(
                phase_edge("z-frame-3-end", 380.0),
                full_position_interval_px=FiniteInterval(370.0, 390.0),
            ),
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)),
            observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
        )
        self.assertEqual(authority.supporting_frame_ordinals, (1, 3))
        self.assertEqual(len(authority.supporting_constraint_ids), 4)
        self.assertEqual(len(authority.observation_ids), 4)
        width = calibrated.width_state.extent_projection_px()
        self.assertAlmostEqual(width.minimum, 94.7)
        self.assertAlmostEqual(width.maximum, 105.3)

    def test_direct_lattice_width_consumes_every_retained_constraint(
        self,
    ) -> None:
        template = replace(
            phase_template(3),
            frame_width_px=FiniteInterval(90.0, 110.0),
            nominal_gap_px=FiniteInterval(10.0, 30.0),
        )
        observations = (
            replace(
                phase_edge("a-wide-frame-1-end", 140.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                full_position_interval_px=FiniteInterval(130.0, 150.0),
                polarity=-1,
            ),
            replace(
                phase_edge("b-frame-2-start", 160.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
            replace(
                phase_edge("c-frame-3-start", 280.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
            replace(
                phase_edge("d-frame-3-end", 380.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                polarity=-1,
            ),
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(
                observations,
                template,
                phase_authority_px=FiniteInterval(39.0, 41.0),
            ),
            observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval(9.0, 11.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
        )
        self.assertEqual(len(authority.supporting_constraint_ids), 4)
        self.assertEqual(len(authority.observation_ids), 4)
        assert authority.width_px is not None
        self.assertGreater(authority.width_px.minimum, 96.0)
        self.assertLess(authority.width_px.maximum, 104.0)

    def test_direct_lattice_width_retains_physical_intersection_when_center_is_outside(self) -> None:
        for measured_width, radius, expected_state in (
            (88.0, 24.0, EvidenceState.SUPPORTED),
            (112.0, 24.0, EvidenceState.SUPPORTED),
            (88.0, 1.0, EvidenceState.CONTRADICTED),
            (112.0, 1.0, EvidenceState.CONTRADICTED),
        ):
            with self.subTest(measured_width=measured_width, radius=radius):
                template = replace(phase_template(3),
                    frame_width_px=FiniteInterval(80.0, 118.0),
                    nominal_gap_px=FiniteInterval(0.0, 46.0))
                observations = (
                    replace(phase_edge("full-width:start:1", 40.0),
                            qualified_anchor_roles=(BoundaryRole.START,)),
                    replace(phase_edge("full-width:start:2", 160.0),
                            qualified_anchor_roles=(BoundaryRole.START,)),
                    replace(phase_edge("full-width:end:3", 280.0 + measured_width),
                            qualified_anchor_roles=(BoundaryRole.END,), polarity=-1,
                            full_position_interval_px=FiniteInterval(
                                280.0 + measured_width - radius,
                                280.0 + measured_width + radius)),
                )
                phase = self._with_selected_width_prerequisites(
                    fit_template_phase(observations, template,
                                       phase_authority_px=FiniteInterval(39.0, 41.0)),
                    observations)
                source = shared_source_geometry(FramePhysicalSpec(10.0, 24.0, None),
                    width_scale_px_per_mm=PositiveInterval.exact(10.0),
                    height_scale_px_per_mm=PositiveInterval.exact(10.0))
                physical = source.width_state.extent_projection_px()
                self.assertFalse(physical.contains(measured_width))
                original_fit = phase.best
                calibrated, authority = calibrate_source_frame_width(source, phase, observations)
                self.assertEqual(authority.state, expected_state)
                self.assertEqual(phase.best, original_fit)
                if expected_state == EvidenceState.CONTRADICTED:
                    self.assertEqual(calibrated, source)
                    self.assertEqual(authority.failure_kind,
                                     SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT)
                    self.assertEqual(authority.reason,
                                     "direct lattice W interval has no physical source state")
                    continue
                self.assertEqual(authority.basis, SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE)
                self.assertEqual(len(authority.supporting_constraint_ids), 3)
                self.assertEqual(set(authority.observation_ids),
                                 {observation.observation_id for observation in observations})
                self.assertEqual(calibrated.width_state.extent_projection_px(), physical)

    def test_incompatible_retained_direct_constraint_is_width_conflict(
        self,
    ) -> None:
        template = replace(
            phase_template(3),
            frame_width_px=FiniteInterval(90.0, 110.0),
            nominal_gap_px=FiniteInterval(10.0, 30.0),
        )
        observations = (
            replace(
                phase_edge("a-wide-frame-1-end", 140.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                full_position_interval_px=FiniteInterval(130.0, 150.0),
                polarity=-1,
            ),
            replace(
                phase_edge("b-frame-2-start", 160.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
            replace(
                phase_edge("c-frame-3-start", 280.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
            replace(
                phase_edge("d-frame-3-end", 380.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                polarity=-1,
            ),
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(
                observations,
                template,
                phase_authority_px=FiniteInterval(39.0, 41.0),
            ),
            observations,
        )
        lattice = phase.global_lattice_authority
        assert lattice is not None
        contradictory = tuple(
            replace(
                constraint,
                value_interval_px=FiniteInterval(409.8, 410.2),
            )
            if constraint.role_index == 5
            else constraint
            for constraint in lattice.constraints
        )
        phase = replace(
            phase,
            global_lattice_authority=replace(
                lattice,
                constraints=contradictory,
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval(9.0, 11.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        retained, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(retained, source)
        self.assertEqual(authority.state, EvidenceState.CONTRADICTED)
        self.assertEqual(
            authority.failure_kind,
            SourceFrameWidthAuthorityFailureKind.PHYSICAL_WIDTH_CONFLICT,
        )
        self.assertEqual(
            authority.reason,
            "direct lattice W estimate leaves the physical source distribution",
        )

    def test_overdetermined_direct_residual_reconciles_complete_frame_width(
        self,
    ) -> None:
        observations = (
            phase_edge("a-frame-1-start", 40.0),
            phase_edge("b-frame-1-end", 140.0),
            phase_edge("c-frame-3-start", 280.0),
            phase_edge("z-frame-3-end", 380.0),
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)),
            observations,
        )
        lattice = phase.global_lattice_authority
        assert phase.best is not None and lattice is not None
        constraints = tuple(
            replace(
                constraint,
                value_interval_px=FiniteInterval(145.0, 145.0),
            )
            if constraint.role_index == 1
            else constraint
            for constraint in lattice.constraints
        )
        phase = replace(
            phase,
            best=replace(
                phase.best,
                pitch_fit=replace(
                    phase.best.pitch_fit,
                    frame_width_px=FiniteInterval(90.0, 110.0),
                ),
            ),
            global_lattice_authority=replace(
                lattice,
                constraints=constraints,
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.RECONCILED_DIRECT_CONSTRAINTS,
        )
        self.assertEqual(len(authority.supporting_constraint_ids), 4)
        width = calibrated.width_state.extent_projection_px()
        self.assertTrue(width.contains(100.0))
        self.assertLess(width.maximum - width.minimum, 1.0)

    def test_rank_three_direct_roles_close_correlated_source_width(self) -> None:
        observations = (
            replace(
                phase_edge("rank-three-frame-1-end", 140.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                polarity=-1,
            ),
            replace(
                phase_edge("rank-three-frame-2-start", 160.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
            replace(
                phase_edge("rank-three-frame-3-start", 280.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
        )
        phase = fit_template_phase(
            observations,
            phase_template(3),
            phase_authority_px=FiniteInterval(39.0, 41.0),
        )
        phase = self._with_selected_width_prerequisites(
            phase,
            observations,
        )
        assert phase.global_lattice_authority is not None
        self.assertEqual(
            phase.global_lattice_authority.direct_role_constraint_rank,
            3,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
        )
        self.assertEqual(len(authority.supporting_constraint_ids), 3)
        self.assertFalse(authority.supporting_frame_ordinals)
        self.assertEqual(authority.observation_ids, tuple(
            sorted(
                (item.observation_id for item in observations),
                key=str,
            )
        ))
        width = calibrated.width_state.extent_projection_px()
        self.assertAlmostEqual(width.minimum, 99.2)
        self.assertAlmostEqual(width.maximum, 100.8)
        selected = apply_placement_source_frame_width(phase, authority)
        assert selected.best is not None
        source_binding = selected.best.role_bindings[1]
        assert source_binding is not None
        local_identity = ObservationId("rank-three-unrelated-local")
        local_position = selected.best.model_role_positions_px[0]
        local_bindings = list(selected.best.role_bindings)
        local_bindings[0] = replace(
            source_binding,
            use=SequenceBindingUse.LOCAL_REFINEMENT,
            observation_id=local_identity,
            evidence_group_id=local_identity,
            canonical_position_px=local_position,
            fit_position_interval_px=FiniteInterval.exact(local_position),
            full_position_interval_px=FiniteInterval.exact(local_position),
            line_evidence=None,
        )
        with_unrelated_local = replace(
            selected.best,
            role_bindings=tuple(local_bindings),
        )
        self.assertTrue(
            authority.matches_placement(with_unrelated_local)
        )
        inferred_with_local = apply_correlated_frame_width_inference(
            with_unrelated_local,
            source_frame_width_authority=authority,
        )
        assert inferred_with_local.frame_width_inference is not None
        self.assertEqual(
            inferred_with_local.frame_width_inference.state,
            EvidenceState.SUPPORTED,
        )
        blocked_by_projected_line = apply_correlated_frame_width_inference(
            selected.best,
            source_frame_width_authority=authority,
            projected_counterevidence_role_indices=(0,),
        )
        assert blocked_by_projected_line.frame_width_inference is not None
        self.assertEqual(
            blocked_by_projected_line.frame_width_inference.failure_kind,
            FrameWidthInferenceFailureKind.DIRECT_LATTICE_COUNTEREVIDENCE,
        )
        changed_phase_anchors = list(selected.best.role_bindings)
        changed_phase_anchors[1] = replace(
            source_binding,
            use=SequenceBindingUse.LOCAL_REFINEMENT,
        )
        self.assertFalse(
            authority.matches_placement(
                replace(
                    selected.best,
                    role_bindings=tuple(changed_phase_anchors),
                )
            )
        )
        inferred = apply_correlated_frame_width_inference(
            selected.best,
            source_frame_width_authority=authority,
        )
        assert inferred.frame_width_inference is not None
        self.assertEqual(
            inferred.frame_width_inference.state,
            EvidenceState.SUPPORTED,
        )
        self.assertEqual(
            inferred.frame_width_inference.inferred_role_indices,
            (0, 3, 5),
        )
        self.assertEqual(
            inferred.frame_width_inference.authority_basis,
            SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
        )

    def test_direct_lattice_width_preserves_measured_gap_prefix(self) -> None:
        observations = (
            replace(
                phase_edge("wide-frame-1-end", 140.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                polarity=-1,
            ),
            replace(
                phase_edge("wide-frame-2-start", 165.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
            replace(
                phase_edge("wide-frame-2-end", 265.0),
                qualified_anchor_roles=(BoundaryRole.END,),
                polarity=-1,
            ),
            replace(
                phase_edge("wide-frame-3-start", 285.0),
                qualified_anchor_roles=(BoundaryRole.START,),
                polarity=1,
            ),
        )
        relation = SeparatorRelation(
            relation_ordinal=1,
            kind=measured_separator_relation_kind(5.0),
            delta_interval_px=FiniteInterval.exact(5.0),
            canonical_delta_px=5.0,
            separator_band_observation_id=ObservationId("wide-band:1"),
            end_edge_observation_id=observations[0].observation_id,
            next_start_edge_observation_id=observations[1].observation_id,
            signed_gap_interval_px=FiniteInterval.exact(25.0),
            canonical_signed_gap_px=25.0,
        )
        phase = fit_template_phase(
            observations,
            phase_template(3),
            phase_authority_px=FiniteInterval(39.0, 41.0),
            adjacency_relations=(relation,),
        )
        phase = self._with_selected_width_prerequisites(
            phase,
            observations,
        )
        lattice = phase.global_lattice_authority
        assert lattice is not None
        end_2_constraint = next(
            item
            for item in lattice.constraints
            if item.observation_ids == (observations[2].observation_id,)
        )
        self.assertEqual(
            end_2_constraint.value_interval_px,
            FiniteInterval(
                observations[2].full_position_interval_px.minimum - 25.0,
                observations[2].full_position_interval_px.maximum - 25.0,
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.basis,
            SourceFrameWidthAuthorityBasis.DIRECT_LATTICE_CLOSURE,
        )
        assert authority.width_px is not None
        self.assertAlmostEqual(authority.width_px.minimum, 99.6)
        self.assertAlmostEqual(authority.width_px.maximum, 100.4)

    def test_source_width_rebinds_measured_delta_without_moving_edges(
        self,
    ) -> None:
        observations = (
            phase_edge("frame-1-start", 40.0),
            phase_edge("frame-1-end", 140.0),
            phase_edge("frame-2-start", 160.0),
            phase_edge("frame-2-end", 260.0),
            phase_edge("frame-3-start", 280.0),
            phase_edge("frame-3-end", 380.0),
        )
        template = replace(
            phase_template(3),
            frame_width_px=PositiveInterval(99.0, 101.0),
            nominal_gap_px=FiniteInterval(19.0, 21.0),
        )
        phase = fit_template_phase(observations, template)
        assert phase.best is not None
        fit = replace(
            phase.best,
            pitch_fit=replace(
                phase.best.pitch_fit,
                frame_width_px=PositiveInterval(99.0, 101.0),
            ),
        )
        end_binding = fit.role_bindings[1]
        start_binding = fit.role_bindings[2]
        assert end_binding is not None and start_binding is not None
        signed_gap = fit.template.direction * (
            fit.model_role_positions_px[2]
            - fit.model_role_positions_px[1]
        )
        delta = (
            fit.pitch_fit.canonical_frame_width_px
            - fit.pitch_fit.canonical_pitch_px
            + signed_gap
        )
        relation = SeparatorRelation(
            relation_ordinal=1,
            kind=measured_separator_relation_kind(delta),
            delta_interval_px=FiniteInterval(delta - 2.0, delta + 2.0),
            canonical_delta_px=delta,
            separator_band_observation_id=ObservationId("separator-band:1"),
            end_edge_observation_id=end_binding.observation_id,
            next_start_edge_observation_id=start_binding.observation_id,
            signed_gap_interval_px=FiniteInterval.exact(signed_gap),
            canonical_signed_gap_px=signed_gap,
        )
        fit = replace(fit, adjacency_relations=(relation,))
        phase = replace(phase, best=fit)
        # Use the declared feasible endpoint, not a BLAS-dependent fitted
        # value plus one: 100 + roundoff + 1 can leave the exact [99, 101] fit.
        selected_width = fit.pitch_fit.frame_width_px.maximum
        authority = SourceFrameWidthAuthority(
            authority_id="source-width:test",
            state=EvidenceState.SUPPORTED,
            placement_scope=(
                SourceFrameWidthAuthorityPlacementScope.RESOLVED_PLACEMENT
            ),
            placement_integer_slot_offset=(
                fit.phase_lattice_fit.integer_slot_offset
            ),
            placement_phase_anchor_observation_ids=tuple(
                binding.observation_id
                if binding is not None
                and binding.use == SequenceBindingUse.PHASE_ANCHOR
                else None
                for binding in fit.role_bindings
            ),
            supporting_role_observation_ids=tuple(
                binding.observation_id
                if binding is not None
                and binding.observation_id
                in {
                    observations[0].observation_id,
                    observations[1].observation_id,
                    observations[4].observation_id,
                    observations[5].observation_id,
                }
                else None
                for binding in fit.role_bindings
            ),
            basis=(
                SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES
            ),
            supporting_frame_ordinals=(1, 3),
            supporting_constraint_ids=(),
            width_px=FiniteInterval(
                fit.pitch_fit.frame_width_px.minimum,
                fit.pitch_fit.frame_width_px.maximum,
            ),
            canonical_width_px=selected_width,
            observation_ids=tuple(
                sorted(
                    (
                        observations[0].observation_id,
                        observations[1].observation_id,
                        observations[4].observation_id,
                        observations[5].observation_id,
                    ),
                    key=str,
                )
            ),
            failure_kind=None,
            reason=None,
        )

        preserved = apply_placement_source_frame_width(phase, authority)
        assert preserved.best is not None
        self.assertEqual(preserved.best.role_bindings, fit.role_bindings)
        for actual, expected in zip(
            preserved.best.model_role_positions_px, fit.model_role_positions_px,
            strict=True,
        ):
            self.assertAlmostEqual(actual, expected, delta=1.0e-9)
        self.assertEqual(
            preserved.best.pitch_fit.canonical_frame_width_px,
            fit.pitch_fit.canonical_frame_width_px,
        )
        authority = replace(
            authority, width_px=FiniteInterval.exact(selected_width),
        )
        selected = apply_placement_source_frame_width(phase, authority)

        assert selected.best is not None
        self.assertEqual(selected.best.role_bindings, fit.role_bindings)
        self.assertEqual(selected.status, phase.status)
        self.assertEqual(selected.runner_up, phase.runner_up)
        self.assertAlmostEqual(
            selected.best.model_role_positions_px[1]
            - selected.best.model_role_positions_px[0],
            selected_width,
        )
        self.assertAlmostEqual(
            selected.best.model_role_positions_px[2]
            - selected.best.model_role_positions_px[1],
            signed_gap,
        )
        (selected_relation,) = selected.best.adjacency_relations
        self.assertAlmostEqual(
            selected_relation.canonical_delta_px,
            selected_width
            - fit.pitch_fit.canonical_pitch_px
            + signed_gap,
        )

    def test_changed_source_width_rebuilds_grid_gap_and_joint_role_state(self) -> None:
        template = replace(
            placement_template(3), frame_width_px=PositiveInterval(90.0, 110.0),
            nominal_gap_px=FiniteInterval(10.0, 30.0),
        )
        fit = placement_sequence(template, missing=(0, 1))
        bindings = tuple(
            replace(
                binding,
                canonical_position_px=binding.canonical_position_px - 5.0,
                fit_position_interval_px=FiniteInterval.exact(
                    binding.canonical_position_px - 5.0
                ),
                full_position_interval_px=FiniteInterval.exact(
                    binding.canonical_position_px - 5.0
                ),
            ) if binding is not None and index % 2 else binding
            for index, binding in enumerate(fit.role_bindings)
        )
        fit = replace(
            fit, role_bindings=bindings,
            pitch_fit=replace(fit.pitch_fit, gap_interval_px=FiniteInterval.exact(20.0)),
        )
        phase = replace(
            fit_template_phase((), template), best=fit,
        )
        authority = replace(
            self._independent_width_authority(
                fit, tuple(sorted(fit.bound_observation_ids)),
                supporting_frame_ordinals=(2, 3),
            ),
            width_px=FiniteInterval.exact(95.0), canonical_width_px=95.0,
        )

        selected = apply_placement_source_frame_width(phase, authority)

        self.assertEqual(selected.status, phase.status)
        self.assertEqual(selected.failure_kind, phase.failure_kind)
        self.assertEqual(selected.best.role_bindings, bindings)
        self.assertEqual(selected.best.pitch_fit.gap_interval_px, FiniteInterval.exact(25.0))
        projection = project_format_placement(placement_compose(
            template, selected.best,
            placement_cross(template, direction=placement_direction()),
        ))
        self.assertTrue(projection.frame_states[0])
        self.assertTrue(all(
            abs(state.sequence_end_px - state.sequence_start_px - 95.0) < 1.0e-9
            for state in projection.frame_states[0]
        ))

    @classmethod
    def _source_width_grid_fixture(cls):
        template = replace(
            placement_template(3),
            frame_width_px=PositiveInterval(90.0, 110.0),
            nominal_gap_px=FiniteInterval(10.0, 30.0),
        )
        fit = placement_sequence(template, missing=(0, 1))
        bindings = list(fit.role_bindings)
        assert bindings[2] is not None
        bindings[2] = replace(
            bindings[2],
            fit_position_interval_px=FiniteInterval(219.5, 220.5),
            full_position_interval_px=FiniteInterval(215.0, 225.0),
        )
        prefixes = adjacency_prefix_intervals(fit.adjacency_relations, template.count)
        intervals = tuple(
            binding.fit_position_interval_px
            if binding is not None
            else template_role_interval(
                role,
                phase=fit.phase_lattice_fit.absolute_phase_interval_px,
                width=fit.pitch_fit.frame_width_px,
                pitch=fit.pitch_fit.pitch_interval_px,
                direction=template.direction,
                prefixes=prefixes,
            )
            for role, binding in zip(template.roles, bindings, strict=True)
        )
        fit = replace(
            fit,
            role_bindings=tuple(bindings),
            model_role_intervals_px=intervals,
            model_full_role_intervals_px=tuple(
                binding.full_position_interval_px if binding is not None else interval
                for binding, interval in zip(bindings, intervals, strict=True)
            ),
        )
        phase = replace(
            fit_template_phase(
                tuple(
                    phase_edge(str(binding.observation_id), binding.canonical_position_px)
                    for binding in bindings if binding is not None
                ),
                template,
            ),
            best=fit,
        )
        authority = replace(
            cls._independent_width_authority(
                fit, tuple(sorted(fit.bound_observation_ids)),
                supporting_frame_ordinals=(2, 3),
            ),
            placement_scope=(
                SourceFrameWidthAuthorityPlacementScope.RETAINED_AMBIGUOUS_PROPOSAL
            ),
            width_px=FiniteInterval(99.0, 101.0),
            canonical_width_px=100.0,
        )
        return phase, authority

    def test_unchanged_canonical_source_width_refreshes_grid_role_intervals(self) -> None:
        phase, authority = self._source_width_grid_fixture()
        fit = phase.best
        assert fit is not None and authority.width_px is not None
        self.assertIsNone(fit.role_bindings[1])
        self.assertEqual(fit.pitch_fit.frame_width_px, PositiveInterval(90.0, 110.0))
        self.assertEqual(phase.status, PhaseFitStatus.AMBIGUOUS)
        self.assertIsNotNone(phase.runner_up)
        relations = realize_adjacency_relations(
            fit.adjacency_relations,
            frame_width_interval_px=authority.width_px,
            pitch_interval_px=fit.pitch_fit.pitch_interval_px,
            frame_width_px=fit.pitch_fit.canonical_frame_width_px,
            pitch_px=fit.pitch_fit.canonical_pitch_px,
        )
        expected = template_role_interval(
            fit.template.roles[1],
            phase=fit.phase_lattice_fit.absolute_phase_interval_px,
            width=authority.width_px,
            pitch=fit.pitch_fit.pitch_interval_px,
            direction=fit.template.direction,
            prefixes=adjacency_prefix_intervals(relations, fit.template.count),
        )
        self.assertEqual(expected, FiniteInterval(199.0, 201.0))
        self.assertLess(expected.width, fit.model_role_intervals_px[1].width)

        selected = apply_placement_source_frame_width(phase, authority)

        assert selected.best is not None
        self.assertEqual(
            selected.best.pitch_fit.frame_width_px,
            PositiveInterval(authority.width_px.minimum, authority.width_px.maximum),
        )
        self.assertEqual(
            selected.best.pitch_fit.canonical_frame_width_px,
            fit.pitch_fit.canonical_frame_width_px,
        )
        self.assertEqual(selected.best.adjacency_relations, relations)
        self.assertEqual(selected.best.model_role_positions_px, fit.model_role_positions_px)
        self.assertEqual(selected.best.phase_lattice_fit, fit.phase_lattice_fit)
        self.assertEqual(selected.best.binding_observation_ids, fit.binding_observation_ids)
        for original, consumed in zip(fit.role_bindings, selected.best.role_bindings, strict=True):
            self.assertIs(consumed, original)
        self.assertEqual(replace(selected, best=fit), phase)
        self.assertIs(selected.runner_up, phase.runner_up)
        self.assertEqual(selected.best.model_role_intervals_px[1], expected)
        self.assertEqual(selected.best.model_full_role_intervals_px[1], expected)

    def test_unchanged_consumed_source_width_preserves_tighter_grid_intervals(self) -> None:
        phase, authority = self._source_width_grid_fixture()
        fit = phase.best
        assert fit is not None and authority.width_px is not None
        intervals = list(fit.model_role_intervals_px)
        full_intervals = list(fit.model_full_role_intervals_px)
        intervals[1] = FiniteInterval(199.8, 200.2)
        full_intervals[1] = FiniteInterval(199.5, 200.5)
        fit = replace(
            fit,
            pitch_fit=replace(
                fit.pitch_fit,
                frame_width_px=authority.width_px,
                gap_interval_px=FiniteInterval(19.0, 21.0),
            ),
            model_role_intervals_px=tuple(intervals),
            model_full_role_intervals_px=tuple(full_intervals),
        )
        phase = replace(phase, best=fit)

        selected = apply_placement_source_frame_width(phase, authority)

        self.assertEqual(selected, phase)
        self.assertEqual(selected.best, fit)

    def test_source_width_consumption_preserves_native_full_interval(self) -> None:
        phase, authority = self._source_width_grid_fixture()
        fit = phase.best
        assert fit is not None and authority.width_px is not None
        native = fit.role_bindings[2]
        assert native is not None

        selected = apply_placement_source_frame_width(phase, authority)

        assert selected.best is not None
        self.assertIs(selected.best.role_bindings[2], native)
        self.assertEqual(
            selected.best.model_role_intervals_px[2], native.fit_position_interval_px,
        )
        self.assertEqual(
            selected.best.model_full_role_intervals_px[2], native.full_position_interval_px,
        )
        self.assertEqual(native.full_position_interval_px, FiniteInterval(215.0, 225.0))
        self.assertNotEqual(
            selected.best.model_full_role_intervals_px[2],
            template_role_interval(
                fit.template.roles[2],
                phase=fit.phase_lattice_fit.absolute_phase_interval_px,
                width=authority.width_px,
                pitch=fit.pitch_fit.pitch_interval_px,
                direction=fit.template.direction,
                prefixes=adjacency_prefix_intervals(
                    selected.best.adjacency_relations, fit.template.count,
                ),
            ),
        )

    def test_contact_adjacent_frames_keep_independently_native_role_widths(
        self,
    ) -> None:
        observations = tuple(
            phase_edge(f"contact-width:{index}", coordinate)
            for index, coordinate in enumerate(
                (40.0, 140.0, 160.0, 260.0, 360.0, 380.0, 480.0)
            )
        )
        bands = (
            phase_separator(
                "contact-width:separator:1",
                observations[1],
                observations[2],
                FiniteInterval(19.8, 20.2),
            ),
            phase_separator(
                "contact-width:separator:3",
                observations[4],
                observations[5],
                FiniteInterval(19.8, 20.2),
            ),
        )
        contacts = observe_contact_edges(
            observations,
            bands,
            (
                phase_sequence_measurement(
                    "contact-width",
                    FiniteInterval(0.0, 500.0),
                ),
            ),
        )
        phase = fit_template_phase(
            observations,
            phase_template(4),
            separator_bands=bands,
            contact_edge_observations=contacts,
            holder_span_px=FiniteInterval(35.0, 485.0),
        )
        self.assertEqual(phase.status, PhaseFitStatus.RESOLVED)
        phase = self._with_selected_width_prerequisites(
            phase,
            observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (1, 2, 3, 4))

        for native_role, supported_frames, borrowed_index in (
            (BoundaryRole.START, (1, 3, 4), 3),
            (BoundaryRole.END, (1, 2, 4), 4),
        ):
            with self.subTest(native_role=native_role):
                native_observations = (*observations[:3],
                    replace(observations[3], qualified_anchor_roles=(native_role,)), *observations[4:])
                direct = assess_direct_role_binding_authority(phase.best, native_observations, bands,
                    (phase_sequence_measurement("contact-width", FiniteInterval(0.0, 500.0)),))
                borrowed = next(fact for fact in direct.facts if fact.role_index == borrowed_index)
                self.assertIn(DirectRoleAuthorityBasis.SHARED_CONTACT_EDGE, borrowed.bases)
                self.assertTrue(borrowed.has_unconditional_coordinate_authority)
                self.assertFalse(borrowed.has_topology_independent_coordinate_authority)
                _, measured = calibrate_source_frame_width(source,
                    replace(phase, direct_role_binding_authority=direct), native_observations)
                self.assertEqual(measured.supporting_frame_ordinals, supported_frames)

    def test_observed_inner_frames_close_source_width_before_outer_refinement(
        self,
    ) -> None:
        observations = tuple(
            phase_edge(f"outer-missing:{index}", coordinate)
            for index, coordinate in enumerate(
                (40.0, 140.0, 160.0, 260.0, 280.0, 380.0)
            )
        )
        phase = fit_template_phase(observations, phase_template(3))
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        bindings[0] = None
        bindings[1] = None
        phase = replace(
            phase,
            best=replace(
                phase.best,
                role_bindings=tuple(bindings),
                phase_support_coverage=3.0,
            ),
        )
        phase = self._with_selected_width_prerequisites(
            phase,
            observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (2, 3))

    def test_selected_width_conflict_is_typed_counterevidence(self) -> None:
        observations = (
            phase_edge("conflicting-frame-1-start", 40.0),
            phase_edge("conflicting-frame-1-end", 139.0),
            phase_edge("conflicting-frame-3-start", 280.0),
            phase_edge("conflicting-frame-3-end", 381.0),
        )
        phase = fit_template_phase(observations, phase_template(3))
        phase = self._with_selected_width_prerequisites(phase, observations)
        assert phase.best is not None
        phase = replace(
            phase,
            best=replace(
                phase.best,
                pitch_fit=replace(
                    phase.best.pitch_fit,
                    frame_width_px=FiniteInterval(80.0, 90.0),
                    canonical_frame_width_px=85.0,
                ),
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        retained, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertNotEqual(retained.width_state, source.width_state)
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertIsNone(authority.failure_kind)
        rejected = apply_placement_source_frame_width(phase, authority)
        self.assertEqual(rejected.best, phase.best)
        self.assertEqual(rejected.status, PhaseFitStatus.UNRESOLVED)
        self.assertEqual(
            rejected.failure_kind,
            PhaseFailureKind.SOURCE_FRAME_WIDTH_CONFLICT,
        )

    def test_source_width_narrows_retained_ambiguous_proposal_without_resolving(
        self,
    ) -> None:
        observations = (
            phase_edge("frame-1-start", 40.0),
            phase_edge("frame-1-end", 139.0),
            phase_edge("frame-2-start", 160.0),
            phase_edge("frame-2-end", 260.0),
            phase_edge("frame-3-start", 280.0),
            phase_edge("frame-3-end", 381.0),
        )
        phase = fit_template_phase(observations, phase_template(3))
        assert phase.best is not None
        bindings = list(phase.best.role_bindings)
        bindings[1] = None
        phase = replace(
            phase,
            best=replace(
                phase.best,
                role_bindings=tuple(bindings),
                phase_support_coverage=3.0,
            ),
        )
        phase = self._with_selected_width_prerequisites(phase, observations)
        assert phase.best is not None
        prior_missing_interval = phase.best.model_full_role_intervals_px[1]
        ambiguous = replace(
            phase,
            status=PhaseFitStatus.AMBIGUOUS,
            ambiguity_reason="test discrete runner remains",
            failure_kind=PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
            winner_basis=None,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        calibrated, authority = calibrate_source_frame_width(
            source,
            ambiguous,
            observations,
        )

        self.assertNotEqual(calibrated.width_state, source.width_state)
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.placement_scope,
            SourceFrameWidthAuthorityPlacementScope
            .RETAINED_AMBIGUOUS_PROPOSAL,
        )
        narrowed = apply_placement_source_frame_width(ambiguous, authority)
        self.assertEqual(narrowed.status, PhaseFitStatus.AMBIGUOUS)
        self.assertEqual(
            narrowed.failure_kind,
            PhaseFailureKind.DISCRETE_PHASE_AMBIGUOUS,
        )
        self.assertEqual(narrowed.runner_up, ambiguous.runner_up)
        assert narrowed.best is not None
        self.assertTrue(authority.matches_placement(narrowed.best))
        inferred = apply_correlated_frame_width_inference(
            narrowed.best,
            source_frame_width_authority=authority,
        )
        assessment = inferred.frame_width_inference
        assert assessment is not None
        self.assertEqual(assessment.state, EvidenceState.SUPPORTED)
        self.assertEqual(assessment.inferred_role_indices, (1,))
        assert assessment.width_px is not None
        opposite = inferred.role_bindings[0]
        assert opposite is not None
        inferred_interval = FiniteInterval(
            opposite.full_position_interval_px.minimum
            + assessment.width_px.minimum,
            opposite.full_position_interval_px.maximum
            + assessment.width_px.maximum,
        )
        self.assertLess(inferred_interval.width, prior_missing_interval.width)

    def test_rank_two_selected_lattice_can_close_source_width(self) -> None:
        observations = (
            phase_edge("rank-two-frame-1-start", 40.0),
            phase_edge("rank-two-frame-1-end", 139.0),
            phase_edge("rank-two-frame-3-start", 280.0),
            phase_edge("rank-two-frame-3-end", 381.0),
        )
        phase = self._with_rank_two_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)),
            observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        calibrated, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (1, 3))
        self.assertEqual(
            calibrated.width_state.observation_ids,
            authority.observation_ids,
        )
        selected = apply_placement_source_frame_width(phase, authority)
        assert selected.best is not None
        closed_input = TemplatePhaseInput(
            observations=observations,
            separator_bands=(),
            template=phase.template,
            calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(phase.template),
            scale_px_per_mm=None,
            holder_span_px=None,
            phase_authority_px=None,
            global_lattice_evidence=GlobalLatticeAuthorityEvidence(
                frame_width_observation_ids=authority.observation_ids,
                pitch_observation_ids=(observations[-1].observation_id,),
            ),
        )
        closed = assess_global_lattice_authority(
            selected.best,
            closed_input,
            direct_role_authority=phase.direct_role_binding_authority,
        )
        self.assertEqual(closed.state, EvidenceState.SUPPORTED)
        self.assertEqual(closed.joint_constraint_rank, 3)

    def test_rank_one_does_not_erase_two_reliable_complete_widths(self) -> None:
        observations = (
            phase_edge("rank-one-frame-1-start", 40.0),
            phase_edge("rank-one-frame-1-end", 139.0),
            phase_edge("rank-one-frame-3-start", 280.0),
            phase_edge("rank-one-frame-3-end", 381.0),
        )
        phase = self._with_rank_two_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)),
            observations,
        )
        assert phase.best is not None
        rank_one_input = TemplatePhaseInput(
            observations=observations,
            separator_bands=(),
            template=phase.template,
            calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(phase.template),
            scale_px_per_mm=None,
            holder_span_px=None,
            phase_authority_px=None,
        )
        phase = replace(
            phase,
            global_lattice_authority=assess_global_lattice_authority(
                phase.best,
                rank_one_input,
                direct_role_authority=phase.direct_role_binding_authority,
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        retained, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertNotEqual(retained.width_state, source.width_state)
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (1, 3))
        self.assertEqual(phase.global_lattice_authority.joint_constraint_rank, 1)

    def test_unresolved_phase_keeps_local_width_without_acquiring_eligibility(self) -> None:
        observations = tuple(
            phase_edge(f"retained-width:{index}", coordinate)
            for index, coordinate in enumerate((40.0, 140.0, 160.0, 260.0))
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(2)), observations,
        )
        phase = replace(
            phase,
            status=PhaseFitStatus.UNRESOLVED,
            failure_kind=PhaseFailureKind.ADJACENCY_OBSERVATION_COVERAGE_INCOMPLETE,
            ambiguity_reason="remote registered corridor is incomplete",
            winner_basis=None,
            global_lattice_authority=None,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _, authority = calibrate_source_frame_width(source, phase, observations)
        applied = apply_placement_source_frame_width(phase, authority)

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            authority.placement_scope,
            SourceFrameWidthAuthorityPlacementScope.RETAINED_UNRESOLVED_PROPOSAL,
        )
        self.assertEqual(applied.status, phase.status)
        self.assertEqual(applied.failure_kind, phase.failure_kind)
        self.assertEqual(applied.runner_up, phase.runner_up)
        self.assertEqual(applied.best.role_bindings, phase.best.role_bindings)

    def test_remote_role_conflict_does_not_erase_other_complete_frame_widths(self) -> None:
        observations = tuple(
            phase_edge(f"local-width:{index}", coordinate)
            for index, coordinate in enumerate(
                (40.0, 140.0, 160.0, 260.0, 280.0, 380.0)
            )
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)), observations,
        )
        direct = phase.direct_role_binding_authority
        assert direct is not None
        conflict = replace(
            direct.facts[0], bases=(),
            blocking_material_conflict_ids=(ObservationId("remote-material-conflict"),),
            state=EvidenceState.CONTRADICTED,
        )
        phase = replace(
            phase,
            direct_role_binding_authority=DirectRoleBindingAuthority(
                state=EvidenceState.CONTRADICTED,
                facts=(conflict, *direct.facts[1:]),
                unsupported_role_indices=(0,),
                reason="first role is contradicted",
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _, authority = calibrate_source_frame_width(source, phase, observations)

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (2, 3))
        self.assertNotIn(observations[0].observation_id, authority.observation_ids)
        self.assertEqual(phase.direct_role_binding_authority.facts[0], conflict)

    def test_incomplete_visible_span_does_not_measure_or_erase_complete_widths(self) -> None:
        observations = tuple(
            phase_edge(f"partial-width:{index}", coordinate)
            for index, coordinate in enumerate(
                (40.0, 140.0, 160.0, 260.0, 280.0, 380.0)
            )
        )
        phase = fit_template_phase(observations, phase_template(3))
        assert phase.best is not None
        short_end = phase_edge("partial-width:1", 80.0)
        observations = (observations[0], short_end, *observations[2:])
        bindings = list(phase.best.role_bindings)
        bindings[1] = replace(
            bindings[1], canonical_position_px=80.0,
            fit_position_interval_px=short_end.fit_position_interval_px,
            full_position_interval_px=short_end.full_position_interval_px,
        )
        phase = self._with_selected_width_prerequisites(
            replace(phase, best=replace(phase.best, role_bindings=tuple(bindings))),
            observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _, authority = calibrate_source_frame_width(source, phase, observations)

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (2, 3))
        self.assertEqual(authority.basis, SourceFrameWidthAuthorityBasis.INDEPENDENT_COMPLETE_FRAMES)
        self.assertNotIn(short_end.observation_id, authority.observation_ids)
        self.assertEqual(phase.best.role_bindings[1].canonical_position_px, 80.0)

    def test_non_width_outer_material_group_does_not_enter_pair_validation(self) -> None:
        observations = tuple(
            phase_edge(f"outer-width:{index}", coordinate)
            for index, coordinate in enumerate(
                (40.0, 140.0, 160.0, 260.0, 280.0, 380.0)
            )
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)), observations,
        )
        direct = phase.direct_role_binding_authority
        assert direct is not None
        outer = replace(
            direct.facts[0], bases=(DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY,),
            evidence_group_id=ObservationId("outer-material-independent-group"),
            supporting_outer_material_observation_ids=(ObservationId("outer-material"),),
        )
        phase = replace(phase, direct_role_binding_authority=replace(
            direct, facts=(outer, *direct.facts[1:]),
        ))
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        _, authority = calibrate_source_frame_width(source, phase, observations)

        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (2, 3))

    def test_width_measurement_rejects_stale_facts_and_duplicate_ledger_ids(self) -> None:
        observations = tuple(
            phase_edge(f"width-identity:{index}", coordinate)
            for index, coordinate in enumerate((40.0, 140.0, 160.0, 260.0))
        )
        phase = self._with_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(2)), observations,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )
        with self.assertRaisesRegex(ValueError, "unique observation ledger"):
            calibrate_source_frame_width(source, phase, (*observations, observations[0]))
        direct = phase.direct_role_binding_authority
        assert direct is not None
        stale = replace(direct.facts[0], observation_id=ObservationId("stale-edge"))
        with self.assertRaisesRegex(ValueError, "direct fact disagrees"):
            calibrate_source_frame_width(
                source,
                replace(phase, direct_role_binding_authority=replace(
                    direct, facts=(stale, *direct.facts[1:]),
                )),
                observations,
            )

    def test_incomplete_remote_adjacency_preserves_local_source_width(self) -> None:
        observations = (
            phase_edge("coverage-frame-1-start", 40.0),
            phase_edge("coverage-frame-1-end", 139.0),
            phase_edge("coverage-frame-3-start", 280.0),
            phase_edge("coverage-frame-3-end", 381.0),
        )
        phase = self._with_rank_two_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)),
            observations,
        )
        incomplete_trace = AdjacencyTraceCoverage(
            trace_position_px=10,
            covering_query_ids=(),
            covered_intervals_px=(),
            required_coordinate_count=21,
            covered_coordinate_count=0,
            complete=False,
        )
        complete_trace = AdjacencyTraceCoverage(
            trace_position_px=10,
            covering_query_ids=("complete-query",),
            covered_intervals_px=(FiniteInterval(260.0, 280.0),),
            required_coordinate_count=21,
            covered_coordinate_count=21,
            complete=True,
        )
        coverage = (
            AdjacencyObservationCoverage(
                relation_ordinal=1,
                required_interval_px=FiniteInterval(140.0, 160.0),
                covering_query_ids=(),
                trace_coverage=(incomplete_trace,),
                required_trace_count=1,
                covered_trace_count=0,
                required_coordinate_count=21,
                covered_coordinate_count=0,
                normal_inference_required=True,
                state=AdjacencyCoverageState.INCOMPLETE,
            ),
            AdjacencyObservationCoverage(
                relation_ordinal=2,
                required_interval_px=FiniteInterval(260.0, 280.0),
                covering_query_ids=("complete-query",),
                trace_coverage=(complete_trace,),
                required_trace_count=1,
                covered_trace_count=1,
                required_coordinate_count=21,
                covered_coordinate_count=21,
                normal_inference_required=False,
                state=AdjacencyCoverageState.COMPLETE,
            ),
        )
        assert phase.best is not None
        phase = replace(
            phase,
            adjacency_observation_coverage=coverage,
            adjacency_continuity_observations=observe_adjacency_continuity(
                phase.best,
                observations,
                (),
                coverage,
            ),
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        retained, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertNotEqual(retained.width_state, source.width_state)
        self.assertEqual(authority.state, EvidenceState.SUPPORTED)
        self.assertEqual(authority.supporting_frame_ordinals, (1, 3))
        applied = apply_placement_source_frame_width(phase, authority)
        self.assertEqual(applied.adjacency_observation_coverage, coverage)
        self.assertEqual(applied.global_lattice_authority, phase.global_lattice_authority)

    def test_contradicted_pair_cannot_supply_complete_width(self) -> None:
        observations = (
            phase_edge("conflict-frame-1-start", 40.0),
            phase_edge("conflict-frame-1-end", 139.0),
            phase_edge("conflict-frame-3-start", 280.0),
            phase_edge("conflict-frame-3-end", 381.0),
        )
        phase = self._with_rank_two_selected_width_prerequisites(
            fit_template_phase(observations, phase_template(3)),
            observations,
        )
        direct = phase.direct_role_binding_authority
        assert direct is not None
        conflict = replace(
            direct.facts[0],
            bases=(),
            blocking_material_conflict_ids=(ObservationId("material-conflict"),),
            state=EvidenceState.CONTRADICTED,
        )
        contradicted = DirectRoleBindingAuthority(
            state=EvidenceState.CONTRADICTED,
            facts=(conflict, *direct.facts[1:]),
            unsupported_role_indices=(conflict.role_index,),
            reason="direct role has material conflict",
        )
        phase = replace(
            phase,
            direct_role_binding_authority=contradicted,
        )
        source = shared_source_geometry(
            FramePhysicalSpec(10.0, 24.0, None),
            width_scale_px_per_mm=PositiveInterval.exact(10.0),
            height_scale_px_per_mm=PositiveInterval.exact(10.0),
        )

        retained, authority = calibrate_source_frame_width(
            source,
            phase,
            observations,
        )

        self.assertEqual(retained, source)
        self.assertEqual(authority.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(
            authority.failure_kind,
            SourceFrameWidthAuthorityFailureKind.SOURCE_WIDTH_CLOSURE_UNAVAILABLE,
        )

    def test_one_source_width_authority_infers_multiple_opposite_roles(self) -> None:
        template = placement_template(4)
        fit = placement_sequence(template, missing=(5, 7))
        authority_ids = tuple(
            ObservationId(f"sequence:{index}") for index in range(4)
        )

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=(
                self._independent_width_authority(fit, authority_ids)
            ),
        )

        inference = assessed.frame_width_inference
        self.assertIsNotNone(inference)
        assert inference is not None
        self.assertEqual(inference.state, EvidenceState.SUPPORTED)
        self.assertEqual(inference.inferred_role_indices, (5, 7))
        self.assertEqual(inference.supporting_frame_ordinals, (1, 2))
        self.assertEqual(inference.observation_ids, authority_ids)
        self.assertFalse(inference.validation_only_role_indices)
        self.assertFalse(inference.validation_observation_ids)
        self.assertEqual(
            inference.width_px,
            fit.pitch_fit.frame_width_px,
        )
        self.assertEqual(assessed.pitch_fit, fit.pitch_fit)

    def test_local_weak_coordinate_yields_to_correlated_width(self) -> None:
        fit, observations, authority = self._local_role_fixture()
        width_ids = tuple(
            ObservationId(f"sequence:{index}") for index in range(4)
        )

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=(
                self._independent_width_authority(fit, width_ids)
            ),
            direct_role_authority=authority,
            sequence_edges=observations,
        )

        self.assertIsNone(assessed.role_bindings[4])
        inference = assessed.frame_width_inference
        assert inference is not None
        self.assertEqual(inference.state, EvidenceState.SUPPORTED)
        self.assertEqual(inference.inferred_role_indices, (4,))
        self.assertEqual(inference.supporting_frame_ordinals, (1, 2))
        self.assertEqual(inference.validation_only_role_indices, (4,))
        self.assertEqual(
            inference.validation_observation_ids,
            (ObservationId("sequence:4"),),
        )
        self.assertEqual(inference.observation_ids, width_ids)

    def test_released_weak_role_cannot_narrow_remote_grid_frame(self) -> None:
        from types import SimpleNamespace

        from scipy.optimize import linprog

        from x5crop.detection.photo_geometry.template_feasible_geometry import (
            _sequence_system,
        )

        fit, observations, direct = self._local_role_fixture()
        bindings = list(fit.role_bindings)
        for index, binding in enumerate(bindings):
            assert binding is not None
            if index != 4:
                interval = FiniteInterval(
                    binding.canonical_position_px - 3.0,
                    binding.canonical_position_px + 3.0,
                )
                bindings[index] = replace(
                    binding,
                    fit_position_interval_px=interval,
                    full_position_interval_px=interval,
                )
        bindings[6] = bindings[7] = None
        intervals = tuple(
            FiniteInterval.exact(position)
            if index == 4
            else FiniteInterval(position - 10.0, position + 10.0)
            for index, position in enumerate(fit.model_role_positions_px)
        )
        fit = replace(
            fit,
            role_bindings=tuple(bindings),
            pitch_fit=replace(
                fit.pitch_fit,
                pitch_interval_px=FiniteInterval(119.0, 121.0),
                gap_interval_px=FiniteInterval(19.0, 21.0),
            ),
            model_role_intervals_px=intervals,
            model_full_role_intervals_px=intervals,
            phase_support_coverage=1.0,
        )
        direct = replace(direct, facts=direct.facts[:6])
        width = self._independent_width_authority(
            fit, tuple(ObservationId(f"sequence:{index}") for index in range(4))
        )
        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=width,
            direct_role_authority=direct,
            sequence_edges=observations,
        )
        assert assessed.frame_width_inference is not None
        self.assertEqual(
            assessed.frame_width_inference.validation_only_role_indices, (4,)
        )
        self.assertIsNone(assessed.role_bindings[4])
        self.assertEqual(
            assessed.model_role_intervals_px[4], FiniteInterval(338.0, 342.0)
        )
        self.assertEqual(
            assessed.model_full_role_intervals_px[4], FiniteInterval(338.0, 342.0)
        )
        for index in (0, 1, 2, 3, 5, 6, 7):
            self.assertEqual(assessed.role_bindings[index], fit.role_bindings[index])
            self.assertEqual(assessed.model_role_intervals_px[index], intervals[index])
            self.assertEqual(
                assessed.model_full_role_intervals_px[index], intervals[index]
            )
        self.assertEqual(assessed.pitch_fit, fit.pitch_fit)
        self.assertEqual(assessed.phase_lattice_fit, fit.phase_lattice_fit)
        self.assertEqual(
            assessed.calibrated_nominal_grid_fit_state,
            fit.calibrated_nominal_grid_fit_state,
        )
        system, roles = _sequence_system(
            SimpleNamespace(sequence_fit=assessed, global_lattice_authority=None)
        )
        endpoints = []
        for sign in (1, -1):
            result = linprog(
                sign * roles[6].coefficients,
                A_ub=system.inequalities[0],
                b_ub=system.inequalities[1],
                bounds=system.bounds,
                method="highs",
            )
            self.assertTrue(result.success, result.message)
            endpoints.append(roles[6].value(result.x))
        self.assertEqual(endpoints, [457.0, 463.0])

    def test_phase_anchor_never_yields_to_source_width(self) -> None:
        fit, observations, authority = self._local_role_fixture(local=False)

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=self._independent_width_authority(
                fit,
                tuple(
                    ObservationId(f"sequence:{index}")
                    for index in range(4)
                ),
            ),
            direct_role_authority=authority,
            sequence_edges=observations,
        )

        self.assertIsNotNone(assessed.role_bindings[4])
        self.assertIsNone(assessed.frame_width_inference)

    def test_grid_only_frame_does_not_block_other_weak_role_width_inference(self) -> None:
        fit, observations, direct = self._local_role_fixture()
        fit = replace(
            fit, role_bindings=(*fit.role_bindings[:6], None, None),
            phase_support_coverage=1.0,
        )
        direct = replace(direct, facts=direct.facts[:6])

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=self._independent_width_authority(
                fit, tuple(ObservationId(f"sequence:{index}") for index in range(4)),
            ),
            direct_role_authority=direct, sequence_edges=observations,
        )

        self.assertIsNone(assessed.role_bindings[4])
        self.assertEqual(assessed.completely_unobserved_frame_ordinals, (4,))
        inference = assessed.frame_width_inference
        assert inference is not None
        self.assertEqual(inference.state, EvidenceState.SUPPORTED)
        self.assertEqual(inference.inferred_role_indices, (4,))

    def test_measured_adjacency_keeps_its_native_role_despite_weak_role_fact(self) -> None:
        fit, observations, direct = self._local_role_fixture()
        end = fit.role_bindings[3]
        start = fit.role_bindings[4]
        assert end is not None and start is not None
        gap = fit.template.direction * (
            start.canonical_position_px - end.canonical_position_px
        )
        delta = (
            fit.pitch_fit.canonical_frame_width_px
            - fit.pitch_fit.canonical_pitch_px + gap
        )
        relation = SeparatorRelation(
            relation_ordinal=2, kind=measured_separator_relation_kind(delta),
            delta_interval_px=FiniteInterval.exact(delta), canonical_delta_px=delta,
            separator_band_observation_id=ObservationId("measured-band"),
            end_edge_observation_id=end.observation_id,
            next_start_edge_observation_id=start.observation_id,
            signed_gap_interval_px=FiniteInterval.exact(gap),
            canonical_signed_gap_px=gap,
        )
        nominal = SeparatorRelation(
            relation_ordinal=1, kind=SeparatorRelationKind.NOMINAL,
            delta_interval_px=FiniteInterval.exact(0.0), canonical_delta_px=0.0,
        )
        fit = replace(fit, adjacency_relations=(nominal, relation))

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=self._independent_width_authority(
                fit, tuple(ObservationId(f"sequence:{index}") for index in range(4)),
            ),
            direct_role_authority=direct, sequence_edges=observations,
        )

        self.assertEqual(assessed.role_bindings[4], start)
        self.assertEqual(assessed.adjacency_relations, (nominal, relation))
        self.assertIsNone(assessed.frame_width_inference)

    def test_width_evidence_that_uses_the_weak_line_cannot_demote_it(
        self,
    ) -> None:
        fit, observations, authority = self._local_role_fixture()

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=self._independent_width_authority(
                fit,
                (
                    ObservationId("sequence:0"),
                    ObservationId("sequence:1"),
                    ObservationId("sequence:2"),
                    ObservationId("sequence:4"),
                ),
            ),
            direct_role_authority=authority,
            sequence_edges=observations,
        )

        self.assertIsNotNone(assessed.role_bindings[4])
        self.assertIsNone(assessed.frame_width_inference)

    def test_multiple_compatible_local_lines_remain_unresolved(self) -> None:
        fit, observations, authority = self._local_role_fixture()
        alternate = replace(
            observations[4],
            observation_id=ObservationId("alternate:start:3"),
        )

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=self._independent_width_authority(
                fit,
                tuple(
                    ObservationId(f"sequence:{index}")
                    for index in range(4)
                ),
            ),
            direct_role_authority=authority,
            sequence_edges=(*observations, alternate),
        )

        self.assertIsNotNone(assessed.role_bindings[4])
        self.assertIsNone(assessed.frame_width_inference)

    def test_unobserved_frame_remains_grid_owned_not_opposite_inferred(self) -> None:
        template = placement_template(3)
        fit = placement_sequence(template, missing=(4, 5))

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=self._independent_width_authority(
                fit,
                tuple(
                    ObservationId(f"sequence:{index}")
                    for index in range(4)
                ),
            ),
        )

        self.assertIsNone(assessed.frame_width_inference)
        self.assertEqual(assessed.model_role_positions_px, fit.model_role_positions_px)
        self.assertEqual(assessed.completely_unobserved_frame_ordinals, (3,))

    def test_grid_only_frame_does_not_block_other_opposite_inference(self) -> None:
        template = placement_template(4)
        fit = placement_sequence(template, missing=(4, 5, 7))
        authority = self._independent_width_authority(
            fit, tuple(ObservationId(f"sequence:{index}") for index in range(4)),
        )

        assessed = apply_correlated_frame_width_inference(
            fit, source_frame_width_authority=authority,
        )

        inference = assessed.frame_width_inference
        assert inference is not None
        self.assertEqual(inference.state, EvidenceState.SUPPORTED)
        self.assertEqual(inference.inferred_role_indices, (7,))
        self.assertEqual(assessed.completely_unobserved_frame_ordinals, (3,))
        self.assertEqual(assessed.bound_observation_ids, fit.bound_observation_ids)

    def test_one_complete_frame_cannot_claim_source_common_width(self) -> None:
        template = placement_template(2)
        fit = placement_sequence(template, missing=(3,))

        assessed = apply_correlated_frame_width_inference(
            fit,
            source_frame_width_authority=None,
        )

        inference = assessed.frame_width_inference
        self.assertIsNotNone(inference)
        assert inference is not None
        self.assertEqual(inference.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(
            inference.failure_kind,
            FrameWidthInferenceFailureKind.COMMON_WIDTH_AUTHORITY_UNAVAILABLE,
        )


if __name__ == "__main__":
    unittest.main()
