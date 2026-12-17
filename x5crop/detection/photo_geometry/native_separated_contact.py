"""Check the first clear image strip next to a measured terminal stock wall."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import (
    BoundaryEvidenceState, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_guarded_scene_rays import GuardedSceneRay
from .native_paired_partition_texture import _separated_texture
from .native_separated_run import TerminalTextureRun
from .native_stock_partition import _stock_trace_sampling
from .native_stripe_face import _contacts, _joint_contacts, _same_line, registered_stripe_points
from .observation_types import BoundaryEdgeMeasurementBasis as Basis


@dataclass(frozen=True, slots=True)
class SeparatedContact:
    edge_id: ObservationId
    contacts: tuple[tuple[int, int, FiniteInterval], ...]


@dataclass(frozen=True, slots=True)
class TerminalSceneLink:
    high: bool
    before: SeparatedContact
    after: SeparatedContact
    anchors: tuple[GuardedSceneRay, ...]
    original_strips: tuple[str, ...]
    probes: tuple[GuardedSceneRay, ...] = ()
    continuation: TerminalTextureRun | None = None

    def __post_init__(self):
        regions = tuple(range(SPATIAL_SUPPORT_REGION_COUNT))
        if self.continuation is not None and (not self.probes or not self.anchors
                or self.continuation.ray.ordinal != self.anchors[0].ordinal):
            raise ValueError("a terminal continuation needs independent links for the same photo")
        if (self.before.edge_id == self.after.edge_id or not self.before.contacts
                or len(self.before.contacts) != len(self.after.contacts)
                or any(a != b or low.maximum >= high.minimum for (a, _, low), (b, _, high)
                       in zip(self.before.contacts, self.after.contacts, strict=True))
                or tuple(r.region for r in self.anchors) != regions or len(self.original_strips) != len(regions)
                or len({r.scene_parent_id for r in self.anchors}) != len(regions)
                or len({r.ordinal for r in self.anchors}) != 1
                or any(not r.separate_from_stock for r in self.anchors)
                or self.probes and (len(self.probes) != len(regions) or any(
                    not p.separate_from_stock or (p.trace, p.region, p.scene_parent_id, p.ordinal) != (
                        r.trace, r.region, r.scene_parent_id, r.ordinal)
                    for p, r in zip(self.probes, self.anchors, strict=True)))):
            raise ValueError("terminal scene strips need two measured contacts and three independent anchors")


@dataclass(slots=True)
class _StockSlice:
    first: int
    material: np.ndarray
    original_rgb_hex: str

    def verify_overlap(self, encoded, first, left, width):
        height, transverse = self.material.shape
        if (len(self.original_rgb_hex) != 12*height*transverse or first > self.first
                or not 0 <= left < left+width <= transverse):
            raise ValueError("terminal crossing lost its registered RGB wall")
        for y in range(height):
            a = 12*(y*transverse+left)
            b = 12*width*(self.first-first+y)
            if self.original_rgb_hex[a:a+12*width] != encoded[b:b+12*width]:
                raise ValueError("terminal crossing disagrees with original wall pixels")


def _registered_contact(hits, edges, raw, query, radius, polarity, complete, registered):
    if len(hits) != 3:
        return None
    joint = tuple(_joint_contacts(hits, (0, 1, 2)))
    traces = query.trace_positions_px
    if tuple(t for t, _, _ in joint) != traces:
        return None
    # A second compatible line is a real ambiguity, even with another polarity or role label.
    matches = [e for e in edges if e.physical_line_region is not None
               and _same_line(e.physical_line_region, joint, radius)]
    if len(matches) != 1:
        return None
    edge = matches[0]
    if (edge.polarity != polarity or edge.measurement_basis != Basis.DIRECT_TRACE
            or edge.evidence_state != BoundaryEvidenceState.SUPPORT or edge.raw_evidence_group_id is not None
            or edge.added_regional_tone_role is not None or edge.native_broad_supports
            or edge.native_terminal_interface_id is not None
            or edge.sequence_connection_constraint is not None or edge.aggregate_support_id is not None
            or complete and edge.trace_coordinates_px != traces
            or independent_spatial_support_count(traces, edge.trace_coordinates_px) != SPATIAL_SUPPORT_REGION_COUNT
            or len(edge.trace_coordinates_px) != len(edge.transition_ids)):
        return None
    if len({raw[i].query_id for i in edge.transition_ids if i in raw}) != 1:
        return None
    by_trace = {t: span for t, _, span in joint}
    for t, identity in zip(edge.trace_coordinates_px, edge.transition_ids, strict=True):
        p = raw.get(identity)
        if (p is None or registered.get(identity) != p or p.transition_id != identity or p.trace_coordinate_px != t
                or p.polarity != polarity or p.gradient_z < SPEC.gradient_z_minimum
                or p.tone_z < SPEC.tone_or_texture_z_minimum or polarity*(p.right_tone_mean-p.left_tone_mean) <= 1
                or t not in by_trace or not by_trace[t].contains(p.canonical_coordinate_px)):
            return None
    return SeparatedContact(edge.observation_id, joint), edge


def _probe_start(face, edge, raw, high, gap):
    # This only locates an additional original read. Its full RGB path, including the uncertain
    # transition shoulder, must pass independently. No role or peak interval is narrowed.
    spans = [edge.full_position_interval_px, *(s for _, _, s in face.contacts),
             *(raw[i].localization_interval_px for i in edge.transition_ids)]
    if edge.position_protection_interval_px is not None:
        spans.append(edge.position_protection_interval_px)
    if high:
        return math.ceil(max(s.maximum for s in spans)+.5)+gap
    return math.floor(min(s.minimum for s in spans)+.5)-gap


def _anchors(group, used, start, high, depth, width, traces, read, memory):
    # Work from the measured wall. A failed or repeated parent cannot be a third independent scene.
    found = {}
    ordered = []
    for row in group:
        _, trace, parent, cell, region = row
        distance = cell.top-start if high else start-cell.bottom
        if parent not in used and depth <= distance <= width.minimum*.5 and traces[0] <= trace <= traces[-1]:
            ordered.append((distance, row))
    ordered.sort(key=lambda item: item[0])
    for at in range(0, len(ordered), len(traces)):
        batch = [r for _, r in ordered[at:at+len(traces)] if r[4] not in found]
        if not batch:
            continue
        rays = read(batch, memory)
        if rays is None:
            return ()
        for r in rays:
            found.setdefault(r.region, r)
        if len(found) == SPATIAL_SUPPORT_REGION_COUNT:
            if len({r.scene_parent_id for r in found.values()}) != len(found):
                return ()
            return tuple(found[i] for i in range(len(found)))
    return ()


def _same_exit(rows, traces, wall, face, line, planes, high, offset, stop, step, small, broad, reach, radius):
    inside = _distance(rows, planes) == 0
    hits = _contacts(rows, inside, traces, offset, wall, step, small, broad, not high, reach)
    if len(hits) != 3:
        return False
    joint = tuple(_joint_contacts(hits, (0, 1, 2)))
    if len(joint) != len(traces) or not _same_line(line, face.contacts+joint, radius):
        return False
    for ok, (_, cut, _) in zip(inside, joint, strict=True):
        lo, hi = (cut, stop) if high else (stop, cut)
        if lo >= hi or ok[lo//step-offset:math.ceil(hi/step)-offset].any():
            return False
    return True


def _connect(source, shape, high, faces, start, anchors, colors, short, long, work, memory, saved,
             *, wall, line, small, broad, reach, radius):
    planes, stock_limit, scanner = colors
    # Read through the original wall on the three new traces. Their local
    # crossings must share a single line with the full original measurement.
    padding = (small+broad+2)*short
    low, past = (((wall.first//short-1)*short, math.ceil((start+padding)/short)*short) if high else
                 ((start-padding)//short*short, (math.ceil((wall.first+len(wall.material))/short)+1)*short))
    if not 0 <= low < start < past <= shape[0] or long < 1 or long > padding:
        return None
    bounds = []
    for r in anchors:
        if (not r.cell.left <= r.trace-short <= r.trace+short < r.cell.right
                or (r.cell.top < past if high else r.cell.bottom > low)):
            return None
        bounds.append((low, r.cell.top) if high else (r.cell.bottom, past))
    if any(stop-first < long for first, stop in bounds):
        return None
    sites = sum(stop-first for first, stop in bounds)*(2*short+1)
    facets = sum(map(len, planes))
    keep = 8192+12*sites+256*long*len(anchors)
    length = max(stop-first for first, stop in bounds)
    n = len(anchors)+len(faces[int(high)].contacts)
    cost = (8192+(512+32*facets)*sites+(256+96*facets+64*long)*sum(stop-first for first, stop in bounds)
            + 512*n*small*broad+128*n*(len(line.vertices)+4*n+1))
    scratch = memory+keep+4096*facets+(512+32*facets+32*long)*length*(2*short+1)
    if not work.reserve(Stage.INTERIOR_SCENE_READ, cost, scratch, retain=keep):
        return None
    if source is None and saved is None:
        raise ValueError("terminal link lost its original RGB strips")
    probes, encoded, rows = [], [], []
    for i, (r, (first, stop)) in enumerate(zip(anchors, bounds, strict=True)):
        t = r.trace
        if source is None:
            raw = saved.original_strips[i]
            strip = _read_rgb(raw, (stop-first, 2*short+1))
        else:
            strip = source[first:stop, t-short:t+short+1]
            raw = _rgb_bytes(strip)
        encoded.append(raw)
        wall.verify_overlap(raw, first, t-short, 2*short+1)
        rows.append(np.median(strip[low-first:past-first].reshape(-1, short*(2*short+1), 3), axis=1))
        if high:
            strip, first = strip[start-first:], start
        else:
            strip, stop = strip[:start-first], start
        # Require a continuous full ribbon, not a line joining two isolated positive measurements.
        probe = strip[:long] if high else strip[-long:]
        if (not np.all(strip < scanner) or not np.all(np.any(strip > stock_limit, axis=2))
                or any(np.any(np.ptp(np.median(probe, axis=i), axis=0) <= NATIVE_CODE) for i in (0, 1))
                or not _separated_texture(strip, strip[:, short], planes, scanner, short, long)):
            continue
        box = Box(t-short, first if high else stop-long, t+short+1, first+long if high else stop)
        probes.append(GuardedSceneRay(r.ordinal, t, r.scene_parent_id, box, r.region,
                                      _rgb_bytes(probe[:, short]), True))
    verified = len(probes) == len(anchors) and _same_exit(np.stack(rows), tuple(r.trace for r in anchors),
        wall, faces[int(high)], line, planes[0], high, low//short, start, short, small, broad, reach, radius)
    return TerminalSceneLink(high, *faces, anchors, tuple(encoded), tuple(probes) if verified else ())


def measure_terminal_links(source, shape, query, uniform, groups, used, colors, read, work, scratch, saved,
                           *, template, edges, raw, stock, stripe_medians, masks, walls, measurements):
    sampling = _stock_trace_sampling(query, shape)
    traces = query.trace_positions_px
    if sampling is None or len(masks)+1 != len(groups):
        return ()
    radius, step, length = sampling
    n = len(traces)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    small = math.ceil(SPEC.local_window_px(scale)/step)
    depth = SPEC.broad_material_window_px(scale)
    broad = math.ceil(depth/step)
    reach = math.ceil(template.gap_prior_px.maximum/step)
    if (len(stripe_medians) != 24*n*length or any(a+2*radius >= b for a, b in zip(traces, traces[1:]))
            or not 0 < small < broad or not reach):
        return ()
    sides = tuple(end.high for end in uniform)
    if not sides:
        return ()
    # Pay for the original stripe replay, both faces, and clipping against every registered edge.
    original = sum(n+len(m.transitions) for m in measurements)
    count = len(edges)
    size = count + sum(len(e.transition_ids) for e in edges)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    clips = 4*n*(vertices+(4*n+1)*count)
    facets = len(stock.planes)
    plans = len(groups[0])+len(groups[-1])
    keep = 8192+4096*n*len(sides)
    visits = (8192+64*original+(64+16*facets)*n*length+256*plans*(1+plans.bit_length())
              + 2*len(sides)*(n*(32*length+512*small*broad)+32*clips+128*size))
    memory = scratch+keep+256*original+128*n*length+32*facets*length+1024*(size+vertices+plans+n)
    if not work.reserve(Stage.MATERIAL_FACE_SAMPLE, visits, memory, retain=keep):
        return ()
    rows = np.frombuffer(bytes.fromhex(stripe_medians), dtype="<u4").reshape(n, length, 3)*.5
    hull = np.asarray(stock.planes)
    inside = np.stack([_distance(row, hull) == 0 for row in rows])

    registered = registered_stripe_points(query, measurements)
    result = []
    for high in sides:
        index = -1 if high else 0
        wall = _StockSlice(*masks[index], walls[index].original_rgb_hex)
        contacts = []
        for before in (True, False):
            hits = _contacts(rows, inside, traces, 0, wall, step, small, broad, before, reach)
            item = _registered_contact(hits, edges, raw, query, radius, -1 if before else 1, before != high, registered)
            if item is None:
                break
            contacts.append(item)
        if len(contacts) != 2 or len({raw[i].query_id for _, e in contacts for i in e.transition_ids}) != 1:
            continue
        faces = tuple(f for f, _ in contacts)
        if any(a.maximum >= b.minimum for (_, _, a), (_, _, b) in zip(
                faces[0].contacts, faces[1].contacts, strict=True)):
            continue
        start = _probe_start(*contacts[int(high)], raw, high, step)
        if not 0 < start < shape[0]:
            continue
        physical = [raw[i].physical_position_interval_px for i in contacts[int(high)][1].transition_ids]
        past = (math.ceil(max(p.maximum for p in physical)+.5)+step-start if high else
                start-math.floor(min(p.minimum for p in physical)+.5)+step)
        anchors = _anchors(groups[index], used, start, high, max(past, depth), template.frame_width_px, traces,
                           read, memory)
        if not anchors:
            continue
        replay = next((r for r in saved if r.high == high), None)
        link = _connect(source, shape, high, faces, start, anchors, colors, step, SPEC.local_window_px(scale)//2,
                        work, memory, replay, wall=wall, line=contacts[int(high)][1].physical_line_region,
                        small=small, broad=broad, reach=reach, radius=radius)
        if link is not None:
            result.append(link)
            used.update(r.scene_parent_id for r in anchors)
    return tuple(result)
