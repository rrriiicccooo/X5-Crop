"""Interpret content topology against one final fixed-window footprint set."""

from __future__ import annotations

from ...geometry.convex import ConvexPolygon
from ...run_local_identity import run_local_id
from .content_boundary_queries import (
    StripFootprint,
    content_cross_boundary_ids,
    sequence_crossing_rows,
    content_occupies_sequence_core,
)
from .content_topology import ContentTopologyIndex
from .content_veto_model import (
    ContentVetoAssessment,
    ContentVetoFact,
    ContentVetoReason,
    PrecedingContentSeparation,
)
from .model import BoundaryAxis, BoundaryRole
from .template_common_output import CommonHOutput
from .template_phase_output import CommonPhaseOutput
from .template_placement import FormatPlacement


def _strip_footprint(
    placement: FormatPlacement | CommonHOutput | CommonPhaseOutput,
    footprint: ConvexPolygon,
) -> StripFootprint:
    """Normalize one source-coordinate footprint to strip axes."""

    return StripFootprint(
        points=(
            footprint
            if placement.width_axis == BoundaryAxis.X
            else tuple((y, x) for x, y in footprint)
        )
    )


def _preceding_content(qualification, count, placement, polygons, index, identities, mask, boundary):
    from ...configuration.model import SlotCountAuthority
    from ...domain import EvidenceState
    from .native_neighboring_output import preceding_clearance

    if (qualification is None or qualification.state != EvidenceState.SUPPORTED
            or count is None or count.authority != SlotCountAuthority.USER_EXPLICIT
            or count.output_count != len(polygons) or count.output_count >= count.holder_full_count):
        return None
    proof = qualification.evidence
    if (proof is None or proof.placement != placement or not proof.optical_original_outputs
            or proof.scoped_optical_attempt is None):
        return None
    if tuple(row.required_source_footprint for row in proof.outputs) != polygons:
        from .direct_composition import compose_source
        from .output_model import OutputFootprint
        if not all(isinstance(row, OutputFootprint) for row in proof.outputs):
            return None
        if not proof.outputs or tuple(row.required_source_footprint
                for row in compose_source(proof.outputs).windows) != polygons:
            return None
    coverage = proof.scoped_optical_attempt.coverage
    if coverage is None or coverage.neighboring is None:
        return None
    end = proof.phase.best.role_bindings[1]
    clearance = preceding_clearance(end, proof.phase.best.template.frame_width_px, proof.width.width_px,
                                    index, mask, boundary, coverage.neighboring.guard)
    if clearance is None:
        return None
    return PrecedingContentSeparation(end.observation_id, identities, int(mask.sum()), clearance)


def content_veto_assessment(
    placement: FormatPlacement | CommonHOutput | CommonPhaseOutput,
    required_source_footprints: tuple[ConvexPolygon, ...],
    content_index: ContentTopologyIndex,
    *,
    primary_qualification=None,
    resolved_slot_count=None,
    joint_plan=None,
) -> ContentVetoAssessment:
    """Veto only when content crosses the crop after fixed-window placement and legal source clipping.

    The polygons are already fixed by the placement or shared common output.
    Content cannot move an edge, select a runner, or create geometry; it can
    only contradict the complete final footprint set.
    """

    if isinstance(placement, (CommonHOutput, CommonPhaseOutput)):
        if not placement.output_footprints or isinstance(placement, CommonHOutput) and placement.failure is not None:
            raise ValueError("content veto requires a complete common output")
        plan = joint_plan if joint_plan is not None else placement.composition
        windows = tuple(w for w in plan.windows if w.lane_id == placement.lane_id)
        if tuple(w.geometry_id for w in windows) != tuple(o.geometry_id for o in placement.output_footprints):
            raise ValueError("content veto lost common output identities")
        expected_footprints = tuple(w.required_source_footprint for w in windows)
        if required_source_footprints != expected_footprints:
            raise ValueError("content veto must assess the actual common output")
    if (
        len(required_source_footprints) != placement.output_slot_count
    ):
        raise ValueError("content veto requires one final footprint per slot")
    facts: list[ContentVetoFact] = []
    footprints = tuple(
        _strip_footprint(placement, footprint)
        for footprint in required_source_footprints
    )
    for ordinal, footprint in enumerate(footprints, 1):
        for role in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
            veto_ids = content_cross_boundary_ids(
                content_index,
                footprint=footprint,
                role=role,
            )
            if veto_ids:
                facts.append(
                    ContentVetoFact(
                        reason=ContentVetoReason.SLOT_CONTENT_CROPPED_IN,
                        slot_ordinal=ordinal,
                        boundary_role=role,
                        observation_ids=veto_ids,
                    )
                )

    preceding = None
    for role, ordinal, footprint in (
        (BoundaryRole.START, 1, footprints[0]),
        (BoundaryRole.END, len(footprints), footprints[-1]),
    ):
        crossing_ids, mask, boundary = sequence_crossing_rows(
            content_index,
            footprint=footprint,
            role=role,
        )
        if crossing_ids and role == BoundaryRole.START:
            preceding = _preceding_content(primary_qualification, resolved_slot_count, placement,
                required_source_footprints, content_index.by_cross, crossing_ids, mask, boundary)
            if preceding is not None:
                continue
        if crossing_ids:
            facts.append(
                ContentVetoFact(
                    reason=ContentVetoReason.OUTER_SLOT_CONTENT_OMITTED,
                    slot_ordinal=ordinal,
                    boundary_role=role,
                    observation_ids=crossing_ids,
                )
            )

    for ordinal, (left, right) in enumerate(
        zip(footprints, footprints[1:]),
        1,
    ):
        crossing_ids = content_occupies_sequence_core(
            content_index,
            left=left,
            right=right,
        )
        if crossing_ids:
            facts.append(
                ContentVetoFact(
                    reason=ContentVetoReason.SEPARATOR_CORE_CONTENT_CROSSING,
                    slot_ordinal=ordinal,
                    boundary_role=None,
                    observation_ids=crossing_ids,
                )
            )

    ordered = tuple(
        sorted(
            {
                (
                    item.reason,
                    item.slot_ordinal,
                    item.boundary_role,
                    item.observation_ids,
                ): item
                for item in facts
            }.values(),
            key=lambda item: (
                item.reason.value,
                item.slot_ordinal,
                "" if item.boundary_role is None else item.boundary_role.value,
                tuple(map(str, item.observation_ids)),
            ),
        )
    )
    assessment_id = run_local_id(
        "content-veto",
        placement.placement_id,
        *(
            value
            for item in ordered
            for value in (
                item.reason.value,
                str(item.slot_ordinal),
                "none" if item.boundary_role is None else item.boundary_role.value,
                *(str(identity) for identity in item.observation_ids),
            )
        ),
    )
    return ContentVetoAssessment(
        assessment_id=assessment_id,
        placement_id=placement.placement_id,
        facts=ordered,
        preceding_content=preceding,
    )
