"""Measure a complete aperture between a stock divider and a scanner exterior."""

from dataclasses import dataclass, replace
import math

import numpy as np

from ...domain import Box, EvidenceState, FiniteInterval, ObservationId
from ...formats import OUTPUT_PROTECTION_SPEC
from .model import (
    BoundaryAxis, BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count,
)
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_raster import _read_stock
from .native_compartment_work import NativeCompartmentStage
from .native_contact_source_faces import _full_native_sign
from .native_film_material import NativeFilmMaterialReference
from .native_photo_material_membership import _pack
from .native_raster_guarded_partition import _terminal_plans
from .native_scanner_stock_partition import scanner_stock_wall
from .native_separator_face_extension import _original_face
from .native_terminal_exterior_prefix import TerminalExteriorRead, complete_terminal_exterior_read
from .native_terminal_fragment_contacts import NativeTerminalFragmentContacts, _original_inner_contacts, terminal_fragment_components
from .native_terminal_material_interface import _runs, measured_terminal_photo_edge
from .native_terminal_stock_faces import TerminalStockFacePlan, _dense_terminal_stock_color
from .native_terminal_stock_protection import TerminalStockProtection
from .observation_types import BoundaryEdgeObservation, SeparatorBandMeasurementBasis, SeparatorMaterialPolarity
from .physical_identity import physical_fact_id


@dataclass(frozen=True, slots=True)
class SingleAperturePlan:
    terminal: TerminalStockFacePlan
    donor_id: ObservationId
    opening_id: ObservationId
    original_exterior_id: ObservationId
    divider_interval: tuple[int, int]
    scan_box: Box


@dataclass(frozen=True, slots=True)
class OpaqueCarrierSpan:
    interval: tuple[int, int]
    bounded_faces: tuple[tuple[ObservationId, ...], tuple[ObservationId, ...]]


@dataclass(frozen=True, slots=True)
class SingleApertureEvidence:
    plan: SingleAperturePlan
    reference: NativeFilmMaterialReference
    exterior: TerminalExteriorRead
    original_trace_rgb_hex: str
    divider_raw_hex: str
    material_mask_hex: str
    scanner_mask_hex: str
    coherent_terminal: NativeTerminalFragmentContacts
    earlier_stop: int
    scanner_intervals: tuple[tuple[int, int], ...]
    opaque_plate: OpaqueCarrierSpan | None
    earlier_possible_photo_width_px: int
    opening_rays: tuple[tuple[float, FiniteInterval], ...]
    role_edges: tuple[BoundaryEdgeObservation, ...]
    protection: TerminalStockProtection

    @property
    def positions_by_transition(self):
        terminal_role = self.plan.terminal.role
        end = tuple((item.trace_px, item.inner_face_px) for item in self.coherent_terminal.photo_contacts)
        return {identity: (trace, bounds) for edge in self.role_edges
                for identity, (trace, bounds) in zip(edge.transition_ids,
                    end if edge.qualified_anchor_roles == (terminal_role,) else self.opening_rays, strict=True)}


