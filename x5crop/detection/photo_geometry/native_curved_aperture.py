"""Measure a non-affine photographic aperture from leading stock and scene."""

from dataclasses import dataclass

import numpy as np
from scipy.ndimage import label

from ...domain import Box, FiniteInterval
from .model import NATIVE_CODE, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_aperture_leader_connection import _occupied_cells
from .native_aperture_terminals import NativeTerminalSceneWitness
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_cross_support import _signed_flank_contrast
from .native_photo_material_membership import _pack, _unpack


@dataclass(frozen=True, slots=True)
class NativeApertureLeadTrack:
    trace: int
    original_column: int
    first_row: int
    rgb_minimum: tuple[int, int, int]
    rgb_maximum: tuple[int, int, int]


@dataclass(frozen=True)
class NativeApertureOpticalMasks:
    signed_masks: tuple[tuple[int, str], ...]
    stock_mask: str
    scene_mask: str
    lead_tracks: tuple[NativeApertureLeadTrack, ...]


@dataclass(frozen=True)
class CurvedApertureRead:
    normal_interval: tuple[int, int]
    optical_read_interval: tuple[int, int]
    stock_rgb_minimum: tuple[int, int, int]
    stock_rgb_maximum: tuple[int, int, int]
    scale_contact_ranges_px: tuple[tuple[int, FiniteInterval], ...]
    source_column_intervals: tuple[tuple[int, FiniteInterval], ...]
    scene_witnesses: tuple[NativeTerminalSceneWitness, ...]
    masks: NativeApertureOpticalMasks


@dataclass(frozen=True, slots=True)
class CurvedApertureAttempt:
    ray_contact_rows: tuple[int, ...] = ()
    scene_columns: tuple[int, int] | None = None
    read: CurvedApertureRead | None = None


@dataclass(frozen=True, slots=True)
class _FrontPlan:
    traces: tuple[int, ...]
    normal_reach: int
    transverse_radius: int
    widths: tuple[int, int]
    read_first: int
    exterior_past: int
    terminal_past: int
    divider_first: int
    transverse: int


def _front_plan(query, terminal, divider, transverse):
    if terminal.front.plan.increasing_side:
        return None
    scale = query.boundary_axis_scale_px_per_mm.maximum
    reach = SPEC.broad_material_window_px(scale)
    short, long = SPEC.transition_gap_px(scale), SPEC.local_window_px(scale) // 2
    radius = (SPEC.local_window_px(query.trace_axis_scale_px_per_mm.maximum) - 1) // 2
    traces = query.trace_positions_px
    inward = max(position for _, position in terminal.front.contacts) + 2 * reach
    exterior_past = terminal.front.plan.normal_interval[1]
    divider_first = divider.plan.read_interval[0]
    if (not traces or not short < long or not radius <= traces[0] < traces[-1] < transverse - radius
            or not inward + reach < exterior_past < terminal.read_interval[1] < divider_first):
        return None
    return _FrontPlan(traces, reach, radius, (short, long), inward, exterior_past,
                      terminal.read_interval[1], divider_first, transverse)


def _reserve_front_traces(work, plan, inventory):
    sites = (plan.terminal_past - plan.read_first + plan.normal_reach) * len(plan.traces)
    return work.reserve(NativeCompartmentStage.APERTURE_FRONT_TRACES, 40 * sites + 256 * inventory,
                        48 * sites + 256 * inventory + 8192)


def _collar(query, plan, rows, occupancy):
    if (len(rows) != len(plan.traces)
            or any(not plan.exterior_past < row < plan.terminal_past for row in rows)):
        return None
    first = min(rows) - plan.normal_reach
    optical_past = max(rows) + 2 * plan.widths[1] + 1
    last_contact = max(rows) + plan.normal_reach
    if not plan.read_first < first < last_contact < plan.divider_first:
        return None
    cells = _occupied_cells(occupancy, query, Box(plan.traces[0], last_contact,
                            plan.traces[-1] + 1, plan.divider_first))
    groups = tuple(tuple(sorted((cell for cell in cells if cell.spatial_region == region),
                   key=lambda cell: (cell.box.bottom, cell.box.left))) for region in range(3))
    if not all(groups):
        return None
    past = max(last_contact + plan.normal_reach, *(group[0].box.bottom for group in groups))
    if not optical_past <= past < plan.divider_first:
        return None
    return first, optical_past, past, groups


