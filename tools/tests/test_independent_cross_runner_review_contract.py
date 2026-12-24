"""Same-call Cross runners keep their own bounded, Review-only output recipe."""

from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from types import SimpleNamespace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.regression.report_validation import (
    _read_common_proof, _validate_independent_phase_attempt,
    _validate_independent_phase_attempt_context, _validate_independent_phase_producer_stage,
)
from tools.regression.independent_phase_runner_validation import (
    validate_independent_phase_runner_source, validate_independent_phase_runner_context,
)
from tools.tests.template_test_support import placement_binding, phase_edge, unavailable_nominal_grid_prior
from tools.tests import test_template_native_review_contract as native_fixture
from tools.tests import test_template_native_retention_contract as retention_fixture
from tools.tests import test_template_source_clipped_contract as clipped_fixture
from tools.tests import test_complete_phase_diagnostic_mode_contract as mode_fixture
from tools.tests import test_source_native_size_gold_labels_contract as label_fixture
from tools.tests import test_projection_input_review_contract as projection_fixture
from tools.tests.projection_input_review_fixture_support import review_scope, review_member
from tools.tests.template_runtime_test_support import retained_proposal_fixture
from x5crop.detection.photo_geometry.model import BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_cross import fit_template_cross
from x5crop.detection.photo_geometry.template_cross_model import CrossFitStatus, CrossFailureKind
from x5crop.detection.photo_geometry.template_native_retention import select_native_phase_retention
from x5crop.detection.photo_geometry.template_phase_review import (
    IndependentPhaseCrossChoice, IndependentPhaseCrossRunnerStatus,
    IndependentPhaseReviewPortfolio, IndependentPhaseReviewProducerStage,
    IndependentPhaseCrossRunnerBudget,
    IndependentPhaseReviewFailure, IndependentPhaseReviewFailureKind, _unavailable_proposal,
    build_independent_phase_review, independent_phase_cross_input,
)
from x5crop.detection.photo_geometry.template_placement import compose_format_placement
from x5crop.detection.photo_geometry.template_runtime_model import independent_phase_review_late_parent_byte_bound
from x5crop.detection.photo_geometry.template_source_domain import PhaseSourceDomain
from x5crop.detection.photo_geometry.template_source_clipped import select_source_clipped_phase_retention
from x5crop.detection.photo_geometry.template_retained_proposal_capacity import retained_source_proposal_count
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.domain import WorkspaceExtent, Box
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope


@lru_cache(maxsize=2)
def _registered_parent(material=False):
    import numpy as np
    from tools.tests.photo_geometry_support import make_native_test_field
    from tools.tests.template_runtime_test_support import runtime_lane
    from x5crop.configuration.registry import get_detection_configuration
    from x5crop.detection.photo_geometry.lane_preparation import prepare_template_lane
    pixels = np.zeros((322, 2320), dtype=np.uint8)
    if material:
        pixels.fill(255)
        pixels[35:290, 260:2060] = 80
    with source_identity_scope():
        return prepare_template_lane(make_native_test_field(pixels, 'horizontal'),
            runtime_lane(), layout='horizontal', output_slot_count=1, measurement_slot_count=6,
            configuration=get_detection_configuration('135'))


def _lane(*, two_parents=False, registered=False, material=False):
    if registered:
        with patch.object(native_fixture, 'prepared_template_lane', return_value=replace(_registered_parent(material))):
            lane = native_fixture.NativeReviewContractTests()._retained_lane()
    else:
        lane = native_fixture.NativeReviewContractTests()._retained_lane()
    height = lane.cross_input.fixed_height_px.center
    object.__setattr__(lane, 'cross_input', replace(lane.cross_input,
        top_bindings=tuple(placement_binding(BoundaryRole.TOP, f'runner:top:{i}', float(y))
                           for i, y in enumerate((10, 30))),
        bottom_bindings=tuple(placement_binding(BoundaryRole.BOTTOM, f'runner:bottom:{i}', float(y+height))
                              for i, y in enumerate((10, 30))),
        fitted_observation_count=4))
    fit = lane.phase_competition._native_phase_retention.diagnostics[0].fit
    object.__setattr__(lane, 'phase_input', replace(lane.phase_input,
        observations=lane.phase_input.observations + tuple(phase_edge(str(binding.observation_id), binding.canonical_position_px)
                           for binding in fit.role_bindings if binding is not None)))
    if two_parents:
        helper = retention_fixture.NativeRetentionContractTests()
        fit = lane.phase_competition._native_phase_retention.diagnostics[0].fit
        retention = select_native_phase_retention(tuple(
            helper._record(fit, intrinsic_roles=(index,)) for index in (0, 1)))
        object.__setattr__(lane, 'phase_competition', replace(lane.phase_competition,
            _native_phase_retention=retention))
    return lane


def _request(lane, *, budget=None):
    return build_independent_phase_review(lane,
        producer_stage=IndependentPhaseReviewProducerStage.AFTER_GATE,
        cross_runner_requested=True,
        cross_runner_budget=budget or IndependentPhaseCrossRunnerBudget(
            0, lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes))


def _partial_output_failure_lane():
    """Two visible frames followed by one wholly beyond the real TIFF extent."""
    lane = _lane()
    helper = retention_fixture.NativeRetentionContractTests()
    fit = clipped_fixture._fit(tuple(range(6)), phase=2150.0)
    native = select_native_phase_retention((helper._record(fit),))
    object.__setattr__(lane, 'template_spec', fit.template)
    object.__setattr__(lane, 'cross_input', replace(lane.cross_input, template=fit.template))
    object.__setattr__(lane, 'phase_competition', replace(helper._phase_result(fit),
        _native_phase_retention=native))
    object.__setattr__(lane, 'phase_input', replace(lane.phase_input, template=fit.template,
        calibrated_nominal_grid_prior=unavailable_nominal_grid_prior(fit.template),
        observations=tuple(phase_edge(str(binding.observation_id), binding.canonical_position_px)
                           for binding in fit.role_bindings if binding is not None)))
    return lane


def _attempt_context(lane):
    from x5crop.detection.evidence.scan_canvas import MatchedHolder
    canvas = lane.lane.scan_canvas
    ordinary = {
        'lane_id': lane.lane.domain.lane_id, 'template_id': lane.template_spec.template_id,
        'source_scan_geometry': typed_read_model(lane.source_scan_geometry),
        'placement_proposal': {'placement_id': None}, 'alternative_placement_proposals': [],
        'selected_placement_id': None, 'runner_up_placement_id': None,
        'cross_runner_proposal_placement_id': None, 'conditional_proposal_placement_id': None,
        'common_h_output': None,
    }
    return ordinary, dict(expected_source_extent=WorkspaceExtent(2320, 322),
        matched_holder=MatchedHolder(canvas.selected_profile, 6, canvas.matches[0].aspect_error_ratio,
                                     canvas.axis_scales),
        source_domain=PhaseSourceDomain(lane.lane.domain.lane_id, lane.lane.domain.work_box,
                                       WorkspaceExtent(2320, 322), BoundaryAxis.X))


