"""Independent widths across the two complete photos away from a verified spare-film end."""

from dataclasses import dataclass

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import (
    NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
)
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_stripe_face import _steps, _same_line, signed_stripe_edge
from .native_stripe_width import _width
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class TerminalStockResponse:
    contacts: tuple[tuple[int, int, FiniteInterval], ...]
    peak_ids: tuple[ObservationId, ...]
    extent: FiniteInterval


@dataclass(frozen=True, slots=True)
class SeparatedWidthRead:
    runs: tuple[tuple[int, int], ...]
    first_ordinal: int
    contacts: tuple[tuple[tuple[int, int, FiniteInterval], ...], ...]
    positions: tuple[FiniteInterval, ...]
    evidence: NativeCompartmentWidthEvidence
    terminal: TerminalStockResponse | None = None

    def __post_init__(self):
        if (not 1 <= self.first_ordinal <= len(self.runs)-2
                or len(self.contacts) != 4 or len(self.positions) != 4
                or len(self.evidence.separator_material_ids) != 4
                or any(a.maximum >= b.minimum for a, b in zip(self.positions, self.positions[1:]))
                or any(not hit or any(not p.minimum <= s.minimum <= cut-.5 <= s.maximum <= p.maximum
                                       for _, cut, s in hit)
                       for p, hit in zip(self.positions, self.contacts, strict=True))):
            raise ValueError("measured widths require four distinct ordered native crossings")


def _signed_shoulder(row, stock, anchor, small, broad, reach):
    """Scene lies to the left. Never skip an intervening non-stock sample or a failed first shoulder."""
    for i in range(anchor, max(anchor-reach, broad+small), -1):
        if i >= len(row) or not stock[i]:
            break
        steps = _steps(row, i, small, broad)
        if len(steps) == 3:
            if not stock[i:i+broad].all():
                return None
            return i, steps
    return None


def _face(rows, mask, anchor, end, traces, step, small, broad, reach):
    joint, full, separated = [], [], []
    for row, ok, t in zip(rows, mask, traces, strict=True):
        if end:
            result = _signed_shoulder(row, ok, anchor, small, broad, reach)
        else:
            result = _signed_shoulder(row[::-1], ok[::-1], len(row)-anchor, small, broad, reach)
        if result is None:
            return (), ()
        i, steps = result
        cuts = list(steps.values())
        if not end:
            cuts = [(len(row)-b, len(row)-a) for a, b in cuts]
            i = len(row)-i
        photo = ok[i-broad:i] if end else ok[i:i+broad]
        if any(not photo[j:j+small].any() for j in range(len(photo)-small+1)):
            separated.append(t)
        for target, lower, upper in ((joint, max, min), (full, min, max)):
            low = lower(a for a, _ in cuts)*step-(step+1)*.5
            high = upper(b for _, b in cuts)*step+(step-1)*.5
            target.append((t, i*step, FiniteInterval(low, high)))
    if independent_spatial_support_count(traces, tuple(separated)) != SPATIAL_SUPPORT_REGION_COUNT:
        return (), ()
    return tuple(joint), tuple(full)


def _terminal_response(rows, mask, runs, high, traces, sampling, edges, raw, registered, used):
    # A cut need not be straight. Check the local polarity at every registered
    # peak without declaring the stripe and the fitted line to be one edge.
    _, step, small, broad, reach = sampling
    a, b = runs[-1 if high else 0]
    if b-a < small+broad:
        return None
    anchor = a+small if high else b-small
    joint, full = _face(rows, mask, anchor, high, traces, step, small, broad, reach)
    if not joint:
        return None
    spans = {t: span for t, _, span in joint}
    matches = []
    for edge in edges:
        if (len(edge.transition_ids) < len(traces)-SPEC.maximum_missing_lattice_steps
                or not signed_stripe_edge(edge, raw, registered, traces, -1 if high else 1)):
            continue
        peaks = tuple(raw[i] for i in edge.transition_ids)
        if all(spans[p.trace_coordinate_px].contains(p.canonical_coordinate_px) for p in peaks):
            matches.append((edge, peaks))
    if len(matches) != 1:
        return None
    edge, peaks = matches[0]
    if used.intersection(edge.transition_ids):
        return None
    spans = [s for _, _, s in full]
    spans.extend((edge.full_position_interval_px, edge.effective_full_position_interval_px))
    if edge.position_protection_interval_px is not None:
        spans.append(edge.position_protection_interval_px)
    for point in peaks:
        spans.extend((point.physical_position_interval_px, point.localization_interval_px))
    return TerminalStockResponse(full, edge.transition_ids,
        FiniteInterval(min(s.minimum for s in spans), max(s.maximum for s in spans)))


