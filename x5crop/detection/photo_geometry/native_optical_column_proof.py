"""Re-read the literal source columns that limit a native optical rail.

The ordinary optical exterior receipt records a conservative prefix for every
source column.  This module adds a narrowly scoped source proof for columns
whose recorded prefix ends before the same connected rail component.  It does
not infer a new rail or a new photo boundary.  A column is accepted only when
its original RGB suffix contains the signed cut at the exact depth recorded by
the connected component for that cell.
"""

from dataclasses import dataclass

import numpy as np

from ...domain import FiniteInterval
from .native_clipped_optical_ordinals import _read_rgb, _rgb_bytes
from .native_compartment_work import NativeCompartmentStage
from .native_exterior_contrast import outward_stock_contacts
from .native_optical_exterior import (
    OpticalExteriorObservation,
    _original_prefix_lengths,
    connected_rail_ranges,
)
from .native_photo_material_membership import _unpack
from .native_scoped_optical_coverage import LiteralRailRead, _normal_interval


class _ColumnProofUnavailable(Exception):
    """The source did not provide the complete requested physical proof."""


@dataclass(frozen=True, slots=True)
class OpticalColumnProof:
    """The complete retained result for one set of protected source windows."""

    literal_reads: tuple[LiteralRailRead, ...]
    normal_intervals: tuple[FiniteInterval, ...]

    def __post_init__(self) -> None:
        if (not isinstance(self.literal_reads, tuple)
                or any(not isinstance(item, LiteralRailRead) for item in self.literal_reads)
                or not isinstance(self.normal_intervals, tuple)
                or any(not isinstance(item, FiniteInterval) for item in self.normal_intervals)):
            raise ValueError("optical column proof lost its typed source reads or intervals")


def _decode_cuts(encoded: str, rows: int, cell_count: int) -> np.ndarray:
    if (not isinstance(encoded, str) or len(encoded) != 8 * cell_count
            or encoded.strip("0123456789abcdef")):
        raise ValueError("optical column proof lost its connected rail cuts")
    cuts = np.frombuffer(bytes.fromhex(encoded), dtype="<u4").copy()
    # connected_rail_ranges records ``rows`` for cells outside the connected
    # support. Those cells remain invalid for a protected window but are part
    # of the complete original ledger and must survive replay.
    if cuts.shape != (cell_count,) or np.any(cuts > rows):
        raise ValueError("optical column proof has a rail cut outside its source rows")
    return cuts


