"""Replay the ordinary-report terminal stock proof.

This module is intentionally a report-side replay.  It does not run the TIFF
detector again and it never treats ``evidence`` as an authority by itself.  A
caller supplies the typed source ledger (query, edges, raw transition rows,
raw material bands, outer-material roster, occupancy and the complete native
work receipt).  The report stage supplies the exact terminal ray RGB, tile
medians, material masks and film references that were paid for by the original
run.  The replay then derives the plans again, consumes the same work steps,
and recomputes terminal connected-component evidence from the stored median
and mask.

The ordinary report does not retain a full RGB crop for the material mask.
Consequently this module proves the mask's canonical shape, padding, connected
component and terminal topology, but does not claim to independently
reclassify every RGB pixel.  A release caller must keep that limitation in its
qualification policy (or provide an additional full-crop mask check).
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import SimpleNamespace
from typing import Mapping

import numpy as np

from x5crop.domain import ObservationId
from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.measurement_model import (
    BroadMaterialTraceObservation, PhotoBoundaryMeasurementQuery, PhotoBoundaryMeasurementSet,
)
from x5crop.detection.photo_geometry.model import (
    BoundaryAxis,
)
from x5crop.detection.photo_geometry.native_aperture_raster import stock_reference_fits
from x5crop.detection.photo_geometry.native_compartment_work import (
    NativeCompartmentBudget, NativeCompartmentStage, NativeCompartmentStepWork, NativeCompartmentWork,
)
from x5crop.detection.photo_geometry.native_contact_source_faces import _full_native_sign
from x5crop.detection.photo_geometry.native_film_material import NativeFilmMaterialReference, _distance
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    guarded_color_filter_cost, guarded_color_filter_facets, guarded_color_stripes, prepare_guarded_stock_color,
    reserve_guarded_color_boundary, reserve_guarded_color_filter,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _pack, _unpack
from x5crop.detection.photo_geometry.native_separator_face_extension import _separator_face_candidates
from x5crop.detection.photo_geometry.native_source_material_reference import (
    _source_material_reference_plans,
)
from x5crop.detection.photo_geometry.native_stock_partition import reserve_stock_exterior_palettes
from x5crop.detection.photo_geometry.native_terminal_exterior_prefix import (
    terminal_exterior_extent, terminal_exterior_preflight,
)
from x5crop.detection.photo_geometry.native_terminal_face_registration import terminal_face_recovery_count
from x5crop.detection.photo_geometry.native_terminal_stock_faces import (
    NativeTerminalStockFaces, TerminalStockFaceAttempt,
    TerminalStockFacePlan, TerminalStockFaceRead, choose_terminal_stock_donor, clipped_terminal_exterior_confirmed,
    clipped_terminal_exterior_palette, clipped_terminal_stock_scene_contacts, reserve_clipped_terminal_exterior,
    reserve_terminal_exterior_traces,
    reserve_terminal_stock_color, reserve_terminal_stock_contact, reserve_terminal_stock_medians,
    reserve_terminal_stock_plan, reserve_terminal_stock_suffix, supplemental_terminal_stock_fits,
    terminal_exterior_traces_confirmed, terminal_stock_contact_cost, terminal_stock_donors, terminal_stock_face_plans,
    terminal_stock_filter_fits,
    terminal_stock_outer_roster, terminal_stock_output_protections,
    terminal_stock_reference_radii, terminal_median_rows,
    terminal_stock_scene_contacts, terminal_stock_suffix_reaches_outer_face,
    recovered_terminal_cut_window, _dense_terminal_stock_color, _read_recovered_terminal_ray,
)
from x5crop.detection.photo_geometry.observation_types import (
    AggregateEdgeResolution, BoundaryEdgeObservation,
    OuterMaterialBoundaryObservation, SeparatorBandMeasurementBasis, SeparatorBandObservation,
)
from x5crop.detection.photo_geometry.native_terminal_stock_protection import TerminalStockProtection
from x5crop.io.tiff import read_tiff
from x5crop.run_local_identity import source_identity_scope

from .native_compartment_validation import (
    _RasterWorkReplay, _replay_prior_exterior_work, _replay_stock_work, _validate_source_exterior_samples,
)


@dataclass(frozen=True, slots=True)
class TerminalStockReplayInputs:
    """Typed, independently registered inputs required by the replay.

    ``source_shape`` is the canonical ordered shape used by the terminal
    stage, i.e. ``(normal, transverse)`` rather than the TIFF's Y/X shape.
    ``raw`` is the complete transition ledger used to rebuild both original
    faces and strict film-material windows.  Its keys may be either
    ``ObservationId`` or their string representation; the replay normalizes
    both to the same immutable lookup.
    """

    source_id: str
    lane_id: str
    query: PhotoBoundaryMeasurementQuery
    source_shape: tuple[int, int]
    sequence_edges: tuple[BoundaryEdgeObservation, ...]
    raw_bands: tuple[SeparatorBandObservation, ...]
    raw: Mapping[ObservationId | str, BroadMaterialTraceObservation]
    outer_material: tuple[OuterMaterialBoundaryObservation, ...]
    occupancy: ContentOccupancyObservationSet
    direction: int
    maximum_gap: float
    work: NativeCompartmentWork
    aggregate_edges: tuple[BoundaryEdgeObservation, ...] = ()
    aggregate_resolutions: tuple[AggregateEdgeResolution, ...] = ()
    recovery_measurements: tuple[PhotoBoundaryMeasurementSet, ...] = ()


@dataclass(frozen=True, slots=True)
class TerminalStockReplayResult:
    """Verified typed result and the exact portion of the shared work ledger."""

    source_id: str
    lane_id: str
    query_id: str
    stage: NativeTerminalStockFaces
    protections: tuple[TerminalStockProtection, ...]
    consumed_work: tuple[NativeCompartmentStepWork, ...]
    next_work: NativeCompartmentStepWork | None
    remaining_work: tuple[NativeCompartmentStepWork, ...]
    verified_supported_attempts: int
    mask_topology_recomputed: bool = True
    independent_pixel_mask_recomputed: bool = False


def _strict_hex(value: object, *, byte_count: int, label: str) -> bytes:
    if type(value) is not str or value.lower() != value or len(value) != 2 * byte_count:
        raise ValueError(f"native terminal {label} is not the canonical original byte span")
    try:
        return bytes.fromhex(value)
    except ValueError as error:
        raise ValueError(f"native terminal {label} is not hexadecimal") from error


def _normalize_raw(raw: Mapping[ObservationId | str, BroadMaterialTraceObservation]):
    if not isinstance(raw, Mapping):
        raise ValueError("native terminal transition ledger is not a mapping")
    normalized = {}
    for identity, point in raw.items():
        if not isinstance(identity, (str, ObservationId)):
            raise ValueError("native terminal transition identity is not typed")
        key = ObservationId(str(identity))
        if key in normalized and normalized[key] != point:
            raise ValueError("native terminal transition ledger has duplicate identities")
        normalized[key] = point
    return normalized


def _validate_inputs(inputs: TerminalStockReplayInputs) -> None:
    if not isinstance(inputs, TerminalStockReplayInputs):
        raise TypeError("terminal stock replay requires TerminalStockReplayInputs")
    if (not inputs.source_id or not inputs.lane_id or not inputs.query.query_id
            or inputs.query.lane_id != inputs.lane_id
            or type(inputs.direction) is not int or inputs.direction not in (-1, 1)
            or len(inputs.source_shape) != 2
            or any(type(value) is not int or value <= 0 for value in inputs.source_shape)
            or not math.isfinite(float(inputs.maximum_gap))
            or inputs.maximum_gap < 0.0
            or not isinstance(inputs.work, NativeCompartmentWork)
            or inputs.work.source_id != inputs.source_id
            or inputs.work.lane_id != inputs.lane_id):
        raise ValueError("native terminal replay inputs lost their source, lane, axis or work binding")
    if inputs.query.boundary_axis not in (BoundaryAxis.X, BoundaryAxis.Y):
        raise ValueError("native terminal replay query has no registered boundary axis")
    if len({edge.observation_id for edge in inputs.sequence_edges}) != len(inputs.sequence_edges):
        raise ValueError("native terminal replay sequence edges are not unique")
    if len({band.observation_id for band in inputs.raw_bands}) != len(inputs.raw_bands):
        raise ValueError("native terminal replay raw bands are not unique")
    if len({item.observation_id for item in inputs.outer_material}) != len(inputs.outer_material):
        raise ValueError("native terminal replay outer-material roster is not unique")
    if not isinstance(inputs.occupancy, ContentOccupancyObservationSet):
        raise ValueError("native terminal replay has no typed registered occupancy")


def _replay_exterior_preflights(inputs: TerminalStockReplayInputs, work: _RasterWorkReplay) -> None:
    if work.next is not None and work.next.stage == NativeCompartmentStage.SOURCE_EXTERIOR:
        _replay_prior_exterior_work(
            SimpleNamespace(source_id=inputs.source_id, source_shape=inputs.source_shape), inputs, work,
        )
    owned = (NativeCompartmentStage.TERMINAL_STOCK_SUFFIX, NativeCompartmentStage.TERMINAL_STOCK_EXTERIOR_TRACES,
             NativeCompartmentStage.TERMINAL_STOCK_MEDIANS,
             NativeCompartmentStage.TERMINAL_STOCK_CONTACT, NativeCompartmentStage.TERMINAL_STOCK_COLOR,
             NativeCompartmentStage.CONTACT_STOCK_PLAN,
             NativeCompartmentStage.CONTACT_STOCK_READ, NativeCompartmentStage.CONTACT_STOCK_COLOR)
    while work.next is not None and work.next.stage != NativeCompartmentStage.TERMINAL_STOCK_PLAN:
        paid = work.next
        if paid.stage in owned:
            raise ValueError("terminal stock reads began outside their original work order")
        if paid.stage == NativeCompartmentStage.STOCK_EXTERIOR_PALETTE:
            if (not all(_separator_face_candidates(inputs.raw_bands))
                    or not reserve_stock_exterior_palettes(inputs.source_shape, inputs.query, work)):
                raise ValueError("native terminal work changed the original exterior palette preflight")
        else:
            # Earlier producers installed no evidence on this lane. Their
            # recorded charges still reduce this measurement's allowance.
            work.reserve(paid.stage, paid.value_visit_bound,
                         paid.live_byte_bound - work.budget.retained_bytes, retain=paid.new_retained_byte_bound)


def _decode_outer_rgb(plan: TerminalStockFacePlan, encoded: str) -> np.ndarray:
    first, past = plan.outer_read_interval
    values = len(plan.outer_face.rays) * (past - first) * 3
    raw = _strict_hex(encoded, byte_count=2 * values, label="outer RGB")
    try:
        return np.frombuffer(raw, dtype="<u2").reshape(len(plan.outer_face.rays), past - first, 3)
    except ValueError as error:
        raise ValueError("native terminal outer RGB has an invalid ray shape") from error


def _decode_medians(plan: TerminalStockFacePlan, encoded: str) -> np.ndarray:
    box = plan.source_box
    tiles = box.width // plan.stride
    rows = terminal_median_rows(plan)
    values = (rows.stop - rows.start) * tiles * 3
    raw = _strict_hex(encoded, byte_count=4 * values, label="tile medians")
    codes = np.frombuffer(raw, dtype="<u4")
    if np.any(codes > 131070):
        raise ValueError("native terminal tile medians changed their uint16 precision")
    return codes.reshape(rows.stop - rows.start, tiles, 3) * 0.5


def _read_mask(encoded: str, plan: TerminalStockFacePlan) -> np.ndarray:
    shape = (plan.source_box.height, plan.source_box.width)
    try:
        mask = _unpack(encoded, shape)
    except (TypeError, ValueError) as error:
        raise ValueError("native terminal material mask is malformed") from error
    if _pack(mask) != encoded:
        raise ValueError("native terminal material mask is not canonical")
    return mask


def _validate_read_evidence(
    plan: TerminalStockFacePlan,
    read: TerminalStockFaceRead,
    median: np.ndarray | None,
    exact_exterior: np.ndarray | None,
    work: _RasterWorkReplay,
    *,
    clipped=None,
) -> None:
    material = _read_mask(read.material_mask_hex, plan)
    planes = np.asarray(read.reference.planes)
    filtered = terminal_stock_filter_fits(plan, planes, work.budget, clipped=clipped is not None)
    reserve_terminal_stock_contact(plan, read.reference, work, filtered=filtered, clipped=clipped is not None)
    if filtered != (read.possible_mask_hex is not None):
        raise ValueError("native terminal changed its admitted color filter")
    columns = read.numerical_boundary_columns
    if filtered:
        length, width = material.shape
        facets = len(planes)
        _, held, _, _ = terminal_stock_contact_cost(plan, facets, filtered=True)
        reserve_guarded_color_filter(work, length, width, facets, len(guarded_color_filter_facets(planes)),
                                     held_bytes=held)
        possible = _read_mask(read.possible_mask_hex, plan)
        if np.any(material & ~possible):
            raise ValueError("native terminal classification leaves its necessary original color mask")
        stripes = guarded_color_stripes(possible, per_pixel=True)
        reservation = reserve_terminal_stock_color(plan, facets, stripes, work)
        if reservation is None:
            raise ValueError("native terminal has no budget for its remaining stock colors")
        sparse, temporary = reservation
        active_width = {first: past - first for first, past, active in stripes if active.any()}
        if (columns != tuple(sorted(set(columns))) or any(column not in active_width for column in columns)
                or columns and not sparse):
            raise ValueError("native terminal changed its paid numerical-boundary tiles")
        for column in columns:
            reserve_guarded_color_boundary(work, length, active_width[column], facets, temporary)
    elif columns:
        raise ValueError("native terminal retained numerical-boundary tiles without a filter")
    if clipped is None:
        recomputed = terminal_stock_scene_contacts(plan, median, material, exact_exterior)
    else:
        profiles, scale, palette = clipped
        box = plan.source_box
        first, past = plan.outer_read_interval
        top, bottom = max(first, box.top), min(past, box.bottom)
        columns = [ray.trace_px - box.left for ray in plan.outer_face.rays]
        if not np.array_equal(material[top - box.top:bottom - box.top, columns].T,
                              _distance(profiles[:, top - first:bottom - first], planes) == 0):
            raise ValueError("native terminal material mask disagrees with its original clipped rays")
        recomputed = clipped_terminal_stock_scene_contacts(plan, material, exact_exterior, profiles, scale, palette)
    if plan.recovery is not None and recomputed is not None:
        sample = read.recovered_original_sample
        if sample is not None:
            coordinates = recovered_terminal_cut_window(plan,recomputed)
            if coordinates is None:
                raise ValueError("native terminal recovery lost its conflicting original and remeasured positions")
            trace, interval = coordinates
            raw = _strict_hex(sample.original_rgb_hex, byte_count=12 * plan.long_kernel, label="signed recovery RGB")
            if (sample.registered_trace_px != trace or sample.measured_trace_px != trace
                    or not interval.contains(sample.cut_px - .5)
                    or not plan.source_box.top + plan.long_kernel <= sample.cut_px <= plan.source_box.bottom - plan.long_kernel
                    or not _full_native_sign(np.frombuffer(raw,dtype='<u2').reshape(-1,3),
                                             plan.short_kernel,plan.long_kernel,plan.inner_face.polarity)):
                raise ValueError("native terminal recovery lost its literal signed raw contact")
        else:
            recomputed = None
    elif read.recovered_original_sample is not None:
        raise ValueError("native terminal signed recovery requires the admitted connected scene")
    if recomputed != read.evidence:
        raise ValueError("native terminal proof success marker disagrees with rederived scene contacts")


def _read_exterior_mask(attempt: TerminalStockFaceAttempt, profiles: np.ndarray,
                        clipped_palette=None) -> np.ndarray | None:
    plan = attempt.plan
    if not plan.exterior_trace_ranges and not plan.narrow_band and clipped_palette is None:
        if attempt.original_exterior_mask_hex:
            raise ValueError("native terminal retained an exterior mask without measured trace ranges")
        return None
    box = plan.source_box
    mask = _read_mask(attempt.original_exterior_mask_hex, plan)
    first, past = plan.outer_read_interval
    top, bottom = max(first, box.top), min(past, box.bottom)
    rows = slice(top - box.top, bottom - box.top)
    columns = [ray.trace_px - box.left for ray in plan.outer_face.rays]
    if plan.narrow_band:
        exterior_rgb = profiles[0, -1 if plan.increasing else 0]
    else:
        exterior_rgb = attempt.exterior_trace_palettes[0][0] if clipped_palette is None else clipped_palette
    if not np.array_equal(mask[rows, columns].T,
                          np.all(profiles[:, top - first:bottom - first] == exterior_rgb, axis=2)):
        raise ValueError("native terminal exterior mask disagrees with the original outer rays")
    for low, high in plan.exterior_trace_ranges:
        left, right = max(low, box.left), min(high, box.right)
        if left < right and not np.all(mask[rows, left - box.left:right - box.left]):
            raise ValueError("native terminal exterior mask disagrees with the measured exterior rectangles")
    if clipped_palette is not None:
        edge_rows = mask[-plan.short_kernel:] if plan.increasing else mask[:plan.short_kernel]
        if not edge_rows.all():
            raise ValueError("native terminal exterior mask leaves its exact full-width TIFF rows")
    return mask


def _replay_attempt(
    attempt: TerminalStockFaceAttempt,
    expected: TerminalStockFacePlan,
    inputs: TerminalStockReplayInputs,
    work: _RasterWorkReplay,
    reference_cache: dict[int, NativeFilmMaterialReference | None],
    donor: SeparatorBandObservation,
    radii: tuple[int, ...],
) -> bool:
    if attempt.plan != expected:
        raise ValueError("native terminal attempt changed its independently derived plan")
    plan = expected
    reserve_terminal_stock_suffix(plan, work)
    profiles = _decode_outer_rgb(plan, attempt.original_outer_rgb_hex)
    scale = inputs.query.boundary_axis_scale_px_per_mm.maximum
    reaches = terminal_stock_suffix_reaches_outer_face(plan, profiles, scale)
    clipped = None
    clipped_palette = None
    if not reaches:
        clipped_palette = clipped_terminal_exterior_palette(plan, profiles, scale)
        if clipped_palette is None:
            if (attempt.original_face_medians_hex or attempt.stock_reads or attempt.exterior_trace_palettes
                    or attempt.original_exterior_mask_hex or attempt.original_clipped_exterior_rgb_hex):
                raise ValueError("native terminal retained material measurements after a failed suffix")
            return False
        reserve_clipped_terminal_exterior(plan, work)
        width, depth = plan.source_shape[1], plan.short_kernel
        original = np.frombuffer(_strict_hex(attempt.original_clipped_exterior_rgb_hex, byte_count=6 * width * depth,
                            label="clipped exterior RGB"), dtype="<u2").reshape(depth, width, 3)
        traces = [ray.trace_px for ray in plan.outer_face.rays]
        measured = profiles[:, -depth:] if plan.increasing else profiles[:, :depth]
        if not np.array_equal(original[:, traces].transpose(1, 0, 2), measured):
            raise ValueError("native terminal clipped exterior changed its original ray pixels")
        if not clipped_terminal_exterior_confirmed(plan, original, clipped_palette):
            if (attempt.original_face_medians_hex or attempt.stock_reads or attempt.original_exterior_mask_hex
                    or attempt.exterior_trace_palettes):
                raise ValueError("native terminal retained material with an unverified clipped exterior")
            return False
        clipped = profiles, scale, clipped_palette
    elif attempt.original_clipped_exterior_rgb_hex:
        raise ValueError("native terminal retained a clipped exterior after the complete suffix")

    palettes = attempt.exterior_trace_palettes
    if (len(palettes) != len(plan.exterior_trace_ranges)
            or any(not 0 <= low <= high <= 65535 for lows, highs in palettes
                   for low, high in zip(lows, highs, strict=True))):
        raise ValueError("native terminal changed the exact exterior palette measurements")
    if clipped is None:
        reserve_terminal_exterior_traces(plan, work)
        if not terminal_exterior_traces_confirmed(plan, profiles, palettes):
            if attempt.original_face_medians_hex or attempt.stock_reads or attempt.original_exterior_mask_hex:
                raise ValueError("native terminal retained material without covering its missing exterior traces")
            return False

    reserve_terminal_stock_medians(plan, work, clipped=clipped is not None)
    if clipped is not None and attempt.original_face_medians_hex:
        raise ValueError("native terminal clipped exterior did not use tile medians")
    median = _decode_medians(plan, attempt.original_face_medians_hex) if clipped is None else None
    exact_exterior = _read_exterior_mask(attempt, profiles, clipped_palette)
    reads = tuple(attempt.stock_reads)
    read_index = 0
    supported = False
    edges = {edge.observation_id: edge for edge in inputs.sequence_edges}
    for edge in inputs.aggregate_edges:
        edges.setdefault(edge.observation_id, edge)
    raw = _normalize_raw(inputs.raw)
    evidence = SimpleNamespace(source_shape=inputs.source_shape)
    replay_inputs = SimpleNamespace(query=inputs.query, source_edges=edges, points=raw)
    for radius in radii:
        read = None
        if radius not in reference_cache:
            # A failed _read_stock attempt has no report payload.  Its absence
            # is meaningful and is replayed as reference=None below.
            if read_index < len(reads) and reads[read_index].reference.radius_px == radius:
                read = reads[read_index]
                read_index += 1
                reference_cache[radius] = read.reference
            else:
                reference_cache[radius] = None
            if stock_reference_fits(inputs.source_shape, donor, edges, raw, inputs.query.trace_positions_px,
                                    radius, work.budget):
                _replay_stock_work(donor, reference_cache[radius], radius, evidence, replay_inputs,
                                   work, NativeCompartmentStage.BARRIER_REFERENCE)
            elif reference_cache[radius] is not None:
                raise ValueError("native terminal retained an unaffordable stock reference")
        else:
            reference = reference_cache[radius]
            if reference is not None:
                if read_index >= len(reads) or reads[read_index].reference.radius_px != radius:
                    raise ValueError("native terminal omitted a cached stock read payload")
                read = reads[read_index]
                read_index += 1
                if read.reference != reference:
                    raise ValueError("native terminal changed a shared stock reference")
            elif read_index < len(reads) and reads[read_index].reference.radius_px == radius:
                raise ValueError("native terminal recorded a read for a failed cached stock reference")

        reference = reference_cache[radius]
        if reference is None:
            continue
        if read is None:
            raise ValueError("native terminal stock reference lacks its report read")
        _validate_read_evidence(plan, read, median, exact_exterior, work, clipped=clipped)
        if read.evidence is not None:
            supported = True
            break
    if read_index != len(reads):
        raise ValueError("native terminal retained an unconsumed stock read")
    if supported and read_index < len(reads):
        raise ValueError("native terminal continued reading after a supported proof")
    return supported


def _terminal_outer_material(stage, inputs, raw):
    references = stage.paired_source_references
    paired = stage.paired_source_boundaries
    if not references and not paired:
        return inputs.outer_material
    if (len(references) != 2 or tuple(reference.plan.increasing_side for reference in references) != (False, True)
            or not inputs.work.steps or inputs.work.steps[0].stage != NativeCompartmentStage.SOURCE_EXTERIOR
            or references[0].plan.separator_band_id == references[1].plan.separator_band_id):
        raise ValueError("native terminal did not retain two independent source ends")

    direct_bands = tuple(band for band in inputs.raw_bands
                         if band.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE)
    plans = _source_material_reference_plans(SimpleNamespace(source_id=inputs.source_id),
        inputs.query, direct_bands, inputs.sequence_edges, inputs.maximum_gap, inputs.source_shape)
    raw_by_id = {str(identity): point for identity, point in raw.items()}
    expected_boundaries = []
    for reference in references:
        matching = tuple(ids for plan, ids in plans if plan == reference.plan)
        if len(matching) != 1:
            raise ValueError("native terminal changed the source end read plan")
        native = reference.exterior_support()
        _validate_source_exterior_samples(native, matching[0], inputs.query, raw_by_id)
        keys = tuple(("outer-material-boundary", (boundary.role.value, boundary.boundary_edge_observation_id,
                                                  boundary.exterior_edge_observation_id), boundary.observation_id)
            for boundary in paired if boundary.exterior_edge_observation_id == reference.plan.outer_edge_id)
        if len(keys) > 1:
            raise ValueError("native terminal repeated a matched source end")
        with source_identity_scope(registered_keys=keys):
            expected = reference.outer_boundary(direct_bands, inputs.sequence_edges, (), direction=inputs.direction)
        if expected is not None:
            expected_boundaries.append(expected)
    if tuple(expected_boundaries) != paired:
        raise ValueError("native terminal changed its matched original source ends")
    return terminal_stock_outer_roster(inputs.outer_material, paired)


def _replay_full_exterior(attempt, query, edges, work):
    evidence = attempt.full_exterior
    if not attempt.supported or attempt.original_clipped_exterior_rgb_hex:
        if evidence is not None:
            raise ValueError("full terminal exterior requires the original stock proof")
        return
    plan = attempt.plan
    profiles = _decode_outer_rgb(plan, attempt.original_outer_rgb_hex)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    probe = terminal_exterior_preflight(plan, profiles, scale, work.budget)
    if (probe is None) != (evidence is None):
        raise ValueError("native terminal changed which full exteriors it could observe")
    if probe is None:
        return
    interval, visits, temporary, retained = probe
    work.reserve(NativeCompartmentStage.TERMINAL_FULL_EXTERIOR, visits, temporary, retain=retained)
    first, past = interval
    width = plan.source_shape[1]
    original = np.frombuffer(_strict_hex(evidence.original_rgb_hex, byte_count=6 * (past - first) * width,
                            label="full terminal exterior RGB"), dtype="<u2").reshape(past - first, width, 3)
    earlier_first, earlier_past = plan.outer_read_interval
    lo, hi = max(first, earlier_first), min(past, earlier_past)
    traces = [ray.trace_px for ray in plan.outer_face.rays]
    if lo >= hi or not np.array_equal(original[lo-first:hi-first, traces].transpose(1, 0, 2),
                                      profiles[:, lo-earlier_first:hi-earlier_first]):
        raise ValueError("full terminal exterior changed the original registered rays")
    result = terminal_exterior_extent(plan, edges[plan.outer_face.observation_id], original, interval, scale)
    if result != evidence.measured_front:
        raise ValueError("terminal exterior changed its full-width exact scanner field")
    if result is not None:
        read = next(item for item in attempt.stock_reads if item.evidence is not None)
        box = plan.source_box
        tile = original[box.top - first:box.bottom - first, box.left:box.right]
        material = _dense_terminal_stock_color(tile, np.asarray(read.reference.planes))
        if not np.array_equal(material, _read_mask(read.material_mask_hex, plan)):
            raise ValueError("full terminal exterior lost its original film-to-photo component")


def replay_terminal_stock_faces(
    stage: NativeTerminalStockFaces,
    inputs: TerminalStockReplayInputs,
    *,
    expected_protections: tuple[TerminalStockProtection, ...] | None = None,
) -> TerminalStockReplayResult:
    """Replay one ordinary-report terminal stock stage.

    The returned ``protections`` are freshly constructed typed
    ``TerminalStockProtection`` values.  ``consumed_work`` stops immediately
    before the next unrelated stage (normally ``CONTACT_STOCK_PLAN``), so a
    caller can pass the same cursor to the next validator without dropping
    paid failed attempts.
    """
    _validate_inputs(inputs)
    if not isinstance(stage, NativeTerminalStockFaces):
        raise TypeError("native terminal replay requires a typed terminal stock stage")
    if not stage.attempts or not isinstance(stage.donor_band_id, ObservationId):
        raise ValueError("native terminal stage has no complete donor or attempts")
    if any(
        attempt.plan.source_id != inputs.source_id
        or attempt.plan.lane_id != inputs.lane_id
        or attempt.plan.query_id != inputs.query.query_id
        or attempt.plan.source_shape != inputs.source_shape
        or attempt.plan.width_axis != inputs.query.boundary_axis
        or attempt.plan.direction != inputs.direction
        for attempt in stage.attempts
    ):
        raise ValueError("native terminal stage changed its source, lane, query or axis binding")

    raw = _normalize_raw(inputs.raw)
    edges = {edge.observation_id: edge for edge in inputs.sequence_edges}
    for edge in inputs.aggregate_edges:
        edges.setdefault(edge.observation_id, edge)
    outer_material = _terminal_outer_material(stage, inputs, raw)
    donors = terminal_stock_donors(outer_material, inputs.raw_bands, edges, stage.paired_source_references,
        aggregate_resolutions=inputs.aggregate_resolutions, maximum_gap=inputs.maximum_gap)
    work = _RasterWorkReplay(inputs.work)
    _replay_exterior_preflights(inputs, work)
    recovery_count = terminal_face_recovery_count(outer_material,edges,inputs.recovery_measurements,inputs.raw_bands)
    reserve_terminal_stock_plan(inputs.query, work, inputs.occupancy.occupied_cell_count, edges,
                                inputs.raw_bands, outer_material, donors, len(inputs.aggregate_resolutions),
                                recovery_count)
    donor = choose_terminal_stock_donor(donors, inputs.source_shape, edges, raw, inputs.query, work.budget)
    if donor is None or stage.donor_band_id != donor.observation_id:
        raise ValueError("native terminal changed its independently guarded stock donor")

    expected_plans, supplemental = terminal_stock_face_plans(
        inputs.source_id,
        inputs.query,
        inputs.source_shape,
        edges,
        raw,
        outer_material,
        donor,
        inputs.occupancy,
        inputs.direction,
        paired_source_references=stage.paired_source_references,
        raw_bands=inputs.raw_bands,
        recovery_measurements=inputs.recovery_measurements if recovery_count else (),
    )

    reference_cache: dict[int, NativeFilmMaterialReference | None] = {}
    supported = 0
    donor_reference = None
    attempts = iter(stage.attempts)
    for plan in (*expected_plans, *supplemental):
        radii = terminal_stock_reference_radii(plan)
        if plan in supplemental:
            if donor_reference is None or not supplemental_terminal_stock_fits(plan, donor_reference, work.budget):
                continue
            radii = (donor_reference.radius_px,)
        attempt = next(attempts, None)
        if attempt is None:
            raise ValueError("native terminal stage omitted an admitted original plan")
        if _replay_attempt(attempt, plan, inputs, work, reference_cache, donor, radii):
            supported += 1
            if donor_reference is None:
                donor_reference = next(read.reference for read in attempt.stock_reads if read.evidence is not None)
    if next(attempts, None) is not None:
        raise ValueError("native terminal stage changed its complete original plan roster")
    if not supported:
        raise ValueError("native terminal stage was retained without a rederived supported proof")

    for attempt in stage.attempts:
        _replay_full_exterior(attempt, inputs.query, edges, work)

    protections = terminal_stock_output_protections(stage, inputs.sequence_edges)
    if expected_protections is not None and protections != tuple(expected_protections):
        raise ValueError("native terminal output protections changed after typed replay")
    return TerminalStockReplayResult(
        source_id=inputs.source_id,
        lane_id=inputs.lane_id,
        query_id=inputs.query.query_id,
        stage=stage,
        protections=protections,
        consumed_work=tuple(inputs.work.steps[:work.index]),
        next_work=work.next,
        remaining_work=tuple(inputs.work.steps[work.index:]),
        verified_supported_attempts=supported,
    )


def _validate_terminal_colors(window, plan, read):
    """Check the saved filter and its result independently against the original dense test."""
    planes = np.asarray(read.reference.planes)
    if read.possible_mask_hex is not None:
        visits, temporary = guarded_color_filter_cost(*window.shape[:2], len(planes),
                                                     len(guarded_color_filter_facets(planes)))
        work = NativeCompartmentBudget(plan.source_id, plan.lane_id, available_value_visits=visits,
                                       persistent_input_bytes=0, maximum_temporary_bytes=temporary)
        prepared = prepare_guarded_stock_color(window, planes, work_budget=work)
        if prepared is None or not np.array_equal(prepared[0], _read_mask(read.possible_mask_hex, plan)):
            raise ValueError("terminal stock filter differs from the original TIFF")
    material = _dense_terminal_stock_color(window, planes)
    if not np.array_equal(material, _read_mask(read.material_mask_hex, plan)):
        raise ValueError("terminal stock classification differs from the dense original TIFF test")
    return material


def _validate_full_exterior_pixels(ordered, increasing, saved):
    # Typed replay fixed the depth from the face and the stock box. Compare
    # every original column, including those between registered rays.
    stride = 12 * ordered.shape[1]
    depth, remainder = divmod(len(saved), stride)
    if remainder or not 0 < depth <= len(ordered):
        raise ValueError("invalid full terminal exterior length")
    original = ordered[-depth:] if increasing else ordered[:depth]
    for first in range(0, depth, 64):
        block = np.asarray(original[first:first+64], dtype='<u2').tobytes().hex()
        if not saved.startswith(block, first * stride):
            raise ValueError("full terminal exterior differs from the original TIFF")


def validate_terminal_stock_source_pixels(source, lane, *, read_proof):
    payload = lane.get("native_terminal_stock_faces")
    if not payload:
        return
    stage = read_proof(payload, NativeTerminalStockFaces)
    pixels, _, _ = read_tiff(source)
    for attempt in stage.attempts:
        plan = attempt.plan
        ordered = pixels if plan.width_axis == BoundaryAxis.Y else pixels.transpose(1, 0, 2)
        if plan.source_shape != ordered.shape[:2]:
            raise ValueError("terminal source shape differs from the original TIFF")
        first, past = plan.outer_read_interval
        traces = tuple(ray.trace_px for ray in plan.outer_face.rays)
        outer = ordered[first:past, traces].transpose(1, 0, 2)
        if not np.array_equal(outer, _decode_outer_rgb(plan, attempt.original_outer_rgb_hex)):
            raise ValueError("terminal exterior differs from the original TIFF")
        if attempt.full_exterior is not None:
            _validate_full_exterior_pixels(ordered, plan.increasing, attempt.full_exterior.original_rgb_hex)
        box = plan.source_box
        window = ordered[box.top:box.bottom, box.left:box.right]
        if attempt.original_clipped_exterior_rgb_hex:
            end = ordered[-plan.short_kernel:] if plan.increasing else ordered[:plan.short_kernel]
            if np.asarray(end, dtype="<u2").tobytes().hex() != attempt.original_clipped_exterior_rgb_hex:
                raise ValueError("clipped terminal differs from the original TIFF")
        if attempt.original_face_medians_hex:
            rows = terminal_median_rows(plan)
            median = np.median(window[rows].reshape(-1, box.width // plan.stride, plan.stride, 3), axis=2)
            if not np.array_equal(median, _decode_medians(plan, attempt.original_face_medians_hex)):
                raise ValueError("terminal scene medians differ from the original TIFF")
        elif attempt.stock_reads and not attempt.original_clipped_exterior_rgb_hex:
            raise ValueError("terminal source has no exact original scene read")
        exact = None
        if attempt.original_exterior_mask_hex:
            exact = np.all(window == outer[0, -1 if plan.increasing else 0], axis=2)
            if not np.array_equal(exact, _read_mask(attempt.original_exterior_mask_hex, plan)):
                raise ValueError("terminal exterior mask differs from the original TIFF")
        for read in attempt.stock_reads:
            radius = read.reference.radius_px
            for core in read.reference.cores:
                low, high = core.coordinate_range
                trace = core.trace
                measured = np.median(ordered[low:high, trace-radius:trace+radius+1], axis=1)
                if not np.array_equal(measured, core.transverse_median_rgb):
                    raise ValueError("terminal stock donor differs from the original TIFF")
            material = _validate_terminal_colors(window, plan, read)
            # Typed replay has reconstructed every contact. A recovered raw
            # ray also needs the original adjacent pixels around its cut.
            if plan.narrow_band or read.recovered_original_sample is not None:
                if not attempt.original_face_medians_hex:
                    raise ValueError("recovered terminal ray lost its source medians")
                evidence = terminal_stock_scene_contacts(plan, median, material, exact)
                if (evidence != read.evidence or (read.recovered_original_sample is not None
                        and (evidence is None or _read_recovered_terminal_ray(plan, evidence, window)
                             != read.recovered_original_sample))):
                    raise ValueError("recovered terminal contact differs from the original TIFF")


__all__ = [
    "TerminalStockReplayInputs",
    "TerminalStockReplayResult",
    "replay_terminal_stock_faces",
]
