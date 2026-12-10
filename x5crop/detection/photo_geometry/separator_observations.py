"""Direct separator-band observations from paired physical edge families."""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from ...domain import FiniteInterval, ObservationId, PositiveInterval
from ...image.gray import BaseGrayParameters, _luma_u16
from ...run_local_identity import run_local_id
from .model import (
    BoundaryAxis,
    BoundaryEvidenceState,
    MINIMUM_INDEPENDENT_SUPPORT_REGIONS,
    SPATIAL_SUPPORT_REGION_COUNT,
    independent_spatial_support_count,
    spatial_support_region_index,
)
from .measurement_model import (
    BroadMaterialTraceObservation,
    PhotoBoundaryMeasurementField,
    SequenceTransitionObservation,
)
from .observation_types import (
    BasicAxisProfile,
    BoundaryEdgeObservation,
    NativeBroadSeparatorCoreSample,
    NativeUniformSeparatorCore,
    ProfileRun,
    SeparatorBandObservation,
    SeparatorBandMeasurementBasis,
    SeparatorMaterialPolarity,
    SeparatorMaterialRegionObservation,
    SeparatorMaterialRegionState,
)
from .separator_material import (
    classify_separator_material_region,
    repeated_separator_material_supported,
)


NATIVE_LUMA_CODES_PER_REGISTERED_CODE = 65535.0 / 255.0


@dataclass(frozen=True)
class NativeSeparatorCoreReservation:
    """Reservation for one original material basis, including failed reads."""

    value_visit_bound: int
    retained_byte_bound: int
    scratch_byte_bound: int

    def __post_init__(self) -> None:
        if any(type(value) is not int or value <= 0 for value in (
                self.value_visit_bound, self.retained_byte_bound, self.scratch_byte_bound)):
            raise ValueError("invalid native separator core reservation")


@dataclass(frozen=True)
class NativeSeparatorCoreWork:
    axis_length: int
    direct: NativeSeparatorCoreReservation | None
    broad: NativeSeparatorCoreReservation | None

    def __post_init__(self) -> None:
        if (type(self.axis_length) is not int or self.axis_length < 2
                or self.direct is None and self.broad is None
                or any(item is not None and not isinstance(item, NativeSeparatorCoreReservation)
                       for item in (self.direct, self.broad))):
            raise ValueError("native separator core work needs an admitted measurement basis")

    @property
    def value_visit_bound(self) -> int:
        return sum(item.value_visit_bound for item in (self.direct, self.broad) if item is not None)

    @property
    def retained_byte_bound(self) -> int:
        return sum(item.retained_byte_bound for item in (self.direct, self.broad) if item is not None)

    @property
    def scratch_byte_bound(self) -> int:
        if self.direct is None:
            return self.broad.scratch_byte_bound
        if self.broad is None:
            return self.direct.scratch_byte_bound
        # The broad phase starts after the direct scratch has been released.
        return max(self.direct.scratch_byte_bound - self.broad.retained_byte_bound, self.broad.scratch_byte_bound)


def native_separator_core_reservation(profile, *, axis_length, maximum_value_visits, available_temporary_bytes,
                                      native_broad_profile=None):
    direct = _reserve_native_cores(profile, axis_length, maximum_value_visits, available_temporary_bytes, broad=False)
    broad = None
    if native_broad_profile is not None:
        broad = _reserve_native_cores(native_broad_profile, axis_length,
            maximum_value_visits - (0 if direct is None else direct.value_visit_bound),
            available_temporary_bytes - (0 if direct is None else direct.retained_byte_bound), broad=True)
    return None if direct is None and broad is None else NativeSeparatorCoreWork(axis_length, direct, broad)


def _reserve_native_cores(profile, axis_length, available_visits, available_bytes, *, broad):
    traces, runs = len(profile.trace_coordinates_px), len(profile.runs)
    if traces < SPATIAL_SUPPORT_REGION_COUNT or runs < 2:
        return None
    # Strict interiors of native neighbors are disjoint on each trace.
    # Direct uses two RGB reductions and one gray read. Broad uses Rec.709,
    # conversion, a mean and absolute differences, covered by 24 visits.
    # Each original run can occur at most twice on a trace.
    work = NativeSeparatorCoreReservation(
        (24 if broad else 8) * axis_length * traces + 256 * runs * traces,
        256 * runs * traces,
        16384 + 1024 * traces + (16 * axis_length if broad else 0),
    )
    if (work.value_visit_bound > available_visits
            or work.retained_byte_bound + work.scratch_byte_bound > available_bytes):
        return None
    return work


