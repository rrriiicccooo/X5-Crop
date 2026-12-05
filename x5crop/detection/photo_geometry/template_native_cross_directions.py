"""Metadata-only proof and replay of independent native Cross directions.

No shared direction is synthesized. Every original and effective native state,
the complete statistical position/direction box and all raw intervals protect
the full visible Frame span. An ordered result grants no W/H, role or Gate
authority. The complete TemplateCrossInput owner must still bind the original
measurement scope and its queries; a matching scope ID alone cannot do that.
"""

from __future__ import annotations

import hashlib
import math
import struct
from typing import TYPE_CHECKING

from ...domain import FiniteInterval, WorkspaceExtent
from .line_observations import PhysicalLineRegion
from .model import BoundaryAxis, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX
from .template_native_cross_direction_model import (
    IndependentNativeCrossDirectionProof,
    IndependentNativeCrossDirectionWorkBound,
)

if TYPE_CHECKING:
    from .template_cross_model import CrossRoleBinding
    from .template_photo_frame_measurement import PhotoFrameMeasurementScope


def _effective_region(binding: CrossRoleBinding) -> PhysicalLineRegion | None:
    constraint = binding.native_continuity_constraint
    if constraint is None:
        return binding.physical_line_region
    # CrossRoleBinding.__post_init__ already materializes and validates this
    # joint. Do not start a lazy clipping calculation from this pure proof.
    return constraint.__dict__.get("physical_line_region")


def independent_native_cross_direction_bounds(
    top: CrossRoleBinding,
    bottom: CrossRoleBinding,
) -> IndependentNativeCrossDirectionWorkBound:
    """Reserve O(V + R) visits, a fixed proof and fixed-size streaming scratch.

    V counts both original/effective joint vertices and R both raw ledgers.
    For a not-yet-materialized continuity joint, V_original + 2R_effective is
    the existing conservative vertex bound; planning never constructs a joint.
    UTF-8 encoding scratch is bounded by four bytes per borrowed ID character.
    This reservation covers a build or a complete verify (at most two replays),
    including failed qualification. Parent scope creation is charged separately.
    """
    from .template_cross_model import CrossRoleBinding

    if not isinstance(top, CrossRoleBinding) or not isinstance(bottom, CrossRoleBinding):
        raise TypeError("independent native work planning requires two typed bindings")
    vertices = raw_count = 0
    longest_identity = 0
    identity_characters = 0
    for binding in (top, bottom):
        original = binding.physical_line_region
        original_count = 0 if original is None else len(original.vertices)
        effective = _effective_region(binding)
        effective_count = (len(effective.vertices) if effective is not None else
                           original_count + 2 * len(binding.effective_trace_coordinates_px))
        vertices += original_count + effective_count
        raw_count += len(binding.trace_coordinates_px) + len(binding.effective_trace_coordinates_px)
        identities = (binding.run_id, binding.observation_id, binding.measurement_scope_id or "")
        constraint = binding.native_continuity_constraint
        if constraint is not None:
            identities += (constraint.association_id, constraint.query_id)
        for identity in identities:
            longest_identity = max(longest_identity, len(identity))
            identity_characters += len(identity)
    return IndependentNativeCrossDirectionWorkBound(
        value_visit_bound=1024 + 128 * (vertices + raw_count) + 8 * identity_characters,
        retained_byte_bound=4096,
        peak_temporary_byte_bound=16384 + 4 * longest_identity,
    )


def _binding_is_complete(binding: CrossRoleBinding, role: BoundaryRole, scope_id: str) -> bool:
    from .template_cross_model import CrossEvidence, CrossRoleBinding

    if (not isinstance(binding, CrossRoleBinding) or not isinstance(binding.role, BoundaryRole)
            or binding.role != role or not isinstance(binding.run_id, str)
            or binding.measurement_scope_id != scope_id
            or binding.evidence != CrossEvidence.DIRECT
            or not binding.has_aperture_role_authority
            or binding.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or not binding.effective_source_spanning_continuous
            or binding.conditional_family_ids or binding.enclosing_pair_id is not None
            or binding.coarse_side_fact is not None or binding.coarse_side_track is not None
            or binding.coarse_native_constraint is not None or binding.photo_domain_support is not None
            or not isinstance(binding.physical_line_region, PhysicalLineRegion)
            or not isinstance(_effective_region(binding), PhysicalLineRegion)):
        return False
    canonical = binding.canonical_direction_degrees
    fit = binding.fit_direction_interval_degrees
    full = binding.full_direction_interval_degrees
    observed = binding.observed_direction_interval_degrees
    maximum_native_angle = PHOTO_BOUNDARY_MEASUREMENT_SPEC.maximum_measurable_line_angle_degrees
    maximum_native_slope = math.tan(math.radians(maximum_native_angle))
    if (isinstance(canonical, bool) or not isinstance(canonical, (int, float))
            or not math.isfinite(canonical)
            or abs(canonical) > maximum_native_angle + LINE_REGION_ARITHMETIC_EPSILON_PX
            or any(not isinstance(interval, FiniteInterval) for interval in (fit, full, observed))
            or not fit.contains(canonical) or not full.contains(canonical)
            # Statistical endpoint uncertainty can exceed the native 4-degree
            # slope limit. Preserve it; only a tangent pole makes a finite
            # complete projection impossible in this coordinate chart.
            or any(interval.minimum <= -90.0 or interval.maximum >= 90.0
                   for interval in (fit, full, observed))):
        return False
    if any(abs(slope) > maximum_native_slope + LINE_REGION_ARITHMETIC_EPSILON_PX
           for region in (binding.physical_line_region, _effective_region(binding))
           for _, slope in region.vertices):
        return False
    return all(
        len(traces) >= SPATIAL_SUPPORT_REGION_COUNT and len(traces) == len(intervals)
        and all(type(trace) is int for trace in traces)
        for traces, intervals in (
            (binding.trace_coordinates_px, binding.trace_position_intervals_px),
            (binding.effective_trace_coordinates_px, binding.effective_trace_position_intervals_px),
        )
    )


