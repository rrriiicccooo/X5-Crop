"""Strict report-boundary validation and replay for native photo-local Cross support."""

from __future__ import annotations

from dataclasses import fields, replace
from typing import Any, Callable

from x5crop.domain import WorkspaceExtent
from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyResolution,
    CrossRoleBinding,
    TemplateCrossInput,
)
from x5crop.detection.photo_geometry.template_measurement_plan_model import (
    MAXIMUM_PEAK_TEMPORARY_BYTES_PER_SOURCE_PIXEL,
    MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
)
from x5crop.detection.photo_geometry.template_phase_model import (
    PhaseFitResult,
    PhaseFitStatus,
    TemplatePhaseInput,
)
from x5crop.detection.photo_geometry.template_photo_support import PhotoDomainSupport
from x5crop.detection.photo_geometry.template_photo_frame_collection import photo_frame_following_support_memory_bound
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt,
    RegisteredCrossEvidence,
    apply_native_photo_domain_support,
)
from x5crop.detection.photo_geometry.template_runtime_model import TemplateMeasurementWorkReceipt
from x5crop.detection.photo_geometry.line_observations import PhotoBoundaryObservation


ReadProof = Callable[[Any, type], Any]
__all__ = ("validate_photo_domain_support",)


def _error(message: str) -> ValueError:
    return ValueError("photo-domain support report validation: " + message)


def _read(read_proof: ReadProof, value: Any, model: type, path: str) -> Any:
    try:
        return read_proof(value, model)
    except (TypeError, ValueError, KeyError, AttributeError, IndexError) as error:
        raise _error(f"{path} is not a valid {model.__name__}: {error}") from error


def _validate_typed_photo_proof(
    proof: Any,
    *,
    source_extent: WorkspaceExtent,
    node: Any,
    path: str,
) -> PhotoDomainSupport:
    if not isinstance(proof, PhotoDomainSupport):
        raise _error(f"{path} did not rehydrate as PhotoDomainSupport")
    if proof.supported is not True:
        raise _error(f"{path} contains a non-positive photo proof")
    if any(domain.source_extent != source_extent for domain in proof.domains):
        raise _error(f"{path} changed the externally verified source extent")
    if isinstance(node, dict):
        observation_id = node.get("observation_id")
        role = node.get("role")
        if observation_id is not None and str(proof.observation_id) != observation_id:
            raise _error(f"{path} changed its binding observation identity")
        if role is not None:
            role_value = role.value if hasattr(role, "value") else role
            if proof.role.value != role_value:
                raise _error(f"{path} changed its binding role")
    return proof


def _walk_photo_proofs(
    value: Any,
    *,
    read_proof: ReadProof,
    source_extent: WorkspaceExtent,
    path: str = "record",
) -> None:
    """Type-check each proof, then skip its already-typed payload."""

    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key == "photo_domain_support":
                if child is not None:
                    proof = _read(read_proof, child, PhotoDomainSupport, child_path)
                    _validate_typed_photo_proof(
                        proof,
                        source_extent=source_extent,
                        node=value,
                        path=child_path,
                    )
                continue
            _walk_photo_proofs(
                child,
                read_proof=read_proof,
                source_extent=source_extent,
                path=child_path,
            )
        return
    if isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _walk_photo_proofs(
                child,
                read_proof=read_proof,
                source_extent=source_extent,
                path=f"{path}[{index}]",
            )


def _authority_facts(lane: dict[str, Any], *, lane_path: str) -> dict[int, dict[str, Any]]:
    alignment = lane.get("template_alignment")
    authority = None if not isinstance(alignment, dict) else alignment.get(
        "direct_role_binding_authority"
    )
    if not isinstance(authority, dict) or not isinstance(authority.get("facts"), list):
        raise _error(f"{lane_path}.template_alignment.direct_role_binding_authority is missing")
    facts: dict[int, dict[str, Any]] = {}
    for index, fact in enumerate(authority["facts"]):
        if not isinstance(fact, dict) or not isinstance(fact.get("role_index"), int):
            raise _error(f"{lane_path}.direct_role_binding_authority.facts[{index}] is invalid")
        role_index = fact["role_index"]
        if role_index in facts:
            raise _error(f"{lane_path}.direct_role_binding_authority repeats role_index {role_index}")
        facts[role_index] = fact
    return facts


