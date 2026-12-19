"""Observe a photo rim facing the scene beside a connected scanner rail."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label

from ...domain import FiniteInterval, ObservationId
from .broad_material_transition_measurement import broad_material_trace_support_qualified
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_contact_spectral_faces import spectral_face_contrast
from .native_exterior_contrast import outward_stock_contacts
from .native_film_material import _distance
from .native_rim_types import NativeApertureRimContact, NativeRimRead, NativeRimRayPair, RimSpectrum
from .native_scoped_optical_coverage import _literal_prefix
from .robust_line_fit import physical_line_region


@dataclass(frozen=True, slots=True)
class NativeRimHeightAttempt:
    physical_ordinal: int
    original_rays: tuple[NativeRimRayPair, ...]
    measured_height_px: FiniteInterval | None
    supplemental_rays: tuple[NativeRimRayPair, ...] = ()
    spectra: tuple[RimSpectrum, ...] = ()


@dataclass(frozen=True, slots=True)
class NativeRimHeightRead:
    attempts: tuple[NativeRimHeightAttempt, ...]
    observation_ids: tuple[ObservationId, ...]
    measured_height_px: FiniteInterval | None


class _RimConnectionWorkBound(Exception):
    pass


def native_rim_rgb_profiles(patch, references):
    center = patch.shape[1] // 2
    return tuple(np.median(patch[:, center-radius:center+radius+1], axis=1) for radius, _ in references)


def native_aperture_rim_interval(column, patch, first, anchor, references, kernels, *, increasing, normal_length,
                                  work=None):
    """Keep the original stock/scene transition and any unclassified stock rows."""
    step = _literal_prefix(column[::-1], anchor, kernels)
    if step is None:
        return None
    profiles = native_rim_rgb_profiles(patch, references)
    stock = _rim_material(profiles, references)

    def component_labels():
        sites = patch.shape[0] * patch.shape[1]
        facets = sum(len(planes) for _, planes in references)
        if work is not None and not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_CONNECTION,
                (96 + 32*facets) * sites, (96 + 16*max(len(planes) for _, planes in references)) * sites):
            raise _RimConnectionWorkBound
        evidence = _rim_material((patch,) * len(references), references)
        return label(evidence, structure=np.ones((3, 3), dtype=np.uint8))[0]

    return _read_rim_contact(first, step, profiles, stock, patch.shape[1] // 2, references, kernels,
                             component_labels, increasing, normal_length)


def _rim_material(values, references):
    return np.logical_and.reduce(tuple(_distance(rgb, planes) == 0.0
                                       for rgb, (_, planes) in zip(values, references, strict=True)))


def _read_rim_contact(first, step, profiles, stock, radius, references, kernels, component_labels,
                      increasing, normal_length, *, shared_spectral=None, offset=0, scanner_floor=None,
                      original_ray=None):
    local, _, gap = kernels
    short, long = gap, local
    runs = tuple((int(lo), int(hi)) for lo, hi in np.flatnonzero(np.diff(np.r_[False, stock, False])).reshape(-1, 2)
                 if hi - lo >= short)
    if not runs:
        return None
    low, high = runs[0]
    if not step-gap <= first+low <= step+long+gap:
        return None
    unclassified = []
    joined = None
    for new_low, new_high in runs[1:]:
        if new_low - high > gap:
            break
        if joined is None:
            joined = component_labels()
        # Only actual RGB pixels can connect the two sides of the run. The
        # unclassified median rows stay in the original uncertainty ledger.
        before = set(joined[high-short:high, radius-gap:radius+gap+1].ravel()) - {0}
        after = set(joined[new_low:new_low+short, radius-gap:radius+gap+1].ravel()) - {0}
        crossing = set(joined[high:new_low, radius-gap:radius+gap+1].ravel()) - {0}
        if len(before & after & crossing) != 1:
            return None
        unclassified.append((first+high, first+new_low))
        high = new_high

    cuts, contrast = [], []
    for at in range(max(long, low+short, high-gap), min(len(stock)-long, high+gap)+1):
        if not stock[at-short:at].all() or stock[at:at+short].any():
            continue
        key = offset + at
        if shared_spectral is None or key not in shared_spectral:
            strengths = tuple(spectral_face_contrast(profile[at-long:at+long], short, long, planes, 1)
                              for profile, (_, planes) in zip(profiles, references, strict=True))
            strength = min(strengths) if all(value is not None for value in strengths) else None
            if strength is not None and scanner_floor is not None and any(
                    not np.all(np.median(profile[at:at+window], axis=0) < scanner_floor)
                    for profile in (*profiles, original_ray) for window in (short, long)):
                strength = None
            if shared_spectral is not None:
                shared_spectral[key] = strength
        else:
            strength = shared_spectral[key]
        if strength is not None:
            cuts.append(first+at)
            contrast.append(strength)
    if not cuts or cuts[-1] - cuts[0] + 1 != len(cuts):
        return None
    minimum, maximum = (normal_length-cuts[-1]-1.0, normal_length-cuts[0]) if increasing else (cuts[0]-1.0, cuts[-1])
    return NativeApertureRimContact(FiniteInterval(minimum, maximum), (first+low, first+high),
                                     tuple(unclassified), min(contrast))


def compare_native_rim_anchors(column, patch, first, anchors, references, kernels, *, increasing,
                               normal_length, scanner_floor, work):
    """Reuse each literal RGB read while preserving every anchor's optical window."""
    short, long, gap = kernels
    rows = len(column)
    radius = patch.shape[1] // 2
    overlap = min(rows - first, len(patch))
    if overlap <= 0 or not np.array_equal(column[first:first+overlap], patch[:overlap, radius]):
        return None
    centers = rows - np.asarray(anchors)
    signed = outward_stock_contacts(column[::-1], short, long, gap,
                                   cut_limits=(int(centers.min()) - gap, int(centers.max()) + gap))
    later = signed.searchsorted(centers + gap, side='right') - 1
    if not len(signed) or np.any(later < 0) or np.any(signed[later] < centers - gap):
        return None
    prefixes = tuple(map(int, np.minimum(anchors, rows - signed[later] - gap)))
    profiles = native_rim_rgb_profiles(patch, references)
    stock = _rim_material(profiles, references)
    spectral = {}
    material = None
    previous = None
    profile_bytes = 4096 + 96 * len(patch) * len(references)

    def component_labels(lo, hi):
        nonlocal material
        if material is None:
            sites = patch.shape[0] * patch.shape[1]
            facets = sum(len(planes) for _, planes in references)
            if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_CONNECTION,
                    (88 + 32*facets) * sites,
                    profile_bytes + (88 + 16*max(len(planes) for _, planes in references)) * sites):
                raise _RimConnectionWorkBound
            material = _rim_material((patch,) * len(references), references)
        sites = (hi - lo) * patch.shape[1]
        if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_CONNECTION, 16 * sites,
                            profile_bytes + material.nbytes + 16 * sites):
            raise _RimConnectionWorkBound
        return label(material[lo:hi], structure=np.ones((3, 3), dtype=np.uint8))[0]

    for anchor, step in zip(anchors, prefixes, strict=True):
        low, high = max(0, anchor - short - 2*gap), min(normal_length, anchor + 3*short)
        lo, hi = low-first, high-first
        contact = _read_rim_contact(low, step, tuple(profile[lo:hi] for profile in profiles),
            stock[lo:hi], radius, references, kernels, lambda: component_labels(lo, hi), increasing,
            normal_length, shared_spectral=spectral, offset=lo, scanner_floor=scanner_floor,
            original_ray=patch[lo:hi, radius])
        if contact is None or previous is not None and previous != contact:
            return None
        if previous is None:
            previous = contact
    return previous


