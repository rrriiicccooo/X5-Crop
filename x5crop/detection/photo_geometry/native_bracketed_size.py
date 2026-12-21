"""Source dimensions from photographed interiors bracketed by independently measured stock."""

from dataclasses import dataclass
from itertools import product

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_rim import NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import _distance
from .native_separated_rim import measure_enclosed_height
from .template_frame_width import DirectFrameWidthObservation, NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class BracketedPhotoWidth:
    ordinal: int
    first: tuple[int, int]
    last: tuple[int, int]
    start: FiniteInterval
    end: FiniteInterval

    def __post_init__(self):
        if (self.ordinal <= 1 or self.start.maximum >= self.end.minimum
                or min(*self.first, *self.last) < 0 or len(set((*self.first, *self.last))) != 4):
            raise ValueError("independent width lost its two disjoint brackets")


@dataclass(frozen=True, slots=True)
class BracketedPhotoSize:
    faces: tuple[BracketedPhotoWidth, BracketedPhotoWidth]
    width: NativeCompartmentWidthEvidence
    rim: NativeRimHeightRead | None

    def __post_init__(self):
        left, right = self.faces
        if (right.ordinal <= left.ordinal+1 or len(self.width.pairs) != 2
                or len(set((*left.first, *left.last, *right.first, *right.last))) != 8
                or any(pair.width_px.minimum != face.end.minimum - face.start.maximum
                       or pair.width_px.maximum > face.end.maximum - face.start.minimum
                       for face, pair in zip(self.faces, self.width.pairs, strict=True))
                or self.rim is not None and (len(self.rim.attempts) != 1
                    or not left.ordinal < self.rim.attempts[0].physical_ordinal < right.ordinal
                    or self.rim.attempts[0].measured_height_px != self.rim.measured_height_px)):
            raise ValueError("widths and height must come from distinct original photos")


def _bracket(rows, reference, guard, high):
    # Every pixel and both running medians have already left the film
    # material. Keep a full half-kernel of verified image on the inside.
    # The four corners include the complete uncertainty in trace location.
    return bracket_cells(tuple((i, r.cell, r.region, r.scene_parent_id) for i, r in rows),
                         reference, guard, high)


def bracket_cells(rows, reference, guard, high):
    """Enclose both endpoint cells at the reference, never extrapolate."""
    best = None
    left = [row for row in rows if row[1].right-.5 < reference]
    right = [row for row in rows if row[1].left-.5 > reference]
    for (i, a, area, key), (j, b, other, peer) in product(left, right):
        if area == other or key == peer:
            continue
        u, v = ((cell.bottom-guard-.5 if high else cell.top+guard-.5) for cell in (a, b))
        values = (((y-.5-reference)*u + (reference-x+.5)*v)/(y-x)
                  for x, y in product((a.left, a.right), (b.left, b.right)))
        limit = min(values) if high else max(values)
        if best is None or (limit > best[0] if high else limit < best[0]):
            best = limit, (i, j)
    return best


def _above_stock(rgb, maximum, planes):
    # A hull plane may have mixed signs. A large distance alone could
    # therefore be an entirely darker colour. Require a single channel
    # brighter on the entire ray than every sample of the stock.
    return (np.any(np.min(rgb, axis=0) > maximum + NATIVE_CODE)
            and np.all(_distance(rgb, planes) > NATIVE_CODE))


def _width(rays, ordinal, span, guard, reference, planes, maximum):
    rows = []
    for i, r in enumerate(rays):
        if (r.ordinal != ordinal or not r.separate_from_stock or r.cell.height < guard
                or r.cell.top-.5 < span.minimum or r.cell.bottom-.5 > span.maximum):
            continue
        rgb = _read_rgb(r.original_rgb_hex, (r.cell.height,))
        if _above_stock(rgb, maximum, planes):
            rows.append((i, r))
    if len({r.region for _, r in rows}) != SPATIAL_SUPPORT_REGION_COUNT:
        return None
    first = _bracket(rows, reference, guard, False)
    last = _bracket(rows, reference, guard, True)
    if (not first or not last or not span.minimum <= first[0] < last[0] <= span.maximum
            or len({rays[i].scene_parent_id for i in (*first[1], *last[1])}) != 4):
        return None
    return BracketedPhotoWidth(ordinal, first[1], last[1],
        FiniteInterval(span.minimum, first[0]), FiniteInterval(last[0], span.maximum))


def measure_bracketed_size(source, shape, query, template, traces, plan, hull, stock_colors, coverage, work, replay):
    """Keep the unpictured slot and its uncertain interface out of every calibration."""
    prefix = coverage.reserved
    count = len(coverage.intervals)
    if prefix is None or count != template.count or template.direction != 1:
        return None
    # Use the first photo between two actual dividers, and the photo
    # between the final divider and the independently verified film exit.
    ordinals = (3, count)
    middle = sum(ordinals)//2
    terminal = coverage.intervals[-1][0]
    if (not ordinals[0] < middle < ordinals[1]
            or terminal.maximum - terminal.minimum < template.frame_width_px.maximum):
        return None
    rays = prefix.scene_rays
    n = len(rays)
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, 8192 + 512*(n+len(hull)), 16384+512*n+256*len(hull)):
        return None
    sizes = [sum(r.ordinal == i for r in rays) for i in ordinals]
    sites = sum(r.cell.height for r in rays if r.ordinal in ordinals)
    retained = 16384
    visits = 8192 + 512*sum(k*k for k in sizes) + sites*(160+32*len(hull)) + 16*len(stock_colors)
    peak = retained + 16384 + 1024*n + (128+32*len(hull))*sites
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, visits, peak, retain=retained):
        return None
    # Signed increase away from the same film hull. A darker foreign
    # material cannot be treated as positive image content.
    planes = hull[hull[:, :3].sum(axis=1) > 0]
    maximum = stock_colors.max(axis=0).astype(np.float64)
    if not len(planes):
        return None
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    faces, pairs, ids = [], [], []
    for ordinal in ordinals:
        face = _width(rays, ordinal, coverage.intervals[ordinal-1][0], guard, (shape[1]-1)*.5, planes, maximum)
        if face is None:
            return None
        low = face.end.minimum-face.start.maximum
        high = min(template.frame_width_px.maximum, face.end.maximum-face.start.minimum)
        if not template.frame_width_px.minimum < low < high:
            return None
        a, b = (ObservationId(f"{query.query_id}:interior-width:{ordinal}:{side}") for side in ("start", "end"))
        pairs.append(DirectFrameWidthObservation(a, b, a, b, FiniteInterval(low, high)))
        faces.append(face)
        ids.extend((a, b))
    if (len({rays[i].scene_parent_id for f in faces for i in (*f.first, *f.last)}) != 8
            or max(p.width_px.minimum for p in pairs) > min(p.width_px.maximum for p in pairs)):
        return None
    width = NativeCompartmentWidthEvidence(work.source_id, query.lane_id, tuple(ids), tuple(pairs))
    rim = measure_enclosed_height(source, shape, query, template, traces, middle, coverage.intervals[middle-1][0],
        plan.rails, plan.exterior_rgb_maximum, hull, work, None if replay is None else replay.rim)
    return BracketedPhotoSize(tuple(faces), width, rim)
