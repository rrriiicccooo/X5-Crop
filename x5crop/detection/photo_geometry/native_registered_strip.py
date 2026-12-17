"""Recheck a registered stock partition against both measured, nonuniform scanner ends."""

from dataclasses import dataclass, replace
import math

import numpy as np

from .model import BoundaryRole, NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC, SPATIAL_SUPPORT_REGION_COUNT
from .native_aperture_raster import _scene_candidate_cells
from .native_aperture_rim import NativeRimHeightRead
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import _interior_scene_plan
from .native_paired_partition_texture import _regional_chains
from .native_registered_contacts import RegisteredStripContacts, measure_registered_contacts
from .native_separated_partition import _donor
from .native_separated_rim import measure_enclosed_height
from .native_terminal_strip_texture import TerminalStripTexture, _screen_cells, _separate_photos


@dataclass(frozen=True, slots=True)
class RegisteredStripRead:
    donor_rgb_hex: str
    exterior_rgb_hex: str = ""
    texture: TerminalStripTexture | None = None
    regional_chains: tuple[tuple[int, ...], ...] = ()
    rim: NativeRimHeightRead | None = None
    fronts: RegisteredStripContacts | None = None

    def __post_init__(self):
        if (not self.donor_rgb_hex or self.texture is not None and not self.exterior_rgb_hex
                or (self.rim is not None or self.fronts is not None) and not self.regional_chains):
            raise ValueError("registered strip lost its original film, exterior or scene chain")
        if self.regional_chains:
            texture = self.texture
            if (texture is None or not texture.chain or texture.material_lines or texture.transverse
                    or len(self.regional_chains) != 2*SPATIAL_SUPPORT_REGION_COUNT
                    or any(len(chain) != len(texture.chain) or any(not 0 <= i < len(texture.confirmed)
                        or texture.confirmed[i].region != j//2 for i in chain)
                        for j, chain in enumerate(self.regional_chains))):
                raise ValueError("registered strip requires both orders in every original region")


def _exterior(source, ends, radius, stock_limit, work, scratch, saved):
    """Only the original outer profiles can supply background, never a proposed photo."""
    rows = sum(len(p.outer_rows) for end in ends for p in end.profiles)
    size = rows*(2*radius+1)
    keep = 8192+12*size
    if not rows or not work.reserve(Stage.TERMINAL_CONTENT, 8192+128*size, scratch+keep+128*size, retain=keep):
        return "", None
    if source is None:
        if saved is None:
            raise ValueError("registered strip lost its scanner samples")
        encoded = saved.exterior_rgb_hex
        pixels = _read_rgb(encoded, (rows, 2*radius+1))
    else:
        pixels = np.concatenate([field[:len(p.outer_rows), ray.trace-radius:ray.trace+radius+1]
            for field, end in zip((source, source[::-1]), ends, strict=True)
            for ray, p in zip(end.plan.rays, end.profiles, strict=True)])
        encoded = _rgb_bytes(pixels)
    medians = np.median(pixels, axis=1)
    if not np.array_equal(medians, np.concatenate([p.outer_rows for end in ends for p in end.profiles])):
        raise ValueError("registered scanner recheck changed its original median")
    inside = np.max([np.max(p.inner_rows, axis=0) for end in ends for p in end.profiles], axis=0)
    low = pixels.min(axis=(0, 1)).astype(np.int32)
    if (np.any(low <= np.maximum(stock_limit, inside+NATIVE_CODE))
            or any(max(p.outer_rows[0]) < 65535-NATIVE_CODE for end in ends for p in end.profiles)):
        return encoded, None
    return encoded, (medians.min(axis=0)-NATIVE_CODE, pixels.max(axis=(0, 1)))


def measure_registered_strip(source, shape, query, occupancy, inventory, walls, stock, template, roles,
                             ends, cross_traces, work, *, intervals, medians, replay=None):
    parts = inventory.geometry.compartments
    count = len(parts)
    if (stock.sample_radius != 0 or count < 3 or count != template.count or len(walls) != count-1
            or inventory.geometry.unassigned or inventory.shared_wall_cells or roles.direction != 1
            or roles.verified_terminal_scenes or roles.original_scene_rays or roles.paired_scene_parents
            or any(len(w.optical_sides) != 2 for w in walls)
            or tuple(e.plan.role for e in ends) != (BoundaryRole.START, BoundaryRole.END)
            or ends[0].plan.observation_id == ends[1].plan.observation_id
            or any(not template.frame_width_px.minimum <= p.source_normal_extent_px.width <= template.pitch_px.maximum
                   or p.source_normal_extent_px != q.source_normal_extent_px
                   for p, q in zip(parts, roles.compartments, strict=True))):
        return None
    traces = query.trace_positions_px
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum)-1)//2
    if any(e.plan.radius != radius or tuple(r.trace for r in e.plan.rays) != traces
           or len(e.profiles) != len(traces) for e in ends):
        return None
    n, k = occupancy.occupied_cell_count, len(traces)
    scratch = 32768+1024*n+65536*count*k+4096*len(stock.planes)
    charge = 16384+512*(n*(2*k+1)+32*count*k+len(stock.normal_windows))
    if not work.reserve(Stage.GUARDED_SCENE_RAYS, charge, scratch):
        return None
    donor, planes, limit = _donor(source, shape, query, stock, work, scratch, replay, point_reference=True)
    if not donor:
        return None
    read = RegisteredStripRead(donor)
    if not planes:
        return read
    scratch += 256*sum(map(len, planes[1:]))
    encoded, exterior = _exterior(source, ends, radius, limit, work, scratch, replay)
    read = replace(read, exterior_rgb_hex=encoded)
    if exterior is None:
        return read
    cells = _scene_candidate_cells(occupancy, (), query, source_limits=(0, shape[0]))
    lattice = tuple(sorted((*traces, *((a+b)//2 for a, b in zip(traces, traces[1:]) if b-a > 1))))
    plan = _interior_scene_plan(parts, cells, lattice, both_extremes=True)
    if len({item[0] for item in plan}) != count:
        return read
    batch = _screen_cells(source, plan, inventory, planes, limit, exterior[0], query, work, scratch,
                          None if replay is None else replay.texture)
    if batch is None:
        return read
    guard = SPEC.local_window_px(query.boundary_axis_scale_px_per_mm.maximum)//2
    width = template.frame_width_px
    texture = _separate_photos(*batch, count, width, shape[1], guard)
    read = replace(read, texture=texture)
    if not texture.chain:
        return read
    maximum = width.maximum/math.cos(math.radians(SPEC.maximum_measurable_line_angle_degrees))
    chains = _regional_chains(texture.confirmed, count, maximum, shape[1], guard)
    if not chains:
        return read
    sides = tuple(s for w in walls for s in w.optical_sides)
    ceiling = tuple(map(int, np.max([exterior[1], *(s.outward_rgb_maximum for s in sides)], axis=0)))
    rim = measure_enclosed_height(source, shape, query, template, cross_traces, 1,
        parts[0].source_normal_extent_px, sides, ceiling, planes[0], work,
        None if replay is None else replay.rim, interior=True, transverse=True)
    fronts = measure_registered_contacts(source, shape, query, template, walls, ends, intervals, medians,
        planes[0], limit, work, None if replay is None else replay.fronts)
    return replace(read, regional_chains=chains, rim=rim, fronts=fronts)