def _separator_core_material(
    left_by_trace: dict[int, SequenceTransitionObservation],
    right_by_trace: dict[int, SequenceTransitionObservation],
    *,
    field: PhotoBoundaryMeasurementField,
    boundary_axis: BoundaryAxis,
    trace_coordinates_px: tuple[int, ...],
) -> tuple[tuple[int, float, float], ...] | None:
    """Measure the whole directly visible band, not only its two edges."""

    samples: list[tuple[int, float, float]] = []
    for trace in trace_coordinates_px:
        start = int(math.ceil(left_by_trace[trace].canonical_coordinate_px))
        stop = int(math.floor(right_by_trace[trace].canonical_coordinate_px)) + 1
        if stop - start < 2:
            continue
        if boundary_axis == BoundaryAxis.X:
            if not 0 <= trace < field.source_gray.shape[0]:
                continue
            values = field.source_gray[trace, start:stop]
        else:
            if not 0 <= trace < field.source_gray.shape[1]:
                continue
            values = field.source_gray[start:stop, trace]
        if values.size < 2:
            continue
        numeric = values.astype(np.float64, copy=False)
        samples.append(
            (
                trace,
                float(np.mean(numeric)),
                float(np.mean(np.abs(np.diff(numeric)))),
            )
        )
    return None if not samples else tuple(samples)


def separator_interior_core_bounds(left, right) -> tuple[int, int]:
    """Return the pixel centers strictly between every admitted edge position."""
    return (math.floor(left.physical_position_interval_px.maximum) + 1,
            math.ceil(right.physical_position_interval_px.minimum))


def separator_native_broad_precision(left_by_trace, right_by_trace) -> bool | None:
    depths = {point.native_broad_luma for points in (left_by_trace, right_by_trace)
              for point in points.values() if isinstance(point, BroadMaterialTraceObservation)}
    return None if len(depths) > 1 else True in depths


def _native_broad_separator_core(left_by_trace, right_by_trace, traces, *, field, boundary_axis):
    length = field.source_extent.width if boundary_axis == BoundaryAxis.X else field.source_extent.height
    trace_length = field.source_extent.height if boundary_axis == BoundaryAxis.X else field.source_extent.width
    samples = []
    for trace in traces:
        left, right = left_by_trace[trace], right_by_trace[trace]
        start, stop = separator_interior_core_bounds(left, right)
        if not (0 <= trace < trace_length and 0 <= start <= stop - 2 and stop <= length):
            continue
        rgb = field.source_rgb[trace, start:stop] if boundary_axis == BoundaryAxis.X else field.source_rgb[start:stop, trace]
        luma = np.empty(len(rgb), dtype=np.float32)
        _luma_u16(rgb, luma, np.empty_like(luma), BaseGrayParameters())
        values = luma.astype(np.float64)
        del luma
        differences = np.diff(values)
        np.abs(differences, out=differences)
        samples.append(NativeBroadSeparatorCoreSample(trace, left.transition_id, right.transition_id,
            float(np.mean(values)), float(np.mean(differences))))
        del values, differences
    return tuple(samples)


def _native_uniform_separator_core(left_by_trace, right_by_trace, traces, *, field, boundary_axis):
    """Measure every certainly interior pixel on all original adjacent traces."""
    length = field.source_extent.width if boundary_axis == BoundaryAxis.X else field.source_extent.height
    trace_length = field.source_extent.height if boundary_axis == BoundaryAxis.X else field.source_extent.width
    core = None
    for trace in traces:
        start, stop = separator_interior_core_bounds(left_by_trace[trace], right_by_trace[trace])
        if not (0 <= trace < trace_length and 0 <= start <= stop - 2 and stop <= length):
            return None
        if boundary_axis == BoundaryAxis.X:
            values = field.source_rgb[trace, start:stop]
            gray = field.source_gray[trace, start]
        else:
            values = field.source_rgb[start:stop, trace]
            gray = field.source_gray[start, trace]
        low, high = values.min(axis=0), values.max(axis=0)
        if not np.array_equal(low, high):
            return None
        measured = NativeUniformSeparatorCore(tuple(map(int, low)), int(gray))
        if core is not None and measured != core:
            return None
        core = measured
    return core


