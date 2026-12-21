"""Attach an existing broad edge to the photo-facing side of continuous end stock."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .measurement_model import MaterialBackgroundSide
from .model import (
    BoundaryEvidenceState, BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, independent_spatial_support_count, spatial_support_region_index,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .observation_types import BoundaryEdgeMeasurementBasis as Basis
from .physical_identity import physical_observation_id
from .template_model import SequenceBindingUse, SequenceRoleLineEvidence


@dataclass(frozen=True, slots=True)
class StockPhotoContact:
    observation_id: ObservationId
    scene_parent_id: ObservationId
    line: SequenceRoleLineEvidence
    canonical_position_px: float
    full_position_interval_px: FiniteInterval
    contact_extent_px: FiniteInterval
    reference_response_px: FiniteInterval
    trace_coordinates_px: tuple[int, ...]
    transition_ids: tuple[ObservationId, ...]
    correlated_edge_ids: tuple[ObservationId, ...]

    def __post_init__(self):
        span = self.full_position_interval_px
        if (not self.observation_id or not self.scene_parent_id or self.line.physical_line_region is None
                or self.line.sequence_connection_constraint is not None
                or self.line.physical_position_offset_px != FiniteInterval.exact(0.)
                or not span.contains(self.canonical_position_px)
                or not span.contains(self.reference_response_px.minimum)
                or not span.contains(self.reference_response_px.maximum)
                or not self.reference_response_px.contains(self.canonical_position_px)
                or not span.contains(self.contact_extent_px.minimum) or not span.contains(self.contact_extent_px.maximum)
                or len(set(self.transition_ids)) != len(self.transition_ids)
                or len(self.trace_coordinates_px) != len(self.transition_ids) or not self.transition_ids
                or tuple(sorted(set(self.trace_coordinates_px))) != self.trace_coordinates_px
                or tuple(sorted(set(self.correlated_edge_ids))) != self.correlated_edge_ids
                or self.line.observation_id in self.correlated_edge_ids):
            raise ValueError("an end contact requires the original broad peaks, line and full protection")

    def matches(self, binding):
        return (binding is not None and binding.use == SequenceBindingUse.PHASE_ANCHOR
                and binding.observation_id == binding.evidence_group_id == self.line.observation_id
                and binding.binding_group_id is None and not binding.correlated_binding_group_ids
                and binding.canonical_position_px == self.canonical_position_px
                and binding.line_evidence == self.line and binding.fit_position_interval_px == self.line.fit_position_interval_px
                and binding.full_position_interval_px == self.full_position_interval_px)


def _registered(edge, outer, query, measurements, raw, high):
    traces = query.trace_positions_px
    keys, observed = edge.transition_ids, edge.trace_coordinates_px
    if (edge.measurement_basis != Basis.BROAD_MATERIAL_TRACE
            or edge.qualified_anchor_roles != ((BoundaryRole.END if high else BoundaryRole.START),)
            or edge.sequence_connection_constraint is not None or edge.raw_evidence_group_id is not None
            or edge.fit_direction_interval_degrees is None or edge.full_direction_interval_degrees is None
            or not keys or len(set(keys)) != len(keys) or len(keys) != len(observed)
            or not set(observed) <= set(traces) or tuple(sorted(set(observed))) != observed
            or independent_spatial_support_count(traces, observed) != SPATIAL_SUPPORT_REGION_COUNT):
        return None
    origin = raw[outer.transition_ids[0]].query_id
    parents = [m for m in measurements if m.query.query_id == origin]
    if len(parents) != 1:
        return None
    parent, q = parents[0], parents[0].query
    if (not parent.coverage.complete or parent.state != EvidenceState.SUPPORTED
            or q.trace_positions_px != traces or q.lane_id != query.lane_id or q.boundary_axis != query.boundary_axis
            or q.boundary_axis_scale_px_per_mm != query.boundary_axis_scale_px_per_mm
            or q.trace_axis_scale_px_per_mm != query.trace_axis_scale_px_per_mm):
        return None
    wanted = set(keys)
    peaks = [p for p in parent.broad_material_transitions if p.transition_id in wanted]
    outer_keys = set(outer.transition_ids)
    direct = [p for p in parent.transitions if p.transition_id in outer_keys]
    if (len(peaks) != len(keys) or {p.transition_id for p in peaks} != wanted
            or len(direct) != len(outer_keys) or {p.transition_id for p in direct} != outer_keys
            or any(raw.get(p.transition_id) != p for p in (*peaks, *direct))):
        return None
    by_trace = {}
    for key, t in zip(keys, observed, strict=True):
        point = raw[key]
        region = edge.physical_line_region.project(t)
        span = point.physical_position_interval_px
        if (span is None or not span.contains(point.canonical_coordinate_px)
                or point.query_id != origin or not point.native_broad_luma or point.polarity != edge.polarity
                or point.background_side != (MaterialBackgroundSide.RIGHT if high else MaterialBackgroundSide.LEFT)
                or point.window_scales_mm != (SPEC.local_window_mm, SPEC.broad_material_window_mm)
                or point.trace_coordinate_px != t or point.trace_ordinal != traces.index(t)
                or point.spatial_region_index != spatial_support_region_index(traces, t)
                or not q.transition_ownership_intervals_px[point.trace_ordinal].contains(point.canonical_coordinate_px)
                or region.minimum < span.minimum-1e-7 or region.maximum > span.maximum+1e-7):
            return None
        by_trace[t] = point.canonical_coordinate_px
    return by_trace


def _signed(pixels, body, center, gap, size, hull, ceiling):
    # The stock median must come from a strict majority of this very
    # component. An isolated dark patch cannot stand in for the outer wall.
    first, past = center-gap-size, center+gap+size
    if first < 0 or past > len(pixels) or center-gap > len(body):
        return False
    stock = body[first:center-gap]
    if np.count_nonzero(stock)*2 <= stock.size:
        return False
    before = np.median(pixels[first:center-gap], axis=(0, 1))
    after = np.median(pixels[center+gap:past], axis=(0, 1))
    return (_distance(before, hull) == 0 and _distance(after, hull) > NATIVE_CODE
            and np.all(after < ceiling) and np.count_nonzero(after > before+NATIVE_CODE) >= 2
            and after.sum() > before.sum()+NATIVE_CODE)


def _scene_parent(rays, high, line, gap):
    for ray in rays:
        box = ray.cell
        border = box.bottom-.5 if high else box.top-.5
        bounds = (line.project(box.left-.5), line.project(box.right-.5))
        if all((border <= r.minimum <= r.maximum <= border+gap if high else
                border-gap <= r.minimum <= r.maximum <= border) for r in bounds):
            return ray
    return None


def _separate_response(peer, ray, high, length, traces, body, local, g, work, scratch):
    """A correlated fit can miss this contact. Never retire its phase or replace its protection."""
    line = peer.physical_line_region
    box = ray.cell
    for t in (box.left-.5, box.right-.5):
        span = line.project(t)
        margin = box.bottom-.5-span.maximum if high else span.minimum-(box.top-.5)
        if margin < g:
            return False
    # On at least one of its actual traces every possible center must
    # miss the strict stock majority. Missing data never demonstrates this.
    for t in peer.trace_coordinates_px:
        span = line.project(t)
        lo, hi = ((length-1-span.maximum, length-1-span.minimum) if high else (span.minimum, span.maximum))
        first, last = math.floor(lo)-g, math.ceil(hi)-g
        if first < local or last > len(body):
            continue
        cost = 128+(last-first+1)*16*local*(2*g+1)
        if not work.reserve(Stage.TERMINAL_STOCK_PHOTO, cost, scratch):
            return False
        i = t-traces[0]
        core = body[:, max(0, i-g):i+g+1]
        if all(2*np.count_nonzero(core[j-local:j]) < local*core.shape[1] for j in range(first, last+1)):
            return True
    return False


def _signed_rise(pixels, start, local, gap, hull, ceiling):
    # Bridge the actual stock exit to the broad response. No intervening
    # return to stock or scanner background is allowed on a measured trace.
    before = np.median(pixels[start-local:start], axis=(0, 1))
    if _distance(before, hull) != 0:
        return False
    for pos in range(start, start+local+1):
        tone = np.median(pixels[pos:pos+gap], axis=(0, 1))
        if (np.any(tone >= ceiling) or _distance(tone, hull) <= NATIVE_CODE
                or np.count_nonzero(tone > before+NATIVE_CODE) < 2 or tone.sum() <= before.sum()+NATIVE_CODE):
            return False
    return True


def measure_photo_contact(face, pixels, length, barrier, query, measurements, edges, raw, rays,
                          hull, rails, kernels, work, live_bytes):
    """Only a measured inner face can qualify, with the entire original uncertainty intact."""
    from scipy.ndimage import maximum_filter1d, minimum_filter1d

    if not measurements:
        return None
    local, broad, g = kernels
    high = face.high
    traces = query.trace_positions_px
    columns = pixels.shape[1]
    count = len(traces)
    size = sum(1+len(e.transition_ids)+(0 if e.physical_line_region is None
               else len(e.physical_line_region.vertices)) for e in edges.values())
    points = sum(1+len(m.transitions)+len(m.broad_material_transitions) for m in measurements)
    keep = 4096+256*(count+len(edges))
    scratch = live_bytes+keep+256*(size+columns+count)
    if not work.reserve(Stage.TERMINAL_STOCK_PHOTO, 8192+128*(size+count)*(1+count)+32*points,
                        scratch, retain=keep):
        return None

    _, _, inner, body = barrier
    offset = length-1 if high else 0

    def depth(x):
        return offset-x if high else x

    # Resolve the line identity on the full lattice before testing the
    # measurement basis or the presence of any particular outer authority.
    matches = []
    for edge in edges.values():
        if (edge.polarity != (-1 if high else 1) or edge.evidence_state != BoundaryEvidenceState.SUPPORT
                or edge.physical_line_region is None):
            continue
        for t in traces:
            projected = edge.physical_line_region.project(t)
            lo, hi = sorted((depth(projected.minimum), depth(projected.maximum)))
            cut = inner[t-traces[0]]-.5
            if hi < cut or lo > cut+local:
                break
        else:
            matches.append(edge)
    incident = [(e, ray) for e in matches
                if (ray := _scene_parent(rays, high, e.physical_line_region, g)) is not None]
    if len(incident) != 1:
        return None
    (edge, ray), = incident
    keys = set(edge.transition_ids)
    family = {e.observation_id for e in matches}
    if (edges.get(edge.observation_id) is not edge or any(not keys.isdisjoint(e.transition_ids)
            for e in edges.values() if e.observation_id not in family)):
        return None
    peaks = _registered(edge, edges[face.edge_id], query, measurements, raw, high)
    line = edge.physical_line_region
    parent = ray.scene_parent_id
    if not peaks:
        return None
    for peer in matches:
        if peer is edge:
            continue
        if not work.reserve(Stage.TERMINAL_STOCK_PHOTO, 32*points, scratch):
            return None
        shared = tuple(raw[key].trace_coordinate_px for key in peer.transition_ids if key in keys)
        if (independent_spatial_support_count(traces, shared) != SPATIAL_SUPPORT_REGION_COUNT
                or not _registered(peer, edges[face.edge_id], query, measurements, raw, high)
                or not _separate_response(peer, ray, high, length, traces, body, local, g, work, scratch)):
            return None

    # Every column's contact and the complete trace search band stay
    # inside the original projection used for the nominal Grid.
    extent = FiniteInterval(*sorted((depth(float(inner.min())-.5-g), depth(float(inner.max())-.5+local))))
    full = edge.effective_full_position_interval_px
    if not full.contains(extent.minimum) or not full.contains(extent.maximum):
        return None
    # Measure the physical response at the actual coordinate origin. Cover
    # the entire full interval, even if a center has no registered peak.
    ref = int(line.reference_trace_px)-traces[0]
    if ref+traces[0] != line.reference_trace_px or not g <= ref < columns-g:
        return None
    first, last = sorted((depth(full.minimum), depth(full.maximum)))
    centers = range(math.floor(first), math.ceil(last)+1)
    if (centers.start < g+broad or centers.stop-1+g+broad > len(pixels)
            or centers.stop-1-g > len(body)):
        return None
    checks = []
    for t in traces:
        i = t-traces[0]
        start = int(inner[i])
        projected = line.project(t)
        lo, hi = sorted((depth(projected.minimum), depth(projected.maximum)))
        peak = None if t not in peaks else depth(peaks[t])
        if (not start-.5 <= lo <= hi <= start-.5+local
                or peak is not None and not start-.5 <= peak <= start-.5+local):
            return None
        checks.append((i, start, range(math.floor(lo), math.ceil(hi)+1),
                       () if peak is None else range(math.floor(peak), math.ceil(peak)+1)))

    pixels_checked = (2*g+1)*sum(2*((local+broad)*len(joint)+broad*len(raw_peak))
                        +local+(local+1)*g for _, _, joint, raw_peak in checks)
    reads = sum(4*len(joint)+2*len(raw_peak)+local+2 for _, _, joint, raw_peak in checks)
    pixels_checked += (2*g+1)*2*(local+broad)*len(centers)
    reads += 4*len(centers)
    box = ray.cell
    visits = (8192+128*pixels_checked+(256+32*len(hull))*reads+(2048+128*len(hull))*box.width*box.height
              +128*columns*(1+len(line.vertices)))
    if not work.reserve(Stage.TERMINAL_STOCK_PHOTO, visits, scratch+256*(broad*(2*g+1)+len(hull))
                        +(1024+32*len(hull))*box.width*box.height):
        return None

    from .native_guarded_divider_scenes import _scene_structure

    a, b = (length-box.bottom, length-box.top) if high else (box.top, box.bottom)
    scene = pixels[a:b, box.left-traces[0]:box.right-traces[0]]
    if (np.any(scene >= rails[2]) or np.min(_distance(scene, hull)) <= NATIVE_CODE
            or not _scene_structure(scene, np.median(scene, axis=(0, 1)), hull)):
        return None

    patch, solid = pixels[:, ref-g:ref+g+1], body[:, ref-g:ref+g+1]
    first_hit = last_hit = None
    for center in centers:
        if (_signed(patch, solid, center, g, local, hull, rails[2])
                and _signed(patch, solid, center, g, broad, hull, rails[3])):
            if first_hit is None:
                first_hit = center
            elif center != last_hit+1:
                return None
            last_hit = center
    if first_hit is None or first_hit == centers.start or last_hit == centers.stop-1:
        return None
    response = FiniteInterval(*sorted((depth(first_hit-.5), depth(last_hit+.5))))
    joint = line.project(line.reference_trace_px)
    if not all(response.contains(x) for x in (joint.minimum, joint.maximum, edge.canonical_position_px,
            edge.fit_position_interval_px.minimum, edge.fit_position_interval_px.maximum, depth(float(inner[ref])-.5))):
        return None

    # In each transverse footprint the stock exit must be inside the
    # local kernel on the outside and precede the sampled photo kernel.
    lower = maximum_filter1d(inner, 2*g+1, mode="nearest")-.5-g
    upper = minimum_filter1d(inner, 2*g+1, mode="nearest")-.5+local
    x = np.arange(columns)+traces[0]-line.reference_trace_px
    for y, slope in line.vertices:
        values = depth(y+slope*x)
        if np.any(values < lower) or np.any(values > upper):
            return None

    for i, start, joint, raw_peak in checks:
        columns_at_trace = slice(max(0, i-g), i+g+1)
        patch = pixels[:, columns_at_trace]
        solid = body[:, columns_at_trace]
        if not _signed_rise(patch, start, local, g, hull, rails[2]):
            return None
        for center in joint:
            if not (_signed(patch, solid, center, g, local, hull, rails[2])
                    and _signed(patch, solid, center, g, broad, hull, rails[3])):
                return None
        if not all(_signed(patch, solid, center, g, broad, hull, rails[3]) for center in raw_peak):
            return None

    original = SequenceRoleLineEvidence(edge.observation_id, edge.reference_trace_px, edge.fit_position_interval_px,
                                        edge.fit_direction_interval_degrees, line)
    identity = physical_observation_id("stock-photo-contact", face.edge_id, edge.observation_id, parent)
    return StockPhotoContact(identity, parent, original, edge.canonical_position_px, full, extent, response,
                             edge.trace_coordinates_px, edge.transition_ids, tuple(sorted(family-{edge.observation_id})))


def _end_contact(fact, fit, faces, phase_input, variants):
    from .template_direct_role_authority import DirectRoleAuthorityBasis

    if (phase_input is None or fact.state != EvidenceState.SUPPORTED
            or fact.bases != (DirectRoleAuthorityBasis.OUTER_MATERIAL_BOUNDARY,)
            or fact.width_excluded_material_conflict_ids or fact.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
            or len(fact.supporting_outer_material_observation_ids) != 1):
        return None
    high = fact.role_index != 0
    face = next((f for f in faces if f.high == high), None)
    contact = None if face is None else face.photo_contact
    if (contact is None or contact.line.observation_id != fact.observation_id
            or not contact.matches(fit.role_bindings[fact.role_index])
            or any(f.template.direction != fit.template.direction or f.template.count != fit.template.count
                   or not contact.matches(f.role_bindings[fact.role_index]) for f in variants)
            or fact.trace_coordinates_px != contact.trace_coordinates_px):
        return None
    if not any(o.observation_id == fact.supporting_outer_material_observation_ids[0]
               and o.evidence_group_id == fact.evidence_group_id and o.role == fact.role
               and o.boundary_edge_observation_id == fact.observation_id and o.exterior_edge_observation_id == face.edge_id
               and o.exterior_edge_has_intrinsic_authority and o.state == EvidenceState.SUPPORTED
               for o in phase_input.outer_material_boundaries):
        return None
    if not any(e.observation_id == fact.observation_id and e.transition_ids == contact.transition_ids
               and e.measurement_basis == Basis.BROAD_MATERIAL_TRACE
               and e.physical_line_region == contact.line.physical_line_region and e.sequence_connection_constraint is None
               and e.effective_full_position_interval_px == contact.full_position_interval_px
               for e in phase_input.observations):
        return None
    return contact


def grid_contact_scan_bound(fit, phase_input, variants, faces):
    # At most two terminal roles. Comparing the original line in every
    # binding also visits all its vertices, even if all positions agree.
    units = sum(len(c.trace_coordinates_px)+len(c.line.physical_line_region.vertices)
                for f in faces if (c := f.photo_contact) is not None)
    return 256+64*(len(fit.role_bindings)+len(phase_input.observations)
                   +len(phase_input.outer_material_boundaries)+len(variants)+units*(2+len(variants)))


def grid_end_contacts(phase, phase_input, variants):
    """Verify existing anchors only. No new W, local role, or topology evidence."""
    fit = phase.best
    direct = phase.direct_role_binding_authority
    domain = phase_input.source_domain
    roles = None if domain is None else domain.native_ordinal_roles
    nominal = fit.calibrated_nominal_grid_fit_state
    if (roles is None or not roles.stock_end_faces or direct is None or not variants
            or nominal is None or fit.template.direction != 1
            or fit.template.direction != roles.direction or fit.template.count != len(roles.compartments)):
        return ()
    anchors = dict(zip(nominal.phase_anchor_role_indices, nominal.phase_anchor_observation_ids, strict=True))
    return tuple((fact.role_index, contact.line.observation_id, contact.reference_response_px) for fact in direct.facts
                 if fact.role_index in (0, len(fit.role_bindings)-1)
                 and anchors.get(fact.role_index) == fact.observation_id
                 and (contact := _end_contact(fact, fit, roles.stock_end_faces, phase_input, variants)) is not None)
