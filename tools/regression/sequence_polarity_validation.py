"""Replay complete signed native views without borrowing candidate authority."""

from x5crop.domain import WorkspaceExtent
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.photo_geometry.model import BoundaryAxis, QueryPurpose
from x5crop.detection.photo_geometry.observation_types import (
    AggregateEdgeResolution, BoundaryEdgeObservation, SeparatorBandMeasurementBasis, SeparatorBandObservation,
)
from x5crop.detection.photo_geometry.outer_material import validate_material_band_sources
from x5crop.detection.photo_geometry.separator_observations import NativeSeparatorCoreWork, native_separator_core_reservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof
from x5crop.detection.photo_geometry.sequence_polarity_views import prepare_sequence_polarity_views
from x5crop.detection.photo_geometry.sequence_connections import sequence_connection_persistent_input_bound
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements
from .material_registration_validation import validate_native_broad_registration


def replay_sequence_polarity(proof):
    """Restore physical keys, then replay all admitted and rejected obligations."""
    source = proof.source
    if source is None:
        if proof.registered_query_ids:
            raise ValueError('native polarity proof omitted its original source')
        return None
    keys = []
    regions = {}
    for query in proof.query_proofs:
        for view in query.views:
            for assessment in view.assessments:
                region = assessment.region
                keys.append(('sequence-polarity-region',
                    (view.polarity, *map(str, sorted(region.transition_ids,key=str))), region.region_id))
                regions[region.region_id] = region
    raw = {point.transition_id:point for measured in source.measurements for point in measured.transitions}
    for item in proof.edge_assessments:
        if item.observation is None:
            continue
        region = regions[item.region_id]
        total = sum(raw[identity].polarity for identity in region.transition_ids)
        polarity = 1 if total > 0 else -1 if total < 0 else 0
        keys.append(('boundary-edge', (region.region_id,
            float(region.position_interval_px.minimum).hex(), float(region.position_interval_px.maximum).hex(),
            polarity), str(item.observation.observation_id)))
    for group in proof.raw_identity_groups:
        keys.append(('sequence-raw-source-group', tuple(map(str,group.transition_ids)),str(group.group_id)))
    with source_identity_scope(registered_keys=keys,
            reserved_ids=(str(edge.observation_id) for edge in proof.baseline_observations)):
        replayed = prepare_sequence_polarity_views(source.measurements, source.original_regions,
            source.baseline_profile, proof.baseline_observations,
            reference_trace_px=source.reference_trace_px,
            boundary_axis_scale_px_per_mm=source.boundary_axis_scale_px_per_mm,
            maximum_value_visits=source.maximum_value_visits,
            maximum_temporary_bytes=source.maximum_temporary_bytes,
            persistent_input_bytes=proof.work.persistent_input_bytes,
            normalization_baseline=source.normalization_baseline, exterior_texture_replay=proof.exterior_pairs)
    if replayed.proof != proof:
        raise ValueError('native polarity changed its complete raw, failed alternatives, physical proof or work')
    return replayed


