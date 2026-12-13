"""Close the complete phase portfolio with independently measured photo protection."""

from dataclasses import dataclass, replace

import math

from ...domain import EvidenceState, FiniteInterval
from ...run_local_identity import run_local_id
from .native_compartment_output import _cover_measured_intervals
from .native_guarded_source_protection import GuardedSourceProtection
from .output_model import CommonOutputFootprint, DirectUseBudgetAssessment, OutputBoundaryUse, OutputFootprint
from .template_common_output import common_member_center_authority, common_member_center_authority_matches
from .template_common_source_size import CommonSourceSizeProof
from .template_feasible_geometry import project_format_placement
from .template_measurement_plan_model import MAX_CROSS_PAIRS
from .template_output import (
    _enclosing_support_aperture_risk, _output_footprint_from_template_placement,
    common_member_budget_assessment, common_phase_output_footprint, reprotect_with_carrier,
    template_direct_use_budget_assessment,
)
from .template_phase_model import best_placement_lattice_authority
from .template_output_qualification import PhaseMemberOutputGap
from .template_placement import FormatPlacement, compose_format_placement


@dataclass(frozen=True, slots=True)
class GuardedEnclosingPlacement:
    """An original placement with its complete envelope and diagnostic native budget."""

    placement: FormatPlacement
    outputs: tuple[OutputFootprint, ...]
    budgets: tuple[DirectUseBudgetAssessment, ...]

    def __post_init__(self):
        if (self.placement.cross_fit.boundary_use != OutputBoundaryUse.ENCLOSING_SUPPORT_PAIR
                or not common_member_center_authority_matches(self.placement)
                or len(self.outputs) != self.placement.output_slot_count or len(self.outputs) != len(self.budgets)
                or any(output.lane_ordinal != ordinal or not output.source_authority_supported
                       or template_direct_use_budget_assessment(self.placement, output) != budget
                       for ordinal, (output, budget) in enumerate(zip(self.outputs, self.budgets, strict=True), 1))):
            raise ValueError('guarded enclosing placement lost its entire native window and budget')


@dataclass(frozen=True, slots=True)
class GuardedEnclosingPhaseGroup:
    scope_id: str
    record_ordinal: int
    leaves: tuple[GuardedEnclosingPlacement, ...]


@dataclass(frozen=True, slots=True)
class GuardedEnclosingPhaseOutput:
    coverage: GuardedSourceProtection
    groups: tuple[GuardedEnclosingPhaseGroup, ...]
    source_size: CommonSourceSizeProof
    outputs: tuple[CommonOutputFootprint, ...]
    work_units: int
    retained_bytes: int

    @property
    def leaves(self):
        return tuple(leaf for group in self.groups for leaf in group.leaves)

    @property
    def placements(self):
        return tuple(leaf.placement for leaf in self.leaves)

    def __post_init__(self):
        leaves = self.leaves
        slot_count = len(self.coverage.photos)
        if (len(self.groups) < 2 or not 1 < len(leaves) <= MAX_CROSS_PAIRS
                or any(len(group.leaves) < 2 for group in self.groups)
                or any(leaf.placement.lane_id != self.coverage.lane_id
                       or leaf.placement.width_axis != self.coverage.width_axis
                       or leaf.placement.output_slot_count != slot_count for leaf in leaves)
                or self.source_size.state != EvidenceState.SUPPORTED
                or self.source_size.member_keys != tuple((group.scope_id, group.record_ordinal) for group in self.groups)
                or self.source_size.placement_ids != tuple(leaf.placement.placement_id for leaf in leaves)
                or self.source_size.placement_member_indices != tuple(
                    index for index, group in enumerate(self.groups) for _ in group.leaves)
                or len(self.outputs) != slot_count
                or any(output.source_size_proof != self.source_size or not output.budget_supported
                       or not output.source_authority_supported or len(output.members) != len(leaves)
                       or output.members != tuple(leaf.outputs[index] for leaf in leaves)
                       for index, output in enumerate(self.outputs))
                or (self.work_units, self.retained_bytes) != guarded_enclosing_bounds(slot_count, len(leaves))):
            raise ValueError('guarded enclosing phase output changed its complete protected member set')
        for output in self.outputs:
            for leaf, native, budget in zip(leaves, output.members, output.member_budgets, strict=True):
                expected = common_member_budget_assessment(leaf.placement, native,
                    output.requested_source_footprint, geometry_id=output.geometry_id)
                if budget.assessment != expected:
                    raise ValueError('guarded enclosing phase output changed an actual common window budget')


def _eligible_members(proof):
    if (proof is None or proof.common_outputs or proof.bound_exceeded or proof.source_size_proof is None
            or proof.source_size_proof.state != EvidenceState.SUPPORTED):
        return ()
    members = tuple(member for member in proof.members if member.physical_refutation is None)
    if (len(members) < 2 or any(member.gaps != (PhaseMemberOutputGap.CROSS_UNRESOLVED,)
            or member.admission is None or not member.admission.original_holder_admitted
            or not member.admission.current_holder_admitted or member.admission.original_source_domain_admitted is False
            or member.admission.current_source_domain_admitted is False
            or member.phase_assessment is None or member.phase_assessment.direct_role_binding_authority is None
            or member.phase_assessment.direct_role_binding_authority.state != EvidenceState.SUPPORTED
            or member.phase_assessment.direct_role_binding_authority.aperture_domain_required_role_indices
            or member.source_frame_width_authority is None or member.source_frame_width_authority.state != EvidenceState.SUPPORTED
            or member.adjacency is None or member.adjacency.state != EvidenceState.SUPPORTED
            or member.cross_context is None or member.cross_context.competition.aperture_aspect_ratio_authority.blocks_cross_resolution
            or len(member.cross_context.competition.enclosing_output_members) < 2 for member in members)):
        return ()
    return members


