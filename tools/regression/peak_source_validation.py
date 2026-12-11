"""Replay source-bound coarse/native links and their ordinary report uses."""

from x5crop.report.read_models import typed_read_model
from x5crop.detection.photo_geometry.coarse_native_association import associate_coarse_native_lines, native_line_alternatives
from x5crop.detection.photo_geometry.coarse_native_association_model import CoarseNativeLineAssociation
from x5crop.detection.photo_geometry.coarse_strip_support import CoarseStripSupport
from x5crop.detection.photo_geometry.template_registration import (
    RegisteredCrossEvidence, validate_global_cross_family_uses,
)
from x5crop.detection.photo_geometry.template_cross_model import CrossEvidence
from x5crop.detection.photo_geometry.transition_peak_validation import validate_peak_source_measurements


def validate_native_position_projection_work(receipt, *, observations, bindings, local_scopes):
    """Recount source registrations and every executed local scope independently."""
    local_ids = {binding.observation_id for binding in bindings
                 if binding.evidence == CrossEvidence.TEMPLATE_LOCAL_REFINEMENT}
    originals = (observation for observation in observations if observation.observation_id not in local_ids)
    regions = [observation.physical_line_region for observation in originals]
    regions.extend(scope.fitted_observation.physical_line_region for scope in local_scopes
                   if scope.fitted_observation is not None)
    counts = sum(region is not None for region in regions)
    vertices = sum(len(region.vertices) for region in regions if region is not None)
    if (receipt.native_position_projection_count, receipt.native_position_projection_vertex_count) != (counts,vertices):
        raise ValueError('native Cross projection work omitted an original registration or executed local scope')


def _early_frame_stage(lane, read_proof):
    if 'photo_frame_registration_stage' not in lane:
        return None
    from .photo_frame_report_validation import read_photo_frame_registration_stage
    return read_photo_frame_registration_stage(lane, read_proof=read_proof)


def validate_ordinary_peak_associations(record, *, read_proof, source_extent):
    source_id = record["measurement"].get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise ValueError("report lost its original peak source identity")
    constraints = {}
    for lane in record["photo_geometry"]["lanes"]:
        proofs = tuple(read_proof(value, CoarseNativeLineAssociation) for value in lane["coarse_native_associations"])
        if len(proofs) > 2 or len({proof.coarse_track.side for proof in proofs}) != len(proofs):
            raise ValueError("coarse/native association changed its two original sides")
        raw_base = lane["base_cross_registration"]
        stage = _early_frame_stage(lane, read_proof)
        if (bool(proofs) or lane["native_continuity"] is not None or stage is not None
                or lane['coherent_cross_role_work'] is not None) != (raw_base is not None):
            raise ValueError("native association lost its candidate-independent base registration")
        base = None if raw_base is None else read_proof(raw_base, RegisteredCrossEvidence)
        if base is not None:
            validate_global_cross_family_uses(base.family_resolutions)
        if (base is not None and base.membership_receipt is not None
                and base.membership_receipt.native_fit_prefix is not None):
            raise ValueError('ordinary Cross base borrowed native Frame fit credit')
        if ((None if base is None else typed_read_model(base.coherent_role_work))
                != lane['coherent_cross_role_work']):
            raise ValueError('ordinary Cross role work lost its complete base registration')
        if base is not None:
            validate_native_position_projection_work(base.work_receipt,
                observations=base.observations,bindings=(*base.top_bindings,*base.bottom_bindings),
                local_scopes=base.local_refinement_scopes)
        alternatives = None if base is None else native_line_alternatives(base)
        for proof in proofs:
            mapped = frozenset(link.native_transition.transition_id for link in proof.correspondences)
            candidates = tuple(binding for binding in (*base.top_bindings, *base.bottom_bindings)
                if binding.role == proof.native_observation.role and binding.role_authorized
                and binding.evidence == CrossEvidence.DIRECT and not binding.conditional_family_ids
                and mapped.issubset(next(item.transition_ids for item in base.observations
                                       if item.observation_id == binding.observation_id)))
            if (base.local_refinement_scope_count or base.local_refinement_scopes
                    or alternatives is None or proof.alternatives != alternatives
                    or len(candidates) != 1 or candidates[0].observation_id != proof.native_observation.observation_id
                    or proof.native_observation not in base.observations):
                raise ValueError("native association changed its complete independent continuation universe")
            if (proof.native_query.lane_id != lane["lane_id"] or any(
                    group.source.source_id != source_id or group.source.source_extent != source_extent
                    for link in proof.correspondences for group in (link.coarse_group, link.native_group))):
                raise ValueError("coarse/native association changed its source or registered lane")
            constraints[str(proof.coarse_track.observation_id)] = typed_read_model(proof.constraint)

    def visit(value):
        if isinstance(value, dict):
            if "coarse_native_constraint" in value:
                expected = constraints.get(value["observation_id"])
                if value["coarse_native_constraint"] != expected:
                    raise ValueError("output binding changed its independent native support constraint")
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    visit(record["photo_geometry"])
    if record["development"] is not None:
        visit(record["development"]["lanes"])


