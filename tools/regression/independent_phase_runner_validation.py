"""Rebuild a runner's source reservation from complete original typed parents."""

from dataclasses import replace
import math
from types import SimpleNamespace

from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput
from x5crop.detection.photo_geometry.template_model import TemplateSpec
from x5crop.detection.photo_geometry.template_measurement_plan_model import TemplateMeasurementPlan
from x5crop.detection.photo_geometry.template_registration import (
    RegisteredCrossEvidence, validate_cross_line_provenance, _native_position_projection_work,
)
from x5crop.detection.photo_geometry.template_runtime_model import independent_phase_review_late_parent_byte_bound
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from x5crop.detection.photo_geometry.coarse_strip_support import registered_coarse_support_queries
from x5crop.detection.photo_geometry.corridors import (
    build_top_bottom_search_corridors, build_sequence_anchor_discovery_domain, registered_lane_measurement_queries,
)
from x5crop.detection.photo_geometry.registered_measurement import registered_baseline_query_groups
from x5crop.detection.photo_geometry.registered_transition_measurement import trace_measurement_array_lower_bound

from .current_output_validation import read_current_output_records
from .photo_frame_report_validation import read_photo_frame_output_records, read_photo_frame_registration_stage


def validate_independent_phase_runner_source(lane, portfolio, *, source_domain,
                                           source_output_count, expected_source_extent, read_proof,
                                           measurement_plan=None):
    context = portfolio.cross_runner_parent_context
    if context is None:
        return
    if (source_domain is None or source_domain.source_extent != expected_source_extent
            or source_domain.lane_id != lane['lane_id']):
        raise ValueError('independent runner source budget lost its original lane domain')
    template = read_proof(lane['template_spec'], TemplateSpec)
    source = read_proof(lane['source_scan_geometry'], SourceScanGeometry)
    base = (None if lane['base_cross_registration'] is None else
            read_proof(lane['base_cross_registration'], RegisteredCrossEvidence))
    capture, qualification = read_current_output_records(lane, read_proof=read_proof)
    batch, attempt = read_photo_frame_output_records(lane,
        source_output_count=source_output_count, read_proof=read_proof)
    stage = read_photo_frame_registration_stage(lane, read_proof=read_proof)
    if context.measurement_work.photo_frame_cross_role_value_visit_bound != (
            0 if stage is None else stage.work.source_value_visit_bound):
        raise ValueError('independent runner changed its original Frame registration work parent')
    common = None if lane['common_h_output'] is None else read_proof(lane['common_h_output'], CommonHOutput)
    prepared = context.prepared(source_scan_geometry=source, template=template,
        base_cross_registration=base, initial_cross_source_input=capture, photo_frame_registration_stage=stage)
    original = SimpleNamespace(prepared=prepared, photo_frame_cross=batch, photo_frame_output_attempt=attempt,
        common_h_output=common, primary_output_qualification=qualification, global_common_size_recovery=None)
    prior = independent_phase_review_late_parent_byte_bound(original)
    from x5crop.detection.photo_geometry.template_measurement_plan_model import (
        MAXIMUM_PEAK_TEMPORARY_BYTES_PER_SOURCE_PIXEL, MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
    )
    box = source_domain.sampling_authority_box
    maximum = (box.width * box.height * MAXIMUM_PEAK_TEMPORARY_BYTES_PER_SOURCE_PIXEL
        + MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES)
    budget = portfolio.cross_runner_budget
    if (budget.prior_peak_temporary_bytes != prior or budget.maximum_temporary_bytes != maximum
            or prior + portfolio.peak_temporary_bytes > lane['peak_temporary_bytes']):
        raise ValueError('independent runner changed its complete original source allowance or late prefix')
    _validate_ordinary_parent_overlap(lane, portfolio, context, qualification)
    _validate_registered_measurement_parents(lane, context, measurement_plan, expected_source_extent)
    _validate_cross_registration_parent(lane, context, base, qualification, read_proof=read_proof)


