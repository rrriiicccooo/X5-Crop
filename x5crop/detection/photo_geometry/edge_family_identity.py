"""Pixel-identity relations shared by sequence and cross edge families."""

from __future__ import annotations

from ...domain import FiniteInterval


def disjoint_family_pairs(
    supports: tuple[FiniteInterval, ...],
) -> tuple[tuple[int, int], ...]:
    """Return observations measured in non-overlapping spatial regions.

    Distance is deliberately absent.  Two separated regions may still be
    observations of one long physical edge; the caller must prove that their
    complete union supports one common line before merging them.
    """

    # Enumeration is already lexicographic and each index pair occurs once.
    return tuple(
        (left_index, right_index)
        for left_index, left in enumerate(supports)
        for right_index in range(left_index + 1, len(supports))
        if left.maximum < supports[right_index].minimum
        or supports[right_index].maximum < left.minimum
    )
