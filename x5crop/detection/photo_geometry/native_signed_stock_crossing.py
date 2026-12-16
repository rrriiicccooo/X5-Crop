"""Test an unchanged one-sided native placement against independent signed material on the same rays."""

from dataclasses import dataclass
import math

from ...domain import FiniteInterval, ObservationId
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index


@dataclass(frozen=True, slots=True)
class SignedStockCrossing:
    wall: tuple[int, int]
    traces: tuple[int, ...]
    scene_pairs: tuple[tuple[ObservationId, ObservationId], ...]
    stock_px: tuple[FiniteInterval, ...]
    opposite_px: tuple[FiniteInterval, ...]
    maximum_slope: float

    def __post_init__(self):
        n = SPATIAL_SUPPORT_REGION_COUNT
        if (not 0. <= self.maximum_slope < math.inf or len(self.traces) != n
                or tuple(sorted(set(self.traces))) != self.traces or self.wall[0] >= self.wall[1]
                or len(self.scene_pairs) != n or any(len(pair) != 2 for pair in self.scene_pairs)
                or len({p for pair in self.scene_pairs for p in pair}) != 2*n
                or len(self.stock_px) != n or len(self.opposite_px) != n):
            raise ValueError("signed stock crossing lost a source ray or its original scene pair")

    def beyond(self, high, guard):
        return all(stock.width >= 2 * guard and (
            opposite.maximum + guard + 1e-7 < stock.minimum and stock.minimum >= self.wall[1] - .5 if high
            else opposite.minimum > stock.maximum + guard + 1e-7 and stock.maximum <= self.wall[0] - .5)
            for stock, opposite in zip(self.stock_px, self.opposite_px, strict=True))


def signed_flank_conflict(roles, part, variants, index, edge, guard, positions, angles, flanks, height):
    """Reproduce the physical single-anchor translation, including every possible original peak."""
    from .native_paired_roles import PairedInteriorWidthConflict

    reference = edge.reference_trace_px
    high = bool(index % 2) == (roles.direction > 0)
    if reference != (height - 1) * .5 or any(fit.adjacency_relations for fit in variants):
        return None
    bands = [read for read in flanks if read.ordinal == part.ordinal and read.high != high]
    if len(bands) != 1 or any(row.stock_px is None for row in bands[0].rays):
        return None
    band = bands[0]
    neighbor = roles.compartments[part.ordinal - 1 + (-1 if high else 1)]
    left, right = (neighbor, part) if high else (part, neighbor)
    first, stop = band.wall
    traces = tuple(t for t, _ in left.original_trace_bounds)
    if (traces != tuple(t for t, _ in right.original_trace_bounds)
            or any(a >= b for a, b in zip(traces, traces[1:]))
            or left.source_normal_extent_px.maximum > first - .5 or right.source_normal_extent_px.minimum < stop - .5
            or any(p.maximum > first - .5 for _, p in left.original_trace_bounds)
            or any(p.minimum < stop - .5 for _, p in right.original_trace_bounds)):
        return None
    scenes = {s.scene_parent_id: s for s in roles.original_scene_rays if s.separate_from_stock}
    for zone, ray in enumerate(band.rays):
        if ray.trace not in traces or spatial_support_region_index(traces, ray.trace) != zone:
            return None
        for key, photo in ((ray.scene_id, part), (ray.neighbor_id, neighbor)):
            scene = scenes.get(key)
            if (scene is None or scene.ordinal != photo.ordinal or scene.trace != ray.trace
                    or scene.region != zone or not scene.cell.left <= ray.trace < scene.cell.right
                    or (scene.cell.bottom - .5 + guard >= first - .5 if photo is left
                        else scene.cell.top - .5 - guard <= stop - .5)):
                return None

    # A single registered line must satisfy each pair of raw bands. Give
    # both traces half a pixel and keep the full measured angular envelope.
    region = edge.physical_line_region
    peaks = tuple(roles.positions_by_transition[key] for key in edge.transition_ids)
    lower, upper = -math.inf, math.inf
    for i, (t, pos) in enumerate(peaks):
        at = region.project(t)
        if (not 0 <= t < height or at.minimum < pos.minimum - 1e-7 or at.maximum > pos.maximum + 1e-7):
            return None
        for u, other in peaks[:i]:
            delta = t - u
            if delta <= 1:
                return None
            lo, hi = pos.minimum - other.maximum, pos.maximum - other.minimum
            lower = max(lower, min(lo/(delta-1), lo/(delta+1)))
            upper = min(upper, max(hi/(delta-1), hi/(delta+1)))
    if lower > upper:
        return None
    angle = max(max(abs(a.minimum), abs(a.maximum)) for a in angles)
    if angle >= 90.:
        return None
    slope = max(abs(lower), abs(upper), math.tan(math.radians(angle)), *(abs(s) for _, s in region.vertices))
    if slope >= math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)):
        return None

    widths = (variants[0].template.frame_width_px, *(f.pitch_fit.frame_width_px for f in variants))
    minimum, maximum = min(w.minimum for w in widths), max(w.maximum for w in widths)
    d0, d1 = (-maximum, -minimum) if high else (minimum, maximum)
    for fit in variants:
        anchor = fit.role_bindings[index].full_position_interval_px
        model = fit.model_full_role_intervals_px[index ^ 1]
        if (model.minimum > anchor.minimum + d0 or model.maximum < anchor.maximum + d1):
            return None
    # The unbound side is the same line plus W, never an independently
    # chosen marginal Grid position. Project each peak once, at its own trace.
    boxes = (*positions, *(fit.model_full_role_intervals_px[index] for fit in variants))
    lo = min(x.minimum for x in boxes)
    hi = max(x.maximum for x in boxes)

    def envelope(t, half):
        distance = abs(reference-t) + half
        return FiniteInterval(
            min(lo-slope*distance, *(x.minimum-slope*(abs(u-t)+.5+half) for u, x in peaks)),
            max(hi+slope*distance, *(x.maximum+slope*(abs(u-t)+.5+half) for u, x in peaks)))

    native = envelope(reference, 0.)
    extent = part.source_normal_extent_px
    span = native.maximum - extent.minimum if high else extent.maximum - native.minimum
    if span + guard + 1e-7 >= minimum:
        return None
    other = tuple(FiniteInterval(p.minimum + d0, p.maximum + d1)
                  for p in (envelope(ray.trace, .5) for ray in band.rays))
    crossing = SignedStockCrossing(band.wall, tuple(row.trace for row in band.rays),
        tuple((row.scene_id, row.neighbor_id) for row in band.rays), tuple(row.stock_px for row in band.rays),
        other, slope)
    if crossing.beyond(high, guard):
        return PairedInteriorWidthConflict(index, edge.observation_id, roles.direction,
                                            native, extent, minimum, guard, crossing)
    return None