def _validate_registered_measurement_parents(lane, context, plan, source_extent):
    if not isinstance(plan, TemplateMeasurementPlan) or plan.lane_id != lane['lane_id']:
        raise ValueError('independent runner lost its independently recompiled measurement plan')
    support = context.coarse_support
    if typed_read_model({'long_authority': support.long_axis.authority.value,
            'short_authority': support.short_axis.authority.value,
            'long_interval_px': support.long_axis.interval_px,
            'short_interval_px': support.short_axis.interval_px}) != lane['coarse_strip_support']:
        raise ValueError('independent runner changed its original coarse support parent')
    # These pure registration owners consume only the compiler's source/scale
    # facts. No pixel field, detector or synthetic SourceLaneEvidence is made.
    source = SimpleNamespace(domain=plan.lane_authority,
        scan_canvas=SimpleNamespace(axis_scales=plan.scale_authority))
    queries = context.registered_queries
    def single(purpose):
        values = tuple(query for query in queries if query.purpose == purpose)
        if len(values) != 1:
            raise ValueError('independent runner lost its full original registered query order')
        return values[0]
    top, bottom = single(QueryPurpose.TOP_CORRIDOR), single(QueryPurpose.BOTTOM_CORRIDOR)
    baseline = single(QueryPurpose.SEQUENCE_BASELINE)
    # Restore precisely the three identities generated by this registration.
    # Their original references, provenance and complete geometry stay intact.
    keys = (
        ('photo-edge-corridor', (plan.lane_id, plan.plan_identity, BoundaryRole.TOP.value),
            top.registration_provenance_ids[0]),
        ('photo-edge-corridor', (plan.lane_id, plan.plan_identity, BoundaryRole.BOTTOM.value),
            bottom.registration_provenance_ids[0]),
        ('sequence-anchor-domain', (plan.lane_id, plan.plan_identity),
            baseline.registration_provenance_ids[0]),
    )
    with source_identity_scope(registered_keys=keys):
        coarse = registered_coarse_support_queries(source, layout=plan.layout, measurement_plan=plan)
        corridors = build_top_bottom_search_corridors(source, layout=plan.layout,
            measurement_plan=plan, coarse_support=support)
        anchor = build_sequence_anchor_discovery_domain(source, layout=plan.layout,
            measurement_plan=plan, coarse_support=support)
        expected = coarse + registered_lane_measurement_queries(source, layout=plan.layout,
            top_corridor=corridors[0], bottom_corridor=corridors[1], anchor_domain=anchor,
            measurement_plan=plan, registration_start=len(coarse))
    coverage = context.measurement_work.coverage_receipts
    if queries != expected or tuple(item.query_id for item in coverage) != tuple(q.query_id for q in queries):
        raise ValueError('independent runner changed its full original registered query order or coverage')
    coherent = context.measurement_work.coherent_cross_role_work
    if coherent is not None and coherent.query_ids != (top.query_id, bottom.query_id):
        raise ValueError('independent runner changed its original coherent query references')
    window_ids = tuple(q.query_id for q in queries if q.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
    for scope in lane['phase_competition_scopes']:
        original = scope['input_context']
        if original is not None:
            identities = tuple(original['sequence_measurement_query_ids'])
            if tuple(identity for identity in window_ids if identity in identities) != identities:
                raise ValueError('independent runner changed its original phase query references')
    floors = {}
    for full, windows in registered_baseline_query_groups(queries[2:]):
        retained = peak = 0
        length = source_extent.width if full.boundary_axis == BoundaryAxis.X else source_extent.height
        for interval in full.search_intervals_px:
            stored, scratch = trace_measurement_array_lower_bound(length, interval,
                full.boundary_axis_scale_px_per_mm.maximum, PHOTO_BOUNDARY_MEASUREMENT_SPEC)
            retained += stored
            peak = max(peak, retained + scratch)
        # The complete lattice is premeasured outside the per-query catch;
        # even an unavailable/partial window still owes this original batch.
        for query in (full, *windows):
            floors[query.query_id] = peak
    for query, receipt in zip(queries, coverage, strict=True):
        _validate_query_coverage(query, receipt, source_extent, floors.get(query.query_id, 0))
    receipt = support.receipt
    first = coverage[:2]
    if (receipt.trace_position_count != sum(item.registered_trace_count for item in first)
            or receipt.coordinate_sample_count != sum(item.registered_coordinate_count for item in first)
            or receipt.pixel_query_count != sum(item.pixel_query_count for item in first)
            or receipt.peak_temporary_bytes != max(item.peak_temporary_bytes for item in first)):
        raise ValueError('independent runner changed its original coarse coverage work')


def _validate_query_coverage(query, receipt, source_extent, batch_floor):
    from x5crop.detection.photo_geometry.registered_measurement import native_broad_baseline_pixel_queries

    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    counts = tuple(max(0, math.floor(interval.maximum) - math.ceil(interval.minimum) + 1)
                   for interval in query.search_intervals_px)
    completed = receipt.completed_trace_count
    if (receipt.registered_trace_count != len(counts) or receipt.registered_coordinate_count != sum(counts)
            or completed > len(counts) or receipt.completed_coordinate_count != sum(counts[:completed])):
        raise ValueError('independent runner changed its registered or completed query coverage')
    coarse = query.purpose in (QueryPurpose.COARSE_STRIP_LONG, QueryPurpose.COARSE_STRIP_SHORT)
    baseline = query.purpose in (QueryPurpose.CROSS_BASELINE, QueryPurpose.SEQUENCE_BASELINE)
    if (coarse or baseline) and (not receipt.complete or completed != len(counts)):
        raise ValueError('independent runner changed its completed coarse or baseline query coverage')
    factor = (4 if query.purpose == QueryPurpose.COARSE_STRIP_SHORT else 1) if coarse else (
        2 * spec.local_measurement_work_radius_px(query.boundary_axis_scale_px_per_mm.maximum) + 2
        if baseline else 1)
    length = source_extent.width if query.boundary_axis == BoundaryAxis.X else source_extent.height
    native_broad_pixels = receipt.native_broad_pixel_query_count
    if native_broad_pixels not in (0, native_broad_baseline_pixel_queries(query, length)):
        raise ValueError('independent runner changed its native material trace work')
    pixels = (receipt.completed_coordinate_count * factor + receipt.native_texture_pixel_query_count
              + native_broad_pixels)
    # Coarse short reads gray + RGB, while its original block ledger belongs
    # to the gray aggregate pass (observe_coarse_strip_support preserves it).
    block_pixels = receipt.completed_coordinate_count if coarse else pixels
    blocks = (0 if block_pixels == 0 and not receipt.complete else
              max(1, math.ceil(max(1, block_pixels) / spec.maximum_streaming_block_pixels)))
    if receipt.pixel_query_count != pixels or receipt.streaming_block_count != blocks:
        raise ValueError('independent runner changed its original query pixel or block work')
    if coarse:
        batch_floor = (len(counts) + 1) * length  # uint8 stack + median profile
        if query.purpose == QueryPurpose.COARSE_STRIP_SHORT:
            retained = len(counts) * length
            for interval in query.search_intervals_px:
                stored, scratch = trace_measurement_array_lower_bound(length, interval,
                    query.boundary_axis_scale_px_per_mm.maximum, spec)
                retained += stored
                batch_floor = max(batch_floor, retained + scratch + 24 * length - 8)
    if receipt.peak_temporary_bytes < max(receipt.retained_bytes, batch_floor):
        raise ValueError('independent runner reported query work below its original array lower bound')


def _validate_cross_registration_parent(lane, context, base, qualification, *, read_proof):
    if base is None:
        raise ValueError('independent runner lost its original base Cross registration')
    work = context.cross_registration_work
    original = base.work_receipt
    if (work.membership != original.membership or work.coherent_role_work != original.coherent_role_work
            or context.cross_boundary_family_resolutions != base.family_resolutions
            or work.local_refinement_scopes[:len(base.local_refinement_scopes)] != base.local_refinement_scopes):
        raise ValueError('independent runner changed its original base Cross work parent')
    from x5crop.detection.photo_geometry.native_trace_continuity import (
        NativeTraceContinuityEvidence, apply_native_continuity,
    )
    continuity = lane.get('native_continuity')
    original = apply_native_continuity(base, None if continuity is None else
        read_proof(continuity, NativeTraceContinuityEvidence))
    scopes = work.local_refinement_scopes[len(base.local_refinement_scopes):]
    qualified = (None if qualification is None or qualification.evidence is None
                 else qualification.evidence.cross_context)
    if qualified is not None:
        from x5crop.detection.photo_geometry.lane_preparation import _shared_direction_from_coarse
        from x5crop.detection.photo_geometry.template_registration import (
            local_cross_refinement_anchors, local_cross_refinements_closed,
            membership_projection_coverage, project_cross_solver_bindings,
        )
        solver_top = project_cross_solver_bindings(context.top_cross_bindings)
        solver_bottom = project_cross_solver_bindings(context.bottom_cross_bindings)
        inputs = qualified.cross_input
        anchors = local_cross_refinement_anchors(original.top_bindings, original.bottom_bindings,
            inputs.fixed_height_px, inputs.longitudinal_support_domain_groups_px,
            stock_cross_traces=inputs.stock_cross_traces,
            source_direction=_shared_direction_from_coarse(context.coarse_support.shared_direction))
        membership = work.membership
        if (qualified.photo_domain_support_work != work.photo_domain_support_work
                or qualified.registration_observation_ids != tuple(item.observation_id
                    for item in context.raw_cross_observations)
                or qualified.solver_top_observation_ids != tuple(item.observation_id for item in solver_top)
                or qualified.solver_bottom_observation_ids != tuple(item.observation_id for item in solver_bottom)
                or qualified.membership_state != (None if membership is None else membership.state)
                or qualified.membership_scope_states != (() if membership is None else
                    tuple(scope.state for scope in membership.scopes))
                or qualified.membership_projection_complete != (membership_projection_coverage(membership,
                    context.raw_cross_observations, (*solver_top, *solver_bottom)) is not None)
                or qualified.local_refinements_closed != local_cross_refinements_closed(work)
                or tuple(scope.anchor for scope in scopes) != anchors):
            raise ValueError('independent runner changed its original qualified Cross registration parent')
    query_by_id = {query.query_id: query for query in context.registered_queries}
    coverage_by_id = {receipt.query_id: receipt for receipt in context.measurement_work.coverage_receipts}
    original_bindings = {item.observation_id: item for item in (*original.top_bindings, *original.bottom_bindings)}
    observations = {item.observation_id: item for item in base.observations}
    bindings = dict(original_bindings)
    for scope in scopes:
        query = query_by_id.get(scope.query_id)
        if (scope.anchor != original_bindings.get(scope.anchor.observation_id)
                or query is None
                or query.purpose != (QueryPurpose.BOTTOM_CORRIDOR if scope.anchor.role == BoundaryRole.TOP
                                     else QueryPurpose.TOP_CORRIDOR)
                or scope.query_complete != coverage_by_id[scope.query_id].complete
                or tuple(item.trace_coordinate_px for item in scope.trace_selections) != query.trace_positions_px):
            raise ValueError('independent runner changed its original local Cross scope inputs')
        if scope.can_register:
            from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
            observations.setdefault(scope.fitted_observation.observation_id, scope.fitted_observation)
            bindings.setdefault(scope.fitted_binding.observation_id,
                replace(scope.fitted_binding, evidence=CrossEvidence.TEMPLATE_LOCAL_REFINEMENT))
    expected_observations = (tuple(sorted(observations.values(), key=lambda item: str(item.observation_id)))
                             if scopes else base.observations)
    raw_ids = set(observations)
    actual_bindings = tuple(item for item in (*context.top_cross_bindings, *context.bottom_cross_bindings)
                            if item.observation_id in raw_ids)
    if (context.raw_cross_observations != expected_observations
            or len(actual_bindings) != len(bindings)
            or any(replace(item, photo_domain_support=None) != bindings.get(item.observation_id)
                   for item in actual_bindings)):
        raise ValueError('independent runner changed its original raw or local Cross registration')
    projections = tuple(_native_position_projection_work(scope.fitted_observation) for scope in scopes)
    expected = replace(original,
        top_bindings=tuple(item for item in actual_bindings if item.role == BoundaryRole.TOP),
        bottom_bindings=tuple(item for item in actual_bindings if item.role == BoundaryRole.BOTTOM),
        observations=expected_observations,
        fit_attempt_count=base.fit_attempt_count + sum(bool(scope.selected_transition_ids) for scope in scopes),
        local_refinement_scope_count=base.local_refinement_scope_count + len(scopes),
        local_refinement_scopes=work.local_refinement_scopes,
        native_position_projection_count=base.native_position_projection_count + sum(item[0] for item in projections),
        native_position_projection_vertex_count=(base.native_position_projection_vertex_count
            + sum(item[1] for item in projections)),
        photo_domain_support_work=work.photo_domain_support_work)
    if expected.work_receipt != work:
        raise ValueError('independent runner changed its complete original Cross registration work')
    photo = work.photo_domain_support_work
    if photo is not None:
        from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
        weak = tuple(item for item in bindings.values() if item.evidence == CrossEvidence.DIRECT
            and (not item.role_authorized or item.independent_support_region_count < 3))
        weak_ids = {item.observation_id for item in weak}
        raw = tuple(item for item in expected_observations if item.observation_id in weak_ids)
        edges = context.phase_observations
        side_queries = tuple(query for query in context.registered_queries
                             if query.purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR))
        transitions = sum(0 if coverage_by_id[query.query_id].native_texture_bound_exceeded else
                          coverage_by_id[query.query_id].native_texture_query_count for query in side_queries)
        if (photo.observation_count != len(weak) or photo.frame_count != lane['template_spec']['count']
                or photo.native_edge_count != len(edges)
                or photo.native_vertex_bound != sum(
                    (0 if edge.physical_line_region is None else len(edge.physical_line_region.vertices))
                    + (0 if edge.sequence_connection_constraint is None else
                       2 * len(edge.sequence_connection_constraint.trace_coordinates_px)) for edge in edges)
                or photo.transition_count != transitions
                or photo.transition_reference_count != sum(len(item.transition_ids) for item in raw)
                or photo.registered_trace_count != sum(len(query.trace_positions_px) for query in side_queries)
                or photo.cross_vertex_visit_bound != sum(len(item.transition_ids)
                    * (1 + (0 if item.physical_line_region is None else len(item.physical_line_region.vertices)))
                    for item in raw)):
            raise ValueError('independent runner changed its original photo-domain geometry work')


