"""Disqualify scanner contacts as a positive camera-height measurement."""

from dataclasses import dataclass
import math

import numpy as np

from .model import BoundaryRole, NATIVE_CODE, SPATIAL_SUPPORT_REGION_COUNT, spatial_support_region_index


@dataclass(frozen=True, slots=True)
class ScanRailWitness:
    contacts: tuple[tuple[int, float, float], ...]
    wide_sides: tuple[bool, bool]
    broad: int
    gap: int

    def __post_init__(self):
        traces = tuple(t for t, _, _ in self.contacts)
        if (type(self.broad) is not int or type(self.gap) is not int or not 0 < self.gap < self.broad
                or len(self.wide_sides) != 2 or not all(type(x) is bool for x in self.wide_sides)
                or not any(self.wide_sides) or len(traces) < SPATIAL_SUPPORT_REGION_COUNT
                or traces != tuple(sorted(set(traces)))
                or any(type(t) is not int or t < 0 or not (math.isfinite(a) and math.isfinite(b)
                    and 0 <= a < b and b-a > 2*(self.broad+self.gap)) for t, a, b in self.contacts)):
            raise ValueError('invalid scanner contact sequence')


@dataclass(frozen=True, slots=True)
class ScanRailHeightRead:
    original_rgb_hex: str
    witness: ScanRailWitness | None


def global_scan_rail_witness(divider, resolved):
    optical = None if divider is None else divider.connected_optical
    read = None if optical is None else optical.scan_rail_height
    return read.witness if resolved and read is not None else None


def _stock_rim(patch, kernels, planes):
    """Require the signed exterior step at the scheduled cut, never seek a better one."""
    from .native_exterior_contrast import outward_stock_contacts
    from .native_film_material import _distance

    short, broad, gap = kernels
    center = len(patch) // 2
    core = patch[center+gap:center+gap+broad]
    if (np.any(patch[center-gap-broad:center-gap] < 65535-NATIVE_CODE)
            or center not in outward_stock_contacts(patch[::-1].astype(np.int32), short, broad, gap)
            or _distance(np.median(core[:short], axis=0), planes) > 0):
        return None
    material = _distance(core, planes) == 0
    return bool(_distance(np.median(core, axis=0), planes) == 0
                and 2*material.sum() > broad
                and np.lib.stride_tricks.sliding_window_view(material, gap).any(axis=-1).all())


def measure_scan_rails(source, rails, connected_depths, bounds, cross_traces, planes, work, *, replay=None):
    """Read both connected rails on every registered ray through all complete interior scenes."""
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
    from .native_compartment_work import NativeCompartmentStage as Stage

    if len(bounds) < 3 or not cross_traces:
        return None
    scratch = 8192 + 512*(len(cross_traces)+len(bounds))
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_PLAN, 8192+256*len(cross_traces)*len(bounds), scratch):
        return None
    plan = rails.plan
    _, broad, gap = plan.kernels
    radius = broad + 2*gap
    length = plan.source_normal_length
    locations = []
    for scene in bounds[1:-1]:
        first, last = scene.first_complete_end, scene.last_complete_start
        traces = tuple(t for t in cross_traces if first <= t <= last)
        if (first >= last or len({spatial_support_region_index((first, last), t) for t in traces})
                != SPATIAL_SUPPORT_REGION_COUNT):
            return None
        for t in traces:
            if not 0 <= t < plan.cell_count * plan.cell_stride or (locations and t <= locations[-1][0]):
                return None
            cuts = tuple(int(side[t // plan.cell_stride]) for side in connected_depths)
            if (any(cut < radius or cut >= rows or cut+radius > length
                    for cut, rows in zip(cuts, plan.row_counts, strict=True)) or sum(cuts)+2*radius >= length):
                return None
            locations.append((t, *cuts))
    shape = (len(locations), 2, 2*radius)
    sites = math.prod(shape)
    retain = 8192 + 12*sites + 1024*len(locations)
    visits = 8192 + (512 + 32*len(planes))*sites + 256*len(cross_traces)
    peak = scratch + retain + 32768 + (256 + 16*len(planes))*sites
    if not work.reserve(Stage.STOCK_OPTICAL_RIM_CONNECTION, visits, peak, retain=retain):
        return None
    if source is None:
        if replay is None:
            raise ValueError('missing original scanner contact reads')
        pixels = _read_rgb(replay.original_rgb_hex, shape)
    else:
        pixels = np.empty((*shape, 3), dtype=np.uint16)
        for row, (t, low, high) in zip(pixels, locations, strict=True):
            row[0] = source[t, low-radius:low+radius]
            row[1] = source[t, ::-1][high-radius:high+radius]
    encoded = _rgb_bytes(pixels)
    wide = [True, True]
    for row in pixels:
        for j, patch in enumerate(row):
            side = _stock_rim(patch, plan.kernels, planes)
            if side is None:
                return ScanRailHeightRead(encoded, None)
            wide[j] &= side
    contacts = tuple((t, low-.5, length-high-.5) for t, low, high in locations)
    witness = ScanRailWitness(contacts, tuple(wide), broad, gap) if any(wide) else None
    return ScanRailHeightRead(encoded, witness)


def scanner_pair_matches(fit, witness):
    """An exterior is negative evidence only. Keep both full original position domains."""
    from .template_cross_model import CrossEvidence

    if witness is None or fit.conditional_family_ids or len(fit.direct_bindings) != 2:
        return False
    if fit.height_compatibility_px.minimum <= max(
            b-a-witness.broad+witness.gap for _, a, b in witness.contacts):
        return False
    wide = list(witness.wide_sides)
    for j, role in enumerate((BoundaryRole.TOP, BoundaryRole.BOTTOM)):
        binding = next((b for b in fit.direct_bindings if b.role == role), None)
        if (binding is None or binding.evidence != CrossEvidence.DIRECT or not binding.role_authorized
                or binding.independent_support_region_count != SPATIAL_SUPPORT_REGION_COUNT
                or not binding.trace_position_intervals_px
                or len(binding.trace_coordinates_px) != len(binding.trace_position_intervals_px)):
            return False
        domains = dict(zip(binding.trace_coordinates_px, binding.trace_position_intervals_px, strict=True))
        if len(domains) != len(binding.trace_coordinates_px):
            return False
        for t, low, high in witness.contacts:
            interval = domains.get(t)
            if interval is None or not interval.contains(high if j else low):
                return False
            # A full material flank extends beyond even the most inward
            # compatible contact, leaving the original guard unconsumed.
            inward = high-interval.minimum if j else interval.maximum-low
            wide[j] &= inward < witness.broad
    return any(wide)