def _validate_external_best_support(
    lane: dict[str, Any],
    *,
    read_proof: ReadProof,
    source_extent: WorkspaceExtent,
    lane_path: str,
) -> None:
    """Bind only the ordinary current-best summary to external facts."""

    support = lane.get("cross_direct_support_regions")
    if support is None:
        return
    if not isinstance(support, list):
        raise _error(f"{lane_path}.cross_direct_support_regions is not a list")
    facts = None
    for item_index, item in enumerate(support):
        item_path = f"{lane_path}.cross_direct_support_regions[{item_index}]"
        if not isinstance(item, dict) or set(item) != {
            "observation_id",
            "role",
            "independent_support_region_count",
            "photo_domain_support",
        }:
            raise _error(f"{item_path} must retain its four-field summary")
        proof_raw = item["photo_domain_support"]
        if proof_raw is None:
            continue
        proof = _read(
            read_proof,
            proof_raw,
            PhotoDomainSupport,
            f"{item_path}.photo_domain_support",
        )
        proof = _validate_typed_photo_proof(
            proof,
            source_extent=source_extent,
            node=item,
            path=f"{item_path}.photo_domain_support",
        )
        if proof.original_observation.independent_support_region_count != item[
            "independent_support_region_count"
        ]:
            raise _error(f"{item_path}.photo_domain_support changed its raw support count")
        if facts is None:
            facts = _authority_facts(lane, lane_path=lane_path)
        for domain in proof.domains:
            for boundary in (domain.start, domain.end):
                external = facts.get(boundary.fact.role_index)
                if external is None or typed_read_model(boundary.fact) != external:
                    raise _error(
                        f"{item_path}.photo_domain_support uses a non-authoritative "
                        f"role fact at index {boundary.fact.role_index}"
                    )
        matrix = tuple(
            fact.get("observation_id")
            for _role_index, fact in sorted(facts.items())
        )
        if matrix != tuple(
            str(identity) for identity in proof.domains[0].role_observation_ids
        ):
            raise _error(f"{item_path}.photo_domain_support changed the native role matrix")


def _read_measurements(
    development: dict[str, Any],
    *,
    lane_id: str,
    read_proof: ReadProof,
) -> tuple[PhotoBoundaryMeasurementSet, PhotoBoundaryMeasurementSet]:
    measurement = development.get("measurement")
    queries = None if not isinstance(measurement, dict) else measurement.get("queries")
    if not isinstance(queries, list):
        raise _error("development.measurement.queries is missing")
    decoded = []
    for index, row in enumerate(queries):
        if not isinstance(row, dict) or not isinstance(row.get("query"), dict):
            continue
        if row["query"].get("lane_id") != lane_id:
            continue
        raw = {}
        for field in fields(PhotoBoundaryMeasurementSet):
            if field.name not in row:
                raise _error(
                    f"development.measurement.queries[{index}] omitted "
                    f"PhotoBoundaryMeasurementSet.{field.name}"
                )
            raw[field.name] = row[field.name]
        decoded.append(
            _read(
                read_proof,
                raw,
                PhotoBoundaryMeasurementSet,
                f"development.measurement.queries[{index}]",
            )
        )
    top = tuple(item for item in decoded if item.query.purpose == QueryPurpose.TOP_CORRIDOR)
    bottom = tuple(item for item in decoded if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR)
    if len(top) != 1 or len(bottom) != 1:
        raise _error(f"development lane {lane_id!r} does not retain one TOP and one BOTTOM measurement")
    return top[0], bottom[0]


def _lane_work_box(development: dict[str, Any], *, lane_id: str) -> tuple[int, int]:
    measurement = development.get("measurement")
    rows = () if not isinstance(measurement, dict) else measurement.get("source_lanes")
    if not isinstance(rows, list):
        raise _error("development.measurement.source_lanes is missing")
    matches = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        domain = row.get("domain")
        if isinstance(domain, dict) and domain.get("lane_id") == lane_id:
            matches.append(domain.get("work_box"))
    if len(matches) != 1 or not isinstance(matches[0], dict):
        raise _error(f"development lane {lane_id!r} does not have one source work box")
    box = matches[0]
    if set(box) != {"left", "top", "right", "bottom"}:
        raise _error(f"development lane {lane_id!r} has an invalid source work box")
    values = tuple(box[name] for name in ("left", "top", "right", "bottom"))
    if any(type(value) is not int for value in values):
        raise _error(f"development lane {lane_id!r} source work box is not integral")
    width = box["right"] - box["left"]
    height = box["bottom"] - box["top"]
    if width <= 0 or height <= 0:
        raise _error(f"development lane {lane_id!r} source work box is empty")
    return width, height