def plan_single_aperture(source_id, shape, query, sequence, broad, resolutions, bands, original, occupancy, template, work):
    normal, transverse = shape
    margin = OUTPUT_PROTECTION_SPEC.margin_ratio_per_side
    if (template.count != 1 or occupancy is None
            or template.frame_height_px is None
            or template.frame_height_px.minimum * (1. + 2. * margin) < transverse):
        return ()
    baseline = query.trace_positions_px
    terminals = _terminal_plans(query, normal)
    if not baseline or len(terminals) != 2:
        return ()
    scale = query.boundary_axis_scale_px_per_mm.maximum
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    direct = {edge.observation_id: edge for edge in sequence}
    aliases = {item.support_observation_id: item.final_edge_observation_id for item in resolutions
               if item.state == EvidenceState.SUPPORTED and len(item.compatible_existing_edge_ids) == 1
               and item.final_edge_observation_id in direct}
    outer = tuple((edge, direct[aliases[edge.observation_id]]) for edge in broad
                  if edge.observation_id in aliases and edge.trace_coordinates_px == baseline)
    donors = tuple(band for band in bands if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE
        and band.material_polarity == SeparatorMaterialPolarity.DARK and band.evidence_state == BoundaryEvidenceState.SUPPORT
        and band.material_support_region_count == SPATIAL_SUPPORT_REGION_COUNT
        and 0 < band.gap_interval_px.minimum <= band.gap_interval_px.maximum <= template.gap_prior_px.maximum)
    if not outer or not donors:
        return ()
    pairs = len(outer) * len(direct) * len(donors)
    cells = occupancy.occupied_cell_count
    metadata = len(direct) + len(broad) + len(bands) + len(resolutions)
    if not work.reserve(NativeCompartmentStage.TERMINAL_STOCK_PLAN,
            4096 + 256 * metadata * len(baseline) + (256 + 16 * cells) * pairs,
            8192 + 256 * (metadata + len(direct)*len(baseline) + cells)):
        return ()
    direct_faces = {identity: _original_face(edge, original) for identity, edge in direct.items()
                    if independent_spatial_support_count(baseline, edge.trace_coordinates_px) == SPATIAL_SUPPORT_REGION_COUNT}
    results = []
    for outside, registered in outer:
        increasing = outside.polarity == 1
        sign = outside.polarity
        outer_face = _original_face(outside, original)
        terminal_interval = terminals[int(increasing)].normal_interval
        if outer_face is None or not all(terminal_interval[0] < ray.position_px.minimum
                                        <= ray.position_px.maximum < terminal_interval[1] - 1 for ray in outer_face.rays):
            continue
        for candidate in direct.values():
            photo_face = direct_faces.get(candidate.observation_id)
            if (photo_face is None or candidate.polarity != -sign
                    or not 0 < sign * (outside.canonical_position_px - candidate.canonical_position_px) <= template.gap_prior_px.maximum):
                continue
            for donor in donors:
                left, right = (direct.get(identity) for identity in
                               (donor.left_edge_observation_id, donor.right_edge_observation_id))
                if left is None or right is None:
                    continue
                opening = right if increasing else left
                opening_face = direct_faces.get(opening.observation_id)
                aperture_width = sign * (candidate.canonical_position_px - opening.canonical_position_px)
                if (opening_face is None or opening.polarity != sign
                        or not template.frame_width_px.minimum <= aperture_width <= template.frame_width_px.maximum):
                    continue
                center = int((left.canonical_position_px + right.canonical_position_px) / 2)
                wall = max(0, center - long), min(normal, center + long)
                if not wall[0] < wall[1]:
                    continue
                inner = math.floor(min(ray.position_px.minimum for ray in photo_face.rays)) if increasing else math.ceil(
                    max(ray.position_px.maximum for ray in photo_face.rays))
                scene = ((max(wall[1], inner - math.floor(template.frame_width_px.minimum / 4)), inner - 2 * long)
                         if increasing else (inner + 2 * long,
                             min(wall[0], inner + math.floor(template.frame_width_px.minimum / 4))))
                if scene[0] >= scene[1]:
                    continue
                cells = _occupied_cells(occupancy, query, Box(baseline[0], scene[0], baseline[-1], scene[1]))
                if len({cell.spatial_region for cell in cells}) != SPATIAL_SUPPORT_REGION_COUNT:
                    continue
                role = BoundaryRole.END if increasing == (template.direction > 0) else BoundaryRole.START
                terminal = TerminalStockFacePlan(source_id, query.query_id, query.lane_id, shape,
                    query.boundary_axis, template.direction, role, donor.observation_id, photo_face, outer_face, increasing,
                    terminal_interval, Box(0, terminal_interval[0], transverse, terminal_interval[1]),
                    1, short, long, cells)
                scan = Box(0, wall[0] if increasing else 0, transverse, normal if increasing else wall[1])
                results.append(SingleAperturePlan(terminal, donor.observation_id, opening.observation_id,
                                                  registered.observation_id, wall, scan))
                if len(results) > 1:
                    return ()
    return tuple(results)


def _uniform_rows(pixels, start, past, left, right, color):
    """Keep original extent while bounding comparison scratch by blocks."""
    equal = np.empty(past - start, dtype=np.bool_)
    for first in range(start, past, 128):
        last = min(past, first + 128)
        block = pixels[first:last, left:right]
        equal[first-start:last-start] = np.logical_and.reduce(tuple(
            np.all(block[:, :, index] == code, axis=1) for index, code in enumerate(color)))
    return equal


