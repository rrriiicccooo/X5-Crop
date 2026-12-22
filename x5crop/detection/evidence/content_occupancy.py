from __future__ import annotations

import cv2
import numpy as np
from scipy import ndimage

from ...domain import (
    Box,
    ObservationId,
)
from ..robust_statistics import REGISTERED_UINT8_QUANTIZATION_STEP
from ...run_local_identity import run_local_id
from .content_occupancy_model import (
    CONTENT_OCCUPANCY_MEASUREMENT_SPEC,
    ContentOccupancyMeasurementSpec,
    ContentOccupancyObservation,
    ContentOccupancyObservationSet,
)


# OpenCV's 3x3 Scharr derivative has a positive-side coefficient sum of 16;
# 1/32 gives the centred derivative in registered-gray code units.  This is a
# kernel normalization, not a content-confidence threshold.
SCHARR_DERIVATIVE_NORMALIZATION = 1.0 / 32.0


def _stable_id(
    lane_id: str,
    source_box: Box,
    source_cells: tuple[Box, ...],
    reliability: float,
) -> ObservationId:
    return ObservationId(
        run_local_id(
            "content",
            lane_id,
            source_box,
            source_cells,
            reliability.hex(),
        )
    )


def _sample_indices(
    extent: int,
    step_px: int,
    *,
    minimum_cell_extent_px: int,
) -> np.ndarray:
    if extent <= 0 or step_px <= 0:
        raise ValueError("content sampling extent and step must be positive")
    values = np.arange(0, extent, step_px, dtype=np.int64)
    if (
        values.size > 1
        and extent - int(values[-1]) < minimum_cell_extent_px
    ):
        values = values[:-1]
    if values[-1] != extent:
        values = np.append(values, extent)
    return values


def _subcell_indices(
    cell_indices: np.ndarray,
    *,
    subcells_per_axis: int,
) -> np.ndarray:
    """Subdivide every physical cell without crossing its boundary."""

    values: list[int] = []
    for start, stop in zip(cell_indices, cell_indices[1:]):
        width = int(stop - start)
        if width < subcells_per_axis:
            raise ValueError("content cell is too small for internal gradients")
        values.extend(
            int(start) + width * index // subcells_per_axis
            for index in range(subcells_per_axis)
        )
    values.append(int(cell_indices[-1]))
    result = np.asarray(values, dtype=np.int64)
    if np.any(np.diff(result) <= 0):
        raise ValueError("content subcell lattice must be strictly increasing")
    return result


def _cell_means(
    lane: np.ndarray,
    long_indices: np.ndarray,
    cross_indices: np.ndarray,
) -> np.ndarray:
    means = np.empty(
        (len(cross_indices) - 1, len(long_indices) - 1),
        dtype=np.float32,
    )
    widths = np.diff(long_indices)
    if np.any(widths <= 0):
        raise ValueError("content lattice segment is empty")
    prefix = np.empty(lane.shape[1] + 1, dtype=np.float64)
    prefix[0] = 0.0
    integer_sums = None
    packed_rows = (
        lane.dtype == np.uint8 and lane.strides[1] == 1
        and lane.shape[1] <= lane.strides[0] <= np.iinfo(np.int32).max
        and 255 * lane.shape[0] <= np.iinfo(np.int32).max
    )
    packed_columns = (
        lane.dtype == np.uint8 and lane.strides[0] == 1
        and lane.shape[0] <= lane.strides[1] <= np.iinfo(np.int32).max
        and lane.shape[1] <= np.iinfo(np.int32).max
        and 255 * lane.shape[0] <= np.iinfo(np.int32).max
    )
    if lane.dtype == np.uint8 and 255 * lane.shape[0] <= np.iinfo(np.uint32).max:
        integer_sums = np.empty(lane.shape[1], dtype=np.int32 if packed_rows or packed_columns else np.uint32)
        strip_mean = np.empty(lane.shape[1], dtype=np.float64)
    for row, (cross_start, cross_stop) in enumerate(
        zip(cross_indices, cross_indices[1:])
    ):
        strip = lane[int(cross_start):int(cross_stop)]
        if integer_sums is None:
            strip_mean = np.mean(strip, axis=0, dtype=np.float64)
        else:
            # uint8 sums fit the prechecked integer range. The division
            # and the horizontal prefix retain the original float64 order.
            if packed_rows:
                # The source row can include padding between adjacent lanes.
                # Accumulate in the existing column buffer without transposing
                # the raster or rounding any subcell means to whole codes.
                cv2.reduce(strip, 0, cv2.REDUCE_SUM, integer_sums[None, :], dtype=cv2.CV_32S)
            elif packed_columns:
                # A vertical lane already contains each short run in storage order.
                # Borrow that view and reduce along its second axis, one sum per original column.
                cv2.reduce(strip.T, 1, cv2.REDUCE_SUM, integer_sums[:, None], dtype=cv2.CV_32S)
            else:
                np.sum(strip, axis=0, dtype=np.uint32, out=integer_sums)
            np.divide(integer_sums, len(strip), out=strip_mean)
        np.cumsum(strip_mean, dtype=np.float64, out=prefix[1:])
        means[row] = np.diff(prefix[long_indices]) / widths
    return means