def _replay_development_lane(
    lane: dict[str, Any],
    *,
    development: dict[str, Any],
    source_extent: WorkspaceExtent,
    read_proof: ReadProof,
    lane_path: str,
) -> None:
    phase = _read(read_proof, lane.get("phase_competition"), PhaseFitResult, f"{lane_path}.phase_competition")
    phase_input = _read(read_proof, lane.get("phase_input"), TemplatePhaseInput, f"{lane_path}.phase_input")
    cross_input = _read(read_proof, lane.get("cross_input"), TemplateCrossInput, f"{lane_path}.cross_input")
    recorded_work = _read(
        read_proof,
        lane.get("cross_registration_work"),
        CrossRegistrationWorkReceipt,
        f"{lane_path}.cross_registration_work",
    )
    observations = lane.get("observations")
    if not isinstance(observations, dict):
        raise _error(f"{lane_path}.observations is missing")
    raw_records = observations.get("raw_top_bottom_lines")
    binding_records = observations.get("registered_top_bottom_bindings")
    family_records = observations.get("cross_boundary_family_resolutions")
    if not isinstance(raw_records, list) or not isinstance(binding_records, list) or not isinstance(family_records, list):
        raise _error(f"{lane_path} omitted native Cross registration ledgers")
    raw = tuple(
        _read(read_proof, item, PhotoBoundaryObservation, f"{lane_path}.raw_top_bottom_lines[{index}]")
        for index, item in enumerate(raw_records)
    )
    if len({item.observation_id for item in raw}) != len(raw):
        raise _error(f"{lane_path}.raw_top_bottom_lines repeats an observation")
    all_bindings = tuple(
        _read(read_proof, item, CrossRoleBinding, f"{lane_path}.registered_top_bottom_bindings[{index}]")
        for index, item in enumerate(binding_records)
    )
    if len({item.observation_id for item in all_bindings}) != len(all_bindings):
        raise _error(f"{lane_path}.registered_top_bottom_bindings repeats an observation")
    raw_ids = {item.observation_id for item in raw}
    bindings_by_id = {item.observation_id: item for item in all_bindings}
    if raw_ids != raw_ids.intersection(bindings_by_id):
        raise _error(f"{lane_path}.registered_top_bottom_bindings lost a native raw observation")
    families = tuple(
        _read(
            read_proof,
            item,
            CrossBoundaryFamilyResolution,
            f"{lane_path}.cross_boundary_family_resolutions[{index}]",
        )
        for index, item in enumerate(family_records)
    )
    if recorded_work.raw_observation_count != len(raw):
        raise _error(f"{lane_path}.cross_registration_work changed raw observation count")
    native_bindings = tuple(
        replace(binding, photo_domain_support=None)
        for binding in all_bindings
        if binding.observation_id in raw_ids
    )
    base = RegisteredCrossEvidence(
        top_bindings=tuple(item for item in native_bindings if item.role == BoundaryRole.TOP),
        bottom_bindings=tuple(item for item in native_bindings if item.role == BoundaryRole.BOTTOM),
        observations=raw,
        fit_attempt_count=recorded_work.fit_attempt_count,
        registered_top_run_count=cross_input.registered_top_run_count,
        registered_bottom_run_count=cross_input.registered_bottom_run_count,
        family_resolutions=families,
        family_compatibility_evaluation_count=recorded_work.family_compatibility_evaluation_count,
        membership_receipt=recorded_work.membership,
        local_refinement_scope_count=recorded_work.local_refinement_scope_count,
        local_refinement_scopes=recorded_work.local_refinement_scopes,
        native_position_projection_count=recorded_work.native_position_projection_count,
        native_position_projection_vertex_count=recorded_work.native_position_projection_vertex_count,
        photo_domain_support_work=None,
        coherent_role_work=recorded_work.coherent_role_work,
    )
    if phase.status == PhaseFitStatus.RESOLVED and phase.best is not None:
        width_axis = (
            BoundaryAxis.Y
            if cross_input.boundary_axis == BoundaryAxis.X
            else BoundaryAxis.X
        )
        box_width, box_height = _lane_work_box(development, lane_id=lane["lane_id"])
        maximum_temporary_bytes = (
            MAXIMUM_PEAK_TEMPORARY_BYTES_PER_SOURCE_PIXEL * box_width * box_height
            + MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES
        )
        if 'photo_frame_registration_stage' in lane:
            from .photo_frame_report_validation import read_photo_frame_registration_stage
            stage = read_photo_frame_registration_stage(lane, read_proof=read_proof)
            source_width_chain_bytes = lane['measurement_work'][
                'source_width_chain_retained_bytes']
            measurement_work = _read(read_proof, lane['measurement_work'],
                TemplateMeasurementWorkReceipt, f'{lane["lane_id"]}.measurement_work')
            maximum_temporary_bytes = photo_frame_following_support_memory_bound(
                maximum_temporary_bytes, stage, measurement_work.late_stage_peak_temporary_bytes,
                phase.receipt.peak_temporary_bytes + source_width_chain_bytes,
                recorded_work.membership_cache_peak_temporary_bytes + source_width_chain_bytes,
                projection_snapshot_bytes=(0 if measurement_work.projection_snapshot_work is None else
                    measurement_work.projection_snapshot_work.retained_byte_bound))
        top_measurement, bottom_measurement = _read_measurements(
            development,
            lane_id=lane["lane_id"],
            read_proof=read_proof,
        )
        replayed = apply_native_photo_domain_support(
            base,
            fit=phase.best,
            direct=phase.direct_role_binding_authority,
            sequence_edges=phase_input.observations,
            top_measurement=top_measurement,
            bottom_measurement=bottom_measurement,
            source_extent=source_extent,
            width_axis=width_axis,
            maximum_assessments=cross_input.maximum_compatible_pairs,
            maximum_temporary_bytes=maximum_temporary_bytes,
        )
    else:
        replayed = base
        if recorded_work.photo_domain_support_work is not None:
            raise _error(
                f"{lane_path} retains photo-domain work for a non-resolved canonical phase"
            )
    if replayed.photo_domain_support_work != recorded_work.photo_domain_support_work:
        raise _error(f"{lane_path} changed its photo-domain work receipt")
    replayed_by_id = {
        item.observation_id: item
        for item in (*replayed.top_bindings, *replayed.bottom_bindings)
    }
    for observation_id in raw_ids:
        recorded = bindings_by_id[observation_id]
        actual = replayed_by_id.get(observation_id)
        if actual is None:
            raise _error(f"{lane_path} lost native binding {observation_id}")
        if replace(actual, photo_domain_support=None) != replace(recorded, photo_domain_support=None):
            raise _error(f"{lane_path} changed native binding facts while replaying photo support")
        if actual.photo_domain_support != recorded.photo_domain_support:
            raise _error(f"{lane_path} changed native binding photo proof {observation_id}")
    positive = any(
        item.photo_domain_support is not None
        for item in (*replayed.top_bindings, *replayed.bottom_bindings)
    )
    expected_role_ids = ()
    if positive:
        role_bindings = phase.best.role_bindings
        if any(binding is None for binding in role_bindings):
            raise _error(f"{lane_path} has positive photo support without a complete phase role mapping")
        expected_role_ids = tuple(binding.observation_id for binding in role_bindings)
    if cross_input.photo_support_role_observation_ids != expected_role_ids:
        raise _error(f"{lane_path} changed photo_support_role_observation_ids")


