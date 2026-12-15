"""Bound the visible long-axis scene from an opaque leader and connected walls.

This is a Review measurement. Neither the width feasibility test nor the
opaque lead certifies a physical frame size or an automatic placement.
"""

from dataclasses import dataclass

from ...domain import Box, FiniteInterval
from .model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_compartment_work import NativeCompartmentStage
from .native_guarded_source_protection import _face_bounds


@dataclass(frozen=True, slots=True)
class GuardedLeaderFrame:
    start: FiniteInterval
    end: FiniteInterval
    scene: FiniteInterval
    transverse: FiniteInterval
    protection: FiniteInterval


@dataclass(frozen=True, slots=True)
class GuardedLeaderSequence:
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    frames: tuple[GuardedLeaderFrame, ...]


def shared_width_domain(frames, width, pitch, *, scenes=None):
    """Propagate both bounds on S and S+W, retaining one W and separate advances."""
    low, high = width.minimum, width.maximum
    previous = None
    for index, frame in enumerate(frames):
        scene = frame.scene if scenes is None else scenes.get(index)
        a, b = frame.start.minimum, frame.start.maximum
        c = frame.end.minimum
        if scene is not None:
            b = min(b, scene.minimum)
            c = max(c, scene.maximum)
        d = min(frame.end.maximum, frame.protection.maximum)
        if previous:
            x, y, u, v = previous
            a, b = max(a, x + pitch.minimum), min(b, y + pitch.maximum)
            c, d = max(c, u + pitch.minimum), min(d, v + pitch.maximum)
        low, high = max(low, c - b), min(high, d - a)
        if a > b or c > d or low > high:
            return None
        previous = a, b, c, d
    return FiniteInterval(low, high) if frames else None


def _hull(intervals):
    return FiniteInterval(min(x.minimum for x in intervals), max(x.maximum for x in intervals))


def _limits(guarded, query, edges, raw, aperture):
    parts = guarded.partition.compartments
    length, across = guarded.source_shape
    span = FiniteInterval(-.5, across - .5)
    traces = query.trace_positions_px
    if any(tuple(t for t, _ in part.original_trace_bounds) != traces for part in parts):
        return None
    contacts = aperture.source_column_intervals
    # Do not interpolate over a hole in the measured curved front.
    if (not contacts or any(x != contacts[0][0] + i for i, (x, _) in enumerate(contacts))
            or contacts[0][0] > traces[0] or contacts[-1][0] < traces[-1]):
        return None
    lead = _hull([interval for _, interval in (*contacts, *aperture.scale_contact_ranges_px)])
    connected = {}
    for plan, face in guarded.face_read.connected_faces:
        connected.setdefault((plan.divider_ordinal, plan.increasing_side_dark), []).append(face)
    starts, ends = [lead], []
    for ordinal, divider in enumerate(guarded.divider_reads, 1):
        end, start = (_face_bounds(ordinal, side, guarded.divider_reads, connected, edges, raw, traces, span)
                      for side in (True, False))
        if start is None or (end is None and (ordinal == 1 or divider.plan.left_ids)):
            return None
        starts.append(start.original_normal_hull_px)
        ends.append(None if end is None else end.original_normal_hull_px)
        if end is not None and ends[-1].maximum >= starts[-1].minimum:
            return None
    ends.append(None)
    guard = SPEC.transition_gap_px(query.boundary_axis_scale_px_per_mm.maximum)
    cells = guarded.original_content_cells
    extra = {p.ordinal: [] for p in parts}
    for entry in guarded.partition.unassigned:
        box = cells[entry.witness_index][0]
        owners = [p.ordinal for p in parts if p.source_normal_extent_px.minimum - guard <= box.bottom - .5
                  and box.top - .5 <= p.source_normal_extent_px.maximum + guard]
        if not owners:
            return None
        for owner in set(owners).union(entry.intersected_ordinals):
            extra[owner].append(box)
    frames = []
    for part, start, end in zip(parts, starts, ends, strict=True):
        assigned = [cells[i][0] for i in part.witness_indices]
        if len({cells[i][1] for i in part.witness_indices}) != SPATIAL_SUPPORT_REGION_COUNT:
            return None
        scene = FiniteInterval(min(b.top for b in assigned) - .5, max(b.bottom for b in assigned) - .5)
        boxes = assigned + extra[part.ordinal]
        transverse = FiniteInterval(min(b.left for b in boxes) - .5, max(b.right for b in boxes) - .5)
        extent = part.source_normal_extent_px
        # An unattached end inherits the entire compartment, up to the TIFF
        # edge at the tail. Never substitute a nominal gap for that end.
        first = min(start.minimum - guard, min(b.top for b in boxes) - .5)
        last = max(min(length - .5, extent.maximum + guard), max(b.bottom for b in boxes) - .5)
        if first < -.5 or first >= last or start.maximum >= last:
            return None
        frames.append(GuardedLeaderFrame(start, end or FiniteInterval(start.minimum, last),
                                        scene, transverse, FiniteInterval(first, last)))
    return GuardedLeaderSequence(guarded.source_id, guarded.lane_id, guarded.width_axis, guarded.source_shape, tuple(frames))