def _measure_rim_ray(source, x, anchor, rows, references, plan, work, *, increasing, replay):
    if anchor >= rows:
        return NativeRimRead('', '', None)
    local, _, gap = plan.kernels
    norm = plan.source_normal_length
    radius = references[-1][0]
    first, past = max(0, anchor - local - 2*gap), min(norm, anchor + 3*local)
    sites = rows + (past-first) * (2*radius+1)
    retain = 4096 + 12 * sites
    facets = sum(len(planes) for _, planes in references)
    visits = 8192 + 160 * sites + 32 * facets * (past-first) + 128 * (2*gap+1) * (local + facets)
    temporary = retain + 96 * sites + 16 * facets * (past-first)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM, visits, temporary, retain=retain):
        return NativeRimRead('', '', None, budget_limited=True)
    if source is None and replay is None:
        raise ValueError('aperture rim lost its original RGB read')
    if replay is None:
        oriented = source[:, ::-1] if increasing else source
        column = oriented[x, :rows]
        patch = oriented[x-radius:x+radius+1, first:past].transpose(1, 0, 2)
        column_hex, patch_hex = _rgb_bytes(column), _rgb_bytes(patch)
    else:
        column_hex, patch_hex = replay.original_column_hex, replay.original_patch_hex
        column = _read_rgb(column_hex, (rows,))
        patch = _read_rgb(patch_hex, (past-first, 2*radius+1))
    try:
        contact = native_aperture_rim_interval(column, patch, first, anchor, references, plan.kernels,
                                              increasing=increasing, normal_length=norm, work=work)
    except _RimConnectionWorkBound:
        return NativeRimRead(column_hex, patch_hex, None, budget_limited=True)
    return NativeRimRead(column_hex, patch_hex, contact)


