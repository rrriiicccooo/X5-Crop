"""Conditional native Frame output from exact same-source numeric facts.

Historical identities stay separate from the complete per-photo leaf sets.
The frozen measurement problem can be shared; each member keeps its own
native/W permissions and receives newly composed windows and budgets.
"""

from dataclasses import dataclass, field, fields, replace
from enum import Enum

from ...domain import EvidenceState
from ...run_local_identity import run_local_id
from .model import QueryPurpose
from .native_terminal_stock_protection import terminal_stock_protections
from .output_model import CommonOutputFootprint, OutputBoundaryUse
from .source_geometry import SourceScanGeometry
from .template_aspect_ratio_model import ApertureAspectRatioAuthority
from .template_common_output import CommonHOutputAuthority
from .template_cross_numeric_reuse import reuse_frame_cross_numbers
from .template_cross_model import CrossFitStatus
from .template_cross_numeric_work import frame_cross_input_work_bound, frame_cross_collection_work_bound
from .template_frame_width import SourceFrameWidthAuthority
from .template_member_numeric_work import (
    MemberNumericWork, MemberNumericWorkBoundExceeded, MemberNumericMemoryBoundExceeded,
    exact_frozen_value_equal, member_numeric_work_scope,
)
from .template_photo_frame_collection import PhotoFrameCrossCollection, PhotoFrameInterpretationScope
from .template_photo_frame_cross import photo_frame_cross_input
from .template_photo_frame_height import NativePhotoFrameHeightCalibration
from .template_photo_frame_measurement import PhotoFrameMeasurementScope
from .template_photo_frame_output_size import NativePhotoFrameOutputSizeProof
from .template_photo_frame_support import PhotoFrameDomain, native_photo_frame_domains
from .template_phase_model import PhaseFitStatus, best_placement_lattice_authority
from .template_placement import FormatPlacement, compose_format_placement


class NativePhaseOutputFailure(str, Enum):
    NATIVE_INPUTS_UNAVAILABLE = 'native_inputs_unavailable'
    MEASUREMENT_INPUT_MISMATCH = 'measurement_input_mismatch'
    NUMERIC_INPUT_MISMATCH = 'numeric_input_mismatch'
    WORK_BOUND_EXCEEDED = 'work_bound_exceeded'
    MEMORY_BOUND_EXCEEDED = 'memory_bound_exceeded'
    OUTPUT_UNAVAILABLE = 'output_unavailable'
    OUTPUT_BUDGET_UNAVAILABLE = 'output_budget_unavailable'


@dataclass(frozen=True)
class NativePhaseOutputWork:
    comparison_units: int = 0
    direction_units: int = 0
    materialization_units: int = 0
    direction_verification_count: int = 0
    numeric_reuse_count: int = 0
    numeric_memo_hit_count: int = 0
    composition_count: int = 0
    projection_count: int = 0
    projection_extreme_count: int = 0
    output_count: int = 0
    common_output_count: int = 0
    budget_count: int = 0
    retained_byte_bound: int = 0
    peak_temporary_bytes: int = 0
    rebound_output_count: int = 0

    @property
    def work_units(self):
        return self.comparison_units + self.direction_units + self.materialization_units

    def __post_init__(self):
        if (any(type(value) is not int or value < 0 for value in vars(self).values())
                or self.projection_count > self.composition_count
                or self.output_count > self.projection_count
                or self.rebound_output_count > self.output_count
                or self.numeric_memo_hit_count > self.numeric_reuse_count
                or self.retained_byte_bound > self.peak_temporary_bytes):
            raise ValueError('conditional native output lost its actual bounded work')


