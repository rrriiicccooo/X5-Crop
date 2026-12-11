"""Join measured separator material to the true sides of a native source."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import NATIVE_CODE
from .native_material_compartments import observe_material_side_bridge
from .template_photo_support import native_sequence_projection


@dataclass(frozen=True, slots=True)
class NativeMaterialSideAnchor:
    observation_id: ObservationId
    transition_id: ObservationId
    trace: int
    full_position_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class NativeMaterialBarrierPlan:
    first_row: int
    past_row: int
    starts_px: tuple[int, ...]
    past_ends_px: tuple[int, ...]
    exterior_anchors: tuple[tuple[NativeMaterialSideAnchor, ...], tuple[NativeMaterialSideAnchor, ...]]
    short_kernel: int
    long_kernel: int
    exterior_reference_columns: int

    def work_bound(self, plane_count):
        rows = self.past_row - self.first_row
        width = len(self.starts_px)
        sites = rows * width
        bridges = sum(len(side) for side in self.exterior_anchors)
        temporary = (24 * sites + 24 * rows * min(width, 32) * plane_count
                     + 128 * width + 4096)
        visits = ((16 * plane_count + 24) * sites
                  + 64 * bridges * (width + self.exterior_reference_columns * self.long_kernel))
        return visits, temporary


@dataclass(frozen=True, slots=True)
class NativeMaterialBarrierSide:
    anchor: NativeMaterialSideAnchor
    bridge_px: FiniteInterval
    true_exterior_rgb: tuple[tuple[int, ...], tuple[int, ...]]


@dataclass(slots=True)
class NativeMaterialBarrier:
    plan: NativeMaterialBarrierPlan
    mask: np.ndarray
    material_mask: np.ndarray
    sides: tuple[tuple[NativeMaterialBarrierSide, ...], tuple[NativeMaterialBarrierSide, ...]]


def plan_material_barrier(source_shape, left_edges, right_edges, exterior_anchors, *,
                          short_kernel, long_kernel, exterior_reference_columns, work_budget):
    """Use the shared interior of every original separator edge alternative."""
    height, width = source_shape
    if (not left_edges or not right_edges or len(exterior_anchors) != 2
            or any(not anchors for anchors in exterior_anchors)
            or not 0 < short_kernel <= long_kernel or not 1 < exterior_reference_columns < width // 2):
        return None
    edges = (*left_edges, *right_edges)
    if any(edge.physical_line_region is None or edge.full_direction_interval_degrees is None for edge in edges):
        return None
    visits = 16 * width * sum(1 + len(edge.physical_line_region.vertices) for edge in edges)
    if not work_budget.reserve(NativeCompartmentStage.BARRIER_PLAN, visits,
            4096 + 512 * width, retain=4096 + 96 * width):
        return None

    def project(edge, trace):
        return native_sequence_projection(edge.effective_full_position_interval_px,
            edge.full_direction_interval_degrees, edge.reference_trace_px, edge.physical_line_region, trace)

    traces = tuple(FiniteInterval.exact(x) for x in range(width))
    starts = tuple(math.floor(max(project(edge, trace).maximum for edge in left_edges)) + 1 for trace in traces)
    ends = tuple(math.ceil(min(project(edge, trace).minimum for edge in right_edges)) for trace in traces)
    first, past = min(starts), max(ends)
    if (not 0 < first < past < height
            or any(end - start < 2 for start, end in zip(starts, ends, strict=True))):
        return None
    anchors = tuple(tuple(row for row in side if first <= row.trace < past) for side in exterior_anchors)
    if any(not side for side in anchors):
        return None
    return NativeMaterialBarrierPlan(first, past, starts, ends, anchors,
        short_kernel, long_kernel, exterior_reference_columns)


def _read_side(pixels, material, plan, anchor, *, reverse):
    """Require a true exterior segment on the held-out original raw row."""
    width = pixels.shape[1]
    x = anchor.full_position_px
    original = FiniteInterval(width - 1 - x.maximum, width - 1 - x.minimum) if reverse else x
    kernel = plan.long_kernel
    stop = min(width, math.ceil(original.maximum) + kernel + 1)
    if not plan.exterior_reference_columns + kernel < stop <= width // 2:
        return None
    trace = anchor.trace
    if not kernel <= trace < pixels.shape[0] - kernel:
        return None
    source = pixels[:, ::-1] if reverse else pixels
    cols = plan.exterior_reference_columns
    reference = np.concatenate((source[trace-kernel:trace, :cols], source[trace+1:trace+1+kernel, :cols]))
    rgb = source[trace, :stop]
    low, high = reference.min(axis=(0, 1)).astype(np.int32), reference.max(axis=(0, 1)).astype(np.int32)
    if np.any(high - low > NATIVE_CODE):
        return None
    exterior = np.all((rgb >= low - NATIVE_CODE) & (rgb <= high + NATIVE_CODE), axis=1)
    row = material[trace-plan.first_row, ::-1] if reverse else material[trace-plan.first_row]
    result = observe_material_side_bridge(rgb, exterior, row[:stop], original,
        short_kernel=plan.short_kernel, long_kernel=kernel)
    if result is None:
        return None
    kept = FiniteInterval(width - 1 - result.maximum, width - 1 - result.minimum) if reverse else result
    return NativeMaterialBarrierSide(anchor, kept, (tuple(map(int, low)), tuple(map(int, high))))


def observe_material_barrier(pixels, plan, reference_planes, registered_traces, *,
                             work_budget):
    """Keep the unique native carrier component with both proved side joints."""
    if (pixels.dtype != np.uint16 or pixels.ndim != 3 or pixels.shape[2] != 3
            or not registered_traces or len(plan.starts_px) != pixels.shape[1]
            or not 0 <= registered_traces[0] <= registered_traces[-1] < pixels.shape[1]):
        return None
    planes = np.asarray(reference_planes, dtype=np.float64)
    if planes.ndim != 2 or planes.shape[1] != 4 or not len(planes) or not np.isfinite(planes).all():
        return None
    visits, memory = plan.work_bound(len(planes))
    if not work_budget.reserve(NativeCompartmentStage.BARRIERS, visits, memory,
            retain=2 * (plan.past_row - plan.first_row) * pixels.shape[1]):
        return None

    width = pixels.shape[1]
    shape = (plan.past_row - plan.first_row, width)
    native = np.empty(shape, dtype=np.bool_)
    original = pixels[plan.first_row:plan.past_row]
    ys = np.arange(plan.first_row, plan.past_row)[:, None]
    normals = planes[:, :3]
    offsets = planes[:, 3] - NATIVE_CODE * np.abs(normals).sum(axis=1)
    for left in range(0, width, 32):
        right = min(width, left + 32)
        starts = np.asarray(plan.starts_px[left:right])
        ends = np.asarray(plan.past_ends_px[left:right])
        distance = (original[:, left:right] @ normals.T + offsets).max(axis=-1)
        native[:, left:right] = (starts <= ys) & (ys < ends) & (distance <= 0)
    components, _ = label(native)
    shared = set.intersection(*(set(map(int, components[:, trace])) for trace in registered_traces)) - {0}
    if len(shared) != 1:
        return None
    material = components == shared.pop()
    sides = tuple(tuple(witness for anchor in anchors
                       if (witness := _read_side(pixels, material, plan, anchor, reverse=reverse)) is not None)
                  for reverse, anchors in enumerate(plan.exterior_anchors))
    if any(not witnesses for witnesses in sides):
        return None
    barrier = material.copy()
    for witness in sides[0]:
        barrier[witness.anchor.trace-plan.first_row, :math.floor(witness.bridge_px.maximum)+1] = True
    for witness in sides[1]:
        barrier[witness.anchor.trace-plan.first_row, math.ceil(witness.bridge_px.minimum):] = True
    return NativeMaterialBarrier(plan, barrier, material, sides)
