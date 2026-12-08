"""Original lattice parents, admitted shared storage and failed work replay."""

from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.regression.photo_frame_output_validation import (
    validate_photo_frame_output_replay, validate_photo_frame_registration_replay,
)
from tools.regression.report_validation import _read_common_proof
from tools.tests import test_lattice_photo_frame_domain_contract as geometry_fixture
from tools.tests.test_photo_domain_support_contract import _measurement
from tools.tests.test_photo_frame_cross_scope_contract import _rename_bottom_measurement
from tools.tests.test_photo_frame_output_replay_contract import (
    _changed, _fixture as _native_case, _rename_top,
)
from x5crop.domain import FiniteInterval
from x5crop.detection.photo_geometry.axis_layout import axis_interval
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole
from x5crop.detection.photo_geometry.profile_adapters import cross_profile_from_regions
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_family_membership import MAXIMUM_MEMBERSHIP_VISITS
from x5crop.detection.photo_geometry.template_lattice_photo_domain import (
    QualifiedLatticePhotoFrameInput, lattice_photo_frame_input_bounds,
)
from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitStatus
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossFailureKind, PhotoFrameCrossRegistrationStage,
    _validate_registration_original_inputs, build_photo_frame_cross_collection,
    photo_frame_registration_budget, register_photo_frame_cross_stage,
)
from x5crop.detection.photo_geometry.template_photo_frame_support import native_photo_frame_domains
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


def _case(*, maximum_bytes=None, traces=None, geometry=None):
    geometry = geometry_fixture._fixture() if geometry is None else geometry
    original = _native_case()
    prepared = original.prepared
    if traces is not None:
        _, top = _measurement(traces, source_extent=geometry["source_extent"], boundary=20,
                              role=BoundaryRole.TOP)
        _, bottom = _measurement(traces, source_extent=geometry["source_extent"], boundary=80,
                                 role=BoundaryRole.BOTTOM)
        prepared.measurement_sets = _rename_top(top), _rename_bottom_measurement(bottom)
    top, bottom = prepared.measurement_sets
    phase = SimpleNamespace(status=PhaseFitStatus.RESOLVED, best=geometry["fit"],
        template=geometry["fit"].template, direct_role_binding_authority=geometry["direct"],
        global_lattice_authority=geometry["lattice"], receipt=SimpleNamespace(peak_temporary_bytes=0),
        calibrated_nominal_grid_evidence=geometry.get("nominal"))
    prepared.phase_competition = phase
    prepared.sequence_edges = geometry["edges"]
    prepared.phase_input = replace(geometry["phase_input"],
        holder_span_px=axis_interval(prepared.lane.domain.work_box, geometry["width_axis"]),
        source_domain=PhaseSourceDomain(
        prepared.lane.domain.lane_id, prepared.lane.domain.work_box,
        geometry["source_extent"], geometry["width_axis"]))
    coverage = tuple(item.coverage for item in prepared.measurement_sets)
    prepared.measurement_work = TemplateMeasurementWorkReceipt(2,
        sum(item.pixel_query_count for item in coverage), 2, combined_measurement_peak(coverage, None), coverage)
    limits, _ = _bounds_for_lane(prepared.lane.domain.work_box, 3, 3)
    if maximum_bytes is not None:
        limits = replace(limits, max_peak_temporary_bytes=maximum_bytes)
    prepared.measurement_plan = SimpleNamespace(pixel_bounds=limits)
    prepared.source_scan_geometry = original.source
    regions = tuple(track_side_transition_regions((item,), reference_trace_px=70.0,
        boundary_axis_scale_px_per_mm=item.query.boundary_axis_scale_px_per_mm,
        minimum_independent_support_regions=1) for item in (top, bottom))
    raw = {str(point.transition_id): point for item in (top, bottom) for point in item.transitions}
    profile = cross_profile_from_regions(*regions, coordinate_count=geometry["source_extent"].height,
                                         transition_by_id=raw)
    canonical = register_cross_evidence(profile=profile, top_measurement=top, bottom_measurement=bottom,
        width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
        height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
        lane_reference_trace_px=70.0, maximum_runs_per_role=256, defer_membership=True)
    budget = photo_frame_registration_budget(frame_count=3, registration=canonical,
        maximum_registered_runs_per_role=256, maximum_fitted_observations=4096,
        maximum_compatible_pairs=4096, maximum_evaluated_fits=4096,
        maximum_temporary_bytes=limits.max_peak_temporary_bytes,
        maximum_coherent_role_value_visits=max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - prepared.measurement_work.pixel_query_count
            - prepared.measurement_work.peak_source_value_visit_bound),
        prior_peak_temporary_bytes=photo_frame_early_live_temporary_bytes(
            prepared.measurement_work, phase.receipt.peak_temporary_bytes, canonical),
        following_reserved_temporary_bytes=cross_membership_storage_bound(canonical, top, bottom))
    stage = register_photo_frame_cross_stage(phase=phase, source_width_authority=None,
        sequence_edges=geometry["edges"], measurement_sets=prepared.measurement_sets,
        source_extent=geometry["source_extent"], width_axis=geometry["width_axis"], budget=budget)
    prepared.measurement_work = replace(
        prepared.measurement_work,
        photo_frame_cross_role_value_visit_bound=stage.work.coherent_role_value_visit_bound,
    )
    following = register_cross_membership(canonical, top_measurement=top, bottom_measurement=bottom,
        width_axis=BoundaryAxis.X, height_axis=BoundaryAxis.Y,
        height_scale_px_per_mm=top.query.boundary_axis_scale_px_per_mm,
        lane_reference_trace_px=70.0, maximum_runs_per_role=256,
        maximum_membership_visits=MAXIMUM_MEMBERSHIP_VISITS-stage.own_membership_visit_count,
        initial_retained_scope_prefix_bytes=stage.started_retained_byte_bound)
    prepared.base_cross_registration = following
    prepared.cross_registration_work = following.work_receipt
    prepared.cross_input = replace(prepared.cross_input, template=phase.template,
        top_bindings=following.top_bindings, bottom_bindings=following.bottom_bindings,
        fitted_observation_count=None, registered_top_run_count=following.registered_top_run_count,
        registered_bottom_run_count=following.registered_bottom_run_count)
    prepared.cross_competition = fit_template_cross(prepared.cross_input)
    prepared.top_cross_bindings, prepared.bottom_cross_bindings = following.top_bindings, following.bottom_bindings
    prepared.raw_cross_observations = following.observations
    prepared.cross_boundary_family_resolutions = following.family_resolutions
    prepared.photo_frame_registration_stage = stage
    return SimpleNamespace(prepared=prepared, stage=stage, source=original.source, geometry=geometry)