def classify_separator_material_samples(profile, material, left_by_trace, right_by_trace, polarity, *, quantum=1.0):
    contrast_samples = []
    samples_by_region = {}
    for trace, core_tone, core_texture in material:
        left = left_by_trace[trace].left_tone_mean
        right = right_by_trace[trace].right_tone_mean
        contrast = (min(left, right) - core_tone if polarity == SeparatorMaterialPolarity.DARK
                    else core_tone - max(left, right)) / quantum
        contrast_samples.append(contrast)
        region = spatial_support_region_index(profile.trace_coordinates_px, trace)
        samples_by_region.setdefault(region, []).append((contrast, core_texture / quantum))
    regions = []
    for index, values in sorted(samples_by_region.items()):
        contrasts, textures = zip(*values, strict=True)
        contrast = FiniteInterval(min(contrasts), max(contrasts))
        texture = FiniteInterval(min(textures), max(textures))
        regions.append(SeparatorMaterialRegionObservation(
            index, len(values), contrast, texture, classify_separator_material_region(contrast, texture),
        ))
    return tuple(contrast_samples), tuple(regions)


def _separator_band_from_edges(
    left: BoundaryEdgeObservation,
    right: BoundaryEdgeObservation,
    *,
    profile: BasicAxisProfile,
    runs_by_id: dict[str, ProfileRun],
    transitions: dict[str, SequenceTransitionObservation],
    field: PhotoBoundaryMeasurementField,
    boundary_axis: BoundaryAxis,
    frame_width_px: PositiveInterval,
    measurement_basis: SeparatorBandMeasurementBasis,
    adjacent_trace_coordinates_px: tuple[int, ...],
    measure_uniform_core: bool,
    measure_native_broad_core: bool,
) -> SeparatorBandObservation | None:
    """Build one directly observed band from two physical edge families."""

    if (
        left.fit_position_interval_px.center
        >= right.fit_position_interval_px.center
    ):
        return None
    polarity = {
        (-1, 1): SeparatorMaterialPolarity.DARK,
        (1, -1): SeparatorMaterialPolarity.LIGHT,
    }.get((left.polarity, right.polarity))
    if polarity is None:
        return None
    shared_traces = tuple(
        sorted(
            set(left.trace_coordinates_px)
            & set(right.trace_coordinates_px)
            & set(adjacent_trace_coordinates_px)
        )
    )
    support_region_count = independent_spatial_support_count(
        profile.trace_coordinates_px,
        shared_traces,
    )
    if support_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
        return None
    gap = FiniteInterval(
        max(
            0.0,
            right.fit_position_interval_px.minimum
            - left.fit_position_interval_px.maximum,
        ),
        max(
            0.0,
            right.fit_position_interval_px.maximum
            - left.fit_position_interval_px.minimum,
        ),
    )
    if gap.maximum >= frame_width_px.minimum:
        # A region that can contain a complete format frame is not one
        # adjacency's separator material.  It may be coarse support or an
        # unresolved missing-frame region, but it cannot bind END -> START.
        return None
    left_run = runs_by_id[left.run_id]
    right_run = runs_by_id[right.run_id]
    native_left, native_right = (
        {transitions[str(identity)].trace_coordinate_px: transitions[str(identity)]
         for identity in edge.transition_ids}
        for edge in (left, right)
    )
    native_broad = separator_native_broad_precision(native_left, native_right)
    if native_broad is None or (native_broad and not measure_native_broad_core):
        return None
    broad_samples = ()
    quantum = 1.0
    if native_broad:
        broad_samples = _native_broad_separator_core(native_left, native_right, shared_traces,
            field=field, boundary_axis=boundary_axis)
        material = tuple((sample.trace_coordinate_px, sample.luma_mean, sample.luma_texture)
                         for sample in broad_samples)
        left_by_trace, right_by_trace = native_left, native_right
        quantum = NATIVE_LUMA_CODES_PER_REGISTERED_CODE
    else:
        material = _separator_core_material(native_left, native_right,
            field=field, boundary_axis=boundary_axis, trace_coordinates_px=shared_traces)
        left_by_trace, right_by_trace = (
            {transitions[str(identity)].trace_coordinate_px: transitions[str(identity)]
             for identity in run.transition_ids}
            for run in (left_run, right_run)
        )
    if not material:
        return None
    observed_material_region_count = independent_spatial_support_count(
        profile.trace_coordinates_px,
        tuple(item[0] for item in material),
    )
    if observed_material_region_count < MINIMUM_INDEPENDENT_SUPPORT_REGIONS:
        return None
    material_contrast_samples, material_regions = classify_separator_material_samples(
        profile, material, left_by_trace, right_by_trace, polarity, quantum=quantum,
    )
    native_uniform_core = None
    if (measure_uniform_core and len(material_regions) == SPATIAL_SUPPORT_REGION_COUNT
            and not repeated_separator_material_supported(material_regions)):
        measured = _native_uniform_separator_core(native_left, native_right, shared_traces,
            field=field, boundary_axis=boundary_axis)
        if measured is not None:
            interior = tuple((trace, float(measured.registered_gray), 0.0) for trace in shared_traces)
            contrasts, regions = classify_separator_material_samples(profile, interior, native_left, native_right, polarity)
            if all(region.state == SeparatorMaterialRegionState.SUPPORTED for region in regions):
                native_uniform_core = measured
                material, material_contrast_samples, material_regions = interior, contrasts, regions
    material_support_region_count = sum(
        item.state == SeparatorMaterialRegionState.SUPPORTED
        for item in material_regions
    )
    repeated_material = repeated_separator_material_supported(
        material_regions
    )
    source_wide_conflict = (
        len(material_regions) == SPATIAL_SUPPORT_REGION_COUNT
        and not repeated_material
    )
    if (
        not repeated_material
        and not source_wide_conflict
    ):
        return None
    material_contrast = float(
        np.median(np.asarray(material_contrast_samples, dtype=np.float64))
    )
    core_texture_samples = tuple(item[2] / quantum for item in material)
    core_texture = float(
        np.median(np.asarray(core_texture_samples, dtype=np.float64))
    )
    transition_ids = tuple(
        sorted(
            {
                identity
                for identity in (*left.transition_ids, *right.transition_ids)
                if transitions[str(identity)].trace_coordinate_px
                in shared_traces
            },
            key=str,
        )
    )
    identity = ObservationId(
        run_local_id(
            "separator-band",
            polarity.value,
            left.observation_id,
            right.observation_id,
            gap.minimum.hex(),
            gap.maximum.hex(),
        )
    )
    return SeparatorBandObservation(
        observation_id=identity,
        left_edge_observation_id=left.observation_id,
        right_edge_observation_id=right.observation_id,
        left_run_id=left.run_id,
        right_run_id=right.run_id,
        measurement_basis=measurement_basis,
        material_polarity=polarity,
        gap_interval_px=gap,
        transition_ids=transition_ids,
        material_support_region_count=material_support_region_count,
        continuous_support_fraction=min(
            left.continuous_support_fraction,
            right.continuous_support_fraction,
        ),
        material_contrast=material_contrast,
        material_contrast_interval=FiniteInterval(
            min(material_contrast_samples),
            max(material_contrast_samples),
        ),
        core_texture=core_texture,
        core_texture_interval=FiniteInterval(
            min(core_texture_samples),
            max(core_texture_samples),
        ),
        material_regions=material_regions,
        evidence_state=(
            BoundaryEvidenceState.CONTRADICTION
            if source_wide_conflict
            else BoundaryEvidenceState.SUPPORT
        ),
        native_uniform_core=native_uniform_core,
        native_broad_core_samples=broad_samples,
    )