def _two_dimensional_structure(
    lane: np.ndarray,
    long_indices: np.ndarray,
    cross_indices: np.ndarray,
    *,
    spec: ContentOccupancyMeasurementSpec,
) -> tuple[np.ndarray, np.ndarray]:
    """Return second-direction signal and its tensor energy fraction.

    Scharr gradients are evaluated on a four-by-four subcell lattice.  Only
    the central two-by-two samples are retained, so every gradient footprint
    lies wholly inside its owning physical cell.  A strong edge between two
    cells can therefore never manufacture occupied cells on both sides.
    """

    subcells = spec.internal_subcells_per_axis
    fine_long_indices = _subcell_indices(
        long_indices,
        subcells_per_axis=subcells,
    )
    fine_cross_indices = _subcell_indices(
        cross_indices,
        subcells_per_axis=subcells,
    )
    means = _cell_means(lane, fine_long_indices, fine_cross_indices)
    gradient_x = cv2.Scharr(
        means,
        cv2.CV_32F,
        1,
        0,
        scale=SCHARR_DERIVATIVE_NORMALIZATION,
        borderType=cv2.BORDER_REFLECT_101,
    )
    gradient_y = cv2.Scharr(
        means,
        cv2.CV_32F,
        0,
        1,
        scale=SCHARR_DERIVATIVE_NORMALIZATION,
        borderType=cv2.BORDER_REFLECT_101,
    )
    cell_rows = len(cross_indices) - 1
    cell_columns = len(long_indices) - 1
    gradient_x = gradient_x.reshape(
        cell_rows,
        subcells,
        cell_columns,
        subcells,
    )[:, 1:-1, :, 1:-1]
    gradient_y = gradient_y.reshape(
        cell_rows,
        subcells,
        cell_columns,
        subcells,
    )[:, 1:-1, :, 1:-1]
    tensor_xx = np.mean(gradient_x * gradient_x, axis=(1, 3))
    tensor_yy = np.mean(gradient_y * gradient_y, axis=(1, 3))
    tensor_xy = np.mean(gradient_x * gradient_y, axis=(1, 3))
    trace = tensor_xx + tensor_yy
    discriminant = np.sqrt(
        np.maximum(
            0.0,
            (tensor_xx - tensor_yy) ** 2 + 4.0 * tensor_xy * tensor_xy,
        )
    )
    minimum_eigenvalue = np.maximum(0.0, (trace - discriminant) * 0.5)
    maximum_eigenvalue = np.maximum(0.0, (trace + discriminant) * 0.5)
    second_fraction = np.divide(
        minimum_eigenvalue,
        maximum_eigenvalue,
        out=np.zeros_like(minimum_eigenvalue),
        where=maximum_eigenvalue > np.finfo(np.float32).eps,
    )
    # Eigenvalues are squared registered-gray gradients.  Their square root
    # is therefore a gray-code signal amplitude.  Dividing by the canonical
    # uint8 quantization step gives an explicit measurement unit and remains
    # meaningful when real content fills most of the source; a global MAD
    # rank would incorrectly call such content ordinary background.
    second_direction_signal_codes = (
        np.sqrt(minimum_eigenvalue)
        / REGISTERED_UINT8_QUANTIZATION_STEP
    )
    return second_direction_signal_codes, second_fraction


