"""Current-primary qualification must reuse the retained typed evidence."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.tests.output_fixture_support import _lane, registration
from tools.tests.source_scale_fixture_support import shared_source_geometry
from tools.tests.test_output_qualification_contract import (
    _all_native_fixture,
    _mixed_native_grid_fixture,
)
from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.formats import FramePhysicalSpec
from x5crop.detection.photo_geometry.source_geometry import (
    SourceGeometryReconciliation,
)
from x5crop.detection.photo_geometry.template_aspect_ratio_model import (
    unavailable_aperture_aspect_ratio_authority,
)
from x5crop.detection.photo_geometry.template_current_output import (
    CurrentOutputEvidence,
    InitialCrossSourceInput,
    capture_initial_cross_source,
    qualify_current_primary,
)
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossFitCompetition,
    CrossFitStatus,
    CrossSearchReceipt,
    CrossWinnerBasis,
    TemplateCrossInput,
)
from x5crop.detection.photo_geometry.template_output_qualification import (
    PhaseOutputGeometryFacts,
)
from x5crop.detection.photo_geometry.template_phase_output import (
    PhaseMemberOutputGap,
)
from x5crop.detection.photo_geometry.template_placement import (
    resolved_cross_support_domains_px,
)
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole


def _supported_cross(placement):
    """Retain the fixture Cross geometry while adding its real support proof."""

    bindings = tuple(
        replace(
            binding,
            independent_support_region_count=3,
            source_spanning_continuous=True,
        )
        for binding in placement.cross_fit.direct_bindings
    )
    return replace(placement.cross_fit, direct_bindings=bindings)


def _cross_input(fixture, cross, *, groups=None):
    fit = fixture.phase.best
    domains = resolved_cross_support_domains_px(fit)
    bindings = cross.direct_bindings
    return TemplateCrossInput(
        template=fit.template,
        fixed_height_px=fixture.cross_context.cross_input.fixed_height_px,
        canonical_fixed_height_px=fixture.cross_context.cross_input.canonical_fixed_height_px,
        lane_reference_trace_px=cross.lane_reference_trace_px,
        source_direction=cross.selected_direction,
        top_bindings=tuple(item for item in bindings if item.role == BoundaryRole.TOP),
        bottom_bindings=tuple(item for item in bindings if item.role == BoundaryRole.BOTTOM),
        registered_trace_coordinates_px=tuple(sorted({
            trace for item in bindings for trace in item.trace_coordinates_px
        })),
        longitudinal_support_domain_groups_px=(
            (domains,) if groups is None else groups
        ),
        review_support_domain_groups_px=(),
        boundary_axis=BoundaryAxis.Y,
        registered_top_run_count=1,
        registered_bottom_run_count=1,
        fitted_observation_count=len(bindings),
        minimum_shared_trace_support=cross.shared_trace_support_count,
        aperture_aspect_ratio_authority=unavailable_aperture_aspect_ratio_authority(),
    )


def _cross_competition(placement, cross):
    return CrossFitCompetition(
        template_id=placement.sequence_fit.template.template_id,
        best=cross,
        runner_up=None,
        status=CrossFitStatus.RESOLVED,
        winner_basis=CrossWinnerBasis.ONLY_AUTHORITATIVE_FIT,
        reason=None,
        failure_kind=None,
        receipt=CrossSearchReceipt(1, 1, 2, 1, 0, 1, 512, 512, 4096, 4096),
        aperture_aspect_ratio_authority=unavailable_aperture_aspect_ratio_authority(),
    )


_UNSET = object()


def _prepared_lane(
    fixture,
    *,
    groups=None,
    budgets=None,
    maximum_work_units=1_000_000,
    initial_input=_UNSET,
    initial_input_work_bound=None,
):
    """Build only the lane shell needed by the current-primary builder.

    The shell is intentionally small, but every geometry, source, Cross, and
    output object passed through it comes from the typed production owners.
    """

    placement = fixture.placement
    cross = _supported_cross(placement)
    # This is the fixture's actual final Cross parent. Its qualification
    # metadata must agree with the placement; numerical geometry is unchanged.
    placement = replace(placement, cross_fit=cross)
    prepared_phase = replace(
        fixture.phase,
        retained_adjacency_assessments=(fixture.adjacency,),
    )
    cross_input = _cross_input(fixture, cross, groups=groups)
    cross_competition = _cross_competition(placement, cross)
    if initial_input is _UNSET:
        captured = InitialCrossSourceInput(
            fixture.cross_context.initial_source_scan_geometry,
        )
        capture_work = captured.work_bound
    else:
        captured = initial_input
        capture_work = (
            captured.work_bound
            if initial_input_work_bound is None and captured is not None
            else (0 if initial_input_work_bound is None else initial_input_work_bound)
        )
    lane = SimpleNamespace(
        lane=_lane(lane_id=placement.lane_id),
        measurement_plan=SimpleNamespace(
            work_bounds=SimpleNamespace(
                primary_output_qualification_work_units=maximum_work_units,
            ),
        ),
        initial_cross_source_input=captured,
        initial_cross_source_input_work_bound=capture_work,
        source_scan_geometry=placement.source_scan_geometry,
        source_frame_width_authority=fixture.width,
        phase_competition=prepared_phase,
        phase_input=SimpleNamespace(
            holder_span_px=FiniteInterval(0.0, 500.0),
            source_domain=None,
        ),
        cross_input=cross_input,
        cross_competition=cross_competition,
        cross_registration_work=registration(),
        raw_cross_observations=(),
    )
    proposal = SimpleNamespace(
        placement_id=placement.placement_id,
        output_footprints=fixture.outputs,
        direct_use_budget_assessments=(
            fixture.budgets if budgets is None else budgets
        ),
    )
    reconciliation = SourceGeometryReconciliation(
        (placement.lane_id,),
        (placement.source_scan_geometry,),
    )
    return lane, proposal, placement, reconciliation


def _evidence(fixture, *, admission=_UNSET, native_grid=_UNSET,
              reconciliation=None, outputs=None, budgets=None):
    phase = replace(
        fixture.phase,
        retained_adjacency_assessments=(fixture.adjacency,),
    )
    return CurrentOutputEvidence(
        PhaseOutputGeometryFacts.from_phase(phase),
        fixture.width,
        fixture.adjacency,
        fixture.cross_context,
        fixture.admission if admission is _UNSET else admission,
        fixture.native_grid if native_grid is _UNSET else native_grid,
        reconciliation or SourceGeometryReconciliation(
            (fixture.placement.lane_id,),
            (fixture.placement.source_scan_geometry,),
        ),
        fixture.placement,
        fixture.outputs if outputs is None else outputs,
        fixture.budgets if budgets is None else budgets,
    )


class CurrentOutputQualificationContractTest(unittest.TestCase):
    def test_complete_current_primary_reuses_existing_output_objects(self):
        fixture = _all_native_fixture()
        lane, proposal, placement, reconciliation = _prepared_lane(fixture)

        with patch(
            "x5crop.detection.photo_geometry.template_feasible_geometry.project_format_placement",
            side_effect=AssertionError("current qualification must not project again"),
        ), patch(
            "x5crop.detection.photo_geometry.template_output.output_footprint_from_template_placement",
            side_effect=AssertionError("current qualification must not rebuild outputs"),
        ), patch(
            "x5crop.detection.photo_geometry.template_output.template_direct_use_budget_assessment",
            side_effect=AssertionError("current qualification must not rebuild budgets"),
        ):
            result = qualify_current_primary(
                lane,
                proposal,
                placement,
                reconciliation,
                available_temporary_bytes=1_000_000,
            )

        self.assertIsNotNone(result.evidence)
        self.assertEqual(result.state, EvidenceState.SUPPORTED)
        self.assertIs(result.evidence.outputs, proposal.output_footprints)
        self.assertIs(result.evidence.budgets, proposal.direct_use_budget_assessments)
        self.assertEqual(result.geometry_state, EvidenceState.SUPPORTED)
        self.assertTrue(result.work.evaluated)

    def test_initial_cross_source_input_rejects_calibrated_h(self):
        fixture = _all_native_fixture()
        original = fixture.cross_context.initial_source_scan_geometry
        calibrated = replace(
            original,
            height_state=fixture.placement.source_scan_geometry.height_state,
        )
        with self.assertRaisesRegex(ValueError, "original scan-window prior"):
            InitialCrossSourceInput(calibrated)

    def test_nonintersecting_source_parents_stop_before_new_native_grid_work(self):
        fixture = _mixed_native_grid_fixture()
        lane, proposal, placement, _ = _prepared_lane(fixture)
        other = shared_source_geometry(
            FramePhysicalSpec(11.0, 24.0, None),
            width_scale_px_per_mm=placement.source_scan_geometry.width_state.scale_authority,
            height_scale_px_per_mm=placement.source_scan_geometry.height_state.scale_authority,
        )
        reconciliation = SourceGeometryReconciliation(
            (placement.lane_id, "other-lane"),
            (placement.source_scan_geometry, other),
        )
        with self.assertRaisesRegex(ValueError, "source|W/H/Cross"):
            _evidence(fixture, reconciliation=reconciliation)
        with patch(
            "x5crop.detection.photo_geometry.template_current_output.assess_native_grid_association",
            side_effect=AssertionError("source reconciliation must fail before native Grid LP"),
        ):
            result = qualify_current_primary(
                lane,
                proposal,
                placement,
                reconciliation,
                available_temporary_bytes=1_000_000,
            )
        self.assertIsNone(result.evidence)
        self.assertEqual(result.gap, PhaseMemberOutputGap.SOURCE_WIDTH_CONFLICT)

    def test_duplicate_original_cross_domain_group_is_reusable(self):
        fixture = _all_native_fixture()
        own = resolved_cross_support_domains_px(fixture.phase.best)
        lane, proposal, placement, reconciliation = _prepared_lane(
            fixture,
            groups=(own, own),
        )
        result = qualify_current_primary(
            lane,
            proposal,
            placement,
            reconciliation,
            available_temporary_bytes=1_000_000,
        )
        self.assertEqual(result.state, EvidenceState.SUPPORTED)
        self.assertEqual(
            result.evidence.cross_context.cross_input.longitudinal_support_domain_groups_px,
            (own, own),
        )

    def test_different_cross_domain_group_cannot_be_borrowed(self):
        fixture = _all_native_fixture()
        own = resolved_cross_support_domains_px(fixture.phase.best)
        foreign = tuple(
            FiniteInterval(domain.minimum + 1.0, domain.maximum + 1.0)
            for domain in own
        )
        lane, proposal, placement, reconciliation = _prepared_lane(
            fixture,
            groups=(foreign,),
        )
        result = qualify_current_primary(
            lane,
            proposal,
            placement,
            reconciliation,
            available_temporary_bytes=1_000_000,
        )
        self.assertIsNone(result.evidence)
        self.assertEqual(result.gap, PhaseMemberOutputGap.CROSS_CONTEXT_UNAVAILABLE)

    def test_missing_native_grid_and_admission_remain_unqualified(self):
        mixed = _mixed_native_grid_fixture()
        complete = _evidence(mixed)
        self.assertEqual(complete.check.state, EvidenceState.SUPPORTED)
        self.assertTrue(complete.check.geometry_supported)

        missing_grid = _evidence(mixed, native_grid=None)
        self.assertEqual(missing_grid.check.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(
            missing_grid.check.gap,
            PhaseMemberOutputGap.NATIVE_GRID_ASSOCIATION_UNAVAILABLE,
        )

        native = _evidence(_all_native_fixture(), admission=None)
        self.assertEqual(native.check.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(
            native.check.gap,
            PhaseMemberOutputGap.HOLDER_ADMISSION_UNAVAILABLE,
        )

    def test_mismatched_budget_output_set_cannot_form_current_evidence(self):
        fixture = _all_native_fixture()
        with self.assertRaisesRegex(ValueError, "budget"):
            _evidence(fixture, budgets=tuple(reversed(fixture.budgets)))

        foreign = _all_native_fixture(1)
        with self.assertRaisesRegex(ValueError, "output|placement"):
            _evidence(
                fixture,
                outputs=foreign.outputs,
                budgets=foreign.budgets,
            )

    def test_budget_failure_keeps_geometry_state_without_qualifying_output(self):
        fixture = _all_native_fixture()
        bad_edge = replace(
            fixture.budgets[0].edge_assessments[0],
            required_extent_px=(
                fixture.budgets[0].edge_assessments[0].available_extent_px + 1.0
            ),
            within_limit=False,
        )
        bad_budget = replace(
            fixture.budgets[0],
            edge_assessments=(bad_edge, *fixture.budgets[0].edge_assessments[1:]),
            state=EvidenceState.CONTRADICTED,
        )
        budgets = (bad_budget, *fixture.budgets[1:])

        evidence = _evidence(fixture, budgets=budgets)
        self.assertTrue(evidence.check.geometry_supported)
        self.assertFalse(evidence.check.budget_supported)
        self.assertEqual(
            evidence.check.gap,
            PhaseMemberOutputGap.OUTPUT_BUDGET_UNAVAILABLE,
        )

        lane, proposal, placement, reconciliation = _prepared_lane(
            fixture, budgets=budgets,
        )
        result = qualify_current_primary(
            lane,
            proposal,
            placement,
            reconciliation,
            available_temporary_bytes=1_000_000,
        )
        self.assertIsNotNone(result.evidence)
        self.assertEqual(result.state, EvidenceState.UNAVAILABLE)
        self.assertEqual(result.geometry_state, EvidenceState.SUPPORTED)
        self.assertEqual(
            result.gap,
            PhaseMemberOutputGap.OUTPUT_BUDGET_UNAVAILABLE,
        )

    def test_insufficient_work_reserve_returns_unknown_without_running_native_grid(self):
        fixture = _mixed_native_grid_fixture()
        lane, proposal, placement, reconciliation = _prepared_lane(fixture)
        roles = len(fixture.phase.best.role_bindings)
        base_planning = 128 + 32 * roles + 8 * roles * roles
        lane.measurement_plan.work_bounds.primary_output_qualification_work_units = (
            lane.initial_cross_source_input_work_bound + base_planning - 1
        )
        with patch(
            "x5crop.detection.photo_geometry.template_current_output.assess_native_grid_association",
            side_effect=AssertionError("unreserved work must not start native Grid LP"),
        ):
            result = qualify_current_primary(
                lane,
                proposal,
                placement,
                reconciliation,
                available_temporary_bytes=1_000_000,
            )
        self.assertIsNone(result.evidence)
        self.assertEqual(result.gap, PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        self.assertFalse(result.work.evaluated)

    def test_insufficient_initial_capture_memory_has_no_success_prefix(self):
        fixture = _mixed_native_grid_fixture()
        source = fixture.cross_context.initial_source_scan_geometry
        captured, capture_work = capture_initial_cross_source(
            source,
            maximum_work_units=1_000_000,
            maximum_temporary_bytes=0,
        )
        self.assertIsNone(captured)
        lane, proposal, placement, reconciliation = _prepared_lane(
            fixture,
            initial_input=None,
            initial_input_work_bound=capture_work,
        )
        with patch(
            "x5crop.detection.photo_geometry.template_current_output.assess_native_grid_association",
            side_effect=AssertionError("unretained initial source must not run native Grid LP"),
        ):
            result = qualify_current_primary(
                lane,
                proposal,
                placement,
                reconciliation,
                available_temporary_bytes=0,
            )
        self.assertIsNone(result.evidence)
        self.assertEqual(result.gap, PhaseMemberOutputGap.WORK_BOUND_EXCEEDED)
        self.assertFalse(result.work.evaluated)


if __name__ == "__main__":
    unittest.main()
