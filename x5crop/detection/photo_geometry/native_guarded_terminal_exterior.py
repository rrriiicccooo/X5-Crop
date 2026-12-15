"""Separate the scanned exterior from an aperture and retain the entire visible film."""

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval
from .model import NATIVE_CODE
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_exterior_contrast import outward_stock_contacts
from .native_guarded_leader import shared_width_domain
from .native_optical_exterior import _trace_window, decode_optical_prefixes, read_optical_prefixes
from .native_rim_types import LiteralRailRead


@dataclass(frozen=True, slots=True)
class TerminalRailContact:
    trace: int
    scanner_cuts_px: tuple[float, ...]
    inner_position_px: FiniteInterval | None


@dataclass(frozen=True, slots=True)
class TerminalExteriorCoverage:
    intervals: tuple[tuple[FiniteInterval, FiniteInterval], ...]
    prefix_masks: tuple[tuple[str, ...], tuple[str, ...]]
    literal_reads: tuple[LiteralRailRead, ...]
    contacts: tuple[tuple[TerminalRailContact, ...], tuple[TerminalRailContact, ...]]
    guard_px: int
    literal_budget_limited: bool
    common_width_px: FiniteInterval | None
    aligned_width_px: FiniteInterval | None
    pitch_px: FiniteInterval

    def __post_init__(self):
        if (len(self.intervals) < 3 or not all(self.prefix_masks) or self.guard_px <= 0
                or not all(self.contacts) or tuple(t.trace for t in self.contacts[0])
                    != tuple(t.trace for t in self.contacts[1])
                or any(not row.scanner_cuts_px for group in self.contacts for row in group)):
            raise ValueError('terminal exterior lost its original signed scanner contacts')


def _width_domains(guarded, pitch):
    """Keep the global feasibility test and separately compare like transverse columns."""
    pairs = guarded.terminal_width_evidence.pairs
    lower = max(p.width_px.minimum for p in pairs)
    upper = min(p.width_px.maximum for p in pairs)
    if lower > upper:
        return None, None
    measured = FiniteInterval(lower, upper)
    frames = guarded.measured_leader.frames
    common = shared_width_domain(frames, measured, pitch)
    columns = {}
    for index, part in enumerate(guarded.partition.compartments):
        for key in part.witness_indices:
            box = guarded.original_content_cells[key][0]
            spans = columns.setdefault((box.left, box.right), {})
            earlier = spans.get(index)
            first, last = box.top-.5, box.bottom-.5
            if earlier is not None:
                first, last = min(first, earlier.minimum), max(last, earlier.maximum)
            spans[index] = FiniteInterval(first, last)
    past = 0
    jointly_seen = False
    for left, right in sorted(columns):
        if left < past:
            return common, None
        past = right
        scenes = columns[left, right]
        jointly_seen |= len(scenes) == len(frames)
        measured = shared_width_domain(frames, measured, pitch, scenes=scenes)
        if measured is None:
            return common, None
    return common, measured if jointly_seen else None


def _contact_rows(attempt, height, kernels):
    from .native_clipped_optical_ordinals import _read_rgb

    # Use every signed cut of the whole original column, including cuts
    # beyond the local search used to attach the measured inner rim.
    sides = ([], [])
    for ray in attempt.rays:
        for side, read in enumerate((ray.top, ray.bottom)):
            if not read.original_column_hex or read.budget_limited:
                return None
            length = len(read.original_column_hex) // 12
            column = _read_rgb(read.original_column_hex, (length,))
            cuts = length - outward_stock_contacts(column[::-1], *kernels) - .5
            if not len(cuts):
                return None
            positions = height-1-cuts if side else cuts
            inside = None if read.contact is None else read.contact.position_px
            sides[side].append(TerminalRailContact(ray.trace, tuple(map(float, positions)), inside))
    return tuple(tuple(group) for group in sides)


def _depths(guarded, side, gap):
    height = guarded.source_shape[1]
    spans = tuple(d.joins[side].transverse_bridge_px for d in guarded.divider_reads)
    near = min(height-1-span.maximum if side else span.minimum for span in spans)
    far = max(height-1-span.minimum if side else span.maximum for span in spans)
    return math.floor(near+.5)-gap, math.ceil(far+.5)+gap