def _occupied_components(
    occupied: np.ndarray,
    *,
    minimum_interior_radius_cells: int,
) -> tuple[tuple[tuple[int, int], ...], ...]:
    """Return deterministic 2-D components with a real interior."""

    if minimum_interior_radius_cells <= 0:
        raise ValueError("content interior radius must be positive")

    labels, count = ndimage.label(
        occupied,
        structure=np.asarray(
            (
                (0, 1, 0),
                (1, 1, 1),
                (0, 1, 0),
            ),
            dtype=np.uint8,
        ),
    )
    if count == 0:
        return ()

    label_ids = np.arange(1, count + 1, dtype=np.int32)
    if minimum_interior_radius_cells == 1:
        # Any occupied grid site is at least one cell from an unoccupied
        # grid site. No distance transform changes this membership.
        cells = occupied
    else:
        distances = ndimage.distance_transform_edt(occupied)
        maxima = ndimage.maximum(distances, labels=labels, index=label_ids)
        label_ids = label_ids[np.asarray(maxima) >= minimum_interior_radius_cells]
        eligible = np.zeros(count + 1, dtype=bool)
        eligible[label_ids] = True
        cells = eligible[labels]

    # Visit occupied cells once.  Scanning the whole label raster separately
    # for every component made content measurement quadratic in the number of
    # small components without adding any evidence.
    grouped = {label: [] for label in label_ids.tolist()}
    rows, columns = np.nonzero(cells)
    for label, row, column in zip(labels[rows, columns].tolist(), rows.tolist(), columns.tolist(), strict=True):
        grouped[label].append((row, column))
    return tuple(tuple(component) for component in grouped.values())