def _validate_ordinary_parent_overlap(lane, portfolio, context, qualification):
    work = context.measurement_work
    for name in ('coarse_native_association_work', 'native_continuity_work', 'sequence_connection_work',
                 'source_width_chain_retained_bytes', 'source_width_chain_value_visit_bound',
                 'sequence_polarity_work', 'coherent_cross_role_work', 'projection_snapshot_work',
                 'aggregate_edge_work', 'native_separator_core_work'):
        if typed_read_model(getattr(work, name)) != lane[name]:
            raise ValueError('independent runner changed its original ordinary measurement parent')
    exterior = lane['exterior_region_measurement']
    expected_exterior_work = None if exterior['availability'] == 'not_requested' else exterior['work']
    if typed_read_model(work.exterior_work) != expected_exterior_work:
        raise ValueError('independent runner changed its original exterior work parent')
    cross = context.cross_competition
    scopes = {scope['scope_id']: scope for scope in lane['phase_competition_scopes']}
    evaluations = context.phase_scope_evaluations
    if (set(evaluations) != set(scopes)
            or len(evaluations) != context.phase_receipt.phase_producer_scope_count
            or sum(len(scopes[identity]['members']) for identity in evaluations)
                != context.phase_receipt.phase_producer_record_count):
        raise ValueError('independent runner changed its original phase evaluation ledger')
    if (cross.template_id != lane['template_id'] or cross.status.value != lane['cross_status']
            or (None if cross.failure_kind is None else cross.failure_kind.value) != lane['cross_failure_kind']
            or cross.reason != lane['cross_failure_reason']
            or typed_read_model(cross.aperture_aspect_ratio_authority) != lane['aperture_aspect_ratio_authority']
            or context.phase_receipt.role_count != 2 * lane['template_spec']['count']
            or context.phase_receipt.candidate_direct_role_projection_evaluation_count != sum(
                scopes[identity]['receipt']['candidate_direct_role_projection_evaluation_count']
                for identity in evaluations)):
        raise ValueError('independent runner changed its original ordinary Cross or phase parent')
    if cross.best is not None and (
            typed_read_model(cross.best.longitudinal_projection_authority)
                != lane['cross_longitudinal_projection_authority']
            or cross.best.line_projection_basis.value != lane['cross_line_projection_basis']
            or cross.best.height_projection_basis.value != lane['cross_height_projection_basis']
            or [{'observation_id': str(binding.observation_id), 'role': binding.role.value,
                 'independent_support_region_count': binding.independent_support_region_count,
                 'photo_domain_support': typed_read_model(binding.photo_domain_support)}
                for binding in cross.best.direct_bindings] != lane['cross_direct_support_regions']):
        raise ValueError('independent runner changed its original ordinary Cross best')
    validate_cross_line_provenance(context.raw_cross_observations,
        (*context.top_cross_bindings, *context.bottom_cross_bindings))
    from x5crop.domain import EvidenceState
    from x5crop.detection.photo_geometry.template_direct_role_authority import DirectRoleAuthorityBasis
    phase_ids = {item.observation_id for item in context.phase_observations}
    phase_ids.update(identity for band in context.phase_separator_bands
                     for identity in (band.left_edge_observation_id, band.right_edge_observation_id))
    for review in portfolio.reviews:
        origin = getattr(review.phase_diagnostic, 'original_diagnostic', review.phase_diagnostic)
        if any(fact.state == EvidenceState.SUPPORTED
                and {DirectRoleAuthorityBasis.SOURCE_WIDE_EDGE, DirectRoleAuthorityBasis.AGGREGATE_UNION}
                    .intersection(fact.bases)
                and fact.observation_id not in phase_ids
                for fact in origin.projection.input_direct_role_authority.facts):
            raise ValueError('independent runner lost an original intrinsic phase source observation')
    if qualification is not None and qualification.evidence is not None:
        parent = qualification.evidence.cross_context.competition
        if any(getattr(parent, name) != getattr(cross, name) for name in (
                'status', 'best', 'runner_up', 'receipt', 'failure_kind', 'aperture_aspect_ratio_authority')):
            raise ValueError('independent runner changed its original qualified Cross competition')