def _read_prefixes(pixels, guarded, side, windows, depth, replay):
    length = guarded.source_shape[0]
    if pixels is None:
        masks = replay.prefix_masks[side]
        return decode_optical_prefixes(masks, length, depth, windows), masks
    # The wall joins must themselves be saturated. One unmatched pixel
    # stops the prefix, even for a single channel.
    low = (65535-NATIVE_CODE,)*3
    masks = []
    prefix = read_optical_prefixes(pixels, low, (65535,)*3, depth, windows, bool(side), observed_masks=masks)
    return prefix, tuple(masks)


def _literal(column, depth, kernels, mask, x, palette):
    """An isolated scanner defect must have a saturated surround and a signed stock contact."""
    near, far = depth
    gap = kernels[2]
    holes = np.flatnonzero(~mask[:, x])
    if not len(holes):
        return 0
    first = int(holes[0])
    if (not gap <= first < near-gap or not gap <= x < mask.shape[1]-gap
            or np.count_nonzero(column[first] < 65535-NATIVE_CODE) != 1
            or np.any(column[first] < palette.rgb_minimum) or np.any(column[first] > palette.rgb_maximum)
            or np.count_nonzero(~mask[first-gap:first+gap+1, x-gap:x+gap+1]) != 1):
        return 0
    cuts = len(column) - outward_stock_contacts(column[::-1], *kernels)
    if not len(cuts) or cuts.min() < near or cuts.max() > far:
        return 0
    # The next departure is still protected regardless of its colour.
    return max(0, min(int(holes[1]) if len(holes) > 1 else near, int(cuts.min())-gap))