def observe_content_occupancy(
    gray_work: np.ndarray,
    *,
    lane_id: str,
    lane_work_box: Box,
    layout: str,
    long_step_px: int | None,
    cross_step_px: int | None,
    spec: ContentOccupancyMeasurementSpec = CONTENT_OCCUPANCY_MEASUREMENT_SPEC,
) -> ContentOccupancyObservationSet:
    """Measure candidate-independent local 2-D content occupancy.

    A lattice cell is occupied only when it contains statistically reliable
    change on both source axes.  A single long edge therefore remains neutral.
    Four-connected cells retain the real 2-D component.  Assessments consume
    exact cells rather than the report-only component bounding box.
    """

    if gray_work.ndim != 2 or not lane_work_box.valid():
        raise ValueError("content occupancy requires a valid gray lane")
    lane = gray_work[
        lane_work_box.top : lane_work_box.bottom,
        lane_work_box.left : lane_work_box.right,
    ]
    if long_step_px is None or cross_step_px is None:
        return ContentOccupancyObservationSet(
            lane_id=lane_id,
            observations=(),
            long_step_px=None,
            cross_step_px=None,
            long_sample_count=0,
            cross_sample_count=0,
            occupied_cell_count=0,
            long_support_depth_px=None,
            cross_support_depth_px=None,
        )
    if (
        long_step_px < spec.internal_subcells_per_axis
        or cross_step_px < spec.internal_subcells_per_axis
        or lane.shape[1] < spec.internal_subcells_per_axis
        or lane.shape[0] < spec.internal_subcells_per_axis
    ):
        return ContentOccupancyObservationSet(
            lane_id=lane_id,
            observations=(),
            long_step_px=long_step_px,
            cross_step_px=cross_step_px,
            long_sample_count=0,
            cross_sample_count=0,
            occupied_cell_count=0,
            long_support_depth_px=long_step_px,
            cross_support_depth_px=cross_step_px,
        )
    minimum_cell_extent_px = spec.internal_subcells_per_axis
    long_indices = _sample_indices(
        lane.shape[1],
        long_step_px,
        minimum_cell_extent_px=minimum_cell_extent_px,
    )
    cross_indices = _sample_indices(
        lane.shape[0],
        cross_step_px,
        minimum_cell_extent_px=minimum_cell_extent_px,
    )
    if min(len(cross_indices), len(long_indices)) < 2:
        return ContentOccupancyObservationSet(
            lane_id=lane_id,
            observations=(),
            long_step_px=long_step_px,
            cross_step_px=cross_step_px,
            long_sample_count=len(long_indices),
            cross_sample_count=len(cross_indices),
            occupied_cell_count=0,
            long_support_depth_px=long_step_px,
            cross_support_depth_px=cross_step_px,
        )

    # OpenCV supplies the registered low-frequency structure tensor.  Its
    # minimum eigenvalue is the second independent direction: a single line or
    # boundary has no content authority even when its first eigenvalue is
    # strong.
    second_direction_signal_codes, second_eigenvalue_fraction = (
        _two_dimensional_structure(
        lane,
        long_indices,
        cross_indices,
        spec=spec,
        )
    )
    # Content authority comes from coherent two-axis structure, not absolute
    # brightness.  Dark photographs are still photographs, while a black
    # separator remains neutral because it has no reliable structure on both
    # axes.  A tone split would silently classify all dark image detail as
    # non-content and let an otherwise invalid crop survive the negative veto.
    occupied = (
        (
            second_direction_signal_codes
            >= spec.minimum_internal_gradient_signal_codes
        )
        & (
            second_eigenvalue_fraction
            >= spec.minimum_second_eigenvalue_fraction
        )
    )

    observations: list[ContentOccupancyObservation] = []
    long_edges = [lane_work_box.left + coordinate for coordinate in long_indices.tolist()]
    cross_edges = [lane_work_box.top + coordinate for coordinate in cross_indices.tolist()]
    for component in _occupied_components(
        occupied,
        minimum_interior_radius_cells=(
            spec.minimum_component_interior_radius_cells
        ),
    ):
        # nonzero supplies row-major cells in working coordinates. Map
        # directly to the original raster and retain source row-major order.
        if layout == "horizontal":
            source_cells = tuple(Box(long_edges[c], cross_edges[r], long_edges[c+1], cross_edges[r+1])
                                 for r, c in component)
        elif layout == "vertical":
            source_cells = tuple(Box(cross_edges[r], long_edges[c], cross_edges[r+1], long_edges[c+1])
                                 for r, c in sorted(component, key=lambda rc: (rc[1], rc[0])))
        else:
            raise ValueError(f"unsupported content-observation layout: {layout}")
        source_box = source_cells[0] if len(source_cells) == 1 else Box(
            min(cell.left for cell in source_cells),
            source_cells[0].top,
            max(cell.right for cell in source_cells),
            source_cells[-1].bottom,
        )
        reliability = min(
            min(
                float(
                    second_direction_signal_codes[row, column]
                    / spec.minimum_internal_gradient_signal_codes
                ),
                float(
                    second_eigenvalue_fraction[row, column]
                    / spec.minimum_second_eigenvalue_fraction
                ),
            )
            for row, column in component
        )
        identity = _stable_id(
            lane_id,
            source_box,
            source_cells,
            reliability,
        )
        observations.append(
            ContentOccupancyObservation(
                observation_id=identity,
                lane_id=lane_id,
                source_box=source_box,
                source_cells=source_cells,
                reliability=reliability,
            )
        )
    return ContentOccupancyObservationSet(
        lane_id=lane_id,
        observations=tuple(observations),
        long_step_px=long_step_px,
        cross_step_px=cross_step_px,
        long_sample_count=len(long_indices),
        cross_sample_count=len(cross_indices),
        occupied_cell_count=int(np.count_nonzero(occupied)),
        # The tensor has already established true two-axis structure inside
        # each retained cell.  A physical contradiction needs one independent
        # occupied cell on each side of the boundary.  Reapplying the Scharr
        # and tensor filter radii here would count the same footprint twice.
        long_support_depth_px=long_step_px,
        cross_support_depth_px=cross_step_px,
    )