@dataclass(frozen=True)
class ConditionalNativeFrameContext:
    member_scope_id: str
    record_ordinal: int
    own_width_authority: SourceFrameWidthAuthority
    domains: tuple[PhotoFrameDomain, ...]
    measurement_scopes: tuple[PhotoFrameMeasurementScope, ...]

    def __post_init__(self):
        if (not self.member_scope_id or type(self.record_ordinal) is not int or self.record_ordinal < 0
                or not isinstance(self.own_width_authority, SourceFrameWidthAuthority)
                or not self.domains or len(self.domains) != len(self.measurement_scopes)
                or tuple(domain.frame_ordinal for domain in self.domains) != tuple(range(1, len(self.domains)+1))
                or any(not isinstance(domain, PhotoFrameDomain) for domain in self.domains)
                or any(not isinstance(scope, PhotoFrameMeasurementScope) for scope in self.measurement_scopes)
                or any(domain.source_width_authority is not None
                       and domain.source_width_authority != self.own_width_authority for domain in self.domains)):
            raise ValueError('conditional Frame context lost its independent complete native input')

    def member_lattice(self, phase):
        """The same independent fit check as for a single historical placement."""
        from .template_lattice_authority import global_lattice_authority_matches_fit

        lattice = getattr(phase, 'global_lattice_authority', None)
        if (lattice is not None and lattice.state == EvidenceState.SUPPORTED and self.matches_phase(phase)
                and phase.direct_role_binding_authority.state == EvidenceState.SUPPORTED
                and global_lattice_authority_matches_fit(lattice, phase.best)):
            return lattice
        return None

    def matches_phase(self, phase):
        if (phase.status != PhaseFitStatus.UNRESOLVED or phase.best is None
                or phase.direct_role_binding_authority is None):
            return False
        fit = phase.best
        facts = {fact.role_index: fact for fact in phase.direct_role_binding_authority.facts}
        for domain in self.domains:
            if not domain.matches_sequence(fit):
                return False
            for native in (domain.start, domain.end):
                if native is not None:
                    binding = fit.role_bindings[native.role_index]
                    if (binding is None or native.fact != facts.get(native.role_index)
                            or native.evidence_group_id != binding.evidence_group_id):
                        return False
        return (len(self.domains) == fit.template.count
            and self.own_width_authority.state == EvidenceState.SUPPORTED
            and self.own_width_authority.matches_placement(fit))


