"""Replay native material-to-boundary provenance without choosing ordinals."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
import json
import re

from x5crop.detection.photo_geometry.aggregate_edge_support import (
    placement_sequence_edges_with_material_support, resolve_aggregate_edge_support,
    resolve_aggregate_separator_support,
)
from x5crop.detection.photo_geometry.aggregate_edge_work import (
    AggregateEdgeWork, aggregate_edge_retained_byte_bound, aggregate_edge_value_visit_bound,
    validate_aggregate_edge_work_stages,
)
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.sequence_connections import (
    SequenceConnectionEvidence, apply_sequence_connections,
)
from x5crop.detection.photo_geometry.observation_types import (
    AggregateEdgeResolution, BoundaryEdgeMeasurementBasis,
    BasicAxisProfile, BoundaryEdgeObservation, OuterMaterialBoundaryObservation,
    SeparatorBandMeasurementBasis, SeparatorBandObservation,
)
from x5crop.detection.photo_geometry.outer_material import (
    observe_outer_material_boundaries, validate_material_band_sources,
)
from x5crop.detection.photo_geometry.separator_observations import (
    NativeSeparatorCoreWork, native_separator_core_reservation,
)
from x5crop.detection.photo_geometry.template_direct_role_authority import intrinsic_direct_role_authority_bases
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_measurement_plan import _gap_interval_px, _scaled_extent
from x5crop.detection.photo_geometry.template_phase_model import TemplatePhaseInput
from x5crop.report.read_models import typed_read_model
from x5crop.domain import ObservationId


def _derived_physical_records(values, *, outer=False):
    records = []
    identities = set()
    for item in values:
        record = typed_read_model(item)
        identity = record["observation_id"]
        if identity in identities:
            raise ValueError("derived material identities must remain one-to-one")
        identities.add(identity)
        prefix = ("outer-material-boundary" if outer else "aggregate-separator-band"
                  if item.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE else None)
        if prefix is not None and re.fullmatch(rf"{prefix}:[1-9][0-9]*", identity) is None:
            raise ValueError("derived material identity is not a registered run-local name")
        if outer:
            if record.pop("evidence_group_id") != record["observation_id"]:
                raise ValueError("outer material changed its correlated identity")
            record.pop("observation_id")
        else:
            # The original material projection precedes the native rail reads.
            # The latter have a separate source and attachment replay.
            record.pop("native_gap_bound")
            if item.measurement_basis != SeparatorBandMeasurementBasis.DIRECT_TRACE:
                record.pop("observation_id")
        records.append(json.dumps(record, sort_keys=True, separators=(",", ":")))
    return Counter(records)


def replay_registered_aggregate_edges(lane, *, read_proof):
    """Rebuild both complete stages from the pre-connection source ledger."""
    proof = read_proof(lane["sequence_polarity_views"], SequencePolarityProof)
    phase_input = read_proof(lane["phase_input"], TemplatePhaseInput)
    if proof.source is None or phase_input.sequence_measurement_sets != proof.source.measurements:
        raise ValueError("aggregate resolution changed its original query inventory")
    return _replay_aggregate_stages(proof, lane["observations"], lane["measurement_work"]["aggregate_edge_work"],
                                    read_proof=read_proof)


def _replay_aggregate_stages(proof, observations, raw_work, *, read_proof):
    source = proof.source
    if source is None or not source.measurements:
        raise ValueError("aggregate resolution lost its original registered source")
    baseline = source.normalization_baseline or source.measurements[0]
    lattice = baseline.query.trace_positions_px
    original = (proof.baseline_observations if proof.coherent_role_projection is None
                else proof.coherent_role_projection)
    transitions = {str(point.transition_id): point
                   for measurement in source.measurements
                   for point in (*measurement.transitions, *measurement.cross_height_transitions,
                                 *measurement.broad_material_transitions)}
    works = tuple(read_proof(item, AggregateEdgeWork) for item in raw_work)
    validate_aggregate_edge_work_stages(works)
    remaining = max(0, source.maximum_value_visits - proof.work.value_visit_bound)
    persistent = proof.work.persistent_input_bytes + proof.work.retained_bytes
    resolved = original
    for basis, key, result_key, recorded_work in zip(
            (BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
             BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE),
            ("cross_height_edges", "broad_material_edges"),
            ("cross_height_edge_resolutions", "broad_material_edge_resolutions"), works, strict=True):
        aggregates = tuple(read_proof(item, BoundaryEdgeObservation)
                           for item in observations[key])
        result = resolve_aggregate_edge_support(resolved, aggregates, transitions,
            registered_trace_lattice=lattice, aggregate_basis=basis,
            bind_direct_edge=basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE,
            maximum_value_visits=remaining, maximum_temporary_bytes=source.maximum_temporary_bytes,
            persistent_input_bytes=persistent,
            registered_measurements=source.measurements)
        recorded = tuple(read_proof(item, AggregateEdgeResolution)
                         for item in observations[result_key])
        if result.work != recorded_work or result.resolutions != recorded:
            raise ValueError("aggregate resolution changed its complete physical matches or original work")
        resolved = result.edges
        remaining = max(0, remaining - result.work.value_visit_bound)
        persistent += result.work.retained_byte_bound
    return resolved


def validate_native_broad_registration(lane, proof, *, source_extent, read_proof, direct_profile=None):
    registration = lane["native_broad_registration"]
    works = lane["aggregate_edge_work"]
    aggregate_work = tuple(read_proof(raw, AggregateEdgeWork) for raw in works)
    count = sum(item.native_broad_bound_edge_count for item in aggregate_work)
    source = None if proof is None else proof.source
    baseline = None if source is None else source.normalization_baseline
    reads = 0 if baseline is None else baseline.coverage.native_broad_pixel_query_count
    if reads:
        from x5crop.detection.photo_geometry.model import BoundaryAxis
        from x5crop.detection.photo_geometry.registered_measurement import native_broad_baseline_pixel_queries

        length = source_extent.width if baseline.query.boundary_axis == BoundaryAxis.X else source_extent.height
        if reads != native_broad_baseline_pixel_queries(baseline.query, length):
            raise ValueError("ordinary report changed its native material trace work")
    if source is not None and any(point.native_broad_luma != bool(reads) for measurement in source.measurements
                                  for point in measurement.broad_material_transitions):
        raise ValueError("ordinary report changed the original broad measurement precision")
    if not reads and not count and registration is None:
        return
    if not reads or not isinstance(registration, dict) or set(registration) != {
            "cross_height_edges", "broad_material_edges", "cross_height_edge_resolutions",
            "broad_material_edge_resolutions", "supported_edges", "material_profile", "raw_bands",
            "coverage_peak_temporary_bytes"}:
        raise ValueError("ordinary report lost its complete native broad registration")
    resolved = _replay_aggregate_stages(proof, registration, works, read_proof=read_proof)
    expected = tuple(edge for edge in resolved if edge.native_broad_supports)
    actual = tuple(read_proof(raw, BoundaryEdgeObservation) for raw in registration["supported_edges"])
    if len(expected) != count or {item.observation_id: item for item in expected} != {
            item.observation_id: item for item in actual} or len(actual) != count:
        raise ValueError("ordinary report changed its native broad qualified boundaries")
    if direct_profile is None:
        raise ValueError("ordinary native broad core lost its original direct stage")
    _validate_native_broad_material(lane, registration, proof, baseline, direct_profile, length,
                                    aggregate_work, resolved, read_proof=read_proof)


def _validate_native_broad_material(lane, registration, proof, baseline, direct_profile, axis_length,
                                    aggregate_work, resolved, *, read_proof):
    source = proof.source
    profile = read_proof(registration["material_profile"], BasicAxisProfile)
    coverage_peak = registration["coverage_peak_temporary_bytes"]
    known_peak = max(m.coverage.peak_temporary_bytes for m in (baseline, *source.measurements))
    if type(coverage_peak) is not int or not known_peak <= coverage_peak <= source.maximum_temporary_bytes:
        raise ValueError("ordinary native broad material lost its preceding measurement storage")
    work = lane["native_separator_core_work"]
    work = None if work is None else read_proof(work, NativeSeparatorCoreWork)
    expected = native_separator_core_reservation(direct_profile, axis_length=axis_length,
        maximum_value_visits=max(0, source.maximum_value_visits - proof.work.value_visit_bound
                                 - aggregate_edge_value_visit_bound(aggregate_work)),
        available_temporary_bytes=max(0, source.maximum_temporary_bytes - max(coverage_peak,
            proof.work.persistent_input_bytes + proof.work.retained_bytes
            + aggregate_edge_retained_byte_bound(aggregate_work))),
        native_broad_profile=profile)
    if work != expected:
        raise ValueError("ordinary broad separator core changed its complete source reservation")

    broad_basis = SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE
    raw_bands = tuple(read_proof(item, SeparatorBandObservation) for item in registration["raw_bands"])
    broad_edges = tuple(read_proof(item, BoundaryEdgeObservation) for item in registration["broad_material_edges"])
    broad_resolutions = tuple(read_proof(item, AggregateEdgeResolution)
                              for item in registration["broad_material_edge_resolutions"])
    transitions = {str(point.transition_id): point for m in source.measurements for point in m.broad_material_transitions}
    region_parents = tuple(path for m in source.measurements if m.broad_material_association is not None
                           for path in m.broad_material_association.paths)
    validate_material_band_sources(raw_bands, (), (), broad_edges, (), (), transition_by_id=transitions,
        profiles={broad_basis: profile}, registered_region_transition_ids={broad_basis: region_parents},
        source_axis_length=None if work is None or work.broad is None else axis_length)
    bands = tuple(read_proof(item, SeparatorBandObservation) for item in lane["separator_bands"])
    projected = resolve_aggregate_separator_support(raw_bands, broad_resolutions, resolved,
        tuple(band for band in bands if band.measurement_basis != broad_basis), aggregate_basis=broad_basis)
    if _derived_physical_records(projected) != _derived_physical_records(
            band for band in bands if band.measurement_basis == broad_basis):
        raise ValueError("ordinary separator changed its same-scale broad material projection")


def validate_registered_material_evidence(lane, *, native_compartment=None, native_face_extensions=(),
                                          refuted_band_ids=frozenset(), optical_ordinals=None, single_aperture=None):
    # Decode through the same strict typed owner used by the other report
    # replays; importing locally avoids a validator module cycle.
    from .report_validation import _read_common_proof, _validate_separator_material_states
    observations = lane["observations"]
    raw = observations.get("raw_material_bands")
    if not isinstance(raw, list):
        raise ValueError("lane lost its original raw material-band ledger")
    _validate_separator_material_states(raw)
    read = lambda key, model: tuple(_read_common_proof(item, model) for item in observations[key])
    bands = read("raw_material_bands", SeparatorBandObservation)
    edges = read("sequence_edges", BoundaryEdgeObservation)
    cross = read("cross_height_edges", BoundaryEdgeObservation)
    broad = read("broad_material_edges", BoundaryEdgeObservation)
    cross_resolutions = read("cross_height_edge_resolutions", AggregateEdgeResolution)
    broad_resolutions = read("broad_material_edge_resolutions", AggregateEdgeResolution)
    resolutions = (*cross_resolutions, *broad_resolutions)
    outer = read("outer_material_boundaries", OuterMaterialBoundaryObservation)
    native_outer = tuple(item for item in outer
                         if item.native_source_exterior is not None or item.native_leading_material is not None)
    recorded_outer = tuple(item for item in outer if item not in native_outer)
    phase_input = _read_common_proof(lane["phase_input"], TemplatePhaseInput)
    resolved = replay_registered_aggregate_edges(lane, read_proof=_read_common_proof)
    transitions = {str(point.transition_id): point
                   for measurement in phase_input.sequence_measurement_sets
                   for point in (*measurement.transitions, *measurement.cross_height_transitions,
                                 *measurement.broad_material_transitions)}
    work = lane["measurement_work"].get("native_separator_core_work")
    core_work = None if work is None else _read_common_proof(work, NativeSeparatorCoreWork)
    validate_material_band_sources(bands, edges, cross, broad, resolutions, recorded_outer,
        transition_by_id=transitions,
        profiles={basis: _read_common_proof(lane["search"][key], BasicAxisProfile)
                  for basis, key in (
                      (SeparatorBandMeasurementBasis.DIRECT_TRACE, "sequence_profile"),
                      (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE, "cross_height_profile"),
                      (SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE, "broad_material_profile"))},
        registered_region_transition_ids={basis: tuple(tuple(ObservationId(identity) for identity in region["transition_ids"])
                                                      for region in observations[key])
            for basis, key in (
                (SeparatorBandMeasurementBasis.DIRECT_TRACE, "side_transition_regions"),
                (SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE, "cross_height_transition_regions"),
                (SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE, "broad_material_transition_regions"))},
        source_axis_length=None if core_work is None or core_work.broad is None else core_work.axis_length)

    # Replay retains the entire pre-filter pool, including standalone facts
    # that do not yet have material/phase permission. A failed stage supplies
    # only its unchanged original input, never a successful resolution prefix.
    direct = tuple(b for b in bands if b.measurement_basis == SeparatorBandMeasurementBasis.DIRECT_TRACE)
    projected_cross = resolve_aggregate_separator_support(
        tuple(b for b in bands if b.measurement_basis == SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE),
        cross_resolutions, resolved, direct,
        aggregate_basis=SeparatorBandMeasurementBasis.CROSS_HEIGHT_AGGREGATE)
    projected_broad = resolve_aggregate_separator_support(
        tuple(b for b in bands if b.measurement_basis == SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE),
        broad_resolutions, resolved, (*direct, *projected_cross),
        aggregate_basis=SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE)
    projected = (*direct, *projected_cross, *projected_broad)
    if not refuted_band_ids.issubset(band.observation_id for band in projected):
        raise ValueError("separator refutation lost its original material band")
    projected = tuple(band for band in projected if band.observation_id not in refuted_band_ids)
    recorded = read("separator_bands", SeparatorBandObservation)
    if tuple(extension for band in recorded for extension in band.native_face_extensions) != native_face_extensions:
        raise ValueError("registered separator faces changed their validated source measurements")
    film_bands = tuple(band for band in recorded if band.measurement_basis == SeparatorBandMeasurementBasis.NATIVE_FILM_MATERIAL)
    registered_bands = tuple(replace(band, native_face_extensions=()) if band.native_face_extensions else band
                             for band in recorded if band.measurement_basis != SeparatorBandMeasurementBasis.NATIVE_FILM_MATERIAL)
    if _derived_physical_records(projected) != _derived_physical_records(registered_bands):
        raise ValueError("registered separator material changed its original projection")
    # Registration preceded pitch/W calibration. Rebuild its fixed format
    # ceiling from the original scale authority, never a later fitted gap.
    geometry = _read_common_proof(lane["source_scan_geometry"], SourceScanGeometry)
    frame, scale = geometry.frame_spec, geometry.width_state.scale_authority
    original_width = _scaled_extent(frame.frame_width_mm, scale, *frame.width_factor_bounds)
    registration_gap = _gap_interval_px(frame, scale, original_width)
    observed = observe_outer_material_boundaries(bands, resolutions, resolved,
        direction=phase_input.template.direction,
        maximum_material_width_px=registration_gap.maximum,
        intrinsic_authority_edge_ids=frozenset(intrinsic_direct_role_authority_bases(
            resolved, phase_input.sequence_measurement_sets)))
    native_edges = tuple(edge for edge in edges if edge.measurement_basis == BoundaryEdgeMeasurementBasis.NATIVE_FILM_MATERIAL)
    if optical_ordinals is not None:
        from x5crop.detection.photo_geometry.native_film_material import native_film_material_bands

        derived,_ = native_film_material_bands(optical_ordinals.film_registration)
        members = {identity for band in film_bands for identity in
                   (band.left_edge_observation_id,band.right_edge_observation_id)}
        expected = (*(edge for edge in derived if edge.observation_id in members),
                    *(edge for _,edge in optical_ordinals.interface_photo_edges))
        if native_outer or tuple(native_edges)!=expected:
            raise ValueError("optical material registration changed its validated terminal or original film faces")
    elif single_aperture is not None:
        if native_outer or film_bands or native_edges != single_aperture.role_edges:
            raise ValueError("complete aperture changed the validated native role edges")
    elif native_outer or film_bands or native_edges:
        if native_compartment is None:
            raise ValueError("native film material lacks its original aperture compartment evidence")
        from .native_compartment_validation import validate_native_compartment_material
        proof = _read_common_proof(lane["sequence_polarity_views"], SequencePolarityProof)
        baseline = proof.source.normalization_baseline
        validate_native_compartment_material(native_compartment, native_edges, film_bands, native_outer,
            original_edges=resolved, direct_bands=direct, query=baseline.query,
            transitions={**transitions, **{str(point.transition_id): point for point in baseline.transitions}},
            registration_gap=registration_gap.maximum)
    expected_edges = placement_sequence_edges_with_material_support(
        resolved, (*projected_cross, *projected_broad), (*observed, *native_outer))
    expected_ids = {edge.observation_id for edge in (*expected_edges, *native_edges)}
    expected_outer = tuple(item for item in observed if {
        item.boundary_edge_observation_id, item.exterior_edge_observation_id}.issubset(expected_ids))
    connection = (None if lane["sequence_connections"] is None else
                  _read_common_proof(lane["sequence_connections"], SequenceConnectionEvidence))
    expected_edges = apply_sequence_connections((*expected_edges, *native_edges), connection)
    if (_derived_physical_records(expected_outer, outer=True) != _derived_physical_records(recorded_outer, outer=True)
            or expected_edges != edges):
        raise ValueError("outer material or placement edges changed their original registered evidence")
