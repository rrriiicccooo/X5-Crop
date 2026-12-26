"""Local scanner limits derived from the complete, already paid column reads."""

from dataclasses import dataclass
import math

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


def scan_sections(work, template, shape, spans, profiles, gap, *, joined=(), depths=None):
    """No new pixel reads. Keep the shallowest departure even at an isolated defect."""
    length, normal = shape
    n = len(spans)
    if (n < 2 or len(profiles) != 2 or any(len(p) != length for p in profiles)
            or any(i < 0 or i >= n for i in joined)):
        return ()
    visits = 8192 + 128*n*(length+16)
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
    for first, past in columns:
        if first >= past:
            return ()
        a, b = (int(p[first:past].min()) for p in profiles)
        if min(a, b) < gap or a+b >= normal:
            return ()
        centers = None
        if depths is not None and all(p[first:past].max() < d for p, d in zip(profiles, depths, strict=True)):
            # A direction veto only. Include both transition errors and every
            # column. A depth-limited prefix cannot locate the film centre.
            sums = normal-1+profiles[0][first:past].astype('int64')-profiles[1][first:past]
            centers = FiniteInterval(int(sums.min())-2*gap, int(sums.max())+2*gap)
        result.append(ScanSection(first, past, guard, FiniteInterval(a-.5-gap, normal-.5-b+gap), centers))
    return tuple(result)
