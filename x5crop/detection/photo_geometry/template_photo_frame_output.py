"""Materialize complete native photo sets through the existing output owner."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval
from ...run_local_identity import run_local_id
from ..gate_checks import DetectionFailureFact, GateGap, failure_fact
from .template_aspect_ratio import reconcile_direct_aperture_height
from .template_common_output import (
    CommonHOutput,CommonHOutputAuthority,CommonHOutputWork,photo_frame_output_storage_bounds,
    common_member_center_authority,
)
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossFit
from .template_direct_role_authority import DirectRoleAuthorityBasis
from .template_feasible_geometry import (
    FrameSequenceProjection, project_format_placement, support_connections_share_feasible_direction,
)
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_output import (
    SUPPORT_DEPARTURE_CACHE_BYTES, _output_footprint_from_template_placement, common_h_output_footprint,
)
from .native_support_connections import NativeSupportConnectionEvidence, remaining_exterior_value_visits
from .native_frame_contact_stage import NativeFrameContactStage
from .template_photo_frame_height import (
    frame_partial_role_aperture_authority,native_photo_frame_height_calibration,
    native_photo_frame_height_measurement_bounds,
    native_photo_frame_partial_projection_bounds,
)
from .template_photo_frame_collection import photo_frame_interpretation_scope, resolved_frame_dividers
from .template_phase_model import best_placement_lattice_authority
from .template_placement import compose_format_placement
from .template_photo_frame_output_size import (
    native_photo_frame_output_size_assessment, native_photo_frame_output_size_bounds, native_photo_frame_output_size_work,
)


def _retain_support_parents(placements, unavailable_parents):
    if not unavailable_parents:
        return tuple(placements)
    retained = []
    for placement in placements:
        original = placement.native_support_connections
        connections = tuple(c for c in original if c.observation_id not in unavailable_parents)
        retained.append(replace(placement, native_support_connections=connections)
                        if len(connections) != len(original) else placement)
    return tuple(retained)


def _refine_support_parents(placements, frame_ordinals, *, extend_existing):
    """Use a complete anchored refinement only with every original consumer."""
    proposed, unavailable = [], set()
    for placement, ordinal in zip(placements, frame_ordinals, strict=True):
        previous = {c.observation_id: c for c in placement.native_support_connections}
        candidates = tuple(c for c in placement.native_support_protections
                           if c.exterior_included == extend_existing
                           and (c.observation_id in previous) == extend_existing)
        if candidates:
            frame = placement.frames[ordinal-1]
            start, end = frame.start.full_position_interval_px, frame.end.full_position_interval_px
            span = FiniteInterval(min(start.minimum, end.minimum), max(start.maximum, end.maximum))
            unavailable.update(c.observation_id for c in candidates if not c.whole_span_is_covered(span))
        proposed.append(candidates)

    def with_refinements(placement, candidates):
        if not candidates:
            return placement
        by_id = {c.observation_id: c for c in (*placement.native_support_connections, *candidates)}
        return replace(placement, native_support_connections=tuple(by_id[b.observation_id]
            for b in placement.cross_fit.direct_bindings if b.observation_id in by_id))

    conflicts = set()
    for placement, proposed_connections in zip(placements, proposed, strict=True):
        candidates = tuple(c for c in proposed_connections if c.observation_id not in unavailable)
        if not candidates or support_connections_share_feasible_direction(with_refinements(placement, candidates)):
            continue
        if len(candidates) == 1:
            conflicts.add(candidates[0].observation_id)
            continue
        individual = {c.observation_id for c in candidates
                      if not support_connections_share_feasible_direction(with_refinements(placement, (c,)))}
        conflicts.update(individual or (c.observation_id for c in candidates))
    conflicts.update(unavailable)
    return tuple(with_refinements(p, tuple(c for c in candidates if c.observation_id not in conflicts))
                 for p, candidates in zip(placements, proposed, strict=True))


def retain_compatible_frame_support(placements, frame_ordinals):
    """Use a measured continuation only where every consumer can use it."""
    partial_parents = set()
    for placement, ordinal in zip(placements, frame_ordinals, strict=True):
        if not placement.native_support_connections:
            continue
        frame = placement.frames[ordinal - 1]
        start = frame.start.full_position_interval_px
        end = frame.end.full_position_interval_px
        span = FiniteInterval(min(start.minimum, end.minimum), max(start.maximum, end.maximum))
        partial_parents.update(connection.observation_id for connection in placement.native_support_connections
                               if not connection.whole_span_is_covered(span))
    placements = _retain_support_parents(placements, partial_parents)

    conflicting_parents = set()
    for placement in placements:
        connections = placement.native_support_connections
        if not connections or support_connections_share_feasible_direction(placement):
            continue
        if len(connections) == 1:
            conflicting_parents.add(connections[0].observation_id)
            continue
        independent_conflicts = {
            connection.observation_id for connection in connections
            if not support_connections_share_feasible_direction(
                replace(placement, native_support_connections=(connection,))
            )
        }
        # A conflict found only in combination leaves both original parents
        # in use, across the complete collection.
        conflicting_parents.update(independent_conflicts or (
            connection.observation_id for connection in connections
        ))
    original = _retain_support_parents(placements, conflicting_parents)
    if not any(p.native_support_protections for p in original):
        return original
    refined = _refine_support_parents(original, frame_ordinals, extend_existing=True)
    return _refine_support_parents(refined, frame_ordinals, extend_existing=False)


@dataclass(frozen=True)
class PhotoFrameOutputPlan:
    member_count: int
    frame_count: int
    source_frame_count: int
    maximum_trace_count: int
    prior_peak_temporary_bytes: int
    maximum_temporary_bytes: int
    native_height_measurement_visit_bound: int = 0
    native_height_measurement_retained_byte_bound: int = 0
    native_partial_projection_visit_bound: int = 0
    native_partial_projection_retained_byte_bound: int = 0
    native_output_size_measurement_visit_bound: int = 0
    native_output_size_measurement_retained_byte_bound: int = 0
    support_connection_retained_byte_bound: int = 0
    support_connection_peak_temporary_byte_bound: int = 0
    exterior_cross_retained_byte_bound: int = 0
    exterior_cross_peak_temporary_byte_bound: int = 0
    support_departure_cache_byte_bound: int = 0

    def __post_init__(self):
        if (any(type(value) is not int or value<0 for value in vars(self).values())
                or not 1<=self.member_count<=MAX_CROSS_PAIRS or not 1<=self.frame_count<=self.member_count
                or self.source_frame_count<self.frame_count
                or self.maximum_temporary_bytes<=0
                or self.support_departure_cache_byte_bound not in (0, SUPPORT_DEPARTURE_CACHE_BYTES)
                or bool(self.native_height_measurement_visit_bound) != bool(self.native_height_measurement_retained_byte_bound)
                or bool(self.native_partial_projection_visit_bound) != bool(self.native_partial_projection_retained_byte_bound)
                or bool(self.native_output_size_measurement_visit_bound) != bool(self.native_output_size_measurement_retained_byte_bound)
                or self.source_frame_count != self.frame_count and (
                    self.native_height_measurement_visit_bound or self.native_output_size_measurement_visit_bound)):
            raise ValueError('Frame output plan lost its complete member universe or source memory limit')

    @property
    def member_storage_bound(self):
        return photo_frame_output_storage_bounds(self.member_count,self.frame_count,self.maximum_trace_count,
            self.native_height_measurement_retained_byte_bound,self.native_partial_projection_retained_byte_bound,
            self.native_output_size_measurement_retained_byte_bound)[0]

    @property
    def retained_byte_bound(self):
        return photo_frame_output_storage_bounds(self.member_count,self.frame_count,self.maximum_trace_count,
            self.native_height_measurement_retained_byte_bound,self.native_partial_projection_retained_byte_bound,
            self.native_output_size_measurement_retained_byte_bound)[1]

    @property
    def peak_temporary_byte_bound(self):
        return max(self.support_connection_peak_temporary_byte_bound, self.exterior_cross_peak_temporary_byte_bound,
            self.prior_peak_temporary_bytes+self.retained_byte_bound+self.member_storage_bound
                +self.support_connection_retained_byte_bound+self.support_departure_cache_byte_bound)

    @property
    def admitted(self):
        return self.peak_temporary_byte_bound<=self.maximum_temporary_bytes


@dataclass(frozen=True)
class PhotoFrameOutputAttempt:
    plan: PhotoFrameOutputPlan
    height_measurement_started: bool
    common_output: CommonHOutput | None
    authority: CommonHOutputAuthority | None
    failure: DetectionFailureFact | None
    composition_attempt_count: int = 0
    partial_role_evaluation_count: int = 0
    output_size_measurement_started: bool = False
    support_connection_evidence: NativeSupportConnectionEvidence | None = None
    partial_contact_stage: NativeFrameContactStage | None = None

    def __post_init__(self):
        if (not isinstance(self.plan,PhotoFrameOutputPlan) or type(self.height_measurement_started) is not bool
                or (self.common_output is None)!=(self.authority is None)
                or self.failure is not None and not isinstance(self.failure,DetectionFailureFact)
                or type(self.composition_attempt_count) is not int or not 0<=self.composition_attempt_count<=self.plan.member_count
                or type(self.partial_role_evaluation_count) is not int or self.partial_role_evaluation_count<0
                or self.common_output is None and self.failure is None
                or self.height_measurement_started != (self.plan.admitted and bool(self.plan.native_height_measurement_visit_bound))
                or type(self.output_size_measurement_started) is not bool
                or self.output_size_measurement_started != (self.plan.admitted and bool(self.plan.native_output_size_measurement_visit_bound))
                or not self.plan.admitted and (self.height_measurement_started or self.output_size_measurement_started
                                               or self.common_output is not None)):
            raise ValueError('Frame output attempt exposed an unadmitted or incomplete prefix')
        support = self.support_connection_evidence
        partial = self.partial_contact_stage
        if (support is not None and not isinstance(support, NativeSupportConnectionEvidence)
                or partial is not None and not isinstance(partial, NativeFrameContactStage)
                or self.plan.support_connection_retained_byte_bound != ((0 if support is None else support.work.retained_bytes)
                    + (0 if partial is None else partial.retained_bytes))
                or self.plan.support_connection_peak_temporary_byte_bound != max(
                    0 if support is None else support.source_peak_temporary_byte_bound,
                    0 if partial is None else partial.source_peak_bytes)):
            raise ValueError('Frame output attempt dropped its source-owned connection lifetime')
        common=self.common_output
        exterior = None if common is None else common.exterior_cross_stage
        if (self.plan.exterior_cross_retained_byte_bound != (0 if exterior is None else exterior.retained_byte_bound)
                or self.plan.exterior_cross_peak_temporary_byte_bound !=
                    (0 if exterior is None else exterior.source_peak_byte_bound)):
            raise ValueError('Frame output attempt dropped its exterior measurement lifetime')
        if common is not None and (common.photo_frame_cross is None
                or len(common.placements)!=self.plan.member_count
                or common.output_slot_count!=self.plan.frame_count
                or common.work.retained_byte_bound!=self.plan.retained_byte_bound
                or common.work.peak_temporary_byte_bound!=self.plan.peak_temporary_byte_bound
                or self.composition_attempt_count!=len(common.placements)
                or common.work.partial_role_evaluation_count!=self.partial_role_evaluation_count
                or common.work.native_height_measurement_visit_bound != (
                    self.plan.native_height_measurement_visit_bound if self.height_measurement_started else 0)
                or common.work.native_height_measurement_retained_byte_bound != (
                    self.plan.native_height_measurement_retained_byte_bound if self.height_measurement_started else 0)
                or common.work.native_partial_projection_visit_bound != self.plan.native_partial_projection_visit_bound
                or common.work.native_partial_projection_retained_byte_bound != self.plan.native_partial_projection_retained_byte_bound
                or common.work.native_output_size_measurement_visit_bound != self.plan.native_output_size_measurement_visit_bound
                or common.work.native_output_size_measurement_retained_byte_bound != self.plan.native_output_size_measurement_retained_byte_bound
                or common.work.support_connection_retained_byte_bound != self.plan.support_connection_retained_byte_bound
                or common.work.support_connection_peak_temporary_byte_bound != self.plan.support_connection_peak_temporary_byte_bound
                or common.work.support_departure_cache_byte_bound != self.plan.support_departure_cache_byte_bound
                or self.authority.placement_id!=common.placement_id or self.authority.failure!=self.failure):
            raise ValueError('Frame output attempt changed its planned complete output or authority')
        if common is not None:
            batch = common.photo_frame_cross
            enclosing=any(assessment.enclosing_member_indices for assessment in batch.assessments)
            possible = (not enclosing and self.plan.source_frame_count == self.plan.frame_count and (
                common.native_photo_height_calibration is not None
                or not common.source_scan_geometry.height_state.observation_ids))
            bounds = (native_photo_frame_height_measurement_bounds(batch.frame_scopes,batch.frozen_member_fits)
                      if possible else (0,0))
            if (self.height_measurement_started != possible or bounds != (
                    self.plan.native_height_measurement_visit_bound,
                    self.plan.native_height_measurement_retained_byte_bound)):
                raise ValueError('Frame output attempt changed native H admission for its actual whole-source count')
            size_possible=(enclosing and self.plan.source_frame_count==self.plan.frame_count
                           and not common.source_scan_geometry.height_state.observation_ids)
            size_bounds=native_photo_frame_output_size_bounds(batch) if size_possible else (0,0)
            if self.output_size_measurement_started!=size_possible or size_bounds!=(
                    self.plan.native_output_size_measurement_visit_bound,
                    self.plan.native_output_size_measurement_retained_byte_bound):
                raise ValueError('Frame output attempt changed independent output-size admission')
            if native_photo_frame_partial_projection_bounds(batch.frame_scopes,batch.frozen_member_fits) != (
                    self.plan.native_partial_projection_visit_bound,
                    self.plan.native_partial_projection_retained_byte_bound):
                raise ValueError('Frame output attempt changed its complete partial-role projection plan')


def build_photo_frame_common_output(batch,*,phase,source_geometry,lane,layout,
        width_authority_px,height_authority_px,outer_placement,source_output_count,
        conditional_context=None,numeric_work=None,remaining_temporary_bytes=None,original_frames=None,
        support_connection_evidence=None, exterior_source_id=None, exterior_observe=None, exterior_value_visit_bound=0,
        exterior_prior_retained_bytes=0, partial_contact_stage=None, native_stock_partition=None,
        terminal_stock_protections=(), contact_separator_reads=(), divider_ordinals=None):
    """One fixed source size; complete separate uncertainty sets for every slot."""
    if not batch.complete:
        raise ValueError('Frame common output requires the entire independent Cross batch')
    if (exterior_source_id is None)!=(exterior_observe is None):
        raise ValueError('exterior support must keep its source and observer')
    if support_connection_evidence is not None:
        from .template_photo_frame_collection import PhotoFrameInterpretationScope
        if (not isinstance(support_connection_evidence, NativeSupportConnectionEvidence)
                or conditional_context is not None
                or batch.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
                or support_connection_evidence.source_extent != batch.frame_scopes[0].domain.source_extent):
            raise ValueError('Frame connection evidence borrowed a historical interpretation or source')
    if partial_contact_stage is not None and (
            not isinstance(partial_contact_stage, NativeFrameContactStage) or conditional_context is not None
            or partial_contact_stage.source_extent != batch.frame_scopes[0].domain.source_extent
            or exterior_source_id is not None and (partial_contact_stage.source_id != exterior_source_id
                or partial_contact_stage.budget.maximum_value_visits != exterior_value_visit_bound
                or partial_contact_stage.budget.prior_retained_byte_bound != exterior_prior_retained_bytes)):
        raise ValueError('Frame partial contact evidence borrowed another source or output reserve')
    partial_contacts = () if partial_contact_stage is None else partial_contact_stage.proof_contacts
    contact_retained = 0 if partial_contact_stage is None else partial_contact_stage.retained_bytes
    contact_peak = 0 if partial_contact_stage is None else partial_contact_stage.source_peak_bytes
    if conditional_context is None:
        interpretation_scope = photo_frame_interpretation_scope(phase)
        if numeric_work is not None or remaining_temporary_bytes is not None or original_frames is not None:
            raise ValueError('conditional output work has no independent member context')
    else:
        from .template_phase_native_output import ConditionalNativeFrameContext
        from .template_member_numeric_work import MemberNumericWork
        from .template_photo_frame_collection import PhotoFrameInterpretationScope
        if (not isinstance(conditional_context, ConditionalNativeFrameContext)
                or not conditional_context.matches_phase(phase)
                or conditional_context.measurement_scopes != batch.frame_scopes
                or not isinstance(numeric_work, MemberNumericWork)
                or type(remaining_temporary_bytes) is not int or remaining_temporary_bytes < 0):
            raise ValueError('conditional output lost its own native input and remaining budget')
        interpretation_scope = PhotoFrameInterpretationScope.CONDITIONAL_MEMBER
    if (batch.interpretation_scope != interpretation_scope
            or any(not scope.domain.matches_sequence(phase.best) for scope in batch.frame_scopes)):
        raise ValueError('Frame common output changed its original interpretation scope')
    frozen=tuple(fit for members in batch.frozen_member_fits for fit in members)
    enclosing=any(assessment.enclosing_member_indices for assessment in batch.assessments)
    whole_source=(source_output_count==batch.budget.frame_count and not source_geometry.height_state.observation_ids)
    height_possible=whole_source and not enclosing
    size_possible=whole_source and enclosing
    height_bounds=(native_photo_frame_height_measurement_bounds(batch.frame_scopes,batch.frozen_member_fits)
                   if height_possible else (0,0))
    partial_bounds=native_photo_frame_partial_projection_bounds(batch.frame_scopes,batch.frozen_member_fits)
    size_bounds, donor_visits = native_photo_frame_output_size_work(batch) if size_possible else ((0,0),0)
    maximum_bytes = batch.budget.maximum_temporary_bytes
    if remaining_temporary_bytes is not None:
        maximum_bytes = min(maximum_bytes, remaining_temporary_bytes)
    plan=PhotoFrameOutputPlan(len(frozen),phase.template.count,source_output_count,
        max((len(binding.effective_trace_coordinates_px) for fit in frozen for binding in fit.direct_bindings),default=0),
        batch.work.peak_temporary_byte_bound,maximum_bytes,*height_bounds,*partial_bounds,*size_bounds,
        contact_retained + (0 if support_connection_evidence is None else support_connection_evidence.work.retained_bytes),
        max(contact_peak, 0 if support_connection_evidence is None else
            support_connection_evidence.source_peak_temporary_byte_bound))
    if not plan.admitted:
        return PhotoFrameOutputAttempt(plan,False,None,None,failure_fact(GateGap.PRODUCER_BOUND_EXCEEDED,
            detail='complete native photo output exceeds the existing source memory allowance'),
            support_connection_evidence=support_connection_evidence, partial_contact_stage=partial_contact_stage)
    if enclosing:
        cached_plan = replace(plan, support_departure_cache_byte_bound=SUPPORT_DEPARTURE_CACHE_BYTES)
        if (cached_plan.admitted
                and (numeric_work is None or numeric_work.maximum_temporary_bytes is None
                     or cached_plan.peak_temporary_byte_bound <= numeric_work.maximum_temporary_bytes)):
            plan = cached_plan
    if numeric_work is not None:
        from .template_photo_frame_output_work import (
            photo_frame_compose_work_bound,photo_frame_projection_work_bound,native_photo_output_work_bound,
            common_photo_output_work_bound,completed_photo_output_work_bound,
        )
        size_charge = donor_visits if original_frames is not None else size_bounds[0]
        numeric_work.charge(height_bounds[0]+partial_bounds[0]+size_charge, 'materialization')
        numeric_work.reserve_temporary_bytes(plan.peak_temporary_byte_bound)
    failure=None
    height_started=height_possible
    try:
        # A single lane's donor set cannot resize a multi-lane source. Its
        # local observations may still use the already shared source size.
        calibration=(native_photo_frame_height_calibration(source_geometry,batch.frame_scopes,batch.frozen_member_fits)
                     if height_possible else None)
        size_proof,size_pair_count=(native_photo_frame_output_size_assessment(source_geometry,batch)
                                   if size_possible else (None,0))
    except ValueError as error:
        return PhotoFrameOutputAttempt(plan,height_started,None,None,
            failure_fact(GateGap.CROSS_AUTHORITY_UNAVAILABLE,detail=str(error)),
            output_size_measurement_started=size_possible, support_connection_evidence=support_connection_evidence,
            partial_contact_stage=partial_contact_stage)
    geometry=source_geometry if calibration is None else calibration.source_geometry
    placements=[];frame_indices=[];group_indices=[[],[]];enclosing_indices=[];member_ordinals=[]
    aspects=[];domains=[];membership=[]
    partial_count=composition_count=0
    direct=phase.direct_role_binding_authority
    lattice = (conditional_context.member_lattice(phase) if original_frames is not None
               else best_placement_lattice_authority(phase))
    try:
        for assessment in batch.assessments:
            scope=assessment.registration.scope
            indices=[]
            offset=len(placements)
            for fit in assessment.member_fits:
                if (not isinstance(fit,CrossFit) or fit.measurement_scope_id!=scope.scope_id
                        and not (fit.boundary_use==OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                                 and fit.measurement_scope_id is None)):
                    raise ValueError('Frame output member borrowed another scope')
                composition_count+=1
                if numeric_work is not None:
                    numeric_work.charge(photo_frame_compose_work_bound(phase,fit), 'materialization')
                    numeric_work.composition_count += 1
                identity=(scope.scope_id,geometry.geometry_id,fit)
                placement_identity=(run_local_id('photo-frame-member-placement',*identity)
                    if conditional_context is None else run_local_id('phase-member-native-placement',
                        conditional_context.member_scope_id,conditional_context.record_ordinal,*identity))
                placements.append(compose_format_placement(lane_id=lane.domain.lane_id,
                    frame_spec=geometry.frame_spec,source_scan_geometry=geometry,
                    sequence_fit=phase.best,global_lattice_authority=lattice,cross_fit=fit,
                    width_axis=scope.domain.width_axis,height_axis=assessment.cross_input.boundary_axis,
                    width_authority_px=width_authority_px,height_authority_px=height_authority_px,
                    photo_frame_measurement_scope=scope if fit.measurement_scope_id is not None else None,
                    native_support_connections=(() if support_connection_evidence is None else
                        support_connection_evidence.constraints_for_fit(fit)),
                    terminal_stock_protections=terminal_stock_protections,
                    placement_id=placement_identity))
                if support_connection_evidence is not None:
                    protections = support_connection_evidence.protections_for_fit(fit)
                    if protections:
                        placements[-1] = replace(placements[-1], native_support_protections=protections)
                if fit.boundary_use==OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR:
                    placements[-1]=replace(placements[-1],
                        enclosing_support_aperture_authority=common_member_center_authority(fit))
                member_ordinals.append(scope.domain.frame_ordinal)
                indices.append(len(placements)-1)
                first=2*(scope.domain.frame_ordinal-1)
                partial_count+=sum(first<=fact.role_index<first+2
                    and DirectRoleAuthorityBasis.PARTIAL_HEIGHT_SEPARATOR_PAIR in fact.bases for fact in direct.facts)
                authority=frame_partial_role_aperture_authority(phase.best,direct,scope,fit,calibration,partial_contacts)
                domains.append(authority)
                aspects.append(reconcile_direct_aperture_height(assessment.competition.aperture_aspect_ratio_authority,
                    fit.height_compatibility_px) if fit.direct_pair and fit.boundary_use==OutputBoundaryUse.APERTURE_PAIR
                    else assessment.competition.aperture_aspect_ratio_authority)
            frame_indices.append(tuple(indices))
            for view,local_indices in enumerate(assessment.group_member_indices):
                group_indices[view].extend(offset+index for index in local_indices)
            enclosing_indices.extend(offset+index for index in assessment.enclosing_member_indices)
            membership.extend(assessment.membership_coverage)
    except ValueError as error:
        return PhotoFrameOutputAttempt(plan,height_started,None,None,
            failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,detail=str(error)),composition_count,partial_count,
            output_size_measurement_started=size_possible, support_connection_evidence=support_connection_evidence,
            partial_contact_stage=partial_contact_stage)
    if not 1<=len(placements)<=MAX_CROSS_PAIRS:
        raise ValueError('Frame common output exceeds the existing complete-member bound')
    outputs=[];native=[];projections=[]
    projection_count=output_count=common_count=0
    exterior_stage = None
    if failure is None:
        try:
            placements = retain_compatible_frame_support(placements, member_ordinals)
            frame_sequence = FrameSequenceProjection(placements[0])
            scene_dividers = resolved_frame_dividers(batch, divider_ordinals)
            previous = ()
            if original_frames is not None:
                from .template_retained_frame_geometry import matching_frame_leaves, rebind_frame_leaf

                common_parent, width_ids = original_frames
                previous = matching_frame_leaves(common_parent, placements, frame_indices, width_ids,
                                                 lane, layout, numeric_work)
                if len(previous) != len(placements):
                    raise ValueError("conditional Frame geometry lacks a complete exact measurement parent")
            for placement,ordinal in zip(placements,member_ordinals,strict=True):
                projection_count+=1
                if numeric_work is not None:
                    numeric_work.charge(photo_frame_projection_work_bound(placement), 'materialization')
                    numeric_work.projection_count += 1
                projection=project_format_placement(placement, frame_sequence=frame_sequence,
                    divider_ordinals=scene_dividers)
                if numeric_work is not None:
                    numeric_work.projection_extreme_count += projection.extreme_evaluation_count
                projections.append(projection)
                output_count+=1
                if previous:
                    output = rebind_frame_leaf(previous[len(native)], placement, projection, numeric_work)
                    native.append(output)
                    numeric_work.output_count += 1
                    numeric_work.rebound_output_count += 1
                    continue
                if numeric_work is not None:
                    numeric_work.charge(native_photo_output_work_bound(placement,projection,ordinal), 'materialization')
                    numeric_work.output_count += 1
                native.append(_output_footprint_from_template_placement(placement,projection,lane=lane,
                    lane_ordinal=ordinal,layout=layout,
                    reuse_support_departures=bool(plan.support_departure_cache_byte_bound)))
            del frame_sequence
            for ordinal, indices in enumerate(frame_indices, 1):
                common_count+=1
                if numeric_work is not None:
                    numeric_work.charge(common_photo_output_work_bound(tuple(placements[index] for index in indices),
                        tuple(native[index] for index in indices)), 'materialization')
                    numeric_work.common_output_count += 1
                    numeric_work.budget_count += len(indices)
                group = tuple(placements[index] for index in indices)
                outputs.append(common_h_output_footprint(group,
                    tuple(native[index] for index in indices),projections=tuple(projections[index] for index in indices),
                    native_photo_output_size_proof=size_proof))
            if exterior_observe is not None:
                from .native_exterior_cross_support import collect_registered_exterior_support

                exterior_live_bytes = exterior_prior_retained_bytes + contact_retained + plan.retained_byte_bound + plan.member_storage_bound
                if partial_contact_stage is not None:
                    exterior_value_visit_bound -= partial_contact_stage.value_visit_bound
                exterior_value_visit_bound = remaining_exterior_value_visits(
                    exterior_value_visit_bound, support_connection_evidence, batch, projections, frame_indices)
                outputs, exterior_stage = collect_registered_exterior_support(
                    batch, placements, projections, frame_indices, outputs, size_proof=size_proof,
                    source_id=exterior_source_id, maximum_visits=exterior_value_visit_bound, maximum_bytes=maximum_bytes,
                    prior_live_bytes=exterior_live_bytes, observe=exterior_observe,
                    native_stock_partition=native_stock_partition, contact_separator_reads=contact_separator_reads,
                    divider_ordinals=divider_ordinals,
                )
            if exterior_stage is not None:
                plan = replace(plan, exterior_cross_retained_byte_bound=exterior_stage.retained_byte_bound,
                               exterior_cross_peak_temporary_byte_bound=exterior_stage.source_peak_byte_bound)
        except ValueError as error:
            failure=failure_fact(GateGap.OUTPUT_FOOTPRINT_UNAVAILABLE,detail=str(error))
            outputs=[]
    if numeric_work is not None:
        numeric_work.charge(completed_photo_output_work_bound(batch,phase), 'materialization')
    common=CommonHOutput(
        placement_id=run_local_id('photo-frame-common-output',tuple(placement.placement_id for placement in placements)),
        placements=tuple(placements),group_member_indices=(tuple(group_indices[0]),tuple(group_indices[1])),
        output_footprints=tuple(outputs),failure=failure,
        work=CommonHOutputWork(len(placements),0,projection_count,output_count,common_count,
            sum(len(indices) for indices in frame_indices[:common_count]),tuple(map(len,frame_indices)),
            plan.retained_byte_bound,plan.peak_temporary_byte_bound,
            0 if calibration is None else calibration.member_height_evaluation_count,partial_count,
            height_bounds[0] if height_started else 0,height_bounds[1] if height_started else 0,*partial_bounds,
            *size_bounds,size_pair_count,plan.support_connection_retained_byte_bound,
            plan.support_connection_peak_temporary_byte_bound,plan.support_departure_cache_byte_bound),
        frame_member_indices=tuple(frame_indices),photo_frame_cross=batch,
        native_photo_height_calibration=calibration,outer_placement=outer_placement,
        enclosing_member_indices=tuple(enclosing_indices),native_photo_output_size_proof=size_proof,
        exterior_cross_stage=exterior_stage)
    authority_failure=failure
    state=EvidenceState.UNAVAILABLE if failure is not None else EvidenceState.SUPPORTED
    if authority_failure is None and outer_placement is None:
        state=EvidenceState.UNAVAILABLE
        authority_failure=failure_fact(GateGap.CROSS_AUTHORITY_UNAVAILABLE,
            detail='native photo output has no unchanged independent long-axis outer assessment')
    if authority_failure is None and any(authority.blocks_cross_resolution for authority in aspects):
        state=EvidenceState.CONTRADICTED
        authority_failure=failure_fact(GateGap.APERTURE_ASPECT_RATIO_DIRECT_CONFLICT)
    unsupported=next((authority for authority in domains if authority is not None
                      and authority.state!=EvidenceState.SUPPORTED),None)
    if authority_failure is None and unsupported is not None:
        state=unsupported.state
        authority_failure=failure_fact(GateGap.DIRECT_ROLE_APERTURE_DOMAIN_CONFLICT
            if state==EvidenceState.CONTRADICTED else GateGap.DIRECT_ROLE_APERTURE_DOMAIN_UNAVAILABLE,
            detail=unsupported.reason)
    uses=tuple(placement.cross_fit.boundary_use for placement in placements)
    summary_use=OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR if enclosing else OutputBoundaryUse.APERTURE_PAIR
    authority=CommonHOutputAuthority(common.placement_id,tuple(placement.placement_id for placement in placements),
        tuple(membership),tuple(aspects),tuple(domains),(),summary_use,
        tuple(placement.enclosing_support_aperture_authority for placement in placements),state,authority_failure,
        tuple(scope.scope_id for scope in batch.frame_scopes),uses if enclosing else ())
    return PhotoFrameOutputAttempt(plan,height_started,common,authority,authority_failure,
        composition_count,partial_count,output_size_measurement_started=size_possible,
        support_connection_evidence=support_connection_evidence,partial_contact_stage=partial_contact_stage)