def validate_independent_phase_runner_context(lane, portfolio, *, measurement):
    """Development must link every borrowed field back to the real Prepared."""
    context = portfolio.cross_runner_parent_context
    if context is None:
        return
    raw = typed_read_model(context)
    expected = {
        'measurement_work': lane['measurement_work'],
        'phase_receipt': lane['phase_competition']['receipt'],
        'cross_registration_work': lane['cross_registration_work'],
        'cross_competition': lane['cross_competition'],
        'top_cross_bindings': [binding for binding in lane['observations']['registered_top_bottom_bindings']
                               if binding['role'] == 'top'],
        'bottom_cross_bindings': [binding for binding in lane['observations']['registered_top_bottom_bindings']
                                  if binding['role'] == 'bottom'],
        'raw_cross_observations': lane['observations']['raw_top_bottom_lines'],
        'cross_boundary_family_resolutions': lane['observations']['cross_boundary_family_resolutions'],
        'phase_observations': lane['phase_input']['observations'],
        'phase_separator_bands': lane['phase_input']['separator_bands'],
        'phase_scope_evaluations': lane['phase_competition']['competition_scope_evaluations'],
        'registered_queries': [row['query'] for row in measurement['queries']
                               if row['query']['lane_id'] == lane['lane_id']],
        'coarse_support': lane['search']['coarse_strip_support'],
    }
    if raw != expected:
        raise ValueError('independent runner changed its complete original Prepared parent context')
