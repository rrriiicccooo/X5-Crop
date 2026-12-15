"""Measure both original aperture rims within independently delimited photos."""

from dataclasses import dataclass, replace
import math

import numpy as np
from scipy.ndimage import label, maximum_filter1d

from ...domain import FiniteInterval, ObservationId
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_compartment_work import NativeCompartmentStage
from .native_contact_separator_model import NativeOpticalRailSide
from .native_exterior_contrast import outward_stock_contacts
from .native_optical_exterior import OpticalExteriorPlan, _signed_cuts, replay_optical_signed_cuts
from .native_rim_types import NativeApertureRimContact, NativeRimRayPair, NativeRimRead


@dataclass(frozen=True, slots=True)
class GuardedRasterRailRead:
    original_join_rgb: tuple[str, str]
    original_median_blocks: tuple[str, ...]
    missing_cell_rgb: str = ''


@dataclass(frozen=True, slots=True)
class GuardedRimConnection:
    trace: int
    increasing: bool
    anchor_depths: tuple[int, ...]
    attached_cuts: tuple[tuple[int, int], ...]
    contact: NativeApertureRimContact


@dataclass(frozen=True, slots=True)
class GuardedRasterHeightAttempt:
    physical_ordinal: int
    rails: tuple[GuardedRasterRailRead | None, GuardedRasterRailRead | None]
    rays: tuple[NativeRimRayPair, ...]
    height_px: FiniteInterval | None
    supplemental_rays: tuple[NativeRimRayPair, ...] = ()
    original_connections: tuple[GuardedRimConnection, ...] = ()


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


def _connected_exterior_departures(patch, rails, kernels):
    """A full-width exact scanner strip, directly attached to the original TIFF exterior."""
    short, broad, gap = kernels
    exterior = rails[0].outward_rgb_minimum
    if any(rail.outward_rgb_minimum != exterior or rail.outward_rgb_maximum != exterior for rail in rails):
        return ()
    same = np.all(patch == exterior, axis=2)
    if not same[0].all() or same.all(axis=0).any():
        return ()
    # The last uninterrupted column from the TIFF end must terminate
    # in an unbroken transverse strip. Every column must leave together.
    depth = int((~same).argmax(axis=0).max())
    if (not broad+gap <= depth <= len(patch)-broad-2*gap or not same[depth-2*gap-1:depth].all()
            or same[depth:depth+gap+1].any()):
        return ()
    # The entire transition from exact exterior to a signed step must
    # remain in the original gap. Preserve every full-column contact.
    def supported(cut):
        step = np.subtract(patch[cut-1], patch[cut], dtype=np.int32)
        if not np.all(np.any(step > NATIVE_CODE, axis=1)):
            return False
        inside = patch[cut+gap:cut+gap+short]
        if not np.all(np.subtract(exterior, inside.max(axis=0), dtype=np.int32) > NATIVE_CODE):
            return False
        for length in (short, broad):
            outside = patch[cut-gap-length:cut-gap].sum(axis=0, dtype=np.int64)
            film = patch[cut+gap:cut+gap+length].sum(axis=0, dtype=np.int64)
            if not np.all(outside-film > length*NATIVE_CODE):
                return False
        return True

    reads = tuple(cut for cut in range(depth, depth+gap+1) if supported(cut))
    return reads if reads and reads[-1]-reads[0]+1 == len(reads) else ()


