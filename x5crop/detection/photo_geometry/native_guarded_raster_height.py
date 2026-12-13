"""Measure both original aperture rims within independently delimited photos."""

from dataclasses import dataclass
import math

import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator_model import NativeOpticalRailSide
from .native_exterior_contrast import outward_stock_contacts
from .native_guarded_material_faces import guarded_face_identity
from .native_optical_exterior import OpticalExteriorPlan, _signed_cuts, replay_optical_signed_cuts
from .native_rim_types import NativeRimRayPair, NativeRimRead


@dataclass(frozen=True, slots=True)
class GuardedRasterRailRead:
    original_join_rgb: tuple[str, str]
    original_median_blocks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GuardedRasterHeightAttempt:
    physical_ordinal: int
    rails: tuple[GuardedRasterRailRead | None, GuardedRasterRailRead | None]
    rays: tuple[NativeRimRayPair, ...]
    height_px: FiniteInterval | None
    supplemental_rays: tuple[NativeRimRayPair, ...] = ()


@dataclass(frozen=True, slots=True)
class GuardedRasterHeightRead:
    attempts: tuple[GuardedRasterHeightAttempt, ...]
    observation_ids: tuple[ObservationId, ...]
    measured_height_px: FiniteInterval | None

    def __post_init__(self):
        qualified = tuple(item.height_px for item in self.attempts if item.height_px is not None)
        if ((self.measured_height_px is not None) != bool(self.observation_ids)
                or self.observation_ids and (len(self.observation_ids) != 2
                    or len(set(self.observation_ids)) != 2 or qualified != (self.measured_height_px,))):
            raise ValueError("guarded source height lost its two original aperture rims")


def _rail_contact(pixels, height, kernels, join, encoded):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    short, broad, gap = kernels
    interval = join.transverse_bridge_px
    near, far = math.floor(interval.minimum) - gap, math.ceil(interval.maximum) + gap
    if join.side_increasing:
        near, far = height - far, height - near
    rows = far + short + broad + gap
    if not 0 < near < far < rows <= height:
        return '', None
    if pixels is None:
        rgb = _read_rgb(encoded, (rows,))
    else:
        original = pixels[::-1] if join.side_increasing else pixels
        rgb = original[:rows, join.original_coordinate]
        encoded = _rgb_bytes(rgb)
    observed = join.oriented_source_rgb
    if len(observed) > rows or not np.array_equal(rgb[:len(observed)], observed):
        return encoded, None
    depths = rows - outward_stock_contacts(rgb[::-1], short, broad, gap, cut_limits=(rows - far, rows - near))
    if not len(depths):
        return encoded, None
    near, far = int(depths.min()), int(depths.max())
    prefix = near - gap
    if prefix <= gap:
        return encoded, None
    exterior = rgb[:prefix]
    minimum = tuple(map(int, exterior.min(axis=0)))
    maximum = tuple(map(int, exterior.max(axis=0)))
    if any(lo < start - NATIVE_CODE or hi > end + NATIVE_CODE
           for lo, hi, start, end in zip(minimum, maximum, join.exterior_rgb_minimum,
                                         join.exterior_rgb_maximum, strict=True)):
        return encoded, None
    return encoded, NativeOpticalRailSide((near, far), prefix, minimum, maximum)


