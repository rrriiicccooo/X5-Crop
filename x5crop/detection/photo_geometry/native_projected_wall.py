"""Recheck already measured image cells on the photo side of a through-going stock wall."""

from dataclasses import dataclass
import math

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, MINIMUM_INDEPENDENT_SUPPORT_REGIONS, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_projected_ends import _separate
from .native_projected_scene import scene_mask
from .native_projected_width import width_face_id
from .native_signed_stock_crossing import registered_peak_slope
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .template_model import SequenceBindingUse


@dataclass(frozen=True, slots=True)
class WallScene:
    trace: int
    scene_parent_id: ObservationId
    cell: Box
    from_width: bool
    original_index: int

    def __post_init__(self):
        if (self.original_index < 0 or type(self.from_width) is not bool
                or not self.cell.valid() or not self.cell.left <= self.trace < self.cell.right
                or not isinstance(self.scene_parent_id, ObservationId)):
            raise ValueError("missing original scene parent or measured ray")


def _core(box, first, high, depth, guard, gap):
    # The entire original rectangle will be checked. Only use a complete
    # transition kernel outside the wall and both localization guards.
    if high:
        if not first-depth <= box.top < box.bottom <= first:
            return None
        start = min(first-2*guard, box.bottom)-gap
    else:
        if not first <= box.top < box.bottom <= first+depth:
            return None
        start = max(first+2*guard, box.top)
    if not box.top <= start < start+gap <= box.bottom or box.width < gap:
        return None
    return Box(box.left, start, box.right, start+gap)