def _binding_position_hull(binding: CrossRoleBinding, span: FiniteInterval,
                           reference: float) -> FiniteInterval | None:
    minimum = math.inf
    maximum = -math.inf

    def protect(value: float) -> None:
        nonlocal minimum, maximum
        minimum = min(minimum, value)
        maximum = max(maximum, value)

    # Preserve the full statistical box even when a narrower effective joint
    # exists. Original observed direction can only widen this protection.
    for position in (binding.coordinate_interval_px, binding.fit_interval_px, binding.full_interval_px):
        for direction in (binding.full_direction_interval_degrees,
                          binding.observed_direction_interval_degrees):
            for angle in (direction.minimum, direction.maximum):
                slope = math.tan(math.radians(angle))
                for trace in (span.minimum, span.maximum):
                    protect(position.minimum + slope * (trace - reference))
                    protect(position.maximum + slope * (trace - reference))
    for region in (binding.physical_line_region, _effective_region(binding)):
        for position, slope in region.vertices:
            for trace in (span.minimum, span.maximum):
                protect(position + slope * (trace - region.reference_trace_px))
    for traces, intervals in (
        (binding.trace_coordinates_px, binding.trace_position_intervals_px),
        (binding.effective_trace_coordinates_px, binding.effective_trace_position_intervals_px),
    ):
        for trace, interval in zip(traces, intervals, strict=True):
            if not span.contains(float(trace), epsilon=LINE_REGION_ARITHMETIC_EPSILON_PX):
                return None
            protect(interval.minimum)
            protect(interval.maximum)
    if not math.isfinite(minimum) or not math.isfinite(maximum):
        return None
    return FiniteInterval(minimum, maximum)


def _geometry_fingerprint(binding: CrossRoleBinding) -> str:
    """Stream the complete consumed geometry, retaining no raw/body copy."""
    digest = hashlib.sha256(b"independent-native-cross-direction-v1")

    def text(value: str) -> None:
        encoded = value.encode("utf-8")
        digest.update(struct.pack("!Q", len(encoded)))
        digest.update(encoded)

    def number(value: float) -> None:
        digest.update(struct.pack("!d", float(value)))

    def interval(value: FiniteInterval) -> None:
        number(value.minimum)
        number(value.maximum)

    for value in (binding.role.value, binding.run_id, binding.observation_id,
                  binding.measurement_scope_id, binding.evidence.value):
        text(value)
    for value in (binding.coordinate_interval_px, binding.fit_interval_px, binding.full_interval_px,
                  binding.fit_direction_interval_degrees, binding.full_direction_interval_degrees,
                  binding.observed_direction_interval_degrees):
        interval(value)
    for value in (binding.canonical_direction_degrees, binding.independent_support_region_count,
                  binding.source_spanning_continuous, binding.effective_source_spanning_continuous,
                  binding.role_authorized, binding.support_fraction,
                  binding.continuous_support_fraction, binding.fit_residual_px):
        number(value)
    constraint = binding.native_continuity_constraint
    number(constraint is not None)
    if constraint is not None:
        text(constraint.association_id)
        text(constraint.query_id)
    for region in (binding.physical_line_region, _effective_region(binding)):
        number(region.reference_trace_px)
        number(len(region.vertices))
        for position, slope in region.vertices:
            number(position)
            number(slope)
    for traces, intervals in (
        (binding.trace_coordinates_px, binding.trace_position_intervals_px),
        (binding.effective_trace_coordinates_px, binding.effective_trace_position_intervals_px),
    ):
        number(len(traces))
        for trace, position in zip(traces, intervals, strict=True):
            number(trace)
            interval(position)
    return digest.hexdigest()