def _scanner_intervals(pixels, subset, scanner, minimum):
    return tuple((start + first, start + past)
        for start, stop in _runs(np.all(subset == scanner, axis=(1, 2)), 0) if stop-start >= minimum
        for first, past in _runs(_uniform_rows(pixels, start, stop, 0, pixels.shape[1], scanner), 0)
        if past-first >= minimum)


def opaque_plate_contacts(profiles, query, original_faces, stock, scanner, stock_end, clear_end, before):
    """Find registered signs between real scanner and the same solid stock."""
    scale = query.boundary_axis_scale_px_per_mm.maximum
    gap, broad = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale)
    by_trace = dict(zip(query.trace_positions_px, profiles.transpose(1, 0, 2), strict=True))
    results = []
    sign = -1 if before else 1
    for face in original_faces:
        if face.polarity != sign:
            continue
        if any(not min(stock_end, clear_end)-broad <= ray.position_px.center <= max(stock_end, clear_end)+broad
               for ray in face.rays):
            continue
        for ray in face.rays:
            trace = ray.trace_px
            lo, hi = sorted((stock_end, clear_end))
            if trace not in by_trace:
                break
            profile = by_trace[trace]
            line = profile[lo:hi+1]
            line = line[::-1] if before else line
            known_stock, known_scanner = np.all(line == stock, axis=1), np.all(line == scanner, axis=1)
            if not known_stock[0] or not known_scanner[-1]:
                break
            stock_cut = int(np.argmax(~known_stock))
            scanner_cut = len(line) - int(np.argmax(~known_scanner[::-1]))
            if not stock_cut <= scanner_cut <= stock_cut + broad:
                break
            lower, upper = ((hi-scanner_cut+1, hi-stock_cut+1) if before
                            else (lo+stock_cut, lo+scanner_cut))
            cuts = range(max(broad, lower), min(len(profile)-broad, upper) + 1)
            if not any(ray.position_px.contains(cut-.5)
                       and _full_native_sign(profile[cut-broad:cut+broad], gap, broad, sign) for cut in cuts):
                break
        else:
            results.append(face.observation_id)
    return tuple(results)


def earlier_clearance_work(stop, short_length, trace_count):
    sites = stop * short_length
    return 12 * sites, 4096 + 12 * stop * trace_count + 4 * 128 * short_length


def earlier_aperture_width(stop, scanner, plate):
    ordered = sorted((*scanner, *(() if plate is None else (plate.interval,))))
    return max(b[0]-a[1] for a, b in zip([(0, 0), *ordered], [*ordered, (stop, stop)], strict=True))


def earlier_aperture_cannot_be_complete(width, source_short, scale, physical_width):
    shear = 2 * source_short * math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    return width + shear + 2 * SPEC.local_window_px(scale) < physical_width.minimum


def opaque_plate_bounds(pixels, query, interval, first, last, original_faces, palette, stock):
    low, high = interval
    before = opaque_plate_contacts(pixels, query, original_faces, stock, palette, low, first[1]-1, True)
    after = opaque_plate_contacts(pixels, query, original_faces, stock, palette, high-1, last[0], False)
    return OpaqueCarrierSpan(interval, (before, after)) if before and after else None


def _measure_earlier_apertures(pixels, profiles, stop, query, original_faces, palette, stock, template, work):
    traces = query.trace_positions_px
    step = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)
    # Sparse registration preflights original dense candidates. Unknown space
    # remains possible visible content until the exact RGB reads close it.
    if not work.reserve(NativeCompartmentStage.STOCK_EXTERIOR_PALETTE, *earlier_clearance_work(
            stop, pixels.shape[1], len(traces))):
        return None
    sparse = profiles[:stop]
    clear = _scanner_intervals(pixels, sparse, palette, step)
    plate = None
    if clear and clear[0][0] == 0 and len(clear) >= 2:
        for a, b in _runs(np.all(sparse == stock, axis=(1, 2)), 0):
            if b-a < template.frame_width_px.maximum:
                continue
            first = next((interval for interval in reversed(clear) if interval[1] <= a), None)
            last = next((interval for interval in clear if b <= interval[0]), None)
            if first is None or last is None:
                continue
            roi = traces[0], traces[-1] + 1
            height = template.frame_height_px.minimum
            if max(roi[0], pixels.shape[1] - roi[1]) >= height:
                continue
            exact = _uniform_rows(pixels, a, b, *roi, stock)
            for low, high in _runs(exact, 0):
                if high-low < template.frame_width_px.maximum:
                    continue
                understood = opaque_plate_bounds(profiles, query, (a+low, a+high), first, last,
                                                 original_faces, palette, stock)
                if understood is not None:
                    if plate is not None:
                        return None
                    plate = understood
    return clear, plate, earlier_aperture_width(stop, clear, plate)


