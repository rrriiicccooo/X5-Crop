"""Keep one-sided W extrapolation on the photo side of a signed stock divider."""

from ...domain import EvidenceState, FiniteInterval
from ...geometry.convex import clip_convex_polygon_to_bounds, convex_hull
from .model import BoundaryAxis, PositionSource
from .native_compartment_output import _cover_measured_intervals, _measured_row
from .output_model import fixed_output_coverage
from .template_model import SequenceBindingUse
from .template_output import _sequence_line_extent
from .trace_support import PIXEL_CENTER_EXTENT_PX


def _signed_limit(placement, covered, intervals, fact):
    """Bound only the inferred face, using the most permissive adjacent line over the full scan."""
    wall = fact.stock_adjacency_support
    if (wall is None or wall.observed_seam_role_index is None or fact.canonical_signed_gap_px < 0
            or fact.state != EvidenceState.SUPPORTED or fact.signed_gap_interval_px.minimum < 0):
        return None
    return _inferred_limit(placement, covered, intervals, fact, wall.observed_seam_role_index,
                           wall.opposite_observation_ids, wall.divider_interval)


def _inferred_limit(placement, covered, intervals, fact, observed, identities, divider):
    """Geometry shared by an admitted sequence and a separately proved local seam."""
    low = observed % 2 == 1  # observed END, inferred START of the next photo
    missing = observed + (1 if low else -1)
    if (not 0 <= missing < 2 * len(covered) or fact.inferred_role_indices != (missing,)
            or observed + missing != 4 * fact.relation_ordinal - 1):
        return None
    i, j = missing // 2, observed // 2
    own, other = placement.frames[i], placement.frames[j]
    inferred, parent = (own.start, own.end) if low else (own.end, own.start)
    face = other.end if low else other.start
    fit = placement.sequence_fit
    width = fit.frame_width_inference
    if width is None or width.state != EvidenceState.SUPPORTED or missing not in width.inferred_role_indices:
        return None
    interval = width.width_px
    offset = (FiniteInterval(-interval.maximum, -interval.minimum) if low
              else FiniteInterval(interval.minimum, interval.maximum))
    bindings = fit.role_bindings
    anchors = bindings[observed], bindings[missing ^ 1]
    ids = identities[::1 if low else -1]
    if (bindings[missing] is not None or inferred.position_source != PositionSource.INFERRED_SEQUENCE
            or inferred.line_evidence is None or inferred.line_evidence.observation_id != ids[1]
            or inferred.line_evidence.physical_position_offset_px != offset
            or parent.line_evidence is None
            or inferred.line_evidence.physical_line_region != parent.line_evidence.physical_line_region
            or inferred.line_evidence.sequence_connection_constraint is not None):
        return None
    for bound, anchor, identity in zip((face, parent), anchors, ids, strict=True):
        line = bound.line_evidence
        if (bound.position_source != PositionSource.OBSERVED_TRANSITION or anchor is None
                or anchor.use != SequenceBindingUse.PHASE_ANCHOR or anchor.observation_id != identity
                or line is None or line != anchor.line_evidence or line.observation_id != identity
                or line.physical_line_region is None or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)):
            return None
    row = covered[i]
    source = row.source_extent
    k = int(row.width_axis == BoundaryAxis.Y)
    length, height = (source.width, source.height)[::1 if k == 0 else -1]
    a, b = divider
    left, right = intervals[fact.relation_ordinal-1][0], intervals[fact.relation_ordinal][0]
    if (not a-.5 <= left.maximum < right.minimum <= b-.5
            or any(not -.5 <= point[k] <= length-.5 for point in row.mandatory_source_footprint)):
        return None
    # The observed edge is signed on every native trace. Include even its
    # unreduced angular family outside the trace span and the whole wall.
    projection, _ = _sequence_line_extent(face, FiniteInterval(-.5, height-.5), None)
    if projection is None:
        return None
    keep = [point[k] for polygon in (row.envelope.feasible_source_footprint, row.envelope.canonical_source_footprint)
            for point in polygon]
    for span in (projection, face.full_position_interval_px, inferred.full_position_interval_px):
        keep.extend((span.minimum, span.maximum))
    if low:
        if projection.maximum >= b-.5 or face.full_position_interval_px.maximum >= a-.5:
            return None
        limit = min(a-.5, *keep) - PIXEL_CENTER_EXTENT_PX
    else:
        if projection.minimum <= a-.5 or face.full_position_interval_px.minimum <= b-.5:
            return None
        limit = max(b-.5, *keep) + PIXEL_CENTER_EXTENT_PX
    return i, low, limit