def measure_guarded_leader(guarded, query, edges, raw, work):
    aperture = None if guarded.leading_aperture is None else guarded.leading_aperture.read
    if (aperture is None or guarded.direction != 1 or guarded.face_read is None or not guarded.divider_reads
            or guarded.width_axis != query.boundary_axis or guarded.lane_id != query.lane_id
            or any(t.exterior.query_id != query.query_id for t in guarded.terminal_reads)
            or (guarded.source_id, guarded.lane_id) != (work.source_id, work.lane_id)):
        return None
    count = len(guarded.partition.compartments)
    size = len(guarded.original_content_cells) * (count + 1) + len(aperture.source_column_intervals)
    plans = len(guarded.face_read.plans)
    traces = len(query.trace_positions_px)
    scratch = 16384 + 256 * size + 1024 * (count + plans)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PLAN, 8192 + 128 * size + 1024 * (count + plans),
                        scratch):
        return None
    aliases = tuple(e for d in guarded.divider_reads for e in (*d.plan.left_ids, *d.plan.right_ids))
    atoms = sum(len(edges[e].transition_ids) for e in aliases if e in edges)
    reserve = 4096 + 2048 * count
    if not work.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN,
                        8192 + 1024 * (len(aliases) + plans * traces) + 128 * atoms,
                        scratch + reserve + 1024 * len(aliases) + 128 * atoms, retain=reserve):
        return None
    return _limits(guarded, query, edges, raw, aperture)


def _measured_hull(original, evidence, index, *, grid_only, minimum_start):
    from ...geometry.convex import convex_hull
    from .native_compartment_output import bound_native_compartment_output

    # Keep all direct roles, local refinements and the full transverse
    # domain. Only an entirely unobserved Grid slot has an inferred prefix.
    prior = original.mandatory_source_footprint
    long = evidence.protection
    if grid_only:
        lower = min(long.minimum, minimum_start,
                    *(point[index] for point in original.envelope.canonical_source_footprint))
        maximum = max(long.maximum, *(p[index] for p in prior),
                      *(p[index] for p in original.envelope.canonical_source_footprint))
        bound = bound_native_compartment_output(prior, original.envelope.canonical_source_footprint,
            lane_id=original.lane_id, lane_ordinal=original.lane_ordinal, width_axis=original.width_axis,
            source_extent=original.source_extent, native_interval=FiniteInterval(lower, maximum),
            independent_aperture_positions=(evidence.start, evidence.scene))
        if bound is not None:
            # Keep the entire transverse extent even when a sloped corner's
            # propagated long coordinate has passed a measured outer wall.
            corners = tuple((p[0], lower) if index else (lower, p[1]) for p in prior if p[index] < lower)
            prior = (*bound.bounded_mandatory, *corners)
    transverse = evidence.transverse
    rectangle = tuple((y, x) if index else (x, y) for x in (long.minimum, long.maximum)
                      for y in (transverse.minimum, transverse.maximum))
    return convex_hull((*prior, *original.envelope.canonical_source_footprint, *rectangle))


def protect_guarded_leader(parent, outputs, leader, source_id):
    from ...domain import EvidenceState
    from .template_output import _rebuild_protected_window, template_direct_use_budget_assessment

    fit = parent.sequence_fit
    if (leader is None or not outputs or len(outputs) != len(leader.frames)
            or (leader.source_id, leader.lane_id, leader.width_axis) != (source_id, parent.lane_id, parent.width_axis)
            or fit.template.direction != 1 or fit.calibrated_nominal_grid_fit_state is None
            or fit.adjacency_relations or any(fit.role_bindings[:2])):
        return None
    extent = outputs[0].source_extent
    axis = int(leader.width_axis == BoundaryAxis.Y)
    expected_shape = (extent.height, extent.width) if axis else (extent.width, extent.height)
    if (leader.source_shape != expected_shape
            or any(o.source_extent != extent or o.sampling_authority_box != Box(0, 0, extent.width, extent.height)
                   or any(p[axis] < -.5 or p[axis] > expected_shape[0] - .5
                          for p in o.mandatory_source_footprint) for o in outputs)
            or leader.frames[0].scene.maximum <= max(p[axis] for p in outputs[0].requested_source_footprint)
            or shared_width_domain(leader.frames, fit.template.frame_width_px, fit.template.pitch_px) is None):
        return None
    protected = []
    for i, (output, frame, evidence) in enumerate(zip(outputs, parent.frames, leader.frames, strict=True)):
        # At the head also preserve the earliest whole exposure allowed by
        # every registered end alias, even before the measured curved front.
        earliest = (evidence.end.minimum - fit.template.frame_width_px.maximum if not i
                    else evidence.protection.minimum)
        mandatory = _measured_hull(output, evidence, axis, minimum_start=earliest,
                                   grid_only=not any(fit.role_bindings[2*i:2*i+2]))
        protected.append(_rebuild_protected_window(parent, None, frame, output, mandatory, balance_width=True))
    budgets = tuple(template_direct_use_budget_assessment(parent, o) for o in protected)
    if any(b.state != EvidenceState.SUPPORTED for b in budgets):
        return None
    return tuple(protected), budgets
