"""Register outer material and its inner-edge hypothesis, not an exclusion."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
import math
from statistics import median

from ...domain import EvidenceState, FiniteInterval, ObservationId
from ...run_local_identity import run_local_id
from .model import (
    BoundaryEvidenceState,
    BoundaryRole,
    SPATIAL_SUPPORT_REGION_COUNT,
    spatial_support_region_index,
)
from .measurement_model import SequenceTransitionObservation
from .observation_types import (
    BasicAxisProfile,
    AggregateEdgeResolution,
    BoundaryEdgeObservation,
    OuterMaterialBoundaryObservation,
    BoundaryEdgeMeasurementBasis,
    SeparatorBandMeasurementBasis,
    SeparatorBandObservation,
    SeparatorMaterialPolarity,
)


@dataclass(frozen=True)
class _ResolvedMaterialBand:
    band: SeparatorBandObservation
    left_edge: BoundaryEdgeObservation
    right_edge: BoundaryEdgeObservation


def validate_material_band_sources(material_bands, sequence_edges, cross_height_edges,
                                   broad_material_edges, edge_resolutions, outer_boundaries, *,
                                   transition_by_id: Mapping[str, SequenceTransitionObservation],
                                   profiles: Mapping[SeparatorBandMeasurementBasis, BasicAxisProfile],
                                   registered_region_transition_ids: Mapping[
                                       SeparatorBandMeasurementBasis, tuple[tuple[ObservationId, ...], ...]],
                                   source_axis_length: int | None = None):
    """Bind raw material to its own edges; this grants no terminal or ordinal."""
    sources = {
        SeparatorBandMeasurementBasis.DIRECT_TRACE: {
            edge.observation_id: edge for edge in sequence_edges
            if edge.measurement_basis in (BoundaryEdgeMeasurementBasis.DIRECT_TRACE,
                                          BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)},
        SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE: {
            edge.observation_id: edge for edge in cross_height_edges},
        SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE: {
            edge.observation_id: edge for edge in broad_material_edges},
    }
    bands = {band.observation_id: band for band in material_bands}
    pairs = {(band.measurement_basis, band.left_edge_observation_id, band.right_edge_observation_id)
             for band in material_bands}
    if not profiles.keys() <= sources.keys() or any(band.measurement_basis not in profiles for band in material_bands):
        raise ValueError("raw material validation requires its registered raw profile basis")
    if len(bands) != len(material_bands) or len(pairs) != len(material_bands):
        raise ValueError("raw material bands must be registered once")
    runs_by_basis = {basis: {run.run_id: run for run in profile.runs} for basis, profile in profiles.items()}
    for basis, profile in profiles.items():
        if (profile.axis_name != "sequence" or len({run.run_id for run in profile.runs}) != len(profile.runs)
                or {identity for run in profile.runs for identity in run.transition_ids}
                != {identity for region in registered_region_transition_ids[basis] for identity in region}):
            raise ValueError("raw material profile lost its complete registered region transitions")
        if profile.trace_coordinates_px != tuple(sorted({trace for run in profile.runs for trace in run.trace_coordinates_px})):
            raise ValueError("raw material profile changed its complete registered trace inventory")
        for run in profile.runs:
            if tuple(sorted({transition_by_id[str(identity)].trace_coordinate_px
                             for identity in run.transition_ids})) != run.trace_coordinates_px:
                raise ValueError("raw material run changed its registered trace coordinates")
    from .separator_observations import (
        classify_separator_material_samples, separator_interior_core_bounds, separator_native_candidate_pairs,
    )
    native_pairs = {basis: separator_native_candidate_pairs(profile, tuple(sources[basis].values()), transition_by_id)
                    for basis, profile in profiles.items()}
    for band in material_bands:
        edges = sources[band.measurement_basis]
        left, right = edges.get(band.left_edge_observation_id), edges.get(band.right_edge_observation_id)
        if left is None or right is None:
            raise ValueError("raw material band lost its original edge source")
        runs = runs_by_basis[band.measurement_basis]
        if any(edge.run_id not in runs or not set(edge.transition_ids).issubset(runs[edge.run_id].transition_ids)
               for edge in (left, right)):
            raise ValueError("raw material edge leaves its original registered run")
        polarity = {(-1, 1): SeparatorMaterialPolarity.DARK,
                    (1, -1): SeparatorMaterialPolarity.LIGHT}.get((left.polarity, right.polarity))
        gap = FiniteInterval(
            max(0., right.fit_position_interval_px.minimum-left.fit_position_interval_px.maximum),
            max(0., right.fit_position_interval_px.maximum-left.fit_position_interval_px.minimum))
        if (band.left_run_id != left.run_id or band.right_run_id != right.run_id
                or left.fit_position_interval_px.center >= right.fit_position_interval_px.center
                or polarity is None or band.material_polarity != polarity
                or band.gap_interval_px != gap
                or band.continuous_support_fraction != min(
                    left.continuous_support_fraction, right.continuous_support_fraction)):
            raise ValueError("raw material band changed its original edge geometry or polarity")
        try:
            left_points, right_points = (
                {identity: transition_by_id[str(identity)] for identity in edge.transition_ids}
                for edge in (left, right))
            points = left_points | right_points
            retained_traces = {points[identity].trace_coordinate_px for identity in band.transition_ids}
        except KeyError as exc:
            raise ValueError("raw material band lost its registered transitions") from exc
        left_by_trace, right_by_trace = (
            {point.trace_coordinate_px: point for point in values.values()}
            for values in (left_points, right_points))
        adjacent_traces = (set(native_pairs[band.measurement_basis].get((left.run_id, right.run_id), ()))
                           & set(left.trace_coordinates_px) & set(right.trace_coordinates_px))
        expected = tuple(sorted((identity for identity, point in points.items()
                                 if point.trace_coordinate_px in adjacent_traces), key=str))
        if (band.transition_ids != expected
                or not retained_traces.issubset(left_by_trace.keys() & right_by_trace.keys())
                or any(left_by_trace[trace].canonical_coordinate_px >= right_by_trace[trace].canonical_coordinate_px
                       for trace in retained_traces)):
            raise ValueError("raw material band lost its complete paired trace transitions or native adjacency")
        region_counts = Counter(spatial_support_region_index(profiles[band.measurement_basis].trace_coordinates_px, trace)
                                for trace in retained_traces)
        if any(region.sample_count > region_counts[region.region_index] for region in band.material_regions):
            raise ValueError("raw material samples exceed their registered paired traces")
        if band.measurement_basis == SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE:
            _validate_native_broad_core(
                band, profiles[band.measurement_basis], left_by_trace, right_by_trace, retained_traces,
                source_axis_length)
        core = band.native_uniform_core
        if core is not None:
            profile = profiles[band.measurement_basis]
            traces = tuple(sorted(retained_traces))
            for trace in traces:
                start, stop = separator_interior_core_bounds(left_by_trace[trace], right_by_trace[trace])
                if not 0 <= start <= stop - 2 <= profile.coordinate_count - 2:
                    raise ValueError("native material core leaves its complete original interior")
            contrast_samples, regions = classify_separator_material_samples(profile,
                tuple((trace, float(core.registered_gray), 0.0) for trace in traces),
                left_by_trace, right_by_trace, polarity)
            if regions != band.material_regions or median(contrast_samples) != band.material_contrast:
                raise ValueError("native material core changed its original contrast or paired trace coverage")
    resolutions = {item.support_observation_id: item for item in edge_resolutions}
    edges = {edge.observation_id: edge for edge in sequence_edges}
    for outer in outer_boundaries:
        for identity in outer.supporting_band_observation_ids:
            band = bands.get(identity)
            resolved = (None if band is None else _resolve_material_band(
                band, edge_resolutions=resolutions, edges_by_id=edges))
            if resolved is None or {
                    resolved.left_edge.observation_id, resolved.right_edge.observation_id} != {
                    outer.boundary_edge_observation_id, outer.exterior_edge_observation_id}:
                raise ValueError("outer material boundary lost its registered raw material pair")


def _validate_native_broad_core(band, profile, left_by_trace, right_by_trace, retained_traces, source_axis_length):
    from .separator_observations import (
        NATIVE_LUMA_CODES_PER_REGISTERED_CODE, classify_separator_material_samples,
        separator_interior_core_bounds, separator_native_broad_precision,
    )

    native = separator_native_broad_precision(left_by_trace, right_by_trace)
    samples = band.native_broad_core_samples
    if native is None or native != bool(samples):
        raise ValueError("raw broad material mixed intensity scales or lost its native interior")
    if not native:
        return
    if source_axis_length is None:
        raise ValueError("native broad separator lost its original source extent or work admission")
    required = []
    for trace in sorted(retained_traces):
        left, right = left_by_trace[trace], right_by_trace[trace]
        start, stop = separator_interior_core_bounds(left, right)
        if 0 <= start <= stop - 2 and stop <= source_axis_length:
            required.append((trace, left.transition_id, right.transition_id))
    if tuple(required) != tuple((sample.trace_coordinate_px, sample.left_transition_id, sample.right_transition_id)
                                for sample in samples):
        raise ValueError("native broad separator changed its certainly interior raw pairs")
    quantum = NATIVE_LUMA_CODES_PER_REGISTERED_CODE
    contrast, regions = classify_separator_material_samples(profile,
        tuple((sample.trace_coordinate_px, sample.luma_mean, sample.luma_texture) for sample in samples),
        left_by_trace, right_by_trace, band.material_polarity, quantum=quantum)
    texture = tuple(sample.luma_texture / quantum for sample in samples)
    if (regions != band.material_regions or median(contrast) != band.material_contrast
            or FiniteInterval(min(contrast), max(contrast)) != band.material_contrast_interval
            or median(texture) != band.core_texture
            or FiniteInterval(min(texture), max(texture)) != band.core_texture_interval):
        raise ValueError("native broad separator changed its same-scale material statistics")


def _resolve_material_band(
    band: SeparatorBandObservation,
    *,
    edge_resolutions: dict[ObservationId, AggregateEdgeResolution],
    edges_by_id: dict[ObservationId, BoundaryEdgeObservation],
) -> _ResolvedMaterialBand | None:
    edge_ids = (
        band.left_edge_observation_id,
        band.right_edge_observation_id,
    )
    if band.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE:
        resolved: list[ObservationId] = []
        for identity in edge_ids:
            resolution = edge_resolutions.get(identity)
            if (
                resolution is None
                or resolution.state != EvidenceState.SUPPORTED
                or resolution.final_edge_observation_id is None
            ):
                return None
            resolved.append(resolution.final_edge_observation_id)
        edge_ids = (resolved[0], resolved[1])
    left = edges_by_id.get(edge_ids[0])
    right = edges_by_id.get(edge_ids[1])
    if (
        left is None
        or right is None
        or left.observation_id == right.observation_id
        or left.fit_position_interval_px.center
        >= right.fit_position_interval_px.center
    ):
        return None
    return _ResolvedMaterialBand(band, left, right)


def observe_outer_material_boundaries(
    material_bands: tuple[SeparatorBandObservation, ...],
    aggregate_edge_resolutions: tuple[AggregateEdgeResolution, ...],
    sequence_edges: tuple[BoundaryEdgeObservation, ...],
    *,
    direction: int,
    intrinsic_authority_edge_ids: frozenset[ObservationId],
    maximum_material_width_px: float,
) -> tuple[OuterMaterialBoundaryObservation, ...]:
    """Collapse correlated same-role material bands into outer-boundary facts.

    A full three-region band is self-supporting.  A two-region band may transfer
    authority exactly once, from an independently authoritative exterior edge
    to the inner aperture boundary.  Only the unique spatially outermost pair
    within the calibrated local-gap width is retained.  The fact remains
    candidate-local: it can support only the first START or the last END,
    never an internal role. Material alone does not distinguish film outside
    the aperture from a uniform strip inside it; the exterior edge retains
    any independently established coordinate authority.
    """

    if direction not in {-1, 1}:
        raise ValueError("outer material direction must be -1 or 1")
    if (
        not math.isfinite(maximum_material_width_px)
        or maximum_material_width_px <= 0.0
    ):
        raise ValueError("outer material width ceiling must be positive")
    if any(
        not isinstance(identity, ObservationId)
        for identity in intrinsic_authority_edge_ids
    ):
        raise TypeError("outer material intrinsic authority ids are invalid")
    edges_by_id = {item.observation_id: item for item in sequence_edges}
    if len(edges_by_id) != len(sequence_edges):
        raise ValueError("outer material edge ledger must be unique")
    resolutions_by_id = {
        item.support_observation_id: item
        for item in aggregate_edge_resolutions
    }
    if len(resolutions_by_id) != len(aggregate_edge_resolutions):
        raise ValueError("outer material aggregate resolutions must be unique")

    grouped: dict[
        tuple[BoundaryRole, ObservationId, ObservationId],
        list[_ResolvedMaterialBand],
    ] = {}
    for band in material_bands:
        if (
            band.evidence_state != BoundaryEvidenceState.SUPPORT
            or band.gap_interval_px.maximum
            > maximum_material_width_px
        ):
            continue
        resolved = _resolve_material_band(
            band,
            edge_resolutions=resolutions_by_id,
            edges_by_id=edges_by_id,
        )
        if resolved is None:
            continue
        resolved_material_maximum = max(
            0.0,
            resolved.right_edge.fit_position_interval_px.maximum
            - resolved.left_edge.fit_position_interval_px.minimum,
        )
        if resolved_material_maximum > maximum_material_width_px:
            continue
        physical_pair = (
            (resolved.left_edge, resolved.right_edge)
            if direction > 0
            else (resolved.right_edge, resolved.left_edge)
        )
        first_roles = frozenset(physical_pair[0].qualified_anchor_roles)
        second_roles = frozenset(physical_pair[1].qualified_anchor_roles)
        if first_roles == second_roles == frozenset((BoundaryRole.START,)):
            role = BoundaryRole.START
            exterior, boundary = physical_pair
        elif first_roles == second_roles == frozenset((BoundaryRole.END,)):
            role = BoundaryRole.END
            boundary, exterior = physical_pair
        else:
            continue
        exterior_is_intrinsic = (
            exterior.observation_id in intrinsic_authority_edge_ids
        )
        if (
            band.material_support_region_count
            < SPATIAL_SUPPORT_REGION_COUNT
            and not exterior_is_intrinsic
        ):
            continue
        grouped.setdefault(
            (
                role,
                boundary.observation_id,
                exterior.observation_id,
            ),
            [],
        ).append(resolved)

    outermost_keys: set[
        tuple[BoundaryRole, ObservationId, ObservationId]
    ] = set()
    for role in (BoundaryRole.START, BoundaryRole.END):
        role_keys = tuple(key for key in grouped if key[0] == role)
        if not role_keys:
            continue
        choose_minimum = (
            role == BoundaryRole.START and direction > 0
        ) or (role == BoundaryRole.END and direction < 0)
        ordered = tuple(
            sorted(
                role_keys,
                key=lambda key: (
                    edges_by_id[key[2]].fit_position_interval_px.center
                    * (1.0 if choose_minimum else -1.0),
                    str(key[2]),
                    str(key[1]),
                ),
            )
        )
        selected = ordered[0]
        selected_exterior = edges_by_id[selected[2]].fit_position_interval_px
        if any(
            not (
                selected_exterior.maximum < other.minimum
                if choose_minimum
                else other.maximum < selected_exterior.minimum
            )
            for other in (
                edges_by_id[key[2]].fit_position_interval_px
                for key in ordered[1:]
            )
        ):
            continue
        outermost_keys.add(selected)

    observations: list[OuterMaterialBoundaryObservation] = []
    for role, boundary_id, exterior_id in sorted(
        outermost_keys,
        key=lambda item: (item[0].value, str(item[1]), str(item[2])),
    ):
        supports = grouped[(role, boundary_id, exterior_id)]
        boundary = edges_by_id[boundary_id]
        exterior = edges_by_id[exterior_id]
        low, high = sorted(
            (boundary, exterior),
            key=lambda item: item.fit_position_interval_px.center,
        )
        material_interval = FiniteInterval(
            max(
                0.0,
                high.fit_position_interval_px.minimum
                - low.fit_position_interval_px.maximum,
            ),
            max(
                0.0,
                high.fit_position_interval_px.maximum
                - low.fit_position_interval_px.minimum,
            ),
        )
        identity = ObservationId(
            run_local_id(
                "outer-material-boundary",
                role.value,
                boundary_id,
                exterior_id,
            )
        )
        observations.append(
            OuterMaterialBoundaryObservation(
                observation_id=identity,
                evidence_group_id=identity,
                role=role,
                boundary_edge_observation_id=boundary_id,
                exterior_edge_observation_id=exterior_id,
                supporting_band_observation_ids=tuple(
                    sorted(
                        {
                            support.band.observation_id
                            for support in supports
                        }
                    )
                ),
                measurement_bases=tuple(
                    item
                    for item in SeparatorBandMeasurementBasis
                    if item
                    in {
                        support.band.measurement_basis
                        for support in supports
                    }
                ),
                material_polarities=tuple(
                    item
                    for item in SeparatorMaterialPolarity
                    if item
                    in {
                        support.band.material_polarity
                        for support in supports
                    }
                ),
                material_interval_px=material_interval,
                independent_support_region_count=max(
                    support.band.material_support_region_count
                    for support in supports
                ),
                exterior_edge_has_intrinsic_authority=(
                    exterior_id in intrinsic_authority_edge_ids
                ),
            )
        )
    return tuple(
        sorted(observations, key=lambda item: str(item.observation_id))
    )


__all__ = [
    "observe_outer_material_boundaries",
]