def _reserve_front_collar(work, terminal, plan, first, optical_past, inventory):
    optical_sites = (optical_past - first) * plan.transverse
    lead_sites = tuple((first - position - 2 * plan.normal_reach + 2) * (2 * plan.transverse_radius + 1)
                       for _, position in terminal.front.contacts)
    scratch = 96 * optical_sites + 16 * max(lead_sites) + 256 * inventory
    if not work.reserve(NativeCompartmentStage.APERTURE_FRONT_NEIGHBORHOOD,
                        160 * optical_sites + 32 * sum(lead_sites), scratch):
        return None
    return scratch


def _reserve_front_scene(work, plan, normal_sites, columns, inventory, scratch):
    sites = normal_sites * (columns[1] - columns[0])
    retained = 8192 + 512 * plan.transverse
    return work.reserve(NativeCompartmentStage.APERTURE_FRONT_SCENE, 48 * sites + 256 * inventory,
                        scratch + 32 * sites + retained, retain=retained)


def _outside_stock(rgb, lower, upper):
    original = rgb.astype(np.int32)
    return np.maximum(lower - original, original - upper).max(axis=2)


def _one_component(components, traces, points, window):
    possible = [
        set(components[max(0, center-window):center + window + 1, trace]) - {0}
        for trace, center in zip(traces, points, strict=True)
    ]
    matched = set.intersection(*possible)
    return next(iter(matched)) if len(matched) == 1 else None


def _project_component(mask, traces, ends, first, width):
    measured, _ = label(mask)
    centers = [value - first - width for value in ends]
    component = _one_component(measured, traces, centers, 2 * width)
    if component is None:
        return None
    y = first + width - .5 + np.arange(len(mask), dtype=float)
    lattice = measured == component
    supported = lattice.any(axis=0)
    lower_by_column = np.where(supported, y[np.argmax(lattice, axis=0)], np.nan)
    upper_by_column = np.where(supported, y[len(y) - 1 - np.argmax(lattice[::-1], axis=0)], np.nan)
    return supported, lower_by_column, upper_by_column


def _contact_columns(signed_contacts):
    supported = signed_contacts[0][0] & signed_contacts[1][0]
    return (supported,
            np.fmin(signed_contacts[0][1], signed_contacts[1][1]),
            np.fmax(signed_contacts[0][2], signed_contacts[1][2]))


def _scene_component(scene, candidates, *, first, past, scene_left, scene_right):
    witnesses = []
    for group in candidates:
        witnessed = {}
        for witness in group:
            if witness.box.bottom > past:
                break
            if not scene_left <= witness.box.left < witness.box.right <= scene_right:
                continue
            cell = scene[witness.box.top-first:witness.box.bottom-first,
                         witness.box.left-scene_left:witness.box.right-scene_left]
            scene_id = int(cell[0, 0])
            if scene_id and np.all(cell == scene_id):
                witnessed.setdefault(scene_id, witness)
        witnesses.append(witnessed)
    components = set.intersection(*(set(rows) for rows in witnesses))
    if len(components) != 1:
        return None
    component, = components
    return component, tuple(rows[component] for rows in witnesses)


def _measure_contact_limits(support, lo, hi, stock_labels, stock_id, scene_labels, scene_id, *,
                            first, scene_left, short, long):
    found = []
    for column in np.flatnonzero(support):
        bottom = int(np.floor(lo[column])) - first
        top = int(np.ceil(hi[column])) - first
        if not long <= bottom <= top < scene_labels.shape[0] - long:
            continue
        material = stock_labels[bottom-long:bottom-short+1, column]
        scene = scene_labels[top+short:top+long+1, column-scene_left]
        if np.any(material == stock_id) and np.any(scene == scene_id):
            found.append((int(column), FiniteInterval(float(lo[column]), float(hi[column]))))
    return tuple(found)


def _component_extent(signed_contacts, widths, columns):
    return tuple((width, FiniteInterval(float(min(minima[columns])), float(max(maxima[columns]))))
        for width, (_, minima, maxima) in zip(widths, signed_contacts, strict=True))