def _paired_rim_height(rays, traces, template, plan, *, require_unpaired_consistency=False):
    paired = tuple(ray for ray in rays if ray.top.contact is not None and ray.bottom.contact is not None)
    positions = tuple(ray.trace for ray in paired)
    if (len(traces) - len(positions) > SPEC.maximum_missing_lattice_steps
            or not broad_material_trace_support_qualified(traces, positions)):
        return None
    return _fit_rim_height(rays if require_unpaired_consistency else paired, traces, template, plan)


def rim_contact_regions(rays, gap):
    """Both physical line families, including contacts observed on only one side."""
    positions = tuple(ray.trace for ray in rays if ray.top.contact is not None and ray.bottom.contact is not None)
    if not positions:
        return None
    reference = (positions[0] + positions[-1]) * .5
    slope = math.tan(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    lines = []
    for use_bottom in (False, True):
        measured = tuple((float(ray.trace), (ray.bottom if use_bottom else ray.top).contact) for ray in rays)
        intervals = tuple((trace, contact.position_px) for trace, contact in measured if contact is not None)
        fitted = tuple((trace, FiniteInterval(interval.minimum-gap, interval.maximum+gap))
                       for trace, interval in intervals)
        line = physical_line_region(fitted, slope, reference)
        if line is None:
            return None
        lines.append(line)
    return tuple(lines)


def _fit_rim_height(rays, traces, template, plan):
    lines = rim_contact_regions(rays, plan.kernels[2])
    if lines is None:
        return None
    top, bottom = lines
    measured = tuple((top.project(x), bottom.project(x)) for x in (float(traces[0]), float(traces[-1])))
    low = min(second.minimum-first.maximum for first, second in measured)
    high = max(second.maximum-first.minimum for first, second in measured)
    prior = template.frame_height_px
    if prior is None or not prior.minimum <= low <= high <= prior.maximum:
        return None
    return FiniteInterval(low, high)


def _half_step_rim_traces(original_rays):
    traces = tuple(ray.trace for ray in original_rays)
    paired = tuple(ray.trace for ray in original_rays
                   if ray.top.contact is not None and ray.bottom.contact is not None)
    if (len(traces) - len(paired) != SPEC.maximum_missing_lattice_steps + 1
            or not broad_material_trace_support_qualified(traces, paired)):
        return ()
    steps = tuple(right - left for left, right in zip(traces, traces[1:]))
    if min(steps) < 2 or max(steps) - min(steps) > 1:
        return ()
    return tuple((left + right) // 2 for left, right in zip(traces, traces[1:]))


def _physical_cell_rim_height(original_rays, supplemental_rays, template, plan, *, require_unpaired_consistency=False):
    original = tuple(ray.trace for ray in original_rays)
    if not supplemental_rays or any(ray.top.budget_limited or ray.bottom.budget_limited
                                    for ray in supplemental_rays):
        return None
    rays = tuple(sorted((*original_rays, *supplemental_rays), key=lambda ray: ray.trace))
    paired = tuple(ray for ray in rays if ray.top.contact is not None and ray.bottom.contact is not None)
    covered = tuple(ray.trace for ray in paired)
    # The extra rays cannot fill in the old raw results. They shrink the
    # actual spacing between independently observed native pairs.
    if (not covered or covered[0] != original[0] or covered[-1] != original[-1]
            or max(right - left for left, right in zip(covered, covered[1:]))
               > max(right - left for left, right in zip(original, original[1:]))):
        return None
    return _fit_rim_height(rays if require_unpaired_consistency else paired, original, template, plan)


def measure_native_rim_height(source, query, cross_traces, template, guards, scene_read, rails, depths, width, work,
                              *, replay=None):
    if width is None or width.evidence is None or scene_read is None:
        return None
    plan = rails.plan
    visits = 4096 + 64 * len(guards) * len(cross_traces) + 256 * len(cross_traces)**2
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN, visits, 8192 + 256 * len(cross_traces)):
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    radii = (SPEC.local_window_px(scale)-1)//2, (SPEC.broad_material_window_px(scale)-1)//2
    references = tuple((radius, np.asarray(item.planes)) for radius, item in zip(radii, width.references, strict=True))
    sides = {(side.ordinal, side.increasing_side) for side in scene_read.supported_sides}
    halo = 2 * (plan.kernels[1] + plan.kernels[2]) + radii[-1]
    attempts = []
    replayed = iter(()) if replay is None else iter(replay.attempts)
    supplemental_plan_limited = False

    def measure_traces(traces, original):
        rays = []
        for index, x in enumerate(traces):
            top, bottom = tuple(_measure_rim_ray(source, x, int(depth[x//plan.cell_stride]), rows,
                references, plan, work, increasing=bool(side), replay=None if original is None else
                (original[index].bottom if side else original[index].top))
                for side, (depth, rows) in enumerate(zip(depths, plan.row_counts, strict=True)))
            rays.append(NativeRimRayPair(x, top, bottom))
        return tuple(rays)

    for ordinal, (before, after) in enumerate(zip(guards, guards[1:]), 2):
        if not {(ordinal, False), (ordinal, True)} <= sides:
            continue
        first, past = before.read_interval[1] + halo, after.read_interval[0] - halo
        traces = tuple(x for x in cross_traces if first <= x <= past)
        if len(traces) < 2 * SPEC.maximum_missing_lattice_steps + 3:
            continue
        original = next(replayed, None)
        if replay is not None and (original is None or original.physical_ordinal != ordinal
                                   or tuple(ray.trace for ray in original.original_rays) != traces):
            raise ValueError('aperture rim changed its complete original scope')
        rays = measure_traces(traces, None if original is None else original.original_rays)
        attempts.append(NativeRimHeightAttempt(ordinal, rays, _paired_rim_height(rays, traces, template, plan)))
    if replay is not None and next(replayed, None) is not None:
        raise ValueError('aperture rim retained an unplanned compartment')
    if (not any(attempt.measured_height_px is not None for attempt in attempts)
            and not any(ray.top.budget_limited or ray.bottom.budget_limited
                        for attempt in attempts for ray in attempt.original_rays)):
        for index, attempt in enumerate(attempts):
            traces = _half_step_rim_traces(attempt.original_rays)
            extra = () if replay is None else replay.attempts[index].supplemental_rays
            admitted = bool(traces) and work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN,
                4096 + 256 * len(traces)**2, 4096 + 256 * len(traces))
            supplemental_plan_limited |= bool(traces) and not admitted
            if admitted:
                if replay is not None and tuple(ray.trace for ray in extra) != traces:
                    raise ValueError('aperture rim changed its fixed half-step measurement')
                extra = measure_traces(traces, None if replay is None else extra)
                attempts[index] = replace(attempt, supplemental_rays=extra,
                    measured_height_px=_physical_cell_rim_height(attempt.original_rays, extra, template, plan))
            elif extra:
                raise ValueError('aperture rim acquired an unplanned half-step measurement')
    qualified = tuple(attempt for attempt in attempts if attempt.measured_height_px is not None)
    if (len(qualified) != 1 or supplemental_plan_limited
            or any(ray.top.budget_limited or ray.bottom.budget_limited for attempt in attempts
                   for ray in (*attempt.original_rays, *attempt.supplemental_rays))):
        return NativeRimHeightRead(tuple(attempts), (), None)
    chosen, = qualified
    identities = tuple(ObservationId(f'{query.query_id}:native-aperture-rim:{chosen.physical_ordinal}:{side}')
                       for side in ('top', 'bottom'))
    return NativeRimHeightRead(tuple(attempts), identities, chosen.measured_height_px)
