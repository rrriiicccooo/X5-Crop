"""Measure the last full stock barrier when the scan continues beyond a short roll."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryAxis, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_contact_separator import _observe_stock_color, reserve_spectral_contact_core, spectral_contact_core_preflight
from .native_film_material import _distance
from .native_optical_compartments import OpticalStockCorePlan, optical_stock_wall
from .native_separated_coverage import FullScanProtection
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class TailScanProtection(FullScanProtection):
    source_id: str
    lane_id: str
    width_axis: BoundaryAxis
    source_shape: tuple[int, int]
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    walls: tuple[FiniteInterval, ...]
    terminal: FiniteInterval
    measured: NativeCompartmentWidthEvidence
    height_ids: tuple[ObservationId, ...]
    height: FiniteInterval
    local: int
    cut_indices: tuple[int, ...]

    def __post_init__(self):
        length, normal = self.source_shape
        if (not self.source_id or not self.lane_id
                or (self.source_id, self.lane_id) != (self.measured.source_id, self.measured.lane_id)
                or type(self.local) is not int or self.local < 2
                or len(self.walls) < 3 or len(self.intervals) != len(self.walls)+1
                or len(self.measured.pairs) != 2 or len(self.height_ids) != 2 or len(set(self.height_ids)) != 2
                or not set(self.height_ids).isdisjoint(self.measured.separator_material_ids)
                or self.height.minimum <= 0 or self.height.maximum > self.intervals[0][1].width
                or any(type(i) is not int or i < 0 for i in self.cut_indices)
                or any(a >= b for a, b in zip(self.cut_indices, self.cut_indices[1:]))
                or any(not -.5 < x.minimum < x.maximum < length-.5
                       or not -.5 < y.minimum < y.maximum < normal-.5 or y != self.intervals[0][1]
                       for x, y in self.intervals)
                or any(not a.minimum < w.minimum == b.minimum < a.maximum == w.maximum < b.maximum
                       for (a, _), (b, _), w in zip(self.intervals[:-1], self.intervals[1:], self.walls, strict=True))
                or not self.walls[-1].maximum < self.terminal.minimum < self.terminal.maximum
                or self.intervals[-1][0].maximum != self.terminal.maximum):
            raise ValueError("terminal scan lost a complete wall, original size or witness partition")

    @property
    def width_ordinals(self):
        return 2, len(self.intervals)-1

    @property
    def guard(self):
        return self.local//2


@dataclass(frozen=True, slots=True)
class TailWallRead:
    core: tuple[int, int]
    original_rgb_hex: str
    protection: TailScanProtection | None

    def __post_init__(self):
        first, past = self.core
        if (not 0 < first < past or not self.original_rgb_hex or self.protection is not None and (
                self.protection.terminal != FiniteInterval(first-.5, past-.5)
                or len(self.original_rgb_hex) != 12*(past-first)*self.protection.source_shape[1])):
            raise ValueError("tail scan requires its own complete original terminal")


def _terminal_core(brightness, cores, template, local, step):
    from .native_profile_stock import _nested_bands

    # Only previously certified walls set the level. The candidate cannot
    # make another wall pass or become a donor for the photo measurements.
    gap = template.pitch_px.maximum-template.frame_width_px.minimum
    if gap <= 0 or len(cores) < 3 or any(
            not 0 <= math.ceil(a/step) < b//step <= len(brightness) for a, b in cores):
        return None
    limit = max(int(brightness[math.ceil(a/step):b//step].max()) for a, b in cores)
    radius = math.ceil(gap/step)
    origin = sum(cores[-1])*.5
    possible = []
    for a, b, core in _nested_bands(brightness, limit, local, step):
        if (core is None or a*step <= cores[-1][1] or (b-a)*step > gap
                or a < radius or b+radius > len(brightness)):
            continue
        mid = sum(core)*step//2
        if not template.pitch_px.minimum <= mid-origin <= template.pitch_px.maximum:
            continue
        first, past = mid-local-step, mid+local+step
        if first-cores[-1][1] < template.frame_width_px.minimum:
            continue
        level = brightness[first//step:math.ceil(past/step)].max()
        if all(np.median(v) > level+6*NATIVE_CODE for v in (brightness[a-radius:a], brightness[b:b+radius])):
            possible.append((first, past))
    return possible[0] if len(possible) == 1 else None


def _broad_attachment(wall, original, positions, high, floor, kernels):
    local, broad, _ = kernels
    mask = wall.material[:, ::-1] if high else wall.material
    pixels = original[:, ::-1] if high else original
    start = positions[wall.first:wall.first+len(mask)]
    lo, hi = wall.sides[high].outer_depths
    begin, end = wall.original_stock_columns
    if high:
        begin, end = mask.shape[1]-end, mask.shape[1]-begin
    if (len(start) != len(mask) or start.min() < lo or start.max() > hi or start.min() < 0
            or not 0 <= begin <= end-broad <= mask.shape[1]-broad
            or begin < start.max() or begin-start.min() >= local or len(start) < local):
        return False
    # The rail connector fills a short path to the scanner. None of those
    # filled pixels is original stock. Read the raw RGB through that path
    # and require connected stock on the untouched side of every column.
    index = np.arange(len(start))[:, None], start[:, None]+np.arange(local)
    threshold = np.asarray(floor, dtype=np.int32)-NATIVE_CODE
    contact = mask[:, begin:begin+broad]
    if (not np.all(pixels[index] < threshold) or not np.all(pixels[:, begin:begin+broad] < threshold)
            or not contact[:, :local].any(axis=1).all() or not contact[:, -local:].any(axis=1).all()
            or np.any(begin-start+contact.argmax(axis=1) >= local)
            or not contact.any(axis=0).all()):
        return False
    # Require a majority in every local square at both ends of the broad
    # field. Rolling sums count each genuine pixel once per depth interval.
    for field in (contact[:, :local], contact[:, -local:]):
        sums = np.cumsum(field.sum(axis=1))
        if (2*sums[local-1] <= local*local
                or np.any(2*(sums[local:]-sums[:-local]) <= local*local)):
            return False
    return True


def tail_cuts(template, partition, cells, chains, reverse, core, local):
    # The raw wall is necessary but not sufficient to exclude texture. Two
    # independently verified parents in the last frame must both rule out
    # the same photograph for every such cell, even with maximum tilt.
    first, past = core
    if (template.count < 4 or partition.unassigned or len(partition.compartments) != template.count
            or any(not p.witness_indices for p in partition.compartments)
            or len(chains) != 2 or len(reverse) != 2
            or any(len(chain) != template.count for chain in (*chains, *reverse))):
        return None
    tips = tuple(chain[-1] for chain in (*chains, *reverse))
    if (len({r.scene_parent_id for r in tips}) != len(tips)
            or any(r.ordinal != template.count or not r.separate_from_stock or r.cell.bottom > first
                   for r in tips)):
        return None
    anchors = tips[:2]
    last = partition.compartments[-1]
    angle = math.radians(SPEC.maximum_measurable_line_angle_degrees+1e-9)
    maximum = template.frame_width_px.maximum/math.cos(angle) + local
    cuts = []
    for index in last.witness_indices:
        box = cells[index][0]
        if box.bottom <= first:
            continue
        if box.top < past:
            return None
        for anchor in anchors:
            a = anchor.cell
            drift = max(abs(box.left-a.right), abs(box.right-a.left))*math.tan(angle)
            if box.top-a.bottom <= maximum+drift:
                return None
        cuts.append(index)
    if len(cuts) == len(last.witness_indices):
        return None
    return tuple(sorted(cuts))


def measure_profile_tail(source, shape, query, template, walls, blocks, profile, planes, kernels, order,
                         partition, cells, width, height, floor, entry, sides, work, saved, verify_stock_mask):
    from .native_profile_scan import _joined
    from .native_profile_stock import _check_profile_core

    local, broad, step = kernels
    length, normal = shape
    cores = tuple((w.first, w.first+len(w.material)) for w in walls)
    samples = profile.size
    # Keep the full four border records. This pass only consumes their two
    # transverse projections, including all failed columns beyond the film.
    retained = 32768+32*length+4096*len(walls)+128*len(cells)
    if (not work.reserve(Stage.STOCK_STRIP_PROFILE, 16384+128*samples+512*len(cells),
                         retained+128*samples, retain=retained)):
        return None
    core = _terminal_core(profile.sum(axis=2).max(axis=0).astype(np.int64), cores, template, local, step)
    if core is None:
        return None
    first, past = core
    cuts = tail_cuts(template, partition, cells, order.chains, order.reverse, core, local)
    if cuts is None or not entry+2*broad < cores[0][0] or any(
            not _joined(outside, film, entry+2*broad, past, local, broad) for outside, film in sides):
        return None
    margins = [int(outside[:past].min()) for outside, _ in sides]
    if min(margins) <= step:
        return None
    band = FiniteInterval(margins[0]-step-.5, normal-margins[1]+step-.5)
    spans = tuple(w.support for w in walls)
    if any(s != FiniteInterval(a-.5, b-.5) for s, (a, b) in zip(spans, cores, strict=True)):
        return None
    left = (entry-step-.5, *(w.minimum for w in spans))
    right = (*(w.maximum for w in spans), past-.5)
    if (band.width < height.measured_height_px.maximum
            or any(b-a < template.frame_width_px.minimum for a, b in zip(left, right, strict=True))):
        return None
    intervals = tuple((FiniteInterval(a, b), band) for a, b in zip(left, right, strict=True))
    plan = OpticalStockCorePlan(shape, core, query.trace_positions_px, step, kernels)
    area = (past-first)*normal
    x = (first+past)//2-local//2
    windows = tuple((t, x, x+local) for t in query.trace_positions_px)
    patch = profile[:, x//step:math.ceil((x+local)/step)]
    visits = 16384+128*area*(len(walls)+1)+64*patch.size*len(planes)
    keep = 16384+24*area
    temporary = keep+128*area+32*patch.size*len(planes)
    if (not work.reserve(Stage.BARRIER_REFERENCE, visits, temporary, retain=keep)
            or np.any(_distance(patch.reshape(-1, 3)*.5, planes) > 0)):
        return None
    if source is None:
        if saved is None or saved.core != core:
            raise ValueError("missing original terminal wall")
        pixels = _read_rgb(saved.original_rgb_hex, (past-first, normal))
    else:
        pixels = source[first:past]
    encoded = _rgb_bytes(pixels)
    attempt = TailWallRead(core, encoded, None)
    _check_profile_core(pixels, core, profile, query.trace_positions_px, local, step)
    if not spectral_contact_core_preflight(plan, planes, work):
        return attempt
    held = reserve_spectral_contact_core(plan, work)
    classified, _ = _observe_stock_color(pixels, planes, work, held)
    if classified is None:
        return attempt
    if verify_stock_mask is not None:
        verify_stock_mask(pixels, planes, classified)
    wall = optical_stock_wall(plan, pixels, classified, work, include_exact_rails=True,
                              retain_connected_contacts=True, original_ray_windows=windows)
    if wall is None or wall.support != FiniteInterval(first-.5, past-.5):
        return attempt
    for divider, rgb in zip((*walls, wall), (*blocks, encoded), strict=True):
        raw = _read_rgb(rgb, (len(divider.material), normal))
        if not all(_broad_attachment(divider, raw, runs, i, floor, kernels)
                   for i, (_, runs) in enumerate(sides)):
            return attempt
    protection = TailScanProtection(work.source_id, query.lane_id, query.boundary_axis, shape, intervals, spans,
                                    wall.support, width.evidence, height.observation_ids, height.measured_height_px,
                                    local, cuts)
    return TailWallRead(core, encoded, protection)