def separator_native_candidate_pairs(
    profile: BasicAxisProfile,
    edges: tuple[BoundaryEdgeObservation, ...],
    transitions: dict[str, SequenceTransitionObservation],
) -> dict[tuple[str, str], list[int]]:
    """Retain original native neighbours, including unfitted run barriers."""
    edges_by_run_id = {edge.run_id: edge for edge in edges}
    edge_raw_ids = {edge.run_id: frozenset(edge.transition_ids) for edge in edges}
    alias_groups: dict[ObservationId, list[BoundaryEdgeObservation]] = {}
    for edge in edges:
        if edge.raw_evidence_group_id is not None:
            alias_groups.setdefault(edge.raw_evidence_group_id, []).append(edge)
    complete_aliases: dict[ObservationId, BoundaryEdgeObservation] = {}
    for identity, group in alias_groups.items():
        complete = max(group, key=lambda edge: len(edge_raw_ids[edge.run_id]))
        if all(edge.polarity == complete.polarity
               and edge_raw_ids[edge.run_id] < edge_raw_ids[complete.run_id]
               for edge in group if edge is not complete):
            complete_aliases[identity] = complete

    native_runs_by_trace: dict[int, dict[float, set[tuple[str, ObservationId]]]] = {}
    for run in profile.runs:
        for identity in run.transition_ids:
            transition = transitions[str(identity)]
            native_runs_by_trace.setdefault(
                transition.trace_coordinate_px, {},
            ).setdefault(transition.canonical_coordinate_px, set()).add((run.run_id, identity))

    def fitted_neighbour(members: set[tuple[str, ObservationId]]) -> BoundaryEdgeObservation | None:
        if len(members) == 1:
            run_id, identity = next(iter(members))
            return edges_by_run_id.get(run_id) if identity in edge_raw_ids.get(run_id, ()) else None
        # A repeated raw occurrence is still one point on this trace. The
        # registered fitted owner must contain that exact original point.
        if len({identity for _, identity in members}) != 1:
            return None
        fitted = tuple(edges_by_run_id[run_id] for run_id, identity in members
                       if identity in edge_raw_ids.get(run_id, ()))
        if len(fitted) <= 1:
            return fitted[0] if fitted else None
        group_id = fitted[0].raw_evidence_group_id
        if group_id is None or any(edge.raw_evidence_group_id != group_id for edge in fitted):
            return None
        complete = complete_aliases.get(group_id)
        return complete if any(edge is complete for edge in fitted) else None

    candidate_pairs: dict[tuple[str, str], list[int]] = {}
    for trace in profile.trace_coordinates_px:
        native_runs = native_runs_by_trace.get(trace, {})
        coordinates = sorted(native_runs)
        neighbours = tuple(fitted_neighbour(native_runs[coordinate]) for coordinate in coordinates)
        for left, right in zip(neighbours, neighbours[1:]):
            if left is None or right is None:
                # An unrelated coincident or unfitted raw point remains a
                # barrier even if no fitted edge can claim it.
                continue
            if (left.polarity, right.polarity) in {(-1, 1), (1, -1)}:
                candidate_pairs.setdefault((left.run_id, right.run_id), []).append(
                    trace
                )
    return candidate_pairs