def validate_photo_domain_support(
    record: dict[str, Any],
    *,
    read_proof: ReadProof,
    source_extent: WorkspaceExtent,
) -> None:
    """Validate typed photo proofs and replay the canonical development stage.

    source_extent is the externally validated full source extent.  It is never
    inferred from a proof payload or from a lane work box.
    """

    if not isinstance(record, dict):
        raise _error("report root is not an object")
    if not isinstance(source_extent, WorkspaceExtent):
        raise _error("source_extent is not an externally validated WorkspaceExtent")
    _walk_photo_proofs(
        record,
        read_proof=read_proof,
        source_extent=source_extent,
    )
    geometry = record.get("photo_geometry")
    if isinstance(geometry, dict):
        lanes = geometry.get("lanes")
        if isinstance(lanes, list):
            for index, lane in enumerate(lanes):
                if isinstance(lane, dict):
                    _validate_external_best_support(
                        lane,
                        read_proof=read_proof,
                        source_extent=source_extent,
                        lane_path=f"photo_geometry.lanes[{index}]",
                    )
    development = record.get("development")
    if isinstance(development, dict):
        lanes = development.get("lanes")
        if not isinstance(lanes, list):
            raise _error("development.lanes is missing")
        for index, lane in enumerate(lanes):
            if not isinstance(lane, dict) or not isinstance(lane.get("lane_id"), str):
                raise _error(f"development.lanes[{index}] is invalid")
            _replay_development_lane(
                lane,
                development=development,
                source_extent=source_extent,
                read_proof=read_proof,
                lane_path=f"development.lanes[{index}]",
            )