def _dense_missing_cell(pixels, side, proof, plan, first, cuts, work, replay):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes

    rows, count = cuts.shape
    missing = np.flatnonzero(~cuts.any(axis=0))
    if len(missing) != 1 or not 0 < missing[0] < count - 1:
        return proof, cuts
    column = int(missing[0])
    stride = plan.cell_stride
    short, broad, gap = plan.kernels
    if stride % 4:
        return proof, cuts
    sites = rows * stride
    keep = 4096 + 12 * sites
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RAILS, 256 * sites,
                        keep + 128 * sites + 64 * rows * count, retain=keep):
        return proof, cuts
    start = (first + column) * stride
    if pixels is None:
        encoded = replay.missing_cell_rgb
        patch = _read_rgb(encoded, (rows, stride))
    else:
        original = pixels[::-1] if side else pixels
        patch = original[:rows, start:start + stride]
        encoded = _rgb_bytes(patch)
    # The extra read must be the same physical cell as the three
    # previously registered rays, including the failed observation.
    block, index = divmod(column, 32)
    width = min(32, count - 32 * block)
    recorded = np.frombuffer(bytes.fromhex(proof.original_median_blocks[block]), dtype='<u2').reshape(rows, width, 3)
    if not np.array_equal(recorded[:, index], np.median(patch[:, np.arange(1, 4) * stride // 4], axis=1)):
        raise ValueError('dense scanner cell changed its original three-ray medians')
    proof = GuardedRasterRailRead(proof.original_join_rgb, proof.original_median_blocks, encoded)
    # A sparse three-ray median may lie entirely on film lettering. Read
    # the whole cell and require the same signed contact at *both* central
    # order statistics. No interpolated colour and no borrowed neighbour.
    middle = (stride // 2 - 1, stride // 2)
    ordered = np.partition(patch, middle, axis=1)
    contacts = [outward_stock_contacts(ordered[::-1, i].astype(np.int32), short, broad, gap)
                for i in middle]
    cuts[rows - np.intersect1d(*contacts), column] = True
    if not cuts[:, column].any() and work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RAILS,
            4096 + 64*sites + 32*stride*(gap+1)*(short+broad), keep + 128*sites + 64*rows*count):
        for cut in _connected_exterior_departures(patch, plan.rails, plan.kernels):
            cuts[cut, column] = True
    return proof, cuts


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
    return measured_rail_span(pixels, plan, low, high, side, work, replay, encoded)


def measured_rail_span(pixels, plan, low, high, side, work, replay, encoded):
    """Connect both independently signed endpoints through all intervening scan cells."""
    height, kernels, rails = plan.source_normal_length, plan.kernels, plan.rails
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
    proof, cuts = _dense_missing_cell(pixels, side, proof, plan, first, cuts, work, replay)
    expanded = maximum_filter1d(cuts, size=2*gap+1, axis=0, mode='constant')
    shapes, _ = label(expanded, structure=np.ones((3, 3), dtype=bool))
    roots = tuple(set(shapes[max(0, near-gap):min(rows, far+gap+1), i]) - {0}
                  for i, (near, far) in zip((0, -1), (rail.outer_depths for rail in rails), strict=True))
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


def _rim_ray(pixels, x, side, rail, references, work, replay, medians, *, terminal_planes=None):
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
    reach = short if terminal_planes is None else broad
    first, past = max(0, min(anchors)-short-2*gap), min(length, max(anchors)+3*reach)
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
    if terminal_planes is not None:
        from .native_guarded_terminal_height import terminal_rim_contact

        contact, limited = terminal_rim_contact(column, patch, first, anchors, references, terminal_planes,
                                               plan, bool(side), scanner_floor, work)
        return NativeRimRead(encoded, patch_hex, contact, budget_limited=limited)
    try:
        contact = compare_native_rim_anchors(column, patch, first, anchors, references, plan.kernels,
            increasing=bool(side), normal_length=length, scanner_floor=scanner_floor, work=work)
    except _RimConnectionWorkBound:
        return NativeRimRead(encoded, patch_hex, None, budget_limited=True)
    return NativeRimRead(encoded, patch_hex, contact)


def _connected_rim_contact(trace, increasing, read, rail, references, planes, work):
    """Follow raw stock from every admissible rail anchor to a literal scene flank."""
    from .native_aperture_rim import _RimConnectionWorkBound, native_rim_rgb_profiles
    from .native_clipped_optical_ordinals import _read_rgb
    from .native_contact_spectral_faces import spectral_face_contrast
    from .native_film_material import _distance

    plan, rows, first_cell, lower, upper = rail
    short, broad, gap = plan.kernels
    radius = references[-1][0]
    width = 2 * radius + 1
    depth = len(read.original_patch_hex) // (12 * width)
    sites = depth * (2*gap+1)
    facets = sum(len(group) for _, group in references)
    visits = (8192 + 160*rows + 160*width*depth + (96+16*len(planes))*sites
              + 32*sites*max(0, depth-2*short+1)
              + 128*depth*(3*short+facets))
    keep = 4096 + 128*depth
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_CONNECTION, visits,
                        keep + 128*rows + 96*width*depth + (96+24*len(planes))*sites, retain=keep):
        raise _RimConnectionWorkBound
    tile = trace // plan.cell_stride - first_cell
    limit = slice(tile - 1, tile + 2)
    near, far = int(lower[limit].min()) - gap, int(upper[limit].max()) + gap
    column = _read_rgb(read.original_column_hex, (rows,))
    anchors = tuple(sorted(map(int, rows - outward_stock_contacts(
        column[::-1], short, broad, gap, cut_limits=(rows-far, rows-near)))))
    if not anchors or radius < gap or anchors[0] < short + 2*gap:
        return None
    first = anchors[0] - short - 2*gap
    if first + depth != anchors[-1] + 3*short:
        return None
    patch = _read_rgb(read.original_patch_hex, (depth, width))
    overlap = min(rows-first, depth)
    if overlap <= 0 or not np.array_equal(column[first:first+overlap], patch[:overlap, radius]):
        return None
    raw = _distance(patch[:, radius-gap:radius+gap+1], planes) == 0
    profiles = native_rim_rgb_profiles(patch, references)
    floor = np.min(np.asarray(tuple(r.outward_rgb_minimum for r in plan.rails), dtype=np.int32), axis=0) - NATIVE_CODE
    cuts, strengths, attached, starts = [], [], [], []
    for at in range(short, depth-short+1):
        strengths_at = tuple(spectral_face_contrast(profile[at-short:at+short], gap, short, group, 1)
                             for profile, (_, group) in zip(profiles, references, strict=True))
        if any(s is None for s in strengths_at) or any(
                not np.all(np.median(profile[at:at+w], axis=0) < floor)
                for profile in (*profiles, patch[:, radius]) for w in (gap, short)):
            continue
        cuts.append(first + at)
        strengths.append(min(strengths_at))
        # The path from the scanner cannot cross the scene and loop back
        # through another stock-coloured area behind the proposed cut.
        labels, _ = label(raw[:at])
        roots = set.intersection(*(set(labels[k-first-gap:k-first+gap+1].flat) - {0} for k in anchors))
        if len(roots) != 1:
            continue
        root, = roots
        columns = (labels[at-gap:at] == root).all(axis=0) & ~raw[at:at+gap].any(axis=0)
        if columns.any():
            starts.append(first + int(np.nonzero(labels == root)[0].min()))
            attached.extend((first + at, trace + int(i) - gap) for i in np.flatnonzero(columns))
    # Every attached cut must fit *every* anchor's two-sided window.
    # Retain the wider contiguous spectral range for uncertainty, even
    # where a neighbouring cut lacks a literal attachment.
    if (not any(x == trace for _, x in attached) or cuts[-1] - cuts[0] + 1 != len(cuts)
            or cuts[0] < anchors[-1] + gap or attached[-1][0] > anchors[0] + 2*short):
        return None
    length = plan.source_normal_length
    lo, hi = (length-cuts[-1]-1., length-cuts[0]) if increasing else (cuts[0]-1., cuts[-1])
    contact = NativeApertureRimContact(FiniteInterval(lo, hi), (min(starts), attached[-1][0]), (), min(strengths))
    return GuardedRimConnection(trace, increasing, anchors, tuple(attached), contact)


def _guarded_rim_supplement(rays, low, high, *, pending_only=False):
    holes = tuple(index for index, ray in enumerate(rays) if ray.top.contact is None or ray.bottom.contact is None)
    if not pending_only and len(holes) <= SPEC.maximum_missing_lattice_steps:
        return ()
    if len(holes) > SPEC.maximum_missing_lattice_steps + 1:
        # The combined plan needs an original pair and an observed opposite
        # face at every hole. It cannot reconstruct a wholly missing ray.
        if len(holes) == len(rays) or any(
                (ray.top.contact is None and ray.bottom.contact is None)
                or any(not read.original_patch_hex for read in (ray.top, ray.bottom) if read.contact is None)
                for ray in rays):
            return ()
    traces = tuple(ray.trace for ray in rays)
    steps = tuple(b-a for a, b in zip(traces, traces[1:]))
    stride = min(steps) // 8
    if not stride or max(steps) - min(steps) > 1:
        return ()
    cells = holes if pending_only else {peer for index in holes for peer in (index-1, index, index+1) if 0 <= peer < len(traces)}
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


def _measure_missing_rim_contacts(rays, missing, rails, references, planes, work, connections, *, allow_partial):
    """Keep each verified original contact. A budget refusal is never a negative measurement."""
    from .native_aperture_rim import _RimConnectionWorkBound

    repaired = {}
    for trace, side, read in missing:
        try:
            link = _connected_rim_contact(trace, bool(side), read, rails[side], references, planes, work)
        except _RimConnectionWorkBound:
            return None
        if link is None:
            if not allow_partial:
                return None
            continue
        connections.append(link)
        repaired[trace, side] = replace(read, contact=link.contact)
    return tuple(NativeRimRayPair(ray.trace, repaired.get((ray.trace, 0), ray.top),
                                  repaired.get((ray.trace, 1), ray.bottom)) for ray in rays)


def _delineated_photos(face_read, pairs, count):
    # IDs are assigned only to connected cores in the source's own scope.
    # Reallocating one per planned wall can invent IDs for failed cores or
    # pick up allocations left by a different report in the same worker.
    indices, materials = {}, {}
    for plan, face in face_read.connected_faces:
        ordinal, material = plan.divider_ordinal, face.material_group_id
        if (not 1 <= ordinal < count or indices.setdefault(material, ordinal) != ordinal
                or materials.setdefault(ordinal, material) != material):
            raise ValueError("guarded height changed the original material-to-divider mapping")
    supported = set()
    for pair in pairs:
        if any(parent not in indices for parent in pair.evidence_group_ids):
            raise ValueError("guarded height lost an original width parent")
        first, last = sorted(indices[parent] for parent in pair.evidence_group_ids)
        if first + 1 == last:
            supported.add(last)
    return supported


def measure_guarded_raster_height(pixels, guarded, query, cross_traces, template, work, *, replay=None):
    """Plan both rims of an independently delineated photo."""
    from .native_optical_compartments import optical_compartment_kernels

    if guarded.face_read is None:
        return None
    refs = guarded.face_read.references
    if any(reference is None for reference in refs):
        return None
    dividers = guarded.divider_reads
    pairs = guarded.width_evidence.pairs if guarded.width_evidence is not None else ()
    planning = 4096 + 128 * (len(pairs) + len(guarded.face_read.plans) + len(dividers) * len(cross_traces))
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN, planning, 8192 + planning):
        return None
    supported = _delineated_photos(guarded.face_read, pairs, len(dividers)+1)
    if not pairs:
        roles = guarded.face_read.roles(len(dividers) + 1, guarded.direction)
        complete_faces = {(plan.divider_ordinal, plan.increasing_side_dark)
                          for plan, face in guarded.face_read.connected_faces
                          if (plan.role_index(len(dividers) + 1, guarded.direction), plan.original_edge_id) in roles
                          and tuple(sample.trace for sample in face.samples) == query.trace_positions_px}
        supported.update(ordinal for ordinal in range(2, len(dividers) + 1)
                         if (ordinal - 1, False) in complete_faces and (ordinal, True) in complete_faces)
    kernels = optical_compartment_kernels(query)

    def read_side(before, after, side, previous):
        return _local_rail(pixels, guarded, before, after, side, kernels, work, previous)

    scopes = []
    for ordinal in sorted(supported):
        before, after = dividers[ordinal-2:ordinal]
        scopes.append((ordinal, before.plan.read_interval[1], after.plan.read_interval[0], before, after))
    return measure_signed_rim_scopes(pixels, query, cross_traces, template, work, scopes, read_side,
                                     refs, guarded.stock_reference.planes, kernels, replay)


def measure_signed_rim_scopes(pixels, query, cross_traces, template, work, scopes, read_side,
                              refs, stock_planes, kernels, replay):
    from .native_aperture_rim import _paired_rim_height

    references = tuple((reference.radius_px, np.asarray(reference.planes)) for reference in refs)
    _, broad, gap = kernels
    halo = 2*(broad+gap) + references[-1][0]
    attempts = []
    for ordinal, start, stop, before, after in scopes:
        low, high = start + halo, stop - halo
        traces = tuple(trace for trace in cross_traces if low <= trace <= high)
        if len(traces) < 2*SPEC.maximum_missing_lattice_steps + 3:
            continue
        if replay is not None and len(attempts) >= len(replay.attempts):
            raise ValueError("guarded source height lost a measured short-axis scope")
        saved = None if replay is None else replay.attempts[len(attempts)]
        reads = tuple(read_side(before, after, side, None if saved is None else saved.rails[side]) for side in (0, 1))
        records, rails = tuple(zip(*reads, strict=True))
        rays = extra = ()
        connections = []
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
                missing = tuple((ray.trace, side, r) for ray in rays for side, r in enumerate((ray.top, ray.bottom))
                                if r.contact is None)
                # Preserve the existing small-gap plan. For longer stretches of
                # one-sided hits, recheck the original columns before extra rays.
                combined = bool(planned) and sum(ray.top.contact is None or ray.bottom.contact is None
                                                for ray in rays) > SPEC.maximum_missing_lattice_steps + 1
                measured = rays
                if (height is None and (not planned or combined) and missing and not work.exhausted
                        and all(r.original_patch_hex for _, _, r in missing)):
                    measured = _measure_missing_rim_contacts(rays, missing, rails, references,
                        np.asarray(stock_planes), work, connections, allow_partial=combined)
                    if measured is not None and len(connections) == len(missing):
                        height = _paired_rim_height(measured, traces, template, rails[0][0],
                                                    require_unpaired_consistency=True)
                        planned = ()
                    elif combined and measured is not None:
                        planned = _guarded_rim_supplement(measured, low, high, pending_only=True)
                fit_count = len(planned) + (len(rays) if combined else 0)
                if (planned and measured is not None and not work.exhausted
                        and work.reserve(NativeCompartmentStage.STOCK_OPTICAL_RIM_PLAN,
                                         4096 + 256 * fit_count**2, 4096 + 256 * fit_count)):
                    extra = measure_ray_set(planned, None if saved is None else saved.supplemental_rays)
                    height = _guarded_measured_rim_height(measured, extra, traces, template, rails[0][0])
        attempts.append(GuardedRasterHeightAttempt(ordinal, records, rays, height, extra, tuple(connections)))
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