def _validate_read(proof, plan, terminal, rows, scene_columns, collar):
    traces, reach, radius = plan.traces, plan.normal_reach, plan.transverse_radius
    short, long = plan.widths
    first, optical_past, past, groups = collar
    masks = proof.masks
    if any(not 0 <= low <= high <= 65535 or high-low > NATIVE_CODE or exterior-high <= NATIVE_CODE
             for low, high, exterior in zip(proof.stock_rgb_minimum, proof.stock_rgb_maximum,
                                             terminal.exterior.rgb_minimum, strict=True)):
        raise ValueError("curved aperture changed its original leads or signed source palette")
    if (proof.normal_interval != (first, past)
            or proof.optical_read_interval != (first, optical_past)
            or tuple(width for width, _ in masks.signed_masks) != plan.widths):
        raise ValueError("curved aperture changed its original source read windows")
    signed = tuple(_project_component(_unpack(mask, (optical_past-first-2*width+1, plan.transverse)),
        traces, rows, first, width) for width, mask in masks.signed_masks)
    if any(contact is None for contact in signed):
        raise ValueError("curved aperture lost the original two-scale connectivity")
    both, lo, hi = _contact_columns(signed)
    columns = np.flatnonzero(both)
    if not columns.size or scene_columns != (int(columns[0]), int(columns[-1])+1):
        raise ValueError("curved aperture changed the full candidate-independent scene read width")
    stock_labels, _ = label(_unpack(masks.stock_mask, (optical_past-first, plan.transverse)))
    stock_components = set(stock_labels[0, traces])
    if len(stock_components) != 1 or 0 in stock_components:
        raise ValueError("curved aperture did not preserve the original film base")
    stock_id, = stock_components
    if len(masks.lead_tracks) != len(traces):
        raise ValueError("curved aperture did not account for every original head ray")
    for row, (trace, position) in zip(masks.lead_tracks, terminal.front.contacts, strict=True):
        if (row.trace != trace or row.first_row != position+2*reach-1 or not row.first_row < first
                or not trace-radius <= row.original_column <= trace+radius
                or stock_labels[0, row.original_column] != stock_id
                or any(lo_code-NATIVE_CODE > a or a > b or b > hi_code+NATIVE_CODE
                       for a, b, lo_code, hi_code in zip(row.rgb_minimum, row.rgb_maximum,
                           proof.stock_rgb_minimum, proof.stock_rgb_maximum, strict=True))):
            raise ValueError("curved aperture lost an independently measured opaque lead track")
    left, right = scene_columns
    scene_mask = _unpack(masks.scene_mask, (past-first, right-left))
    stock_read = stock_labels != 0
    if (np.any(scene_mask[:, ~both[left:right]])
            or np.any(scene_mask[:optical_past-first] & stock_read[:, left:right])):
        raise ValueError("curved aperture scene borrowed columns outside the measured contact")
    scene_labels, _ = label(scene_mask)
    scene = _scene_component(scene_labels, groups, first=first, past=past, scene_left=left, scene_right=right)
    if scene is None or scene[1] != proof.scene_witnesses:
        raise ValueError("curved aperture changed the connected original scene witnesses")
    observed = _measure_contact_limits(both, lo, hi, stock_labels, stock_id, scene_labels, scene[0],
        first=first, scene_left=left, short=short, long=long)
    columns = [column for column, _ in observed]
    if (not set(traces).issubset(columns) or observed != proof.source_column_intervals
            or _component_extent(signed, (short, long), columns) != proof.scale_contact_ranges_px):
        raise ValueError("curved aperture changed the measured original per-column protection")


def validate_curved_aperture_attempt(attempt, query, terminal, divider, occupancy, transverse, *, work):
    """Replay all paid neighborhoods, and any positive original contact evidence."""
    plan = _front_plan(query, terminal, divider, transverse)
    inventory = occupancy.occupied_cell_count
    if plan is None or work.exhausted or not _reserve_front_traces(work, plan, inventory):
        if attempt is not None:
            raise ValueError("curved aperture changed its original preflight")
        return
    if attempt is None:
        raise ValueError("curved aperture omitted its paid original trace read")
    rows, columns, proof = attempt.ray_contact_rows, attempt.scene_columns, attempt.read
    if rows and (len(rows) != len(plan.traces)
            or any(not plan.exterior_past < row < plan.terminal_past for row in rows)):
        raise ValueError("curved aperture changed its original ray coverage")
    collar = _collar(query, plan, rows, occupancy)
    scratch = None if collar is None else _reserve_front_collar(work, terminal, plan, *collar[:2], inventory)
    if columns is not None and (scratch is None or not 0 <= columns[0] < columns[1] <= transverse):
        raise ValueError("curved aperture changed the available scene neighborhood")
    measured = columns is not None and _reserve_front_scene(work, plan, collar[2]-collar[0], columns,
                                                             inventory, scratch)
    if proof is not None:
        if not measured:
            raise ValueError("curved aperture proof has no paid original scene read")
        _validate_read(proof, plan, terminal, rows, columns, collar)


