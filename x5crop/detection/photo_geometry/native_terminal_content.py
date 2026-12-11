"""Measure native texture connected to an independently registered terminal photo."""

from dataclasses import dataclass
from bisect import bisect_left
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval, ObservationId
from ..evidence.content_occupancy import _two_dimensional_structure
from ..evidence.content_occupancy_model import CONTENT_OCCUPANCY_MEASUREMENT_SPEC as CONTENT
from .native_exterior_cross_support import NATIVE_CODE
from .native_photo_material_membership import _native_luma
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeTerminalTextureCell:
    box: Box
    earlier_confirmed_scene: Box
    second_direction_signal: float
    second_direction_fraction: float


@dataclass(frozen=True, slots=True)
class NativeTerminalContent:
    ordinal: int
    increasing_side: bool
    observed_region: Box
    dark_upper_rgb: tuple[int, int, int]
    exterior_lower_rgb: tuple[int, int, int]
    cells: tuple[NativeTerminalTextureCell, ...]
    observed_cell_count: int


@dataclass(frozen=True, slots=True)
class NativeTerminalRoleRefutation:
    role_index: int
    observation_id: ObservationId
    observed_content: NativeTerminalTextureCell
    native_position_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class NativeSceneRoleRefutation:
    role_index: int
    observation_id: ObservationId
    scene_parent_id: ObservationId
    observed_cell: Box
    native_position_px: FiniteInterval


def raw_role_projection_regions(edge, variants):
    """Retain the complete physical domain of each original role variant."""
    if (not variants or not edge.full_direction_interval_degrees
            or any(binding is None or binding.observation_id != edge.observation_id
                   or binding.line_evidence is None for binding in variants)):
        return ()
    original_regions = [(edge.effective_full_position_interval_px, edge.full_direction_interval_degrees,
                        edge.reference_trace_px, edge.physical_line_region)]
    if edge.position_protection_interval_px is not None:
        original_regions.append((edge.position_protection_interval_px, edge.full_direction_interval_degrees,
                                 edge.reference_trace_px, edge.physical_line_region))
    # A fit can carry a larger raw positional domain, but cannot shrink the
    # original family that assigned the role in the first place.
    for binding in variants:
        line = binding.line_evidence
        angle = FiniteInterval(min(edge.full_direction_interval_degrees.minimum, line.fit_direction_interval_degrees.minimum),
                               max(edge.full_direction_interval_degrees.maximum, line.fit_direction_interval_degrees.maximum))
        original_regions.append((binding.full_position_interval_px, angle, line.reference_trace_px,
                                 line.physical_line_region))
        if line.sequence_connection_constraint is not None:
            connection = line.sequence_connection_constraint
            original_regions.append((connection.position_protection_interval_px, angle, line.reference_trace_px,
                                     connection.original_physical_line_region))
    return tuple(original_regions)


def project_role_at_cell(regions, box):
    trace = FiniteInterval(box.left-.5, box.right-.5)
    intervals = tuple(native_sequence_projection(*region, trace) for region in regions)
    return FiniteInterval(min(item.minimum for item in intervals), max(item.maximum for item in intervals))


def refute_terminal_role(content, index, edge, variants):
    """A full raw edge state cannot finish inside its independently observed photo."""
    regions = raw_role_projection_regions(edge, variants)
    if not regions:
        return None
    for witness in content.cells:
        box = witness.box
        limit = project_role_at_cell(regions, box)
        if (limit.maximum < box.top-.5 if content.increasing_side else limit.minimum > box.bottom-.5):
            return NativeTerminalRoleRefutation(index, edge.observation_id, witness, limit)
    return None


def _plane_pixels(pixels, exterior, material, channel_white, *, start, stop):
    source = pixels[start:stop]
    dark_upper = np.maximum.reduce([pixels[barrier.plan.first_row:barrier.plan.past_row][barrier.material_mask]
                                   .max(axis=0).astype(np.int32) for barrier in material]) + NATIVE_CODE
    white_lower = np.asarray(channel_white, dtype=np.int32) - NATIVE_CODE
    if np.any(dark_upper >= white_lower):
        return None
    scene_color = np.all((source > dark_upper) & (source < white_lower), axis=2)
    # The raw exterior calibration must still face the tested terminal region.
    if not (exterior[0] <= start < stop <= exterior[1]):
        return None
    return scene_color, tuple(map(int, dark_upper)), tuple(map(int, white_lower))


