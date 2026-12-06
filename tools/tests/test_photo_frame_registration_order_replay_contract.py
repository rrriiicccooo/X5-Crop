"""Chronological native registration is replayed before later global work."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import unittest

from tools.regression.photo_frame_output_validation import (
    validate_photo_frame_output_replay, validate_photo_frame_registration_replay,
)
from tools.regression.photo_frame_report_validation import (
    read_photo_frame_registration_stage, validate_photo_frame_membership_initial_state,
    validate_photo_frame_report, _requires_early_registration,
)
from tools.regression.report_validation import _read_common_proof
from tools.tests.template_test_support import unavailable_nominal_grid_prior
from tools.tests.test_photo_domain_support_contract import _texture_coverage
from tools.tests.test_photo_frame_domain_contract import _failed_width_authority
from tools.tests.test_photo_frame_output_replay_contract import EXTENT, _changed, _fixture
from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.photo_geometry.axis_layout import axis_interval
from x5crop.detection.photo_geometry.boundary_fitting import fit_boundary_family
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.profile_adapters import cross_profile_from_regions
from x5crop.detection.photo_geometry.template_common_output import common_h_fit_members
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyFailureKind, CrossBoundaryFamilyResolution, CrossBoundaryFamilyUse,
)
from x5crop.detection.photo_geometry.template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS, MembershipFitBudget, MembershipReceipt, MembershipState,
)
from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFailureKind, PhaseFitStatus, TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossRegistrationStage, PhotoFrameRegistrationCheckpoint,
    build_photo_frame_cross_collection, photo_frame_registration_budget,
    register_photo_frame_cross_stage,
)
from x5crop.detection.photo_geometry.template_photo_frame_output import build_photo_frame_common_output
from x5crop.detection.photo_geometry.template_placement import compose_format_placement
from x5crop.detection.photo_geometry.template_registration import (
    cross_membership_storage_bound, register_cross_evidence, register_cross_membership,
)
from x5crop.detection.photo_geometry.template_runtime_model import (
    TemplateMeasurementWorkReceipt, combined_measurement_peak,
    photo_frame_early_live_temporary_bytes, template_pre_frame_live_temporary_bytes,
)
from x5crop.detection.photo_geometry.template_source_domain import PhaseSourceDomain
from x5crop.detection.photo_geometry.transition_tracking import track_side_transition_regions
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import run_local_id, source_identity_scope


def _case(*, maximum_bytes=None, warm=0, physical_half_width=0.9):
    original = _fixture(alternate_top=4.0)
    prepared = original.prepared
    with source_identity_scope(reserved_ids=(original.source.geometry_id,)):
        top, bottom = tuple(replace(item, query=replace(item.query, lane_id=prepared.lane.domain.lane_id))
                            for item in prepared.measurement_sets)
        points = []
        for point in top.transitions:
            if point.trace_coordinate_px not in (200, 210):
                points.append(point)
            elif point.canonical_coordinate_px == 20.0:
                points.append(replace(point, canonical_coordinate_px=22.0,
                    localization_interval_px=FiniteInterval(21.5, 22.5),
                    physical_position_interval_px=FiniteInterval(21.0, 23.0), texture_sample_coordinate_px=22,
                    native_background_texture=replace(point.native_background_texture,
                        query=replace(point.native_background_texture.query, boundary_coordinate_px=22),
                        left_texture_mean=4.0,right_texture_mean=4.0)))
        points = tuple(replace(point, physical_position_interval_px=FiniteInterval(
            point.canonical_coordinate_px-physical_half_width, point.canonical_coordinate_px+physical_half_width))
            for point in points)
        top = replace(top, transitions=tuple(points), coverage=_texture_coverage(top.coverage, points))
        prepared.measurement_sets = top, bottom
        regions = tuple(track_side_transition_regions((item,), reference_trace_px=70.0,
            boundary_axis_scale_px_per_mm=item.query.boundary_axis_scale_px_per_mm,
            minimum_independent_support_regions=1) for item in (top, bottom))
        raw = {str(point.transition_id): point for item in (top, bottom) for point in item.transitions}
        profile = cross_profile_from_regions(*regions, coordinate_count=EXTENT.height, transition_by_id=raw)
        canonical = register_cross_evidence(profile=profile, top_measurement=top, bottom_measurement=bottom,
            width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
            lane_reference_trace_px=70.0, maximum_runs_per_role=256, defer_membership=True)
        # Preserve two actually measured, incompatible whole atoms as one
        # explicit unresolved parent. Its numerical rejection is evaluated by
        # the real family fitter; it grants no fitted line or Cross authority.
        anchors = tuple(item for item in canonical.observations if item.role == BoundaryRole.TOP
            and item.independent_support_region_count >= 2
            and any(binding.observation_id == item.observation_id and not binding.conditional_family_ids
                    for binding in canonical.top_bindings))
        members = tuple(sorted(anchors, key=lambda item: str(item.observation_id)))
        union = tuple(sorted({identity for item in members for identity in item.transition_ids}, key=str))
        evaluation = fit_boundary_family(top, transition_ids=union, role=BoundaryRole.TOP,
            source_axis_long=BoundaryAxis.X, boundary_axis_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm)
        if len(members) != 2 or evaluation.canonical_observation is not None:
            raise AssertionError("synthetic unresolved parent lost its two incompatible measured atoms")
        family = CrossBoundaryFamilyResolution(
            run_local_id("cross-boundary-family", "order-replay-unresolved-parent", *union), BoundaryRole.TOP,
            EvidenceState.UNAVAILABLE, tuple(item.observation_id for item in members), union,
            tuple(item.transition_ids for item in members), (),
            CrossBoundaryFamilyFailureKind.COMPLETE_TRANSITION_UNION_REFIT_REJECTED,
            evaluation.receipt, use=CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL)
        canonical = replace(canonical, fit_attempt_count=canonical.fit_attempt_count+1,
            family_resolutions=tuple(sorted((*canonical.family_resolutions, family), key=lambda item: item.family_id)))
        phase = fit_template_phase(prepared.sequence_edges, prepared.phase_competition.template)
        if phase.status != PhaseFitStatus.RESOLVED:
            raise AssertionError("synthetic phase is not resolved")
        direct = prepared.phase_competition.direct_role_binding_authority
        direct = replace(direct, facts=tuple(replace(fact,
            evidence_group_id=phase.best.role_bindings[fact.role_index].evidence_group_id) for fact in direct.facts))
        phase = replace(phase, direct_role_binding_authority=direct)
        prepared.phase_competition = phase
        bounds, _ = _bounds_for_lane(prepared.lane.domain.work_box, 3, phase.template.count)
        if maximum_bytes is not None:
            bounds = replace(bounds, max_peak_temporary_bytes=maximum_bytes)
        prepared.measurement_plan = SimpleNamespace(pixel_bounds=bounds)
        coverage = tuple(item.coverage for item in (top, bottom))
        prepared.measurement_work = TemplateMeasurementWorkReceipt(2,
            sum(item.pixel_query_count for item in coverage), 2, combined_measurement_peak(coverage, None), coverage)
        prepared.source_frame_width_authority = _failed_width_authority()
        prepared.source_scan_geometry = original.source
        prepared.phase_input = TemplatePhaseInput(prepared.sequence_edges, (), phase.template, None,
            axis_interval(prepared.lane.domain.work_box, BoundaryAxis.X), None,
            unavailable_nominal_grid_prior(phase.template),
            source_domain=PhaseSourceDomain(prepared.lane.domain.lane_id, prepared.lane.domain.work_box,
                EXTENT, BoundaryAxis.X))
        prepared.width_authority_px = axis_interval(prepared.lane.domain.work_box, BoundaryAxis.X)
        prepared.height_authority_px = axis_interval(prepared.lane.domain.work_box, BoundaryAxis.Y)
        budget = photo_frame_registration_budget(frame_count=3, registration=canonical,
            maximum_registered_runs_per_role=256, maximum_fitted_observations=4096,
            maximum_compatible_pairs=4096, maximum_evaluated_fits=4096,
            maximum_temporary_bytes=bounds.max_peak_temporary_bytes,
            maximum_coherent_role_value_visits=max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
                - prepared.measurement_work.pixel_query_count
                - prepared.measurement_work.peak_source_value_visit_bound),
            prior_peak_temporary_bytes=photo_frame_early_live_temporary_bytes(
                prepared.measurement_work, phase.receipt.peak_temporary_bytes, canonical),
            following_reserved_temporary_bytes=cross_membership_storage_bound(canonical, top, bottom))
        for ordinal in range(warm):
            run_local_id("native-photo-frame-cross-scope", "unrelated", ordinal)
        stage = register_photo_frame_cross_stage(phase=phase,
            source_width_authority=prepared.source_frame_width_authority, sequence_edges=prepared.sequence_edges,
            measurement_sets=prepared.measurement_sets, source_extent=EXTENT, width_axis=BoundaryAxis.X, budget=budget)
        prepared.measurement_work = replace(
            prepared.measurement_work,
            photo_frame_cross_role_value_visit_bound=stage.work.coherent_role_value_visit_bound,
        )
        following = register_cross_membership(canonical, top_measurement=top, bottom_measurement=bottom,
            width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
            height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm, lane_reference_trace_px=70.0,
            maximum_runs_per_role=256, maximum_membership_visits=MAXIMUM_MEMBERSHIP_VISITS-stage.own_membership_visit_count,
            initial_retained_scope_prefix_bytes=stage.started_retained_byte_bound)
        prepared.base_cross_registration = following
        prepared.cross_registration_work = following.work_receipt
        prepared.cross_input = replace(prepared.cross_input, top_bindings=following.top_bindings,
            bottom_bindings=following.bottom_bindings, fitted_observation_count=None,
            registered_top_run_count=following.registered_top_run_count,
            registered_bottom_run_count=following.registered_bottom_run_count)
        prepared.top_cross_bindings, prepared.bottom_cross_bindings = following.top_bindings, following.bottom_bindings
        prepared.raw_cross_observations = following.observations
        prepared.cross_boundary_family_resolutions = following.family_resolutions
        prepared.cross_competition = fit_template_cross(prepared.cross_input)
        prepared.photo_frame_registration_stage = stage
        batch = build_photo_frame_cross_collection(phase=phase,
            source_width_authority=prepared.source_frame_width_authority, sequence_edges=prepared.sequence_edges,
            measurement_sets=prepared.measurement_sets, source_extent=EXTENT, width_axis=BoundaryAxis.X,
            original_cross_input=prepared.cross_input, original_cross=prepared.cross_competition,
            original_registration_work=prepared.cross_registration_work, coarse_bindings=(),
            maximum_temporary_bytes=bounds.max_peak_temporary_bytes,
            maximum_coherent_role_value_visits=max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
                - prepared.measurement_work.pixel_query_count
                - prepared.measurement_work.peak_source_value_visit_bound),
            prior_peak_temporary_bytes=template_pre_frame_live_temporary_bytes(prepared), registration_stage=stage)
        outer = compose_format_placement(lane_id=prepared.lane.domain.lane_id, frame_spec=original.source.frame_spec,
            source_scan_geometry=original.source, sequence_fit=phase.best, global_lattice_authority=None,
            cross_fit=prepared.cross_competition.best, width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
            width_authority_px=prepared.width_authority_px, height_authority_px=prepared.height_authority_px)
        attempt = (None if not batch.complete else build_photo_frame_common_output(batch, phase=phase,
            source_geometry=original.source, lane=prepared.lane, layout="horizontal",
            width_authority_px=prepared.width_authority_px, height_authority_px=prepared.height_authority_px,
            outer_placement=outer, source_output_count=3))
    return SimpleNamespace(prepared=prepared, source=original.source, outer=outer, stage=stage, batch=batch, attempt=attempt)


def _output_replay(case):
    validate_photo_frame_output_replay(case.prepared, case.batch, case.attempt,
        source_geometry=case.source, source_output_count=3, layout="horizontal", outer_placement=case.outer)


def _root(stage=None, batch=None):
    return dict(common_h_output=None, photo_frame_cross_attempt=typed_read_model(batch),
        initial_cross_source_input=None, initial_cross_source_input_work_bound=0,
        primary_output_qualification=None, primary_output_qualification_work=None,
        photo_frame_registration_stage=typed_read_model(stage), photo_frame_output_work=None, common_h_authority=None)


def _global_records(case):
    prepared = case.prepared
    stage = prepared.photo_frame_registration_stage
    production = _root(stage=stage)
    production["peak_temporary_bytes"] = max(stage.work.started_peak_temporary_byte_bound,
        prepared.measurement_work.peak_temporary_bytes, prepared.cross_registration_work.membership_cache_peak_temporary_bytes)
    lane = {**production, "lane_id": prepared.lane.domain.lane_id,
        "source_scan_geometry": typed_read_model(case.source),
        "phase_competition": typed_read_model(prepared.phase_competition),
        "phase_input": typed_read_model(prepared.phase_input),
        "cross_input": typed_read_model(prepared.cross_input),
        "cross_competition": typed_read_model(prepared.cross_competition),
        "cross_registration_work": typed_read_model(prepared.cross_registration_work),
        "measurement_work": typed_read_model(prepared.measurement_work),
        "source_frame_width_authority": typed_read_model(prepared.source_frame_width_authority),
        "base_cross_registration": typed_read_model(prepared.base_cross_registration),
        "observations": {"sequence_edges": typed_read_model(prepared.sequence_edges),
            "raw_top_bottom_lines": typed_read_model(prepared.raw_cross_observations),
            "cross_boundary_family_resolutions": typed_read_model(prepared.cross_boundary_family_resolutions),
            "registered_top_bottom_bindings": typed_read_model((*prepared.top_cross_bindings, *prepared.bottom_cross_bindings))},
        "work": {"common_h_composition_count": 0, "peak_temporary_bytes": production["peak_temporary_bytes"]},
        "placement_proposal": {"placement_id": case.outer.placement_id}}
    measurement = {"queries": typed_read_model(prepared.measurement_sets),
        "source_lanes": [typed_read_model(prepared.lane)]}
    return lane, production, measurement


class PhotoFrameRegistrationOrderReplayContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _case()

    def test_complete_early_registration_and_later_assessment_replay(self):
        case = self.case
        self.assertTrue(case.stage.complete)
        self.assertTrue(case.batch.complete)
        self.assertGreater(case.stage.own_membership_visit_count, 0)
        self.assertIsNotNone(case.batch.registration_checkpoint)
        self.assertEqual(case.batch.registrations, case.stage.registrations)
        validate_photo_frame_registration_replay(case.prepared, case.stage)
        _output_replay(case)

    def test_an_original_phase_mismatch_does_not_invent_an_early_stage(self):
        prepared = SimpleNamespace(**vars(self.case.prepared))
        prepared.phase_competition = replace(prepared.phase_competition,
            status=PhaseFitStatus.UNRESOLVED, winner_basis=None,
            failure_kind=PhaseFailureKind.FIXED_TEMPLATE_MISMATCH,
            ambiguity_reason="no residual-compatible direct observation matched the fixed template")
        self.assertFalse(_requires_early_registration(prepared))

    def test_stage_and_checkpoint_strict_roots_restore_runtime_names(self):
        case = _case(warm=23)
        self.assertNotEqual(case.stage.frame_scopes[0].scope_id, self.case.stage.frame_scopes[0].scope_id)
        stage = _read_common_proof(typed_read_model(case.stage), PhotoFrameCrossRegistrationStage)
        checkpoint = _read_common_proof(typed_read_model(case.batch.registration_checkpoint), PhotoFrameRegistrationCheckpoint)
        self.assertEqual(stage, case.stage)
        self.assertEqual(checkpoint, case.batch.registration_checkpoint)
        validate_photo_frame_registration_replay(case.prepared, stage)
        _output_replay(case)
        raw = typed_read_model(stage)
        raw["unexpected"] = 1
        with self.assertRaises(ValueError):
            _read_common_proof(raw, PhotoFrameCrossRegistrationStage)

    def test_early_and_final_roots_have_one_body_owner(self):
        stage = read_photo_frame_registration_stage(_root(stage=self.case.stage), read_proof=_read_common_proof)
        self.assertEqual(stage, self.case.stage)
        stage = read_photo_frame_registration_stage(_root(batch=self.case.batch), read_proof=_read_common_proof)
        self.assertEqual(stage, self.case.stage)
        with self.assertRaisesRegex(ValueError, "competing"):
            read_photo_frame_registration_stage(_root(stage=self.case.stage, batch=self.case.batch), read_proof=_read_common_proof)
        missing = _root()
        del missing["photo_frame_registration_stage"]
        with self.assertRaises(ValueError):
            read_photo_frame_registration_stage(missing, read_proof=_read_common_proof)

    def test_report_replays_registered_stage_when_final_output_uses_global_path(self):
        case = self.case
        self.assertIsNotNone(common_h_fit_members(case.prepared.cross_competition, case.prepared.cross_registration_work))
        lane, production, measurement = _global_records(case)
        validate_photo_frame_report(lane, production, measurement, layout="horizontal", source_geometry=case.source,
            source_output_count=3, read_proof=_read_common_proof)
        tampered = typed_read_model(_changed(case.stage,
            work=replace(case.stage.work, planning_visit_bound=case.stage.work.planning_visit_bound-1)))
        lane["photo_frame_registration_stage"] = production["photo_frame_registration_stage"] = tampered
        with self.assertRaises(ValueError):
            validate_photo_frame_report(lane, production, measurement, layout="horizontal", source_geometry=case.source,
                source_output_count=3, read_proof=_read_common_proof)

    def test_empty_global_scope_receipt_still_binds_visits_and_actual_registered_prefix(self):
        stage = self.case.stage
        empty = MembershipReceipt(MembershipState.COMPLETE, (), tuple(MembershipFitBudget(role, 0, 0, 0, 0)
            for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM)), (),
            initial_visit_budget=MAXIMUM_MEMBERSHIP_VISITS-stage.own_membership_visit_count,
            initial_retained_scope_prefix_bytes=stage.started_retained_byte_bound)
        validate_photo_frame_membership_initial_state(stage, empty)
        for field, value in (("initial_visit_budget", MAXIMUM_MEMBERSHIP_VISITS),
                             ("initial_retained_scope_prefix_bytes", 0)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_photo_frame_membership_initial_state(stage, replace(empty, **{field: value}))
        baseline = replace(empty, initial_visit_budget=MAXIMUM_MEMBERSHIP_VISITS, initial_retained_scope_prefix_bytes=0)
        validate_photo_frame_membership_initial_state(None, baseline)
        with self.assertRaises(ValueError):
            validate_photo_frame_membership_initial_state(None, empty)

    def test_deleted_early_ledger_cannot_reset_global_allowance(self):
        lane, production, measurement = _global_records(self.case)
        lane["photo_frame_registration_stage"] = production["photo_frame_registration_stage"] = None
        with self.assertRaises(ValueError):
            validate_photo_frame_report(lane, production, measurement, layout="horizontal", source_geometry=self.case.source,
                source_output_count=3, read_proof=_read_common_proof)
        no_ledger = deepcopy(lane)
        no_ledger["cross_registration_work"]["membership"]["initial_visit_budget"] = MAXIMUM_MEMBERSHIP_VISITS
        no_ledger["cross_registration_work"]["membership"]["initial_retained_scope_prefix_bytes"] = 0
        with self.assertRaises(ValueError):
            validate_photo_frame_report(no_ledger, production, measurement, layout="horizontal", source_geometry=self.case.source,
                source_output_count=3, read_proof=_read_common_proof)

    def test_failed_early_registration_keeps_its_exact_started_prefix(self):
        case = _case(maximum_bytes=1)
        self.assertFalse(case.stage.complete)
        self.assertEqual(case.stage.registrations, ())
        self.assertEqual(case.stage.started_retained_byte_bound, 0)
        self.assertEqual(case.stage.work.started_peak_temporary_byte_bound, case.stage.budget.prior_peak_temporary_bytes)
        validate_photo_frame_registration_replay(case.prepared, case.stage)
        _output_replay(case)
        with self.assertRaises(ValueError):
            validate_photo_frame_registration_replay(case.prepared,
                _changed(case.stage, failure_kind=None))

    def test_budget_reserve_source_raw_and_later_phase_downgrade_are_not_ignored(self):
        case = self.case
        for field, value in (("following_reserved_temporary_bytes", 0),
                             ("initial_membership_visit_count", 1)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_photo_frame_registration_replay(case.prepared,
                    _changed(case.stage, budget=replace(case.stage.budget, **{field: value})))
        first = case.stage.registrations[0]
        borrowed = _changed(first, original_transition_ids=tuple(sorted((*first.original_transition_ids,
            case.stage.registrations[1].original_transition_ids[0]), key=str)))
        with self.assertRaises(ValueError):
            validate_photo_frame_registration_replay(case.prepared,
                _changed(case.stage, registrations=(borrowed, *case.stage.registrations[1:])))
        prepared = SimpleNamespace(**vars(case.prepared))
        prepared.phase_competition = replace(prepared.phase_competition, status=PhaseFitStatus.UNRESOLVED,
            winner_basis=None, failure_kind=PhaseFailureKind.CROSS_SUPPORT_DOMAIN_UNAVAILABLE,
            ambiguity_reason="registered Cross domains are unavailable")
        self.assertTrue(_requires_early_registration(prepared))
        validate_photo_frame_registration_replay(prepared, case.stage)


if __name__ == "__main__":
    unittest.main()
