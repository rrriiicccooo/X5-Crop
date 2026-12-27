"""Protect original photo compartments from guarded material and exact scan exterior."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_guarded_contour import GuardedContourRead, measure_guarded_contour
from .native_guarded_face_projection import _native_face_hull, reserve_face_projection, separated_contour_hull
from .native_guarded_flanks import GuardedFlankRead, measure_flanks
from .native_partition_exterior import (
    PartitionExteriorPlan, PartitionExteriorRead, PartitionExteriorSide,
    observe_partition_exterior, replay_partition_exterior,
)
from .native_photo_material_membership import _unpack
from .native_source_material_reference import source_exterior_front_coordinates


@dataclass(frozen=True, slots=True)
class GuardedSourceFace:
    divider_ordinal: int
    increasing_side_dark: bool
    complete_face_pairs: tuple[tuple[ObservationId, ObservationId], ...]
    original_edge_ids: tuple[ObservationId, ...]
    original_normal_hull_px: FiniteInterval


@dataclass(frozen=True, slots=True)
class GuardedSourcePhoto:
    source_ordinal: int
    original_normal_interval_px: FiniteInterval
    protected_normal_interval_px: FiniteInterval
    protected_trace_interval_px: FiniteInterval
    left_face: GuardedSourceFace | None
    right_face: GuardedSourceFace | None
    exterior_read: PartitionExteriorRead
    prior_normal_interval_px: FiniteInterval | None = None


@dataclass(frozen=True, slots=True)
class GuardedSourceProtection:
    source_id: str
    lane_id: str
    query_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    direction: int
    guard_px: int
    exterior_rgb: tuple[int, int, int]
    exact_terminal_cuts_px: tuple[float, float]
    photos: tuple[GuardedSourcePhoto, ...]
    contour_reads: tuple[GuardedContourRead, ...] = ()
    flank_reads: tuple[GuardedFlankRead, ...] = ()

    def __post_init__(self):
        length, width = self.source_shape
        leading, trailing = self.exact_terminal_cuts_px
        if (not self.source_id or not self.lane_id or not self.query_id
                or not isinstance(self.width_axis, BoundaryAxis) or self.direction not in (-1, 1)
                or type(length) is not int or type(width) is not int or min(length, width) < 2
                or type(self.guard_px) is not int or not 0 < self.guard_px < width
                or len(self.exterior_rgb) != 3 or any(type(value) is not int or not 0 <= value <= 65535
                                                       for value in self.exterior_rgb)
                or not -.5 <= leading < trailing <= length - .5 or len(self.photos) < 2):
            raise ValueError('guarded protection lost its measured source extent')
        for index, photo in enumerate(self.photos, 1):
            original, normal, trace = (photo.original_normal_interval_px, photo.protected_normal_interval_px,
                                       photo.protected_trace_interval_px)
            read = photo.exterior_read
            prior = photo.prior_normal_interval_px
            if prior is not None and not (original.minimum <= prior.minimum <= normal.minimum
                                           and normal.maximum <= prior.maximum <= original.maximum):
                raise ValueError('measured face escaped the preceding protection interval')
            if (photo.source_ordinal != index
                    or not -.5 <= original.minimum <= normal.minimum < normal.maximum <= original.maximum <= length - .5
                    or not -.5 <= trace.minimum < trace.maximum <= width - .5
                    or read is None or read.frame_ordinal != index or read.anchor_ordinal != index
                    or read.plan.source_normal_length != width
                    or read.plan.exterior_rgb != self.exterior_rgb or read.plan.native_guard_px != self.guard_px
                    or not read.plan.protected_trace_interval_px.contains(original.minimum)
                    or not read.plan.protected_trace_interval_px.contains(original.maximum)
                    or photo.left_face is not None and (index == 1 or photo.left_face.divider_ordinal != index - 1
                                                        or photo.left_face.increasing_side_dark)
                    or photo.right_face is not None and (index == len(self.photos) or photo.right_face.divider_ordinal != index
                                                         or not photo.right_face.increasing_side_dark)):
                raise ValueError('guarded protection changed an original compartment or exterior read')

    @property
    def source_order_intervals(self):
        return tuple((photo.protected_normal_interval_px, photo.protected_trace_interval_px)
                     for photo in self.photos)


def _terminal_cut(front, pixels, exact_rgb, width):
    first, past = front.plan.normal_interval
    mask = _unpack(front.exterior_mask_hex, (past - first, width))
    if pixels is not None:
        original = pixels[first:past]
        if not front.plan.increasing_side:
            original = original[::-1]
        if not np.array_equal(mask, np.all(original == exact_rgb, axis=-1)):
            raise ValueError('terminal protection lost its original exact scanner mask')
    contour = source_exterior_front_coordinates(mask, front.plan)
    if contour is None or any(contour[trace] != position for trace, position in front.contacts):
        raise ValueError('terminal protection changed its original scanner contacts')
    # Do not extrapolate a selected ray. Use the most outward possible
    # non-exterior source pixel over the entire measured transverse raster.
    return float(contour.max()) - .5 if front.plan.increasing_side else float(contour.min()) + .5


def _exterior_plan(dividers, original, shape, exact_rgb, guard, reach):
    length, width = shape
    first = min(math.floor(original.minimum + .5), *(d.plan.read_interval[0] for d in dividers))
    past = max(math.ceil(original.maximum + .5), *(d.plan.read_interval[1] for d in dividers))
    contacts = ({}, {})
    rows = [0, 0]
    for divider in dividers:
        for index, join in enumerate(divider.joins):
            if join.exterior_rgb_minimum != exact_rgb or join.exterior_rgb_maximum != exact_rgb:
                continue
            first_non_exterior = next((i for i, rgb in enumerate(join.oriented_source_rgb)
                                      if rgb != exact_rgb), None)
            if first_non_exterior is None:
                continue
            if contacts[index].setdefault(join.original_coordinate, first_non_exterior) != first_non_exterior:
                return None
            physical_limit = (math.ceil(join.transverse_bridge_px.maximum) if index == 0 else
                              width - math.floor(join.transverse_bridge_px.minimum))
            rows[index] = max(rows[index], physical_limit + reach, first_non_exterior + 1)
    if not all(contacts) or sum(rows) >= width or not 0 <= first < past <= length:
        return None
    sides = tuple(PartitionExteriorSide(rows[i], tuple(sorted(contacts[i].items()))) for i in range(2))
    return PartitionExteriorPlan(width, (first, past), FiniteInterval(first - .5, past - .5),
                                 exact_rgb, guard, sides)


def _verify_join_pixels(original, dividers, plan):
    for divider in dividers:
        for side, join in enumerate(divider.joins):
            if join.original_coordinate not in {trace for trace, _ in plan.sides[side].contacts}:
                continue
            rgb = np.asarray(join.oriented_source_rgb, dtype=np.uint16)
            samples = original[join.original_coordinate]
            samples = samples[-1:-len(rgb)-1:-1] if side else samples[:len(rgb)]
            if not np.array_equal(samples, rgb):
                raise ValueError('photo protection used another scan rail instead of the original join')


def _complete_faces(aliases, facts, raw, traces):
    side = frozenset(aliases)
    return tuple(fact for fact in facts
                 if (fact.original_edge_id in side and fact.material_edge_id in side
                     and tuple(sample.trace for sample in fact.samples) == traces
                     and all(sample.source_transition_ids and all(
                         (point := raw.get(key)) is not None and point.trace_coordinate_px == sample.trace
                         for key in sample.source_transition_ids) for sample in fact.samples)))


def _face_bounds(ordinal, dark, dividers, connected, edges, raw, traces, span):
    if not 1 <= ordinal <= len(dividers):
        return None
    divider = dividers[ordinal - 1]
    aliases = divider.plan.left_ids if dark else divider.plan.right_ids
    completed = _complete_faces(aliases, connected.get((ordinal, dark), ()), raw, traces)
    if not completed or len({fact.material_group_id for fact in completed}) != 1:
        return None
    measured = _native_face_hull(aliases, dark, edges, raw, span)
    if measured is None:
        return None
    return GuardedSourceFace(ordinal, dark, tuple((f.original_edge_id, f.material_edge_id) for f in completed),
                             aliases, measured)


def _tighten_registered_faces(photo, connected, edges, raw, traces, witness, guard, work):
    lo, hi = photo.protected_normal_interval_px.minimum, photo.protected_normal_interval_px.maximum
    for face in (photo.left_face, photo.right_face):
        if face is None:
            continue
        dark = face.increasing_side_dark
        if (hi <= witness.maximum if dark else lo >= witness.minimum):
            continue
        ids = face.original_edge_ids
        facts = connected[face.divider_ordinal, dark]
        if not reserve_face_projection(work, ids, edges, facts, len(traces)):
            continue
        complete = _complete_faces(ids, facts, raw, traces)
        hull = _native_face_hull(ids, dark, edges, raw, photo.protected_trace_interval_px, faces=complete)
        if dark:
            hi = min(hi, max(witness.maximum, hull.maximum+guard))
        else:
            lo = max(lo, min(witness.minimum, hull.minimum-guard))
    return FiniteInterval(lo, hi)


def measure_guarded_source_protection(pixels, guarded, query, edges, raw, work, *, replay=None):
    """Read or replay every compartment on the source's original two raster axes.

    The normal raster axis is the long photo-order axis. Edges and raw points
    are the original registered mappings, including broad separator aliases.
    """
    from .native_raster_guarded_partition import GuardedRasterOrdinalEvidence

    if not isinstance(guarded, GuardedRasterOrdinalEvidence):
        return None
    if ((guarded.source_id, guarded.lane_id) != (work.source_id, work.lane_id)
            or (query.lane_id, query.boundary_axis) != (guarded.lane_id, guarded.width_axis)
            or any(t.exterior.query_id != query.query_id for t in guarded.terminal_reads)
            or pixels is not None and replay is not None
            or pixels is not None and (pixels.dtype != np.uint16 or pixels.shape != (*guarded.source_shape, 3))):
        raise ValueError('guarded photo protection lost its source, query, or replay inputs')
    length, width = guarded.source_shape
    exact_rgb = guarded.terminal_reads[0].exterior.rgb_minimum
    if any(t.exterior.rgb_minimum != exact_rgb or t.exterior.rgb_maximum != exact_rgb
           for t in guarded.terminal_reads):
        return None
    parts = guarded.partition.compartments
    dividers = guarded.divider_reads
    traces = query.trace_positions_px
    if any(tuple(t for t, _ in p.original_trace_bounds) != traces for p in parts):
        raise ValueError('guarded photo protection lost its original trace lattice')
    scale = query.boundary_axis_scale_px_per_mm.maximum
    guard = SPEC.transition_gap_px(scale)
    reach = 2 * SPEC.local_window_px(scale) + 1
    face_count = 0 if guarded.face_read is None else len(guarded.face_read.plans)
    if replay is not None and (not isinstance(replay, GuardedSourceProtection)
                               or len(replay.photos) != len(parts)):
        raise ValueError('guarded source protection replay omitted an original compartment')
    initial = 4096 + 128 * (len(parts) + len(dividers))
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, initial, initial):
        return None
    alias_count = sum(len(divider.plan.left_ids) + len(divider.plan.right_ids) for divider in dividers)
    witnesses = len(guarded.original_content_cells)
    planning = 4096 + 256 * (len(parts) + alias_count + face_count + witnesses)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, planning, planning):
        return None
    aliases = tuple(e for divider in dividers for e in (*divider.plan.left_ids, *divider.plan.right_ids))
    atom_count = sum(len(edges[e].transition_ids) for e in aliases if e in edges)
    face_work = 4096 + 1024 * (len(aliases) + face_count * len(traces)) + 128 * atom_count
    retained = 4096 + 1024 * (len(parts) + len(aliases))
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN, face_work,
                        retained + 1024 * face_count + 128 * atom_count, retain=retained):
        return None
    terminal_sizes = tuple(width * (t.front.plan.normal_interval[1] - t.front.plan.normal_interval[0])
                           for t in guarded.terminal_reads)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_TERMINALS, 32 * sum(terminal_sizes),
                        24 * max(terminal_sizes) + 128 * width):
        return None
    cuts = tuple(_terminal_cut(t.front, pixels, exact_rgb, width)
                 for t in guarded.terminal_reads)
    if not -.5 <= cuts[0] < cuts[1] <= length - .5:
        raise ValueError('exact terminal exterior does not enclose its source photographs')
    connected = {}
    for plan, face in (() if guarded.face_read is None else guarded.face_read.connected_faces):
        connected.setdefault((plan.divider_ordinal, plan.increasing_side_dark), []).append(face)
    extra = {part.ordinal: [] for part in parts}
    for item in guarded.partition.unassigned:
        for ordinal in item.intersected_ordinals:
            extra[ordinal].append(item.witness_index)
    unknown = tuple(guarded.original_content_cells[item.witness_index][0]
                    for item in guarded.partition.unassigned if not item.intersected_ordinals)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_ORDINAL_OUTPUT,
                        32 * len(unknown) * len(parts), 128 * (len(parts) + len(unknown))):
        return None
    plans = []
    for index, part in enumerate(parts):
        adjacent = dividers[max(0, index - 1):index + 1]
        original = FiniteInterval(max(-.5, part.source_normal_extent_px.minimum - guard),
                                  min(length - .5, part.source_normal_extent_px.maximum + guard))
        boxes = tuple(guarded.original_content_cells[j][0] for j in (*part.witness_indices, *extra[part.ordinal]))
        boxes += tuple(box for box in unknown if box.top - .5 <= original.maximum
                       and original.minimum <= box.bottom - .5)
        if not boxes:
            return None
        observed_minimum = min(box.top - .5 for box in boxes)
        observed_maximum = max(box.bottom - .5 for box in boxes)
        original = FiniteInterval(min(original.minimum, observed_minimum), max(original.maximum, observed_maximum))
        plan = _exterior_plan(adjacent, original, guarded.source_shape, exact_rgb, guard, reach)
        if plan is None:
            return None
        plans.append((part, original, adjacent, boxes, plan))
    prefix_reads = tuple((plan.value_visit_bound + 16 * sum(side.row_count for side in plan.sides),
                          plan.temporary_byte_bound + 4096,
                          4096 + 16 * (plan.source_trace_interval[1] - plan.source_trace_interval[0]))
                         for _, _, _, _, plan in plans)
    prefix_peak = prefix_retained = 0
    for _, temporary, retain in prefix_reads:
        prefix_peak = max(prefix_peak, prefix_retained + temporary)
        prefix_retained += retain
    if prefix_reads and not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PREFIX,
            sum(visit for visit, _, _ in prefix_reads), max(prefix_peak, prefix_retained), retain=prefix_retained):
        return None

    photos = []
    witness_bounds = []
    for index, (part, original, adjacent, boxes, plan) in enumerate(plans):
        span = FiniteInterval(-.5, width - .5)
        if pixels is None:
            if replay is None:
                raise ValueError('guarded source protection lost its paid original exterior reads')
            saved = replay.photos[index].exterior_read
            observed = (None if saved.observation is None else
                        replay_partition_exterior(plan, saved.observation.original_prefix_lengths_hex))
        else:
            _verify_join_pixels(pixels, adjacent, plan)
            observed = observe_partition_exterior(pixels.transpose(1, 0, 2), plan)
        exterior = PartitionExteriorRead(part.ordinal, part.ordinal, plan, observed)
        if observed is not None:
            span = observed.protected_normal_interval_px
        span = FiniteInterval(min(span.minimum, *(box.left - .5 for box in boxes)),
                              max(span.maximum, *(box.right - .5 for box in boxes)))
        left = _face_bounds(index, False, dividers, connected, edges, raw, traces, span)
        right = _face_bounds(index + 1, True, dividers, connected, edges, raw, traces, span)
        lower = (cuts[0] if index == 0 else original.minimum if left is None
                 else left.original_normal_hull_px.minimum - guard)
        upper = (cuts[1] if index + 1 == len(parts) else original.maximum if right is None
                 else right.original_normal_hull_px.maximum + guard)
        observed_minimum = min(box.top - .5 for box in boxes)
        observed_maximum = max(box.bottom - .5 for box in boxes)
        witness_bounds.append(FiniteInterval(observed_minimum, observed_maximum))
        normal = FiniteInterval(max(original.minimum, min(lower, observed_minimum)),
                                min(original.maximum, max(upper, observed_maximum)))
        photos.append(GuardedSourcePhoto(part.ordinal, original, normal, span, left, right, exterior))
    # A verified face can identify the divider for a direct material check
    # across from it. Contour reads never serve as new opposite faces.
    prior = tuple(photo.protected_normal_interval_px for photo in photos)
    reads = []
    deferred = []
    local = SPEC.local_window_px(scale)

    def check_contour(ordinal, dark, hull, separated=None):
        divider = dividers[ordinal-1]
        index = ordinal-1 if dark else ordinal
        photo = photos[index]
        span = photo.protected_trace_interval_px
        previous = (None if replay is None or len(reads) >= len(replay.contour_reads)
                    else replay.contour_reads[len(reads)])
        normal = photo.protected_normal_interval_px
        read = measure_guarded_contour(pixels, divider, ordinal, dark, parts[ordinal-1], parts[ordinal],
            span, normal, hull, edges, raw, guarded.face_read.references, guard, local,
            guarded.source_shape, work, replay=previous, separated=separated)
        if read is None:
            return
        reads.append(read)
        if read.protected_limit_px is None:
            return
        lo, hi = normal.minimum, normal.maximum
        if dark:
            hi = min(hi, max(witness_bounds[index].maximum, read.protected_limit_px))
        else:
            lo = max(lo, min(witness_bounds[index].minimum, read.protected_limit_px))
        bounded = FiniteInterval(lo, hi)
        if bounded != normal:
            photos[index] = replace(photo, protected_normal_interval_px=bounded, prior_normal_interval_px=prior[index])

    for ordinal, divider in enumerate(dividers, 1):
        left_photo, right_photo = photos[ordinal-1:ordinal+1]
        dark = left_photo.right_face is None
        if dark == (right_photo.left_face is None):
            continue
        photo = left_photo if dark else right_photo
        aliases = divider.plan.left_ids if dark else divider.plan.right_ids
        far = photo.left_face if dark else photo.right_face
        by_edge = {} if far is not None and len(aliases) > 1 else None
        hull = _native_face_hull(aliases, dark, edges, raw, photo.protected_trace_interval_px, by_edge=by_edge)
        if hull is None:
            continue
        normal = photo.protected_normal_interval_px
        if by_edge and (hull.maximum + guard >= normal.maximum if dark else hull.minimum - guard <= normal.minimum):
            deferred.append((ordinal, dark, aliases, hull, by_edge))
        else:
            check_contour(ordinal, dark, hull)
    for i, photo in enumerate(photos):
        refined = _tighten_registered_faces(photo, connected, edges, raw, traces, witness_bounds[i], guard, work)
        if refined != prior[i]:
            photos[i] = replace(photo, protected_normal_interval_px=refined, prior_normal_interval_px=prior[i])
    # Both sides must already be known. An additional read can reduce only
    # angular reserve, never establish the opposing face or the slot identity.
    flanks = []
    confirmed = {(r.divider_ordinal, r.increasing_side_dark) for r in reads
                 if r.protected_limit_px is not None and r.clipped_trace_cut is None}
    for ordinal, divider in enumerate(dividers, 1):
        for dark in (True, False):
            index = ordinal-1 if dark else ordinal
            other = ordinal if dark else ordinal-1
            photo = photos[index]
            far_face = photo.left_face if dark else photo.right_face
            far_side = (index if dark else index+1, not dark)
            if far_face is None and far_side not in confirmed:
                continue
            opposite = photos[other].left_face if dark else photos[other].right_face
            face = photo.right_face if dark else photo.left_face
            if opposite is None or (face is None and (ordinal, dark) not in confirmed):
                continue
            current = photo.protected_normal_interval_px
            witness = witness_bounds[index]
            if (current.maximum <= witness.maximum if dark else current.minimum >= witness.minimum):
                continue
            aliases = divider.plan.left_ids if dark else divider.plan.right_ids
            facts = connected.get((ordinal, dark), ())
            previous = (None if replay is None or len(flanks) >= len(replay.flank_reads)
                        else replay.flank_reads[len(flanks)])
            read = measure_flanks(pixels, ordinal, dark, aliases, edges, raw, photo.protected_trace_interval_px,
                parts[index].original_trace_bounds, parts[other].original_trace_bounds, facts,
                guarded.face_read.references, guard, SPEC.local_window_px(scale), guarded.source_shape,
                current, witness, work, divider=divider, replay=previous)
            if read is None:
                continue
            flanks.append(read)
            limit = read.protected_limit_px
            if limit is None:
                continue
            bounded = (FiniteInterval(current.minimum, limit) if dark else FiniteInterval(limit, current.maximum))
            photos[index] = replace(photo, protected_normal_interval_px=bounded, prior_normal_interval_px=prior[index])
    # Pay for the extra check only after all original faces and flanks.
    # It cannot establish either endpoint for another deduction.
    for ordinal, dark, aliases, hull, by_edge in deferred:
        index, peer_index = (ordinal-1, ordinal) if dark else (ordinal, ordinal-1)
        target, peer = photos[index], photos[peer_index]
        separated = separated_contour_hull(aliases, dark, edges, raw, target.protected_trace_interval_px,
            parts[index].original_trace_bounds, parts[peer_index].original_trace_bounds,
            target.protected_normal_interval_px, guard, local, work, by_edge=by_edge,
            contact=peer.left_face if dark else peer.right_face, facts=connected.get((ordinal, not dark), ()),
            same_side=connected.get((ordinal, dark), ()), witness=witness_bounds[peer_index],
            peer_protection=peer.protected_normal_interval_px)
        if separated is not None:
            check_contour(ordinal, dark, hull, separated)
    result = GuardedSourceProtection(guarded.source_id, guarded.lane_id, query.query_id, guarded.width_axis,
                                    guarded.source_shape, guarded.direction, guard, exact_rgb, cuts, tuple(photos),
                                    tuple(reads), tuple(flanks))
    if replay is not None and replay != result:
        raise ValueError('guarded source protection changed its complete measured slots on replay')
    return result