def _competition(lane):
    diagnostic = lane.phase_competition._native_phase_retention.diagnostics[0]
    return fit_template_cross(independent_phase_cross_input(
        lane.cross_input, lane.source_scan_geometry, diagnostic.fit))


def _ordinary_parents(lane, portfolio):
    work = lane.measurement_work
    cross = lane.cross_competition
    result = {
        'lane_id': lane.lane.domain.lane_id, 'template_id': lane.template_spec.template_id,
        'template_spec': typed_read_model(lane.template_spec),
        'source_scan_geometry': typed_read_model(lane.source_scan_geometry),
        'base_cross_registration': typed_read_model(lane.base_cross_registration),
        'initial_cross_source_input': typed_read_model(lane.initial_cross_source_input),
        'initial_cross_source_input_work_bound': lane.initial_cross_source_input_work_bound,
        'primary_output_qualification': None, 'primary_output_qualification_work': None,
        'common_h_output': None, 'photo_frame_cross_attempt': None,
        'photo_frame_output_work': None, 'photo_frame_registration_stage': None,
        'global_common_size_recovery': None,
        'exterior_region_measurement': typed_read_model(lane.exterior_region_measurement),
        'native_continuity': typed_read_model(lane.native_continuity),
        'coarse_strip_support': typed_read_model({
            'long_authority': lane.coarse_support.long_axis.authority.value,
            'short_authority': lane.coarse_support.short_axis.authority.value,
            'long_interval_px': lane.coarse_support.long_axis.interval_px,
            'short_interval_px': lane.coarse_support.short_axis.interval_px}),
        'cross_status': cross.status.value,
        'cross_failure_kind': None if cross.failure_kind is None else cross.failure_kind.value,
        'cross_failure_reason': cross.reason,
        'aperture_aspect_ratio_authority': typed_read_model(cross.aperture_aspect_ratio_authority),
        'phase_competition_scopes': typed_read_model(lane.phase_competition.competition_scopes),
        'cross_longitudinal_projection_authority': (None if cross.best is None else
            typed_read_model(cross.best.longitudinal_projection_authority)),
        'cross_line_projection_basis': None if cross.best is None else cross.best.line_projection_basis.value,
        'cross_height_projection_basis': None if cross.best is None else cross.best.height_projection_basis.value,
        'cross_direct_support_regions': [] if cross.best is None else [
            {'observation_id': str(binding.observation_id), 'role': binding.role.value,
             'independent_support_region_count': binding.independent_support_region_count,
             'photo_domain_support': typed_read_model(binding.photo_domain_support)} for binding in cross.best.direct_bindings],
        'peak_temporary_bytes': portfolio.cross_runner_budget.prior_peak_temporary_bytes + portfolio.peak_temporary_bytes,
    }
    for name in ('coarse_native_association_work', 'native_continuity_work', 'sequence_connection_work',
                 'source_width_chain_retained_bytes', 'source_width_chain_value_visit_bound',
                 'sequence_polarity_work', 'coherent_cross_role_work', 'projection_snapshot_work',
                 'aggregate_edge_work', 'native_separator_core_work'):
        result[name] = typed_read_model(getattr(work, name))
    return result


def _source_arguments(lane):
    return dict(source_domain=PhaseSourceDomain(lane.lane.domain.lane_id, lane.lane.domain.work_box,
        WorkspaceExtent(2320, 322), BoundaryAxis.X), source_output_count=1,
        expected_source_extent=WorkspaceExtent(2320, 322), read_proof=_read_common_proof,
        measurement_plan=lane.measurement_plan)


def _paid_portfolio(lane):
    parent = SimpleNamespace(prepared=lane, primary_output_qualification=None, common_h_output=None,
        photo_frame_cross=None, photo_frame_output_attempt=None, global_common_size_recovery=None)
    return _request(lane, budget=IndependentPhaseCrossRunnerBudget(
        independent_phase_review_late_parent_byte_bound(parent),
        lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes))


def _replace_context_and_reprice(lane, portfolio, context):
    prepared = context.prepared(source_scan_geometry=lane.source_scan_geometry, template=lane.template_spec,
        base_cross_registration=lane.base_cross_registration, initial_cross_source_input=lane.initial_cross_source_input,
        photo_frame_registration_stage=lane.photo_frame_registration_stage)
    parent = SimpleNamespace(prepared=prepared, primary_output_qualification=None, common_h_output=None,
        photo_frame_cross=None, photo_frame_output_attempt=None, global_common_size_recovery=None)
    budget = replace(portfolio.cross_runner_budget,
        prior_peak_temporary_bytes=independent_phase_review_late_parent_byte_bound(parent))
    result = replace(portfolio, cross_runner_parent_context=context, cross_runner_budget=budget,
        cross_runner_plan=replace(portfolio.cross_runner_plan, budget=budget,
                                 registered_query_count=len(context.registered_queries)))
    return _read_common_proof(typed_read_model(result), IndependentPhaseReviewPortfolio)


def _replace_coverages(work, coverage):
    from x5crop.detection.photo_geometry.template_runtime_model import combined_measurement_peak
    return replace(work, coverage_receipts=coverage,
        measurement_query_count=len(coverage) + int(work.exterior_work is not None),
        completed_query_count=sum(item.complete for item in coverage) + int(work.exterior_work is not None),
        pixel_query_count=sum(item.pixel_query_count for item in coverage)
            + sum(0 if parent is None else parent.pixel_query_count for parent in
                  (work.exterior_work, work.native_continuity_work, work.sequence_connection_work)),
        peak_temporary_bytes=combined_measurement_peak(coverage, work.exterior_work,
            work.sequence_connection_work, work.coarse_native_association_work, work.native_continuity_work,
            work.source_width_chain_retained_bytes, work.sequence_polarity_work,
            work.coherent_cross_role_work, work.projection_snapshot_work, work.aggregate_edge_work))


