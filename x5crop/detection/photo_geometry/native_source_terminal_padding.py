"""Measure the visible picture against a terminal pad on the native TIFF."""

import math

import numpy as np
from scipy.ndimage import find_objects, label

from ...domain import Box, FiniteInterval
from ..evidence.content_occupancy import _two_dimensional_structure
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .model import BoundaryAxis, spatial_support_region_index
from .native_exterior_cross_support import _signed_flank_contrast
from .native_photo_material_membership import _native_luma, _pack
from .native_terminal_padding_model import (
    NativeSourceTerminalPadding, NativeSourceTerminalWork, NativeTerminalTexture, padded_front_interval,
)
from .template_photo_frame_height import _cross_full_line_projection


def _texture_regions_at_pad(
    rows: np.ndarray,
    normal_step: int,
    trace_step: int,
    interior_start: int,
    interior_stop: int,
) -> tuple[NativeTerminalTexture, ...]:
    content = _native_luma(rows)
    cross = np.arange(0, content.shape[1] + 1, trace_step)
    along = np.arange(rows.shape[0] % normal_step, rows.shape[0] + 1, normal_step)
    signal, fraction = _two_dimensional_structure(content, cross, along, spec=CONTENT)
    occupied = (signal >= CONTENT.minimum_internal_gradient_signal_codes) & (
        fraction >= CONTENT.minimum_second_eigenvalue_fraction
    )
    complete_cells = (cross[:-1] >= interior_start) & (cross[1:] <= interior_stop)
    occupied &= complete_cells
    flank = trace_step // 2
    signed = _signed_flank_contrast(content.T, flank).T
    centers = np.arange(flank, flank + signed.shape[1])
    interior = (centers >= interior_start) & (centers < interior_stop)
    texture = np.repeat(np.repeat(occupied, normal_step, axis=0), trace_step, axis=1)
    texture = np.pad(texture, ((int(along[0]), 0), (0, content.shape[1] - texture.shape[1])))
    witnesses = {}
    for sign in (-1, 1):
        # Use the same one-code contrast floor as the canonical uint8
        # measurement. Both observed pad flanks are exactly constant.
        components, _ = label((sign * signed >= 1.0) & interior)
        across = set(components[-normal_step]).intersection(components[-1]) - {0}
        if not across:
            continue
        texture_in_labels = texture[:, centers]
        supported = np.bincount(components[texture_in_labels].ravel())
        region_bits = {}
        for identity, center in zip(components[-1], centers, strict=True):
            if identity in across and identity < len(supported) and supported[identity]:
                region = spatial_support_region_index((interior_start, interior_stop - 1), int(center))
                region_bits[identity] = region_bits.get(identity, 0) | (1 << region)
        bounds = find_objects(components) if region_bits else ()
        for identity, bits in region_bits.items():
            if bits.bit_count() != 1 or (region := bits.bit_length() - 1) in witnesses:
                continue
            material_rows, material_cols = bounds[identity - 1]
            material = components[material_rows, material_cols] == identity
            row, col = np.argwhere(material & texture_in_labels[material_rows, material_cols])[0]
            cell_row = int((row + material_rows.start - along[0]) // normal_step)
            cell_col = int(centers[col + material_cols.start] // trace_step)
            first_center, last_center = centers[material_cols][[0, -1]]
            witnesses[region] = NativeTerminalTexture(
                region, sign, Box(int(first_center), material_rows.start, int(last_center) + 1, material_rows.stop),
                _pack(material),
                Box(int(cross[cell_col]), int(along[cell_row]), int(cross[cell_col + 1]), int(along[cell_row + 1])),
                float(signal[cell_row, cell_col]), float(fraction[cell_row, cell_col]),
            )
    return tuple(witnesses[region] for region in sorted(witnesses))


def terminal_cross_trace_interval(
    cross_support, enclosing_support, *, increasing_side, normal_length, depth, trace_step,
):
    end_domain = (FiniteInterval(float(normal_length - depth), float(normal_length - 1))
                  if increasing_side else FiniteInterval(0.0, float(depth - 1)))
    low, high = (
        _cross_full_line_projection(
            track.full_position_interval_px, track.observed_direction_interval_degrees,
            track.reference_trace_px, end_domain,
        )
        for track in (enclosing_support.minimum_track, enclosing_support.maximum_track)
    )
    interior_start = math.ceil(max(cross_support.minimum, low.maximum)) + 2 * trace_step
    interior_stop = math.floor(min(cross_support.maximum, high.minimum)) - 2 * trace_step
    return interior_start, interior_stop


def measure_native_source_terminal_padding(
    field,
    *,
    query,
    cross_support: FiniteInterval,
    enclosing_support,
    maximum_value_visits: int,
    maximum_temporary_bytes: int,
    persistent_input_bytes: int,
) -> NativeSourceTerminalWork | None:
    """Observe constant source-side fill and texture connected to its front."""
    pixels = field.source_rgb
    axis = query.boundary_axis
    trace_lattice = query.trace_positions_px
    normal_scale_px_per_mm = query.boundary_axis_scale_px_per_mm.minimum
    trace_scale_px_per_mm = query.trace_axis_scale_px_per_mm.minimum
    long_first = pixels if axis == BoundaryAxis.Y else pixels.transpose(1, 0, 2)
    normal_step = max(CONTENT.internal_subcells_per_axis, math.floor(normal_scale_px_per_mm * CONTENT.cell_extent_mm))
    trace_step = max(CONTENT.internal_subcells_per_axis, math.floor(trace_scale_px_per_mm * CONTENT.cell_extent_mm))
    normal_length, trace_length = long_first.shape[:2]
    depth = 16 * normal_step
    if (normal_length < 2 * depth or len(trace_lattice) < 2
            or 16 * trace_length > maximum_value_visits
            or persistent_input_bytes + 4096 + 16 * trace_length > maximum_temporary_bytes):
        return None
    measured = []
    proofs = []
    for increasing_side in (False, True):
        oriented = long_first if increasing_side else long_first[::-1]
        pad = oriented[-1, 0]
        if not np.all(oriented[-1] == pad):
            continue
        interior_start, interior_stop = terminal_cross_trace_interval(
            cross_support, enclosing_support, increasing_side=increasing_side,
            normal_length=normal_length, depth=depth, trace_step=trace_step,
        )
        if (
            interior_stop - interior_start < 3 * trace_step
            or not 0 < interior_start <= trace_lattice[0] < trace_lattice[-1] < interior_stop <= trace_length
        ):
            continue
        sites = depth * trace_length
        if (16 * trace_length + (len(measured) + 1) * 256 * sites > maximum_value_visits
                or persistent_input_bytes + 4096 + sum(p.retained_byte_bound for p in proofs)
                   + 132 * sites + 65536 > maximum_temporary_bytes):
            continue
        measured.append(increasing_side)
        tile = oriented[-depth:]
        pure = np.all(tile == pad, axis=2)
        if not (np.all(pure[:, :trace_step]) and np.all(pure[:, trace_length - trace_step:])):
            continue
        interior = pure[:, interior_start:interior_stop]
        if np.any(np.all(interior, axis=0)):
            continue
        front_by_column = depth - np.argmax(~interior[::-1], axis=0)
        front = int(front_by_column.min())
        back = int(front_by_column.max())
        if front < normal_step or back - front > normal_step:
            continue
        if depth - back < CONTENT.internal_subcells_per_axis:
            continue
        # The final constant row connects every same-code suffix to the same
        # physical exterior. The texture cells stop before the first suffix.
        texture = _texture_regions_at_pad(
            tile[:front], normal_step, trace_step, interior_start, interior_stop,
        )
        if len(texture) < 2:
            continue
        lengths, counts = np.unique(depth - front_by_column, return_counts=True)
        proofs.append(NativeSourceTerminalPadding(
            increasing_side,
            tuple(int(value) for value in pad),
            padded_front_interval(normal_length, depth, front, back, increasing_side),
            FiniteInterval(float(interior_start), float(interior_stop - 1)),
            tuple((int(a), int(b)) for a, b in zip(lengths, counts, strict=True)),
            texture,
        ))
    return NativeSourceTerminalWork(field.source_id, query.query_id, field.source_extent,
        axis, normal_step, trace_step, maximum_value_visits, maximum_temporary_bytes, persistent_input_bytes,
        tuple(measured), tuple(proofs))