def _saved_rgb(values):
    return np.asarray(values, dtype="<u2").tobytes().hex()


def earlier_source_faces(query, edges, raw, plan):
    normal = plan.source_shape[0]
    faces = tuple(face for edge in edges.values() if edge.observation_id != plan.inner_face.observation_id
                  and (face := _original_face(edge, raw)) is not None
                  and independent_spatial_support_count(query.trace_positions_px,
                      tuple(ray.trace_px for ray in face.rays)) == SPATIAL_SUPPORT_REGION_COUNT)
    return faces if plan.increasing else tuple(replace(face, polarity=-face.polarity,
        rays=tuple(replace(ray, position_px=FiniteInterval(normal-1-ray.position_px.maximum,
            normal-1-ray.position_px.minimum)) for ray in face.rays)) for face in faces)


def single_aperture_contact_read(selected, query, profiles, stock, background, wall, opening_face):
    plan, box = selected.terminal, selected.scan_box
    components = terminal_fragment_components(replace(plan, source_box=box), profiles, stock, background,
                                              query.trace_positions_px)
    if components is None:
        return None
    end, material, scenes = components
    selected_rows = material[selected.divider_interval[0]-box.top:selected.divider_interval[1]-box.top,
                             query.trace_positions_px]
    same_root = np.all(selected_rows == selected_rows[:, :1], axis=1) & (selected_rows[:, 0] != 0)
    closed = tuple((a, b) for a, b in _runs(wall.all(axis=1) & same_root, 0) if b-a >= plan.short_kernel)
    if not closed or len({int(selected_rows[a, 0]) for a, _ in closed}) != 1:
        return None
    wall_root = (int(selected_rows[closed[0][0], 0]),)
    start_wall = selected.divider_interval[0] + (closed[0][0] if plan.increasing else closed[-1][1])
    opening_plan = replace(plan, source_box=box, inner_face=opening_face, increasing=not plan.increasing)
    by_trace = dict(zip(query.trace_positions_px, profiles.transpose(1, 0, 2), strict=True))
    first_rays = []
    for ray in opening_face.rays:
        if ray.trace_px not in by_trace:
            return None
        trace, attached = _original_inner_contacts(opening_plan, by_trace[ray.trace_px], material, scenes, wall_root, ray)
        cuts = tuple(cut for (_, identity), values in attached.items() if identity == end.original_photo_component
                     for cut in values)
        if not cuts:
            return None
        first_rays.append((float(trace), FiniteInterval(max(ray.position_px.minimum, min(cuts)-plan.short_kernel/2),
                                                       min(ray.position_px.maximum, max(cuts)+plan.short_kernel/2))))
    return end, tuple(first_rays), start_wall if plan.increasing else plan.source_shape[0]-start_wall


def single_aperture_output_authority(selected, query, edges, start, end, position, template):
    plan = selected.terminal
    identity = ObservationId(physical_fact_id("native-complete-aperture", plan.source_id, query.query_id,
                                            selected.donor_id, plan.inner_face.observation_id))
    end_role = plan.role
    start_role = BoundaryRole.END if end_role == BoundaryRole.START else BoundaryRole.START
    reference_trace = edges[selected.opening_id].reference_trace_px
    first_edge = measured_terminal_photo_edge(identity, start_role, start, reference_trace,
                                              polarity=1 if plan.increasing else -1)
    last_edge = measured_terminal_photo_edge(identity, end_role, tuple((float(ray.trace_px), ray.inner_face_px)
        for ray in end.photo_contacts), reference_trace, polarity=-1 if plan.increasing else 1)
    if first_edge is None or last_edge is None:
        return None
    aperture_width = (1 if plan.increasing else -1) * (last_edge.canonical_position_px-first_edge.canonical_position_px)
    if not template.frame_width_px.minimum <= aperture_width <= template.frame_width_px.maximum:
        return None
    required = FiniteInterval(min(position, last_edge.full_position_interval_px.minimum),
                               max(position, last_edge.full_position_interval_px.maximum))
    protection = TerminalStockProtection(plan.source_id, query.lane_id, query.query_id, query.boundary_axis,
        template.direction, plan.role, selected.donor_id, last_edge.observation_id, selected.original_exterior_id,
        required, terminal_exterior_px=position)
    return ((first_edge, last_edge) if start_role == BoundaryRole.START else (last_edge, first_edge)), protection