def projected_wall_scenes(query, template, texture, walls, plan, planes, stock, limits, work):
    band = texture.projected_band
    if (not band.head or not band.head.cut_indices or not texture.projected_ends.chains
            or template.direction != 1 or len(walls)+1 != template.count):
        return ()
    scale = query.boundary_axis_scale_px_per_mm.maximum
    guard, gap = SPEC.local_window_px(scale)//2, SPEC.transition_gap_px(scale)
    depth = math.ceil(max(template.gap_prior_px.maximum, template.pitch_px.maximum-template.frame_width_px.minimum))
    if gap < 2 or guard <= gap:
        return ()
    width = texture.projected_width
    count = template.count
    size = len(width.sites)+len(plan)+len(texture.confirmed)+count
    if not work.reserve(Stage.INTERIOR_SCENE_READ, 16384+256*size*(1+count), 65536+4096*size):
        return ()
    traces = query.trace_positions_px
    chains = tuple(r for row in texture.projected_ends.chains for r in row)
    cells = {(x, key, box): i for i, (x, _, key, box, _) in enumerate(plan)}
    jobs = []

    def consider(index, t, box, parent, original, inward):
        if (not 1 <= index < 2*count-1 or t not in traces
                or any(parent == r.scene_parent_id or not _separate(box, r.cell) for r in chains)
                or not band.transverse.minimum <= box.left-.5 < box.right-.5 <= band.transverse.maximum):
            return
        wall = walls[(index-1)//2]
        first = wall.first if index % 2 else wall.first+len(wall.material)
        core = _core(box, first, index % 2, depth, guard, gap)
        if core is not None:
            jobs.append((index, WallScene(t, parent, core, inward, original), box, first))

    for i, r in enumerate(width.sites):
        if r.positive is None:
            continue
        # Keep the same identity as the width observation on this face.
        parent = width_face_id(query, r.role_index//2+1, r.role_index % 2)
        consider(r.role_index, r.trace, r.positive, parent, i, True)
    for r in texture.confirmed:
        i = cells.get((r.ordinal, r.scene_parent_id, r.cell))
        if i is not None and r.separate_from_stock:
            for index in (2*r.ordinal-2, 2*r.ordinal-1):
                consider(index, r.trace, r.cell, r.scene_parent_id, i, False)
    if not jobs:
        return ()
    area = sum(b.width*b.height for _, _, b, _ in jobs)
    facets = sum(map(len, planes))
    read = sum(len(width.sites[s.original_index].original_rgb_hex)//12 if s.from_width
               else b.width*b.height for _, s, b, _ in jobs)
    keep = 8192+1024*(len(jobs)+count)
    visits = 8192+64*read+(512+32*facets)*area
    peak = 65536+keep+4096*size+64*read+512*area+32*facets*max(b.width for _, _, b, _ in jobs)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, visits, peak, retain=keep):
        return ()
    rows = [[] for _ in range(2*count)]
    for index, site, b, first in jobs:
        if not site.from_width:
            rgb = _read_rgb(texture.original_cells[site.original_index], (b.height, b.width))
        else:
            encoded = width.sites[site.original_index].original_rgb_hex
            strip = _read_rgb(encoded, (len(encoded)//(12*b.width), b.width))
            rgb = strip[first-b.bottom:first-b.top][::-1] if index % 2 else strip[b.top-first:b.bottom-first]
        if rgb.shape[:2] != (b.height, b.width):
            raise ValueError("missing original wall-side RGB patch")
        if scene_mask(rgb, planes, stock, limits).all():
            rows[index].append(site)
    return tuple(tuple(row) for row in rows) if any(rows) else ()


def _over(box, t, interval, slope, *, inside=None):
    distance = max(abs(box.left-.5-t), abs(box.right-.5-t))
    if inside is None:
        margin = distance*slope
    else:
        lo, hi, measured = inside
        outside = max(0., lo-box.left+.5, box.right-.5-hi)
        margin = distance*measured + outside*(slope-measured) + .5*slope
    return FiniteInterval(interval.minimum-margin, interval.maximum+margin)


def _hull(items):
    return FiniteInterval(min(x.minimum for x in items), max(x.maximum for x in items))


def _wall_projection(site, high, reference, positions, peaks, traces, measured, slope, guard):
    box = site.cell

    def cuts(span):
        return (span.maximum+2*guard+1e-7 < box.top-.5 if high
                else span.minimum-2*guard-1e-7 > box.bottom-.5)

    # Every model and marginal reference position must independently cut
    # off the entire core even under full device tilt.
    model = _over(box, reference, positions, slope)
    if not cuts(model):
        return None
    domain = peaks[0][0], peaks[-1][0], measured
    marginal = _hull([_over(box, t, span, slope, inside=domain) for t, span in peaks])
    if cuts(marginal):
        return _hull((model, marginal)), ()
    # Some isolated peak ranges may still fit. Test a *required* direct
    # line on the exact scene ray and another spatial region. Every peak
    # remains a simultaneous constraint, including wide ambiguous ones.
    full = [(t, _over(box, t, span, slope, inside=(*domain[:2], slope))) for t, span in peaks]
    forcing = tuple(t for t, span in full if cuts(span))
    if (site.trace not in forcing
            or independent_spatial_support_count(traces, forcing) < MINIMUM_INDEPENDENT_SUPPORT_REGIONS):
        return None
    low, upper = max(s.minimum for _, s in full), min(s.maximum for _, s in full)
    if low > upper:
        return None
    return _hull((model, FiniteInterval(low, upper))), forcing


def refute_wall_scene(divider, fits, edges, guard, limit):
    from .native_interior_pair_conflict import TransverseCellConflict

    optical = getattr(divider, 'connected_optical', None)
    scan = getattr(getattr(optical, 'projected_scan', None), 'protection', None)
    if scan is None or not fits or guard != scan.guard or divider.direction != 1:
        return None, 0
    rows = optical.paired_texture.wall_scenes
    n = len(scan.intervals)
    spent = 32*(1+n*len(fits))
    if not rows or spent > limit:
        return None, 0
    if (divider.partition.unassigned or scan.source_shape != divider.source_shape or scan.width_axis != divider.width_axis
            or (scan.source_id, scan.lane_id) != (divider.source_id, divider.lane_id)
            or any(f.adjacency_relations or f.template.count != n or f.template.direction != 1 for f in fits)):
        return None, spent
    reference = (scan.source_shape[1]-1)*.5
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    for i, binding in enumerate(fits[0].role_bindings):
        if (binding is None or not rows[i] or any(f.role_bindings[i ^ 1] is not None for f in fits)):
            continue
        edge = edges.get(binding.observation_id)
        if (edge is None or edge.measurement_basis != Basis.DIRECT_TRACE
                or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.sequence_connection_constraint is not None
                or edge.raw_evidence_group_id is not None or edge.full_direction_interval_degrees is None
                or edge.physical_line_region is None or edge.reference_trace_px != reference
                or edge.physical_line_region.reference_trace_px != reference or len(edge.transition_ids) < 3):
            continue
        group = tuple(f.role_bindings[i] for f in fits)
        if any(b is None or b.observation_id != edge.observation_id or b.use != SequenceBindingUse.PHASE_ANCHOR
               for b in group):
            continue
        high = bool(i % 2)
        k = len(edge.transition_ids)
        part = divider.roles.compartments[i//2]
        charge = 32*(1+len(part.original_trace_bounds)+k*(k+len(edge.physical_line_region.vertices)+4)
                     +len(fits)*(2*n+8)+len(rows[i])*(8+4*k))
        if spent+charge > limit:
            return None, spent
        spent += charge
        lines = [b.line_evidence for b in group]
        if (any(line is None or line.sequence_connection_constraint is not None
                or line.physical_position_offset_px != FiniteInterval.exact(0.)
                or line.observation_id != edge.observation_id or line.reference_trace_px != reference
                or line.physical_line_region != edge.physical_line_region for line in lines)
                or any(sum(b is not None and b.observation_id == edge.observation_id
                           for b in f.role_bindings) != 1 for f in fits)):
            continue
        traces = tuple(t for t, _ in part.original_trace_bounds)
        peaks = tuple(divider.roles.positions_by_transition.get(key) for key in edge.transition_ids)
        if (len(set(edge.transition_ids)) != k or None in peaks or tuple(t for t, _ in peaks) != edge.trace_coordinates_px
                or not set(edge.trace_coordinates_px) <= set(traces)
                or independent_spatial_support_count(traces, edge.trace_coordinates_px)
                < MINIMUM_INDEPENDENT_SUPPORT_REGIONS):
            continue
        directions = (edge.full_direction_interval_degrees, *(line.fit_direction_interval_degrees for line in lines))
        measured = registered_peak_slope(edge.physical_line_region, peaks, directions, scan.source_shape[1])
        if measured is None:
            continue
        positions = [edge.full_position_interval_px, edge.effective_full_position_interval_px,
                     edge.physical_line_region.project(reference), *(b.full_position_interval_px for b in group),
                     *(line.fit_position_interval_px for line in lines), *(f.model_full_role_intervals_px[i] for f in fits)]
        if edge.position_protection_interval_px is not None:
            positions.append(edge.position_protection_interval_px)
        model = _hull(positions)
        for site in rows[i]:
            result = _wall_projection(site, high, reference, model, peaks, traces, measured, slope, guard)
            if result is not None:
                projection, forcing = result
                width = max(max(f.template.frame_width_px.maximum, f.pitch_fit.frame_width_px.maximum) for f in fits)
                return TransverseCellConflict(i, 1, edge.observation_id, site.scene_parent_id, site.cell, projection,
                                              width*math.hypot(1., slope), guard, site, forcing), spent
    return None, spent
