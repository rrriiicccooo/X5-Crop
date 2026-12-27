"""Verify both original faces of terminal film with same-source stock."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import Box, EvidenceState, FiniteInterval, ObservationId
from ..robust_statistics import twice_native_rgb_medians
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_raster import _read_stock, stock_reference_fits
from .native_aperture_terminals import NativeTerminalSceneWitness
from .native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from .native_contact_photo_span import PhotoSpanFace, _face_component_pairs, _face_ray_contacts
from .native_contact_source_faces import NativeContactFaceSample, _full_native_sign
from .native_exterior_contrast import outward_stock_contacts
from .native_film_material import NativeFilmMaterialReference, _distance
from .native_material_direct_rails import (
    active_stock_sites, evaluate_guarded_stock_color, guarded_color_filter_cost, guarded_color_filter_facets,
    guarded_color_stripes, prepare_guarded_stock_color,
)
from .native_photo_material_membership import _pack
from .native_raster_guarded_partition import _terminal_plans, guarded_stock_donors
from .native_separator_face_extension import _original_face
from .native_source_material_reference import SourceMaterialReference
from .native_terminal_exterior_prefix import TerminalExteriorRead, complete_terminal_exterior_read
from .native_terminal_face_registration import (
    TerminalSignedFaceRegistration, index_terminal_face_recovery_rays,
    recover_registered_terminal_face, terminal_face_recovery_count,
)
from .native_terminal_stock_protection import TerminalFaceConflict, TerminalStockProtection
from .observation_types import (
    BoundaryEdgeMeasurementBasis, NativeSourceExteriorSupport, OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis, SeparatorMaterialPolarity,
)
from .template_photo_support import native_sequence_projection
from .robust_line_fit import intersect_physical_line_regions, physical_line_region


@dataclass(frozen=True, slots=True)
class TerminalStockFacePlan:
    source_id: str
    query_id: str
    lane_id: str
    source_shape: tuple[int, int]
    width_axis: BoundaryAxis
    direction: int
    role: BoundaryRole
    outer_material_id: ObservationId
    inner_face: PhotoSpanFace
    outer_face: PhotoSpanFace
    increasing: bool
    outer_read_interval: tuple[int, int]
    source_box: Box
    stride: int
    short_kernel: int
    long_kernel: int
    scene_cells: tuple[NativeTerminalSceneWitness, ...]
    exterior_trace_ranges: tuple[tuple[int, int], ...] = ()
    source_exterior: NativeSourceExteriorSupport | None = None
    recovery: TerminalSignedFaceRegistration | None = None
    narrow_band: bool = False


@dataclass(frozen=True, slots=True)
class TerminalStockFaceEvidence:
    stock_component: int
    scene_components: tuple[int, ...]
    exterior_component: int
    original_scene_ids: tuple[ObservationId, ...]
    measured_inner_contacts: tuple[tuple[int, FiniteInterval], ...] = ()
    attached_inner_contacts: tuple[tuple[int, FiniteInterval], ...] = ()
    attached_scene_boxes: tuple[Box, ...] = ()


@dataclass(frozen=True, slots=True)
class TerminalStockFaceRead:
    reference: NativeFilmMaterialReference
    material_mask_hex: str
    evidence: TerminalStockFaceEvidence | None
    possible_mask_hex: str | None = None
    numerical_boundary_columns: tuple[int, ...] = ()
    recovered_original_sample: NativeContactFaceSample | None = None


@dataclass(frozen=True, slots=True)
class TerminalStockFaceAttempt:
    plan: TerminalStockFacePlan
    original_outer_rgb_hex: str
    original_face_medians_hex: str
    stock_reads: tuple[TerminalStockFaceRead, ...]
    exterior_trace_palettes: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...] = ()
    original_exterior_mask_hex: str = ''
    original_clipped_exterior_rgb_hex: str = ''
    full_exterior: TerminalExteriorRead | None = None

    @property
    def supported(self):
        return any(read.evidence is not None for read in self.stock_reads)


@dataclass(frozen=True, slots=True)
class NativeTerminalStockFaces:
    donor_band_id: ObservationId
    attempts: tuple[TerminalStockFaceAttempt, ...]
    paired_source_references: tuple[SourceMaterialReference, ...] = ()
    paired_source_boundaries: tuple[OuterMaterialBoundaryObservation, ...] = ()


def terminal_stock_outer_roster(outer_material, paired_source_boundaries):
    if not paired_source_boundaries:
        return outer_material
    measured_ids = {boundary.observation_id for boundary in paired_source_boundaries}
    return (*(boundary for boundary in outer_material if boundary.observation_id not in measured_ids),
            *paired_source_boundaries)


def terminal_stock_donors(outer_material, raw_bands, edges, references=(), *, aggregate_resolutions=(), maximum_gap=0):
    exterior_edges = {identity for item in outer_material for identity in (
        item.boundary_edge_observation_id, item.exterior_edge_observation_id)}
    exterior_bands = {reference.plan.separator_band_id for reference in references}
    exterior_edges.update(identity for band in raw_bands if band.observation_id in exterior_bands
        for identity in (band.left_edge_observation_id, band.right_edge_observation_id))
    original = tuple(band for band in raw_bands
        if band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.material_polarity == SeparatorMaterialPolarity.DARK
        and all(identity in edges and identity not in exterior_edges for identity in (
            band.left_edge_observation_id, band.right_edge_observation_id)))
    direct = guarded_stock_donors(tuple(band for band in original
                                      if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE))
    direct_bases = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    aliases = {item.support_observation_id: item.final_edge_observation_id for item in aggregate_resolutions
               if item.state == EvidenceState.SUPPORTED and len(item.compatible_existing_edge_ids) == 1
               and item.final_edge_observation_id in edges and item.final_edge_observation_id not in exterior_edges
               and edges[item.final_edge_observation_id].measurement_basis in direct_bases}
    aggregate = guarded_stock_donors(tuple(band for band in original
        if band.measurement_basis in (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
                                     SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
        and 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= maximum_gap
        and band.left_edge_observation_id in aliases and band.right_edge_observation_id in aliases
        and aliases[band.left_edge_observation_id] != aliases[band.right_edge_observation_id]))
    return (*direct, *aggregate)


def reserve_terminal_stock_plan(query, work, size, edges, raw_bands, outer_material, donors, resolution_count=0,
                                raw_count=0):
    donor_rays = sum(len(band.transition_ids) + 2 * len(query.trace_positions_px) for band in donors)
    return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_PLAN,
        4096 + 256 * size + 256 * (len(edges) + len(raw_bands) + len(outer_material) + donor_rays + resolution_count)
        + 256 * raw_count + (len(outer_material) * (768 * len(raw_bands)
            + 16384 * len(query.trace_positions_px) ** 2) if raw_count else 0),
        8192 + 512 * size + 256 * (len(edges) + donor_rays + resolution_count) + 128 * raw_count)


def choose_terminal_stock_donor(donors, shape, edges, raw, query, work):
    return next((band for band in donors if stock_reference_fits(shape, band, edges, raw,
                 query.trace_positions_px, 0, work)), None)


def _full_width_stock_limit(attempt, rays, hull):
    """The whole-width first departure can bound the projection beyond all original outer rays."""
    plan = attempt.plan
    read = attempt.full_exterior
    if (read is None or read.measured_front is None or attempt.original_clipped_exterior_rgb_hex
            or plan.recovery is not None or plan.short_kernel <= 0
            or plan.increasing != ((plan.role == BoundaryRole.END) == (plan.direction == 1))):
        return None
    palette, front = read.measured_front
    if min(palette) < 65535 - NATIVE_CODE or not hull.contains(front):
        return None
    # Reserve the transition beyond the outermost possible contact,
    # including an original ray that extends past the measured front.
    if plan.increasing:
        limit = max(rays.maximum, front) + plan.short_kernel
        return limit if limit < hull.maximum else None
    limit = min(rays.minimum, front) - plan.short_kernel
    return limit if limit > hull.minimum else None


def _scanner_guard(attempt, limit):
    """The registered outer peak can include scanner pixels beyond the last actual transition."""
    if limit is None:
        return None
    plan = attempt.plan
    _, front = attempt.full_exterior.measured_front
    gap = plan.short_kernel
    if abs(limit-front) <= gap or not plan.inner_face.rays:
        return None
    # Every complete inner observation must remain on the photo side.
    # A recovered sample, partial exterior or a missing physical domain
    # cannot have supplied the full-width limit in the first place.
    for ray in plan.inner_face.rays:
        v = ray.position_px
        if (v.maximum+gap >= front if plan.increasing else v.minimum-gap <= front):
            return None
    return gap


def terminal_stock_output_protections(stage, sequence_edges):
    if stage is None:
        return ()
    originals = {edge.observation_id: edge for edge in sequence_edges}
    guards = []
    for attempt in stage.attempts:
        if not attempt.supported:
            continue
        plan = attempt.plan
        outer = originals.get(plan.outer_face.observation_id)
        if outer is None or outer.full_direction_interval_degrees is None:
            continue
        projected = native_sequence_projection(outer.effective_full_position_interval_px,
            outer.full_direction_interval_degrees, outer.reference_trace_px, outer.physical_line_region,
            FiniteInterval(-.5, plan.source_shape[1] - .5))
        rays = FiniteInterval(min(ray.position_px.minimum for ray in plan.outer_face.rays),
                              max(ray.position_px.maximum for ray in plan.outer_face.rays))
        hull = FiniteInterval(min(projected.minimum, rays.minimum), max(projected.maximum, rays.maximum))
        if attempt.original_clipped_exterior_rgb_hex:
            edge = plan.source_shape[0] - .5 if plan.increasing else -.5
            hull = FiniteInterval(min(hull.minimum, edge), max(hull.maximum, edge))
        confirmed = None if attempt.full_exterior is None else attempt.full_exterior.measured_front
        conflict = None
        if plan.recovery is not None:
            read = next(item for item in attempt.stock_reads if item.evidence is not None)
            if read.recovered_original_sample is None:
                continue
            region = recovered_terminal_photo_region(plan,read.evidence)
            if region is None:
                continue
            conflict = TerminalFaceConflict(plan.recovery.original_edge_id,plan.recovery.original_region,region)
        limit = _full_width_stock_limit(attempt, rays, hull)
        guards.append(TerminalStockProtection(plan.source_id, plan.lane_id, plan.query_id, plan.width_axis,
            plan.direction, plan.role, plan.outer_material_id, plan.inner_face.observation_id,
            plan.outer_face.observation_id, hull, terminal_exterior_px=None if confirmed is None else confirmed[1],
            incompatible_inner=conflict, full_width_stock_limit_px=limit,
            scanner_guard_px=_scanner_guard(attempt, limit)))
    return tuple(guards)


def _scene_guided_terminal_box(occupancy, query, bounds, terminal_limit, increasing, left, right, normal):
    cells = _occupied_cells(occupancy, query, bounds)
    by_region = [{} for _ in range(SPATIAL_SUPPORT_REGION_COUNT)]
    for witness in cells:
        cell = witness.box
        distance = terminal_limit - cell.bottom if increasing else cell.top - terminal_limit
        order = (distance, cell.top, cell.left, cell.bottom, cell.right)
        candidates = by_region[witness.spatial_region]
        previous = candidates.get(witness.content_observation_id)
        if previous is None or order < previous[0]:
            candidates[witness.content_observation_id] = (order, witness)
    if not all(by_region):
        return None
    witnesses = tuple(witness for region in by_region
        for _, witness in sorted(region.values(), key=lambda row: row[0])[:SPATIAL_SUPPORT_REGION_COUNT])
    top = min(item.box.top for item in witnesses) if increasing else 0
    bottom = normal if increasing else max(item.box.bottom for item in witnesses)
    return Box(left, top, right, bottom), tuple(cell for cell in cells if top <= cell.box.top and cell.box.bottom <= bottom)


def _exterior_trace_ranges(traces, observed, transverse):
    observed_set = frozenset(observed)
    if not observed_set or not observed_set.issubset(traces):
        return None
    first, last = observed[0], observed[-1]
    if any(first < trace < last and trace not in observed_set for trace in traces):
        return None
    ranges = []
    if traces[0] < first:
        ranges.append((0, max(trace for trace in traces if trace < first) + 1))
    if last < traces[-1]:
        ranges.append((min(trace for trace in traces if trace > last), transverse))
    return tuple(ranges)


def _narrow_terminal_pair(bands, edges, donor, traces, apertures, direction, short, long):
    """Register a unique raw two-face band independently of the fitted roles."""
    candidates = []
    donor_edges = {donor.left_edge_observation_id, donor.right_edge_observation_id}
    for band in bands:
        if (band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE
                or band.evidence_state != BoundaryEvidenceState.SUPPORT
                or band.material_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or not 2 * short < band.gap_interval_px.minimum <= band.gap_interval_px.maximum < long
                or band.observation_id == donor.observation_id
                or donor_edges.intersection((band.left_edge_observation_id, band.right_edge_observation_id))
                or not set(band.transition_ids).isdisjoint(donor.transition_ids)):
            continue
        left = edges.get(band.left_edge_observation_id)
        right = edges.get(band.right_edge_observation_id)
        if (left is None or right is None or (left.polarity, right.polarity) != (-1, 1)
                or any(edge.measurement_basis not in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                    BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE) for edge in (left, right))):
            continue
        for high, inner, outer in ((True, left, right), (False, right, left)):
            low, past = apertures[int(high)].normal_interval
            if (outer.trace_coordinates_px == traces and low < outer.canonical_position_px < past
                    and _exterior_trace_ranges(traces, inner.trace_coordinates_px, traces[-1] + 1) is not None):
                role = BoundaryRole.END if high == (direction > 0) else BoundaryRole.START
                candidates.append((role, band.observation_id, inner.observation_id, outer.observation_id, None))
    return tuple(candidates) if len(candidates) == 1 else ()


def terminal_stock_face_plans(source_id, query, shape, edges, raw, outer_material, donor, occupancy, direction,
                             *, paired_source_references=(), raw_bands=(), recovery_measurements=()):
    normal, transverse = shape
    traces = query.trace_positions_px
    stride = SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    aperture_plans = _terminal_plans(query, normal)
    if len(aperture_plans) != 2 or not 0 < short < long or not stride:
        return (), ()
    left, right = traces[0] // stride * stride, (traces[-1] // stride + 1) * stride
    if right > transverse:
        return (), ()
    lower_donor = math.floor(edges[donor.left_edge_observation_id].full_position_interval_px.minimum)
    upper_donor = math.ceil(edges[donor.right_edge_observation_id].full_position_interval_px.maximum)
    direct = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    primary = tuple((boundary.role, boundary.observation_id, boundary.boundary_edge_observation_id,
                     boundary.exterior_edge_observation_id, boundary.native_source_exterior)
                    for boundary in outer_material
                    if boundary.independent_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
                    and boundary.material_polarities == (SeparatorMaterialPolarity.DARK,))
    dark_bands = {band.observation_id: band for band in raw_bands
                  if band.material_polarity == SeparatorMaterialPolarity.DARK}
    narrow = () if primary or paired_source_references else _narrow_terminal_pair(
        dark_bands.values(), edges, donor, traces, aperture_plans, direction, short, long)
    if narrow:
        primary = narrow
    primary_ids = {identity for _, identity, *_ in primary}
    primary_outer_edges = {outer_id for _, _, _, outer_id, _ in primary}
    supplemental = []
    for reference in paired_source_references:
        band = dark_bands.get(reference.plan.separator_band_id)
        side = reference.plan.increasing_side
        role = BoundaryRole.END if side == (direction > 0) else BoundaryRole.START
        if band is not None and reference.plan.outer_edge_id not in primary_outer_edges:
            inner_id = band.left_edge_observation_id if side else band.right_edge_observation_id
            supplemental.append((role, band.observation_id, inner_id, reference.plan.outer_edge_id,
                                 reference.exterior_support()))
    plans = []
    signed_rays = index_terminal_face_recovery_rays(recovery_measurements)
    for role, identity, inner_id, outer_id, source_exterior in (*primary, *supplemental):
        inner, outer = edges.get(inner_id), edges.get(outer_id)
        if inner is None or outer is None or outer.measurement_basis not in direct:
            continue
        increasing = (role == BoundaryRole.END) == (direction > 0)
        sign = 1 if increasing else -1
        if ((inner.polarity, outer.polarity) != (-sign, sign)
                or independent_spatial_support_count(traces, outer.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT
                or independent_spatial_support_count(traces, inner.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT):
            continue
        exterior_trace_ranges = _exterior_trace_ranges(traces, outer.trace_coordinates_px, transverse)
        if exterior_trace_ranges is None:
            continue
        outer_face = _original_face(outer, raw)
        recovered = None
        if inner.measurement_basis in direct:
            inner_face = _original_face(inner, raw)
        else:
            recovered = recover_registered_terminal_face(query,inner,outer,edges,raw,raw_bands,signed_rays,
                                                         increasing=increasing)
            inner_face = None if recovered is None else recovered[0]
        if inner_face is None or outer_face is None:
            continue
        outer_interval = aperture_plans[int(increasing)].normal_interval
        if any(not outer_interval[0] < ray.position_px.minimum <= ray.position_px.maximum < outer_interval[1] - 1
               for ray in outer_face.rays):
            continue
        inner_low = math.floor(min(ray.position_px.minimum for ray in inner_face.rays))
        inner_high = math.ceil(max(ray.position_px.maximum for ray in inner_face.rays))
        terminal_limit = inner_low if increasing else inner_high
        bounds = (Box(traces[0], max(0, upper_donor + long), traces[-1], inner_low - 2 * long) if increasing
                  else Box(traces[0], inner_high + 2 * long, traces[-1], min(normal, lower_donor - long)))
        measured = None if not bounds.valid() else _scene_guided_terminal_box(
            occupancy, query, bounds, terminal_limit, increasing, left, right, normal)
        if measured is None:
            continue
        box, cells = measured
        plans.append(TerminalStockFacePlan(source_id, query.query_id, query.lane_id, shape, query.boundary_axis,
            direction, role, identity, inner_face, outer_face, increasing, outer_interval, box, stride, short, long,
            cells, exterior_trace_ranges, source_exterior, None if recovered is None else recovered[1],
            narrow_band=bool(narrow)))
    planned_primary = tuple(plan for plan in plans if plan.outer_material_id in primary_ids)
    primary_roles = {plan.role for plan in planned_primary}
    return (tuple(plan for plan in planned_primary if sum(other.role == plan.role for other in planned_primary) == 1),
            tuple(plan for plan in plans if plan.outer_material_id not in primary_ids and plan.role not in primary_roles))


def _source_terminal_front_matches(plan, profiles):
    front = plan.source_exterior
    if front is None:
        return True
    if (front.source_id != plan.source_id or front.query_id != plan.query_id
            or front.side_increasing != plan.increasing
            or len(front.exact_front_samples) != len(plan.outer_face.rays)):
        return False
    first, past = plan.outer_read_interval
    low = np.asarray(front.rgb_minimum, dtype=profiles.dtype)
    high = np.asarray(front.rgb_maximum, dtype=profiles.dtype)
    for profile, ray, (trace, coordinate, identity) in zip(
            profiles, plan.outer_face.rays, front.exact_front_samples, strict=True):
        if (ray.trace_px != trace or ray.transition_id != identity
                or not ray.position_px.contains(coordinate)):
            return False
        position = coordinate - first if plan.increasing else past - 1 - coordinate
        if not 0 < position < len(profile) - 1:
            return False
        oriented = profile if plan.increasing else profile[::-1]
        exterior = oriented[position:]
        inside = oriented[position - 1]
        if (not (np.all(exterior >= low) and np.all(exterior <= high))
                or np.all((inside >= low) & (inside <= high))):
            return False
    return True


def terminal_stock_suffix_reaches_outer_face(plan, profiles, scale):
    if not _source_terminal_front_matches(plan, profiles):
        return False
    first, past = plan.outer_read_interval
    local, broad, gap = SPEC.local_window_px(scale), SPEC.broad_material_window_px(scale), SPEC.transition_gap_px(scale)
    for profile, ray in zip(profiles, plan.outer_face.rays, strict=True):
        oriented = profile if plan.increasing else profile[::-1]
        if plan.narrow_band and (len(oriented) < broad
                or not np.all(oriented[-broad:] == profiles[0, -1 if plan.increasing else 0])):
            return False
        cuts = outward_stock_contacts(oriented, local, broad, gap, inward_core=gap if plan.narrow_band else None)
        actual = first + cuts - .5 if plan.increasing else past - cuts - .5
        if not np.any((ray.position_px.minimum <= actual) & (actual <= ray.position_px.maximum)):
            return False
    return True


def clipped_terminal_exterior_palette(plan, profiles, scale):
    """Identify a fully sampled short exterior against the actual TIFF edge."""
    first, past = plan.outer_read_interval
    if (plan.source_exterior is not None or plan.exterior_trace_ranges or plan.narrow_band
            or (past != plan.source_shape[0] if plan.increasing else first != 0)
            or not {ray.trace_px for ray in plan.inner_face.rays}.issubset(
                ray.trace_px for ray in plan.outer_face.rays)):
        return None
    local = SPEC.local_window_px(scale)
    broad = SPEC.broad_material_window_px(scale)
    oriented = profiles if plan.increasing else profiles[:, ::-1]
    palette = oriented[0, -1]
    exact = np.all(oriented == palette, axis=2)
    lengths = np.argmax(~exact[:, ::-1], axis=1)
    if not np.all((local <= lengths) & (lengths < broad)):
        return None
    return tuple(map(int, palette))


def reserve_clipped_terminal_exterior(plan, work):
    sites = plan.short_kernel * plan.source_shape[1]
    retained = 4096 + 12 * sites
    return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_EXTERIOR_TRACES,
                        64 * sites, retained + 24 * sites, retain=retained)


def clipped_terminal_exterior_confirmed(plan, original, palette):
    return (original.shape == (plan.short_kernel, plan.source_shape[1], 3)
            and bool(np.all(original == palette)))


def reserve_terminal_stock_suffix(plan, work):
    first, past = plan.outer_read_interval
    sites = (past - first) * len(plan.outer_face.rays)
    retained = 4096 + 12 * sites
    return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_SUFFIX,
                        128 * sites, retained + 128 * sites, retain=retained)


def reserve_terminal_exterior_traces(plan, work):
    if not plan.exterior_trace_ranges:
        return True
    first, past = plan.outer_read_interval
    sites = (past - first) * sum(high - low for low, high in plan.exterior_trace_ranges)
    return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_EXTERIOR_TRACES,
                        64 * sites, 8192 + 24 * sites, retain=4096)


def terminal_exterior_traces_confirmed(plan, profiles, palettes):
    if len(palettes) != len(plan.exterior_trace_ranges):
        return False
    if not palettes:
        return True
    limits = profiles[:, -1 if plan.increasing else 0]
    exterior = tuple(map(int, limits[0]))
    return np.all(limits == limits[0]) and all(low == high == exterior for low, high in palettes)


def terminal_median_rows(plan):
    box = plan.source_box
    if not plan.narrow_band:
        return slice(0, box.height)
    # A signed response can be one long kernel beyond the raw peaks,
    # and uses another complete kernel on either side of that response.
    rays = (*plan.inner_face.rays, *plan.outer_face.rays)
    low = math.floor(min(ray.position_px.minimum for ray in rays)) - 2 * plan.long_kernel
    high = math.ceil(max(ray.position_px.maximum for ray in rays)) + 2 * plan.long_kernel + 1
    return slice(max(0, low - box.top), min(box.bottom, high) - box.top)


def reserve_terminal_stock_medians(plan, work, *, clipped=False):
    box = plan.source_box
    sites = box.width * box.height
    if clipped:
        retained = 4096 + (sites + 3) // 4
        return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_MEDIANS,
                            24 * sites, retained + 24 * sites, retain=retained)
    rows = terminal_median_rows(plan)
    height = rows.stop - rows.start
    retain = 4096 + 24 * height * (box.width // plan.stride)
    visits = 128 * height * box.width
    if plan.exterior_trace_ranges or plan.narrow_band:
        retain += (sites + 3) // 4
        visits += 16 * sites
    return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_MEDIANS,
                        visits, retain + 32 * sites, retain=retain)


def terminal_stock_contact_cost(plan, facets, *, filtered, clipped=False):
    box = plan.source_box
    sites = box.width * box.height
    retained = (4096 + (1 + int(filtered)) * ((sites + 3) // 4)
                + 256 * (len(plan.inner_face.rays) + SPATIAL_SUPPORT_REGION_COUNT))
    live = 64 * sites
    color_temporary = 32 * facets * box.height * min(32, box.width)
    contact_visits = (256 + (32 if plan.exterior_trace_ranges or plan.narrow_band else 0)) * sites
    if clipped:
        contact_visits += 96 * sites
    return contact_visits, live, retained, color_temporary


def terminal_stock_filter_fits(plan, planes, budget, *, clipped=False):
    length, width = plan.source_box.height, plan.source_box.width
    facets = len(planes)
    visits, live, retained, color_temporary = terminal_stock_contact_cost(plan, facets, filtered=True, clipped=clipped)
    filter_visits, filter_temporary = guarded_color_filter_cost(length, width, facets,
        len(guarded_color_filter_facets(planes)))
    full_visits = 16 * facets * length * width
    # Do not displace a feasible dense test with a speculative filter.
    available = budget.remaining_visits - visits
    if full_visits <= available < full_visits + filter_visits:
        return False
    return (filter_visits < full_visits and filter_visits <= available
            and retained + live + max(filter_temporary, color_temporary) <= budget.remaining_bytes)


def reserve_terminal_stock_contact(plan, reference, work, *, filtered=False, clipped=False):
    facets = len(reference.planes)
    visits, live, retained, color_temporary = terminal_stock_contact_cost(plan, facets, filtered=filtered, clipped=clipped)
    temporary = retained + live
    if not filtered:
        visits += 16 * facets * plan.source_box.height * plan.source_box.width
        temporary += color_temporary
    return work.reserve(NativeCompartmentStage.TERMINAL_STOCK_CONTACT, visits, temporary, retain=retained)


def reserve_terminal_stock_color(plan, facets, stripes, work):
    box = plan.source_box
    _, live, _, color_temporary = terminal_stock_contact_cost(plan, facets, filtered=True)
    active = active_stock_sites(stripes)
    full_visits, sparse_visits = 16 * facets * box.width * box.height, 16 * facets * active
    remaining_visits = work.remaining_visits
    # Keep a feasible dense pass when sparse work plus all possible numerical
    # replays would displace it. Otherwise charge each boundary tile before use.
    sparse = (sparse_visits < full_visits
              and (remaining_visits < full_visits or sparse_visits + full_visits <= remaining_visits))
    temporary = live + color_temporary
    if not work.reserve(NativeCompartmentStage.TERMINAL_STOCK_COLOR,
                        sparse_visits if sparse else full_visits, temporary):
        return None
    return sparse, temporary


def _dense_terminal_stock_color(window, planes):
    classified = np.empty(window.shape[:2], dtype=bool)
    for start in range(0, window.shape[1], 32):
        classified[:, start:start + 32] = _distance(window[:, start:start + 32], planes) == 0
    return classified


def _read_terminal_stock_contact(plan, reference, window, median, exact_exterior, work, *, clipped=None):
    planes = np.asarray(reference.planes)
    filtered = terminal_stock_filter_fits(plan, planes, work, clipped=clipped is not None)
    if not reserve_terminal_stock_contact(plan, reference, work, filtered=filtered, clipped=clipped is not None):
        return None
    possible_hex, columns = None, ()
    classified = None
    if filtered:
        _, held, _, _ = terminal_stock_contact_cost(plan, len(planes), filtered=True)
        prepared = prepare_guarded_stock_color(window, planes, work_budget=work, held_bytes=held)
        if prepared is None:
            return None
        possible = prepared[0]
        possible_hex = _pack(possible)
        stripes = guarded_color_stripes(possible, per_pixel=True)
        reservation = reserve_terminal_stock_color(plan, len(planes), stripes, work)
        if reservation is None:
            return None
        sparse, temporary = reservation
        if sparse:
            result = evaluate_guarded_stock_color(window, prepared, stripes,
                work_budget=work, temporary=temporary)
            if result is None:
                return None
            _, classified, columns = result
    if classified is None:
        classified = _dense_terminal_stock_color(window, planes)
    if clipped is None:
        evidence = terminal_stock_scene_contacts(plan, median, classified, exact_exterior)
    else:
        evidence = clipped_terminal_stock_scene_contacts(plan, classified, exact_exterior, *clipped)
    sample = None
    if evidence is not None and plan.recovery is not None:
        sample = _read_recovered_terminal_ray(plan, evidence, window)
        if sample is None:
            evidence = None
    return TerminalStockFaceRead(reference, _pack(classified), evidence, possible_hex, columns, sample)


def _read_recovered_terminal_ray(plan, evidence, window):
    coordinates = recovered_terminal_cut_window(plan,evidence)
    if coordinates is None:
        return None
    trace, interval = coordinates
    box = plan.source_box
    short, long = plan.short_kernel, plan.long_kernel
    for cut in range(math.ceil(interval.minimum + .5), math.floor(interval.maximum + .5) + 1):
        normal, cross = cut - box.top, trace - box.left
        if not (long <= normal <= box.height - long and 0 <= cross < box.width):
            continue
        rgb = window[normal-long:normal+long,cross]
        if _full_native_sign(rgb,short,long,plan.inner_face.polarity):
            return NativeContactFaceSample(trace,trace,cut,np.asarray(rgb,dtype='<u2').tobytes().hex())
    return None


def recovered_terminal_photo_region(plan, evidence):
    """Retain the complete associated original face within its established owner."""
    recovery = plan.recovery
    observed = evidence.measured_inner_contacts
    if tuple(trace for trace, _ in observed) != tuple(ray.trace_px for ray in plan.inner_face.rays):
        return None
    cap = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    reference = recovery.aggregate_region.reference_trace_px
    measured = physical_line_region(observed, cap, reference)
    if (measured is None or intersect_physical_line_regions(measured,recovery.aggregate_region) != measured
            or intersect_physical_line_regions(measured,recovery.original_region) is not None):
        return None
    return measured


def recovered_terminal_cut_window(plan, evidence):
    """The connected measured face must fit the retained owner and exclude the incorrect ray."""
    measured = recovered_terminal_photo_region(plan,evidence)
    if measured is None:
        return None
    recovery = plan.recovery
    trace = recovery.replacement_ray.trace_px
    interval = measured.project(trace)
    original = recovery.original_ray.position_px
    if not (interval.maximum < original.minimum or original.maximum < interval.minimum):
        return None
    return trace,interval


def _narrow_terminal_evidence(plan, median, stock, verified):
    """Both signed faces must be continuous. Only paired rays may name the stock."""
    if not (verified[-plan.long_kernel:] if plan.increasing else verified[:plan.long_kernel]).all():
        return None
    box = plan.source_box
    rows = terminal_median_rows(plan)
    local = replace(plan, source_box=Box(box.left, box.top + rows.start, box.right, box.top + rows.stop))
    paired = {ray.trace_px for ray in plan.inner_face.rays}
    outer = tuple(_face_ray_contacts(local, plan.outer_face, median, stock[rows], verified[rows],
                                     require_one_front=True))
    if len(outer) != len(plan.outer_face.rays) or any(len(pairs) != 1 for _, pairs in outer):
        return None
    owners = {root for trace, pairs in outer if trace in paired for root, outside in pairs if outside}
    if len(owners) != 1 or not paired.issubset(trace for trace, _ in outer):
        return None
    owner, = owners
    scenes, count = label((stock != owner) & ~verified)
    scenes[verified] = count + 1
    inner = tuple(_face_ray_contacts(local, plan.inner_face, median, stock[rows], scenes[rows],
                                     require_one_front=True))
    if len(inner) != len(paired) or any(len(pairs) != 1 for _, pairs in inner):
        return None
    contacts = {pair for _, pairs in inner for pair in pairs}
    if len(contacts) != 1:
        return None
    (film, scene), = contacts
    if film != owner:
        return None
    return _terminal_scene_evidence(plan, scenes, count + 1, ((film, (scene,)),))


def terminal_stock_scene_contacts(plan, median, material, exact_exterior=None):
    if plan.narrow_band and exact_exterior is None:
        return None
    stock = label(material)[0]
    exterior_row = -1 if plan.increasing else 0
    if exact_exterior is None:
        scenes = label(~material)[0]
        actual_exterior = scenes[exterior_row]
    else:
        exterior_labels = label(exact_exterior & ~material)[0]
        actual_exterior = exterior_labels[exterior_row]
    exterior = int(actual_exterior[0])
    if not exterior or not np.all(actual_exterior == exterior):
        return None
    if exact_exterior is None:
        outer = _face_component_pairs(plan, plan.outer_face, median, stock, scenes)
        inner = _face_component_pairs(plan, plan.inner_face, median, stock, scenes)
        attachments = ((film, (scene,)) for film, outside in outer if outside == exterior
                       for root, scene in inner if root == film)
    else:
        verified = exterior_labels == exterior
        if plan.narrow_band:
            return _narrow_terminal_evidence(plan, median, stock, verified)
        faces = _face_component_pairs(plan, plan.outer_face, median, stock, verified)
        if len(faces) != 1:
            return None
        (terminal_stock, _), = faces
        # Other pixels can share the donor color inside a photograph. Keep
        # them in the scene unless they belong to this measured terminal.
        scenes, count = label((stock != terminal_stock) & ~verified)
        exterior = count + 1
        scenes[verified] = exterior
        adjacent = tuple({scene for film, scene in contacts if film == terminal_stock}
                         for _, contacts in _face_ray_contacts(plan, plan.inner_face, median, stock, scenes))
        if not all(adjacent):
            return None
        attachments = ((terminal_stock, tuple(sorted(set.union(*adjacent)))),)
    evidence = _terminal_scene_evidence(plan, scenes, exterior, attachments)
    if evidence is None:
        return None
    if plan.recovery is None:
        if exact_exterior is None and len(evidence.scene_components) == 1:
            contacts = inner.get((evidence.stock_component, evidence.scene_components[0]), ())
            return replace(evidence, attached_inner_contacts=contacts)
        return evidence
    if exact_exterior is not None or len(evidence.scene_components) != 1:
        return None
    contacts = inner.get((evidence.stock_component,evidence.scene_components[0]),())
    return replace(evidence,measured_inner_contacts=contacts) if contacts else None


def _terminal_scene_evidence(plan, scenes, exterior, attachments):
    box = plan.source_box
    witnessed = {}
    for witness in plan.scene_cells:
        cell = witness.box
        view = scenes[cell.top - box.top:cell.bottom - box.top, cell.left - box.left:cell.right - box.left]
        component = int(view[0, 0])
        if component and component != exterior and np.all(view == component):
            witnessed.setdefault(component, {}).setdefault(witness.spatial_region, witness)
    attached = []
    for film, parts in attachments:
        if exterior in parts:
            continue
        witnesses = {}
        for part in parts:
            for region, witness in witnessed.get(part, {}).items():
                witnesses.setdefault(region, (part, witness))
        if len(witnesses) == SPATIAL_SUPPORT_REGION_COUNT:
            attached.append((film, witnesses))
    if len(attached) != 1:
        return None
    film, witnesses = attached[0]
    parts = tuple(sorted({part for part, _ in witnesses.values()}))
    cells = tuple(witnesses[region][1] for region in range(SPATIAL_SUPPORT_REGION_COUNT))
    return TerminalStockFaceEvidence(film, parts, exterior, tuple(cell.content_observation_id for cell in cells),
                                    attached_scene_boxes=tuple(cell.box for cell in cells))


def _clipped_terminal_stock_root(plan, oriented_stock):
    """Bind the source rays to one stock component within the registered band."""
    box = plan.source_box
    if plan.increasing:
        inner = max(ray.position_px.maximum for ray in plan.inner_face.rays) - box.top + .5
        outer = min(ray.position_px.minimum for ray in plan.outer_face.rays) - box.top + .5
    else:
        inner = box.bottom - min(ray.position_px.minimum for ray in plan.inner_face.rays) - .5
        outer = box.bottom - max(ray.position_px.maximum for ray in plan.outer_face.rays) - .5
    first = math.ceil(inner) + plan.short_kernel
    past = math.floor(outer) - plan.short_kernel
    if not 0 <= first < past <= box.height:
        return None
    roots = set.intersection(*(set(oriented_stock[first:past, ray.trace_px - box.left]) - {0}
                               for ray in plan.outer_face.rays))
    return int(next(iter(roots))) if len(roots) == 1 else None


def _clipped_stock_face_matches(plan, profile, ray, index, scale, *, exterior_palette=None):
    box = plan.source_box
    first, past = plan.outer_read_interval
    if plan.increasing:
        physical = box.top + index - .5
        cut = box.top - first + index
    else:
        physical = box.bottom - index - .5
        cut = past - box.bottom + index
    local = SPEC.local_window_px(scale)
    broad = SPEC.broad_material_window_px(scale)
    gap = SPEC.transition_gap_px(scale)
    if (not ray.position_px.contains(physical) or cut < broad + gap
            or len(profile) - cut < gap + (local if exterior_palette is not None else broad)):
        return False
    profile = profile.astype(np.int32)
    direction = 1 if exterior_palette is not None else -1
    if not np.any(direction * (profile[cut] - profile[cut - 1]) > NATIVE_CODE):
        return False
    for width in (local, broad):
        inward = profile[cut - gap - width:cut - gap].mean(axis=0)
        # The complete observed flank stops at the TIFF edge. The separately
        # measured exact exterior supplies the independent color comparison.
        outward = profile[cut + gap:cut + gap + width].mean(axis=0)
        if (not np.all(direction * (outward - inward) > NATIVE_CODE)
                or exterior_palette is not None and not np.all(exterior_palette - inward > NATIVE_CODE)):
            return False
    return True


def clipped_terminal_stock_scene_contacts(plan, material, exact_exterior, profiles, scale, palette):
    """Join two raw faces through stock to the known TIFF exterior and a real scene."""
    box = plan.source_box
    stock = label(material)[0]
    oriented_stock = stock if plan.increasing else stock[::-1]
    root = _clipped_terminal_stock_root(plan, oriented_stock)
    if root is None:
        return None
    film = oriented_stock == root
    if not film.any(axis=0).all():
        return None
    starts = np.argmax(film, axis=0)
    ends = box.height - np.argmax(film[::-1], axis=0)
    exact = exact_exterior if plan.increasing else exact_exterior[::-1]
    if not exact[-1].all() or np.any(exact & (oriented_stock != 0)):
        return None
    exterior_starts = box.height - np.argmax(~exact[::-1], axis=0)
    bridge = exterior_starts - ends
    if np.any((bridge < 0) | (bridge > SPEC.broad_material_window_px(scale))):
        return None
    by_trace = {ray.trace_px: profile if plan.increasing else profile[::-1]
                for ray, profile in zip(plan.outer_face.rays, profiles, strict=True)}
    palette = np.asarray(palette, dtype=np.int32)
    if (not all(_clipped_stock_face_matches(plan, by_trace[ray.trace_px], ray,
                         ends[ray.trace_px - box.left], scale, exterior_palette=palette)
                for ray in plan.outer_face.rays)
            or not all(_clipped_stock_face_matches(plan, by_trace[ray.trace_px], ray,
                         starts[ray.trace_px - box.left], scale)
                for ray in plan.inner_face.rays)):
        return None
    picture = np.arange(box.height)[:, None] < starts
    oriented_scenes, count = label(picture)
    columns = tuple(ray.trace_px - box.left for ray in plan.inner_face.rays)
    if any(starts[column] == 0 for column in columns):
        return None
    photo = {int(oriented_scenes[starts[column] - 1, column]) for column in columns}
    if len(photo) != 1 or 0 in photo:
        return None
    scenes = oriented_scenes if plan.increasing else oriented_scenes[::-1]
    return _terminal_scene_evidence(plan, scenes, count + 1, ((root, tuple(photo)),))


def terminal_stock_reference_radii(plan):
    radius = (plan.stride - 1) // 2
    if not radius or plan.narrow_band:
        return (0,)
    return (0, radius) if plan.source_exterior is not None else (radius, 0)


def supplemental_terminal_stock_fits(plan, reference, work):
    # A prior complete terminal read supplies the original stock color. Check
    # the full route before spending any of the remaining source allowance.
    probe = NativeCompartmentBudget(work.source_id, work.lane_id, available_value_visits=work.remaining_visits,
        persistent_input_bytes=0, maximum_temporary_bytes=work.remaining_bytes)
    return (reserve_terminal_stock_suffix(plan, probe) and reserve_terminal_exterior_traces(plan, probe)
            and reserve_terminal_stock_medians(plan, probe) and reserve_terminal_stock_contact(plan, reference, probe))


def measure_native_terminal_stock_faces(field, query, sequence_edges, raw_bands, raw, outer_material, occupancy,
                                        *, direction, work, paired_source_references=(), aggregate_edges=(),
                                        aggregate_resolutions=(), maximum_gap=0, recovery_measurements=()):
    paired_source_boundaries = tuple(boundary for reference in paired_source_references
        if (boundary := reference.outer_boundary(raw_bands, sequence_edges, (), direction=direction)) is not None)
    outer_material = terminal_stock_outer_roster(outer_material, paired_source_boundaries)
    if not outer_material or occupancy is None or work.exhausted or field.source_rgb.dtype != np.uint16:
        return None
    edges = {edge.observation_id: edge for edge in sequence_edges}
    for edge in aggregate_edges:
        edges.setdefault(edge.observation_id, edge)
    donors = terminal_stock_donors(outer_material, raw_bands, edges, paired_source_references,
                                 aggregate_resolutions=aggregate_resolutions, maximum_gap=maximum_gap)
    if not donors:
        return None
    size = occupancy.occupied_cell_count
    recovery_count = terminal_face_recovery_count(outer_material,edges,recovery_measurements,raw_bands)
    if not reserve_terminal_stock_plan(query, work, size, edges, raw_bands, outer_material, donors,
                                       len(aggregate_resolutions), recovery_count):
        return None
    ordered = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    donor = choose_terminal_stock_donor(donors, ordered.shape[:2], edges, raw, query, work)
    if donor is None:
        return None
    plans, supplemental = terminal_stock_face_plans(field.source_id, query, ordered.shape[:2], edges, raw,
        outer_material, donor, occupancy, direction, paired_source_references=paired_source_references,
        raw_bands=raw_bands, recovery_measurements=recovery_measurements if recovery_count else ())
    scale = query.boundary_axis_scale_px_per_mm.maximum
    attempts = []
    references = {}
    for plan in (*plans, *supplemental):
        radii = terminal_stock_reference_radii(plan)
        if plan in supplemental:
            supported = next((item.reference for attempt in attempts for item in attempt.stock_reads
                              if item.evidence is not None), None)
            if supported is None or not supplemental_terminal_stock_fits(plan, supported, work):
                continue
            radii = (supported.radius_px,)
        first, past = plan.outer_read_interval
        traces = tuple(ray.trace_px for ray in plan.outer_face.rays)
        if not reserve_terminal_stock_suffix(plan, work):
            return None
        rays = ordered[first:past, traces].transpose(1, 0, 2)
        rgb = np.asarray(rays, dtype='<u2').tobytes().hex()
        palette = None
        clipped_rgb = ''
        if not terminal_stock_suffix_reaches_outer_face(plan, rays, scale):
            palette = clipped_terminal_exterior_palette(plan, rays, scale)
            if palette is None:
                attempts.append(TerminalStockFaceAttempt(plan, rgb, '', ()))
                continue
            if not reserve_clipped_terminal_exterior(plan, work):
                return None
            exterior_rows = ordered[-plan.short_kernel:] if plan.increasing else ordered[:plan.short_kernel]
            clipped_rgb = np.asarray(exterior_rows, dtype='<u2').tobytes().hex()
            if not clipped_terminal_exterior_confirmed(plan, exterior_rows, palette):
                attempts.append(TerminalStockFaceAttempt(plan, rgb, '', (), original_clipped_exterior_rgb_hex=clipped_rgb))
                continue
        if palette is None:
            if not reserve_terminal_exterior_traces(plan, work):
                return None
            palettes = tuple((tuple(map(int, ordered[first:past, low:high].min(axis=(0, 1)))),
                              tuple(map(int, ordered[first:past, low:high].max(axis=(0, 1)))))
                             for low, high in plan.exterior_trace_ranges)
            if not terminal_exterior_traces_confirmed(plan, rays, palettes):
                attempts.append(TerminalStockFaceAttempt(plan, rgb, '', (), palettes))
                continue
        else:
            palettes = ()
        box = plan.source_box
        if not reserve_terminal_stock_medians(plan, work, clipped=palette is not None):
            return None
        window = ordered[box.top:box.bottom, box.left:box.right]
        if palette is None:
            rows = terminal_median_rows(plan)
            doubled = twice_native_rgb_medians(window[rows].reshape(-1, box.width // plan.stride, plan.stride, 3))
            saved = doubled.tobytes().hex()
            median = doubled * .5
            del doubled
            if plan.narrow_band:
                exact_exterior = np.all(window == rays[0, -1 if plan.increasing else 0], axis=2)
            else:
                exact_exterior = None if not palettes else np.all(window == palettes[0][0], axis=2)
            clipped = None
        else:
            median, saved = None, ''
            exact_exterior = np.all(window == palette, axis=2)
            clipped = rays, scale, palette
        saved_exterior = '' if exact_exterior is None else _pack(exact_exterior)
        reads = []
        for radius in radii:
            if radius not in references:
                references[radius] = (_read_stock(ordered, donor, edges, raw, query.trace_positions_px, radius,
                    NativeCompartmentStage.BARRIER_REFERENCE, work) if stock_reference_fits(ordered.shape[:2], donor,
                       edges, raw, query.trace_positions_px, radius, work) else None)
            reference = references[radius]
            if reference is None:
                continue
            read = _read_terminal_stock_contact(plan, reference, window, median, exact_exterior, work, clipped=clipped)
            if read is None:
                return None
            reads.append(read)
            if read.evidence is not None:
                break
        attempts.append(TerminalStockFaceAttempt(plan, rgb, saved, tuple(reads), palettes, saved_exterior, clipped_rgb))
    if not any(attempt.supported for attempt in attempts):
        return None
    for index, attempt in enumerate(attempts):
        if not attempt.supported or attempt.original_clipped_exterior_rgb_hex:
            continue
        plan = attempt.plan
        traces = [ray.trace_px for ray in plan.outer_face.rays]
        profiles = np.frombuffer(bytes.fromhex(attempt.original_outer_rgb_hex), dtype="<u2").reshape(len(traces), -1, 3)
        exterior = complete_terminal_exterior_read(plan, edges[plan.outer_face.observation_id],
                                                  ordered, profiles, scale, work)
        if exterior is not None:
            attempts[index] = replace(attempt, full_exterior=exterior)
    return NativeTerminalStockFaces(donor.observation_id, tuple(attempts), paired_source_references, paired_source_boundaries)