class IndependentCrossRunnerReviewContractTest(unittest.TestCase):
    def test_original_adaptive_material_queries_rebuild_with_their_full_geometry(self):
        lane = _lane(registered=True, material=True)
        self.assertGreater(len(lane.measurement_sets), 7)
        portfolio = _paid_portfolio(lane)
        self.assertIsNotNone(portfolio.cross_runner_parent_context)
        validate_independent_phase_runner_source(_ordinary_parents(lane, portfolio), portfolio,
                                                **_source_arguments(lane))

    def test_array_floor_uses_exact_clipping_and_does_not_charge_optional_prefix_cache(self):
        import numpy as np
        from x5crop.domain import FiniteInterval
        from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
        from x5crop.detection.photo_geometry.registered_transition_measurement import (
            measure_trace, trace_storage_bytes, trace_measurement_array_lower_bound,
        )
        values = np.arange(80, dtype=np.uint8)
        for interval in (FiniteInterval(0, 0), FiniteInterval(0, 79), FiniteInterval(75, 79),
                         FiniteInterval(10.2, 30.8)):
            stored, scratch = trace_measurement_array_lower_bound(80, interval, 1.0, spec)
            for broad in (False, True):
                for cache in (0, 100000):
                    measured = measure_trace(values, interval, 1.0, spec,
                        include_broad_material=broad, prefix_cache_capacity_bytes=cache)
                    with self.subTest(interval=interval, broad=broad, cache=cache):
                        self.assertLessEqual(stored, trace_storage_bytes(measured))
                        self.assertLessEqual(scratch, measured.temporary_bytes)

    def test_real_failed_and_partial_window_keep_the_precomputed_baseline_floor(self):
        import numpy as np
        from tools.tests.photo_geometry_support import make_native_test_field
        from tools.regression.independent_phase_runner_validation import _validate_query_coverage
        from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
        from x5crop.detection.photo_geometry.registered_measurement import (
            _measure_query, _premeasure_registered_windows, registered_baseline_query_groups,
        )
        from x5crop.detection.photo_geometry.registered_transition_measurement import trace_measurement_array_lower_bound
        field = make_native_test_field(np.zeros((322, 2320), dtype=np.uint8), 'horizontal')
        queries = tuple(item.query for item in _registered_parent().measurement_sets)
        for baseline, windows in registered_baseline_query_groups(queries[2:]):
            premeasured, retained, peak = _premeasure_registered_windows(field, baseline, windows, spec,
                capture_peak_sources=False, prefix_cache_budget_bytes=0)
            query = windows[0]
            length = field.source_extent.width if baseline.boundary_axis == BoundaryAxis.X else field.source_extent.height
            floor = total = 0
            for interval in baseline.search_intervals_px:
                stored, scratch = trace_measurement_array_lower_bound(length, interval,
                    baseline.boundary_axis_scale_px_per_mm.maximum, spec)
                total += stored
                floor = max(floor, total + scratch)
            self.assertLessEqual(floor, peak)
            trace_extent = field.source_extent.height if query.boundary_axis == BoundaryAxis.X else field.source_extent.width
            for completed in (0, 1):
                # A real out-of-authority trace fails in the original catch,
                # after the complete valid baseline has already been paid.
                traces = query.trace_positions_px[:completed] + tuple(
                    trace_extent + index for index in range(len(query.trace_positions_px) - completed))
                failed_query = replace(query, trace_positions_px=traces)
                result = _measure_query(field, failed_query, spec, premeasured=premeasured[query.query_id],
                    retained_temporary_bytes=retained, premeasurement_peak_bytes=peak)
                self.assertFalse(result.coverage.complete)
                self.assertEqual(result.coverage.completed_trace_count, completed)
                _validate_query_coverage(failed_query, result.coverage, field.source_extent, floor)
                with self.assertRaisesRegex(ValueError, 'array lower bound'):
                    _validate_query_coverage(failed_query,
                        replace(result.coverage, peak_temporary_bytes=result.coverage.retained_bytes),
                        field.source_extent, floor)

    def test_ordinary_coverage_cannot_be_deleted_zeroed_reordered_or_repriced(self):
        lane = _lane(registered=True)
        portfolio = _paid_portfolio(lane)
        ordinary = _ordinary_parents(lane, portfolio)
        arguments = _source_arguments(lane)
        validate_independent_phase_runner_source(ordinary, portfolio, **arguments)
        context = portfolio.cross_runner_parent_context
        original = context.measurement_work.coverage_receipts
        mutations = {
            'missing': (),
            'reordered': (original[1], original[0], *original[2:]),
            'registered': (replace(original[0], registered_coordinate_count=1,
                completed_coordinate_count=1, pixel_query_count=1), *original[1:]),
            'completed': (*original[:2], replace(original[2], completed_coordinate_count=0,
                completed_trace_count=1, pixel_query_count=0, complete=False), *original[3:]),
            'pixel': (replace(original[0], pixel_query_count=1), *original[1:]),
            'block': (replace(original[0], streaming_block_count=999), *original[1:]),
            'low_peak': (replace(original[0], peak_temporary_bytes=original[0].retained_bytes), *original[1:]),
            'zero': tuple(replace(item, registered_trace_count=0, registered_coordinate_count=0,
                completed_trace_count=0, completed_coordinate_count=0, pixel_query_count=0,
                native_broad_pixel_query_count=0,
                native_texture_query_count=0, native_texture_completed_count=0,
                native_texture_pixel_query_count=0, native_texture_bound_exceeded=False, complete=True)
                for item in original),
        }
        for name, coverage in mutations.items():
            changed = replace(context, measurement_work=_replace_coverages(context.measurement_work, coverage))
            forged = _replace_context_and_reprice(lane, portfolio, changed)
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate_independent_phase_runner_source(ordinary, forged, **arguments)
        changed = replace(context, registered_queries=(context.registered_queries[1], context.registered_queries[0],
                                                       *context.registered_queries[2:]))
        with self.assertRaisesRegex(ValueError, 'registered query order'):
            validate_independent_phase_runner_source(ordinary,
                _replace_context_and_reprice(lane, portfolio, changed), **arguments)
        for field in ('registration_provenance_ids', 'search_intervals_px'):
            query = context.registered_queries[2]
            changed_query = (replace(query, registration_provenance_ids=('photo-edge-corridor:99',
                                *query.registration_provenance_ids[1:])) if field == 'registration_provenance_ids'
                else replace(query, search_intervals_px=tuple(replace(interval, maximum=interval.maximum+1)
                    for interval in query.search_intervals_px)))
            changed = replace(context, registered_queries=(*context.registered_queries[:2], changed_query,
                                                           *context.registered_queries[3:]))
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_independent_phase_runner_source(ordinary,
                    _replace_context_and_reprice(lane, portfolio, changed), **arguments)

    def test_ordinary_membership_cannot_be_removed_from_a_repriced_late_context(self):
        from tools.tests.test_cross_registration_stages_contract import _deferred_with_membership_parent
        from x5crop.detection.photo_geometry.template_registration import register_cross_membership
        from x5crop.detection.photo_geometry.template_current_output import InitialCrossSourceInput
        from x5crop.domain import PositiveInterval
        lane = _lane(registered=True)
        measurement, deferred = _deferred_with_membership_parent()
        with source_identity_scope():
            registered = register_cross_membership(deferred, top_measurement=measurement,
                bottom_measurement=measurement, width_axis=BoundaryAxis.Y, height_axis=BoundaryAxis.X,
                height_scale_px_per_mm=PositiveInterval.exact(10.0), lane_reference_trace_px=55.0)
        for name, value in (
                ('base_cross_registration', registered), ('cross_registration_work', registered.work_receipt),
                ('top_cross_bindings', registered.top_bindings), ('bottom_cross_bindings', registered.bottom_bindings),
                ('raw_cross_observations', registered.observations),
                ('cross_boundary_family_resolutions', registered.family_resolutions),
                ('initial_cross_source_input', InitialCrossSourceInput(lane.source_scan_geometry)),
                ('initial_cross_source_input_work_bound', 704)):
            object.__setattr__(lane, name, value)
        portfolio = _paid_portfolio(lane)
        ordinary = _ordinary_parents(lane, portfolio)
        arguments = _source_arguments(lane)
        validate_independent_phase_runner_source(ordinary, portfolio, **arguments)
        context = portfolio.cross_runner_parent_context
        forged = _replace_context_and_reprice(lane, portfolio, replace(context,
            cross_registration_work=replace(context.cross_registration_work, membership=None)))
        work = registered.work_receipt
        membership_bytes = (work.membership_cache_peak_temporary_bytes
                            + sum(scope.retained_bytes for scope in work.membership.scopes))
        self.assertGreater(membership_bytes, 0)
        self.assertEqual(portfolio.cross_runner_budget.prior_peak_temporary_bytes
            - forged.cross_runner_budget.prior_peak_temporary_bytes, membership_bytes)
        with self.assertRaisesRegex(ValueError, 'base Cross work parent'):
            validate_independent_phase_runner_source(ordinary, forged, **arguments)

    def test_ordinary_cross_work_keeps_all_base_and_local_owner_counts(self):
        lane = _lane(registered=True, material=True)
        portfolio = _paid_portfolio(lane)
        ordinary = _ordinary_parents(lane, portfolio)
        arguments = _source_arguments(lane)
        context = portfolio.cross_runner_parent_context
        work = context.cross_registration_work
        changes = {
            'fit_attempt_count': work.fit_attempt_count + 1,
            'raw_observation_count': work.raw_observation_count - 1,
            'local_fragment_count': work.local_fragment_count + 1,
            'family_compatibility_evaluation_count': work.family_compatibility_evaluation_count + 1,
            'constrained_fit_attempt_count': work.constrained_fit_attempt_count + 1,
            'local_refinement_scope_count': work.local_refinement_scope_count + 1,
            'native_position_projection_count': 0,
            'native_position_projection_vertex_count': 0,
            'coherent_role_work': None,
        }
        for field, value in changes.items():
            changed = replace(context, cross_registration_work=replace(work, **{field: value}))
            forged = _replace_context_and_reprice(lane, portfolio, changed)
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_independent_phase_runner_source(ordinary, forged, **arguments)

    def test_zero_qualified_photo_attempt_remains_bound_to_the_existing_current_context(self):
        from tools.regression.independent_phase_runner_validation import _validate_cross_registration_parent
        from x5crop.detection.photo_geometry.template_registration import (
            apply_native_photo_domain_support, membership_projection_coverage, project_cross_solver_bindings,
            local_cross_refinements_closed,
        )
        from x5crop.detection.photo_geometry.template_output_qualification import (
            PhaseMemberCrossContext, PhaseMemberCrossInput, PhaseMemberCrossCompetition,
        )
        lane = _lane(registered=True, material=True)
        portfolio = _paid_portfolio(lane)
        context = portfolio.cross_runner_parent_context
        base = lane.base_cross_registration
        base = replace(base, top_bindings=tuple(replace(item, role_authorized=False) for item in base.top_bindings),
            bottom_bindings=tuple(replace(item, role_authorized=False) for item in base.bottom_bindings))
        diagnostic = lane.phase_competition._native_phase_retention.diagnostics[0]
        measurements = {item.query.purpose: item for item in lane.measurement_sets}
        # The native role edges have no joint region. The real photo owner
        # still executes a complete metadata attempt and retains qualified=0.
        registered = apply_native_photo_domain_support(base, fit=diagnostic.fit,
            direct=diagnostic.projection.input_direct_role_authority, sequence_edges=context.phase_observations,
            top_measurement=measurements[QueryPurpose.TOP_CORRIDOR],
            bottom_measurement=measurements[QueryPurpose.BOTTOM_CORRIDOR],
            source_extent=WorkspaceExtent(2320, 322), width_axis=BoundaryAxis.X,
            maximum_assessments=lane.measurement_plan.cross_bounds.max_compatible_pairs,
            maximum_temporary_bytes=lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes)
        self.assertIsNotNone(registered.photo_domain_support_work)
        self.assertEqual(registered.photo_domain_support_work.qualified_observation_count, 0)
        context = replace(context, cross_registration_work=registered.work_receipt,
            top_cross_bindings=registered.top_bindings, bottom_cross_bindings=registered.bottom_bindings)
        top = project_cross_solver_bindings(context.top_cross_bindings)
        bottom = project_cross_solver_bindings(context.bottom_cross_bindings)
        membership = context.cross_registration_work.membership
        prepared = _registered_parent(True)
        inputs, cross = prepared.cross_input, prepared.cross_competition
        parent = PhaseMemberCrossContext(prepared.source_scan_geometry,
            prepared.initial_cross_source_input.source_geometry,
            PhaseMemberCrossInput(inputs.template, inputs.fixed_height_px, inputs.canonical_fixed_height_px,
                                  inputs.longitudinal_support_domain_groups_px),
            PhaseMemberCrossCompetition(cross.status, cross.best, cross.runner_up, cross.receipt,
                                       cross.failure_kind, cross.aperture_aspect_ratio_authority),
            None if membership is None else membership.state,
            () if membership is None else tuple(item.state for item in membership.scopes),
            membership_projection_coverage(membership, context.raw_cross_observations, (*top, *bottom)) is not None,
            local_cross_refinements_closed(context.cross_registration_work),
            tuple(item.observation_id for item in top), tuple(item.observation_id for item in bottom),
            tuple(item.observation_id for item in context.raw_cross_observations),
            registered.photo_domain_support_work)
        qualification = SimpleNamespace(evidence=SimpleNamespace(cross_context=parent))
        ordinary = _ordinary_parents(lane, portfolio)
        _validate_cross_registration_parent(ordinary, context, base, qualification, read_proof=_read_common_proof)
        forged = replace(context,
            cross_registration_work=replace(context.cross_registration_work, photo_domain_support_work=None))
        with self.assertRaisesRegex(ValueError, 'qualified Cross registration parent'):
            _validate_cross_registration_parent(ordinary, forged, base, qualification, read_proof=_read_common_proof)

    def test_real_third_slot_output_failure_replays_for_original_and_runner(self):
        lane = _partial_output_failure_lane()
        portfolio = _request(lane)
        ordinary, arguments = _attempt_context(lane)
        self.assertEqual(len(portfolio.reviews), 2)
        for review in portfolio.reviews:
            self.assertEqual(review.failure.kind, IndependentPhaseReviewFailureKind.OUTPUT_UNAVAILABLE)
            self.assertEqual(review.work.output_evaluation_count, 3)
            self.assertEqual(review.work.output_count, 0)
            self.assertEqual(review.work.budget_evaluation_count, 0)
            self.assertGreater(review.work.peak_temporary_bytes, 0)
            _validate_independent_phase_attempt(ordinary, typed_read_model(review), **arguments)
            for field in ('count', 'detail'):
                changed = deepcopy(typed_read_model(review))
                if field == 'count':
                    changed['work']['output_evaluation_count'] = 2
                    from x5crop.detection.photo_geometry.template_phase_review import _review_peak_temporary_bound
                    changed['work']['peak_temporary_bytes'] = changed['work']['parent_cross_live_byte_bound'] + (
                        _review_peak_temporary_bound(cross_call_count=changed['work']['cross_call_count'],
                            cross_evaluated_fit_count=changed['work']['cross_evaluated_fit_count'],
                            placement_projection_count=1, output_evaluation_count=2))
                else:
                    changed['failure']['detail'] = 'another output failure'
                    changed['proposal']['failure']['detail'] = 'another output failure'
                with self.subTest(choice=review.cross_choice, field=field), self.assertRaises(ValueError):
                    _validate_independent_phase_attempt(ordinary, changed, **arguments)

    def test_output_failure_cannot_be_claimed_when_the_same_kernel_generates_all_slots(self):
        lane = _lane()
        ordinary, arguments = _attempt_context(lane)
        portfolio = _request(lane)
        for review in portfolio.reviews:
            failure = IndependentPhaseReviewFailure(IndependentPhaseReviewFailureKind.OUTPUT_UNAVAILABLE,
                                                    'invented output failure')
            forged = replace(review, failure=failure,
                proposal=_unavailable_proposal(lane.lane.domain.lane_id, review.placement, failure, None),
                work=replace(review.work, output_count=0, budget_evaluation_count=0, feature_evaluation_count=0))
            with self.assertRaisesRegex(ValueError, 'invented its output failure'):
                _validate_independent_phase_attempt(ordinary, typed_read_model(forged), **arguments)

    def test_repeated_original_scope_evaluations_keep_their_real_aggregate_receipt(self):
        from x5crop.detection.photo_geometry.template_phase import _aggregate_phase_work
        lane = _lane(registered=True)
        domain = PhaseSourceDomain(lane.lane.domain.lane_id, lane.lane.domain.work_box,
                                   WorkspaceExtent(2320, 322), BoundaryAxis.X)
        fit = lane.phase_competition._native_phase_retention.diagnostics[0].fit
        scope = review_scope(lane.template_spec, (review_member(fit, 0),), source_domain=domain)
        phase = projection_fixture.ProjectionInputReviewContractTests._lane_for_scope(scope).phase_competition
        repeated = _aggregate_phase_work(phase, phase.receipt, prior_phase=phase)
        self.assertEqual(repeated.competition_scopes, (scope,))
        self.assertEqual(repeated.competition_scope_evaluations, (scope.scope_id, scope.scope_id))
        self.assertGreater(repeated.receipt.candidate_direct_role_projection_evaluation_count,
                           scope.receipt.candidate_direct_role_projection_evaluation_count)
        object.__setattr__(lane, 'phase_competition', repeated)
        parent = SimpleNamespace(prepared=lane, primary_output_qualification=None, common_h_output=None,
            photo_frame_cross=None, photo_frame_output_attempt=None, global_common_size_recovery=None)
        portfolio = _request(lane, budget=IndependentPhaseCrossRunnerBudget(
            independent_phase_review_late_parent_byte_bound(parent),
            lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes))
        self.assertIsNotNone(portfolio.cross_runner_parent_context)
        ordinary = _ordinary_parents(lane, portfolio)
        arguments = dict(source_domain=domain, source_output_count=1,
                         expected_source_extent=WorkspaceExtent(2320, 322), read_proof=_read_common_proof,
                         measurement_plan=lane.measurement_plan)
        validate_independent_phase_runner_source(ordinary, portfolio, **arguments)
        forged = replace(portfolio, cross_runner_parent_context=replace(portfolio.cross_runner_parent_context,
            phase_scope_evaluations=(scope.scope_id,)))
        with self.assertRaisesRegex(ValueError, 'phase evaluation ledger'):
            validate_independent_phase_runner_source(ordinary, forged, **arguments)

    def test_real_runner_gold_label_has_its_own_tail_role_and_summary_bound(self):
        from tools.regression.gold_analysis import _retained_placement_gold_labels, _retained_placement_summary
        from tools.regression.placement_ranking import _examples
        portfolio = _request(_lane())
        runner = portfolio.reviews[-1]
        gold, lane = label_fixture._gold_fixture(label_fixture._source_review())
        output = typed_read_model(runner.proposal.output_footprints[0])
        polygon = output['envelope']['canonical_source_footprint']
        geometry = gold['confirmed_geometry']
        geometry['count'] = gold['count'] = 1
        gold['format_id'] = '135'
        geometry['frames'] = [{**geometry['frames'][0], 'frame_index': 1,
            'polygon_source_pixel_center_coordinates': polygon}]
        geometry['boundary_pool'] = [
            {'line_id': 'B001', 'review_basis': 'directly_visible', 'points_raw': [polygon[0], polygon[3]]},
            {'line_id': 'B002', 'review_basis': 'directly_visible', 'points_raw': [polygon[1], polygon[2]]},
        ]
        geometry['slots'] = [geometry['slots'][0]]
        geometry['coordinate_system']['canonical_extent'] = output['source_extent']
        lane['source_native_size_review'] = None
        lane['independent_phase_review'] = typed_read_model(portfolio)
        # Exercise the old ordering hazard: the real runner's phase kind is
        # native_endpoint but its diagnostic label follows projection-input.
        lane['independent_phase_review']['reviews'].insert(-1, {
            'kind': 'projection_input', 'cross_choice': 'best',
            'proposal': typed_read_model(retained_proposal_fixture('projection-input-fixture', generated=False)),
        })
        labels = _retained_placement_gold_labels(gold, lane)
        self.assertEqual([item['role'] for item in labels],
                         ['primary', 'native_endpoint', 'projection_input', 'independent_cross_runner'])
        self.assertEqual(labels[-1]['geometry_conformance'], 'safe')
        self.assertEqual(labels[-1]['output_footprints'], typed_read_model(runner.proposal.composition.windows))
        analysis = {**label_fixture._analysis(labels), 'count': 1}
        _retained_placement_summary((analysis,))
        self.assertIn('independent_cross_runner', {example.role for example in _examples((analysis,))})
        misplaced = labels[:-2] + labels[-1:] + labels[-2:-1]
        with self.assertRaisesRegex(ValueError, 'identities'):
            _retained_placement_summary(({**analysis, 'retained_placement_gold_labels': misplaced},))
        lane['independent_phase_review']['reviews'].append({
            'kind': 'native_endpoint', 'cross_choice': 'runner_up',
            'proposal': typed_read_model(retained_proposal_fixture('second-independent-runner', generated=False)),
        })
        repeated = _retained_placement_gold_labels(gold, lane)
        with self.assertRaisesRegex(ValueError, 'identities'):
            _retained_placement_summary(({**analysis, 'retained_placement_gold_labels': repeated},))

    def test_post_gate_request_is_mode_invariant_and_keeps_cross_calls_and_tiff_geometry(self):
        import numpy as np
        import tifffile
        from tools.regression import report_validation
        from x5crop.runtime.outcome import CompletedInput

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = mode_fixture._write_source(root)
            from x5crop.detection.photo_geometry import template_phase_review as owner
            real_builder = owner.build_independent_phase_review
            with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                       wraps=fit_template_cross) as calls, patch.object(
                    owner, 'build_independent_phase_review', wraps=real_builder) as builder:
                ordinary = mode_fixture._runtime_outcome(root, source=source, output_name='ordinary')
                ordinary_calls = calls.call_count
                development = mode_fixture._runtime_outcome(root, source=source, output_name='development',
                                                           development_detail=True)
                development_calls = calls.call_count - ordinary_calls
            for call in builder.call_args_list:
                self.assertEqual(call.kwargs['producer_stage'], IndependentPhaseReviewProducerStage.AFTER_GATE)
                self.assertTrue(call.kwargs['cross_runner_requested'])
            for outcome in (ordinary, development):
                self.assertIsInstance(outcome, CompletedInput)
            self.assertEqual(ordinary_calls, development_calls)
            independent = ordinary.result['photo_geometry']['lanes'][0]['independent_phase_review']
            self.assertTrue(independent['cross_runner_requested'])
            self.assertEqual(ordinary_calls,
                             sum(item['work']['cross_call_count'] for item in independent['reviews']))
            self.assertEqual(independent,
                             development.result['photo_geometry']['lanes'][0]['independent_phase_review'])
            for field in ('candidate_gate', 'decision'):
                self.assertEqual(development.result[field], ordinary.result[field], field)
            self.assertEqual(development.result['output']['finalization'], ordinary.result['output']['finalization'])
            self.assertEqual(len(development.artifacts.frame_outputs), len(ordinary.artifacts.frame_outputs))
            for actual, expected in zip(development.artifacts.frame_outputs, ordinary.artifacts.frame_outputs, strict=True):
                np.testing.assert_array_equal(tifffile.imread(actual), tifffile.imread(expected))
            if development.artifacts.review_copy is not None:
                np.testing.assert_array_equal(tifffile.imread(development.artifacts.review_copy),
                                              tifffile.imread(ordinary.artifacts.review_copy))
            report_validation.validate_current_report_record(ordinary.result)
            report_validation.validate_current_report_record(development.result)

    def test_original_thirty_and_source_thirty_five_reservations_prevent_extra_capture(self):
        lane = _lane()
        template = clipped_fixture._fit().template
        helper = retention_fixture.NativeRetentionContractTests()
        roles = ((0, 4), (0, 5), (1, 4), (1, 5))
        direct = helper._class_records(template)
        grid = tuple(helper._record(helper._grid_fit(record[0].fit), intrinsic_roles=indices)
                     for record, indices in zip(direct, roles, strict=True))
        failed = tuple(helper._record(record[0].fit, failed=True, intrinsic_roles=indices)
                       for record, indices in zip(direct, roles, strict=True))
        native = select_native_phase_retention((*direct, *grid, *failed))
        records = tuple(clipped_fixture._record(clipped_fixture._fit(indices, phase=phase))
                        for phase in (-50.0, 50.0) for indices in ((0,), (0, 1), (0, 1, 2)))
        clipped = select_source_clipped_phase_retention(records, source_domain=PhaseSourceDomain(
            'lane:0', Box(0, 0, 350, 322), WorkspaceExtent(350, 322), BoundaryAxis.X))
        object.__setattr__(lane, 'template_spec', template)
        object.__setattr__(lane, 'cross_input', replace(lane.cross_input, template=template))
        object.__setattr__(lane, 'phase_competition', replace(helper._phase_result(native.diagnostics[0].fit),
            _native_phase_retention=native, _source_clipped_phase_retention=clipped))
        with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                   wraps=fit_template_cross) as cross:
            portfolio = _request(lane)
        self.assertEqual(portfolio.original_review_count_bound, 30)
        self.assertEqual(len(native.diagnostics), 12)
        self.assertEqual(len(clipped.diagnostics), 6)
        self.assertEqual(portfolio.cross_runner_status, IndependentPhaseCrossRunnerStatus.CAPACITY_UNAVAILABLE)
        self.assertIsNone(portfolio.cross_runner_plan)
        self.assertIsNone(portfolio.cross_runner_parent_context)
        self.assertTrue(all(item.cross_choice == IndependentPhaseCrossChoice.BEST for item in portfolio.reviews))
        self.assertTrue(all(item.cross_runner_available is None for item in portfolio.reviews))
        self.assertEqual(cross.call_count, len(portfolio.reviews))
        self.assertEqual(retained_source_proposal_count(('primary', 'runner', 'cross', 'family'),
            independent_review_count=portfolio.original_review_count_bound, has_common_output=True), 35)

    def test_first_unbounded_parent_with_a_runner_is_chosen_in_original_order(self):
        lane = _lane(two_parents=True)
        competition = _competition(lane)
        single = replace(competition, runner_up=None)
        bound = replace(competition, best=None, runner_up=None, status=CrossFitStatus.BOUND_EXCEEDED,
            failure_kind=CrossFailureKind.EVALUATED_FIT_BOUND_EXCEEDED, retained_proposal_basis=None,
            fit_groups=(), conditional_fit_groups=(), support_pair_bindings=(), enclosing_support_fits=(),
            support_output_eligible=False)
        for first in (single, bound):
            with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                       side_effect=(first, competition)) as cross:
                portfolio = _request(lane)
            self.assertEqual(cross.call_count, 2)
            self.assertFalse(portfolio.reviews[0].cross_runner_available)
            self.assertEqual(portfolio.reviews[-1].parent_review_index, 1)
            self.assertEqual(portfolio.cross_runner_plan.parent_cross_receipt, portfolio.reviews[1].cross_receipt)

    def test_ordinary_source_budget_rebuilds_complete_original_parents(self):
        lane = _lane(registered=True)
        parent = SimpleNamespace(prepared=lane, primary_output_qualification=None, common_h_output=None,
            photo_frame_cross=None, photo_frame_output_attempt=None, global_common_size_recovery=None)
        prior = independent_phase_review_late_parent_byte_bound(parent)
        budget = IndependentPhaseCrossRunnerBudget(prior, lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes)
        portfolio = _request(lane, budget=budget)
        ordinary = _ordinary_parents(lane, portfolio)
        arguments = dict(source_domain=PhaseSourceDomain(lane.lane.domain.lane_id, lane.lane.domain.work_box,
            WorkspaceExtent(2320, 322), BoundaryAxis.X), source_output_count=1,
            expected_source_extent=WorkspaceExtent(2320, 322), read_proof=_read_common_proof,
            measurement_plan=lane.measurement_plan)
        validate_independent_phase_runner_source(ordinary, portfolio, **arguments)
        for field in ('prior_peak_temporary_bytes', 'maximum_temporary_bytes'):
            changed_budget = replace(budget, **{field: getattr(budget, field)+1})
            forged = replace(portfolio, cross_runner_budget=changed_budget,
                cross_runner_plan=replace(portfolio.cross_runner_plan, budget=changed_budget))
            ordinary['peak_temporary_bytes'] = changed_budget.prior_peak_temporary_bytes + forged.peak_temporary_bytes
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'source allowance or late prefix'):
                validate_independent_phase_runner_source(ordinary, forged, **arguments)
        changed = deepcopy(typed_read_model(portfolio))
        changed['cross_runner_parent_context']['cross_competition']['reason'] = 'other original Cross'
        forged = _read_common_proof(changed, IndependentPhaseReviewPortfolio)
        with self.assertRaisesRegex(ValueError, 'ordinary Cross or phase parent'):
            validate_independent_phase_runner_source(ordinary, forged, **arguments)

    def test_development_binds_all_late_context_fields_to_prepared(self):
        lane = _lane()
        portfolio = _request(lane)
        context = {
            'phase_competition': typed_read_model(lane.phase_competition),
            'phase_input': typed_read_model(lane.phase_input),
            'measurement_work': typed_read_model(lane.measurement_work),
            'cross_registration_work': typed_read_model(lane.cross_registration_work),
            'cross_competition': typed_read_model(lane.cross_competition),
            'observations': {
                'registered_top_bottom_bindings': typed_read_model((*lane.top_cross_bindings, *lane.bottom_cross_bindings)),
                'raw_top_bottom_lines': typed_read_model(lane.raw_cross_observations),
                'cross_boundary_family_resolutions': typed_read_model(lane.cross_boundary_family_resolutions),
            },
            'search': {'coarse_strip_support': typed_read_model(lane.coarse_support)},
            'lane_id': lane.lane.domain.lane_id,
        }
        measurement = {'queries': [{'query': typed_read_model(item.query)} for item in lane.measurement_sets]}
        validate_independent_phase_runner_context(context, portfolio, measurement=measurement)
        changed = deepcopy(context)
        changed['cross_competition']['reason'] = 'another complete original context'
        with self.assertRaisesRegex(ValueError, 'Prepared parent context'):
            validate_independent_phase_runner_context(changed, portfolio, measurement=measurement)

    def test_source_preflight_boundary_refuses_before_compose_and_retains_paid_metadata(self):
        lane = _lane(two_parents=True)
        allowed = _request(lane)
        maximum = lane.measurement_plan.pixel_bounds.max_peak_temporary_bytes
        own = allowed.cross_runner_plan.own_peak_temporary_byte_bound
        for delta, admitted in ((0, True), (1, False)):
            budget = IndependentPhaseCrossRunnerBudget(maximum-own+delta, maximum)
            with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                       wraps=fit_template_cross) as cross, patch(
                    'x5crop.detection.photo_geometry.template_phase_review.compose_format_placement',
                    wraps=compose_format_placement) as compose:
                result = _request(lane, budget=budget)
            self.assertEqual(cross.call_count, 2)
            self.assertEqual(result.cross_runner_plan.admitted, admitted)
            self.assertEqual(compose.call_count, 3 if admitted else 2)
            self.assertEqual(len(result.reviews), 3 if admitted else 2)
            self.assertEqual(result.cross_runner_plan.parent_review_index, 0)
            self.assertEqual(result.cross_runner_work.source_budget_evaluation_count, 1)
            self.assertEqual(result.cross_runner_work.late_parent_reference_count, 13)
            self.assertEqual(result.cross_runner_work.registered_query_reference_count, len(lane.measurement_sets))
            self.assertGreater(result.cross_runner_work.peak_temporary_bytes, 0)
            self.assertIsNotNone(result.cross_runner_parent_context)
            self.assertEqual(_read_common_proof(typed_read_model(result), IndependentPhaseReviewPortfolio), result)
            if not admitted:
                self.assertEqual(result.cross_runner_status,
                                 IndependentPhaseCrossRunnerStatus.SOURCE_CAPACITY_UNAVAILABLE)
                self.assertEqual(result.reviews[0].proposal, allowed.reviews[0].proposal)

    def test_same_call_runner_preserves_original_prefix_and_owns_its_outputs(self):
        with source_identity_scope():
            lane = _lane(two_parents=True)
            original = build_independent_phase_review(lane)
        with source_identity_scope():
            lane = _lane(two_parents=True)
            with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                       wraps=fit_template_cross) as cross:
                portfolio = _request(lane)
        self.assertEqual(cross.call_count, len(original.reviews))
        self.assertEqual(portfolio.reviews[:-1][0].phase_diagnostic, original.reviews[0].phase_diagnostic)
        self.assertEqual(portfolio.native_phase_retention, original.native_phase_retention)
        self.assertEqual(portfolio.intrinsic_refits, original.intrinsic_refits)
        self.assertEqual(portfolio.projection_input_retention, original.projection_input_retention)
        for before, after in zip(original.reviews, portfolio.reviews[:-1], strict=True):
            for field in ('phase_diagnostic', 'cross_input', 'cross_best', 'cross_status',
                          'cross_failure_kind', 'cross_receipt', 'work'):
                self.assertEqual(getattr(after, field), getattr(before, field), field)
            self.assertEqual(after.placement.placement_id, before.placement.placement_id)
            self.assertEqual(tuple(output.mandatory_source_footprint for output in after.proposal.output_footprints),
                             tuple(output.mandatory_source_footprint for output in before.proposal.output_footprints))
        runner = portfolio.reviews[-1]
        parent = portfolio.reviews[runner.parent_review_index]
        self.assertEqual(runner.parent_review_index, 0)
        self.assertEqual(runner.cross_choice, IndependentPhaseCrossChoice.RUNNER_UP)
        self.assertIs(runner.cross_best, parent.cross_best)
        self.assertIs(runner.cross_input, parent.cross_input)
        self.assertIs(runner.source_scan_geometry, parent.source_scan_geometry)
        self.assertIs(runner.phase_diagnostic, parent.phase_diagnostic)
        self.assertNotEqual(runner.cross_runner, runner.cross_best)
        self.assertEqual(runner.placement.cross_fit, runner.cross_runner)
        self.assertEqual(runner.work.cross_call_count, 0)
        self.assertEqual(runner.work.cross_evaluated_fit_count, 0)
        self.assertEqual(runner.work.compose_call_count, 1)
        self.assertEqual(runner.work.placement_projection_count, 1)
        self.assertEqual(runner.work.output_count, lane.output_slot_count)
        self.assertEqual(runner.work.budget_evaluation_count, lane.output_slot_count)
        self.assertEqual(runner.scope, 'review_only')
        self.assertEqual(runner.cross_status, CrossFitStatus.UNRESOLVED)
        self.assertEqual(portfolio.cross_runner_status, IndependentPhaseCrossRunnerStatus.RETAINED)
        self.assertGreater(portfolio.peak_temporary_bytes, original.peak_temporary_bytes)

    def test_first_parent_runner_failure_keeps_fees_and_never_retries_a_later_parent(self):
        lane = _lane(two_parents=True)
        competition = _competition(lane)
        def compose(**kwargs):
            if kwargs['cross_fit'] is competition.runner_up:
                raise ValueError('bounded synthetic runner compose failure')
            return compose_format_placement(**kwargs)
        with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                   return_value=competition) as cross, patch(
                'x5crop.detection.photo_geometry.template_phase_review.compose_format_placement',
                side_effect=compose) as placement:
            portfolio = _request(lane)
        self.assertEqual(cross.call_count, 2)
        self.assertEqual(placement.call_count, 3)
        self.assertEqual(len(portfolio.reviews), 3)
        runner = portfolio.reviews[-1]
        self.assertEqual(runner.parent_review_index, 0)
        self.assertEqual(runner.failure.kind.value, 'compose_unavailable')
        self.assertEqual(runner.work.compose_call_count, 1)
        self.assertEqual(runner.work.placement_projection_count, 0)
        self.assertEqual(runner.work.cross_call_count, 0)
        self.assertGreater(runner.work.parent_cross_live_byte_bound, 0)
        self.assertGreater(runner.work.peak_temporary_bytes, 0)
        self.assertEqual(portfolio.intrinsic_refits, ())

    def test_failed_original_best_can_still_own_the_first_runner(self):
        lane = _lane()
        competition = _competition(lane)
        def compose(**kwargs):
            if kwargs['cross_fit'] is competition.best:
                raise ValueError('bounded synthetic original compose failure')
            return compose_format_placement(**kwargs)
        with patch('x5crop.detection.photo_geometry.template_phase_review.fit_template_cross',
                   return_value=competition), patch(
                'x5crop.detection.photo_geometry.template_phase_review.compose_format_placement', side_effect=compose):
            portfolio = _request(lane)
        self.assertIsNone(portfolio.reviews[0].placement)
        self.assertIsNotNone(portfolio.reviews[-1].placement)
        self.assertEqual(portfolio.reviews[-1].parent_review_index, 0)
        self.assertEqual(len(portfolio.intrinsic_refits), 1)

    def test_early_producer_preserves_exact_old_output_and_never_captures(self):
        lane = _lane()
        original = build_independent_phase_review(lane)
        early = build_independent_phase_review(lane,
            producer_stage=IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY,
            cross_runner_requested=False)
        self.assertEqual(early.reviews, original.reviews)
        self.assertEqual(early.peak_temporary_bytes, original.peak_temporary_bytes)
        self.assertEqual(early.cross_runner_status, IndependentPhaseCrossRunnerStatus.NOT_REQUESTED)
        with self.assertRaises(ValueError):
            build_independent_phase_review(lane,
                producer_stage=IndependentPhaseReviewProducerStage.BEFORE_GLOBAL_SIZE_RECOVERY,
                cross_runner_requested=True)
        _validate_independent_phase_producer_stage({'global_common_size_recovery': {}}, early)
        for report in ({'global_common_size_recovery': None},):
            with self.assertRaisesRegex(ValueError, 'producer stage'):
                _validate_independent_phase_producer_stage(report, early)

    def test_parent_selection_context_and_work_cannot_be_forged_or_detached(self):
        portfolio = _request(_lane(two_parents=True))
        raw = typed_read_model(portfolio)
        self.assertEqual(_read_common_proof(deepcopy(raw), IndependentPhaseReviewPortfolio), portfolio)
        mutations = {
            'parent_index': lambda value: value['reviews'][-1].update(parent_review_index=1),
            'parent_missing': lambda value: value['reviews'].pop(0),
            'parent_source': lambda value: value['reviews'][-1]['source_scan_geometry'].update(geometry_id='foreign-source'),
            'parent_input': lambda value: value['reviews'][-1]['cross_input'].update(maximum_evaluated_fits=1),
            'best_as_runner': lambda value: value['reviews'][-1].update(cross_choice='best'),
            'lost_runner': lambda value: value['reviews'][-1].update(cross_runner=None),
            'extra_cross': lambda value: value['reviews'][-1]['work'].update(cross_call_count=1),
            'free_compose': lambda value: value['reviews'][-1]['work'].update(compose_call_count=0),
            'free_budget': lambda value: value['reviews'][-1]['work'].update(budget_evaluation_count=0),
            'free_cross_lifetime': lambda value: value['reviews'][-1]['work'].update(parent_cross_live_byte_bound=0),
            'free_peak': lambda value: value['reviews'][-1]['work'].update(peak_temporary_bytes=0),
            'invented_peak': lambda value: value['reviews'][-1]['work'].update(peak_temporary_bytes=123456789),
            'lost_complete_parent': lambda value: value.update(cross_runner_parent_context=None),
            'wrong_refit_observation_count': lambda value: value['cross_runner_plan'].update(refit_input_observation_count=999),
            'wrong_refit_band_count': lambda value: value['cross_runner_plan'].update(refit_input_band_count=999),
            'wrong_plan_slots': lambda value: value['cross_runner_plan'].update(output_slot_count=2),
            'wrong_complete_role_vector': lambda value: value['reviews'][0]['phase_diagnostic']['fit']['role_bindings'].pop(),
            'free_preflight': lambda value: value['cross_runner_work'].update(source_budget_evaluation_count=0),
        }
        for name, mutate in mutations.items():
            changed = deepcopy(raw)
            mutate(changed)
            with self.subTest(name=name), self.assertRaises(ValueError):
                _read_common_proof(changed, IndependentPhaseReviewPortfolio)

    def test_development_runner_uses_one_full_parent_cross_replay(self):
        lane = _lane()
        portfolio = _request(lane)
        context = {'lane_id': lane.lane.domain.lane_id,
            'phase_competition': typed_read_model(lane.phase_competition),
            'cross_input': typed_read_model(lane.cross_input)}
        with patch('tools.regression.report_validation.fit_template_cross', wraps=fit_template_cross) as cross:
            replay = _validate_independent_phase_attempt_context(context, typed_read_model(portfolio.reviews[0]))
            _validate_independent_phase_attempt_context(context, typed_read_model(portfolio.reviews[-1]),
                                                       parent_cross_replay=replay)
        self.assertEqual(cross.call_count, 1)
        with self.assertRaisesRegex(ValueError, 'parent Cross replay'):
            _validate_independent_phase_attempt_context(context, typed_read_model(portfolio.reviews[-1]))
        other = replace(replay, runner_up=replay.best)
        with self.assertRaisesRegex(ValueError, 'not reproducible'):
            _validate_independent_phase_attempt_context(context, typed_read_model(portfolio.reviews[-1]),
                                                       parent_cross_replay=other)

    def test_ordinary_runner_replays_own_geometry_and_budgets_without_a_cross_call(self):
        lane = _lane()
        portfolio = _request(lane)
        runner = portfolio.reviews[-1]
        ordinary = {
            'lane_id': lane.lane.domain.lane_id, 'template_id': lane.template_spec.template_id,
            'source_scan_geometry': typed_read_model(lane.source_scan_geometry),
            'placement_proposal': {'placement_id': None}, 'alternative_placement_proposals': [],
            'selected_placement_id': None, 'runner_up_placement_id': None,
            'cross_runner_proposal_placement_id': None, 'conditional_proposal_placement_id': None,
            'common_h_output': None,
        }
        arguments = dict(expected_source_extent=WorkspaceExtent(2320, 322),
            matched_holder=SimpleNamespace(axis_scales=lane.lane.scan_canvas.axis_scales))
        with patch('tools.regression.report_validation.fit_template_cross',
                   side_effect=AssertionError('ordinary Review called Cross')):
            _validate_independent_phase_attempt(ordinary, typed_read_model(runner), **arguments)
        raw = typed_read_model(runner)
        raw['work']['extreme_evaluation_count'] += 1
        with self.assertRaisesRegex(ValueError, 'projection work'):
            _validate_independent_phase_attempt(ordinary, raw, **arguments)
        raw = typed_read_model(runner)
        raw['proposal']['direct_use_budget_assessments'] = typed_read_model(
            portfolio.reviews[0].proposal.direct_use_budget_assessments)
        with self.assertRaises(ValueError):
            _validate_independent_phase_attempt(ordinary, raw, **arguments)
