"""Bound two inner photo widths from independent, inward-facing reads on the original strip."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import Box, FiniteInterval, ObservationId
from .model import NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index
from .native_bracketed_size import bracket_cells
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_film_material import twice_rgb_medians
from .native_paired_exterior import _outside_rails
from .native_stripe_width import _width
from .template_frame_width import NativeCompartmentWidthEvidence


@dataclass(frozen=True, slots=True)
class ProfileWidthSite:
    role_index: int
    trace: int
    cut: int
    original_rgb_hex: str
    confirmed: bool

    def __post_init__(self):
        if (self.role_index < 2 or min(self.trace, self.cut) <= 0 or not self.original_rgb_hex
                or len(self.original_rgb_hex) % 12 or type(self.confirmed) is not bool):
            raise ValueError("a width site needs its original full-color patch")


@dataclass(frozen=True, slots=True)
class ProfileWidthRead:
    sites: tuple[ProfileWidthSite, ...]
    witnesses: tuple[tuple[int, int], ...]
    positions: tuple[FiniteInterval, ...]
    evidence: NativeCompartmentWidthEvidence | None

    def __post_init__(self):
        keys = tuple((r.role_index, r.trace) for r in self.sites)
        if (keys != tuple(sorted(set(keys)))
                or (self.evidence is None and (self.witnesses or self.positions))):
            raise ValueError("profile widths require all attempted sites in original order")
        if self.evidence is not None:
            pairs = self.evidence.pairs
            if (len(self.witnesses) != 4 or len(self.positions) != 4 or len(pairs) != 2
                    or any(len(pair) != 2 for pair in self.witnesses)
                    or len({i for pair in self.witnesses for i in pair}) != 8
                    or any(not 0 <= i < len(self.sites) or not self.sites[i].confirmed
                           for pair in self.witnesses for i in pair)
                    or any(self.sites[a].role_index != self.sites[b].role_index or a >= b
                           for a, b in self.witnesses)
                    or any(a.maximum >= b.minimum or pair.width_px.minimum != b.minimum-a.maximum
                           or pair.width_px.maximum > b.maximum-a.minimum for a, b, pair in zip(
                               self.positions[::2], self.positions[1::2], pairs, strict=True))
                    or self.evidence.separator_material_ids != tuple(
                        id_ for pair in pairs for id_ in (pair.start_observation_id, pair.end_observation_id))):
                raise ValueError("each measured width needs separate brackets on both faces")
            roles = tuple(self.sites[a].role_index for a, _ in self.witnesses)
            if roles[:2] != (2, 3) or roles[2] < 4 or roles[2] % 2 or roles[3] != roles[2]+1:
                raise ValueError("profile width brackets changed the measured inner photos")


def _gradual_rise(samples):
    # A diffuse edge must start at the first departure, build contrast
    # immediately and reach a sharp RGB step within that same kernel.
    if len(samples) < 4:
        return False
    delta = np.diff(samples, axis=0)
    return (np.all(delta[:2] > 0) and np.any(np.all(delta[1:] > NATIVE_CODE, axis=1))
            and np.all(np.count_nonzero(samples[2:]-samples[0] > NATIVE_CODE, axis=1) >= 2))


def _first_rise(rows, base, small, broad, *, allow_gradual=False):
    # Only the first sustained departure. Even an unconfirmed rise
    # prevents advancing to a later transition in search of a better width.
    bright = rows.sum(axis=1) > base.sum(axis=1).max()+3*NATIVE_CODE
    sustained = np.lib.stride_tricks.sliding_window_view(bright, small).all(axis=1)
    k = int(sustained.argmax())
    if not broad <= k <= len(rows)-broad:
        return None
    if (np.sum(rows[k]-rows[k-1] > NATIVE_CODE) < 2
            and not (allow_gradual and _gradual_rise(rows[k-1:k+small]))):
        return None
    for size in (small, broad):
        delta = rows[k:k+size].mean(axis=0)-rows[k-size:k].mean(axis=0)
        if np.any(delta <= 0) or delta.mean() <= NATIVE_CODE:
            return None
    return k if np.any(rows[k:k+small].min(axis=0) > base.max(axis=0)+NATIVE_CODE) else None


def _bands(pixels, radius, step):
    wing = pixels.shape[1]//2-radius
    for field in (pixels, pixels[:, :wing], pixels[:, -wing:]):
        yield twice_rgb_medians(field, len(field)//step, step, field.shape[1])*.5


def _connected_control(mask, radius, step):
    # Keep every median, including brighter pixels outside the component.
    # Each field needs a majority of connected material, present at every step.
    wing = mask.shape[1]//2-radius
    return all(2*np.count_nonzero(part) > part.size and part.reshape(len(mask)//step, -1).any(axis=1).all()
               for part in (mask, mask[:, wing:-wing], mask[:, :wing], mask[:, -wing:]))


def _supported(patch, reference, expected, small, radius, step, rails):
    center = patch.shape[1]//2
    inner = patch[:, center-radius:center+radius+1]
    if not np.array_equal(twice_rgb_medians(inner, len(expected), step, inner.shape[1]), expected):
        raise ValueError("profile width disagrees with the full original strip")
    if not _outside_rails(expected*.5, expected[:small].mean(axis=0)*.5, rails):
        return False
    # In addition to the original central strip, test the complete broad
    # footprint and BOTH disjoint wings against their own stock readings.
    for rows, base in zip(_bands(patch, radius, step), reference, strict=True):
        bright = rows[:small].sum(axis=1) > base.sum(axis=1).max()+3*NATIVE_CODE
        if 2*int(bright.sum()) <= small or not _outside_rails(rows, rows[:small].mean(axis=0), rails):
            return False
    return True


def width_controls(count, missing):
    """Return (photo ordinal, index of left wall) for two fully enclosed photos."""
    walls = tuple(i for i in range(1, count) if i != missing)
    pairs = tuple((right, i) for i, (left, right) in enumerate(zip(walls, walls[1:])) if right == left+1)
    return (pairs[0], pairs[-1]) if len(pairs) >= 2 and pairs[0][0] == 2 else ()


def _brackets(query, template, source_id, cores, sites, radius, depth, midline, controls):
    groups = {}
    for i, item in enumerate(sites):
        if item.confirmed:
            x, t = item.cut, item.trace
            start = x-depth if item.role_index % 2 else x
            box = Box(t-radius, start, t+radius+1, start+depth)
            region = spatial_support_region_index(query.trace_positions_px, t)
            groups.setdefault(item.role_index, []).append((i, box, region, t))
    witnesses, positions, ids = [], [], []
    for ordinal, index in controls:
        regions = set()
        for high in (False, True):
            role = 2*(ordinal-1)+int(high)
            rows = groups.get(role, ())
            regions.update(row[2] for row in rows)
            result = bracket_cells(rows, midline, depth, high)
            if result is None:
                return ProfileWidthRead(sites, (), (), None)
            limit, pair = result
            # Allow the actual edge anywhere back to the far side of
            # the full measured wall. The rise never fixes a coordinate.
            first, past = cores[index+int(high)]
            positions.append(FiniteInterval(limit, past-.5) if high else FiniteInterval(first-.5, limit))
            witnesses.append(pair)
            ids.append(ObservationId(f"{query.query_id}:profile-width:{role}"))
        if len(regions) != SPATIAL_SUPPORT_REGION_COUNT:
            return ProfileWidthRead(sites, (), (), None)
    if any(a.maximum >= b.minimum for a, b in zip(positions[::2], positions[1::2])):
        return ProfileWidthRead(sites, (), (), None)
    evidence = _width(tuple(ids[:2]), tuple(ids[2:]), positions, query, template, source_id)
    if evidence is None:
        return ProfileWidthRead(sites, (), (), None)
    return ProfileWidthRead(sites, tuple(witnesses), tuple(positions), evidence)


def measure_profile_width(source, shape, query, template, cores, walls, blocks, rgb, kernels, rails, work, replay,
                          *, missing=None, interior=None, closing=None):
    """The wall layout selects the controls before reading any positive face."""
    local, wide, step = kernels
    r, radius = local//2, (wide-1)//2
    traces = query.trace_positions_px
    reach = math.ceil((template.pitch_px.maximum-template.frame_width_px.minimum)/step)
    small, broad = math.ceil(local/step), math.ceil(wide/step)
    if (len(cores) < 3 or len(cores)+1+int(missing is not None or closing is not None) != template.count
            or template.direction != 1 or not traces
            or not 0 < r < radius or reach < broad or traces[0] < radius or traces[-1]+radius >= shape[1]
            or any(b-a <= 2*radius for a, b in zip(traces, traces[1:]))):
        return None
    controls = width_controls(template.count, missing) if interior is None else interior.width_controls
    if closing is not None:
        # The two outermost enclosed frames of the uninterrupted prefix.
        # Only their four original walls are colour controls. Keep strict
        # sharp departures, including both wings of each full colour field.
        if interior is not None or missing is not None or not 5 <= closing <= len(cores):
            return None
        indices = (0, 1, closing-3, closing-2)
        cores, walls, blocks = (tuple(items[i] for i in indices) for items in (cores, walls, blocks))
        controls = ((2, 0), (closing-1, 2))
    if not controls:
        return None
    bins = tuple((math.ceil(a/step), b//step) for a, b in cores)
    centers = tuple((a+b)//(2*step) for a, b in cores)
    span = reach+broad
    if (any(b-a < broad for a, b in bins) or any(b-a <= 2*span for a, b in zip(centers, centers[1:]))
            or centers[0]-span < 0 or centers[-1]+span > rgb.shape[1]):
        return None
    n = len(traces)
    area = (2*radius+1)*step
    cells = n*sum(b-a for a, b in bins)
    shared = interior is not None or closing is not None
    wall_area = 0 if shared else sum(b-a for a, b in cores)*shape[1]
    scratch = 32768+64*wall_area+512*(cells+4*n*span)+128*area*cells
    if not work.reserve(Stage.MATERIAL_FACE_PLAN,
            16384+128*wall_area+512*((area+1)*cells+4*n*(span+n)), scratch):
        return None
    colors = blocks if shared else tuple(
        source[a:b] if source is not None else _read_rgb(code, (b-a, shape[1]))
        for code, (a, b) in zip(blocks, cores, strict=True))
    base = np.concatenate([rgb[:, a:b] for a, b in bins], axis=1)*.5
    references = []
    for t in traces:
        sections = tuple((slice(a*step-low, b*step-low), slice(t-radius, t+radius+1))
                         for (a, b), (low, _) in zip(bins, cores, strict=True))
        if not all(_connected_control(wall.material[s], r, step) for wall, s in zip(walls, sections, strict=True)):
            references.append(None)
            continue
        pixels = np.concatenate([wall[s] for wall, s in zip(colors, sections, strict=True)])
        references.append(tuple(_bands(pixels, r, step)))
    plan = []
    for ordinal, index in controls:
        for high in (False, True):
            j = index+int(high)
            anchor = centers[j]
            points = anchor + (-1 if high else 1)*np.arange(span)
            for i, t in enumerate(traces):
                if references[i] is None:
                    continue
                position = _first_rise(rgb[i, points]*.5, base[i], small, broad, allow_gradual=missing is not None)
                if position is None:
                    continue
                cut = (int(points[position])+int(high))*step
                # The gap is only a control. All positive pixels must be
                # in this compartment, disjoint even for a shared divider.
                if not cores[index][1] <= cut-int(high)*broad*step < cut+int(not high)*broad*step <= cores[index+1][0]:
                    continue
                plan.append((2*(ordinal-1)+int(high), i, t, cut))
    reserved = 8192+len(plan)*(1024+12*broad*area)
    if not work.reserve(Stage.MATERIAL_FACE_WIDTH, 16384+512*(n*n+len(plan)*(cells+broad*area)),
                        scratch+reserved+256*broad*area, retain=reserved):
        return None
    if source is None and (replay is None or len(replay.sites) != len(plan)):
        raise ValueError("profile width lost a scheduled check")
    sites = []
    for k, (role, i, t, cut) in enumerate(plan):
        high = bool(role % 2)
        first = cut-broad*step if high else cut
        patch = (_read_rgb(replay.sites[k].original_rgb_hex, (broad*step, 2*radius+1)) if source is None
                 else source[first:first+broad*step, t-radius:t+radius+1])
        expected = rgb[i, first//step:first//step+broad]
        ok = _supported(patch[::-1] if high else patch, references[i], expected[::-1] if high else expected,
                        small, r, step, rails)
        sites.append(ProfileWidthSite(role, t, cut, _rgb_bytes(patch), bool(ok)))
    # When a ramp is admissible the strong step can be anywhere in
    # the first kernel. Keep the whole broad read on every face.
    depth = (small if missing is None else broad)*step
    bounds = cores if interior is None else interior.complete_runs
    read = _brackets(query, template, work.source_id, bounds, tuple(sites), radius, depth, (shape[1]-1)*.5,
                     controls)
    if source is None and read != replay:
        raise ValueError("profile width changed its measured sites or brackets on replay")
    return read
