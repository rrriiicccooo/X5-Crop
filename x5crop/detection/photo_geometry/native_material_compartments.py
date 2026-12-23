"""Replay source compartments from measured transverse material barriers."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_exterior_cross_support import NATIVE_CODE, _signed_flank_contrast
from .observation_types import BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeMaterialCompartment:
    ordinal: int
    source_normal_extent_px: FiniteInterval
    original_trace_bounds: tuple[tuple[int, FiniteInterval], ...]
    witness_indices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class NativeCompartmentUnassignedWitness:
    witness_index: int
    intersected_ordinals: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class NativeMaterialPartition:
    compartments: tuple[NativeMaterialCompartment, ...]
    unassigned: tuple[NativeCompartmentUnassignedWitness, ...]


@dataclass(frozen=True, slots=True)
class NativeCompartmentRoleRefutation:
    role_index: int
    observation_id: ObservationId
    trace: int
    native_position: FiniteInterval
    possible_photo_position: FiniteInterval
    confirmed_face_observation_id: ObservationId | None = None
    opposite_face_id: ObservationId | None = None

    def __post_init__(self):
        if self.opposite_face_id is not None and (
                not isinstance(self.opposite_face_id, ObservationId) or self.opposite_face_id == self.observation_id
                or self.confirmed_face_observation_id is not None
                or not (self.native_position.maximum < self.possible_photo_position.minimum
                        or self.native_position.minimum > self.possible_photo_position.maximum)):
            raise ValueError("opposite stock face requires a distinct peer and strictly disjoint domains")


def _connection_measurements_at_trace(connection, trace) -> tuple[FiniteInterval, ...]:
    if trace not in connection.trace_coordinates_px:
        return ()
    index = connection.trace_coordinates_px.index(trace)
    return (connection.trace_position_intervals_px[index],
            *connection.localization_enclosure_intervals_px[index:index + 1])


def refute_material_compartment_role(
    compartments, direction, role_index, original_edge, original_direct_positions_by_trace,
    binding_variants, *, native_transition_guard_px, certified_material_edge_ids=(), confirmed_face=None,
    wall_limits=None, model_positions=(), require_wall_limits=False,
) -> NativeCompartmentRoleRefutation | None:
    """Compare a complete raw bound role with its proved photo's reachable domain."""
    if (direction not in (-1, 1) or not 0 <= role_index < 2 * len(compartments)
            or not isinstance(original_edge, BoundaryEdgeObservation)
            or not (original_edge.measurement_basis in (
                    BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
                or original_edge.measurement_basis == BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL
                and original_edge.observation_id in certified_material_edge_ids)
            or original_edge.full_direction_interval_degrees is None
            or not binding_variants or native_transition_guard_px < 0):
        return None
    identity = original_edge.observation_id
    if any(item is None or item.observation_id != identity for item in binding_variants):
        return None
    ordinal = role_index // 2
    component = compartments[ordinal if direction > 0 else len(compartments) - 1 - ordinal]
    protection = original_edge.position_protection_interval_px
    native = original_edge.effective_full_position_interval_px
    if protection is not None:
        native = FiniteInterval(min(native.minimum, protection.minimum), max(native.maximum, protection.maximum))
    direction_interval = original_edge.full_direction_interval_degrees
    angle = max(SPEC.maximum_measurable_line_angle_degrees,
                abs(direction_interval.minimum), abs(direction_interval.maximum))
    connection = original_edge.sequence_connection_constraint
    if wall_limits and (confirmed_face is not None
            or original_edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE
            or original_edge.raw_evidence_group_id is not None or connection is not None
            or original_edge.physical_line_region is None
            or len(original_direct_positions_by_trace) != len(original_edge.transition_ids)
            or set(original_direct_positions_by_trace) != set(original_edge.trace_coordinates_px)
            or any((line := item.line_evidence) is None or line.observation_id != identity
                   or line.physical_line_region != original_edge.physical_line_region
                   or line.physical_position_offset_px != FiniteInterval.exact(0.)
                   or line.sequence_connection_constraint is not None for item in binding_variants)):
        wall_limits = None
    if require_wall_limits and (not wall_limits or len(model_positions) != len(binding_variants)):
        return None
    for trace, possible in component.original_trace_bounds:
        raw_point = original_direct_positions_by_trace.get(trace)
        if raw_point is None or trace not in original_edge.trace_coordinates_px:
            continue
        face_id = None
        if confirmed_face is not None:
            face_id, face_bounds, face_traces = confirmed_face
            if trace not in face_traces or face_id == identity:
                continue
            possible = face_bounds
        local = None if not wall_limits else wall_limits.get(trace)
        if require_wall_limits and local is None:
            continue
        if local is not None:
            possible = local
        guarded = FiniteInterval(possible.minimum - native_transition_guard_px,
                                 possible.maximum + native_transition_guard_px)
        if raw_point.minimum <= guarded.maximum and guarded.minimum <= raw_point.maximum:
            continue
        trace_domain = FiniteInterval(trace - .5, trace + .5)
        broad_direction = FiniteInterval(-angle, angle)
        projected = native_sequence_projection(native, broad_direction,
            original_edge.reference_trace_px, original_edge.physical_line_region, trace_domain)
        intervals = [projected, raw_point]
        if connection is not None:
            intervals.append(native_sequence_projection(connection.position_protection_interval_px, broad_direction,
                original_edge.reference_trace_px, connection.physical_line_region, trace_domain))
            intervals.extend(_connection_measurements_at_trace(connection, trace))
        for version, item in enumerate(binding_variants):
            evidence = item.line_evidence
            if evidence is None or evidence.reference_trace_px != original_edge.reference_trace_px:
                break
            fit_direction = evidence.fit_direction_interval_degrees
            fit_angle = max(angle, abs(fit_direction.minimum), abs(fit_direction.maximum))
            if local is not None and model_positions:
                intervals.append(native_sequence_projection(model_positions[version],
                    FiniteInterval(-fit_angle, fit_angle), evidence.reference_trace_px, None, trace_domain))
            intervals.append(native_sequence_projection(item.full_position_interval_px,
                FiniteInterval(-fit_angle, fit_angle), evidence.reference_trace_px,
                evidence.physical_line_region, trace_domain))
            if evidence.sequence_connection_constraint is not None:
                link = evidence.sequence_connection_constraint
                intervals.append(native_sequence_projection(link.position_protection_interval_px,
                    FiniteInterval(-fit_angle, fit_angle), evidence.reference_trace_px,
                    link.physical_line_region, trace_domain))
                intervals.extend(_connection_measurements_at_trace(link, trace))
        else:
            envelope = FiniteInterval(min(value.minimum for value in intervals),
                                      max(value.maximum for value in intervals))
            if envelope.maximum < guarded.minimum or guarded.maximum < envelope.minimum:
                return NativeCompartmentRoleRefutation(role_index, identity, trace, envelope, guarded, face_id)
    return None


def observe_material_side_bridge(
    row, exterior, material, original_side_interval, *, short_kernel, long_kernel,
) -> FiniteInterval | None:
    """Connect two measured components using only intervening native response."""
    if (row.dtype != np.uint16 or row.ndim != 2 or row.shape[1] != 3
            or exterior.shape != material.shape or exterior.shape != row.shape[:1]
            or exterior.dtype != np.bool_ or material.dtype != np.bool_
            or not 0 < short_kernel <= long_kernel):
        return None
    if not len(row):
        return None
    # An all-true exterior or all-false material also gives index zero,
    # which cannot have a valid two-sided transition.
    first = int(exterior.argmin())
    material_first = int(material.argmax())
    count = material_first-first
    # The last exterior pixel occurs in every left flank. The first
    # material pixel enters every right flank iff count < long_kernel.
    if not (0 < count <= short_kernel and count < long_kernel
            and long_kernel <= first <= material_first-1 <= len(row)-long_kernel):
        return None
    observed = FiniteInterval(first-1.5, material_first+.5)
    if not (original_side_interval.minimum <= observed.minimum and observed.maximum <= original_side_interval.maximum):
        return None
    # Remove the common prefix only when twice the entire original
    # uint16 column sum is exact in float64. Each side retains every tap.
    exact = 2*len(row)*65535 <= 2**53
    for kernel in (short_kernel, long_kernel):
        origin = first-kernel if exact else 0
        stop = material_first-1+kernel
        response = _signed_flank_contrast(row[origin:stop, None, :], kernel)
        offset = first-kernel-origin
        if not np.all(response[offset:offset+count, 0] >= NATIVE_CODE):
            return None
    return observed


def observe_material_compartments(source_shape, barriers, trace_positions, content_witnesses, *,
                                  trace_guard_px, expected_photo_count, work_budget):
    result = observe_material_partition(source_shape, barriers, trace_positions, content_witnesses,
        trace_guard_px=trace_guard_px, expected_photo_count=expected_photo_count, work_budget=work_budget,
        record_unassigned=False)
    return () if result is None else result.compartments


def observe_material_partition(
    source_shape,
    barriers,
    trace_positions,
    content_witnesses,
    *,
    trace_guard_px,
    expected_photo_count,
    work_budget,
    record_unassigned=True,
):
    """Treat unmeasured pixels as open and keep the complete source domain per trace.

    Each barrier is a verified raw mask with its first source normal index.
    Raster axes are normal (long axis) and transverse (short axis).
    Witness boxes are supplied in the same axes, with x transverse and y normal.
    """
    height, width = source_shape
    if (len(barriers) != expected_photo_count - 1 or not barriers or not content_witnesses
            or height < 2 or width < 2 or trace_guard_px < 0
            or tuple(sorted(set(trace_positions))) != trace_positions or not trace_positions
            or trace_positions[0] - trace_guard_px < 0 or trace_positions[-1] + trace_guard_px >= width):
        return None

    cut_intervals = []
    prior_stop = 0
    for first, boundary in barriers:
        stop = first + len(boundary)
        if (boundary.dtype != np.bool_ or boundary.ndim != 2 or boundary.shape[1] != width
                or not prior_stop < first < stop < height):
            return None
        cut_intervals.append((first, stop))
        prior_stop = stop
    number_of_rows = expected_photo_count + sum(stop - first for first, stop in cut_intervals)
    raster_pixels = number_of_rows * width
    trace_visits = number_of_rows * (2 * trace_guard_px + 1) * len(trace_positions)
    witness_visits = 0
    for witness, region in content_witnesses:
        if (not isinstance(witness, Box)
                or not (0 <= witness.left < witness.right <= width and 0 <= witness.top < witness.bottom <= height)
                or region not in (0, 1, 2)):
            return None
        witness_visits += witness.width * witness.height
    from .native_compartment_work import NativeCompartmentStage
    visits = (8 + 4 * expected_photo_count) * raster_pixels + 8 * expected_photo_count * trace_visits + 8 * witness_visits
    witness_storage = 128 + 16 * expected_photo_count if record_unassigned else 32
    retained = (8192 + witness_storage * len(content_witnesses)
                + 256 * expected_photo_count * len(trace_positions))
    if not work_budget.reserve(NativeCompartmentStage.APERTURE_COMPONENTS, visits,
            24 * raster_pixels + 128 * height + 256 * len(content_witnesses) + retained, retain=retained):
        return None

    # A fully open run of rows has the same connectivity as a single fully
    # open row. Keep its entire original domain for every trace projection.
    barrier_mask = np.zeros((number_of_rows, width), dtype=np.bool_)
    source_to_compact = np.empty(height, dtype=np.intp)
    compact_low = np.empty(number_of_rows, dtype=np.intp)
    compact_high = np.empty(number_of_rows, dtype=np.intp)
    normal_start = 0
    compact_start = 0
    empty_rows = []
    for (first, stop), (_, boundary) in zip(cut_intervals, barriers, strict=True):
        empty_rows.append(compact_start)
        source_to_compact[normal_start:first] = compact_start
        compact_low[compact_start], compact_high[compact_start] = normal_start, first - 1
        compact_start += 1
        size = stop - first
        compact_stop = compact_start + size
        barrier_mask[compact_start:compact_stop] = boundary
        source_to_compact[first:stop] = np.arange(compact_start, compact_stop)
        compact_low[compact_start:compact_stop] = np.arange(first, stop)
        compact_high[compact_start:compact_stop] = compact_low[compact_start:compact_stop]
        compact_start, normal_start = compact_stop, stop
    empty_rows.append(compact_start)
    source_to_compact[normal_start:] = compact_start
    compact_low[compact_start], compact_high[compact_start] = normal_start, height - 1

    components, _ = label(~barrier_mask, structure=np.ones((3, 3), dtype=np.bool_))
    ordered_labels = tuple(map(int, components[empty_rows, 0]))
    if len(set(ordered_labels)) != len(ordered_labels):
        return None
    by_label = {identity: ([], set()) for identity in ordered_labels}
    open_row_labels = dict(zip(empty_rows, ordered_labels, strict=True))
    ordinals = {identity: index for index, identity in enumerate(ordered_labels, 1)} if record_unassigned else {}
    unassigned = []
    for index, (witness, region) in enumerate(content_witnesses):
        first, last = int(source_to_compact[witness.top]), int(source_to_compact[witness.bottom - 1])
        identity = open_row_labels.get(first) if first == last else None
        if identity is None:
            covered = components[first:last + 1, witness.left:witness.right]
            identity = int(covered[0, 0])
            if identity not in by_label or not np.all(covered == identity):
                if not record_unassigned:
                    return None
                hits = {ordinals[label] for label in covered.flat if label in ordinals}
                unassigned.append(NativeCompartmentUnassignedWitness(index, tuple(sorted(hits))))
                continue
        assigned, regions = by_label[identity]
        assigned.append(index)
        regions.add(region)
    if any(regions != {0, 1, 2} for _, regions in by_label.values()):
        return None

    result = []
    for ordinal, identity in enumerate(ordered_labels, 1):
        occupied_rows = np.flatnonzero(np.any(components == identity, axis=1))
        source_interval = FiniteInterval(float(compact_low[occupied_rows[0]]) - .5,
                                         float(compact_high[occupied_rows[-1]]) + .5)
        bounds = []
        for trace in trace_positions:
            observed = np.flatnonzero(np.any(
                components[:, trace - trace_guard_px:trace + trace_guard_px + 1] == identity, axis=1))
            bounds.append((trace, FiniteInterval(float(compact_low[observed[0]]) - 0.5,
                                                  float(compact_high[observed[-1]]) + 0.5)))
        result.append(NativeMaterialCompartment(ordinal, source_interval, tuple(bounds), tuple(by_label[identity][0])))
    return NativeMaterialPartition(tuple(result), tuple(unassigned))