def build_format_separator_bands(
    profile: BasicAxisProfile,
    edges: tuple[BoundaryEdgeObservation, ...],
    transitions: dict[str, SequenceTransitionObservation],
    field: PhotoBoundaryMeasurementField,
    boundary_axis: BoundaryAxis,
    frame_width_px: PositiveInterval,
    *,
    measurement_basis: SeparatorBandMeasurementBasis,
    measure_uniform_core: bool = False,
    measure_native_broad_core: bool = False,
) -> tuple[SeparatorBandObservation, ...]:
    """Verify adjacent dark-valley or light-peak edges as material.

    Format gap priors never filter observations.  A normal, very wide or
    otherwise abnormal directly visible band enters the same material
    measurement while it remains narrower than one complete format frame.
    A region wide enough to contain a frame cannot prove one adjacency.
    Placement authority is assigned only after role binding.
    The two edges must be neighbours on a trace. Skipping over another
    transition would turn photo content or several structures into one false
    separator and creates quadratic work.
    """
    ordered = tuple(sorted(edges, key=lambda item: (
        item.fit_position_interval_px.center, str(item.observation_id))))
    if len(ordered) < 2:
        return ()
    if not isinstance(frame_width_px, PositiveInterval):
        raise TypeError("separator frame-width authority must be positive")
    if measure_uniform_core and measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE:
        raise ValueError("native separator cores require the original direct measurement")
    if measure_native_broad_core and measurement_basis != SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE:
        raise ValueError("native broad separator cores require the original broad traces")
    runs_by_id = {run.run_id: run for run in profile.runs}
    edges_by_run_id = {edge.run_id: edge for edge in ordered}
    candidate_pairs = separator_native_candidate_pairs(profile, ordered, transitions)

    values: dict[str, SeparatorBandObservation] = {}
    for left_run_id, right_run_id in sorted(candidate_pairs):
        left_edge = edges_by_run_id[left_run_id]
        right_edge = edges_by_run_id[right_run_id]
        maximum_gap = max(
            0.0,
            right_edge.fit_position_interval_px.maximum
            - left_edge.fit_position_interval_px.minimum,
        )
        if maximum_gap >= frame_width_px.minimum:
            continue
        candidate = _separator_band_from_edges(
            left_edge,
            right_edge,
            profile=profile,
            runs_by_id=runs_by_id,
            transitions=transitions,
            field=field,
            boundary_axis=boundary_axis,
            frame_width_px=frame_width_px,
            measurement_basis=measurement_basis,
            adjacent_trace_coordinates_px=tuple(
                candidate_pairs[(left_run_id, right_run_id)]
            ),
            measure_uniform_core=measure_uniform_core,
            measure_native_broad_core=measure_native_broad_core,
        )
        if candidate is not None:
            values[str(candidate.observation_id)] = candidate
    return tuple(values[key] for key in sorted(values))