def measure_separated_width(rows, mask, walls, link, traces, sampling, edges, raw, registered, query, template,
                            work, scratch):
    if not link.probes or len(walls) < 2 or len(walls) != template.count-1:
        return None
    radius, step, small, broad, reach = sampling
    n, length = mask.shape
    size = len(edges) + sum(len(e.transition_ids) for e in edges)
    vertices = sum(len(e.physical_line_region.vertices) for e in edges if e.physical_line_region is not None)
    clips = 4*n*(vertices+(4*n+1)*len(edges))
    visits = (16384+64*n*length+4*(n*reach*512*small*broad+32*clips+128*size))
    keep = 16384+4096*n+512*len(walls)
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, visits, scratch+keep+128*n*length+1024*(size+vertices),
                        retain=keep):
        return None
    clear = mask & (rows > NATIVE_CODE).all(axis=2)
    common = clear.all(axis=0)
    runs = tuple((int(a), int(b)) for a, b in np.flatnonzero(np.diff(np.r_[False, common, False])).reshape(-1, 2)
                 if b-a >= small)
    if (len(runs) != template.count+1
            or any(not a*step <= w.plan.core_interval[0] < w.plan.core_interval[1] <= b*step
                   for (a, b), w in zip(runs[1:-1], walls, strict=True))):
        return None
    # The unused film end can have a splice, dirt, or a cut. The two independent
    # calibration photos always start from the other end, before looking at W.
    first = 0 if link.high else template.count-2
    contacts, identities, extents = [], [], []
    used = set()
    for index in range(4):
        end = bool(index % 2)
        a, b = runs[first+(index+1)//2]
        joint, full = _face(rows, mask, (a+b)//2, end, traces, step, small, broad, reach)
        if not joint:
            return None
        matches = [e for e in edges if e.physical_line_region is not None
                   and _same_line(e.physical_line_region, joint, radius)]
        if len(matches) != 1:
            return None
        edge, = matches
        if (not signed_stripe_edge(edge, raw, registered, traces, -1 if end else 1)
                or used.intersection(edge.transition_ids) or edge.observation_id in identities):
            return None
        # The native line is only corroboration. A fitted peak center outside
        # its optical shoulder must keep its full uncertainty. Never bind it anew.
        spans = {t: s for t, _, s in joint}
        bounds = [edge.effective_full_position_interval_px, edge.full_position_interval_px, *(s for _, _, s in full)]
        if edge.position_protection_interval_px is not None:
            bounds.append(edge.position_protection_interval_px)
        for identity in edge.transition_ids:
            p = raw[identity]
            span = spans[p.trace_coordinate_px]
            domain = p.physical_position_interval_px
            if (domain.maximum < span.minimum or domain.minimum > span.maximum
                    or not edge.full_position_interval_px.contains(p.canonical_coordinate_px)):
                return None
            bounds.append(p.localization_interval_px)
        # End and start at the internal divider must be the registered pair.
        if index == 2 and (identities[-1], edge.observation_id) not in walls[first].original_face_pairs:
            return None
        contacts.append(full)
        used.update(edge.transition_ids)
        identities.append(edge.observation_id)
        extents.append(FiniteInterval(min(s.minimum for s in bounds), max(s.maximum for s in bounds)))
    if any(a.maximum >= b.minimum for a, b in zip(extents, extents[1:])):
        return None
    ids = tuple(identities)
    # Only the two complete photos opposite the unused end are used. When they meet
    # the already verified wall, both reads must be of the same physical side.
    if len(walls) == 2 and (ids[-1] != link.before.edge_id if link.high else ids[0] != link.after.edge_id):
        return None
    pairs = _width(ids[:2], ids[2:], extents, query, template, work.source_id)
    if pairs is None:
        return None
    terminal = None
    if work.reserve(Stage.MATERIAL_FACE_WIDTH, 8192+n*reach*512*small*broad+256*size,
                    scratch+keep+128*n*length+1024*(size+vertices)+4096*n, retain=4096*n):
        terminal = _terminal_response(rows, mask, runs, link.high, traces, sampling, edges, raw, registered, used)
    return SeparatedWidthRead(tuple((a*step, b*step) for a, b in runs), first+1,
                              tuple(contacts), tuple(extents), pairs, terminal)