def _verify_rail_columns(guarded, attempt, masks, depths, domain, terminal):
    from .native_clipped_optical_ordinals import _read_rgb
    from .native_photo_material_membership import _unpack

    first, past = domain
    captured = {}
    blocks = []
    for side, (near, _) in enumerate(depths):
        windows = range(first, past, 64)
        blocks.append(np.concatenate(tuple(
            _unpack(encoded, (near, min(64, past-x)))
            for x, encoded in zip(windows, masks[side], strict=True)), axis=1))

    def verify(side, x, column):
        if not first <= x < past:
            return
        n = min(len(column), depths[side][0])
        measured = np.all(column[:n] >= 65535-NATIVE_CODE, axis=1)
        if not np.array_equal(measured, blocks[side][:n, x-first]):
            raise ValueError('terminal rail disagrees with the complete exterior mask')
        previous = captured.get((side, x))
        if previous is not None:
            overlap = min(len(previous), len(column))
            if not np.array_equal(previous[:overlap], column[:overlap]):
                raise ValueError('terminal exterior changed overlapping original RGB')
        if previous is None or len(column) > len(previous):
            captured[side, x] = column

    for wall in guarded.divider_reads:
        for side, join in enumerate(wall.joins):
            verify(side, join.original_coordinate, np.asarray(join.oriented_source_rgb, dtype=np.uint16))
    for side, rail in enumerate(attempt.rails):
        start = guarded.divider_reads[-1].joins[side].original_coordinate
        for x, rgb in zip((start, terminal), rail.original_join_rgb, strict=True):
            verify(side, x, _read_rgb(rgb, (len(rgb)//12,)))
    for row in (*attempt.rays, *attempt.supplemental_rays):
        for side, reading in enumerate((row.top, row.bottom)):
            rgb = reading.original_column_hex
            if rgb:
                verify(side, row.trace, _read_rgb(rgb, (len(rgb)//12,)))
    return blocks, verify


def measure_terminal_exterior(pixels, guarded, query, template, edges, work, *, replay=None):
    from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
    from .native_optical_compartments import optical_compartment_kernels
    from .native_guarded_terminal_height import terminal_column

    height_read = guarded.terminal_rim_height
    if height_read is None or height_read.measured_height_px is None:
        return None
    leader = guarded.measured_leader
    if (leader is None or guarded.direction != 1 or len(leader.frames) != template.count
            or len(guarded.divider_reads) != template.count-1 or template.count < 3):
        return None
    length, height = guarded.source_shape
    kernels = optical_compartment_kernels(query)
    _, broad, gap = kernels
    attempt, = height_read.attempts
    n = len(attempt.rays)
    total = n + len(attempt.supplemental_rays) + template.count + 2
    cells = len(guarded.original_content_cells)
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX,
                        8192+1024*template.count+512*n*height+128*cells*(cells.bit_length()+template.count),
                        16384+256*height*(n+1)+1024*template.count+1024*cells):
        return None
    if any(min(join.exterior_rgb_minimum) < 65535-NATIVE_CODE
           for wall in guarded.divider_reads for join in wall.joins):
        return None
    contacts = _contact_rows(attempt, height, kernels)
    if contacts is None:
        return None
    pitch = FiniteInterval(template.pitch_px.minimum, template.pitch_px.maximum)
    common, aligned = _width_domains(guarded, pitch)
    spans = [f.protection for f in leader.frames]
    start = min(spans[0].minimum, leader.frames[0].end.minimum-template.frame_width_px.maximum)
    if start < -.5:
        return None
    spans[0] = FiniteInterval(start, spans[0].maximum)
    windows = tuple(map(_trace_window, spans))
    if any(not 0 <= left < right <= length for left, right in windows):
        return None
    # A shared column is read only once. Retain separate per-photo limits.
    domain = ((max(0, windows[0][0]-gap), min(length, max(stop for _, stop in windows)+gap)),)
    if any(first < domain[0][0] for first, _ in windows):
        return None
    depths = tuple(_depths(guarded, side, gap) for side in (0, 1))
    if any(len(r.original_column_hex)//12 < depths[side][0] or not domain[0][0] <= ray.trace < domain[0][1]
           for ray in attempt.rays for side, r in enumerate((ray.top, ray.bottom))):
        return None
    if any(not broad+gap <= near <= far < height//2-broad-gap for near, far in depths):
        return None
    sites = length*sum(near for near, _ in depths)
    keep = 8192 + sites + 128*height*n + 1024*template.count
    if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 8192+40*sites+128*length+64*total*height,
                        keep+128*length+8192*height+4*sites+64*height*total, retain=keep):
        return None
    if pixels is None and replay is None:
        raise ValueError('terminal exterior lost the original prefix masks')
    prefixes, masks = zip(*(_read_prefixes(pixels, guarded, side, domain, depth[0], replay)
                             for side, depth in enumerate(depths)), strict=True)
    # Only the opaque lead may support an isolated defect. Never apply
    # this correction in a photo or on a partially measured head.
    head = min(domain[0][1], math.ceil(leader.frames[0].start.minimum),
               guarded.leading_aperture.read.normal_interval[1])
    holes = tuple((side, int(x)) for side, prefix in enumerate(prefixes)
                  for x in np.flatnonzero(prefix[domain[0][0]:head] < 2*broad+gap)+domain[0][0])
    rows = tuple(far+broad+gap for _, far in depths)
    limited = False
    if holes:
        samples = sum(rows[side] for side, _ in holes)
        retained = 4096+512*len(holes)+12*samples
        if not work.reserve(Stage.STOCK_OPTICAL_PREFIX, 256*samples, retained+256*height, retain=retained):
            limited, holes = True, ()
    if pixels is None and holes != tuple((int(r.increasing_side), r.coordinate) for r in replay.literal_reads):
        raise ValueError('terminal exterior changed the planned literal columns')
    outer, = guarded.terminal_reads[-1].front.relative_read.associated_edges
    last = guarded.terminal_width_evidence.pairs[-1].end_observation_id
    terminal = terminal_column(edges[last].effective_full_position_interval_px,
                               edges[outer].effective_full_position_interval_px)
    blocks, verify = _verify_rail_columns(guarded, attempt, masks, depths, domain[0], terminal)
    reads = []
    for i, (side, x) in enumerate(holes):
        if pixels is None:
            encoded = replay.literal_reads[i].original_rgb_hex
            column = _read_rgb(encoded, (rows[side],))
        else:
            column = (pixels[::-1] if side else pixels)[:rows[side], x]
            encoded = _rgb_bytes(column)
        verify(side, x, column)
        reads.append(LiteralRailRead(bool(side), x, encoded))
        limit = _literal(column, depths[side], kernels, blocks[side], x-domain[0][0],
                         guarded.terminal_reads[0].front.exterior)
        prefixes[side][x] = max(int(prefixes[side][x]), limit)
    intervals = []
    for frame, long, (first, stop) in zip(leader.frames, spans, windows, strict=True):
        low, high = (max(0, int(prefix[first:stop].min())-gap) for prefix in prefixes)
        transverse = FiniteInterval(min(low-.5, frame.transverse.minimum),
                                    max(height-.5-high, frame.transverse.maximum))
        intervals.append((long, transverse))
    return TerminalExteriorCoverage(tuple(intervals), masks, tuple(reads), contacts, gap, limited, common, aligned, pitch)