def guarded_enclosing_bounds(slot_count, leaf_count):
    return 8192 + 8192 * slot_count * leaf_count, 4096 + (65536 + 16384 * slot_count) * leaf_count


def _clear_photo_intervals(coverage):
    photos = coverage.photos
    limits = []
    for index in range(len(photos)):
        first = -.5 if index == 0 else math.ceil(photos[index - 1].protected_normal_interval_px.maximum + 1.)
        past = (coverage.source_shape[0] - .5 if index == len(photos) - 1 else
                math.floor(photos[index + 1].protected_normal_interval_px.minimum - 1.))
        limits.append(FiniteInterval(first, past) if first < past else None)
    return limits[::coverage.direction]


def _build_guarded_enclosing_phase_output(lane, proof, coverage, *, remaining_work, remaining_bytes):
    members = _eligible_members(proof)
    if (not members or (coverage.lane_id, coverage.width_axis) != (lane.lane.domain.lane_id, lane.width_axis)
            or len(coverage.photos) != lane.output_slot_count
            or any(photo.exterior_read.observation is None for photo in coverage.photos)):
        return None
    slots = lane.output_slot_count
    leaf_count = sum(len(member.cross_context.competition.enclosing_output_members) for member in members)
    work, retained = guarded_enclosing_bounds(slots, leaf_count)
    if leaf_count > MAX_CROSS_PAIRS or work > remaining_work or retained > remaining_bytes:
        return None
    read_order = coverage.photos[::coverage.direction]
    source_order_intervals = coverage.source_order_intervals
    groups = []
    try:
        for member in members:
            phase = member.phase_assessment
            source = member.cross_context.source_scan_geometry
            leaves = []
            for index, cross in enumerate(member.cross_context.competition.enclosing_output_members):
                placement = compose_format_placement(lane_id=lane.lane.domain.lane_id,
                    frame_spec=source.frame_spec, source_scan_geometry=source, sequence_fit=phase.best,
                    global_lattice_authority=best_placement_lattice_authority(phase), cross_fit=cross,
                    width_axis=lane.width_axis, height_axis=lane.height_axis,
                    width_authority_px=lane.width_authority_px, height_authority_px=lane.height_authority_px,
                    placement_id=run_local_id('guarded-enclosing-phase-placement',
                                              member.scope_id, member.record_ordinal, index))
                placement = replace(placement, enclosing_support_aperture_authority=common_member_center_authority(cross))
                if placement.enclosing_support_aperture_authority.state == EvidenceState.CONTRADICTED:
                    return None
                projection = project_format_placement(placement)
                original = tuple(_output_footprint_from_template_placement(placement, projection,
                    lane=lane.lane, lane_ordinal=ordinal, layout=lane.layout) for ordinal in range(1, slots + 1))
                protected = tuple(reprotect_with_carrier(placement, projection, output, photo.exterior_read.observation)
                                  for output, photo in zip(original, read_order, strict=True))
                complete = _cover_measured_intervals(placement, protected, source_order_intervals)
                if not complete:
                    return None
                complete = tuple(replace(output, enclosing_support_aperture_risk=_enclosing_support_aperture_risk(
                    placement, frame, projection, requested=output.requested_source_footprint))
                    for frame, output in zip(placement.frames, complete, strict=True))
                budgets = tuple(template_direct_use_budget_assessment(placement, output) for output in complete)
                # Preserve the diagnostic native budget. The common footprint
                # checks actual coverage at the independently measured size.
                leaves.append(GuardedEnclosingPlacement(placement, complete, budgets))
            groups.append(GuardedEnclosingPhaseGroup(member.scope_id, member.record_ordinal, tuple(leaves)))
        leaves = tuple(leaf for group in groups for leaf in group.leaves)
        placements = tuple(leaf.placement for leaf in leaves)
        size = replace(proof.source_size_proof, placement_ids=tuple(p.placement_id for p in placements),
            placement_member_indices=tuple(index for index, group in enumerate(groups) for _ in group.leaves))
        outputs = tuple(common_phase_output_footprint(placements, tuple(leaf.outputs[ordinal] for leaf in leaves),
                        source_size_proof=size, clear_long_bounds=clear)
                        for ordinal, clear in enumerate(_clear_photo_intervals(coverage)))
        if any(not item.budget_supported or not item.source_authority_supported for item in outputs):
            return None
        return GuardedEnclosingPhaseOutput(coverage, tuple(groups), size, outputs, work, retained)
    except ValueError:
        return None


def recover_guarded_phase_output(lane, proof, live_parent_bytes):
    from .template_phase_output import MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS, phase_output_ordinal_source

    guarded = lane.guarded_raster_ordinals
    if (guarded is None or guarded.source_protection is None
            or phase_output_ordinal_source(lane.native_aperture_compartments, lane.native_divider_ordinals, guarded)
               is not guarded):
        return proof
    if proof is None:
        return proof
    bounds = lane.measurement_plan.pixel_bounds
    enclosed = _build_guarded_enclosing_phase_output(lane, proof, guarded.source_protection,
        remaining_work=MAX_COMPLETE_PHASE_OUTPUT_WORK_UNITS - proof.work_units,
        remaining_bytes=max(0, bounds.max_peak_temporary_bytes - live_parent_bytes - proof.peak_temporary_bytes))
    if enclosed is None:
        return proof
    return replace(proof, guarded_enclosing=enclosed, common_outputs=enclosed.outputs, common_failure=None,
        work_units=proof.work_units + enclosed.work_units, common_work_units=proof.common_work_units + enclosed.work_units,
        source_size_proof=enclosed.source_size, peak_temporary_bytes=proof.peak_temporary_bytes + enclosed.retained_bytes)
