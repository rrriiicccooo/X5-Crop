"""Local scanner limits derived from the complete, already paid column reads."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from ...formats import OUTPUT_PROTECTION_SPEC
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage


@dataclass(frozen=True, slots=True)
class ScanSection:
    first: int
    past: int
    clearance: int
    material: FiniteInterval
    scanner_center_sum: FiniteInterval | None = None

    def __post_init__(self):
        if (any(type(x) is not int for x in (self.first, self.past, self.clearance))
                or self.first < 0 or self.first >= self.past or self.clearance <= 0
                or self.material.width <= 0):
            raise ValueError("invalid local scanner section")

    def covers(self, span, length):
        a, b = _columns(span, length, span.width, self.clearance)
        return self.first <= a < b <= self.past


def _columns(span, length, width, clearance):
    # All windows up to width that can contain this physical interval,
    # including both cells touching an exact half-pixel boundary.
    low = min(span.minimum, span.maximum-width)
    high = max(span.maximum, span.minimum+width)
    return (max(0, math.ceil(low-.5)-clearance), min(length, math.floor(high+.5)+1+clearance))


def section_storage(length, n):
    # The compact per-slot witness ranges, member bounds, local peak union
    # and the final window replay share this reservation until delivery.
    return 65536 + 64*length + 4096*n


def _terminal_centers(top, bottom, depths, normal, gap, template, end, reach):
    """Use the orthogonal scan to distinguish a partial tip from a lost rail."""
    if len(end) != normal or template.frame_height_px is None:
        return None
    paired = (top < depths[0]) & (bottom < depths[1])
    cut = int(paired.argmax())
    if (not 0 < cut <= reach-gap or not paired[cut:].all()
            or len(top)-cut < template.frame_width_px.minimum+2*gap):
        return None
    # Every non-background pixel before cut lies on one of these rows.
    # Include isolated departures and both transition errors. If a complete
    # rail pair could fit in the union, keep the original direction veto.
    rows = end < cut
    a, b = (int(rows.argmax()), int(rows[::-1].argmax())) if rows.any() else (normal, normal)
    if (normal-a-b+2*gap >= template.frame_height_px.minimum
            or min(a, depths[0]) != top[:cut].min() or min(b, depths[1]) != bottom[:cut].min()):
        return None
    sums = normal-1+top[cut:].astype('int64')-bottom[cut:]
    low, high = int(sums.min()), int(sums.max())
    # A single measured side still votes against a move. A depth that
    # ran out bounds its missing counterpart but never locates it.
    if a < depths[0]:
        measured = top[:cut]
        point = int(measured[measured < depths[0]].max())
        low, high = 0, max(high, normal-1+point-depths[1])
    if b < depths[1]:
        measured = bottom[:cut]
        point = int(measured[measured < depths[1]].max())
        low, high = min(low, normal-1+depths[0]-point), 2*(normal-1)
    return FiniteInterval(low-2*gap, high+2*gap)


def _profile_centers(profiles, runs, depths, first, past, normal, gap):
    """Bracket each edge from its first departure through the bonded run."""
    start, stop, upper, lower = runs
    if depths is None or not start <= first < past <= stop:
        return None
    a, b = (p[first:past] for p in profiles)
    u, v = upper[first:past], lower[first:past]
    if (len(u) != len(a) or len(v) != len(b) or (u < a).any() or (v < b).any()
            or u.max() >= depths[0] or v.max() >= depths[1]):
        return None
    # Opposite extrema must belong to the same original column. Neither
    # a missing contact nor a single contrary column can be averaged out.
    low = normal-1+int((a.astype('int64')-v).min())-2*gap
    high = normal-1+int((u.astype('int64')-b).max())+2*gap
    return FiniteInterval(low, high)


@dataclass(frozen=True, slots=True)
class ConnectedRailCells:
    """The contiguous cells reached by both walls, in original trace coordinates."""

    first: int
    past: int
    stride: int
    cuts: tuple[np.ndarray, np.ndarray]

    def minima(self, first, past):
        if not self.first <= first < past <= self.past:
            return None
        # Keep a whole cell even when the tilted window only touches its tip.
        cells = slice(first // self.stride, (past-1) // self.stride + 1)
        return tuple(int(c[cells].min()) for c in self.cuts)


def scan_sections(work, template, shape, spans, profiles, gap, *, joined=(), depths=None, ends=(), reach=0,
                  profile_runs=None, rails=None):
    """No new pixel reads. Keep the shallowest departure even at an isolated defect."""
    length, normal = shape
    n = len(spans)
    if (n < 2 or len(profiles) != 2 or any(len(p) != length for p in profiles)
            or any(i < 0 or i >= n for i in joined)):
        return ()
    visits = 8192 + 128*n*(length+16)
    if rails is not None:
        visits += 64*n*(length+16)
    retained = 4096 + 1024*n + section_storage(length, n)
    peak = retained + 16384 + 64*length + 512*n
    if visits > work.remaining_visits or peak > work.remaining_bytes:
        return ()
    if not work.reserve(NativeCompartmentStage.SCANNER_SECTIONS, visits, peak, retain=retained):
        return ()
    maximum = template.frame_width_px.maximum * OUTPUT_PROTECTION_SPEC.maximum_protected_span_ratio
    guard = gap + math.ceil(normal*math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees)))
    columns = [_columns(s, length, maximum, guard) for s in spans]
    if joined:
        # The missing wall or reserved exposure cannot separate the two scopes.
        left = min(columns[i][0] for i in joined)
        right = max(columns[i][1] for i in joined)
        for i in joined:
            columns[i] = left, right
    result = []
    for i, (first, past) in enumerate(columns):
        if first >= past:
            return ()
        a, b = (int(p[first:past].min()) for p in profiles)
        if rails is not None:
            # Prefix lengths are zero outside the actual read. A missing end
            # cannot lend its neighbour a cut or veto a fully covered interior.
            cuts = rails.minima(first, past)
            if cuts is None or min(a, b) <= gap:
                result.append(None)
                continue
            a, b = min(a, cuts[0]), min(b, cuts[1])
        if min(a, b) < gap or a+b >= normal:
            return ()
        centers = None
        if rails is not None:
            # A first signed cut need not be the centre of the stock contact.
            centers = None
        elif profile_runs is not None:
            centers = _profile_centers(profiles, profile_runs, depths, first, past, normal, gap)
        elif depths is not None and all(p[first:past].max() < d for p, d in zip(profiles, depths, strict=True)):
            # A direction veto only. Include both transition errors and every
            # column. A depth-limited prefix cannot locate the film centre.
            sums = normal-1+profiles[0][first:past].astype('int64')-profiles[1][first:past]
            centers = FiniteInterval(int(sums.min())-2*gap, int(sums.max())+2*gap)
        elif (depths is not None and len(ends) == 2 and normal <= length and i not in joined
              and ((i == 0 and first == 0 and past < length) or (i == n-1 and first > 0 and past == length))):
            step = 1 if i == 0 else -1
            top, bottom = (p[first:past][::step] for p in profiles)
            end = ends[0] if i == 0 else ends[1]
            centers = _terminal_centers(top, bottom, depths, normal, gap, template, end, reach)
        result.append(ScanSection(first, past, guard, FiniteInterval(a-.5-gap, normal-.5-b+gap), centers))
    return tuple(result) if any(result) else ()