def validate_sequence_polarity(record, *, read_proof):
    extent = WorkspaceExtent(**record['measurement']['source_extent'])
    source_id = record['measurement']['source_id']
    development = {} if record['development'] is None else {
        lane['lane_id']:lane for lane in record['development']['lanes']}
    for lane in record['photo_geometry']['lanes']:
        raw, raw_work = lane['sequence_polarity_views'],lane['sequence_polarity_work']
        proof = None
        if raw is None:
            if raw_work is not None:
                raise ValueError('native polarity lost its complete source proof')
            groups = {}
            replayed = None
        else:
            proof = read_proof(raw,SequencePolarityProof)
            if typed_read_model(proof.work) != raw_work or proof.source is None:
                raise ValueError('native polarity changed its ordinary work or source')
            source = proof.source
            if (source.maximum_value_visits > 128*extent.width*extent.height
                    or source.maximum_temporary_bytes > 10*extent.width*extent.height+32*1024*1024):
                raise ValueError('native polarity exceeded the original shared source ceiling')
            measurements = source.measurements
            if source.normalization_baseline is not None:
                measurements = (source.normalization_baseline,*measurements)
            if any(item.query.lane_id != lane['lane_id'] for item in measurements):
                raise ValueError('native polarity borrowed another source lane')
            validate_peak_source_measurements(measurements,source_id=source_id,source_extent=extent)
            replayed = replay_sequence_polarity(proof)
            groups = {str(edge.observation_id):typed_read_model(edge.raw_evidence_group_id)
                      for edge in replayed.sequence_edges}
        validate_native_broad_registration(lane, proof, source_extent=extent, read_proof=read_proof,
                                           direct_profile=None if replayed is None else replayed.sequence_profile)
        separator_bands = tuple(read_proof(item, SeparatorBandObservation) for item in lane['separator_bands'])
        registered_bands = {str(item.observation_id): item for item in separator_bands}
        if len(registered_bands) != len(separator_bands):
            raise ValueError('ordinary separator material identities must be unique')
        for assessment in lane['retained_adjacency_assessments']:
            for continuity in assessment['continuity']:
                if any(identity not in registered_bands for identity in continuity['separator_band_observation_ids']):
                    raise ValueError('ordinary adjacency lost its registered separator material')
        bands = tuple(band for band in separator_bands if band.native_uniform_core is not None)
        raw_core_work = lane['native_separator_core_work']
        core_work = None if raw_core_work is None else read_proof(raw_core_work, NativeSeparatorCoreWork)
        if core_work is not None:
            if replayed is None or source.normalization_baseline is None:
                raise ValueError('native separator core reservation lost its original direct queries')
            if not source.normalization_baseline.coverage.native_broad_pixel_query_count:
                axis = source.normalization_baseline.query.boundary_axis
                expected = native_separator_core_reservation(replayed.sequence_profile,
                    axis_length=extent.width if axis == BoundaryAxis.X else extent.height,
                    maximum_value_visits=source.maximum_value_visits-proof.work.value_visit_bound,
                    available_temporary_bytes=source.maximum_temporary_bytes)
                if core_work != expected:
                    raise ValueError('native separator core changed its original reservation dimensions')
        if bands:
            if core_work is None or core_work.direct is None:
                raise ValueError('native separator core bands have no original reservation')
            transitions = {str(point.transition_id): point
                           for measured in source.measurements for point in measured.transitions}
            basis = SeparatorBandMeasurementBasis.DIRECT_TRACE
            validate_material_band_sources(bands, replayed.sequence_edges, (), (), (), (),
                transition_by_id=transitions, profiles={basis: replayed.sequence_profile},
                registered_region_transition_ids={basis: tuple(region.transition_ids for region in replayed.side_regions)})

        def visit(value):
            if isinstance(value,dict):
                if ('raw_evidence_group_id' in value
                        and value['raw_evidence_group_id'] != groups.get(value['observation_id'])):
                    raise ValueError('native raw correlation changed in a geometry consumer')
                for key,child in value.items():
                    if key not in {'sequence_polarity_views','sequence_connections'}:
                        visit(child)
            elif isinstance(value,list):
                for child in value:
                    visit(child)
        visit(lane)
        if lane['lane_id'] in development:
            detail = development[lane['lane_id']]
            if lane['separator_bands'] != detail['observations']['separator_bands']:
                raise ValueError('development separator material changed its original ordinary evidence')
            if (detail['sequence_polarity_views'] != raw
                    or detail['measurement_work']['sequence_polarity_work'] != raw_work):
                raise ValueError('development native polarity changed production facts')
            visit(detail)
            if replayed is not None and (
                    detail['observations']['side_transition_regions'] != typed_read_model(replayed.side_regions)
                    or detail['search']['sequence_profile'] != typed_read_model(replayed.sequence_profile)):
                raise ValueError('native polarity changed its original profiles or published a partial view')
            if replayed is not None:
                observations = detail['observations']
                registration = lane['native_broad_registration']
                if registration is not None and any(registration[key] != observations[key] for key in (
                        'cross_height_edges', 'broad_material_edges', 'cross_height_edge_resolutions',
                        'broad_material_edge_resolutions')):
                    raise ValueError('development changed the ordinary native broad registration')
                if registration is not None and (
                        registration['material_profile'] != detail['search']['broad_material_profile']
                        or registration['raw_bands'] != [band for band in observations['raw_material_bands']
                            if band['measurement_basis'] == SeparatorBandMeasurementBasis.BROAD_MATERIAL_TRACE.value]
                        or registration['coverage_peak_temporary_bytes'] != max(
                            item['peak_temporary_bytes'] for item in detail['measurement_work']['coverage_receipts'])):
                    raise ValueError('development changed the ordinary native broad core sources')
                proof.validate_native_observations(
                    tuple(read_proof(edge, BoundaryEdgeObservation) for edge in observations['sequence_edges']),
                    tuple(read_proof(item, AggregateEdgeResolution) for item in (
                        *observations['cross_height_edge_resolutions'], *observations['broad_material_edge_resolutions'])),
                )


def validate_development_sequence_polarity(lane, production, measurements, *, bounds, exterior, read_proof):
    raw = production['sequence_polarity_views']
    if raw is None:
        raise ValueError('registered lane omitted its native polarity obligations')
    proof = read_proof(raw,SequencePolarityProof)
    source = proof.source
    windows = tuple(item for item in measurements if item.query.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
    baseline = next(item for item in measurements if item.query.purpose == QueryPurpose.SEQUENCE_BASELINE)
    if source is None or source.measurements != windows or source.normalization_baseline != baseline:
        raise ValueError('native polarity changed its complete registered original queries')
    pixels = sum(item.coverage.pixel_query_count for item in measurements)
    visits = sum(item.coverage.value_visit_bound for item in measurements)
    count = (len(proof.baseline_observations)+len(lane['observations']['cross_height_edges'])
             +len(lane['observations']['broad_material_edges']))
    persistent = sequence_connection_persistent_input_bound(measurements,count,exterior.query.work_box.height)
    if (source.maximum_value_visits != max(0,bounds.max_pixel_queries-pixels-visits)
            or source.maximum_temporary_bytes != bounds.max_peak_temporary_bytes
            or proof.work.persistent_input_bytes != persistent):
        raise ValueError('native polarity changed its original shared-pool admission')
