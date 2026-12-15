"""Replay complete typed native-Frame Cross and output certificates.

This helper consumes the original prepared lane and the independently supplied
source state/count and canonical outer placement.  It performs no pixel reads,
selection, or permission changes.  JSON reading belongs to report_validation.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterator
from dataclasses import fields, is_dataclass
from typing import Any, Protocol

from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.output_model import SequenceProjectionConstraintBasis
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossAnchorCompetition,
    CrossLongitudinalProjectionAuthority,
)
from x5crop.detection.photo_geometry.template_photo_frame_collection import (
    PhotoFrameCrossCollection,
    PhotoFrameCrossRegistrationStage,
    build_photo_frame_cross_collection,
    photo_frame_registration_budget,
    register_photo_frame_cross_stage,
    validate_photo_frame_collection_parent,
    validate_photo_frame_registration_parent,
)
from x5crop.detection.photo_geometry.template_photo_frame_measurement import (
    PhotoFrameMeasurementScope,
)
from x5crop.detection.photo_geometry.template_photo_frame_output import (
    PhotoFrameOutputAttempt,
    build_photo_frame_common_output,
)
from x5crop.detection.photo_geometry.template_placement import FormatPlacement
from x5crop.detection.photo_geometry.native_support_connection_model import NativeSupportConnectionConstraint
from x5crop.detection.photo_geometry.native_photo_material_membership import replay_photo_material_stage
from x5crop.detection.photo_geometry.native_stock_front_stage import stock_front_applicable, stock_front_width_limits
from x5crop.detection.photo_geometry.native_support_connections import (
    native_support_connections_applicable, validate_native_support_connection_replay,
)
from x5crop.detection.photo_geometry.native_stock_partition import NativeStockPartition
from x5crop.detection.photo_geometry.native_contact_separator import NativeContactSeparatorRead
from x5crop.detection.photo_geometry.native_terminal_stock_protection import terminal_stock_protections
from x5crop.detection.photo_geometry.template_feasible_geometry import _divider_scene_limits
from x5crop.detection.photo_geometry.template_photo_frame_collection import resolved_frame_dividers
from x5crop.detection.photo_geometry.template_registration import cross_membership_storage_bound
from x5crop.run_local_identity import source_identity_scope

from .scoped_photo_exterior_validation import replay_scoped_photo_exterior
from .scoped_photo_stock_validation import replay_scoped_stock_front
from .scoped_photo_texture_validation import replay_scoped_photo_texture


class _PreparedReplayInput(Protocol):
    """The original prepared fields read by the production replay owners."""

    phase_competition: Any
    phase_input: Any
    cross_input: Any
    cross_competition: Any
    cross_registration_work: Any
    measurement_work: Any
    measurement_plan: Any
    measurement_sets: tuple
    sequence_edges: tuple
    source_frame_width_authority: Any
    top_cross_bindings: tuple
    bottom_cross_bindings: tuple
    output_slot_count: int
    width_axis: BoundaryAxis
    width_authority_px: Any
    height_authority_px: Any
    lane: Any
    base_cross_registration: Any
    raw_cross_observations: tuple
    cross_boundary_family_resolutions: tuple
    photo_frame_registration_stage: PhotoFrameCrossRegistrationStage | None
    scoped_texture_source_id: str
    scoped_texture_occupancy: Any
    sequence_polarity_views: Any


def _walk(value: Any, seen: set[int] | None = None) -> Iterator[Any]:
    """Visit typed public constructor fields, preserving every physical field."""
    if seen is None:
        seen = set()
    if id(value) in seen:
        return
    seen.add(id(value))
    yield value
    if is_dataclass(value) and not isinstance(value, type):
        for field in fields(value):
            if field.init:
                yield from _walk(getattr(value, field.name), seen)
    elif isinstance(value, tuple):
        for item in value:
            yield from _walk(item, seen)


def _same(recorded: Any, replayed: Any, path: str) -> None:
    """Compare the complete typed tree exactly, including identities and work."""
    if type(recorded) is not type(replayed):
        # Typed numeric fields may arrive from JSON as integral numbers.  This
        # is exact numerical equality; bool is never an integer work receipt.
        if type(recorded) not in (int, float) or type(replayed) not in (int, float):
            raise ValueError(f"photo-frame output replay changed {path} type")
    if is_dataclass(replayed) and not isinstance(replayed, type):
        for field in fields(replayed):
            if field.init:
                _same(getattr(recorded, field.name), getattr(replayed, field.name), f"{path}.{field.name}")
    elif isinstance(replayed, tuple):
        if len(recorded) != len(replayed):
            raise ValueError(f"photo-frame output replay changed {path} length")
        for index, (saved, actual) in enumerate(zip(recorded, replayed, strict=True)):
            _same(saved, actual, f"{path}[{index}]")
    elif recorded != replayed:
        raise ValueError(f"photo-frame output replay changed {path}")


def _longitudinal_key(authority: CrossLongitudinalProjectionAuthority):
    if authority.authority_id == "cross-longitudinal-projection:unavailable":
        return None
    return ("cross-longitudinal-projection", (
        *map(str, authority.supporting_observation_ids),
        authority.template_domain_count,
        repr(authority.candidate_support_domains_px),
        repr(authority.supported_domain_ordinals_by_candidate),
    ))


def _geometry_key(geometry: SourceScanGeometry):
    return (geometry.frame_spec.identity_fields, geometry.scale_authority, geometry.width_state.vertices,
            geometry.height_state.vertices, geometry.width_state.observation_ids,
            geometry.height_state.observation_ids)


def _registered_keys(prepared, collection, attempt, source_geometry, outer_placement, divider_ordinals=None):
    """Restore names only for independently recomputable production keys.

    Reserving original names also prevents a missing saved member from gaining
    an accidental match through a fresh allocator ordinal.  Original inputs
    retain their identities; no generic ID stripping or ordinal mapping occurs.
    """
    base = getattr(prepared, 'base_cross_registration', None)
    if base is not None and base.anchor_competitions:
        raise ValueError("native Frame replay received a global alternative-anchor parent")
    original = (prepared.phase_competition, prepared.phase_input,
        prepared.cross_input, prepared.cross_competition, prepared.cross_registration_work,
        prepared.measurement_work, prepared.measurement_plan, prepared.measurement_sets,
        prepared.sequence_edges, prepared.source_frame_width_authority,
        prepared.top_cross_bindings, prepared.bottom_cross_bindings,
        getattr(prepared, "base_cross_registration", None),
        source_geometry, outer_placement, prepared.lane)
    original_values = tuple(_walk(original))
    reserved = {value for value in original_values if isinstance(value, str)}
    original_keys = {}
    for value in original_values:
        if isinstance(value, CrossLongitudinalProjectionAuthority):
            key = _longitudinal_key(value)
            if key is not None:
                previous = original_keys.setdefault(value.authority_id, key)
                if previous != key:
                    raise ValueError("photo-frame output replay original identity aliases different physical keys")
    keys: dict[tuple[str, tuple[Hashable, ...]], str] = {}
    names: dict[str, tuple[str, tuple[Hashable, ...]]] = {}

    def add(prefix, parts, identity):
        key = (prefix, parts)
        if (identity in reserved and original_keys.get(identity) != key
                or key in keys and keys[key] != identity
                or identity in names and names[identity] != key):
            raise ValueError("photo-frame output replay identity aliases or renames a physical key")
        keys[key] = identity
        names[identity] = key

    for value in _walk((collection, attempt)):
        if isinstance(value, CrossAnchorCompetition):
            if not value.competition_id.startswith("photo-frame-anchor-competition:"):
                raise ValueError("photo-frame output replay changed an anchor competition identity")
            # Scope-owned parent IDs are deterministic namespaces, never a
            # source-wide allocator key or a freely renamed native identity.
        elif isinstance(value, PhotoFrameMeasurementScope):
            add(value.identity_prefix, value.identity_key, value.scope_id)
        elif isinstance(value, CrossLongitudinalProjectionAuthority):
            key = _longitudinal_key(value)
            if key is not None:
                add(*key, value.authority_id)
        elif isinstance(value, NativeSupportConnectionConstraint):
            add('native-support-connection', (value.source_id, value.observation_id, value.trace_intervals_px),
                value.connection_id)
    common = None if attempt is None else attempt.common_output
    if common is not None:
        calibration = common.native_photo_height_calibration
        if calibration is not None:
            add("source-scan-geometry", _geometry_key(calibration.source_geometry),
                calibration.source_geometry.geometry_id)
        size_proof=common.native_photo_output_size_proof
        if size_proof is not None:
            add('source-scan-geometry',_geometry_key(size_proof.sizing_source_geometry),
                size_proof.sizing_source_geometry.geometry_id)
        placements = {placement.placement_id: placement for placement in common.placements}
        if len(placements) != len(common.placements):
            raise ValueError("photo-frame output replay repeats a member placement identity")
        ownership={common.placements[index].placement_id:assessment.registration.scope
            for indices,assessment in zip(common.frame_member_indices,collection.assessments,strict=True)
            for index in indices}
        for placement in common.placements:
            scope = ownership[placement.placement_id]
            if not isinstance(scope, PhotoFrameMeasurementScope):
                raise ValueError("photo-frame output replay lost a member measurement scope")
            add("photo-frame-member-placement", (
                scope.scope_id, placement.source_scan_geometry.geometry_id, placement.cross_fit),
                placement.placement_id)
        add("photo-frame-common-output", (tuple(placement.placement_id for placement in common.placements),),
            common.placement_id)
        scene_dividers = resolved_frame_dividers(collection, divider_ordinals)
        for output in common.output_footprints:
            for native in output.members:
                placement = placements[native.envelope.placement_id]
                scope = placement.photo_frame_measurement_scope
                authority = placement.global_lattice_authority
                basis = (SequenceProjectionConstraintBasis.MODEL_INTERVALS if authority is None
                         else SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY)
                constraints = (() if authority is None
                    else tuple(item.constraint_id for item in authority.constraints))
                scene_limits = _divider_scene_limits(placement, scene_dividers)
                add("joint-placement-projection", (placement.placement_id, basis.value, constraints,
                    *(() if scope is None else (scope.scope_id, scope.domain.frame_ordinal)),
                    *(() if not scene_limits else (scene_limits,)),
                    *(() if not placement.native_support_connections else
                      (tuple(c.connection_id for c in placement.native_support_connections),))), native.envelope.projection_id)
                add("template-output-footprint", (placement.placement_id, native.envelope.lane_ordinal),
                    native.geometry_id)
            add("common-h-footprint", (*sorted(native.geometry_id for native in output.members),
                *(() if size_proof is None else (size_proof.sizing_source_geometry.geometry_id,))),
                output.geometry_id)
    return reserved, tuple((prefix, parts, identity) for (prefix, parts), identity in keys.items())


def _replay_registration_stage(prepared, saved_stage):
    """Rebuild the pre-membership budget and original raw registration."""
    from x5crop.detection.photo_geometry.model import QueryPurpose
    from x5crop.detection.photo_geometry.template_runtime_model import photo_frame_early_live_temporary_bytes

    validate_photo_frame_registration_parent(prepared, saved_stage)
    original, measurement = prepared.cross_input, prepared.measurement_work
    top = next(item for item in prepared.measurement_sets if item.query.purpose == QueryPurpose.TOP_CORRIDOR)
    bottom = next(item for item in prepared.measurement_sets if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR)
    budget = photo_frame_registration_budget(frame_count=prepared.output_slot_count,
        registration=prepared.base_cross_registration,
        maximum_registered_runs_per_role=original.maximum_registered_runs_per_role,
        maximum_fitted_observations=original.maximum_fitted_observations,
        maximum_compatible_pairs=original.maximum_compatible_pairs,
        maximum_evaluated_fits=original.maximum_evaluated_fits,
        maximum_temporary_bytes=prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
        maximum_coherent_role_value_visits=max(0,
            prepared.measurement_plan.pixel_bounds.max_pixel_queries
            - measurement.pixel_query_count - measurement.peak_source_value_visit_bound
            + measurement.photo_frame_cross_role_value_visit_bound
            + (0 if measurement.coarse_native_association_work is None else
               measurement.coarse_native_association_work.value_visit_bound)
            + (0 if measurement.native_continuity_work is None else
               measurement.native_continuity_work.value_visit_bound
               + measurement.native_continuity_work.pixel_query_count)),
        prior_peak_temporary_bytes=photo_frame_early_live_temporary_bytes(measurement,
            prepared.phase_competition.receipt.peak_temporary_bytes, prepared.base_cross_registration),
        following_reserved_temporary_bytes=cross_membership_storage_bound(
            prepared.base_cross_registration, top, bottom))
    replayed = register_photo_frame_cross_stage(phase=prepared.phase_competition,
        source_width_authority=prepared.source_frame_width_authority,
        sequence_edges=prepared.sequence_edges, measurement_sets=prepared.measurement_sets,
        source_extent=prepared.phase_input.source_domain.source_extent,
        width_axis=prepared.width_axis, budget=budget, separator_rails=measurement.native_separator_rail_stage)
    _same(saved_stage, replayed, "registration_stage")
    return replayed


def validate_photo_frame_registration_replay(
    prepared: _PreparedReplayInput, saved_stage: PhotoFrameCrossRegistrationStage,
) -> None:
    """Replay retained early work even when the final output uses global Cross.

    The registration owner consumes the retained native phase facts directly;
    a later phase downgrade never changes the final phase/Gate qualification.
    """
    try:
        if not isinstance(saved_stage, PhotoFrameCrossRegistrationStage):
            raise ValueError("photo-frame registration replay requires a typed stage")
        reserved, keys = _registered_keys(prepared, saved_stage, None,
            getattr(prepared, "source_scan_geometry", None), None)
        with source_identity_scope(reserved_ids=reserved, registered_keys=keys):
            _replay_registration_stage(prepared, saved_stage)
    except (AttributeError, IndexError, KeyError, TypeError, OverflowError, StopIteration) as error:
        raise ValueError("photo-frame registration replay has malformed typed provenance") from error


def validate_photo_frame_output_replay(
    prepared: _PreparedReplayInput,
    saved_collection: PhotoFrameCrossCollection,
    saved_attempt: PhotoFrameOutputAttempt | None,
    *,
    source_geometry: SourceScanGeometry,
    source_output_count: int,
    layout: str,
    outer_placement: FormatPlacement | None,
    additional_retained_temporary_bytes: int = 0,
    collection_only: bool = False,
    verify_scoped_exterior: bool = False,
    native_stock_partition: NativeStockPartition | None = None,
    native_contact_separator_reads: tuple[NativeContactSeparatorRead, ...] = (),
    divider_ordinals=None,
) -> PhotoFrameCrossCollection | None:
    """Reproduce every Frame interpretation, work receipt, and fixed window.

    ``source_geometry`` precedes this native-H attempt. ``source_output_count``
    is the caller-validated count of the entire source, including other lanes.
    ``outer_placement`` must be independently reconstructed from the original
    unscoped canonical phase/Cross, rather than read from the saved common proof.
    An incomplete collection has no output attempt and accepts only ``None``.
    ``collection_only`` replays measurements and work without claiming Frame
    output authority, including for a complete collection. Extra retained
    bytes are supplied by the caller's independently validated earlier stage;
    they consume the unchanged source allowance.
    ``native_stock_partition`` is the optional typed original-stock proof.  It
    is passed unchanged to the same production output collector so replay
    cannot substitute a template-derived exterior measurement.
    """
    try:
        if (not isinstance(saved_collection, PhotoFrameCrossCollection)
                or saved_attempt is not None and not isinstance(saved_attempt, PhotoFrameOutputAttempt)
                or not isinstance(source_geometry, SourceScanGeometry)
                or type(source_output_count) is not int or source_output_count <= 0
                or type(additional_retained_temporary_bytes) is not int or additional_retained_temporary_bytes<0
                or type(collection_only) is not bool or collection_only and saved_attempt is not None
                or layout not in ("horizontal", "vertical")
                or outer_placement is not None and (not isinstance(outer_placement, FormatPlacement)
                    or outer_placement.photo_frame_measurement_scope is not None)
                or native_stock_partition is not None and not isinstance(native_stock_partition, NativeStockPartition)
                or type(native_contact_separator_reads) is not tuple
                or any(not isinstance(item, NativeContactSeparatorRead)
                       for item in native_contact_separator_reads)):
            raise ValueError("photo-frame output replay requires typed original source and proof roots")
        if native_stock_partition is not None:
            source = prepared.phase_input.source_domain.source_extent
            expected_shape = ((source.width, source.height)
                              if prepared.width_axis == BoundaryAxis.X
                              else (source.height, source.width))
            if (prepared.scoped_texture_source_id is not None
                    and native_stock_partition.source_id != prepared.scoped_texture_source_id
                or native_stock_partition.lane_id != prepared.lane.domain.lane_id
                or native_stock_partition.width_axis != prepared.width_axis
                or native_stock_partition.source_shape != expected_shape
                or native_stock_partition.direction != prepared.phase_competition.template.direction
                or len(native_stock_partition.partition.compartments) != prepared.output_slot_count):
                raise ValueError("photo-frame output replay borrowed another original stock partition")
        validate_photo_frame_collection_parent(prepared, saved_collection,
            additional_retained_temporary_bytes=additional_retained_temporary_bytes)
        reserved, keys = _registered_keys(prepared, saved_collection, saved_attempt,
                                          source_geometry, outer_placement, divider_ordinals)
        with source_identity_scope(reserved_ids=reserved, registered_keys=keys):
            saved_stage = saved_collection.early_registration_stage
            prepared_stage = getattr(prepared, "photo_frame_registration_stage", None)
            if saved_stage is not None and prepared_stage is not None:
                _same(prepared_stage, saved_stage, "prepared.registration_stage")
            if saved_stage is None:
                saved_stage = prepared_stage
            registration_stage = (None if saved_stage is None
                                  else _replay_registration_stage(prepared, saved_stage))
            work = prepared.cross_registration_work
            from x5crop.detection.photo_geometry.template_runtime_model import template_pre_frame_live_temporary_bytes
            prior_peak=template_pre_frame_live_temporary_bytes(prepared)+additional_retained_temporary_bytes
            replayed = build_photo_frame_cross_collection(
                phase=prepared.phase_competition,
                source_width_authority=prepared.source_frame_width_authority,
                sequence_edges=prepared.sequence_edges,
                measurement_sets=prepared.measurement_sets,
                source_extent=prepared.phase_input.source_domain.source_extent,
                width_axis=prepared.width_axis,
                original_cross_input=prepared.cross_input,
                original_cross=prepared.cross_competition,
                original_registration_work=work,
                coarse_bindings=tuple(binding for binding in (
                    *prepared.top_cross_bindings, *prepared.bottom_cross_bindings)
                    if binding.coarse_side_fact is not None),
                maximum_temporary_bytes=prepared.measurement_plan.pixel_bounds.max_peak_temporary_bytes,
                maximum_coherent_role_value_visits=max(0,
                    prepared.measurement_plan.pixel_bounds.max_pixel_queries
                    - prepared.measurement_work.pixel_query_count
                    - prepared.measurement_work.peak_source_value_visit_bound),
                prior_peak_temporary_bytes=prior_peak,
                registration_stage=registration_stage,
                separator_rails=prepared.measurement_work.native_separator_rail_stage,
            )
            replayed = replay_photo_material_stage(replayed, prepared.measurement_sets, saved_collection.material_membership)
            if saved_collection.scoped_texture is not None:
                replayed = replay_scoped_photo_texture(
                    replayed, saved_collection.scoped_texture, prepared.measurement_sets,
                    prepared.phase_input.separator_bands, prepared.scoped_texture_source_id,
                    prepared.phase_input.source_domain.source_extent, prepared.scoped_texture_occupancy,
                )
            if verify_scoped_exterior or saved_collection.scoped_exterior is not None:
                replayed = replay_scoped_photo_exterior(replayed, saved_collection.scoped_exterior,
                    prepared.measurement_sets, prepared.scoped_texture_source_id,
                    prepared.phase_input.source_domain.source_extent, prepared.scoped_texture_occupancy)
            frame_output_inputs = dict(phase=prepared.phase_competition, source_geometry=source_geometry,
                lane=prepared.lane, layout=layout, width_authority_px=prepared.width_authority_px,
                height_authority_px=prepared.height_authority_px, outer_placement=outer_placement,
                source_output_count=source_output_count, native_stock_partition=native_stock_partition,
                terminal_stock_protections=terminal_stock_protections(prepared.phase_input.source_domain),
                contact_separator_reads=native_contact_separator_reads, divider_ordinals=divider_ordinals)
            if verify_scoped_exterior or saved_collection.scoped_stock_front is not None:
                polarity = getattr(prepared, 'sequence_polarity_views', None)
                bands = prepared.phase_input.separator_bands
                occupancy = prepared.scoped_texture_occupancy
                width_limited = ()
                if stock_front_applicable(replayed, polarity, bands, occupancy):
                    with source_identity_scope():
                        preview = build_photo_frame_common_output(replayed, **frame_output_inputs)
                    width_limited = stock_front_width_limits(preview.common_output, replayed)
                replayed = replay_scoped_stock_front(replayed, saved_collection.scoped_stock_front,
                    prepared.measurement_sets, polarity, bands, prepared.scoped_texture_source_id,
                    prepared.phase_input.source_domain.source_extent, occupancy, width_limited)
            _same(saved_collection, replayed, "collection")
            if collection_only:
                return replayed
            if not replayed.complete:
                if saved_attempt is not None:
                    raise ValueError("photo-frame output replay retained an output attempt for an incomplete collection")
                return
            if saved_attempt is None:
                raise ValueError("photo-frame output replay omitted the complete collection's output attempt")
            support = saved_attempt.support_connection_evidence
            if (support is not None) != native_support_connections_applicable(prepared, replayed):
                raise ValueError('photo-frame output replay omitted or invented the source connection stage')
            if support is not None:
                validate_native_support_connection_replay(support, prepared, replayed,
                    additional_retained_temporary_bytes=additional_retained_temporary_bytes)
            exterior = None if saved_attempt.common_output is None else saved_attempt.common_output.exterior_cross_stage
            contact = saved_attempt.partial_contact_stage
            exterior_args = {}
            from x5crop.detection.photo_geometry.native_frame_contact_stage import replay_native_frame_contacts
            from x5crop.detection.photo_geometry.native_support_connections import (
                NativeSupportConnectionBudget, native_support_connection_budget,
            )

            budget = native_support_connection_budget(prepared,replayed,
                additional_retained_temporary_bytes=additional_retained_temporary_bytes)
            remaining = max(0, budget.maximum_value_visits -
                            (0 if support is None else support.work.source_visit_bound))
            prior = budget.prior_retained_byte_bound + (0 if support is None else support.work.retained_bytes)
            replay_native_frame_contacts(contact, prepared, replayed, prepared.scoped_texture_source_id,
                                        NativeSupportConnectionBudget(remaining, budget.maximum_temporary_bytes, prior))
            if exterior is not None:
                from x5crop.detection.photo_geometry.native_exterior_cross_support import ExteriorCrossReplay

                capture = ExteriorCrossReplay(exterior)
                exterior_args = {
                    "exterior_source_id": exterior.source_id,
                    "exterior_observe": lambda _width, frame, anchor, plan, **evidence: capture.observe(
                        frame, anchor, plan, **evidence),
                    "exterior_value_visit_bound": remaining,
                    "exterior_prior_retained_bytes": prior,
                }
            actual_attempt = build_photo_frame_common_output(replayed, **frame_output_inputs,
                support_connection_evidence=support, partial_contact_stage=contact, **exterior_args)
            if exterior is not None:
                capture.finish()
            _same(saved_attempt, actual_attempt, "attempt")
    except (AttributeError, IndexError, KeyError, TypeError, OverflowError, StopIteration) as error:
        raise ValueError("photo-frame output replay has malformed typed provenance") from error