def _local_rail(pixels, guarded, before, after, side, kernels, work, replay):
    length, height = guarded.source_shape
    joins = before.joins[side], after.joins[side]
    sites = len(joins) * height
    keep = 4096 + 12 * sites
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN, 64*sites,
                        keep + 96*height, retain=keep):
        return None, None
    preceding = (None, None) if pixels is not None else replay.original_join_rgb
    readings = tuple(_rail_contact(pixels, height, kernels, join, prior)
                     for join, prior in zip(joins, preceding, strict=True))
    encoded, rails = tuple(zip(*readings, strict=True))
    if any(rail is None for rail in rails):
        return GuardedRasterRailRead(encoded, ()), None
    low, high = (join.original_coordinate for join in joins)
    span = FiniteInterval(low, high)
    plan = OpticalExteriorPlan(guarded.source_id, guarded.lane_id, guarded.width_axis, guarded.stock_band_id,
        height, length, span, span, (), kernels, rails, 0)
    rows = max(plan.row_counts)
    stride = plan.cell_stride
    first, past = low // stride, high // stride + 1
    count = past - first
    if not 0 <= first < past <= plan.cell_count or not rows < height:
        return GuardedRasterRailRead(encoded, ()), None
    short, _, gap = kernels
    sites = count * rows
    keep = 8192 + 12 * sites
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RAILS, (224 + 4*short)*sites,
                        keep + 256*rows*min(32, count) + 64*sites, retain=keep):
        return GuardedRasterRailRead(encoded, ()), None
    if pixels is None:
        medians = replay.original_median_blocks
        cuts = replay_optical_signed_cuts(medians, plan, rows, cell_count=count)
    else:
        blocks = []
        cuts = _signed_cuts(pixels[::-1] if side else pixels, plan, rows, observed_medians=blocks,
                            cell_interval=(first, past))
        medians = tuple(blocks)
    proof = GuardedRasterRailRead(encoded, medians)
    expanded = maximum_filter1d(cuts, size=2*gap+1, axis=0, mode='constant')
    shapes, _ = label(expanded, structure=np.ones((3, 3), dtype=bool))
    roots = tuple(set(shapes[max(0, near-gap):min(rows, far+gap+1), i]) - {0}
                  for i, (near, far) in zip((0, count-1), (rail.outer_depths for rail in rails), strict=True))
    if len(roots[0]) != 1 or roots[0] != roots[1]:
        return proof, None
    connected = cuts & (shapes == next(iter(roots[0])))
    if not connected.any(axis=0).all():
        return proof, None
    lower, upper = connected.argmax(axis=0), rows-1-connected[::-1].argmax(axis=0)
    return proof, (plan, rows, first, lower, upper)