@dataclass(frozen=True)
class PhaseMemberNativeOutputProof:
    context: ConditionalNativeFrameContext | None
    parent_scope_ids: tuple[str, ...]
    parent_member_counts: tuple[int, ...]
    frame_cross_authorities: tuple[ApertureAspectRatioAuthority, ...]
    source_geometry: SourceScanGeometry | None
    placements: tuple[FormatPlacement, ...]
    frame_member_indices: tuple[tuple[int, ...], ...]
    output_footprints: tuple[CommonOutputFootprint, ...]
    authority: CommonHOutputAuthority | None
    native_height_calibration: NativePhotoFrameHeightCalibration | None
    native_output_size_proof: NativePhotoFrameOutputSizeProof | None
    failure_kind: NativePhaseOutputFailure | None
    detail: str | None
    work: NativePhaseOutputWork
    state: EvidenceState = field(init=False)

    def __post_init__(self):
        object.__setattr__(self,'state',EvidenceState.SUPPORTED if self.failure_kind is None else EvidenceState.UNAVAILABLE)
        if not isinstance(self.work, NativePhaseOutputWork):
            raise TypeError('conditional native output lost its work receipt')
        if self.context is not None and self.parent_scope_ids != tuple(
                scope.scope_id for scope in self.context.measurement_scopes):
            raise ValueError('conditional native output changed its frozen measurement references')
        if self.placements:
            context = self.context
            count = len(context.domains) if context is not None else 0
            if (context is None or self.source_geometry is None or self.authority is None
                    or len(self.frame_member_indices) != count
                    or len(self.parent_member_counts) != count or len(self.frame_cross_authorities) != count
                    or tuple(len(indices) for indices in self.frame_member_indices) != self.parent_member_counts
                    or tuple(index for indices in self.frame_member_indices for index in indices)
                       != tuple(range(len(self.placements)))
                    or len({item.placement_id for item in self.placements}) != len(self.placements)
                    or self.authority.member_placement_ids != tuple(item.placement_id for item in self.placements)
                    or any(item.source_scan_geometry != self.source_geometry for item in self.placements)):
                raise ValueError('conditional native output omitted a complete photo leaf set')
            for ordinal, indices in enumerate(self.frame_member_indices, 1):
                if any(self.placements[index].cross_fit.measurement_scope_id
                       != self.parent_scope_ids[ordinal-1]
                       and not (self.placements[index].cross_fit.measurement_scope_id is None
                                and self.placements[index].cross_fit.boundary_use
                                    == OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR)
                       for index in indices):
                    raise ValueError('conditional native output borrowed another photo measurement')
            if self.output_footprints:
                if (self.work.rebound_output_count not in (0, len(self.placements))
                        or len(self.output_footprints) != count
                        or tuple(output.lane_ordinal for output in self.output_footprints) != tuple(range(1, count+1))
                        or any(tuple(member.envelope.placement_id for member in output.members)
                               != tuple(self.placements[index].placement_id for index in indices)
                               for output, indices in zip(self.output_footprints, self.frame_member_indices, strict=True))):
                    raise ValueError('conditional native output changed its complete slot/leaf mapping')
            if self.native_height_calibration is not None and (
                    self.native_height_calibration.source_geometry != self.source_geometry
                    or self.native_height_calibration.frame_scopes != context.measurement_scopes):
                raise ValueError('conditional native output borrowed another H calibration')
            if self.native_output_size_proof is not None and (
                    self.native_output_size_proof.physical_source_geometry != self.source_geometry):
                raise ValueError('conditional native output borrowed another output-size proof')
        elif any((self.output_footprints, self.authority, self.source_geometry,
                  self.frame_member_indices, self.native_height_calibration, self.native_output_size_proof)):
            raise ValueError('conditional native output has no complete placement parent')
        if self.failure_kind is None and (not self.placements or not self.output_footprints
                or self.authority.state != EvidenceState.SUPPORTED
                or any(not output.budget_supported or not output.source_authority_supported
                       for output in self.output_footprints)):
            raise ValueError('qualified conditional native member lacks complete safe outputs')


def _same_width_physical_inputs(previous, current, work):
    if (not isinstance(previous, SourceFrameWidthAuthority)
            or not isinstance(current, SourceFrameWidthAuthority)
            or previous.state != EvidenceState.SUPPORTED or current.state != EvidenceState.SUPPORTED):
        return False
    for field in fields(previous):
        if field.init and field.name not in ('authority_id', 'placement_scope'):
            if not exact_frozen_value_equal(getattr(previous, field.name), getattr(current, field.name), work):
                return False
    return True


def _same_source_physical_inputs(previous, current, work):
    if not isinstance(previous, SourceScanGeometry) or not isinstance(current, SourceScanGeometry):
        return False
    for field in fields(previous):
        if field.init and field.name != 'geometry_id':
            if not exact_frozen_value_equal(getattr(previous, field.name), getattr(current, field.name), work):
                return False
    return True


def _domain_projection_work_bound(lane, fit):
    """Reserve raw interval clipping and both whole-source endpoint projections.

    A cold connection adds 2t half-planes: their vertex-input sum is
    2t(v+t); four passes cover clipping plus its frozen vertex checks. Each
    whole-source projection reads both endpoint lists and their min/max.
    Both the own and the original measurement domain may be cold on replay.
    """
    roles = len(fit.role_bindings)
    edges = {edge.observation_id: edge for edge in lane.sequence_edges}
    total = len(edges) + roles + len(lane.phase_input.observations) + roles*roles
    for binding in fit.role_bindings:
        if binding is None:
            continue
        edge = edges.get(binding.observation_id)
        if edge is None:
            continue
        original = edge.physical_line_region
        vertices = 0 if original is None else len(original.vertices)
        constraint = edge.sequence_connection_constraint
        traces = 0 if constraint is None else len(constraint.trace_coordinates_px)
        total += 2*(4*2*traces*(vertices+traces) + 11*(vertices+2*traces) + 8)
    return total + 4*roles + 2*roles*roles + 2*fit.template.count*roles


