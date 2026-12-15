"""Count complete native intervals without choosing between possible edges.

This is metadata indexing only.  An overlap is possible compatibility, never
coordinate, role, ordinal, width, or output authority.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field

from ...domain import FiniteInterval


# At most two index builds per frame, each with a fixed cost of 128.
# The remaining fixed allowance pays for one joint trace check per frame.
JOINT_TRACE_WORK_PER_FRAME = 256
JOINT_TRACE_SCRATCH_BYTES = 4096


def local_width_interval_index_peak_bytes(interval_count: int) -> int:
    """Bound endpoint arrays, prefix identities, sorting and normalization.

    The caller checks this before preparing normalized input intervals.  The
    constructor checks the same bound before visiting their values.  This is
    the source's conservative metadata allowance, not a process RSS claim.
    """
    if type(interval_count) is not int or interval_count < 0:
        raise ValueError("local width interval count must be nonnegative")
    return 1024 + 512 * interval_count


def local_width_interval_stage_work_bound(observation_count: int, role_count: int) -> int:
    """Bound all interval indexes and queries in one fixed local pass.

    Each eligible observation belongs to at most one role.  Its intrinsic
    and complete candidate views index it at most twice; a pair query scans
    starts only, never a start/end product. A single original-edge map
    supports at most one separator and one frame check per role.
    """
    if (type(observation_count) is not int or observation_count < 0
            or type(role_count) is not int or role_count <= 0 or role_count % 2):
        raise ValueError("local width work requires bounded observation/role counts")
    depth = max(1, observation_count.bit_length())
    return (2 * observation_count + 64 * role_count
            + (2 * 128 + JOINT_TRACE_WORK_PER_FRAME) * (role_count // 2)
            + 32 * observation_count * depth
            + (2 * observation_count + 2 * role_count) * (16 + 4 * depth))


def local_width_interval_stage_base_bytes(observation_count: int, role_count: int) -> int:
    local_width_interval_stage_work_bound(observation_count, role_count)
    # Existing facts, candidate-role membership, both retained fits and
    # local maps stay live while the next index is constructed.
    return 4096 + 256 * observation_count + 2048 * role_count + 64 * observation_count * role_count


@dataclass(frozen=True)
class LocalWidthIntervalIndex:
    """An immutable overlap-count index over one existing candidate tuple.

    Minimum and maximum endpoint orders are independent: nested intervals
    remain complete.  The difference of their prefix identity sums recovers
    an identity only when the complete overlap count is exactly one.  No
    endpoint, candidate pair product, or favorable representative is chosen.
    """

    intervals: tuple[FiniteInterval, ...]
    maximum_temporary_bytes: int | None = None
    _minimums: tuple[float, ...] = field(init=False, repr=False)
    _maximums: tuple[float, ...] = field(init=False, repr=False)
    _minimum_identity_prefix: tuple[int, ...] = field(init=False, repr=False)
    _maximum_identity_prefix: tuple[int, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.intervals, tuple):
            raise TypeError("local width intervals must be a frozen tuple")
        limit = self.maximum_temporary_bytes
        if limit is not None and (type(limit) is not int or limit < 0):
            raise ValueError("local width metadata limit must be nonnegative")
        if limit is not None and self.peak_temporary_bytes > limit:
            raise MemoryError("local width interval index exceeds its reserved bytes")
        if any(not isinstance(value, FiniteInterval) for value in self.intervals):
            raise TypeError("local width index requires complete finite intervals")

        for endpoint, value_name, prefix_name in (
            ("minimum", "_minimums", "_minimum_identity_prefix"),
            ("maximum", "_maximums", "_maximum_identity_prefix"),
        ):
            order = sorted(range(len(self.intervals)),
                key=lambda index: (getattr(self.intervals[index], endpoint), index))
            values = tuple(getattr(self.intervals[index], endpoint) for index in order)
            prefix = [0]
            for index in order:
                prefix.append(prefix[-1] + index)
            object.__setattr__(self, value_name, values)
            object.__setattr__(self, prefix_name, tuple(prefix))
            # The next endpoint order never retains this sorting scratch.
            del order, values, prefix

    @property
    def peak_temporary_bytes(self) -> int:
        return local_width_interval_index_peak_bytes(len(self.intervals))

    @property
    def build_work_bound(self) -> int:
        count = len(self.intervals)
        return 128 + 16 * count * max(1, count.bit_length())

    @property
    def lookup_work_bound(self) -> int:
        return 16 + 4 * max(1, len(self.intervals).bit_length())

    def overlapping(self, domain: FiniteInterval) -> tuple[int, int | None]:
        """Return the complete inclusive count and its sole original index.

        Full physical intervals stay unchanged.  Endpoint equality already
        means overlap; no rounding or extra tolerance changes their bounds.
        """
        if not isinstance(domain, FiniteInterval):
            raise TypeError("local width lookup requires a finite interval")
        entered = bisect_right(self._minimums, domain.maximum)
        exited = bisect_left(self._maximums, domain.minimum)
        count = entered - exited
        if count != 1:
            return count, None
        identity = (self._minimum_identity_prefix[entered]
                    - self._maximum_identity_prefix[exited])
        if not 0 <= identity < len(self.intervals):
            raise AssertionError("unique local width interval lost its identity")
        return 1, identity