def _collection(case):
    prepared = case.prepared
    work = prepared.cross_registration_work
    return build_photo_frame_cross_collection(phase=prepared.phase_competition,
        source_width_authority=prepared.source_frame_width_authority, sequence_edges=prepared.sequence_edges,
        measurement_sets=prepared.measurement_sets, source_extent=case.geometry["source_extent"],
        width_axis=prepared.width_axis, original_cross_input=prepared.cross_input,
        original_cross=prepared.cross_competition, original_registration_work=work,
        coarse_bindings=(), maximum_temporary_bytes=case.stage.budget.maximum_temporary_bytes,
        maximum_coherent_role_value_visits=max(0, prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - prepared.measurement_work.pixel_query_count
            - prepared.measurement_work.peak_source_value_visit_bound),
        prior_peak_temporary_bytes=template_pre_frame_live_temporary_bytes(prepared),
        registration_stage=case.stage)


class LatticePhotoFrameCollectionReplayContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = _case()

    def test_one_shared_body_and_its_owner_bounds_are_retained_once(self):
        case = self.case
        stage = case.stage
        self.assertTrue(stage.complete)
        self.assertEqual(native_photo_frame_domains(case.geometry["fit"], case.geometry["direct"],
            case.geometry["edges"], source_extent=case.geometry["source_extent"],
            width_axis=case.geometry["width_axis"]), ())
        self.assertEqual(len(stage.frame_scopes), 3)
        body = stage.lattice_domain_input
        self.assertTrue(all(scope.domain.lattice_input is body for scope in stage.frame_scopes))
        visits, retained = lattice_photo_frame_input_bounds(body.fit, body.lattice_authority,
                                                           case.geometry["edges"])
        self.assertEqual((stage.work.domain_proof_visit_bound, stage.work.domain_proof_retained_byte_bound),
                         (visits, retained))
        self.assertEqual(stage.work.retained_byte_bound,
                         retained+sum(item.precoherent_retained_byte_bound
                             +item.registered.coherent_role_work.requested_retained_byte_bound
                             for item in stage.registrations)
                         +stage.work.native_peak_association_retained_byte_bound)
        self.assertEqual(stage.started_retained_byte_bound,
                         retained+sum(item.retained_byte_bound for item in stage.registrations)
                         +stage.work.native_peak_association_retained_byte_bound)
        self.assertLess(stage.started_retained_byte_bound, stage.work.retained_byte_bound)
        self.assertEqual(stage.registrations[0].registered.membership_receipt.initial_retained_scope_prefix_bytes,
                         stage.budget.initial_retained_scope_bytes+retained
                         +stage.work.native_peak_association_retained_byte_bound)

    def test_original_peak_receipts_and_their_live_prefix_cannot_be_erased(self):
        stage=self.case.stage
        fee=stage.work.native_peak_association_retained_byte_bound
        self.assertGreater(fee,0)
        with self.assertRaises(ValueError):
            replace(stage,work=replace(stage.work,native_peak_association_retained_byte_bound=0,
                retained_byte_bound=stage.work.retained_byte_bound-fee))
        first=stage.registrations[0]
        with self.assertRaises(ValueError):
            replace(stage,registrations=(replace(first,peak_associations=()),*stage.registrations[1:]))

    def test_memory_preflight_does_not_construct_or_project_a_lattice_body(self):
        case = self.case
        stage = case.stage
        required = stage.budget.prior_peak_temporary_bytes+stage.work.domain_proof_retained_byte_bound
        budget = replace(stage.budget, maximum_temporary_bytes=required-1)
        with patch.object(QualifiedLatticePhotoFrameInput, "__post_init__",
                          side_effect=AssertionError("unadmitted lattice body started")) as constructor:
            rejected = register_photo_frame_cross_stage(phase=case.prepared.phase_competition,
                source_width_authority=None, sequence_edges=case.prepared.sequence_edges,
                measurement_sets=case.prepared.measurement_sets, source_extent=case.geometry["source_extent"],
                width_axis=case.geometry["width_axis"], budget=budget)
            constructor.assert_not_called()
        self.assertEqual(rejected.failure_kind, PhotoFrameCrossFailureKind.MEMORY_BOUND_EXCEEDED)
        self.assertIsNone(rejected.lattice_domain_input)
        self.assertEqual(rejected.work.domain_proof_retained_byte_bound, 0)
        self.assertEqual(rejected.work.domain_proof_visit_bound, stage.work.domain_proof_visit_bound)
        self.assertEqual(rejected.work.started_peak_temporary_byte_bound, budget.prior_peak_temporary_bytes)

    def test_later_missing_traces_keeps_the_body_and_all_admitted_work(self):
        case = _case(traces=(80, 200, 320))
        stage = case.stage
        self.assertEqual(stage.failure_kind, PhotoFrameCrossFailureKind.REGISTERED_TRACES_UNAVAILABLE)
        self.assertFalse(stage.frame_scopes)
        self.assertIsNotNone(stage.lattice_domain_input)
        self.assertEqual(stage.work.retained_byte_bound, stage.lattice_domain_input.retained_byte_bound)
        self.assertGreater(stage.work.domain_proof_visit_bound, 0)
        _validate_registration_original_inputs(case.prepared, stage)
        validate_photo_frame_registration_replay(case.prepared, stage)

    def test_typed_stage_and_failed_collection_replay_preserve_the_shared_root(self):
        stage = _read_common_proof(typed_read_model(self.case.stage), PhotoFrameCrossRegistrationStage)
        self.assertEqual(stage, self.case.stage)
        validate_photo_frame_registration_replay(self.case.prepared, stage)
        case = _case(maximum_bytes=self.case.stage.work.domain_proof_retained_byte_bound)
        batch = _collection(case)
        self.assertFalse(batch.complete)
        self.assertIs(batch.lattice_domain_input, case.stage.lattice_domain_input)
        self.assertEqual(batch.early_registration_stage.lattice_domain_input, batch.lattice_domain_input)
        validate_photo_frame_output_replay(case.prepared, batch, None, source_geometry=case.source,
            source_output_count=3, layout="horizontal", outer_placement=None)

    def test_original_native_route_keeps_zero_lattice_fees_and_its_original_scope_prefix(self):
        case = _native_case()
        prepared = case.prepared
        original = self.case.stage.budget
        budget = replace(original, prior_peak_temporary_bytes=0)
        with patch.object(QualifiedLatticePhotoFrameInput, "__post_init__",
                          side_effect=AssertionError("native route built a lattice proof")):
            stage = register_photo_frame_cross_stage(phase=prepared.phase_competition,
                source_width_authority=prepared.source_frame_width_authority, sequence_edges=prepared.sequence_edges,
                measurement_sets=prepared.measurement_sets, source_extent=geometry_fixture.SOURCE_EXTENT,
                width_axis=BoundaryAxis.X, budget=budget)
        self.assertTrue(stage.complete)
        self.assertIsNone(stage.lattice_domain_input)
        self.assertEqual((stage.work.domain_proof_visit_bound, stage.work.domain_proof_retained_byte_bound), (0, 0))
        self.assertTrue(all(scope.identity_prefix == "native-photo-frame-cross-scope" for scope in stage.frame_scopes))
        self.assertEqual(stage.work.retained_byte_bound, sum(item.precoherent_retained_byte_bound
                             +item.registered.coherent_role_work.requested_retained_byte_bound
                             for item in stage.registrations)
                         +stage.work.native_peak_association_retained_byte_bound)

    def test_body_or_new_cost_cannot_be_removed_even_after_no_scopes_survive(self):
        case = _case(traces=(80, 200, 320))
        stage = case.stage
        cleared = replace(stage.work, domain_proof_visit_bound=0, domain_proof_retained_byte_bound=0,
            retained_byte_bound=0, planning_visit_bound=stage.work.planning_visit_bound-stage.work.domain_proof_visit_bound)
        forged = _changed(stage, lattice_domain_input=None, work=cleared)
        with self.assertRaises(ValueError):
            _validate_registration_original_inputs(case.prepared, forged)
        for field in ("domain_proof_visit_bound", "domain_proof_retained_byte_bound"):
            forged = _changed(stage, work=_changed(stage.work, **{field: 0}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_photo_frame_registration_replay(case.prepared, forged)

    def test_real_original_parent_changes_cannot_be_hidden_by_nested_saved_proof(self):
        for parent in ("native", "direct", "lattice", "full_model"):
            prepared = SimpleNamespace(**vars(self.case.prepared))
            phase = SimpleNamespace(**vars(prepared.phase_competition))
            prepared.phase_competition = phase
            if parent == "native":
                edge = prepared.sequence_edges[0]
                prepared.sequence_edges = (replace(edge,
                    full_position_interval_px=FiniteInterval(edge.full_position_interval_px.minimum-0.1,
                        edge.full_position_interval_px.maximum+0.1)), *prepared.sequence_edges[1:])
            elif parent == "direct":
                facts = phase.direct_role_binding_authority.facts
                phase.direct_role_binding_authority = replace(phase.direct_role_binding_authority,
                    facts=(replace(facts[0], trace_coordinates_px=(0, 10, 20)), *facts[1:]))
            elif parent == "lattice":
                constraints = phase.global_lattice_authority.constraints
                interval = constraints[0].value_interval_px
                phase.global_lattice_authority = replace(phase.global_lattice_authority, constraints=(
                    replace(constraints[0], value_interval_px=FiniteInterval(interval.minimum-0.1,
                        interval.maximum+0.1)), *constraints[1:]))
            else:
                full = list(phase.best.model_full_role_intervals_px)
                full[2] = FiniteInterval(full[2].minimum-1.0, full[2].maximum+1.0)
                phase.best = replace(phase.best, model_full_role_intervals_px=tuple(full))
            with self.subTest(parent=parent), self.assertRaises(ValueError):
                _validate_registration_original_inputs(prepared, self.case.stage)

    def test_a_self_consistent_changed_full_model_body_still_needs_its_original_parent(self):
        case = _case(traces=(80, 200, 320))
        body = case.stage.lattice_domain_input
        full = list(body.fit.model_full_role_intervals_px)
        full[2] = FiniteInterval(full[2].minimum-1.0, full[2].maximum+1.0)
        changed_body = replace(body, fit=replace(body.fit, model_full_role_intervals_px=tuple(full)))
        changed_stage = replace(case.stage, lattice_domain_input=changed_body)
        decoded = _read_common_proof(typed_read_model(changed_stage), PhotoFrameCrossRegistrationStage)
        self.assertEqual(decoded.lattice_domain_input, changed_body)
        with self.assertRaises(ValueError):
            validate_photo_frame_registration_replay(case.prepared, decoded)

    def test_final_collection_rejects_an_unresolved_phase_without_a_retained_review_scope(self):
        case = SimpleNamespace(**vars(self.case))
        case.prepared = SimpleNamespace(**vars(self.case.prepared))
        case.prepared.phase_competition = SimpleNamespace(**vars(self.case.prepared.phase_competition))
        case.prepared.phase_competition.status = PhaseFitStatus.UNRESOLVED
        self.assertIsNone(_collection(case))


if __name__ == "__main__":
    unittest.main()
