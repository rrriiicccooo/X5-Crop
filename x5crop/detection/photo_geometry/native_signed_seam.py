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
    if wall is None or wall.observed_seam_role_index is None or fact.canonical_signed_gap_px < 0:
        return None
    observed = wall.observed_seam_role_index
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
    if (width is None or width.state != EvidenceState.SUPPORTED or missing not in width.inferred_role_indices
            or fact.state != EvidenceState.SUPPORTED or fact.signed_gap_interval_px.minimum < 0):
        return None
    interval = width.width_px
    offset = (FiniteInterval(-interval.maximum, -interval.minimum) if low
              else FiniteInterval(interval.minimum, interval.maximum))
    bindings = fit.role_bindings
    anchors = bindings[observed], bindings[missing ^ 1]
    ids = wall.opposite_observation_ids[::1 if low else -1]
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
    a, b = wall.divider_interval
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
        # Project discarded vertices onto the limit as well, so that no
        # short-axis support disappears with a tilted long-axis corner.
        clipped = clip_convex_polygon_to_bounds(polygon, tuple(bounds))
        projected = tuple((limit, p[1]) if k == 0 else (p[0], limit) for p in polygon
                          if (p[k] < limit if low else p[k] > limit))
        bounded = convex_hull((*clipped, *projected))
        result[i] = _measured_row(placement, placement.frames[i], row, bounded)
    return tuple(result)