class ConditionalNativeFramePreparation:
    """One source-local domain memo and one exact numeric memo per photo.

    These memos hold frozen input/math facts, never output qualifications.
    Failed comparisons do not change the complete producer ledger.
    """
    def __init__(self, lane, measurement_parent, *, source_output_count=None, native_output_parent=None):
        from .template_retained_frame_geometry import retained_frame_parent

        self.lane = lane
        self.parent = measurement_parent
        self.retained = retained_frame_parent(native_output_parent, measurement_parent)
        self.source_output_count = source_output_count
        self.domain_key = self.domains = None
        count = lane.phase_input.template.count
        if measurement_parent is not None and (type(source_output_count) is not int or source_output_count < count):
            raise ValueError('conditional native output needs the actual complete source count')
        self.numeric_memos = [None] * count
        self.measurement_scopes = (() if measurement_parent is None else
            tuple(item.registration.scope for item in measurement_parent.assessments))
        # Complete collection admission already bounds the sum of projected
        # solver bindings by this same source allowance. Each memo adds only
        # tuple references and small input/result headers, never copies fits.
        self.reserved_bytes = (0 if measurement_parent is None else 4096+512*len(lane.phase_input.observations)
            +8192*count+32*measurement_parent.budget.maximum_fitted_observations)

    def _context(self, scope_id, ordinal, phase, width, source, work):
        parent = self.parent
        if phase.best is None:
            work.charge(1)
            return None
        work.charge(1 + len(phase.best.role_bindings)**2 + len(self.lane.sequence_edges))
        if (not isinstance(parent, PhotoFrameCrossCollection) or not parent.complete
                or any(stage is not None for stage in (parent.material_membership, parent.scoped_texture,
                                                        parent.scoped_exterior, parent.scoped_stock_front))
                or phase.status != PhaseFitStatus.UNRESOLVED or phase.best is None
                or any(not isinstance(scope.domain, PhotoFrameDomain) for scope in parent.frame_scopes)
                or not width.matches_placement(phase.best)
                or not _same_width_physical_inputs(self.lane.source_frame_width_authority, width, work)
                or not _same_source_physical_inputs(self.lane.source_scan_geometry, source, work)):
            return None
        key = (phase.best, phase.direct_role_binding_authority, width)
        if self.domain_key is not None and exact_frozen_value_equal(self.domain_key, key, work):
            domains = self.domains
        else:
            work.charge(len(self.lane.sequence_edges) + len(phase.best.role_bindings))
            work.charge(_domain_projection_work_bound(self.lane, phase.best), 'materialization')
            domains = native_photo_frame_domains(phase.best, phase.direct_role_binding_authority,
                self.lane.sequence_edges, source_extent=self.lane.phase_input.source_domain.source_extent,
                width_axis=self.lane.width_axis, source_width_authority=width)
            if not domains or len(domains) != len(self.measurement_scopes):
                return None
            measurements = {item.query.purpose: item for item in self.lane.measurement_sets
                            if item.query.purpose in (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR)}
            names = ('source_extent', 'width_axis', 'direction', 'role_observation_ids',
                     'phase_anchor_observation_ids', 'integer_slot_offset', 'frame_ordinal', 'start', 'end')
            for own, frozen in zip(domains, self.measurement_scopes, strict=True):
                if (not all(exact_frozen_value_equal(getattr(own, name), getattr(frozen.domain, name), work)
                            for name in names)
                        or not exact_frozen_value_equal(own.projected_boundaries_px,
                                                        frozen.domain.projected_boundaries_px, work)
                        or not exact_frozen_value_equal(frozen.original_top_query,
                            measurements[QueryPurpose.TOP_CORRIDOR].query, work)
                        or not exact_frozen_value_equal(frozen.original_bottom_query,
                            measurements[QueryPurpose.BOTTOM_CORRIDOR].query, work)):
                    return None
            self.domain_key, self.domains = key, domains
        return ConditionalNativeFrameContext(scope_id, ordinal, width, domains, self.measurement_scopes)

    def build(self, scope_id, ordinal, *, phase, width, global_context,
              available_work_units, maximum_temporary_bytes):
        context_bytes = 4096 + 1024*len(self.numeric_memos)
        if type(maximum_temporary_bytes) is not int or maximum_temporary_bytes < 0:
            raise ValueError('conditional native output requires its actual remaining memory')
        work = MemberNumericWork(available_work_units,
            maximum_temporary_bytes=max(0,maximum_temporary_bytes-context_bytes))
        context = None
        common = attempt = None
        assessments = []
        reused = hits = 0
        failure = NativePhaseOutputFailure.NATIVE_INPUTS_UNAVAILABLE
        detail = None
        peak = retained = 0
        def result():
            receipt = NativePhaseOutputWork(work.comparison_units, work.direction_units,
                work.materialization_units, work.direction_verification_count, reused, hits,
                work.composition_count, work.projection_count, work.projection_extreme_count,
                work.output_count, work.common_output_count, work.budget_count, retained, max(peak, retained),
                work.rebound_output_count)
            return PhaseMemberNativeOutputProof(context,
                () if context is None else tuple(scope.scope_id for scope in context.measurement_scopes),
                () if context is None else tuple(len(item.member_fits) for item in self.parent.assessments),
                tuple(item.competition.aperture_aspect_ratio_authority for item in assessments),
                None if common is None else common.source_scan_geometry,
                () if common is None else common.placements,
                () if common is None else common.frame_member_indices,
                () if common is None else common.output_footprints,
                None if attempt is None or common is None else attempt.authority,
                None if common is None else common.native_photo_height_calibration,
                None if common is None else common.native_photo_output_size_proof,
                failure, detail, receipt)
        try:
            if maximum_temporary_bytes < context_bytes:
                failure = NativePhaseOutputFailure.MEMORY_BOUND_EXCEEDED
                return result()
            with member_numeric_work_scope(work):
                # Pay the complete variable-length result header even when
                # a later stage refuses, so no failed attempt emits a free
                # measurement/authority prefix after spending its allowance.
                work.charge(1+6*len(self.numeric_memos),'materialization')
                context = self._context(scope_id, ordinal, phase, width, global_context.source_scan_geometry, work)
                if context is None or global_context.competition.best is None:
                    return result()
                retained = 4096 + 1024*len(context.domains)
                multiple = any(p.competition.status == CrossFitStatus.UNRESOLVED for p in self.parent.assessments)
                if multiple and self.retained is None:
                    return result()
                work.charge(len(global_context.cross_input.top_bindings)+len(global_context.cross_input.bottom_bindings))
                coarse = tuple(binding for binding in (*global_context.cross_input.top_bindings,
                    *global_context.cross_input.bottom_bindings) if binding.coarse_side_fact is not None)
                pairs = global_context.cross_input.maximum_compatible_pairs-global_context.competition.receipt.compatible_pair_count
                fits = global_context.cross_input.maximum_evaluated_fits-global_context.competition.receipt.evaluated_fit_count
                for index, parent in enumerate(self.parent.assessments):
                    work.charge(frame_cross_input_work_bound(parent,coarse,work),'materialization')
                    current_input = photo_frame_cross_input(global_context.cross_input, parent.registration, coarse,
                        maximum_compatible_pairs=pairs, maximum_evaluated_fits=fits)
                    memo = self.numeric_memos[index]
                    if memo is not None and exact_frozen_value_equal(memo[0], current_input, work):
                        assessed = memo[1]
                        hits += 1
                    else:
                        assessed = reuse_frame_cross_numbers(parent, current_input, work)
                        if assessed is None:
                            failure = NativePhaseOutputFailure.NUMERIC_INPUT_MISMATCH
                            return result()
                        self.numeric_memos[index] = (current_input, assessed)
                    reused += 1
                    assessments.append(assessed)
                    pairs -= assessed.competition.receipt.compatible_pair_count
                    fits -= assessed.competition.receipt.evaluated_fit_count
                work.charge(frame_cross_collection_work_bound(self.parent,work),'materialization')
                batch = replace(self.parent, interpretation_scope=PhotoFrameInterpretationScope.CONDITIONAL_MEMBER,
                    frame_scopes=tuple(item.registration.scope for item in assessments),
                    registrations=tuple(item.registration for item in assessments), assessments=tuple(assessments))
                from .template_photo_frame_output import build_photo_frame_common_output
                from .template_photo_frame_output_work import photo_frame_compose_work_bound
                work.charge(photo_frame_compose_work_bound(phase, global_context.competition.best), 'materialization')
                work.composition_count += 1
                try:
                    outer = compose_format_placement(lane_id=self.lane.lane.domain.lane_id,
                        frame_spec=global_context.source_scan_geometry.frame_spec,
                        source_scan_geometry=global_context.source_scan_geometry, sequence_fit=phase.best,
                        global_lattice_authority=(context.member_lattice(phase) if multiple
                                                  else best_placement_lattice_authority(phase)),
                        cross_fit=global_context.competition.best, width_axis=self.lane.width_axis,
                        height_axis=self.lane.height_axis, width_authority_px=self.lane.width_authority_px,
                        height_authority_px=self.lane.height_authority_px, template=phase.template,
                        terminal_stock_protections=terminal_stock_protections(self.lane.phase_input.source_domain),
                        placement_id=run_local_id('phase-member-native-outer-placement', scope_id, ordinal))
                except ValueError as error:
                    failure, detail = NativePhaseOutputFailure.OUTPUT_UNAVAILABLE, str(error)
                    return result()
                attempt = build_photo_frame_common_output(batch, phase=phase,
                    source_geometry=global_context.source_scan_geometry, lane=self.lane.lane, layout=self.lane.layout,
                    width_authority_px=self.lane.width_authority_px, height_authority_px=self.lane.height_authority_px,
                    outer_placement=outer, source_output_count=self.source_output_count,
                    terminal_stock_protections=terminal_stock_protections(outer),
                    conditional_context=context, numeric_work=work,
                    original_frames=None if not multiple else (self.retained,
                        (self.lane.source_frame_width_authority.authority_id, width.authority_id)),
                    remaining_temporary_bytes=maximum_temporary_bytes-context_bytes)
                peak = work.peak_temporary_bytes + context_bytes
                if not attempt.plan.admitted:
                    failure = NativePhaseOutputFailure.MEMORY_BOUND_EXCEEDED
                    return result()
                common = attempt.common_output
                if common is None:
                    failure = NativePhaseOutputFailure.OUTPUT_UNAVAILABLE
                else:
                    retained = attempt.plan.retained_byte_bound + 4096 + 1024*len(context.domains)
                    if common.failure is not None or attempt.authority.state != EvidenceState.SUPPORTED:
                        failure = NativePhaseOutputFailure.OUTPUT_UNAVAILABLE
                    else:
                        failure = None if common.budget_supported else NativePhaseOutputFailure.OUTPUT_BUDGET_UNAVAILABLE
                detail = None if attempt.failure is None else attempt.failure.detail
        except (MemberNumericWorkBoundExceeded, MemberNumericMemoryBoundExceeded) as error:
            common = attempt = None
            retained = 0 if context is None else 4096 + 1024*len(context.domains)
            peak = work.peak_temporary_bytes + (0 if context is None else context_bytes)
            failure = (NativePhaseOutputFailure.MEMORY_BOUND_EXCEEDED
                if isinstance(error, MemberNumericMemoryBoundExceeded)
                else NativePhaseOutputFailure.WORK_BOUND_EXCEEDED)
            detail = str(error)
        return result()
