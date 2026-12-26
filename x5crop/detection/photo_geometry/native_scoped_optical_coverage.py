"""Bound original photo domains with scan rails connected to measured stock walls."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, PositionSource
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage, NativeCompartmentWork
from .native_exterior_contrast import outward_stock_contacts
from .native_rim_types import LiteralRailRead
from .native_optical_compartments import reserve_optical_compartment_prefixes
from .native_optical_exterior import (
    OpticalExteriorPlan, _original_prefix_lengths, _trace_window, replay_optical_prefix_lengths,
)


@dataclass(frozen=True, slots=True)
class ConnectedOpticalRails:
    plan: OpticalExteriorPlan
    first_connected_cuts_hex: tuple[str, str]


@dataclass(frozen=True, slots=True)
class NeighboringExterior:
    rail_blocks: tuple[tuple[str, ...], tuple[str, ...]]
    terminal_columns: tuple[str, str]
    visible_band: FiniteInterval
    guard: int

    def __post_init__(self):
        if (self.guard <= 0 or self.visible_band.width <= 0 or len(self.rail_blocks) != 2
                or len(self.terminal_columns) != 2 or not all(self.rail_blocks) or not all(self.terminal_columns)):
            raise ValueError("neighboring exterior lost a measured rail or terminal")


@dataclass(frozen=True, slots=True)
class ScopedOpticalCoverage:
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    prefix_masks: tuple[tuple[str, ...], tuple[str, ...]]
    literal_reads: tuple[LiteralRailRead, ...]
    neighboring: NeighboringExterior | None = None
    acquisition_spans: tuple[FiniteInterval, ...] = ()

    def __post_init__(self):
        if self.acquisition_spans and (self.neighboring is not None
                or len(self.acquisition_spans) != len(self.intervals)
                or any(not scan.minimum <= span.minimum < span.maximum <= scan.maximum
                       for scan, (span, _) in zip(self.acquisition_spans, self.intervals, strict=True))):
            raise ValueError("optical frame limits left their original measurement windows")
        if self.neighboring is not None and (self.literal_reads or len(self.prefix_masks) != 2
                or not all(self.prefix_masks) or any(y != self.neighboring.visible_band for _, y in self.intervals)):
            raise ValueError("whole-strip coverage must retain the same visible band in every window")


@dataclass(frozen=True, slots=True)
class ScopedOpticalAttempt:
    scope_ids: tuple[str, ...]
    coverage: ScopedOpticalCoverage | None
    work: NativeCompartmentWork

    def __post_init__(self):
        if (len(self.scope_ids) < 2 or len(set(self.scope_ids)) != len(self.scope_ids)
                or (self.coverage is None) != (self.work.retained_bytes == 0)
                or self.coverage is not None and len(self.coverage.intervals) != len(self.scope_ids)):
            raise ValueError('scoped optical work lost its complete original photo windows')


def reserve_scoped_optical_domains(domains, rails, work):
    traces = rails.plan.source_trace_length
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, 8192 + 64 * traces + 4096 * len(domains),
                        8192 + 16 * traces + 4096 * len(domains))


def _unpack_connected_depths(rails):
    plan = rails.plan
    result = []
    for encoded, rows in zip(rails.first_connected_cuts_hex, plan.row_counts, strict=True):
        if len(encoded) != 8 * plan.cell_count or encoded.strip('0123456789abcdef'):
            raise ValueError('scoped exterior lost its connected original rails')
        cuts = np.frombuffer(bytes.fromhex(encoded), dtype='<u4')
        if (cuts > rows).any():
            raise ValueError('scoped exterior rail cuts leave the measured scan')
        result.append(cuts)
    return tuple(result)


def _literal_prefix(rgb, anchor_depth, kernels):
    short, long, gap = kernels
    center = len(rgb) - anchor_depth
    cuts = outward_stock_contacts(rgb, short, long, gap,
                                  cut_limits=(center - gap, center + gap))
    if not len(cuts):
        return None
    # Keep the least outward extent certified by the complete recorded
    # suffix at the nearby signed contacts. Unknown samples stay in bounds.
    return min(anchor_depth, len(rgb) - int(cuts.max()) - gap)


def _clip_proven_domains(domains, partition):
    if not domains or len(domains) != len(partition.compartments):
        return ()
    direction = domains[0].direction
    spans = []
    for domain, part in zip(domains[::direction], partition.compartments, strict=True):
        left, right = domain.projected_boundaries_px
        low = max(-.5, part.source_normal_extent_px.minimum, left.minimum)
        high = min(part.source_normal_extent_px.maximum, right.maximum)
        if low >= high:
            return ()
        spans.append(FiniteInterval(low, high))
    return tuple(spans)


def _normal_interval(plan, cuts, prefixes, window):
    first, past = window
    stride = plan.cell_stride
    guards = []
    for connected, prefix in zip(cuts, prefixes, strict=True):
        # Every tile within this scope has a genuine two-sided continuation.
        maximum = min(int(connected[first // stride:(past - 1) // stride + 1].min()),
                      int(prefix[first:past].min()))
        guards.append(max(0, maximum - plan.kernels[2]))
    return FiniteInterval(guards[0] - .5, plan.source_normal_length - .5 - guards[1])


def _unbound_span(domain, frame, output, scan, normal, gap):
    """Limit the extra tilt reserve of a wholly modelled frame to reachable positions."""
    from .output_model import SequenceProjectionConstraintBasis

    parent = domain.lattice_input
    envelope = output.envelope
    first = 2*(domain.frame_ordinal-1)
    if (parent.fit.role_bindings[first:first+2] != (None, None)
            or frame.lane_ordinal != domain.frame_ordinal or envelope.lane_ordinal != domain.frame_ordinal
            or output.native_compartment_protection is not None
            or envelope.sequence_constraint_basis != SequenceProjectionConstraintBasis.GLOBAL_LATTICE_AUTHORITY
            or envelope.global_lattice_constraint_ids != tuple(c.constraint_id for c in parent.lattice_authority.constraints)
            or any(b.position_source != PositionSource.INFERRED_SEQUENCE or b.line_evidence is not None
                   for b in (frame.start, frame.end))):
        return scan
    k = int(domain.width_axis == BoundaryAxis.Y)
    # The original output has already projected all joint states. Account
    # for the entire possible visible height and both reference conventions.
    points = (*envelope.feasible_source_footprint, *envelope.canonical_source_footprint,
              *output.mandatory_source_footprint)
    low = min(normal.minimum, min(p[1-k] for p in points))
    high = max(normal.maximum, max(p[1-k] for p in points))
    reach = max(max(abs(t-low), abs(t-high)) for t in
                (parent.reference_trace_px, frame.start.reference_trace_px, frame.end.reference_trace_px))
    guard = gap + math.ceil(reach*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    left, right = min(p[k] for p in points), max(p[k] for p in points)
    # Remove space only on the wider side. Never move the far edge to
    # match an end already limited by the independently measured partition.
    a, b = min(left, scan.minimum), max(right, scan.maximum)
    excess = a+b-frame.start.canonical_position_px-frame.end.canonical_position_px
    if excess > 0:
        hi = max(right+guard, b-excess)
        if scan.minimum < hi < scan.maximum:
            return FiniteInterval(scan.minimum, hi)
    else:
        lo = min(left-guard, a-excess)
        if scan.minimum < lo < scan.maximum:
            return FiniteInterval(lo, scan.maximum)
    return scan


def _joint_spans(placement, outputs, domains, spans, normal, gap, work):
    from .template_lattice_photo_domain import PhotoFrameSpatialDomainBasis

    authority = placement.global_lattice_authority
    if authority is None or not any(d.start is None and d.end is None for d in domains):
        return spans
    n = len(spans)
    vertices = sum(len(o.mandatory_source_footprint)+len(o.envelope.feasible_source_footprint)
                   +len(o.envelope.canonical_source_footprint) for o in outputs)
    units = vertices + n*(1+len(authority.constraints))
    visits, memory = 8192+512*units, 16384+512*units
    if (visits > work.remaining_visits or memory > work.remaining_bytes or not work.reserve(
            NativeCompartmentStage.STOCK_OPTICAL_ORDINAL_OUTPUT, visits, memory, retain=4096+256*n)):
        return spans
    direction = domains[0].direction
    adjusted = []
    for domain, frame, output, scan, cross in zip(domains[::direction], placement.frames[::direction],
                                                 outputs[::direction], spans, normal, strict=True):
        if (domain.lattice_input.basis != PhotoFrameSpatialDomainBasis.DIRECT_LATTICE
                or domain.lattice_input.lattice_authority != authority
                or not domain.matches_sequence(placement.sequence_fit)
                or output.envelope.placement_id != placement.placement_id or output.width_axis != domain.width_axis
                or output.sequence_direction != direction or domain.direction != direction):
            return spans
        adjusted.append(_unbound_span(domain, frame, output, scan, cross, gap))
    return tuple(adjusted)


def measure_scoped_optical_coverage(pixels, rails, partition, domains, outputs, work, *, placement, replay=None):
    """Prove an exterior only over each already established native long domain."""
    original_plan = rails.plan
    shape = (original_plan.source_trace_length, original_plan.source_normal_length)
    axis = original_plan.width_axis
    if (pixels is not None and (pixels.shape != (shape[1], shape[0], 3) or pixels.dtype != np.uint16)
            or not outputs or any(output.lane_id != original_plan.lane_id or output.fixed_size != outputs[0].fixed_size
                                  for output in outputs)
            or tuple(domain.frame_ordinal for domain in domains) != tuple(range(1, len(outputs) + 1))):
        return None
    for domain in domains:
        extent = domain.source_extent
        expected_shape = (extent.width, extent.height) if axis == BoundaryAxis.X else (extent.height, extent.width)
        if domain.width_axis != axis or expected_shape != shape:
            return None
    spans = _clip_proven_domains(domains, partition)
    if not spans or len(spans) != len(outputs):
        return None
    windows = tuple(map(_trace_window, spans))
    cuts = _unpack_connected_depths(rails)
    stride = original_plan.cell_stride
    for first, past in windows:
        if not 0 <= first < past <= original_plan.cell_count * stride:
            return None
        if any(np.any(cut[first // stride:(past - 1) // stride + 1] >= rows)
               for cut, rows in zip(cuts, original_plan.row_counts, strict=True)):
            return None
    plan = replace(original_plan, protected_trace_windows=windows)
    if not reserve_optical_compartment_prefixes(plan, work):
        return None
    if replay is None:
        masks = ([], [])
        prefixes = tuple(_original_prefix_lengths(pixels, side, plan.exterior_rgb_maximum, windows, reverse,
                         observed_masks=record) for reverse, side, record in zip((False, True), plan.rails, masks, strict=True))
    else:
        masks = replay.prefix_masks
        prefixes = tuple(replay_optical_prefix_lengths(record, side, plan)
                         for side, record in zip(plan.rails, masks, strict=True))

    # If the original palette already fits the fixed crop, keep its protection.
    # Otherwise try a literal suffix only in columns blocking the required size.
    reads = []
    preliminary = tuple(_normal_interval(plan, cuts, prefixes, window) for window in windows)
    index = int(axis == BoundaryAxis.X)
    height = outputs[0].fixed_size.maximum_height_px
    gap = plan.kernels[2]
    planned = np.zeros((2, plan.source_trace_length), dtype=bool)
    for output, interval, (first, past) in zip(outputs[::domains[0].direction], preliminary, windows, strict=True):
        low = min(point[index] for point in output.mandatory_source_footprint)
        high = max(point[index] for point in output.mandatory_source_footprint)
        protected_low = min(low, interval.minimum)
        protected_high = max(high, interval.maximum)
        if protected_high - protected_low <= height:
            continue
        top = math.ceil(protected_high - height + .5 + gap)
        bottom = math.ceil(plan.source_normal_length - .5 - protected_low - height + gap)
        # If both original sides need work, preserve each actual half-plane
        # and check the combined numeric bounds after the paid reads.
        for side, needed in enumerate((top, bottom)):
            planned[side, first:past] |= prefixes[side][first:past] < needed
    counts = np.count_nonzero(planned, axis=1)
    literal_count = int(counts.sum())
    if literal_count:
        sample_count = sum(int(count) * rows for count, rows in zip(counts, plan.row_counts, strict=True))
        retained = 4096 + 512 * literal_count + 12 * sample_count
        if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PREFIX,
                            256 * sample_count, retained + 256 * max(plan.row_counts), retain=retained):
            return None
    literal_plan = tuple((side, int(coordinate)) for side, mask in enumerate(planned)
                         for coordinate in np.flatnonzero(mask))
    if replay is not None and literal_plan != tuple((int(item.increasing_side), item.coordinate) for item in replay.literal_reads):
        return None
    for number, (side, coordinate) in enumerate(literal_plan):
        rows = plan.row_counts[side]
        if replay is None:
            rgb = pixels[-rows:, coordinate] if side else pixels[:rows, coordinate][::-1]
            encoded = _rgb_bytes(rgb)
        else:
            encoded = replay.literal_reads[number].original_rgb_hex
            rgb = _read_rgb(encoded, (rows,))
        original_depth = int(cuts[side][coordinate // stride])
        depth = _literal_prefix(rgb, original_depth, plan.kernels)
        if depth is not None:
            prefixes[side][coordinate] = max(int(prefixes[side][coordinate]), depth)
        reads.append(LiteralRailRead(bool(side), coordinate, encoded))
    normal = tuple(_normal_interval(plan, cuts, prefixes, window) for window in windows)
    adjusted = _joint_spans(placement, outputs, domains, spans, normal, gap, work)
    return ScopedOpticalCoverage(tuple(zip(adjusted, normal, strict=True)), tuple(map(tuple, masks)), tuple(reads),
                                 acquisition_spans=spans if adjusted != spans else ())
