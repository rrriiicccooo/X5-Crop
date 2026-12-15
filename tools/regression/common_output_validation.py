"""Validate serialized common H proofs without selecting or searching geometry."""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Any

from x5crop.domain import WorkspaceExtent
from x5crop.detection.gate_checks import (
    DetectionFailureFact, FailureRecovery, GateGap, MinimumMissingFact, RecoveryAction,
)
from x5crop.detection.photo_geometry.output_model import (
    CommonOutputFootprint, CommonOutputMemberBudget,
    JointPlacementEnvelope, OutputFootprint,
)
from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, CommonHOutputWork
from x5crop.detection.photo_geometry.template_placement import FormatPlacement, TemplateFrame
from x5crop.geometry.convex import convex_hull
from x5crop.report.read_models import typed_read_model


def _record(value: Any, cls: type) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {field.name for field in fields(cls)}:
        raise ValueError(f"common H {cls.__name__} fields are invalid")
    return value


def _identity(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def _budget(value, placement, native, common) -> None:
    from x5crop.detection.photo_geometry.template_output import common_member_budget_assessment
    value = _record(value, CommonOutputMemberBudget)
    if value["placement_id"] != placement.placement_id or value["native_geometry_id"] != native.geometry_id:
        raise ValueError("common H member budget identity changed")
    expected = common_member_budget_assessment(placement, native,
        tuple(tuple(point) for point in common["requested_source_footprint"]),
        geometry_id=common["geometry_id"])
    if value["assessment"] != typed_read_model(expected):
        raise ValueError("common H member budget does not reproduce the common requested footprint")


def _output(value: Any, placements: list[dict], ordinal: int, extent: WorkspaceExtent, typed, projections,
            *, physical_indices=None, replayed_members=None) -> None:
    # Local import keeps report_validation free to call this helper.
    from .report_validation import validate_output_footprint_authority, _validate_polygon
    from x5crop.detection.photo_geometry.template_output import _footprint, joint_placement_envelope

    value = _record(value, CommonOutputFootprint)
    members = value["members"]
    budgets = value["member_budgets"]
    if (not isinstance(members, list) or len(members) != len(placements)
            or not isinstance(budgets, list) or len(budgets) != len(placements)
            or not _identity(value["geometry_id"])
            or not _identity(value["authority_profile_id"])):
        raise ValueError("common H output lost native members or their budgets")
    native_ids = set()
    indices = tuple(range(len(placements))) if physical_indices is None else physical_indices
    for index, (placement, member) in enumerate(zip(placements, members, strict=True)):
        member = _record(member, OutputFootprint)
        envelope = _record(member["envelope"], JointPlacementEnvelope)
        validate_output_footprint_authority(member, expected_source_extent=extent)
        physical = typed.placements[indices[index]]
        projection = projections[indices[index]]
        if replayed_members is None:
            expected_envelope = joint_placement_envelope(physical, projection, ordinal)
            expected_mandatory = _footprint(physical, physical.frames[ordinal - 1], projection,
                                            apply_residual=True, source_extent=extent)
        else:
            expected_envelope = replayed_members[index].envelope
            expected_mandatory = replayed_members[index].mandatory_source_footprint
        # Projection IDs come from a process-local allocator. Cached runtime
        # projections can have different counters from offline replay.
        expected_envelope = replace(expected_envelope, projection_id=envelope["projection_id"])
        if (member["envelope"] != typed_read_model(expected_envelope)
                or member["mandatory_source_footprint"] != typed_read_model(expected_mandatory)):
            raise ValueError("common H member does not reproduce its complete physical protection")
        frame = placement["frames"][ordinal - 1]
        if (not _identity(member["geometry_id"]) or member["geometry_id"] in native_ids
                or member["geometry_id"] == value["geometry_id"]
                or envelope["placement_id"] != placement["placement_id"]
                or envelope["lane_id"] != placement["lane_id"]
                or type(envelope["lane_ordinal"]) is not int or envelope["lane_ordinal"] != ordinal
                or envelope["boundary_use"] != placement["cross_fit"]["boundary_use"]
                or envelope["canonical_source_footprint"] != typed_read_model(convex_hull(tuple(
                    tuple(point) for point in _validate_polygon(
                        frame["canonical_source_polygon"], "common H member frame"))))
                or any(member[key] != value[key] for key in (
                    "sampling_authority_box", "source_extent", "authority_profile_id"))):
            raise ValueError("common H native member identity, slot or source authority changed")
        native_ids.add(member["geometry_id"])
    for index, budget in enumerate(budgets):
        _budget(budget, typed.placements[indices[index]], typed.output_footprints[ordinal - 1].members[index],
                value)


def validate_common_h_output(
    value: Any, *, expected_source_extent: WorkspaceExtent,
    cross_competition: Any = None, cross_registration_work: Any = None, phase_best: Any = None,
    native_stock_partition=None, native_contact_separator_reads=(), divider_ordinals=None,
) -> None:
    """Check the supplied proof and optional development links; grant no authority."""
    if value is None:
        return
    try:
        _validate_common_h_output(value, expected_source_extent, cross_competition,
                                  cross_registration_work, phase_best, native_stock_partition,
                                  native_contact_separator_reads, divider_ordinals)
    except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as error:
        raise ValueError("common H output is malformed") from error


def _validate_common_h_output(value, extent, cross, registration, phase, native_stock_partition,
                              native_contact_separator_reads, divider_ordinals) -> None:
    value = _record(value, CommonHOutput)
    if value["photo_frame_cross"] is not None:
        _validate_photo_frame_common_output(value, extent, phase, native_stock_partition,
                                            native_contact_separator_reads, divider_ordinals)
        return
    work = CommonHOutputWork(**_record(value["work"], CommonHOutputWork))
    placements = value["placements"]
    if not isinstance(extent, WorkspaceExtent) or not isinstance(placements, list) or len(placements) != work.member_count:
        raise ValueError("common H placements or source extent are invalid")
    for placement in placements:
        _record(placement, FormatPlacement)
    first = placements[0]
    count = first["output_slot_count"]
    identities = [placement["placement_id"] for placement in placements]
    if (type(count) is not int or count <= 0 or not _identity(value["placement_id"])
            or not _identity(first["lane_id"])
            or any(not _identity(identity) for identity in identities)
            or len(set(identities)) != len(identities) or value["placement_id"] in identities):
        raise ValueError("common H placement identities or slot count are invalid")
    fixed_fields = ("lane_id", "frame_spec", "output_slot_count", "sequence_fit", "source_scan_geometry",
                    "global_lattice_authority", "width_axis", "height_axis", "width_authority_px", "height_authority_px")
    for placement in placements:
        frames = placement["frames"]
        if (any(placement[key] != first[key] for key in fixed_fields)
                or not isinstance(frames, list) or len(frames) != count
                or any(type(_record(frame, TemplateFrame)["lane_ordinal"]) is not int
                       or frame["lane_ordinal"] != ordinal
                       for ordinal, frame in enumerate(frames, 1))):
            raise ValueError("common H requires fixed W, source identity and complete slots")
        if phase is not None and placement["sequence_fit"] != phase:
            raise ValueError("common H changed the retained phase fit")
    mapping = value["group_member_indices"]
    enclosing = value["enclosing_member_indices"]
    if (not isinstance(mapping, list) or len(mapping) != 2
            or any(not isinstance(view, list) for view in mapping)
            or any(type(i) is not int or not 0 <= i < len(placements) for view in mapping for i in view)
            or not isinstance(enclosing, list)
            or any(type(i) is not int or not 0 <= i < len(placements) for i in enclosing)
            or {i for view in mapping for i in view} | set(enclosing) != set(range(len(placements)))):
        raise ValueError("common H lost its complete group mapping")
    if cross is not None:
        if not isinstance(cross, dict):
            raise ValueError("common H Cross competition is invalid")
        if enclosing or first["cross_fit"]["boundary_use"] == "enclosing_support_pair":
            from .report_validation import _read_common_proof
            from x5crop.detection.photo_geometry.template_cross_model import CrossFitCompetition
            from x5crop.detection.photo_geometry.template_common_output import common_h_fit_members
            from x5crop.detection.photo_geometry.template_registration import CrossRegistrationWorkReceipt
            if registration is None:
                raise ValueError("common H Cross proof requires its complete registration")
            typed_registration = _read_common_proof(registration, CrossRegistrationWorkReceipt)
            expected = common_h_fit_members(_read_common_proof(cross, CrossFitCompetition), typed_registration)
            if expected is None or mapping != typed_read_model(expected[1]) or [p["cross_fit"] for p in placements] != typed_read_model(expected[0]):
                raise ValueError("common H changed or omitted a retained Cross group")
        else:
            fits, expected_mapping = [], []
            for key in ("fit_groups", "conditional_fit_groups"):
                groups = cross[key]
                if not isinstance(groups, list):
                    raise ValueError("common H Cross groups are invalid")
                indices = []
                for group in groups:
                    # Full fit equality is essential: unsupported groups are not filtered.
                    fit = group["fit"]
                    if not isinstance(fit, dict):
                        raise ValueError("common H Cross fit is invalid")
                    if fit not in fits:
                        fits.append(fit)
                    indices.append(fits.index(fit))
                expected_mapping.append(indices)
            if mapping != expected_mapping or [p["cross_fit"] for p in placements] != fits:
                raise ValueError("common H changed or omitted a retained Cross group")
    if registration is not None:
        from .report_validation import _read_common_proof
        from x5crop.detection.photo_geometry.template_registration import CrossRegistrationWorkReceipt, local_cross_refinements_closed
        from x5crop.detection.photo_geometry.template_family_membership import MembershipState
        work_receipt = _read_common_proof(registration, CrossRegistrationWorkReceipt)
        if (not local_cross_refinements_closed(work_receipt) or work_receipt.membership is None
                or work_receipt.membership.state != MembershipState.COMPLETE):
            raise ValueError("common H registration has no complete unrefined membership")
    outputs = value["output_footprints"]
    if (not isinstance(outputs, list)
            or work.output_evaluation_count > work.projection_count * count
            or work.common_output_evaluation_count > count):
        raise ValueError("common H output work exceeds its member slots")
    if value["failure"] is not None:
        failure = _record(value["failure"], DetectionFailureFact)
        DetectionFailureFact(GateGap(failure["gap"]), FailureRecovery(failure["recovery"]),
            MinimumMissingFact(failure["minimum_missing_fact"]), RecoveryAction(failure["recommended_action"]),
            failure["detail"])
        if outputs:
            raise ValueError("failed common H output exposes a partial crop")
        return
    if (len(outputs) != count or work.common_output_evaluation_count != count
            or work.output_evaluation_count != work.projection_count * count
            or work.projection_count + work.reused_projection_count != len(placements)):
        raise ValueError("common H output does not cover every member and slot")
    from .report_validation import _read_common_proof
    from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
    typed = _read_common_proof(value, CommonHOutput)
    from x5crop.detection.photo_geometry.template_common_output import common_member_center_authority_matches
    if not all(common_member_center_authority_matches(p) for p in typed.placements):
        raise ValueError("common H member center authority does not reproduce its physical support")
    projections = tuple(project_format_placement(p) for p in typed.placements)
    exterior_members = _replay_global_exterior_stage(typed, extent, projections, divider_ordinals)
    for ordinal, output in enumerate(outputs, 1):
        _output(output, placements, ordinal, extent, typed, projections,
                replayed_members=None if exterior_members is None else exterior_members[ordinal-1])


def _replay_global_exterior_stage(typed, extent, projections, divider_ordinals):
    stage = typed.exterior_cross_stage
    if stage is None:
        return None
    from x5crop.detection.photo_geometry.native_exterior_cross_support import (
        ExteriorCrossReplay, collect_global_partition_exterior,
    )
    from x5crop.detection.photo_geometry.template_output import (
        _output_footprint_from_geometry, common_h_output_footprint, joint_placement_envelope,
    )

    replay = ExteriorCrossReplay(stage)
    originals = []
    for ordinal, saved in enumerate(typed.output_footprints, 1):
        members = tuple(_output_footprint_from_geometry(
            placement, projection, frame=placement.frames[ordinal-1],
            envelope=joint_placement_envelope(placement, projection, ordinal), source_extent=extent,
            authority=member.sampling_authority_box, authority_profile_id=member.authority_profile_id,
        ) for placement, projection, member in zip(typed.placements, projections, saved.members, strict=True))
        originals.append(common_h_output_footprint(typed.placements, members, projections=projections))
    original = replace(typed, output_footprints=tuple(originals), exterior_cross_stage=None,
                       native_photo_output_size_proof=None)
    outputs, observed = collect_global_partition_exterior(original, divider_ordinals, projections,
        source_id=stage.source_id, maximum_visits=stage.maximum_value_visits,
        maximum_bytes=stage.maximum_temporary_bytes, prior_live_bytes=stage.prior_live_bytes,
        observe=lambda ordinal, plan: replay.observe(ordinal, ordinal, plan))
    replay.finish()
    if observed != stage or typed.native_photo_output_size_proof is None and any(
            saved.requested_source_footprint != expected.requested_source_footprint
            for saved, expected in zip(typed.output_footprints, outputs, strict=True)):
        raise ValueError("common partition exterior changed its original reads or fixed windows")
    return tuple(output.members for output in outputs)


def _validate_photo_frame_common_output(value, extent, phase, native_stock_partition,
                                        native_contact_separator_reads, divider_ordinals) -> None:
    """Project every local interpretation for its actual original slot only."""
    from .report_validation import _read_common_proof
    from x5crop.detection.photo_geometry.native_contact_separator import NativeContactSeparatorRead
    from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
    from x5crop.detection.photo_geometry.template_common_output import common_member_center_authority_matches

    if (type(native_contact_separator_reads) is not tuple
            or any(not isinstance(item, NativeContactSeparatorRead)
                   for item in native_contact_separator_reads)):
        raise ValueError("Frame common output contact evidence is not typed source proof")

    typed = _read_common_proof(value, CommonHOutput)
    if not isinstance(extent, WorkspaceExtent) or any(
        scope.domain.source_extent != extent for scope in typed.photo_frame_cross.frame_scopes
    ):
        raise ValueError("Frame common output changed its original source extent")
    if phase is not None and any(placement["sequence_fit"] != phase for placement in value["placements"]):
        raise ValueError("Frame common output changed its resolved phase")
    if not all(common_member_center_authority_matches(placement) for placement in typed.placements):
        raise ValueError("Frame common output changed a native member center authority")
    if typed.failure is not None:
        return
    from x5crop.detection.photo_geometry.template_photo_frame_collection import resolved_frame_dividers
    scene_dividers = resolved_frame_dividers(typed.photo_frame_cross, divider_ordinals)
    projections = tuple(project_format_placement(placement, divider_ordinals=scene_dividers)
                        for placement in typed.placements)
    exterior_members = _replay_frame_exterior_stage(
        typed, extent, projections, native_stock_partition, native_contact_separator_reads, divider_ordinals,
    )
    for ordinal, (indices, output) in enumerate(zip(
            typed.frame_member_indices, value["output_footprints"], strict=True), 1):
        _output(output, [value["placements"][index] for index in indices], ordinal, extent,
                typed, projections, physical_indices=indices,
                replayed_members=None if exterior_members is None else exterior_members[ordinal-1])


def _replay_frame_exterior_stage(typed, extent, projections, native_stock_partition,
                                 native_contact_separator_reads, divider_ordinals):
    stage = typed.exterior_cross_stage
    if stage is None:
        return None
    from x5crop.detection.photo_geometry.native_exterior_cross_support import (
        ExteriorCrossReplay, collect_registered_exterior_support,
    )
    from x5crop.detection.photo_geometry.template_output import (
        _output_footprint_from_geometry, common_h_output_footprint, joint_placement_envelope,
    )

    replay = ExteriorCrossReplay(stage)

    originals = []
    for ordinal,(indices, saved) in enumerate(zip(typed.frame_member_indices,typed.output_footprints,strict=True),1):
        group = tuple(typed.placements[index] for index in indices)
        projected = tuple(projections[index] for index in indices)
        native = tuple(_output_footprint_from_geometry(
            placement, projection, frame=placement.frames[ordinal-1],
            envelope=joint_placement_envelope(placement,projection,ordinal), source_extent=extent,
            authority=member.sampling_authority_box, authority_profile_id=member.authority_profile_id,
        ) for placement,projection,member in zip(group,projected,saved.members,strict=True))
        originals.append(common_h_output_footprint(group,native,projections=projected,
                                                   native_photo_output_size_proof=typed.native_photo_output_size_proof))
    outputs, observed = collect_registered_exterior_support(
        typed.photo_frame_cross, typed.placements, projections, typed.frame_member_indices, originals,
        size_proof=typed.native_photo_output_size_proof, source_id=stage.source_id, maximum_visits=stage.maximum_value_visits,
        maximum_bytes=stage.maximum_temporary_bytes, prior_live_bytes=stage.prior_live_bytes,
        observe=lambda _width_axis, frame, anchor, request, **evidence: replay.observe(frame, anchor, request, **evidence),
        native_stock_partition=native_stock_partition,
        contact_separator_reads=native_contact_separator_reads,
        divider_ordinals=divider_ordinals,
    )
    replay.finish()
    if observed != stage:
        raise ValueError("exterior support changed its complete original work and output use")
    return tuple(result.members for result in outputs)
