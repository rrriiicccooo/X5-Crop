"""Reverse-check one margin where both measured rails turn into the open scanner end."""

from dataclasses import dataclass
import math

import numpy as np

from .native_exterior_contrast import literal_return_limit, outward_stock_contact_tests
from .native_optical_exterior import _terminal_range


@dataclass(frozen=True, slots=True)
class RegisteredTurn:
    ordinal: int
    high: bool  # far end of the transport axis, independent of the side being trimmed
    first: int
    past: int
    correction: int  # positive at the low normal coordinate

    @property
    def side(self):
        return int(self.correction < 0)

    def open_range(self, rail):
        s = rail.cell_stride
        return ((self.past+1)*s, rail.source_trace_length) if self.high else (0, (self.first-1)*s)

    def words(self, rail):
        # Outer RGB extrema, one bend cell, then the original paired cells.
        return 6 + 2*rail.cell_stride + 5*rail.cell_stride*(self.past-self.first)

    def visits(self, rail):
        a, b = self.open_range(rail)
        columns = (self.past-self.first+1)*rail.cell_stride
        return 8192 + 16*(b-a)*rail.source_normal_length + 256*columns*rail.row_counts[self.side]


def registered_turn(rail, cuts, i, count, a, b, current, earlier, room, surplus):
    """The other end must stay well inside the paired, measured part of the strip."""
    if i not in (1, count) or count < 2:
        return None
    s, gap = rail.cell_stride, rail.kernels[2]
    high = i == count
    active = tuple(np.flatnonzero(c < n) for c, n in zip(cuts, rail.row_counts, strict=True))
    endpoint = -1 if high else 0
    if any(not len(cols) for cols in active) or active[0][endpoint] != active[1][endpoint]:
        return None
    if high:
        first, past = a//s, int(active[0][-1])+1
        if b <= past*s:
            return None
    else:
        first, past = int(active[0][0]), (b-1)//s+1
        if a >= first*s:
            return None
    if not 0 <= first < past-1 < rail.cell_count:
        return None
    cells = slice(first, past)
    if any((c[cells] >= n).any() for c, n in zip(cuts, rail.row_counts, strict=True)):
        return None
    # Missing terminal columns cast no votes. Every measured pair must
    # agree after BOTH transition uncertainties and the earlier protection.
    deltas = cuts[0][cells].astype(np.int64)-cuts[1][cells] + rail.source_normal_length-1-2*current.center
    shift = 2*(earlier.center-current.center)
    sign = 1 if shift > 0 else -1
    if np.min(sign*deltas) <= 2*gap:
        return None
    side = int(sign < 0)
    start = rail.source_normal_length-.5-current.maximum if side else current.minimum+.5
    if not float(start).is_integer():
        return None
    amount = math.floor(min(surplus, room[side], abs(shift)-2*gap, abs(float(np.median(deltas)))-2*gap,
                            int(cuts[side][cells].min())-gap-start))
    if amount <= 0:
        return None
    turn = RegisteredTurn(i, high, first, past, sign*amount)
    left, right = turn.open_range(rail)
    if not gap <= right-left <= rail.source_normal_length:
        return None
    return turn


def _prefix(pixels, wall, ceiling):
    inside = np.all((pixels >= wall.outward_rgb_minimum) & (pixels <= ceiling), axis=2)
    return np.where(inside.all(axis=0), len(pixels), inside.argmin(axis=0))