def validate_development_peak_associations(lane, production_lane, measurements, *,
                                         source_id, source_extent, bounds, read_proof):
    coarse = read_proof(lane["search"]["coarse_strip_support"], CoarseStripSupport)
    validate_peak_source_measurements(measurements, source_id=source_id,
                                      source_extent=source_extent, coarse_support=coarse)
    base = read_proof(lane["base_cross_registration"], RegisteredCrossEvidence)
    validate_global_cross_family_uses(base.family_resolutions)
    stage = _early_frame_stage(lane, read_proof)
    if production_lane["base_cross_registration"] != (
            lane["base_cross_registration"] if (production_lane["coarse_native_associations"]
                or production_lane["native_continuity"] is not None or stage is not None
                or lane['measurement_work']['coherent_cross_role_work'] is not None) else None):
        raise ValueError("ordinary native association changed its original base registration")
    work = lane["measurement_work"]
    from x5crop.detection.photo_geometry.template_projection_snapshots import ProjectionSnapshotWork
    snapshots = (None if work.get('projection_snapshot_work') is None else
                 read_proof(work['projection_snapshot_work'], ProjectionSnapshotWork))
    source_width_chain_bytes = work["source_width_chain_retained_bytes"]
    source_width_chain_visits = work["source_width_chain_value_visit_bound"]
    from x5crop.detection.photo_geometry.aggregate_edge_work import (
        AggregateEdgeWork, aggregate_edge_value_visit_bound,
        validate_aggregate_edge_work_stages,
    )
    if "aggregate_edge_work" not in work:
        raise ValueError("coarse/native association lost its aggregate edge work")
    aggregate_edge_work = tuple(
        read_proof(item, AggregateEdgeWork)
        for item in work["aggregate_edge_work"]
    )
    validate_aggregate_edge_work_stages(aggregate_edge_work)
    base_visits = sum(item.coverage.value_visit_bound for item in measurements)
    base_visits += source_width_chain_visits
    base_visits += aggregate_edge_value_visit_bound(aggregate_edge_work)
    from x5crop.detection.photo_geometry.separator_observations import NativeSeparatorCoreWork
    core = (None if work.get('native_separator_core_work') is None else
            read_proof(work['native_separator_core_work'], NativeSeparatorCoreWork))
    base_visits += 0 if core is None else core.value_visit_bound
    from x5crop.detection.photo_geometry.native_separator_rails import NativeSeparatorRailStage
    rails = (None if work.get("native_separator_rail_stage") is None else
             read_proof(work["native_separator_rail_stage"],NativeSeparatorRailStage))
    base_visits += 0 if rails is None else rails.value_visit_bound
    from x5crop.detection.photo_geometry.native_terminal_padding_model import NativeSourceTerminalWork
    terminal = (None if work.get("native_source_terminal_work") is None else
                read_proof(work["native_source_terminal_work"], NativeSourceTerminalWork))
    base_visits += 0 if terminal is None else terminal.value_visit_bound
    from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentWork
    compartment = (None if work.get("native_compartment_work") is None else
                   read_proof(work["native_compartment_work"], NativeCompartmentWork))
    base_visits += 0 if compartment is None else compartment.value_visit_bound
    from x5crop.detection.photo_geometry.native_contact_material import NativeContactMaterialStage
    contact = (None if work.get('contact_material_stage') is None else
               read_proof(work['contact_material_stage'], NativeContactMaterialStage))
    base_visits += 0 if contact is None else contact.value_visit_bound
    base_visits += 0 if snapshots is None else snapshots.charged_value_visit_bound
    from x5crop.detection.photo_geometry.sequence_connection_model import SequenceConnectionWork
    from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityWork
    from x5crop.detection.photo_geometry.template_runtime_model import late_measurement_peak
    sequence_work = (None if work['sequence_connection_work'] is None else
                     read_proof(work['sequence_connection_work'],SequenceConnectionWork))
    polarity = (None if work['sequence_polarity_work'] is None else
                read_proof(work['sequence_polarity_work'],SequencePolarityWork))
    base_visits += (0 if sequence_work is None else sequence_work.value_visit_bound)
    base_visits += (0 if polarity is None else polarity.value_visit_bound)
    from x5crop.detection.photo_geometry.coherent_cross_roles import CoherentCrossRoleWork
    coherent = (None if work['coherent_cross_role_work'] is None else
                read_proof(work['coherent_cross_role_work'],CoherentCrossRoleWork))
    base_visits += 0 if coherent is None else coherent.value_visit_bound
    base_visits += work['photo_frame_cross_role_value_visit_bound']
    base_peak = late_measurement_peak(tuple(item.coverage for item in measurements),
        None, sequence_work,
        source_width_chain_retained_bytes=source_width_chain_bytes, sequence_polarity=polarity,
        coherent_cross_role=coherent, projection_snapshot_work=snapshots,
        aggregate_edge_work=aggregate_edge_work,native_separator_core_work=core,contact_material_stage=contact,
        native_separator_rail_stage=rails, native_source_terminal_work=terminal, native_compartment_work=compartment)
    proofs, association_work = associate_coarse_native_lines(coarse, measurements, base,
        maximum_value_visits=max(0, bounds.max_pixel_queries - work["pixel_query_count"]
                                + (0 if work["native_continuity_work"] is None else
                                   work["native_continuity_work"]["pixel_query_count"]) - base_visits),
        maximum_temporary_bytes=max(0, bounds.max_peak_temporary_bytes - base_peak
                                    - (0 if stage is None else stage.started_retained_byte_bound)))
    if (typed_read_model(proofs) != production_lane["coarse_native_associations"]
            or typed_read_model(association_work) != work["coarse_native_association_work"]
            or typed_read_model(association_work) != production_lane["coarse_native_association_work"]):
        raise ValueError("coarse/native association changed its complete base universe, source links or work")
