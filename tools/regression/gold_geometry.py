"""Directional acceptance checks for the user-confirmed golden cohort."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

from tools.manual_annotation.model import CONFIRMABLE_LINE_REVIEW_BASES


GOLD_ACCEPTANCE_CONTRACT = (
    "x5crop_fixed_output_directional_minimum_acceptable_crop_v2"
)
FIXED_SIZE_MARGIN_RATIO_PER_SIDE = 0.03
_FIXED_SIZE_FIELDS = frozenset(
    {
        "source_geometry_id",
        "frame_width_px",
        "frame_height_px",
        "margin_ratio_per_side",
    }
)
FRAME_SIDES = frozenset(
    {"sequence_start", "sequence_end", "cross_low", "cross_high"}
)
NON_BLOCKING_INWARD_REVIEW_BASES = frozenset({"human_width_estimate"})


@dataclass(frozen=True)
class _FrameAccuracySides:
    inward_blocking: frozenset[str]
    sequence_axis: tuple[float, float]
    cross_axis: tuple[float, float]


def canonical_gold_point(
    geometry: dict[str, object],
    point: Sequence[float],
) -> tuple[float, float]:
    """Map one user-confirmed raw TIFF point into runtime canonical space."""

    if len(point) != 2:
        raise ValueError("gold point is malformed")
    coordinate_system = geometry.get("coordinate_system")
    if coordinate_system is None:
        # Lower-level synthetic callers may already provide canonical points.
        return float(point[0]), float(point[1])
    if not isinstance(coordinate_system, dict):
        raise ValueError("gold coordinate system is malformed")
    orientation = coordinate_system.get("orientation_mapping")
    matrix = (
        None
        if not isinstance(orientation, dict)
        else orientation.get("raw_to_canonical")
    )
    if (
        not isinstance(matrix, list)
        or len(matrix) != 3
        or any(not isinstance(row, list) or len(row) != 3 for row in matrix)
    ):
        raise ValueError("gold raw-to-canonical mapping is malformed")
    x, y = float(point[0]), float(point[1])
    homogeneous = (x, y, 1.0)
    transformed = tuple(
        sum(
            float(matrix[row][column]) * value
            for column, value in enumerate(homogeneous)
        )
        for row in range(3)
    )
    if not all(math.isfinite(value) for value in transformed) or abs(
        transformed[2]
    ) < 1.0e-12:
        raise ValueError("gold raw-to-canonical mapping is invalid")
    return (
        transformed[0] / transformed[2],
        transformed[1] / transformed[2],
    )


def _canonical_gold_geometry(
    geometry: dict[str, object],
) -> dict[str, object]:
    """Create the single canonical-coordinate view used for gold comparison."""

    canonical = dict(geometry)
    for key in ("shared_edges", "boundary_pool"):
        lines = geometry.get(key)
        if not isinstance(lines, list):
            continue
        canonical[key] = [
            {
                **line,
                "points_raw": [
                    list(canonical_gold_point(geometry, point))
                    for point in line["points_raw"]
                ],
            }
            for line in lines
        ]
    frames = geometry.get("frames")
    if isinstance(frames, list):
        canonical["frames"] = [
            {
                **frame,
                "polygon_source_pixel_center_coordinates": [
                    list(canonical_gold_point(geometry, point))
                    for point in frame[
                        "polygon_source_pixel_center_coordinates"
                    ]
                ],
            }
            for frame in frames
        ]
    return canonical


def _line_blocking_permissions(
    line: object,
    *,
    name: str,
) -> bool:
    if not isinstance(line, dict):
        raise ValueError(f"{name} is malformed")
    review_basis = line.get("review_basis")
    if (
        not isinstance(review_basis, str)
        or review_basis not in CONFIRMABLE_LINE_REVIEW_BASES
    ):
        raise ValueError(f"{name} review basis is invalid")
    return review_basis not in NON_BLOCKING_INWARD_REVIEW_BASES


def _line_axis(line: dict[str, object], *, name: str) -> tuple[float, float]:
    coordinates = _line_points(line, name=name)
    return _unit_vector(
        coordinates[1][0] - coordinates[0][0],
        coordinates[1][1] - coordinates[0][1],
    )


def _line_points(
    line: dict[str, object],
    *,
    name: str,
) -> tuple[tuple[float, float], tuple[float, float]]:
    points = line.get("points_raw")
    if (
        not isinstance(points, list)
        or len(points) != 2
        or any(not isinstance(point, list) or len(point) != 2 for point in points)
    ):
        raise ValueError(f"{name} points are malformed")
    coordinates = tuple(
        tuple(float(value) for value in point)
        for point in points
    )
    if any(not math.isfinite(value) for point in coordinates for value in point):
        raise ValueError(f"{name} points are malformed")
    return coordinates


def _line_midpoint(line: dict[str, object], *, name: str) -> tuple[float, float]:
    points = line.get("points_raw")
    if (
        not isinstance(points, list)
        or len(points) != 2
        or any(not isinstance(point, list) or len(point) != 2 for point in points)
    ):
        raise ValueError(f"{name} points are malformed")
    return (
        (float(points[0][0]) + float(points[1][0])) / 2.0,
        (float(points[0][1]) + float(points[1][1])) / 2.0,
    )


def _mean_line_axis(
    lines: Sequence[dict[str, object]],
    *,
    name: str,
) -> tuple[float, float]:
    axes = [_line_axis(line, name=name) for line in lines]
    reference = axes[0]
    aligned = [
        axis
        if axis[0] * reference[0] + axis[1] * reference[1] >= 0.0
        else (-axis[0], -axis[1])
        for axis in axes
    ]
    return _unit_vector(
        sum(axis[0] for axis in aligned),
        sum(axis[1] for axis in aligned),
    )


def _orient_axis(
    axis: tuple[float, float],
    toward: tuple[float, float],
) -> tuple[float, float]:
    return (
        axis
        if axis[0] * toward[0] + axis[1] * toward[1] >= 0.0
        else (-axis[0], -axis[1])
    )


def _accuracy_sides_by_frame(
    gold: dict[str, object],
    frames: Sequence[dict[str, object]],
) -> tuple[_FrameAccuracySides, ...]:
    if not all(
        key in gold for key in ("shared_edges", "boundary_pool", "slots")
    ):
        raise ValueError("gold directional evidence is incomplete")

    shared_edges = gold["shared_edges"]
    boundary_pool = gold["boundary_pool"]
    slots = gold["slots"]
    if (
        not isinstance(shared_edges, list)
        or len(shared_edges) != 2
        or not isinstance(boundary_pool, list)
        or not isinstance(slots, list)
    ):
        raise ValueError("gold directional evidence is malformed")

    pool_by_id: dict[str, dict[str, object]] = {}
    for line in boundary_pool:
        if not isinstance(line, dict):
            raise ValueError("gold boundary pool is malformed")
        line_id = line.get("line_id")
        if not isinstance(line_id, str) or not line_id or line_id in pool_by_id:
            raise ValueError("gold boundary identity is invalid")
        pool_by_id[line_id] = line

    slots_by_ordinal: dict[int, dict[str, object]] = {}
    for slot in slots:
        if not isinstance(slot, dict):
            raise ValueError("gold slot evidence is malformed")
        ordinal = slot.get("ordinal")
        if (
            not isinstance(ordinal, int)
            or isinstance(ordinal, bool)
            or ordinal <= 0
            or ordinal in slots_by_ordinal
        ):
            raise ValueError("gold slot ordinal is invalid")
        slots_by_ordinal[ordinal] = slot

    cross_inward: set[str] = set()
    for side, line in zip(
        ("cross_low", "cross_high"), shared_edges, strict=True
    ):
        blocks_inward = _line_blocking_permissions(
            line,
            name=f"gold {side}",
        )
        if blocks_inward:
            cross_inward.add(side)
    shared_sequence_axis = _mean_line_axis(
        shared_edges,
        name="gold shared edge",
    )
    low_midpoint = _line_midpoint(shared_edges[0], name="gold cross_low")
    high_midpoint = _line_midpoint(shared_edges[1], name="gold cross_high")
    cross_toward = (
        high_midpoint[0] - low_midpoint[0],
        high_midpoint[1] - low_midpoint[1],
    )

    sides_by_frame: list[_FrameAccuracySides] = []
    for frame in frames:
        frame_index = frame.get("frame_index")
        if (
            not isinstance(frame_index, int)
            or isinstance(frame_index, bool)
            or frame_index not in slots_by_ordinal
        ):
            raise ValueError("gold frame does not reference a valid slot")
        reference = slots_by_ordinal[frame_index].get("reference_geometry")
        if not isinstance(reference, dict) or reference.get("kind") != "boundary_pair":
            raise ValueError("gold frame boundary reference is invalid")
        start_id = reference.get("start_boundary_id")
        end_id = reference.get("end_boundary_id")
        if (
            not isinstance(start_id, str)
            or not isinstance(end_id, str)
            or start_id not in pool_by_id
            or end_id not in pool_by_id
        ):
            raise ValueError("gold frame references an unknown boundary")
        start_line = pool_by_id[start_id]
        end_line = pool_by_id[end_id]
        start_midpoint = _line_midpoint(
            start_line,
            name=f"gold frame {frame_index} sequence_start",
        )
        end_midpoint = _line_midpoint(
            end_line,
            name=f"gold frame {frame_index} sequence_end",
        )
        sequence_axis = _orient_axis(
            shared_sequence_axis,
            (
                end_midpoint[0] - start_midpoint[0],
                end_midpoint[1] - start_midpoint[1],
            ),
        )
        cross_axis = _orient_axis(
            _mean_line_axis(
                (start_line, end_line),
                name=f"gold frame {frame_index} long boundary",
            ),
            cross_toward,
        )
        inward_blocking = set(cross_inward)
        for side, line_id in (
            ("sequence_start", start_id),
            ("sequence_end", end_id),
        ):
            blocks_inward = _line_blocking_permissions(
                pool_by_id[line_id],
                name=f"gold frame {frame_index} {side}",
            )
            if blocks_inward:
                inward_blocking.add(side)
        sides_by_frame.append(
            _FrameAccuracySides(
                inward_blocking=frozenset(inward_blocking),
                sequence_axis=sequence_axis,
                cross_axis=cross_axis,
            )
        )
    return tuple(sides_by_frame)


def _contains_point(
    polygon: Sequence[Sequence[float]],
    point: Sequence[float],
    *,
    epsilon: float = 1.0e-6,
) -> bool:
    signs: list[bool] = []
    for left, right in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
        cross = (
            (right[0] - left[0]) * (point[1] - left[1])
            - (right[1] - left[1]) * (point[0] - left[0])
        )
        if abs(cross) > epsilon:
            signs.append(cross > 0.0)
    return not signs or all(signs) or not any(signs)


def _contains_polygon(
    outer: Sequence[Sequence[float]],
    inner: Sequence[Sequence[float]],
) -> bool:
    return all(_contains_point(outer, point) for point in inner)


def _has_frame_overlap(
    output: Sequence[Sequence[float]],
    gold: Sequence[Sequence[float]],
) -> bool:
    """Require common interior of the two source-clipped convex polygons.

    Test normals from both polygons. Project relative to each edge origin
    so collinear contact alone cannot count as a photographed area.
    This is independent of which inward half-planes are protected.
    """
    for polygon in (output, gold):
        if len(polygon) < 3 or not all(math.isfinite(v) for point in polygon for v in point):
            return False
        if all(x == polygon[0][0] and y == polygon[0][1] for x, y in polygon):
            return False
        for start, end in zip(polygon, (*polygon[1:], polygon[0]), strict=True):
            dx, dy = end[0] - start[0], end[1] - start[1]
            if dx == dy == 0:
                continue
            normal = (-dy, dx)
            lo, hi = _projection_bounds(output, normal, origin=start)
            lower, upper = _projection_bounds(gold, normal, origin=start)
            if max(lo, lower) >= min(hi, upper):
                return False
    return True


def _respects_blocking_sides(
    output: Sequence[Sequence[float]],
    gold: Sequence[Sequence[float]],
    strip_orientation: str,
    blocking_sides: frozenset[str],
    *,
    sequence_axis: tuple[float, float] | None = None,
    cross_axis: tuple[float, float] | None = None,
    epsilon: float = 1.0e-6,
) -> bool:
    if len(output) < 3 or len(gold) < 3:
        return False
    if _contains_polygon(output, gold):
        return True
    if blocking_sides == FRAME_SIDES:
        return False
    horizontal = strip_orientation == "horizontal"
    if sequence_axis is None or cross_axis is None:
        if len(gold) != 4:
            return False
        sequence_axis = _mean_edge_axis(
            gold,
            (0, 1) if horizontal else (0, 3),
            (3, 2) if horizontal else (1, 2),
        )
        cross_axis = _mean_edge_axis(
            gold,
            (0, 3) if horizontal else (0, 1),
            (1, 2) if horizontal else (3, 2),
        )
    return not _blocking_half_plane_failures(
        output, gold, blocking_sides,
        sequence_axis=sequence_axis, cross_axis=cross_axis, epsilon=epsilon,
    )


def _blocking_half_plane_failures(
    output: Sequence[Sequence[float]],
    gold: Sequence[Sequence[float]],
    blocking_sides: frozenset[str],
    *,
    sequence_axis: tuple[float, float],
    cross_axis: tuple[float, float],
    epsilon: float = 1.0e-6,
) -> tuple[dict[str, object], ...]:
    """Explain the same protected output half-planes used by acceptance.

    A short corner edge can fail because the other axis is displaced. Its
    assigned side is an output-protection fact, not a contact-error label.
    No edge is dropped by its length, and no acceptance tolerance changes.
    """
    center_x = sum(float(point[0]) for point in output) / len(output)
    center_y = sum(float(point[1]) for point in output) / len(output)
    center_sequence = center_x * sequence_axis[0] + center_y * sequence_axis[1]
    center_cross = center_x * cross_axis[0] + center_y * cross_axis[1]
    checked_sides: set[str] = set()
    failures: list[dict[str, object]] = []
    for edge_index, (left, right) in enumerate(zip(output, (*output[1:], output[0]), strict=True)):
        edge_x = right[0] - left[0]
        edge_y = right[1] - left[1]
        sequence_alignment = abs(
            edge_x * sequence_axis[0] + edge_y * sequence_axis[1]
        )
        cross_alignment = abs(
            edge_x * cross_axis[0] + edge_y * cross_axis[1]
        )
        midpoint_x = (left[0] + right[0]) / 2.0
        midpoint_y = (left[1] + right[1]) / 2.0
        if sequence_alignment >= cross_alignment:
            midpoint_cross = (
                midpoint_x * cross_axis[0] + midpoint_y * cross_axis[1]
            )
            side = "cross_low" if midpoint_cross <= center_cross else "cross_high"
        else:
            midpoint_sequence = (
                midpoint_x * sequence_axis[0] + midpoint_y * sequence_axis[1]
            )
            side = (
                "sequence_start"
                if midpoint_sequence <= center_sequence
                else "sequence_end"
            )
        if side not in blocking_sides:
            continue
        checked_sides.add(side)
        # The actual frozen polygon is the protected source domain.  Test its
        # vertices against each blocking output half-plane; the original
        # physical line may continue beyond a source-clipped polygon and must
        # not demand unavailable source pixels.  Human lines still determine
        # the physical axes and per-side permissions above.
        interior_cross = (
            edge_x * (center_y - left[1])
            - edge_y * (center_x - left[0])
        )
        if abs(interior_cross) <= epsilon:
            failures.append({
                "side": side,
                "cause": "degenerate_output_half_plane",
                "output_edge_index": edge_index,
                "output_edge": [list(left), list(right)],
                "output_edge_length_px": math.hypot(edge_x, edge_y),
                "violating_gold_vertex_indices": [],
                "minimum_signed_distance_px": None,
            })
            continue
        margins = []
        violating_vertices = []
        for point_index, point in enumerate(gold):
            point_cross = (
                edge_x * (point[1] - left[1])
                - edge_y * (point[0] - left[0])
            )
            signed = point_cross * (1.0 if interior_cross > 0.0 else -1.0)
            margins.append(signed)
            if signed < -epsilon:
                violating_vertices.append(point_index)
        if violating_vertices:
            length = math.hypot(edge_x, edge_y)
            failures.append({
                "side": side,
                "cause": "gold_vertex_outside_output_half_plane",
                "output_edge_index": edge_index,
                "output_edge": [list(left), list(right)],
                "output_edge_length_px": length,
                "violating_gold_vertex_indices": violating_vertices,
                "minimum_signed_distance_px": min(margins) / length,
            })
    # A partial-permission result cannot silently omit a protected side when
    # an oblique clipped edge was classified under a different physical axis.
    failures.extend({
        "side": side,
        "cause": "protected_side_unrepresented",
        "output_edge_index": None,
        "output_edge": None,
        "output_edge_length_px": None,
        "violating_gold_vertex_indices": [],
        "minimum_signed_distance_px": None,
    } for side in sorted(blocking_sides - checked_sides))
    return tuple(failures)


def _unit_vector(x: float, y: float) -> tuple[float, float]:
    magnitude = math.hypot(x, y)
    if magnitude <= 0.0:
        raise ValueError("gold frame has a degenerate axis")
    return x / magnitude, y / magnitude


def _mean_edge_axis(
    polygon: Sequence[Sequence[float]],
    first: tuple[int, int],
    second: tuple[int, int],
) -> tuple[float, float]:
    return _unit_vector(
        (
            polygon[first[1]][0]
            - polygon[first[0]][0]
            + polygon[second[1]][0]
            - polygon[second[0]][0]
        )
        / 2.0,
        (
            polygon[first[1]][1]
            - polygon[first[0]][1]
            + polygon[second[1]][1]
            - polygon[second[0]][1]
        )
        / 2.0,
    )


def _projection_bounds(
    polygon: Sequence[Sequence[float]],
    axis: tuple[float, float],
    *,
    origin: Sequence[float] = (0.0, 0.0),
) -> tuple[float, float]:
    values = tuple((x - origin[0]) * axis[0] + (y - origin[1]) * axis[1] for x, y in polygon)
    return min(values), max(values)


def _outward_expansion_by_side(
    gold: Sequence[Sequence[float]],
    output: Sequence[Sequence[float]],
    strip_orientation: str,
    *,
    sequence_axis: tuple[float, float] | None = None,
    cross_axis: tuple[float, float] | None = None,
) -> dict[str, float]:
    if sequence_axis is None or cross_axis is None:
        horizontal = strip_orientation == "horizontal"
        sequence_axis = _mean_edge_axis(
            gold,
            (0, 1) if horizontal else (0, 3),
            (3, 2) if horizontal else (1, 2),
        )
        cross_axis = _mean_edge_axis(
            gold,
            (0, 3) if horizontal else (0, 1),
            (1, 2) if horizontal else (3, 2),
        )
    gold_sequence = _projection_bounds(gold, sequence_axis)
    output_sequence = _projection_bounds(output, sequence_axis)
    gold_cross = _projection_bounds(gold, cross_axis)
    output_cross = _projection_bounds(output, cross_axis)
    expansion_by_side = {
        "sequence_start": gold_sequence[0] - output_sequence[0],
        "sequence_end": output_sequence[1] - gold_sequence[1],
        "cross_low": gold_cross[0] - output_cross[0],
        "cross_high": output_cross[1] - gold_cross[1],
    }
    return expansion_by_side


def _fixed_size_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _fixed_size_rectangle_spans(
    requested: object,
) -> tuple[float, float] | None:
    if (
        not isinstance(requested, list)
        or len(requested) != 4
        or any(
            not isinstance(point, list)
            or len(point) != 2
            or any(_fixed_size_number(value) is None for value in point)
            for point in requested
        )
    ):
        return None
    points = tuple(
        (float(point[0]), float(point[1]))
        for point in requested
    )
    x_bounds = (
        min(point[0] for point in points),
        max(point[0] for point in points),
    )
    y_bounds = (
        min(point[1] for point in points),
        max(point[1] for point in points),
    )
    if (
        x_bounds[1] - x_bounds[0] <= 1.0e-9
        or y_bounds[1] - y_bounds[0] <= 1.0e-9
    ):
        return None
    expected_corners = {
        (x_bounds[0], y_bounds[0]),
        (x_bounds[1], y_bounds[0]),
        (x_bounds[1], y_bounds[1]),
        (x_bounds[0], y_bounds[1]),
    }
    if any(
        not any(
            math.isclose(point[0], corner[0], rel_tol=0.0, abs_tol=1.0e-6)
            and math.isclose(point[1], corner[1], rel_tol=0.0, abs_tol=1.0e-6)
            for point in points
        )
        for corner in expected_corners
    ):
        return None
    return x_bounds[1] - x_bounds[0], y_bounds[1] - y_bounds[0]


def _validate_fixed_size_outputs(
    gold: dict[str, object],
    outputs: Sequence[dict[str, object]],
) -> None:
    """Validate fixed source-axis output geometry independently of gold size."""

    sample_id = str(gold.get("sample_id", ""))
    strip_orientation = gold.get("strip_orientation")
    slots = gold.get("slots")
    if strip_orientation not in {"horizontal", "vertical"}:
        raise ValueError(f"{sample_id} gold strip orientation is invalid")
    if not isinstance(slots, list) or len(outputs) != len(slots):
        raise ValueError(f"{sample_id} fixed-size output slot count is invalid")

    shared_metadata: dict[str, object] | None = None
    for output_index, output in enumerate(outputs, start=1):
        if not isinstance(output, dict):
            raise ValueError(f"{sample_id} output slot {output_index} is invalid")
        metadata = output.get("fixed_size")
        if not isinstance(metadata, dict) or set(metadata) != _FIXED_SIZE_FIELDS:
            raise ValueError(
                f"{sample_id} output slot {output_index} fixed_size metadata is invalid"
            )
        source_geometry_id = metadata.get("source_geometry_id")
        width = _fixed_size_number(metadata.get("frame_width_px"))
        height = _fixed_size_number(metadata.get("frame_height_px"))
        margin = _fixed_size_number(metadata.get("margin_ratio_per_side"))
        if (
            not isinstance(source_geometry_id, str)
            or not source_geometry_id
            or width is None
            or width <= 0.0
            or height is None
            or height <= 0.0
            or margin is None
            or margin != FIXED_SIZE_MARGIN_RATIO_PER_SIDE
        ):
            raise ValueError(
                f"{sample_id} output slot {output_index} fixed_size metadata is invalid"
            )
        normalized_metadata = {
            "source_geometry_id": source_geometry_id,
            "frame_width_px": width,
            "frame_height_px": height,
            "margin_ratio_per_side": margin,
        }
        if shared_metadata is None:
            shared_metadata = normalized_metadata
        elif (
            source_geometry_id != shared_metadata["source_geometry_id"]
            or width != shared_metadata["frame_width_px"]
            or height != shared_metadata["frame_height_px"]
        ):
            raise ValueError(
                f"{sample_id} fixed_size metadata differs between output slots"
            )

        spans = _fixed_size_rectangle_spans(
            output.get("requested_source_footprint")
        )
        if spans is None:
            raise ValueError(
                f"{sample_id} output slot {output_index} requested_source_footprint "
                "is not a fixed four-corner rectangle"
            )
        factor = 1.0 + 2.0 * margin
        joint = output.get("joint_spans_px", (width * factor, height * factor))
        if "joint_spans_px" in output:
            from x5crop.detection.photo_geometry.source_geometry import SourceFixedOutputSize
            extent = output.get("source_extent")
            length = (extent.get("width" if strip_orientation == "horizontal" else "height")
                      if isinstance(extent, dict) else None)
            if type(length) is not int or length <= 0:
                raise ValueError(f"{sample_id} fixed_size target requires the measured source extent")
            minimum = SourceFixedOutputSize(source_geometry_id, width, height).raster_target(length)
            if output.get("prior_strip_normal_px") is not None:
                # The remeasured strip has already been replayed against its
                # original members. Do not spend recovered height on width.
                from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow
                from .report_validation import _read_common_proof

                window = _read_common_proof(output, DirectPhotoWindow)
                cross = [p[int(strip_orientation == "horizontal")] for p in window.requested_source_footprint]
                prior = window.prior_strip_normal_px
                if window.field_source_footprint is not None:
                    if window.registered_strip_dimensions(minimum) != window.joint_spans_px:
                        raise ValueError(f"{sample_id} changed a registered scanner correction")
                elif (not math.isclose((min(cross) + max(cross))/2, prior.center+window.strip_balance_px/2,
                                      rel_tol=0., abs_tol=1.e-8)
                      or min(cross) <= prior.minimum or max(cross) >= prior.maximum):
                    raise ValueError(f"{sample_id} changed the measured strip balance or extended a side")
                if window.measured_transport is None:
                    minimum = window.expected_dimensions(0., minimum)
            if output.get("terminal_pair") is not None:
                # The report replay has rejoined both measured faces and
                # recomputed this exact single-axis reduction before scoring.
                minimum = width, minimum[1]
            if output.get("aperture_height") is not None:
                from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow
                from .report_validation import _read_common_proof

                window = _read_common_proof(output, DirectPhotoWindow)
                minimum = window.expected_dimensions(0., minimum)
                if minimum != window.joint_spans_px or window.paired_rail_trim_px is not None:
                    raise ValueError(f"{sample_id} measured aperture changed the original width allocation")
            if output.get("paired_rail_trim_px") is not None:
                from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow
                from .report_validation import _read_common_proof

                # The registered rails can remove scanner background without
                # spending the recovered area on length. Reproduce both the old
                # full-height allocation and any measured long-axis correction.
                window = _read_common_proof(output, DirectPhotoWindow)
                minimum = window.expected_dimensions(0., minimum)
                if window.joint_spans_px != minimum:
                    raise ValueError(f"{sample_id} optical rails changed the original width allocation")
            elif output.get("raster_source_footprint") is not None:
                minimum = minimum[0], height
            if (output.get("measured_transport") is not None and output.get("paired_rail_trim_px") is None
                    and output.get("aperture_height") is None):
                from x5crop.detection.photo_geometry.direct_composition import DirectPhotoWindow
                from .report_validation import _read_common_proof

                # Report replay already rejoined the original anchors or
                # neighboring stock contacts. Check both spans exactly,
                # including the cross dimension paid under the full cycle.
                # Paired aperture and rail checks above already replay both
                # axes from the raster target, never from a smaller result.
                window = _read_common_proof(output, DirectPhotoWindow)
                minimum = window.expected_dimensions(window.measured_transport.cycle_px, minimum)
                if window.joint_spans_px != minimum:
                    raise ValueError(f"{sample_id} measured endpoints changed the delivered dimensions")
        else:
            minimum = (width * factor, height * factor)
        if (not isinstance(joint, (tuple, list)) or len(joint) != 2
                or any(_fixed_size_number(v) is None or not 0 < v <= d * 1.10
                       for v, d in zip(joint, (width, height), strict=True))
                or (any(v < low for v, low in zip(joint, minimum, strict=True))
                    and joint[0] * joint[1] < (width * factor) * (height * factor) * (1. - 1.e-12))):
            raise ValueError(f"{sample_id} fixed_size joint dimensions are invalid")
        expected_x_span, expected_y_span = joint if strip_orientation == "horizontal" else joint[::-1]
        if not (
            math.isclose(spans[0], expected_x_span, rel_tol=0.0, abs_tol=1.0e-6)
            and math.isclose(spans[1], expected_y_span, rel_tol=0.0, abs_tol=1.0e-6)
        ):
            raise ValueError(
                f"{sample_id} output slot {output_index} requested_source_footprint "
                "does not match fixed_size dimensions"
            )


def ordered_gold_mapping(
    gold_frames: Sequence[dict[str, object]],
    output_geometries: Sequence[dict[str, object]],
    strip_orientation: str,
    frame_inward_blocking_sides: Sequence[frozenset[str]] | None = None,
) -> tuple[int, ...]:
    if len(gold_frames) != len(output_geometries):
        return ()
    if strip_orientation not in {"horizontal", "vertical"}:
        raise ValueError("gold strip orientation is invalid")
    if frame_inward_blocking_sides is None:
        frame_inward_blocking_sides = tuple(FRAME_SIDES for _frame in gold_frames)
    if len(frame_inward_blocking_sides) != len(gold_frames) or any(
        not blocking_sides.issubset(FRAME_SIDES)
        for blocking_sides in frame_inward_blocking_sides
    ):
        raise ValueError("gold frame inward-blocking sides are invalid")

    mapping: list[int] = []
    next_output = 0
    for frame, blocking_sides in zip(
        gold_frames, frame_inward_blocking_sides, strict=True
    ):
        polygon = frame["polygon_source_pixel_center_coordinates"]
        matches = tuple(
            index
            for index in range(next_output, len(output_geometries))
            if _has_frame_overlap(output_geometries[index]["required_source_footprint"], polygon)
            and _respects_blocking_sides(
                output_geometries[index]["required_source_footprint"],
                polygon,
                strip_orientation,
                blocking_sides,
            )
        )
        if not matches:
            return ()
        selected = matches[0]
        mapping.append(selected)
        next_output = selected + 1
    return tuple(mapping)


def _slot_aware_gold_mapping(
    gold: dict[str, object],
    output_geometries: Sequence[dict[str, object]],
    frame_accuracy_sides: Sequence[_FrameAccuracySides],
) -> tuple[int, ...]:
    """Map referenced Frames to their explicit slot outputs, retaining blank slots."""
    slots = gold.get("slots")
    frames = gold.get("frames")
    strip_orientation = str(gold.get("strip_orientation", ""))
    if (
        not isinstance(slots, list)
        or not isinstance(frames, list)
        or len(output_geometries) != len(slots)
        or len(frame_accuracy_sides) != len(frames)
        or strip_orientation not in {"horizontal", "vertical"}
    ):
        return ()
    referenced_ordinals = [
        slot.get("ordinal")
        for slot in slots
        if isinstance(slot, dict)
        and isinstance(slot.get("reference_geometry"), dict)
        and slot["reference_geometry"].get("kind") == "boundary_pair"
    ]
    frame_ordinals = [
        frame.get("frame_index") if isinstance(frame, dict) else None
        for frame in frames
    ]
    if frame_ordinals != referenced_ordinals or any(
        not isinstance(ordinal, int)
        or isinstance(ordinal, bool)
        or ordinal < 1
        or ordinal > len(slots)
        for ordinal in frame_ordinals
    ):
        return ()
    mapping: list[int] = []
    for frame, ordinal, accuracy_sides in zip(
        frames,
        frame_ordinals,
        frame_accuracy_sides,
        strict=True,
    ):
        blocking_sides = accuracy_sides.inward_blocking
        if not blocking_sides.issubset(FRAME_SIDES):
            return ()
        output_index = ordinal - 1
        if not _has_frame_overlap(
            output_geometries[output_index]["required_source_footprint"],
            frame["polygon_source_pixel_center_coordinates"],
        ):
            raise ValueError(f"slot {ordinal} has no area in common with its corresponding frame")
        if not _respects_blocking_sides(
            output_geometries[output_index]["required_source_footprint"],
            frame["polygon_source_pixel_center_coordinates"],
            strip_orientation,
            blocking_sides,
            sequence_axis=accuracy_sides.sequence_axis,
            cross_axis=accuracy_sides.cross_axis,
        ):
            return ()
        mapping.append(output_index)
    return tuple(mapping)


def _validate_directional_geometry(
    record: dict[str, object],
    outputs: Sequence[dict[str, object]],
    *,
    subject: str,
) -> None:
    """Apply the one directional baseline contract to supplied footprints."""

    sample_id = str(record["sample_id"])
    gold = _canonical_gold_geometry(record["confirmed_geometry"])
    frames = gold["frames"]
    accuracy_sides = _accuracy_sides_by_frame(gold, frames)
    _validate_fixed_size_outputs(gold, outputs)
    try:
        mapping = _slot_aware_gold_mapping(gold, outputs, accuracy_sides)
    except ValueError as error:
        raise ValueError(f"{sample_id} {subject} {error}") from error
    if len(mapping) != len(frames):
        raise ValueError(
            f"{sample_id} {subject} crosses user-confirmed inward baseline"
        )


def _candidate_windows(report):
    geometry = report["photo_geometry"]
    if "source_composition" in geometry:
        plan = geometry["source_composition"]
        return () if plan is None else tuple(plan["windows"])
    return tuple(output for lane in geometry["lanes"] for output in lane["output_footprints"])


def _compose_proposal(outputs, cycle=0.):
    """Replay the same physical recipe before comparing any golden coordinates."""
    from x5crop.detection.photo_geometry.direct_composition import compose_source
    from x5crop.detection.photo_geometry.output_model import CommonOutputFootprint, OutputFootprint
    from .report_validation import _read_common_proof

    if not outputs or "source_extent" not in outputs[0]:
        return None
    rows = tuple(_read_common_proof(item, CommonOutputFootprint if "members" in item else OutputFootprint)
                 for item in outputs)
    return compose_source(rows, cycle)


def validate_selected_candidate_coverage(
    record: dict[str, object],
    report: dict[str, object],
) -> bool:
    """Check selected pre-decision geometry without requiring official output."""

    outputs = _candidate_windows(report)
    if not outputs:
        return False
    _validate_directional_geometry(record, outputs, subject="candidate")
    return True


def validate_proposal_coverage(
    record: dict[str, object],
    report: dict[str, object],
) -> bool:
    """Check the complete pre-Gate proposal independently of eligibility."""

    outputs = _source_proposal_outputs(report)
    if not outputs:
        return False
    _validate_directional_geometry(record, outputs, subject="proposal")
    return True


def placement_proposal_gold_diagnostics(
    record: dict[str, object],
    proposal: dict[str, object],
) -> dict[str, object]:
    """Label one retained footprint independently of ranking or Runtime gates."""

    if proposal["state"] != "generated":
        return {
            "geometry_conformance": "not_available",
            "geometry_failure": None,
            "frame_diagnostics": [],
        }
    outputs = proposal["output_footprints"]
    failure = None
    try:
        _validate_directional_geometry(record, outputs, subject="retained placement")
    except ValueError as error:
        failure = str(error)
    return {
        "geometry_conformance": "safe" if failure is None else "unsafe",
        "geometry_failure": failure,
        "frame_diagnostics": list(_gold_frame_diagnostics(record, outputs)),
    }


def _source_proposal_outputs(
    report: dict[str, object],
) -> tuple[dict[str, object], ...]:
    geometry = report["photo_geometry"]
    source = geometry["source_placement_proposal"]
    if source["state"] != "generated":
        return ()
    outputs = []
    for lane, placement_id in zip(geometry["lanes"], source["placement_ids"], strict=True):
        retained = (lane["placement_proposal"], *lane["alternative_placement_proposals"])
        proposal = next(
            (item for item in retained if item["placement_id"] == placement_id
             and item["state"] == "generated"),
            None,
        )
        if proposal is None:
            raise ValueError("source proposal references an unavailable lane placement")
        outputs.extend(proposal["output_footprints"])
    from x5crop.report.read_models import typed_read_model
    plan = _compose_proposal(outputs)
    return tuple(outputs if plan is None else typed_read_model(plan.windows))


def _gold_frame_diagnostics(
    record: dict[str, object],
    outputs: Sequence[dict[str, object]],
) -> tuple[dict[str, object], ...]:
    gold = _canonical_gold_geometry(record["confirmed_geometry"])
    frames = gold["frames"]
    slots = gold["slots"]
    if len(outputs) != len(slots):
        return ()
    _validate_fixed_size_outputs(gold, outputs)
    accuracy_sides = _accuracy_sides_by_frame(gold, frames)
    diagnostics: list[dict[str, object]] = []
    for frame, frame_accuracy_sides in zip(
        frames,
        accuracy_sides,
        strict=True,
    ):
        frame_index = int(frame["frame_index"])
        output = outputs[frame_index - 1]["required_source_footprint"]
        polygon = frame["polygon_source_pixel_center_coordinates"]
        inward_failures = tuple(
            side
            for side in sorted(frame_accuracy_sides.inward_blocking)
            if not _respects_blocking_sides(
                output,
                polygon,
                str(gold["strip_orientation"]),
                frozenset({side}),
                sequence_axis=frame_accuracy_sides.sequence_axis,
                cross_axis=frame_accuracy_sides.cross_axis,
            )
        )
        expansion_by_side = _outward_expansion_by_side(
            polygon,
            output,
            str(gold["strip_orientation"]),
            sequence_axis=frame_accuracy_sides.sequence_axis,
            cross_axis=frame_accuracy_sides.cross_axis,
        )
        diagnostics.append(
            {
                "frame_index": frame_index,
                "has_frame_overlap": _has_frame_overlap(output, polygon),
                "inward_failure_sides": list(inward_failures),
                "inward_failure_witnesses": list(_blocking_half_plane_failures(
                    output, polygon, frozenset(inward_failures),
                    sequence_axis=frame_accuracy_sides.sequence_axis,
                    cross_axis=frame_accuracy_sides.cross_axis,
                )) if inward_failures else [],
                "expansion_px_by_side": expansion_by_side,
            }
        )
    return tuple(diagnostics)


def gold_frame_diagnostics(
    record: dict[str, object],
    report: dict[str, object],
) -> tuple[dict[str, object], ...]:
    """Explain the selected candidate with the exact directional gold rules."""

    outputs = _candidate_windows(report)
    return _gold_frame_diagnostics(record, outputs)


def gold_proposal_frame_diagnostics(
    record: dict[str, object],
    report: dict[str, object],
) -> tuple[dict[str, object], ...]:
    """Explain the pre-Gate proposal with the directional gold rules."""

    outputs = _source_proposal_outputs(report)
    return _gold_frame_diagnostics(record, outputs)


def validate_approved_geometry(
    record: dict[str, object],
    report: dict[str, object],
) -> None:
    outputs = report["output"]["finalization"]["output_footprints"]
    _validate_directional_geometry(record, outputs, subject="approved output")
