"""Bind an existing partial edge to one side of a directly observed stock wall."""

from dataclasses import dataclass

from ...domain import FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC,
    SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_stripe_face import _same_line, _supports_registered_edge, registered_stripe_points
from .native_transverse_contact import TransverseContact
from .observation_types import SeparatorMaterialPolarity


def opposite_role(role):
    return role + 1 if role % 2 else role - 1


@dataclass(frozen=True, slots=True)
class StripFaceBinding:
    role_index: int
    observation_id: ObservationId
    edge_id: ObservationId
    partner_id: ObservationId
    partner_contact_id: ObservationId
    band_id: ObservationId
    contact: TransverseContact
    rising_channels: tuple[int, ...]
    additional_peaks: tuple[tuple[int, ObservationId], ...]

    def __post_init__(self):
        traces = tuple(t for t, _ in self.additional_peaks)
        ids = tuple(i for _, i in self.additional_peaks)
        if (self.role_index < 1 or len(self.rising_channels) < 2
                or tuple(sorted(set(self.rising_channels))) != self.rising_channels
                or not set(self.rising_channels) <= {0, 1, 2}
                or len(traces) < 2 or tuple(sorted(set(traces))) != traces
                or not set(traces) <= set(self.contact.three_channel_traces)
                or len(set(ids)) != len(ids) or self.edge_id == self.partner_id
                or not all((*ids, self.edge_id, self.partner_id, self.observation_id,
                            self.partner_contact_id, self.band_id))):
            raise ValueError("strip binding lost its independent signed rays or divider identity")


def prepare_strip_bindings(work, query, measurements, edges, bands, spectra, bins, sites, walls, scratch):
    """Pay for both color tests, both line joins and every competing raw peak."""
    if not spectra or len(spectra) != 2 or not bands:
        return None
    n = len(query.trace_positions_px)
    if not work.reserve(Stage.MATERIAL_FACE_PLAN, 4096+128*(len(edges)+len(measurements)), scratch+8192):
        return None
    original = sum(n+len(m.transitions) for m in measurements)
    size = 1+len(bands)+len(edges)+sum(len(e.transition_ids) for e in edges)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    clips = 4*n*(vertices+(4*n+1)*len(edges))+12*n*(vertices+12*n+1)
    facets = sum(map(len, spectra))
    keep = 8192+walls*(4096+2048*n)
    visits = (16384+64*sites+bins*(1024+48*facets)+128*original
              +walls*(8192*n*n+128*(size+original)+64*clips))
    peak = scratch+keep+128*bins*(8+facets)+1024*(size+vertices+n)+256*original
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, visits, peak, retain=keep):
        return None
    return registered_stripe_points(query, measurements)


def _edge(contact, polarity, traces, edges, radius):
    joint = tuple((t, sites[0], span) for t, sites, span in zip(
        traces, contact.sites, contact.trace_intervals, strict=True))
    # Check *all* observed lines before looking at which one lacks authority.
    candidates = [e for e in edges if e.polarity == polarity and e.physical_line_region is not None
                  and _same_line(e.physical_line_region, joint, radius)]
    return (candidates[0] if len(candidates) == 1 else None), joint


def _additional_peaks(edge, contact, query, registered, half_kernel, radius):
    """The first contact must identify exactly one sharp peak on every contributing ray."""
    traces = query.trace_positions_px
    old = dict(zip(edge.trace_coordinates_px, edge.transition_ids, strict=True))
    if len(old) != len(edge.transition_ids) or not set(old) <= set(traces):
        return ()
    windows = {t: FiniteInterval(s[0]-.5-half_kernel, s[-1]-.5+half_kernel)
               for t, s in zip(traces, contact.sites, strict=True)}
    query_id = registered[edge.transition_ids[0]].query_id
    peaks = {}
    for key, point in registered.items():
        t = point.trace_coordinate_px
        interval = windows.get(t)
        if interval is None:
            continue
        local = point.localization_interval_px
        if local.maximum < interval.minimum or local.minimum > interval.maximum:
            continue
        if (t in peaks or point.transition_id != key or point.query_id != query_id or point.polarity != edge.polarity
                or point.gradient_z < SPEC.gradient_z_minimum or point.tone_z < SPEC.tone_or_texture_z_minimum
                or edge.polarity*(point.right_tone_mean-point.left_tone_mean) <= 1
                or not interval.contains(point.canonical_coordinate_px)):
            return ()
        peaks[t] = point
    if any(t not in peaks or peaks[t].transition_id != key for t, key in old.items()):
        return ()
    # All raw intervals must admit one physical line in the registered
    # family. The half-kernel window only checks localization, never shortens
    # the physical uncertainty used for protection.
    joint = []
    for t, span in zip(traces, contact.trace_intervals, strict=True):
        joint.extend(((t-radius, None, span), (t+radius, None, span)))
        if t in peaks:
            joint.append((t, None, peaks[t].physical_position_interval_px))
    if not _same_line(edge.physical_line_region, joint, 0):
        return ()
    regions = {spatial_support_region_index(traces, t) for t in old}
    missing = set(range(SPATIAL_SUPPORT_REGION_COUNT))-regions
    if len(missing) != 1:
        return ()
    extra = tuple((t, peaks[t].transition_id) for t in traces if t in peaks
                  and spatial_support_region_index(traces, t) in missing)
    if len(extra) < 2 or not all(t in contact.three_channel_traces for t, _ in extra):
        return ()
    return extra


def bind_strip_face(query, role, contact, channels, partner, edges, bands, raw, registered, radius):
    traces = query.trace_positions_px
    end = bool(role % 2)
    sign = -1 if end else 1
    if partner.role_index != opposite_role(role):
        return None
    left, right = (contact, partner.contact) if end else (partner.contact, contact)
    if any(max(a) >= min(b) for a, b in zip(left.sites, right.sites, strict=True)):
        return None
    edge, joint = _edge(contact, sign, traces, edges, radius)
    other, opposite = _edge(partner.contact, -sign, traces, edges, radius)
    if (edge is None or other is None
            or not _supports_registered_edge(edge, joint, raw, query, registered,
                                             BoundaryRole.END if end else BoundaryRole.START, True)
            or not _supports_registered_edge(other, opposite, raw, query, registered,
                                             BoundaryRole.START if end else BoundaryRole.END, False)):
        return None
    pair = (edge.observation_id, other.observation_id) if end else (other.observation_id, edge.observation_id)
    matches = [b for b in bands if b.left_edge_observation_id in pair or b.right_edge_observation_id in pair]
    if len(matches) != 1:
        return None
    band = matches[0]
    if (band.evidence_state != BoundaryEvidenceState.SUPPORT or band.material_polarity != SeparatorMaterialPolarity.DARK
            or (band.left_edge_observation_id, band.right_edge_observation_id) != pair
            or band.gap_interval_px.minimum <= 0):
        return None
    half = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    extra = _additional_peaks(edge, contact, query, registered, half, radius)
    if not extra:
        return None
    new_ids = {identity for _, identity in extra}
    if any(new_ids.intersection(item.transition_ids) for item in edges):
        return None
    identity = ObservationId(f"{query.query_id}:strip-face:{role}")
    return StripFaceBinding(role, identity, edge.observation_id, other.observation_id,
                            partner.contact_id, band.observation_id, contact, channels, extra)