def _interior_limits(member, coverage, anchors, signed, positions):
    """Recheck a local wall without giving the leader an observed exposure edge."""
    phase = member.phase_assessment
    topology = phase.source_frame_width_topology_assessment
    direct = phase.direct_role_binding_authority
    if (not topology or not direct or direct.state != EvidenceState.SUPPORTED
            or member.source_frame_width_authority is None
            or member.adjacency is None or member.adjacency.state != EvidenceState.SUPPORTED
            or topology.source_frame_width_authority_id != member.source_frame_width_authority.authority_id):
        return {}
    placement = member.placement
    fit = placement.sequence_fit
    facts = {f.role_index: f for f in direct.facts if f.state == EvidenceState.SUPPORTED}
    result = {}
    for fact in topology.facts:
        ordinal = fact.relation_ordinal
        # The divider list begins AFTER the unmeasured leader contact.
        # Require two interior pictures, never that contact or the tail.
        if (not 3 <= ordinal <= len(coverage.intervals)-2 or len(fact.inferred_role_indices) != 1
                or fact.canonical_signed_gap_px <= 0 or fact.state != EvidenceState.UNAVAILABLE
                or not fact.signed_gap_interval_px.minimum < 0 < fact.signed_gap_interval_px.maximum):
            continue
        missing, = fact.inferred_role_indices
        observed = 4*ordinal-1-missing
        pair = []
        for role in (observed, missing ^ 1):
            binding, authority = fit.role_bindings[role], facts.get(role)
            if not binding or authority is None or authority.observation_id != binding.observation_id:
                break
            edge = anchors.get(binding.observation_id)
            if (edge is None or edge.ordinal != role//2+1 or edge.polarity != (-1 if role % 2 else 1)
                    or binding.line_evidence is None or binding.line_evidence.physical_line_region != edge.region
                    or role == observed and edge.observation_id not in signed
                    or any(key not in positions for key in edge.transition_ids)
                    or tuple(positions[key] for key in edge.transition_ids) != authority.trace_coordinates_px):
                break
            pair.append(edge)
        if len(pair) != 2 or not set(pair[0].transition_ids).isdisjoint(pair[1].transition_ids):
            continue
        ids = tuple(e.observation_id for e in sorted(pair, key=lambda e: e.ordinal))
        divider = coverage.divider_intervals[ordinal-2]
        limit = _inferred_limit(placement, member.output_footprints, member.guarded_optical_intervals,
                                fact, observed, ids, divider)
        if limit is not None:
            i, low, bound = limit
            # Every historical binding, including the material band's own
            # protected extent, is retained independently of the prediction.
            interval = member.guarded_optical_intervals[i][0]
            bound = min(bound, interval.minimum) if low else max(bound, interval.maximum)
            result[i] = (ids, low, bound)
    return result


def reserved_seam_limits(evidence, members, remaining, capacity):
    """Only a unanimous signed pair may restrict a post-qualification extrapolation."""
    coverage = evidence.connected_optical.literal_coverage
    anchors = coverage.interior_anchors
    if not anchors or not members or not evidence.roles.reserved_prefix or evidence.partition.unassigned:
        return {}
    n = len(coverage.intervals)
    rays = coverage.reserved.scene_rays
    records = evidence.roles.raw_position_records
    cells = evidence.roles.original_witnesses
    size = len(records)+len(cells)+len(rays)+len(anchors)+len(coverage.signed_full_edges)
    if remaining < 8192+128*size or capacity < 16384+256*size+4096*n:
        return {}
    samples = sum(len(e.transition_ids)+len(e.region.vertices) for e in anchors)
    if (remaining < 8192+128*size+len(members)*(4096*n+128*samples)
            or capacity < 16384+256*(size+samples)+4096*n):
        return {}
    by_id = {e.observation_id: e for e in anchors}
    positions = {k: t for k, t, _ in records}
    if len(positions) != len(records) or len(by_id) != len(anchors):
        return {}
    signed = frozenset(coverage.signed_full_edges)
    limits = {}
    for j, member in enumerate(members):
        current = _interior_limits(member, coverage, by_id, signed, positions)
        if j == 0:
            limits = current
        else:
            for i, (ids, low, bound) in tuple(limits.items()):
                if i not in current or current[i][:2] != (ids, low):
                    del limits[i]
                else:
                    limits[i] = (ids, low, (min if low else max)(bound, current[i][2]))
        if not limits:
            return {}
    result = {}
    for i, (_, low, bound) in limits.items():
        part = evidence.partition.compartments[i]
        if not part.witness_indices:
            continue
        boxes = [cells[j][0] for j in part.witness_indices]
        result[i] = low, (min(bound, min(b.top for b in boxes)-.5) if low
                          else max(bound, max(b.bottom for b in boxes)-.5))
    for ray in rays:
        i = ray.ordinal-1
        if i in result:
            low, bound = result[i]
            result[i] = low, (min(bound, ray.cell.top-.5) if low else max(bound, ray.cell.bottom-.5))
    return result


def project_seam(polygon, bounds, axis):
    """Keep the entire transverse support, even at a discarded sloping tip."""
    start, end = bounds[axis], bounds[axis+2]
    clipped = clip_convex_polygon_to_bounds(polygon, bounds)
    projected = tuple(tuple(min(end, max(start, v)) if j == axis else v for j, v in enumerate(p))
                      for p in polygon if not start <= p[axis] <= end)
    return convex_hull((*clipped, *projected))


def cover_resolved_intervals(placement, originals, intervals, adjacency):
    """Preserve the original optical union unless a signed separation excludes an extrapolation."""
    rows = _cover_measured_intervals(placement, originals, intervals)
    if (not rows or adjacency is None or adjacency.state != EvidenceState.SUPPORTED
            or placement.sequence_fit.template.direction != 1
            or any(o.native_compartment_protection is not None for o in originals)
            or any(not r.source_authority_supported or fixed_output_coverage(r).state != EvidenceState.SUPPORTED
                   for r in rows)):
        return rows
    result = list(rows)
    k = int(placement.width_axis == BoundaryAxis.Y)
    for fact in adjacency.facts:
        restriction = _signed_limit(placement, rows, intervals, fact)
        if restriction is None:
            continue
        i, low, limit = restriction
        row = rows[i]
        polygon = row.mandatory_source_footprint
        x, y = zip(*polygon)
        bounds = [min(x), min(y), max(x), max(y)]
        edge = k if low else k+2
        if (limit <= bounds[edge] if low else limit >= bounds[edge]):
            continue
        bounds[edge] = limit
        bounded = project_seam(polygon, tuple(bounds), k)
        result[i] = _measured_row(placement, placement.frames[i], row, bounded)
    return tuple(result)