def reserve_single_aperture_contacts(work, selected, trace_count, facets):
    box = selected.scan_box
    area = box.height * box.width
    wall_area = (selected.divider_interval[1] - selected.divider_interval[0]) * box.width
    trace_bytes = 12 * selected.terminal.source_shape[0] * trace_count
    retained = 4096 + 12*wall_area + trace_bytes + 4*((area+7)//8)
    temporary = retained + 24*area + 80*wall_area
    return work.reserve(NativeCompartmentStage.STOCK_OPTICAL_BRIDGE,
        (32 + 16*facets)*area + (192 + 16*facets)*wall_area, temporary, retain=retained)


def measure_single_aperture(field, query, plans, edges, bands, raw, template, work):
    if len(plans) != 1 or field.source_rgb.dtype != np.uint16:
        return None
    selected, = plans
    plan = selected.terminal
    source = field.source_rgb if query.boundary_axis == BoundaryAxis.Y else field.source_rgb.transpose(1, 0, 2)
    reference = _read_stock(source, bands[selected.donor_id], edges, raw, query.trace_positions_px,
                            0, NativeCompartmentStage.BARRIER_REFERENCE, work)
    if reference is None:
        return None
    original_colors = {tuple(color) for core in reference.cores for color in core.transverse_median_rgb}
    if len(original_colors) != 1:
        return None
    stock_color, = original_colors
    first, past = plan.outer_read_interval
    rays = tuple(ray.trace_px for ray in plan.outer_face.rays)
    profiles = source[first:past, rays].transpose(1, 0, 2)
    measured_exterior = complete_terminal_exterior_read(plan, edges[plan.outer_face.observation_id],
        source, profiles, query.boundary_axis_scale_px_per_mm.maximum, work)
    if measured_exterior is None or measured_exterior.measured_front is None:
        return None
    scanner_color, position = measured_exterior.measured_front
    divisor = source[slice(*selected.divider_interval)]
    box = selected.scan_box
    traces = query.trace_positions_px
    if not reserve_single_aperture_contacts(work, selected, len(traces), len(reference.planes)):
        return None
    wall = scanner_stock_wall(query, source.shape[:2], selected.divider_interval, divisor, reference, scanner_color)
    if wall is None:
        return None
    view = source[box.top:box.bottom, box.left:box.right]
    stock = _dense_terminal_stock_color(view, np.asarray(reference.planes))
    background = np.all(view == scanner_color, axis=2)
    original_profiles = source[:, traces]
    attached = single_aperture_contact_read(selected, query, original_profiles[box.top:box.bottom], stock, background,
                                            wall, _original_face(edges[selected.opening_id], raw))
    if attached is None:
        return None
    end, first_rays, stop = attached
    prefix = source if plan.increasing else source[::-1]
    profiles = original_profiles if plan.increasing else original_profiles[::-1]
    outside = _measure_earlier_apertures(prefix, profiles, stop, query, earlier_source_faces(query, edges, raw, plan),
                                        scanner_color, stock_color, template, work)
    if outside is None or not earlier_aperture_cannot_be_complete(
            outside[2], source.shape[1], query.boundary_axis_scale_px_per_mm.maximum, template.frame_width_px):
        return None
    authority = single_aperture_output_authority(selected, query, edges, first_rays, end, position, template)
    if authority is None:
        return None
    return SingleApertureEvidence(selected, reference, measured_exterior, _saved_rgb(original_profiles),
        _saved_rgb(divisor), _pack(stock), _pack(background), end, stop, *outside, first_rays, *authority)
