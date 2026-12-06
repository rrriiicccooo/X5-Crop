"""Independent output geometry qualification must not borrow evidence."""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests import test_common_source_size_contract as size_fixture
from tools.tests.output_fixture_support import _lane
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.tests.test_native_grid_association_contract import (
    _base_phase,
    _phase,
)
from tools.tests.template_test_support import (
    phase_edge,
    phase_sequence_measurement,
    placement_compose,
    placement_cross,
    unavailable_nominal_grid_prior,
)
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry import template_native_grid_association as native_grid_owner
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_adjacency_topology import (
    assess_phase_candidate_adjacency,
)
from x5crop.detection.photo_geometry.template_aspect_ratio_model import (
    unavailable_aperture_aspect_ratio_authority,
)
from x5crop.detection.photo_geometry.template_cross import (
    calibrate_source_frame_height,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFitStatus,
    CrossSearchReceipt,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import (
    DirectRoleAuthorityBasis,
)
from x5crop.detection.photo_geometry.template_family_membership import (
    MembershipState,
)
from x5crop.detection.photo_geometry.template_feasible_geometry import (
    project_format_placement,
)
from x5crop.detection.photo_geometry.template_lattice_authority import (
    assess_global_lattice_authority,
)
from x5crop.detection.photo_geometry.template_outer_frame_authority import (
    assess_outer_frame_observation_authority,
)
from x5crop.detection.photo_geometry.template_output import (
    output_footprint_from_template_placement,
    template_direct_use_budget_assessment,
)
from x5crop.detection.photo_geometry.template_output_qualification import (
    PhaseMemberCrossCompetition,
    PhaseMemberCrossContext,
    PhaseMemberCrossInput,
    assert_independent_output_geometry,
    output_qualification_bytes_bound,
    output_qualification_work_bound,
)
from x5crop.detection.photo_geometry.template_phase_admission import (
    admission_proof_work_bound,
    assess_phase_member_admission,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFitStatus,
    PhaseWinnerBasis,
    TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_phase_output import (
    PhaseMemberOutputProof,
    PhaseMemberOutputWork,
    PhaseMemberOutputGap,
    _member_work_units,
    _reserve_member_qualification_replay,
)
from x5crop.detection.photo_geometry.template_placement import (
    resolved_cross_support_domains_px,
)


@dataclass(frozen=True)
class _CompleteOutputFixture:
    """One complete, typed member assembled by production evidence owners."""

    phase: object
    width: object
    adjacency: object
    cross_context: PhaseMemberCrossContext
    admission: object
    native_grid: object
    placement: object
    outputs: tuple
    budgets: tuple
    proof: PhaseMemberOutputProof


def _all_native_fixture(ordinal: int = 0) -> _CompleteOutputFixture:
    """Build one real complete all-native member from existing typed fixtures."""

    (
        initial,
        _member_keys,
        _placement_ids,
        _phases,
        _contexts,
        observations,
        placements,
    ) = size_fixture.CommonSourceSizeContractTest()._problem()
    placement = placements[ordinal]
    fit = placement.sequence_fit
    measurement = phase_sequence_measurement(
        f"output-qualification-native:{ordinal}",
        FiniteInterval(0.0, 600.0),
    )
    adjacency = assess_phase_candidate_adjacency(
        fit,
        observations,
        (),
        (measurement,),
    )
    phase = replace(
        _phase(fit),
        direct_role_binding_authority=adjacency.direct_role_authority,
        adjacency_observation_coverage=adjacency.coverage,
        adjacency_continuity_observations=adjacency.continuity,
    )
    phase_input = TemplatePhaseInput(
        observations=observations,
        separator_bands=(),
        template=fit.template,
        calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(fit.template),
        sequence_measurement_sets=(measurement,),
        scale_px_per_mm=None,
        holder_span_px=FiniteInterval(0.0, 500.0),
        phase_authority_px=None,
    )
    phase = replace(
        phase,
        global_lattice_authority=assess_global_lattice_authority(
            fit,
            phase_input,
            direct_role_authority=adjacency.direct_role_authority,
        ),
        outer_frame_observation_authority=assess_outer_frame_observation_authority(fit),
    )

    # The source W state is retained exactly as produced by the existing
    # common-size owner.  The parent implementation intentionally keeps W
    # optional in this proof; no synthetic SourceFrameWidthAuthority is made.
    own_initial = SourceScanGeometry.from_axis_states(
        initial.frame_spec,
        placement.source_scan_geometry.width_state,
        initial.height_state,
        scale_authority=initial.scale_authority,
    )
    cross = placement.cross_fit
    cross_context = PhaseMemberCrossContext(
        placement.source_scan_geometry,
        own_initial,
        PhaseMemberCrossInput(
            fit.template,
            own_initial.height_state.extent_projection_px(),
            own_initial.height_state.extent_projection_px().center,
            (resolved_cross_support_domains_px(fit),),
        ),
        PhaseMemberCrossCompetition(
            CrossFitStatus.RESOLVED,
            cross,
            None,
            CrossSearchReceipt(1, 1, 2, 1, 0, 1, 512, 512, 4096, 4096),
            None,
            unavailable_aperture_aspect_ratio_authority(),
        ),
        MembershipState.COMPLETE,
        (MembershipState.COMPLETE,),
        True,
        True,
        (cross.direct_bindings[0].observation_id,),
        (cross.direct_bindings[1].observation_id,),
        cross.bound_observation_ids,
    )
    projection = project_format_placement(placement)
    outputs = tuple(
        output_footprint_from_template_placement(
            placement,
            projection,
            lane=_lane(),
            lane_ordinal=slot,
            layout="horizontal",
        )
        for slot in range(1, fit.template.count + 1)
    )
    budgets = tuple(
        template_direct_use_budget_assessment(placement, output)
        for output in outputs
    )
    admission = assess_phase_member_admission(
        fit,
        fit,
        holder_span_px=FiniteInterval(0.0, 500.0),
        source_domain=None,
    )
    work = PhaseMemberOutputWork(
        cross_context_count=1,
        cross_evaluated_fit_count=1,
        composition_count=1,
        projection_count=1,
        projection_extreme_count=projection.extreme_evaluation_count,
        output_evaluation_count=len(outputs),
        budget_evaluation_count=len(budgets),
        physical_refutation_check_count=1,
        qualification_check_work_bound=output_qualification_work_bound(
            len(fit.role_bindings)
        ),
        admission_check_bound=admission_proof_work_bound(
            len(fit.role_bindings)
        ),
        peak_temporary_bytes=output_qualification_bytes_bound(len(fit.role_bindings)),
    )
    proof = PhaseMemberOutputProof(
        "output-qualification-native-scope",
        ordinal,
        None,
        None,
        phase,
        None,
        adjacency,
        cross_context,
        placement,
        outputs,
        budgets,
        (),
        None,
        work,
        admission=admission,
    )
    return _CompleteOutputFixture(
        phase,
        None,
        adjacency,
        cross_context,
        admission,
        None,
        placement,
        outputs,
        budgets,
        proof,
    )


def _mixed_native_grid_fixture() -> _CompleteOutputFixture:
    """Build a complete mixed native/Grid member with the real LP owner."""

    phase = _base_phase()
    fit = phase.best
    assert fit is not None
    cross = replace(
        placement_cross(fit.template),
        height_compatibility_px=FiniteInterval.exact(240.0),
    )
    first = placement_compose(fit.template, fit, cross)
    initial = shared_source_geometry(
        first.frame_spec,
        width_scale_px_per_mm=first.source_scan_geometry.width_state.scale_authority,
        height_scale_px_per_mm=first.source_scan_geometry.height_state.scale_authority,
    )
    measured = calibrate_source_frame_height(
        initial,
        SimpleNamespace(status=CrossFitStatus.RESOLVED, best=cross),
    )
    placement = replace(
        first,
        source_scan_geometry=SourceScanGeometry.from_axis_states(
            initial.frame_spec,
            initial.width_state,
            measured.height_state,
            scale_authority=initial.scale_authority,
        ),
    )

    native_observations = tuple(
        phase_edge(str(binding.observation_id), binding.canonical_position_px)
        for binding in fit.role_bindings
        if binding is not None
    )
    measurement = phase_sequence_measurement(
        "output-qualification-mixed",
        FiniteInterval(0.0, 500.0),
    )
    adjacency = assess_phase_candidate_adjacency(
        fit,
        native_observations,
        (),
        (measurement,),
    )
    admission = assess_phase_member_admission(
        fit,
        fit,
        holder_span_px=FiniteInterval(0.0, 500.0),
        source_domain=None,
    )
    native_grid = native_grid_owner.assess_native_grid_association(phase)
    assert native_grid is not None

    cross_context = PhaseMemberCrossContext(
        placement.source_scan_geometry,
        SourceScanGeometry.from_axis_states(
            initial.frame_spec,
            placement.source_scan_geometry.width_state,
            initial.height_state,
            scale_authority=initial.scale_authority,
        ),
        PhaseMemberCrossInput(
            fit.template,
            initial.height_state.extent_projection_px(),
            initial.height_state.extent_projection_px().center,
            (resolved_cross_support_domains_px(fit),),
        ),
        PhaseMemberCrossCompetition(
            CrossFitStatus.RESOLVED,
            cross,
            None,
            CrossSearchReceipt(1, 1, 2, 1, 0, 1, 512, 512, 4096, 4096),
            None,
            unavailable_aperture_aspect_ratio_authority(),
        ),
        MembershipState.COMPLETE,
        (MembershipState.COMPLETE,),
        True,
        True,
        (cross.direct_bindings[0].observation_id,),
        (cross.direct_bindings[1].observation_id,),
        cross.bound_observation_ids,
    )
    projection = project_format_placement(placement)
    outputs = tuple(
        output_footprint_from_template_placement(
            placement,
            projection,
            lane=_lane(),
            lane_ordinal=slot,
            layout="horizontal",
        )
        for slot in range(1, fit.template.count + 1)
    )
    budgets = tuple(
        template_direct_use_budget_assessment(placement, output)
        for output in outputs
    )
    work = PhaseMemberOutputWork(
        cross_context_count=1,
        cross_evaluated_fit_count=1,
        composition_count=1,
        projection_count=1,
        projection_extreme_count=projection.extreme_evaluation_count,
        output_evaluation_count=len(outputs),
        budget_evaluation_count=len(budgets),
        physical_refutation_check_count=1 + len(native_grid.facts),
        qualification_check_work_bound=output_qualification_work_bound(
            len(fit.role_bindings)
        ),
        admission_check_bound=admission_proof_work_bound(
            len(fit.role_bindings)
        ),
        native_grid_relation_check_count=len(native_grid.facts),
        native_grid_projection_work_bound=native_grid_owner.native_grid_work_bound(
            len(fit.role_bindings)
        ),
        native_grid_lp_solve_count=native_grid.lp_solve_count,
        peak_temporary_bytes=max(
            output_qualification_bytes_bound(len(fit.role_bindings)),
            native_grid_owner.native_grid_bytes_bound(len(fit.role_bindings)),
        ),
    )
    proof = PhaseMemberOutputProof(
        "output-qualification-mixed-scope",
        0,
        None,
        None,
        phase,
        None,
        adjacency,
        cross_context,
        placement,
        outputs,
        budgets,
        (),
        None,
        work,
        native_grid_association=native_grid,
        admission=admission,
    )
    return _CompleteOutputFixture(
        phase,
        None,
        adjacency,
        cross_context,
        admission,
        native_grid,
        placement,
        outputs,
        budgets,
        proof,
    )


class OutputQualificationContractTest(unittest.TestCase):
    @staticmethod
    def _partial_phase(fixture, traces=(40, 80)):
        direct = fixture.phase.direct_role_binding_authority
        partial = replace(direct.facts[0], independent_support_region_count=2,
            bases=(DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR,),
            trace_coordinates_px=traces)
        return replace(fixture.phase, direct_role_binding_authority=replace(
            direct, facts=(partial, *direct.facts[1:])))

    @staticmethod
    def _check(fixture, **changes):
        inputs = dict(
            phase=fixture.phase, width=fixture.width, adjacency=fixture.adjacency,
            cross_context=fixture.cross_context, admission=fixture.admission,
            native_grid=fixture.native_grid, placement=fixture.placement,
            outputs=fixture.outputs, budgets=fixture.budgets, gaps=(),
        )
        inputs.update(changes)
        return assert_independent_output_geometry(**inputs)

    def test_complete_all_native_geometry_and_member_wrapper_pass(self):
        fixture = _all_native_fixture()

        self.assertEqual(
            assert_independent_output_geometry(
                phase=fixture.phase,
                width=fixture.width,
                adjacency=fixture.adjacency,
                cross_context=fixture.cross_context,
                admission=fixture.admission,
                native_grid=fixture.native_grid,
                placement=fixture.placement,
                outputs=fixture.outputs,
                budgets=fixture.budgets,
                gaps=(),
            ),
            0,
        )
        self.assertEqual(fixture.proof.state.value, "supported")
        self.assertEqual(fixture.proof.disposition.value, "qualified_output")

    def test_empty_gaps_do_not_support_a_member_without_independent_admission(self):
        fixture = _all_native_fixture()
        with self.assertRaisesRegex(ValueError, "admission proof"):
            replace(
                fixture.proof,
                admission=None,
                work=replace(fixture.proof.work, admission_check_bound=0),
            )

    def test_complete_mixed_native_grid_geometry_passes_and_missing_grid_proof_fails(self):
        fixture = _mixed_native_grid_fixture()

        self.assertEqual(
            assert_independent_output_geometry(
                phase=fixture.phase,
                width=fixture.width,
                adjacency=fixture.adjacency,
                cross_context=fixture.cross_context,
                admission=fixture.admission,
                native_grid=fixture.native_grid,
                placement=fixture.placement,
                outputs=fixture.outputs,
                budgets=fixture.budgets,
                gaps=(),
            ),
            len(fixture.native_grid.facts),
        )
        self.assertEqual(fixture.proof.state.value, "supported")

        with self.assertRaisesRegex(ValueError, "native/Grid"):
            assert_independent_output_geometry(
                phase=fixture.phase,
                width=fixture.width,
                adjacency=fixture.adjacency,
                cross_context=fixture.cross_context,
                admission=fixture.admission,
                native_grid=None,
                placement=fixture.placement,
                outputs=fixture.outputs,
                budgets=fixture.budgets,
                gaps=(),
            )

    def test_reordered_or_borrowed_budgets_cannot_qualify_outputs(self):
        fixture = _all_native_fixture()
        common = dict(
            phase=fixture.phase,
            width=fixture.width,
            adjacency=fixture.adjacency,
            cross_context=fixture.cross_context,
            admission=fixture.admission,
            native_grid=fixture.native_grid,
            placement=fixture.placement,
            outputs=fixture.outputs,
            gaps=(),
        )

        with self.assertRaisesRegex(ValueError, "budget"):
            assert_independent_output_geometry(
                **common,
                budgets=tuple(reversed(fixture.budgets)),
            )

        foreign_placement = replace(
            fixture.placement,
            placement_id="foreign-output-qualification-placement",
        )
        foreign_projection = project_format_placement(foreign_placement)
        foreign_outputs = tuple(
            output_footprint_from_template_placement(
                foreign_placement,
                foreign_projection,
                lane=_lane(),
                lane_ordinal=slot,
                layout="horizontal",
            )
            for slot in range(1, fixture.placement.output_slot_count + 1)
        )
        foreign_budgets = tuple(
            template_direct_use_budget_assessment(foreign_placement, output)
            for output in foreign_outputs
        )
        self.assertEqual(len(foreign_budgets), len(fixture.budgets))
        self.assertNotEqual(
            tuple(item.geometry_id for item in foreign_budgets),
            tuple(item.geometry_id for item in fixture.budgets),
        )
        with self.assertRaisesRegex(ValueError, "budget"):
            assert_independent_output_geometry(
                **common,
                budgets=foreign_budgets,
            )

    def test_swapping_two_own_cross_contexts_cannot_qualify_the_other_placement(self):
        first = _all_native_fixture(0)
        second = _all_native_fixture(1)
        self.assertNotEqual(
            first.placement.source_scan_geometry,
            second.placement.source_scan_geometry,
        )
        self.assertNotEqual(
            first.placement.source_scan_geometry.width_state.extent_projection_px(),
            second.placement.source_scan_geometry.width_state.extent_projection_px(),
        )

        with self.assertRaisesRegex(ValueError, "Cross|context|W"):
            assert_independent_output_geometry(
                phase=first.phase,
                width=first.width,
                adjacency=first.adjacency,
                cross_context=second.cross_context,
                admission=first.admission,
                native_grid=first.native_grid,
                placement=first.placement,
                outputs=first.outputs,
                budgets=first.budgets,
                gaps=(),
            )

    def test_empty_gaps_cannot_hide_missing_direct_role_authority(self):
        fixture = _all_native_fixture()
        with self.assertRaisesRegex(ValueError, "direct-role authority"):
            self._check(fixture, phase=replace(
                fixture.phase, direct_role_binding_authority=None,
            ))

    def test_partial_role_must_remain_inside_its_own_full_aperture_domain(self):
        fixture = _all_native_fixture()
        phase = self._partial_phase(fixture)
        self.assertEqual(self._check(fixture, phase=phase), 0)
        with self.assertRaisesRegex(ValueError, "aperture-domain authority"):
            self._check(fixture, phase=self._partial_phase(fixture, (0, 50)))

    def test_positive_partial_role_prepays_its_replay_and_cannot_erase_the_fee(self):
        fixture = _all_native_fixture()
        phase = self._partial_phase(fixture)
        roles = len(phase.best.role_bindings)
        required = replace(fixture.proof.work,
            qualification_check_work_bound=output_qualification_work_bound(
                roles, partial_role_count=1))
        allowance = _member_work_units(required, roles)
        gaps = []
        reserved = _reserve_member_qualification_replay(
            fixture.proof.work, phase, gaps, None, allowance)
        self.assertFalse(gaps)
        self.assertEqual(reserved, required)
        self.assertEqual(replace(fixture.proof, phase_assessment=phase,
            work=reserved).state.value, "supported")
        with self.assertRaisesRegex(ValueError, "qualification check work"):
            replace(fixture.proof, phase_assessment=phase)

    def test_insufficient_partial_replay_budget_keeps_unknown_and_does_not_execute_it(self):
        fixture = _all_native_fixture()
        phase = self._partial_phase(fixture)
        roles = len(phase.best.role_bindings)
        required = replace(fixture.proof.work,
            qualification_check_work_bound=output_qualification_work_bound(
                roles, partial_role_count=1))
        gaps = []
        work = _reserve_member_qualification_replay(fixture.proof.work, phase,
            gaps, None, _member_work_units(required, roles) - 1)
        self.assertEqual(work, fixture.proof.work)
        self.assertEqual(gaps, [PhaseMemberOutputGap.WORK_BOUND_EXCEEDED])
        with patch("x5crop.detection.photo_geometry.template_direct_role_aperture_domain."
                "assess_direct_role_aperture_domain_authority",
                side_effect=AssertionError("unpaid aperture replay ran")):
            proof = replace(fixture.proof, phase_assessment=phase, work=work,
                gaps=tuple(gaps))
        self.assertEqual(proof.state.value, "unavailable")
        self.assertEqual(proof.disposition.value, "unresolved")

    def test_shared_core_accepts_resolved_phase_but_history_wrapper_does_not(self):
        fixture = _all_native_fixture()
        resolved = replace(fixture.phase, status=PhaseFitStatus.RESOLVED,
            ambiguity_reason=None, failure_kind=None,
            winner_basis=PhaseWinnerBasis.ONLY_PHYSICAL_FIT)
        self.assertEqual(self._check(fixture, phase=resolved), 0)
        with self.assertRaisesRegex(ValueError, "cannot declare a phase winner"):
            replace(fixture.proof, phase_assessment=resolved)


if __name__ == "__main__":
    unittest.main()