def _build(top: CrossRoleBinding, bottom: CrossRoleBinding, *, scope_id: str,
           frame_ordinal: int, source_extent: WorkspaceExtent, width_axis: BoundaryAxis, span: FiniteInterval,
           reference: float) -> IndependentNativeCrossDirectionProof | None:
    if (not _binding_is_complete(top, BoundaryRole.TOP, scope_id)
            or not _binding_is_complete(bottom, BoundaryRole.BOTTOM, scope_id)
            or top.observation_id == bottom.observation_id):
        return None
    top_hull = _binding_position_hull(top, span, reference)
    bottom_hull = _binding_position_hull(bottom, span, reference)
    if (top_hull is None or bottom_hull is None
            or top_hull.maximum + LINE_REGION_ARITHMETIC_EPSILON_PX >= bottom_hull.minimum):
        return None
    return IndependentNativeCrossDirectionProof(
        measurement_scope_id=scope_id, frame_ordinal=frame_ordinal,
        source_extent=source_extent, width_axis=width_axis, sequence_span_px=span,
        lane_reference_trace_px=reference, top_observation_id=top.observation_id,
        bottom_observation_id=bottom.observation_id, top_position_hull_px=top_hull,
        bottom_position_hull_px=bottom_hull,
        top_geometry_fingerprint=_geometry_fingerprint(top),
        bottom_geometry_fingerprint=_geometry_fingerprint(bottom),
    )


def build_independent_native_cross_direction_proof(
    top: CrossRoleBinding,
    bottom: CrossRoleBinding,
    scope: PhotoFrameMeasurementScope | None,
) -> IndependentNativeCrossDirectionProof | None:
    """Prove full visible Frame order from two complete direct native bindings.

    The Frame outer hull, not its sampling interior or retained trace range,
    defines the span. Only the actual TIFF source extent clips that hull.
    """
    from .template_photo_frame_measurement import PhotoFrameMeasurementScope

    if scope is None:
        return None
    if not isinstance(scope, PhotoFrameMeasurementScope):
        raise TypeError("independent native directions require a typed Frame measurement scope")
    domain = scope.domain
    left, right = domain.projected_boundaries_px
    source_length = (domain.source_extent.width if domain.width_axis == BoundaryAxis.X
                     else domain.source_extent.height)
    low = max(left.minimum, -0.5)
    high = min(right.maximum, source_length - 0.5)
    if high <= low:
        return None
    return _build(top, bottom, scope_id=scope.scope_id, frame_ordinal=domain.frame_ordinal,
                  source_extent=domain.source_extent, width_axis=domain.width_axis,
                  span=FiniteInterval(low, high), reference=domain.common_interior_px.center)


def rebuild_independent_native_cross_direction_proof(
    top: CrossRoleBinding,
    bottom: CrossRoleBinding,
    proof: IndependentNativeCrossDirectionProof,
) -> IndependentNativeCrossDirectionProof | None:
    """Replay binding geometry against a proof's small retained span context.

    This can be used by CrossFit without importing its model here. It verifies
    parent IDs, measured directions, raw/joint geometry and exact bands. It
    deliberately does not authenticate the original scope: the complete input
    owner must additionally rebuild with build_independent_native_cross_direction_proof.
    """
    if not isinstance(proof, IndependentNativeCrossDirectionProof):
        raise TypeError("independent native direction replay requires its typed proof")
    return _build(top, bottom, scope_id=proof.measurement_scope_id,
                  frame_ordinal=proof.frame_ordinal, source_extent=proof.source_extent,
                  width_axis=proof.width_axis, span=proof.sequence_span_px,
                  reference=proof.lane_reference_trace_px)


def verify_independent_native_cross_direction_proof(
    proof: IndependentNativeCrossDirectionProof,
    top: CrossRoleBinding,
    bottom: CrossRoleBinding,
    *,
    scope: PhotoFrameMeasurementScope | None = None,
    lane_reference_trace_px: float | None = None,
) -> None:
    """Reject stale/tampered parents; optionally replay the full scope context.

    CrossFit passes its own reference trace. Producer/report pass their complete
    original scope as well; matching only the text scope ID is insufficient.
    """
    from .template_member_numeric_work import charge_native_direction_verification
    charge_native_direction_verification(top, bottom)
    expected = rebuild_independent_native_cross_direction_proof(top, bottom, proof)
    if expected != proof or (lane_reference_trace_px is not None
                             and lane_reference_trace_px != proof.lane_reference_trace_px):
        raise ValueError("independent native direction proof changed its binding geometry")
    if scope is not None and build_independent_native_cross_direction_proof(top, bottom, scope) != proof:
        raise ValueError("independent native direction proof changed its original Frame scope")