def measure_native_terminal_content(pixels, material, terminal, compartment, witnesses, *,
                                     trace_positions, normal_scale, transverse_scale,
                                     work_budget):
    """Observe a short source-owned collar without selecting candidate positions."""
    start, stop = terminal.normal_read_interval
    if not (0 <= start < stop <= pixels.shape[0] and material and trace_positions):
        return None
    normal_step = math.floor(CONTENT.cell_extent_mm * normal_scale)
    transverse_step = math.floor(CONTENT.cell_extent_mm * transverse_scale)
    if min(normal_step, transverse_step) < CONTENT.internal_subcells_per_axis:
        return None
    min_trace, max_trace = trace_positions[0], trace_positions[-1] + 1
    last_proven = (math.ceil(compartment.source_normal_extent_px.minimum+.5),
                   math.floor(compartment.source_normal_extent_px.maximum+.5))
    first, past = max(start, last_proven[0]), min(stop, last_proven[1])
    if not 0 <= first < past <= pixels.shape[0] or max_trace-min_trace < transverse_step:
        return None
    anchors = tuple(witnesses[index][0] for index in compartment.witness_indices
        if first <= witnesses[index][0].top < witnesses[index][0].bottom <= past)
    if not anchors:
        return None
    sites = (past-first) * pixels.shape[1]
    material_sites = sum(barrier.material_mask.size for barrier in material)
    from .native_compartment_work import NativeCompartmentStage
    retained = 8192 + 512 * len(trace_positions)
    if not work_budget.reserve(NativeCompartmentStage.TERMINAL_CONTENT, 320 * sites + 16 * material_sites,
            64 * sites + 16 * max(barrier.material_mask.size for barrier in material) + retained, retain=retained):
        return None
    stock = _plane_pixels(pixels, (start, stop), material, terminal.rgb_minimum, start=first, stop=past)
    if stock is None:
        return None
    lit, dark, white = stock
    labels, _ = label(lit)
    anchored = {}
    for anchor in anchors:
        exact = labels[anchor.top-first:anchor.bottom-first, anchor.left:anchor.right]
        for component in np.unique(exact):
            if component:
                anchored.setdefault(int(component), anchor)
    if not anchored:
        return None
    luma = _native_luma(pixels[first:past, min_trace:max_trace])
    height, width = luma.shape
    cells = {}
    original_cells = set()
    normal_phase_step = math.ceil(normal_step / CONTENT.internal_subcells_per_axis)
    cross_phase_step = math.ceil(transverse_step / CONTENT.internal_subcells_per_axis)
    for normal_offset in range(0, normal_step, normal_phase_step):
        rows = np.arange(normal_offset, height + 1, normal_step)
        if len(rows) < 2:
            continue
        for cross_offset in range(0, transverse_step, cross_phase_step):
            columns = np.arange(cross_offset, width + 1, transverse_step)
            if len(columns) < 2:
                continue
            signal, fraction = _two_dimensional_structure(luma, columns, rows, spec=CONTENT)
            measured = ((signal >= CONTENT.minimum_internal_gradient_signal_codes)
                & (fraction >= CONTENT.minimum_second_eigenvalue_fraction))
            for row, column in np.argwhere(measured):
                y0, y1 = map(int, rows[row:row+2])
                x0, x1 = map(int, columns[column:column+2] + min_trace)
                part = labels[y0:y1, x0:x1]
                reference = anchored.get(int(part[0, 0]))
                if reference is None or not np.all(part == part[0, 0]):
                    continue
                witness = Box(x0, y0 + first, x1, y1 + first)
                original_cells.add(witness)
                midpoint = (x0 + x1 - 1) / 2
                insertion = bisect_left(trace_positions, midpoint)
                choices = trace_positions[max(0, insertion-1):insertion+1]
                key = min(choices, key=lambda trace: abs(trace - midpoint))
                candidate = NativeTerminalTextureCell(witness, reference, float(signal[row, column]),
                    float(fraction[row, column]))
                existing = cells.get(key)
                if existing is None or (witness.top > existing.box.top if terminal.side_increasing
                                        else witness.bottom < existing.box.bottom):
                    cells[key] = candidate
    if not cells:
        return None
    return NativeTerminalContent(compartment.ordinal, terminal.side_increasing,
        Box(min_trace, first, max_trace, past), dark, white,
        tuple(cells[key] for key in sorted(cells)), len(original_cells))