def observe_curved_aperture(pixels, query, terminal, divider, occupancy, *, work):
    """Use the identical original lattice and independently connected stock."""
    transverse = pixels.shape[1]
    plan = _front_plan(query, terminal, divider, transverse)
    inventory = occupancy.occupied_cell_count
    if plan is None or work.exhausted or not _reserve_front_traces(work, plan, inventory):
        return None
    inward = plan.read_first
    traces, reach, radius = plan.traces, plan.normal_reach, plan.transverse_radius
    short, long = plan.widths
    initial = pixels[inward:inward + reach, traces]
    lower = initial.min(axis=(0, 1)).astype(np.int32)
    upper = initial.max(axis=(0, 1)).astype(np.int32)
    if np.any(upper - lower > NATIVE_CODE) or np.any(np.asarray(terminal.exterior.rgb_minimum) - upper <= NATIVE_CODE):
        return CurvedApertureAttempt()

    ends = []
    profiles = pixels[inward:plan.terminal_past, traces]
    off_stock = _outside_stock(profiles, lower, upper) > NATIVE_CODE
    for profile in off_stock.T:
        dark_end = np.flatnonzero(profile)
        if not dark_end.size or inward + dark_end[0] <= plan.exterior_past:
            return CurvedApertureAttempt()
        ends.append(inward + int(dark_end[0]))
    rows = tuple(ends)
    partial = CurvedApertureAttempt(rows)
    collar = _collar(query, plan, rows, occupancy)
    if collar is None:
        return partial
    first, optical_past, past, candidates = collar
    scratch = _reserve_front_collar(work, terminal, plan, first, optical_past, inventory)
    if scratch is None:
        return partial
    read = pixels[first:past]
    darkness = _outside_stock(read[:optical_past-first], lower, upper)
    signed_contacts = []
    signed_masks = []
    for width in (short, long):
        response = -_signed_flank_contrast(darkness[:, :, None], width)[:, :, 0]
        mask = response >= NATIVE_CODE
        contact = _project_component(mask, traces, ends, first, width)
        if contact is None:
            return partial
        signed_contacts.append(contact)
        signed_masks.append((width, _pack(mask)))
    both, lo, hi = _contact_columns(signed_contacts)
    supported_columns = np.flatnonzero(both)
    if not supported_columns.size:
        return partial
    scene_left, scene_right = int(supported_columns[0]), int(supported_columns[-1]) + 1
    # The full-width collar component touches an uninterrupted opaque
    # trajectory in each original ray's narrow neighborhood.
    material_mask = darkness <= NATIVE_CODE
    stock_labels, _ = label(material_mask)
    stock_components = set(stock_labels[0, traces])
    if len(stock_components) != 1 or 0 in stock_components:
        return partial
    stock_component, = stock_components
    lead_tracks = []
    for trace, position in terminal.front.contacts:
        first_stock_row = position + 2 * reach - 1
        left, right = trace-radius, trace+radius+1
        lane_stock = pixels[first_stock_row:first + 1, left:right]
        opaque = np.all((lane_stock >= lower - NATIVE_CODE) & (lane_stock <= upper + NATIVE_CODE), axis=(0, 2))
        matching = np.flatnonzero(opaque & (stock_labels[0, left:right] == stock_component))
        if not matching.size:
            return partial
        offset = int(matching[0])
        original = lane_stock[:, offset]
        lead_tracks.append(NativeApertureLeadTrack(trace, left+offset, first_stock_row,
            tuple(map(int, original.min(axis=0))), tuple(map(int, original.max(axis=0)))))
    scene_columns = (scene_left, scene_right)
    partial = CurvedApertureAttempt(rows, scene_columns)
    if not _reserve_front_scene(work, plan, past-first, scene_columns, inventory, scratch):
        return partial
    original_scene = read[:, scene_left:scene_right]
    scene_color = np.all((original_scene > upper + NATIVE_CODE)
        & (original_scene < np.asarray(terminal.exterior.rgb_minimum) - NATIVE_CODE), axis=2)
    scene_color[:, ~both[scene_left:scene_right]] = False
    scene_labels, _ = label(scene_color)
    scene = _scene_component(scene_labels, candidates, first=first, past=past, scene_left=scene_left, scene_right=scene_right)
    if scene is None:
        return partial
    scene_component, scene_witnesses = scene
    observed = _measure_contact_limits(both, lo, hi, stock_labels, stock_component, scene_labels, scene_component,
        first=first, scene_left=scene_left, short=short, long=long)
    if not set(traces).issubset(column for column, _ in observed):
        return partial
    columns = [column for column, _ in observed]
    scale_ranges = _component_extent(signed_contacts, (short, long), columns)
    masks = NativeApertureOpticalMasks(tuple(signed_masks), _pack(material_mask), _pack(scene_color), tuple(lead_tracks))
    proof = CurvedApertureRead((first, past), (first, optical_past), tuple(map(int, lower)), tuple(map(int, upper)),
                              scale_ranges, observed, scene_witnesses, masks)
    return CurvedApertureAttempt(rows, scene_columns, proof)
