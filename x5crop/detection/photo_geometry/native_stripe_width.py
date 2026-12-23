"""Measure two complete photo widths on a partition with a partial interior edge."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_stock_partition import _stock_trace_sampling, _twice_stripe_medians
from .native_stripe_face import _join, _joint_contacts, _steps
from .native_partition_anchor import _reference_range
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .physical_identity import physical_observation_id
from .robust_line_fit import physical_line_region
from .template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence
from .template_model import SequenceBindingUse


@dataclass(frozen=True, slots=True)
class StripeWidthRead:
    bin_range: tuple[int, int]
    median_hex: str
    scene_parent: ObservationId
    scene_box: Box
    scene_rgb_hex: str
    first_end: tuple[tuple[int, int, FiniteInterval], ...]
    peak_protections: tuple[tuple[ObservationId, FiniteInterval], ...]
    first_start: tuple[tuple[int, int, FiniteInterval], ...] = ()
    positions: tuple[FiniteInterval, ...] = ()
    edge_ids: tuple[ObservationId, ...] = ()
    evidence: NativeCompartmentWidthEvidence | None = None

    def __post_init__(self):
        if (not self.median_hex or not self.scene_rgb_hex or not self.first_end or not self.scene_parent
                or not 0 <= self.bin_range[0] < self.bin_range[1]
                or len(self.scene_rgb_hex) != 12*self.scene_box.width*self.scene_box.height
                or len(self.peak_protections) != len(self.first_end)
                or len(set(p for p, _ in self.peak_protections)) != len(self.first_end)
                or self.scene_box.bottom != math.floor(min(r.minimum for _, _, r in self.first_end))
                or (self.evidence is None) != (not self.first_start and not self.positions and not self.edge_ids)):
            raise ValueError("leading width lost its registered cut or original scene")
        if self.evidence is not None and (
                not self.first_start or len(self.positions) != 4 or len(self.edge_ids) != 4
                or len(set(self.edge_ids)) != 4 or self.evidence.separator_material_ids != self.edge_ids
                or len(self.evidence.pairs) != 2
                or any(a.maximum >= b.minimum for a, b in zip(self.positions, self.positions[1:]))):
            raise ValueError("stripe widths require four ordered, independent contacts")


def _all_channels(rows, mask, traces, start, high, step, small, broad, bounds, reference, radius):
    """First exit on the wall, unique entry on the outer end. No search past a failed wall exit."""
    hits = {c: [] for c in range(3)}
    registered = []
    for index, (t, row, ok) in enumerate(zip(traces, rows, mask, strict=True)):
        if high:
            low, past = bounds
            exits = np.flatnonzero(~ok[low:past])
            candidates = () if not exits.size else (low+int(exits[-1])+1,)
        else:
            row, ok = row[::-1], ok[::-1]
            candidates = np.flatnonzero((~ok[:-1]) & ok[1:]) + 1
        sample = None
        for i in candidates:
            i = int(i)
            cut = (start+(i if high else len(row)-i))*step
            if not high and not bounds[0] <= cut-.5 <= bounds[1]:
                continue
            if i+broad+1 > len(row) or not ok[i:i+broad+1].all():
                continue
            steps = _steps(row, i, small, broad)
            if len(steps) != 3:
                continue
            if sample is not None:
                return {}
            sample = cut, steps
        if sample is None:
            continue
        registered.append(index)
        cut, steps = sample
        for c, (a, b) in steps.items():
            if not high:
                a, b = len(row)-b, len(row)-a
            hits[c].append((t, cut, FiniteInterval((start+a)*step-(step+1)*.5, (start+b)*step+(step-1)*.5)))
    selected = tuple(traces[i] for i in registered)
    if (len(selected) < 4 or registered[-1]-registered[0]+1 != len(selected)
            or not selected[0]+radius+.5 < reference < selected[-1]-radius-.5
            or independent_spatial_support_count(traces, selected) < (2 if high else SPATIAL_SUPPORT_REGION_COUNT)
            or not high and 2*len(selected) <= len(traces)):
        return {}
    # All three spectra must admit a common physical crossing on every
    # complete stripe, even when one channel alone would give a closer fit.
    if not high and not _joint_line(hits, reference, radius):
        return {}
    return {c: tuple(group) for c, group in hits.items()}


def _joint_line(hits, reference, radius, parents=()):
    joint = tuple(_joint_contacts(hits, tuple(hits)))
    if not joint or len(joint) != len(hits[0]) or any(s.maximum <= s.minimum for _, _, s in joint):
        return False
    constraints = [(x, s) for t, _, s in joint for x in (t-radius-.5, t+radius+.5)]
    constraints.extend((x, p.physical_position_interval_px) for p in parents
                       for x in (p.trace_coordinate_px-.5, p.trace_coordinate_px+.5))
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    return physical_line_region(tuple(constraints), slope, reference) is not None


def _envelope(hits):
    return tuple((row[0][0], row[0][1], FiniteInterval(min(s.minimum for _, _, s in row),
                                                       max(s.maximum for _, _, s in row)))
                 for row in zip(*hits.values(), strict=True))


def _extent(contacts, edge=None):
    positions = [s for _, _, s in contacts]
    if edge is not None:
        positions.extend((edge.full_position_interval_px, edge.effective_full_position_interval_px))
        if edge.position_protection_interval_px is not None:
            positions.append(edge.position_protection_interval_px)
    return FiniteInterval(min(p.minimum for p in positions), max(p.maximum for p in positions))


def _width(first, second, positions, query, template, source_id):
    pairs = []
    domain = template.frame_width_px
    for ids, a, b in ((first, *positions[:2]), (second, *positions[2:])):
        lo, hi = b.minimum-a.maximum, min(b.maximum-a.minimum, domain.maximum)
        if not domain.minimum < lo < hi:
            return None
        x, y = ids[::template.direction]
        pairs.append(DirectFrameWidthObservation(x, y, x, y, FiniteInterval(lo, hi)))
    if max(p.width_px.minimum for p in pairs) > min(p.width_px.maximum for p in pairs):
        return None
    return NativeCompartmentWidthEvidence(source_id, query.lane_id, first+second, tuple(pairs))


def measure_stripe_width(query, shape, template, wall, stock, texture, edges, raw, registered,
                         rows, mask, first, start_hits, end_face, work, scratch, *, source, replay):
    traces = query.trace_positions_px
    radius, step, _ = _stock_trace_sampling(query, shape)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    broad = math.ceil(SPEC.broad_material_window_px(scale)/step)
    reference = (shape[1]-1)*.5
    role = BoundaryRole.START if template.direction > 0 else BoundaryRole.END
    n = len(traces)
    size = len(registered) + len(texture.confirmed) + sum(1+len(e.transition_ids) for e in edges)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    checks = n*(vertices+(4*n+1)*len(edges))
    visits = (8192 + 256*(size+len(stock.normal_windows)) + 1024*checks
              + n*(32*len(rows[0])+512*small*broad+4096*n))
    temporary = scratch + 32768 + 2048*(size+vertices+n)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, visits, temporary):
        return None
    matched = _join(start_hits, edges, raw, query, registered, radius, False, role, local=False)
    by_id = {e.observation_id: e for e in edges}
    if matched is None:
        return None
    a, b = by_id[matched[0]], by_id[end_face.edge_id]
    if (a.measurement_basis != Basis.DIRECT_TRACE or a.trace_coordinates_px != traces
            or a.reference_trace_px != reference or b.reference_trace_px != reference
            or not set(a.transition_ids).isdisjoint(b.transition_ids)):
        return None
    anchor = (wall.first+step-1)//step-first
    reach = math.ceil(template.gap_prior_px.maximum/step)
    cuts = _all_channels(rows, mask, traces, first, True, step, small, broad,
                         (max(0, anchor-reach), anchor), reference, radius)
    if not cuts:
        return None
    end = _envelope(cuts)
    # Require a native, same-polarity peak at each exit, independent
    # of the opposite edge. No aggregate edge can supply a missing ray.
    peaks = {}
    for point in registered.values():
        peaks.setdefault(point.trace_coordinate_px, []).append(point)
    parents = []
    for t, _, span in end:
        local = [p for p in peaks.get(t, ()) if span.contains(p.canonical_coordinate_px)]
        if (len(local) != 1 or local[0].polarity != -1 or local[0].gradient_z < SPEC.gradient_z_minimum
                or local[0].tone_z < SPEC.tone_or_texture_z_minimum
                or local[0].left_tone_mean-local[0].right_tone_mean <= 1
                or raw.get(local[0].transition_id) != local[0]):
            return None
        parents.append(local[0])
    if len({p.query_id for p in parents}) != 1 or not _joint_line(cuts, reference, radius, parents):
        return None
    # Connect a previously verified photo patch to the entire center strip.
    # The scene endpoint is before the earliest plausible transition.
    extent = _extent(end)
    bottom = math.floor(extent.minimum)
    t = min(traces, key=lambda x: abs(x-reference))
    options = [r for r in texture.confirmed if r.ordinal == 1 and r.trace == t and r.separate_from_stock
               and r.cell.bottom <= bottom]
    if not options:
        return None
    scene = max(options, key=lambda r: r.cell.bottom)
    box = Box(min(scene.cell.left, math.floor(reference)-radius), scene.cell.top,
              max(scene.cell.right, math.ceil(reference)+radius+1), bottom)
    domain = template.frame_width_px
    delta = max(reference, shape[1]-1-reference)*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    limits = (extent.minimum-domain.maximum-delta, extent.maximum-domain.minimum+delta)
    lo = math.floor(limits[0]/step) - (small+broad+2)
    hi = math.ceil(limits[1]/step) + (small+broad+2)
    if lo < 0 or hi > first or box.width <= 0 or box.height <= 0:
        return None
    cells = n*(hi-lo)
    area = box.width*box.height
    facets = len(stock.planes)
    retained = 16384 + 2048*n + 24*cells + 12*area
    # There can be at most one complete broad stock run per B+1 bins.
    cost = (16384 + 128*area + cells*(128+32*facets+64*step*(2*radius+1)+512*small)
            + 256*len(stock.original_rgb_hex))
    space = temporary + retained + 128*area + 32*len(stock.original_rgb_hex) + cells*(256+64*step*(2*radius+1)+32*facets)
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, cost, space, retain=retained):
        return None
    if source is not None:
        medians = np.stack([_twice_stripe_medians(source[lo*step:hi*step, x-radius:x+radius+1],
                            hi-lo, step, 2*radius+1) for x in traces])
        bridge = source[box.top:box.bottom, box.left:box.right]
    else:
        if replay is None or replay.bin_range != (lo, hi) or len(replay.median_hex) != 24*cells or replay.scene_box != box:
            raise ValueError("leading width lost the original stripe or bridge interval")
        medians = np.frombuffer(bytes.fromhex(replay.median_hex), dtype='<u4').reshape(n, hi-lo, 3)
        bridge = _read_rgb(replay.scene_rgb_hex, (box.height, box.width))
    result = StripeWidthRead((lo, hi), medians.tobytes().hex(), scene.scene_parent_id, box, _rgb_bytes(bridge), end,
                             tuple((p.transition_id, p.physical_position_interval_px) for p in parents))
    if scene.original_rgb_hex != _rgb_bytes(bridge[:scene.cell.height, t-box.left]):
        raise ValueError("leading scene bridge changed the registered photo ray")
    stock_max = _read_rgb(stock.original_rgb_hex, (len(stock.original_rgb_hex)//12,)).astype(np.int32).max(axis=0)
    scanner = np.min([s.outward_rgb_minimum for s in wall.sides], axis=0)-NATIVE_CODE
    if not (np.any(bridge > stock_max+2*NATIVE_CODE, axis=2).all() and np.all(bridge < scanner)):
        return result
    colors = medians*.5
    stock_mask = _distance(colors.reshape(-1, 3), np.asarray(stock.planes)).reshape(n, hi-lo) == 0
    starts = _all_channels(colors, stock_mask, traces, lo, False, step, small, broad, limits, reference, radius)
    if not starts or not {t for t, _, _ in end} <= {t for t, _, _ in starts[0]}:
        return result
    opening = _join(starts, edges, raw, query, registered, radius, False, role, local=False)
    if opening is None or len(opening[1]) < 2:
        return result
    original = by_id[opening[0]]
    raw_groups = tuple(set(e.transition_ids) for e in (original, a, b)) + ({p.transition_id for p in parents},)
    if (original.reference_trace_px != reference or any(e.raw_evidence_group_id is not None for e in (original, a, b))
            or sum(map(len, raw_groups)) != len(set.union(*raw_groups))):
        return result
    start = _envelope(starts)
    positions = (_extent(start, original), extent, _extent(_envelope(start_hits), a), _extent(end_face.contacts, b))
    if any(x.maximum + 2*(broad+small+1)*step >= y.minimum for x, y in zip(positions, positions[1:])):
        return result
    identity = physical_observation_id("stripe-raw-exit", query.query_id, tuple(p.transition_id for p in parents))
    first_pair = original.observation_id, identity
    second_pair = a.observation_id, b.observation_id
    evidence = _width(first_pair, second_pair, positions, query, template, work.source_id)
    if evidence is None:
        return result
    return replace(result, first_start=start, positions=positions, edge_ids=first_pair+second_pair, evidence=evidence)


@dataclass(frozen=True, slots=True)
class StripeSceneConflict:
    role_index: int
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    first_boundary: FiniteInterval
    maximum_width: float
    guard: int
    scene_parent: ObservationId
    scene_box: Box

    def __post_init__(self):
        if (self.role_index < 0 or not self.observation_id or not self.scene_parent or self.guard <= 0
                or not math.isfinite(self.maximum_width) or self.maximum_width <= 0
                or not self.transition_ids or len(set(self.transition_ids)) != len(self.transition_ids)
                or self.first_boundary.maximum + self.maximum_width + self.guard + 1e-7 >= self.scene_box.bottom-1.5):
            raise ValueError("a first-edge conflict must miss the complete measured center pixel")


def refute_stripe_start(divider, fits, edges, guard, limit):
    """Even the widest physical photo from this edge cannot reach the center scene."""
    if divider is None or not divider.stripe_width_ready or not fits:
        return None, 0
    measurement = divider.connected_optical.stripe_width
    count = len(divider.roles.compartments)
    index = 0 if divider.direction > 0 else 2*count-1
    anchor = fits[0].role_bindings[index]
    if anchor is None or anchor.observation_id == measurement.edge_ids[0]:
        return None, 0
    edge = edges.get(anchor.observation_id)
    reference = (divider.source_shape[1]-1)*.5
    if edge is None or edge.physical_line_region is None:
        return None, 0
    n = len(edge.transition_ids)
    cost = 128 + 64*n*n + 32*(len(edge.physical_line_region.vertices)+len(fits)*(count+1))
    if cost > limit:
        return None, 0
    if (edge.measurement_basis != Basis.DIRECT_TRACE or edge.sequence_connection_constraint is not None
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT
            or edge.qualified_anchor_roles != (BoundaryRole.START if divider.direction > 0 else BoundaryRole.END,)
            or edge.polarity != 1 or edge.reference_trace_px != reference
            or edge.physical_line_region.reference_trace_px != reference
            or not measurement.scene_box.left <= reference < measurement.scene_box.right
            or edge.trace_coordinates_px != tuple(t for t, _ in divider.roles.compartments[0].original_trace_bounds)
            or anchor.use != SequenceBindingUse.PHASE_ANCHOR
            or any(f.template.count != count or f.template.direction != divider.direction or f.adjacency_relations
                   or f.role_bindings[index] != anchor or f.role_bindings[index ^ 1] is not None for f in fits)):
        return None, cost
    span = _reference_range(divider.roles, edge, fits, index)
    maximum = max(max(f.template.frame_width_px.maximum, f.pitch_fit.frame_width_px.maximum) for f in fits)
    if span is None or span.maximum + maximum + guard + 1e-7 >= measurement.scene_box.bottom-1.5:
        return None, cost
    return StripeSceneConflict(index, anchor.observation_id, edge.transition_ids, span, maximum, guard,
                               measurement.scene_parent, measurement.scene_box), cost


def _guarded_spans(scope, producer, direction):
    guard = SPEC.local_window_px(scope.input_context.scale_px_per_mm.maximum)//2
    spans = producer.projected_fit.model_full_role_intervals_px[::direction]
    return tuple(FiniteInterval(a.minimum-guard, b.maximum+guard)
                 for a, b in zip(spans[::2], spans[1::2], strict=True))


def stripe_guard_intervals(proof, direction):
    originals = ((s, p) for s in proof.scopes for p in s.members)
    for (scope, producer), member in zip(originals, proof.members, strict=True):
        if member.physical_refutation is None and member.initial_projection is not None:
            yield _guarded_spans(scope, producer, direction)


def stripe_window_contains_proof(proof, divider, *, windows=None):
    """No branch may use the width without the same photo identities and original extents."""
    from .template_initial_projection import measured_stripe_anchor

    optical = divider.connected_optical
    width = optical.stripe_width
    direction = divider.direction
    outputs = (proof.common_outputs if windows is None else windows)[::direction]
    if len(outputs) != len(divider.roles.compartments) or len(outputs) < 3 or optical.paired_texture is None:
        return False
    boxes = []
    for output in outputs:
        # The stripe route has no authority to trim even an off-scan obligation.
        polygon = output.required_source_footprint
        if polygon != output.requested_source_footprint:
            return False
        axis = int(divider.width_axis == BoundaryAxis.Y)
        u, v = zip(*((p[axis], p[1-axis]) for p in polygon), strict=True)
        boxes.append((min(u), max(u), min(v), max(v)))

    def contains(ordinal, cell):
        if not 1 <= ordinal <= len(boxes):
            return False
        low, high, left, right = boxes[ordinal-1]
        return (low <= cell.top-.5 and cell.bottom-.5 <= high and left <= cell.left-.5 and cell.right-.5 <= right)

    if (not contains(1, width.scene_box)
            or any(not boxes[0][0] <= s.minimum <= s.maximum <= boxes[0][1] for _, s in width.peak_protections)
            or not all(contains(ray.ordinal, ray.cell) for ray in optical.paired_texture.confirmed)):
        return False
    originals = ((s, p) for s in proof.scopes for p in s.members)
    for (scope, producer), member in zip(originals, proof.members, strict=True):
        if member.physical_refutation is not None:
            continue
        final = member.phase_assessment.best
        for fit in (producer.input_fit, final):
            if (fit.template.direction != direction or fit.template.count != len(outputs)
                    or tuple(None if b is None else b.observation_id for b in fit.role_bindings[::direction][:4])
                       != (width.edge_ids[0], None, *width.edge_ids[2:])):
                return False
        attempt = member.initial_projection
        if attempt is None:
            if producer.projection is not None and producer.projection.projected_out_bindings:
                return False
            continue
        if (attempt.stripe_anchor is None or attempt.stripe_anchor != measured_stripe_anchor(scope, producer, divider)
                or not attempt.stripe_anchor.check_projection(producer, attempt)):
            return False
        # Keep the superseded three-anchor model too, including its missing
        # opposite sides. Neither a narrower fit nor the raster can shrink it.
        spans = _guarded_spans(scope, producer, direction)
        if any(span.minimum < low or span.maximum > high
               for span, (low, high, _, _) in zip(spans, boxes, strict=True)):
            return False
    return True