def read_turn(source, rail, turn, cuts, first, component):
    """Record original rays. Neither a smooth bend nor a flat tip suffices by itself."""
    side = turn.side
    s, n = rail.cell_stride, rail.row_counts[side]
    gap = rail.kernels[2]
    normal = (source[::-1] if side else source)[:n]
    left, right = turn.open_range(rail)
    tail = np.asarray(_terminal_range(source, left, right), dtype='<u4')
    bend = normal[:, left-s:left] if turn.high else normal[:, right:right+s][:, ::-1]
    outside = _prefix(bend, rail.rails[side], rail.exterior_rgb_maximum)
    pos, hits = outward_stock_contact_tests(bend[::-1], *rail.kernels)
    contact = np.where(hits, n-pos[:, None], n).min(axis=0)
    tip = np.column_stack((outside, contact)).astype('<u4')
    table = np.zeros((turn.past-turn.first, s, 5), dtype='<u4')
    for cell, block in enumerate(table, turn.first):
        end = int(cuts[cell])
        pixels = normal[:, cell*s:(cell+1)*s]
        pos, hits = outward_stock_contact_tests(pixels[::-1], *rail.kernels)
        depths = n-pos
        earliest = np.where(hits, depths[:, None], n).min(axis=0)
        near = np.abs(depths-end) <= gap
        close = np.where(hits[near], depths[near, None], n).min(axis=0)
        limit = int(earliest.min())
        common = 0
        if limit < end-gap:
            # A raw excursion can be reconsidered only with an exact
            # common contact on the original, connected component.
            shared = depths[(depths >= end) & near & component[depths, cell] & hits.all(axis=1)]
            if len(shared):
                common = int(shared.min())
                limit = literal_return_limit(pixels, end, gap, depths, hits)
        block[:, 0], block[:, 1] = earliest, close
        block[:, 2:] = int(first[cell]), limit, common
    return tail.tobytes()+tip.tobytes()+table.tobytes()


def turn_trims(rail, turn, cuts, current, words):
    """Reconstruct the conservative limit on the one eligible side of this frame."""
    side = turn.side
    s, n = rail.cell_stride, rail.row_counts[side]
    short, broad, gap = rail.kernels
    low, high = words[:3], words[3:6]
    tip = words[6:6+2*s].reshape(s, 2)
    table = words[6+2*s:].reshape(turn.past-turn.first, s, 5)
    if (np.any(low > high) or np.any(high > 65535) or np.any(tip > n)
            or np.any(table > n) or (table[:, :, 2:] != table[:, :1, 2:]).any()):
        raise ValueError("invalid terminal rail read")
    for contacts in (tip[:, 1], table[:, :, :2]):
        if np.any((contacts != n) & ((contacts < broad+gap) | (contacts > n-broad-gap))):
            raise ValueError("terminal contact has no two-sided measurement")
    if any(np.any(low < wall.outward_rgb_minimum) for wall in rail.rails) or np.any(high > rail.exterior_rgb_maximum):
        return 0, 0
    # The first signed steps must run around the bend from the last
    # paired cell before ending in the fully observed scanner surround.
    active = np.flatnonzero(tip[:, 1] < n)
    if not len(active) or active[-1]+1 != len(active) or len(active) == s:
        return 0, 0
    limit = int(tip.min())
    for cell, block in enumerate(table, turn.first):
        d = int(cuts[cell])
        first, resolved, common = map(int, block[0, 2:])
        original, near = block[:, :2].astype(np.int64).T
        observed = near < n
        if (not broad+gap <= first <= d
                or np.any(near < original) or np.any(np.abs(near[observed]-d) > gap)
                or not (int(original.min()) <= resolved <= n)
                or (not common and resolved != int(original.min()))
                or (common and not (original.min() < d-gap and d <= common <= d+gap
                                    and near.max() <= common and resolved <= d))):
            raise ValueError("terminal contacts left the registered component")
        limit = min(limit, first, resolved)
        if cell == (turn.past-1 if turn.high else turn.first):
            row = original if turn.high else original[::-1]
            around = np.concatenate((row, tip[active, 1].astype(np.int64)))
            if (np.any(np.abs(original[np.arange(1, 4)*s//4]-d) > gap)
                    or row.min() < d-gap or row.max() > d+short
                    or np.abs(np.diff(around)).max() > 2*gap):
                return 0, 0
            limit = min(limit, int(row.min())-gap)
        elif observed.all():
            limit = min(limit, int(near.min())-gap)
        else:
            return 0, 0
    start = rail.source_normal_length-.5-current.maximum if side else current.minimum+.5
    amount = max(0, min(abs(turn.correction), math.floor(limit-start-gap)))
    return (0, amount) if side else (amount, 0)