def _verify_overlapping_rail_medians(patch, patch_first, x, plan, rows, first_cell, cell_count, encoded_blocks):
    patch_left = x - patch.shape[1] // 2
    patch_right = patch_left + patch.shape[1]
    overlap = min(rows - patch_first, len(patch))
    if overlap <= 0:
        return
    stride = plan.cell_stride
    offsets = tuple(stride * index // 4 for index in (1, 2, 3))
    start = max(first_cell, patch_left // stride)
    stop = min(first_cell + cell_count, (patch_right - 1) // stride + 1)
    for cell in range(start, stop):
        columns = tuple(cell * stride + offset - patch_left for offset in offsets
                        if patch_left <= cell * stride + offset < patch_right)
        if len(columns) < 2:
            continue
        block, column = divmod(cell - first_cell, 32)
        width = min(32, cell_count - block*32)
        medians = np.frombuffer(bytes.fromhex(encoded_blocks[block]), dtype="<u2").reshape(rows, width, 3)
        reported = medians[patch_first:patch_first+overlap, column]
        sampled = patch[:overlap, columns]
        if len(columns) == 3:
            consistent = np.array_equal(reported, np.median(sampled, axis=1))
        else:
            consistent = np.all((sampled.min(axis=1) <= reported) & (reported <= sampled.max(axis=1)))
        if not consistent:
            raise ValueError("original rail medians contradict their shared aperture pixels")


def _rim_ray(pixels, x, side, rail, references, work, replay, medians):
    from .native_aperture_rim import _RimConnectionWorkBound, compare_native_rim_anchors
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    plan, rows, first_cell, lower, upper = rail
    short, broad, gap = plan.kernels
    tile = x // plan.cell_stride - first_cell
    if not 1 <= tile < len(lower) - 1:
        return NativeRimRead('', '', None)
    limit = slice(tile - 1, tile + 2)
    near, far = int(lower[limit].min()) - gap, int(upper[limit].max()) + gap
    if not 0 < near <= far < rows:
        return NativeRimRead('', '', None)
    keep = 4096 + 12 * rows
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM, 4096 + 128*rows,
                        keep + 64*rows, retain=keep):
        return NativeRimRead('', '', None, budget_limited=True)
    if pixels is not None:
        original = pixels[::-1] if side else pixels
        column = original[:rows, x]
        encoded = _rgb_bytes(column)
    else:
        encoded = replay.original_column_hex
        column = _read_rgb(encoded, (rows,))
    anchors = tuple(map(int, rows - outward_stock_contacts(column[::-1], short, broad, gap,
                                                            cut_limits=(rows-far, rows-near))))
    radius = references[-1][0]
    if not anchors or not radius <= x < plan.source_trace_length - radius:
        return NativeRimRead(encoded, '', None)
    length = plan.source_normal_length
    first, past = max(0, min(anchors)-short-2*gap), min(length, max(anchors)+3*short)
    sites = (past-first) * (2*radius+1)
    facets = sum(len(planes) for _, planes in references)
    keep = 4096 + 12*sites
    visits = (8192 + 160*sites + 128*rows + 32*(past-first)*(facets+len(anchors))
              + 128*(max(anchors)-min(anchors)+2*gap+1)*(3*short+facets))
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM, visits,
                        keep + 96*sites + 16*facets*(past-first) + 128*rows, retain=keep):
        return NativeRimRead(encoded, '', None, budget_limited=True)
    if pixels is not None:
        patch = original[first:past, x-radius:x+radius+1]
        patch_hex = _rgb_bytes(patch)
    else:
        patch_hex = replay.original_patch_hex
        patch = _read_rgb(patch_hex, (past-first, 2*radius+1))
        _verify_overlapping_rail_medians(patch, first, x, plan, rows, first_cell, len(lower), medians)
    scanner_floor = np.min(np.asarray(tuple(side.outward_rgb_minimum for side in plan.rails), dtype=np.int32),
                           axis=0) - NATIVE_CODE
    try:
        contact = compare_native_rim_anchors(column, patch, first, anchors, references, plan.kernels,
            increasing=bool(side), normal_length=length, scanner_floor=scanner_floor, work=work)
    except _RimConnectionWorkBound:
        return NativeRimRead(encoded, patch_hex, None, budget_limited=True)
    return NativeRimRead(encoded, patch_hex, contact)


def _guarded_rim_supplement(rays, low, high):
    holes = tuple(index for index, ray in enumerate(rays) if ray.top.contact is None or ray.bottom.contact is None)
    if len(holes) != SPEC.maximum_missing_lattice_steps + 1:
        return ()
    traces = tuple(ray.trace for ray in rays)
    steps = tuple(b-a for a, b in zip(traces, traces[1:]))
    stride = min(steps) // 8
    if not stride or max(steps) - min(steps) > 1:
        return ()
    cells = {peer for index in holes for peer in (index-1, index, index+1) if 0 <= peer < len(traces)}
    return tuple(sorted({traces[cell] + offset * stride for cell in cells for offset in (-2, -1, 1, 2)
                         if low <= traces[cell] + offset * stride <= high}))


def _guarded_measured_rim_height(original, extra, original_traces, template, plan):
    from .native_aperture_rim import _fit_rim_height

    rays = tuple(sorted((*original, *extra), key=lambda ray: ray.trace))
    if any(ray.top.budget_limited or ray.bottom.budget_limited for ray in rays):
        return None
    paired = tuple(ray.trace for ray in rays if ray.top.contact is not None and ray.bottom.contact is not None)
    if (len(paired) < 2 or paired[0] > original_traces[0] or paired[-1] < original_traces[-1]
            or max(b-a for a, b in zip(paired, paired[1:])) > max(b-a for a, b in zip(original_traces, original_traces[1:]))):
        return None
    return _fit_rim_height(rays, original_traces, template, plan)


def measure_guarded_raster_height(pixels, guarded, query, cross_traces, template, work, *, replay=None):
    """Plan both rims of an independently delineated photo."""
    from .native_aperture_rim import _paired_rim_height
    from .native_optical_compartments import optical_compartment_kernels

    if guarded.face_read is None:
        return None
    refs = guarded.face_read.references
    if any(reference is None for reference in refs):
        return None
    dividers = guarded.divider_reads
    pairs = guarded.width_evidence.pairs if guarded.width_evidence is not None else ()
    planning = 4096 + 128 * (len(pairs) + len(dividers) * len(cross_traces))
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN, planning, 8192 + planning):
        return None
    indices = {guarded_face_identity(query, divider): i for i, divider in enumerate(dividers, 1)}
    supported = set()
    for pair in pairs:
        walls = sorted(indices[parent] for parent in pair.evidence_group_ids)
        if walls[0] + 1 == walls[1]:
            supported.add(walls[1])
    if not pairs:
        roles = guarded.face_read.roles(len(dividers) + 1, guarded.direction)
        complete_faces = {(plan.divider_ordinal, plan.increasing_side_dark)
                          for plan, face in guarded.face_read.connected_faces
                          if (plan.role_index(len(dividers) + 1, guarded.direction), plan.original_edge_id) in roles
                          and tuple(sample.trace for sample in face.samples) == query.trace_positions_px}
        supported.update(ordinal for ordinal in range(2, len(dividers) + 1)
                         if (ordinal - 1, False) in complete_faces and (ordinal, True) in complete_faces)
    references = tuple((reference.radius_px, np.asarray(reference.planes)) for reference in refs)
    kernels = optical_compartment_kernels(query)
    _, broad, gap = kernels
    halo = 2*(broad+gap) + references[-1][0]
    attempts = []
    for ordinal in sorted(supported):
        before, after = dividers[ordinal-2:ordinal]
        low, high = before.plan.read_interval[1] + halo, after.plan.read_interval[0] - halo
        traces = tuple(trace for trace in cross_traces if low <= trace <= high)
        if len(traces) < 2*SPEC.maximum_missing_lattice_steps + 3:
            continue
        if replay is not None and len(attempts) >= len(replay.attempts):
            raise ValueError("guarded source height lost a measured short-axis scope")
        saved = None if replay is None else replay.attempts[len(attempts)]
        reads = tuple(_local_rail(pixels, guarded, before, after, side, kernels, work,
                                  None if saved is None else saved.rails[side]) for side in (0, 1))
        records, rails = tuple(zip(*reads, strict=True))
        rays = extra = ()
        height = None
        if all(rail is not None for rail in rails):
            def measure_ray_set(positions, previous):
                if previous is not None and tuple(ray.trace for ray in previous) != positions:
                    raise ValueError("guarded source height changed its original or supplemental traces")
                result = []
                for index, trace in enumerate(positions):
                    prior = (None, None) if previous is None else (previous[index].top, previous[index].bottom)
                    top, bottom = tuple(_rim_ray(pixels, trace, side, rail, references, work, prior[side],
                                                records[side].original_median_blocks)
                                         for side, rail in enumerate(rails))
                    result.append(NativeRimRayPair(trace, top, bottom))
                return tuple(result)

            rays = measure_ray_set(traces, None if saved is None else saved.rays)
            if not any(ray.top.budget_limited or ray.bottom.budget_limited for ray in rays):
                height = _paired_rim_height(rays, traces, template, rails[0][0],
                                            require_unpaired_consistency=True)
                planned = () if height is not None else _guarded_rim_supplement(rays, low, high)
                if planned and work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN,
                        4096 + 256 * len(planned)**2, 4096 + 256 * len(planned)):
                    extra = measure_ray_set(planned, None if saved is None else saved.supplemental_rays)
                    height = _guarded_measured_rim_height(rays, extra, traces, template, rails[0][0])
        attempts.append(GuardedRasterHeightAttempt(ordinal, records, rays, height, extra))
    qualified = tuple(attempt for attempt in attempts if attempt.height_px is not None)
    if len(qualified) == 1 and not work.exhausted:
        selected, = qualified
        identities = tuple(ObservationId(f'{query.query_id}:native-guarded-rim:{selected.physical_ordinal}:{role}')
                           for role in ('top', 'bottom'))
        result = GuardedRasterHeightRead(tuple(attempts), identities, selected.height_px)
    else:
        result = GuardedRasterHeightRead(tuple(attempts), (), None)
    if pixels is None and replay != result:
        raise ValueError("guarded source height changed original rails, aperture reads or fitted uncertainty")
    return result