def _decode_masks(observation: OpticalExteriorObservation) -> tuple[np.ndarray, np.ndarray]:
    plan = observation.plan
    masks = []
    for encoded, rows in zip(observation.signed_cut_masks_hex, plan.row_counts, strict=True):
        if (not isinstance(encoded, str)
                or len(encoded) != ((rows * plan.cell_count + 7) // 8) * 2
                or encoded.strip("0123456789abcdef")):
            raise ValueError("optical column proof lost a complete signed rail bitmap")
        try:
            masks.append(_unpack(encoded, (rows, plan.cell_count)))
        except (TypeError, ValueError) as exc:
            raise ValueError("optical column proof has an invalid signed rail bitmap") from exc
    return tuple(masks)  # type: ignore[return-value]


def _connected_components(observation: OpticalExteriorObservation):
    """Validate the original rail bitmap and return its attached components."""
    plan = observation.plan
    masks = _decode_masks(observation)
    cuts = tuple(_decode_cuts(encoded, rows, plan.cell_count)
                 for encoded, rows in zip(observation.first_connected_cuts_hex, plan.row_counts, strict=True))
    attached = []
    original = connected_rail_ranges(plan, masks, components=attached)
    if original is None or any(not np.array_equal(saved, measured)
            for saved, measured in zip(cuts, original[1], strict=True)):
        raise ValueError("optical column proof changed the recorded connected rail cuts")
    # Outer terminal strips may extend past the last connected cell. Keep
    # their literal prefixes. A replacement always needs a connected cut.
    return cuts, tuple(attached)


def _prefixes(observation: OpticalExteriorObservation) -> tuple[np.ndarray, np.ndarray]:
    plan = observation.plan
    result = []
    for encoded, rail in zip(observation.original_prefix_lengths_hex, plan.rails, strict=True):
        if (not isinstance(encoded, str)
                or len(encoded) != plan.source_trace_length * 8
                or encoded.strip("0123456789abcdef")):
            raise ValueError("optical column proof lost its original exterior prefixes")
        try:
            values = np.frombuffer(bytes.fromhex(encoded), dtype="<u4").copy()
        except (TypeError, ValueError) as exc:
            raise ValueError("optical column proof has invalid original exterior prefixes") from exc
        if values.shape != (plan.source_trace_length,):
            raise ValueError("optical column proof lost its complete exterior prefixes")
        requested = np.zeros(plan.source_trace_length, dtype=bool)
        for first, past in plan.protected_trace_windows:
            requested[first:past] = True
        if np.any(values[~requested]):
            raise ValueError("optical column proof has an exterior prefix outside its protected windows")
        result.append(values)
    for values, rail in zip(result, plan.rails, strict=True):
        if values.shape != (plan.source_trace_length,) or np.any(values > rail.prefix_depth):
            raise ValueError("optical column proof has a prefix outside its source rail")
    return tuple(result)  # type: ignore[return-value]


def _source_shape(observation: OpticalExteriorObservation) -> tuple[int, int, int]:
    plan = observation.plan
    return plan.source_normal_length, plan.source_trace_length, 3


def _planned_columns(plan, prefixes, cuts):
    planned = []
    seen = set()
    long = plan.kernels[1]
    stride = plan.cell_stride
    for first, past in plan.protected_trace_windows:
        first_cell = first // stride
        past_cell = (past - 1) // stride + 1
        for side in range(2):
            threshold = int(cuts[side][first_cell:past_cell].min()) - long
            for coordinate in range(first, past):
                if int(prefixes[side][coordinate]) < threshold:
                    key = (side, coordinate)
                    if key not in seen:
                        seen.add(key)
                        planned.append((side, coordinate, int(cuts[side][coordinate // stride])))
    return tuple(planned)


def _column_rgb(pixels: np.ndarray, side: int, coordinate: int, rows: int) -> np.ndarray:
    return pixels[-rows:, coordinate] if side else pixels[:rows, coordinate][::-1]


def _verified_prefix_update(rgb, target_depth: int, cell_component: np.ndarray, cell: int, kernels,
                            original_prefix: int) -> int:
    short, long, gap = kernels
    rows = len(rgb)
    if target_depth < 0 or target_depth >= rows or not cell_component[target_depth, cell]:
        raise _ColumnProofUnavailable("source column is not attached to the recorded rail component")
    depths = rows - outward_stock_contacts(rgb, short, long, gap)
    common = depths[cell_component[depths, cell]]
    if not len(common):
        raise _ColumnProofUnavailable("source column has no signed cut in the original rail component")
    candidate = min(target_depth, int(common.min()) - gap)
    if candidate < 0:
        raise _ColumnProofUnavailable("source column signed cut leaves no protected prefix")
    return max(original_prefix, candidate)


def _reserve_plan(plan, work):
    mask_sites = sum(plan.row_counts) * plan.cell_count
    columns = sum(past - first for first, past in plan.protected_trace_windows)
    visits = 8192 + 64 * mask_sites + 128 * (plan.source_trace_length + columns)
    temporary = 32768 + 24 * mask_sites + 512 * (plan.source_trace_length + columns)
    if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PREFIX, visits, temporary):
        raise _ColumnProofUnavailable("optical column proof exceeded its original planning budget")
    return temporary


def _check_source_prefixes(pixels, observation, prefixes) -> None:
    plan = observation.plan
    actual = tuple(
        _original_prefix_lengths(pixels, rail, plan.exterior_rgb_maximum,
                                 plan.protected_trace_windows, reverse)
        for reverse, rail in zip((False, True), plan.rails, strict=True)
    )
    if any(not np.array_equal(actual_values, expected)
           for actual_values, expected in zip(actual, prefixes, strict=True)):
        raise ValueError("optical column proof source changed its recorded exterior prefixes")


def _run(pixels, observation, work, replay, *, validation=False):
    if not isinstance(observation, OpticalExteriorObservation):
        raise TypeError("optical column proof requires an original exterior observation")
    plan = observation.plan
    if pixels is not None and (not isinstance(pixels, np.ndarray)
                               or pixels.dtype != np.uint16 or pixels.shape != _source_shape(observation)):
        raise ValueError("optical column proof source shape changed")
    if pixels is None and replay is None:
        raise ValueError("optical column proof requires original pixels or a replay receipt")
    planning = _reserve_plan(plan, work) if work is not None else 0
    cuts, attached = _connected_components(observation)
    prefixes = _prefixes(observation)
    planned = _planned_columns(plan, prefixes, cuts)
    expected_reads = tuple(LiteralRailRead(bool(side), coordinate, "") for side, coordinate, _ in planned)
    if replay is not None:
        if not isinstance(replay, OpticalColumnProof):
            raise ValueError("optical column replay lost its typed proof")
        if len(replay.normal_intervals) != len(plan.protected_trace_windows):
            raise ValueError("optical column replay lost a protected source window")
        if (len(replay.literal_reads) != len(expected_reads)
                or tuple((int(item.increasing_side), item.coordinate) for item in replay.literal_reads)
                   != tuple((int(item.increasing_side), item.coordinate) for item in expected_reads)):
            raise ValueError("optical column replay changed its complete literal read plan")

    if work is not None:
        sites = sum(plan.row_counts[side] for side, _, _ in planned)
        retained = 4096 + 512 * len(planned) + 12 * sites
        visits = 8192 + (256 + 16 * plan.kernels[1]) * sites
        temporary = planning + retained + 256 * max(plan.row_counts)
        if not work.reserve(NativeCompartmentStage.STOCK_OPTICAL_PREFIX, visits, temporary, retain=retained):
            raise _ColumnProofUnavailable("optical column proof exceeded its original source budget")

    if validation:
        _check_source_prefixes(pixels, observation, prefixes)

    updated = tuple(values.copy() for values in prefixes)
    reads = []
    for index, (side, coordinate, target) in enumerate(planned):
        rows = plan.row_counts[side]
        if pixels is None:
            item = replay.literal_reads[index]
            encoded = item.original_rgb_hex
            if (not isinstance(encoded, str) or len(encoded) != rows * 12
                    or encoded.strip("0123456789abcdef")):
                raise ValueError("optical column replay lost a complete original RGB column")
            rgb = _read_rgb(encoded, (rows,))
        else:
            rgb = _column_rgb(pixels, side, coordinate, rows)
            encoded = _rgb_bytes(rgb)
        new_prefix = _verified_prefix_update(rgb, target, attached[side], coordinate // plan.cell_stride,
                                              plan.kernels, int(updated[side][coordinate]))
        updated[side][coordinate] = new_prefix
        reads.append(LiteralRailRead(bool(side), coordinate, encoded))

    if replay is not None and tuple(reads) != replay.literal_reads:
        raise ValueError("optical column replay changed its original RGB columns")
    intervals = tuple(_normal_interval(plan, cuts, updated, window)
                      for window in plan.protected_trace_windows)
    result = OpticalColumnProof(tuple(reads), intervals)
    if replay is not None and result != replay:
        raise ValueError("optical column replay changed its protected intervals")
    return result


def measure_optical_column_proof(pixels, exterior, work, *, replay=None) -> OpticalColumnProof | None:
    """Measure or replay the complete bounded literal-column proof."""
    try:
        return _run(pixels, exterior, work, replay)
    except _ColumnProofUnavailable:
        if replay is not None:
            raise ValueError("optical column replay did not reproduce its complete source proof")
        return None


def validate_optical_column_pixels(pixels, exterior, proof) -> None:
    """Recompute the exact source proof from the original TIFF."""
    if not isinstance(proof, OpticalColumnProof):
        raise ValueError("optical column proof has an invalid type")
    try:
        expected = _run(pixels, exterior, None, proof, validation=True)
    except _ColumnProofUnavailable as exc:
        raise ValueError("optical column proof is unavailable from the original TIFF") from exc
    if expected != proof:
        raise ValueError("optical column proof changed its original TIFF columns or intervals")


__all__ = [
    "LiteralRailRead",
    "OpticalColumnProof",
    "measure_optical_column_proof",
    "validate_optical_column_pixels",
]
