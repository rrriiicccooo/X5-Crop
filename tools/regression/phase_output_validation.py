"""Replay complete phase membership and conditional output from registered facts."""

from dataclasses import fields, replace
from types import SimpleNamespace

from x5crop.domain import EvidenceState, FiniteInterval
from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.report.read_models import typed_read_model
from x5crop.run_local_identity import source_identity_scope
from x5crop.detection.source_core import SourceLaneEvidence
from x5crop.detection.photo_geometry.axis_layout import axis_interval
from x5crop.detection.photo_geometry.model import BoundaryAxis, BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.measurement_model import PhotoBoundaryMeasurementSet
from x5crop.detection.photo_geometry.observation_types import (
    BasicAxisProfile, BoundaryEdgeMeasurementBasis, BoundaryEdgeObservation, SeparatorBandObservation,
)
from x5crop.detection.photo_geometry.native_aperture_compartments import NativeApertureCompartmentEvidence
from x5crop.detection.photo_geometry.native_divider_ordinal import DividerOrdinalMeasurement
from x5crop.detection.photo_geometry.native_guarded_lattice_scene import (
    GuardedBoundRoleRefutation, GuardedUnboundRoleRefutation, guarded_bound_role_witnesses,
    registered_joint_witnesses,
)
from x5crop.detection.photo_geometry.native_material_compartments import NativeCompartmentRoleRefutation
from x5crop.detection.photo_geometry.native_first_strip_scene import RetiredSceneEnd
from x5crop.detection.photo_geometry.native_registered_contacts import RegisteredEntryConflict, registered_entry_conflict
from x5crop.detection.photo_geometry.native_raster_guarded_partition import GuardedRasterOrdinalEvidence
from x5crop.detection.photo_geometry.coarse_strip_support import CoarseStripSupport
from x5crop.detection.photo_geometry.source_geometry import SourceScanGeometry
from x5crop.detection.photo_geometry.template_frame_width import SourceFrameWidthAuthority
from x5crop.detection.photo_geometry.template_cross_model import (
    CrossBoundaryFamilyResolution, CrossFitCompetition, CrossFitStatus, CrossRoleBinding, TemplateCrossInput,
)
from x5crop.detection.photo_geometry.line_observations import PhotoBoundaryObservation
from x5crop.detection.photo_geometry.template_phase_model import PhaseFitResult, PhaseFitStatus, TemplatePhaseInput
from x5crop.detection.photo_geometry.template_phase_competition import fit_template_phase
from x5crop.detection.photo_geometry.template_pitch import (
    SeparatorPitchInput,
    compile_separator_pitch,
    reported_separator_pitch_input,
)
from x5crop.detection.photo_geometry.template_phase_output import (
    CompletePhaseOutputProof, build_complete_phase_output, phase_output_ordinal_source, select_proven_phase_output,
)
from x5crop.detection.photo_geometry.template_guarded_phase_output import recover_guarded_phase_output
from x5crop.detection.photo_geometry.template_registration import (
    CrossRegistrationWorkReceipt, RegisteredCrossEvidence,
    apply_coherent_cross_roles,
    cross_membership_storage_bound,
    cross_registration_retained_byte_bound,
    register_cross_evidence,
    register_cross_membership,
)
from x5crop.detection.photo_geometry.template_family_membership import MAXIMUM_MEMBERSHIP_VISITS
from x5crop.detection.photo_geometry.template_cross_geometry import cross_direction_id
from x5crop.detection.photo_geometry.coarse_native_association_model import CoarseNativeLineAssociation
from .photo_frame_report_validation import (
    read_photo_frame_registration_stage, validate_photo_frame_membership_initial_state,
)


_ALLOCATED_PREFIXES = frozenset({
    "source-scan-geometry", "source-frame-width-authority", "adjacency-continuity",
    "aperture-aspect-ratio", "cross-longitudinal-projection", "calibrated-nominal-grid-evidence",
    "phase-member-output", "template-output-footprint", "joint-placement-projection",
    "common-phase-footprint", "enclosing-support-aperture", "enclosing-support-aperture-unavailable",
    "membership-proposal-run", "membership-proposal-family",
    "registered-cross-run", "constrained-cross-run",
    'phase-member-native-placement', 'phase-member-native-outer-placement',
    'guarded-enclosing-phase-placement',
    'photo-frame-common-output',
})


def _validate_opposite_faces(proof, guarded, width_scale, original_edges, read_proof):
    from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
    from x5crop.detection.photo_geometry.native_guarded_opposite_face import refute_guarded_opposite_face

    claims = [(member, conflict) for member in proof.members for conflict in member.compartment_role_conflicts
              if isinstance(conflict, NativeCompartmentRoleRefutation) and conflict.opposite_face_id is not None]
    if not claims:
        return
    if guarded is None or width_scale is None:
        raise ValueError("opposite face requires the original stock partition and source scale")
    wanted = {str(conflict.observation_id) for _, conflict in claims}
    edges = {row["observation_id"]: read_proof(row, BoundaryEdgeObservation)
             for row in original_edges if row["observation_id"] in wanted}
    sources = {(scope.scope_id, row.record_ordinal): row for scope in proof.scopes for row in scope.members}
    for member, conflict in claims:
        parent = sources[member.scope_id, member.record_ordinal]
        fits = tuple(fit for fit in (parent.input_fit, parent.projected_fit, member.local_fit,
            None if member.phase_assessment is None else member.phase_assessment.best) if fit is not None)
        expected, _ = refute_guarded_opposite_face(guarded, fits, {conflict.observation_id:
            edges.get(str(conflict.observation_id))}, transition_guard_px=spec.local_window_px(width_scale) // 2,
            work_limit=member.work.native_compartment_check_work_units)
        if expected != conflict:
            raise ValueError("opposite face lost its original peak, orientation, geometry or trace separation")


def _recorded_role_variants(parent, member):
    refit = member.adjacency_propagation
    stock = member.stock_band_completion
    completion = getattr(member, "width_completion", None)
    initial = getattr(member, 'initial_projection', None)
    prior = parent.projected_fit if initial is not None and initial.stripe_anchor is not None else None
    states = (parent.input_fit, prior, parent.projected_fit if initial is None else initial.projected_fit, member.local_fit,
              None if member.projection_snapshot is None else member.projection_snapshot.checked_fit,
              None if refit is None else refit.input_fit, None if refit is None else refit.output_fit,
              None if stock is None else stock.propagation.input_fit,
              None if completion is None else completion.propagation.input_fit,
              None if completion is None else completion.propagation.output_fit,
              None if member.phase_assessment is None else member.phase_assessment.best)
    return tuple(state for state in states if state is not None)


def _validate_partition_anchors(lane, proof, divider, read_proof):
    from x5crop.detection.photo_geometry.native_terminal_content import NativeSceneRoleRefutation
    from x5crop.detection.photo_geometry.native_tapered_faces import ReversedFaceConflict, refute_reversed_face
    from x5crop.detection.photo_geometry.native_interior_pair_conflict import (
        InteriorGapConflict, InteriorPairConflict, pair_scratch, refute_interior_pair,
        InteriorProfileConflict, TransverseCellConflict, TransverseContactConflict, refute_strip_departure, refute_transverse_cell,
    )
    from x5crop.detection.photo_geometry.native_reserved_role import ReservedRoleConflict, refute_reserved_role
    from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
    from x5crop.detection.photo_geometry.native_partition_anchor import (
        AggregateStockConflict, PartitionAnchorConflict, PartitionReferenceConflict, partition_anchor_bytes,
        refute_aggregate_wall, refute_partition_anchor,
    )
    from .native_compartment_validation import _registered_raster_inputs

    reserved = divider is not None and divider.roles.reserved_prefix
    interior = divider is not None and divider.roles.reserved_interior is not None
    tapered = divider is not None and (divider.roles.tapered_face_order is not None
                                       or bool(divider.roles.clear_wall_traces))
    claims = [(m, c) for m in proof.members for c in m.compartment_role_conflicts
              if isinstance(c, (PartitionAnchorConflict, PartitionReferenceConflict, ReservedRoleConflict,
                                InteriorPairConflict, InteriorGapConflict, InteriorProfileConflict, TransverseCellConflict, TransverseContactConflict,
                                ReversedFaceConflict, AggregateStockConflict))
              or interior and isinstance(c, NativeCompartmentRoleRefutation)
              or reserved and isinstance(c, (NativeCompartmentRoleRefutation, GuardedBoundRoleRefutation))
              or tapered and isinstance(c, (NativeCompartmentRoleRefutation, NativeSceneRoleRefutation))]
    if not claims:
        return
    pair = None if divider is None or divider.connected_optical is None else divider.connected_optical.interior_pair
    transverse = (divider is not None and divider.connected_optical is not None
                  and (divider.connected_optical.transverse_shoulders or divider.connected_optical.interleaved_chains
                       or divider.connected_optical.interior_order is not None
                       or divider.connected_optical.projected_end_chains
                       or divider.connected_optical.tapered_stock is not None
                       or divider.connected_optical.profile_stock is not None))
    departures = (divider is not None and divider.connected_optical is not None
                  and divider.connected_optical.strip_departures is not None)
    if divider is None or not (divider.roles.connected_scene_sides or divider.roles.reserved_prefix
                               or pair is not None or transverse or departures):
        raise ValueError("partition anchor lost its complete connected scene evidence")
    with source_identity_scope():
        data = _registered_raster_inputs(None, lane, read_proof)
    baseline = tuple(read_proof(row, BoundaryEdgeObservation)
                     for row in lane["sequence_polarity_views"]["baseline_observations"])
    guard = spec.local_window_px(data.query.boundary_axis_scale_px_per_mm.maximum) // 2
    sources = {(scope.scope_id, row.record_ordinal): row for scope in proof.scopes for row in scope.members}
    for member, claim in claims:
        variants = _recorded_role_variants(sources[member.scope_id, member.record_ordinal], member)
        if isinstance(claim, AggregateStockConflict):
            if not transverse or not interior and divider.connected_optical.tapered_stock is None:
                raise ValueError("aggregate anchor lost its original through stock wall")
            expected, _ = refute_aggregate_wall(divider, variants, data.source_edges,
                data.polarity_source.measurements, guard, member.work.native_compartment_check_work_units)
            if expected != claim or member.work.peak_temporary_bytes < pair_scratch(divider):
                raise ValueError("aggregate anchor changed a region, full wall, projection or charge")
            continue
        if isinstance(claim, ReversedFaceConflict):
            if not transverse or divider.connected_optical.tapered_stock is None:
                raise ValueError("reversed face lost the original signed strips")
            expected, _ = refute_reversed_face(divider, variants, data.source_edges,
                                               member.work.native_compartment_check_work_units)
            if expected != claim or member.work.peak_temporary_bytes < pair_scratch(divider):
                raise ValueError("reversed face changed its measurement or historical anchor")
            continue
        if isinstance(claim, (InteriorProfileConflict, TransverseCellConflict)) or interior and isinstance(claim, NativeCompartmentRoleRefutation):
            if not transverse or isinstance(claim, InteriorProfileConflict) and not interior:
                raise ValueError("scene conflict requires the complete transverse strip")
            expected, _ = refute_transverse_cell(divider, variants, data.source_edges, guard,
                member.work.native_compartment_check_work_units, measurements=data.polarity_source.measurements)
            if expected != claim or member.work.peak_temporary_bytes < pair_scratch(divider):
                raise ValueError("transverse conflict changed its anchor, registered cell or work")
            continue
        if isinstance(claim, TransverseContactConflict) and claim.strip_wall_ordinal is not None:
            if not departures:
                raise ValueError("strip conflict lost its original measurements")
            expected, _ = refute_strip_departure(divider, variants, data.source_edges, guard,
                                                member.work.native_compartment_check_work_units)
            if expected != claim or member.work.peak_temporary_bytes < pair_scratch(divider):
                raise ValueError("strip contact lost its two chains or a signed original trace")
            continue
        if isinstance(claim, (InteriorPairConflict, InteriorGapConflict, TransverseContactConflict)):
            if pair is None or pair.evidence is None:
                raise ValueError("interior pair conflict requires both original widths")
            expected, _ = refute_interior_pair(divider, variants, data.source_edges, guard,
                                               member.work.native_compartment_check_work_units)
            if expected != claim or member.work.peak_temporary_bytes < pair_scratch(divider):
                raise ValueError("interior contact conflict changed its member, original measurements or work")
            continue
        if (reserved or tapered) and isinstance(claim, (NativeCompartmentRoleRefutation, NativeSceneRoleRefutation)):
            expected, _ = divider.roles.role_conflicts(variants, data.source_edges,
                transition_guard_px=guard, work_limit=member.work.native_compartment_check_work_units)
            if expected != member.compartment_role_conflicts:
                raise ValueError("partition role changed its original trace, scene or step authority")
            continue
        if reserved and isinstance(claim, GuardedBoundRoleRefutation):
            if not divider.roles.permits_prefix_order(variants):
                raise ValueError("reserved slot cannot assume a full final step")
            # The complete set of recorded model envelopes is checked with
            # the original scene rays in validate_guarded_model_scene_sources.
            continue
        if isinstance(claim, ReservedRoleConflict):
            expected, _ = refute_reserved_role(divider, variants, data.source_edges, guard,
                                               member.work.native_compartment_check_work_units)
            if claim != expected:
                raise ValueError("reserved role lost its measured wall, scanner exit or registered scene")
            continue
        if not divider.roles.connected_scene_sides:
            raise ValueError("partition anchor lost its original connected scene sides")
        expected, _ = refute_partition_anchor(divider, variants, data.source_edges, baseline,
            data.polarity_source.measurements, guard=guard, work_limit=member.work.native_compartment_check_work_units)
        if (claim != expected or member.work.peak_temporary_bytes < partition_anchor_bytes(
                data.polarity_source.measurements, len(divider.roles.compartments))):
            raise ValueError("partition anchor changed a native role, peak, scene, projection or charge")


def _validate_paired_roles(proof, divider, original_edges, read_proof, *, width_scale=None):
    from x5crop.detection.photo_geometry.native_stripe_width import StripeSceneConflict, refute_stripe_start
    from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
    from x5crop.detection.photo_geometry.native_paired_roles import (
        DividerSpanConflict, projected_end_span_conflict,
        PairedExteriorConflict, PairedInteriorWidthConflict, interior_width_conflict,
        paired_scanner_boundaries, registered_exterior_conflict,
    )

    optical = None if divider is None else divider.connected_optical
    texture = None if optical is None else optical.paired_texture
    claims = [(member, item) for member in proof.members for item in member.compartment_role_conflicts
              if isinstance(item, (PairedExteriorConflict, PairedInteriorWidthConflict, StripeSceneConflict))
              or isinstance(item, DividerSpanConflict) and (item.wall_neighbors or
                  texture is not None and texture.projected_chain and not divider.roles.divider_scene_pairs)]
    if not claims:
        return
    registered = getattr(divider, "registered_texture", None)
    if texture is not None:
        reads = texture.terminal_reads
    elif registered is not None or optical is not None and (
            optical.raster_texture is not None and optical.raster_texture.scene_parents
            or optical.terminal_texture is not None and optical.terminal_texture.chain):
        if any(isinstance(item, PairedExteriorConflict) for _, item in claims):
            raise ValueError("clipped stock cannot establish a scanner boundary role")
        reads = ()
    else:
        if (divider is None or any(isinstance(item, PairedExteriorConflict) for _, item in claims)
                or divider.separated_scenes is None or not divider.separated_scenes.chain
                or not divider.roles.paired_scene_parents):
            raise ValueError("paired role conflict lost its original texture and stock reads")
        reads = ()
    sources = {(scope.scope_id, row.record_ordinal): row for scope in proof.scopes for row in scope.members}
    wanted = {item.observation_id for _, item in claims}
    for member, item in claims:
        if isinstance(item, DividerSpanConflict):
            if width_scale is None or texture is None or not texture.projected_chain or not item.wall_neighbors:
                raise ValueError("end span lost its projected order, original patches or physical scale")
            # The other side may have been removed later. Replay both ends
            # in source order with every actual binding, including retirees.
            fits = _recorded_role_variants(sources[member.scope_id, member.record_ordinal], member)
            wanted.update(b.observation_id for fit in fits
                          for b in (*fit.role_bindings[:2], *fit.role_bindings[-2:]) if b is not None)
    edges = {row["observation_id"]: read_proof(row, BoundaryEdgeObservation)
             for row in original_edges if row["observation_id"] in wanted}
    for member, claim in claims:
        parent = sources[member.scope_id, member.record_ordinal]
        fits = _recorded_role_variants(parent, member)
        limit = member.work.native_compartment_check_work_units
        if isinstance(claim, DividerSpanConflict):
            expected, _ = projected_end_span_conflict(divider, fits, edges, spec.local_window_px(width_scale)//2, limit)
            if claim != expected:
                raise ValueError("end span changed the maximum physical reach or either side of the wall")
            continue
        if isinstance(claim, StripeSceneConflict):
            if width_scale is None or texture is None:
                raise ValueError("leading edge lost its native scale or scene")
            expected, _ = refute_stripe_start(divider, fits, edges, spec.local_window_px(width_scale)//2, limit)
            if claim != expected:
                raise ValueError("leading edge changed its maximum physical reach or center witness")
            continue
        if isinstance(claim, PairedInteriorWidthConflict):
            edge = edges.get(claim.observation_id)
            if edge is None or width_scale is None:
                raise ValueError("interior width requires the original native anchor and source scale")
            strip_order = divider.strip_width_order
            projected = getattr(getattr(optical, 'projected_scan', None), 'protection', None)
            roles = (divider.bound_scene_roles if registered or strip_order is not None or projected is not None
                     or optical is not None and texture is None else divider.roles)
            raster = None if optical is None else optical.raster_texture
            expected, _ = interior_width_conflict(roles, fits, edge, claim.role_index,
                guard=spec.local_window_px(width_scale) // 2, work_limit=limit,
                separate_raster_cells=bool(raster is not None and raster.scene_parents
                    and not divider.partition.unassigned and not raster.ends.shared_contacts),
                strip_order=strip_order, entry=getattr(optical, 'strip_entry', None),
                projected=projected,
                raster_height=None if raster is None and not registered and strip_order is None and projected is None
                    and (optical is None or optical.terminal_texture is None)
                    else divider.source_shape[1],
                stock_flanks=() if raster is None else raster.stock_flanks)
        else:
            expected, _ = registered_exterior_conflict(paired_scanner_boundaries(reads), fits, edges, work_limit=limit)
        if (expected != claim or claim.direction != divider.roles.direction
                or fits[0].template.count != len(divider.partition.compartments)):
            raise ValueError("paired stock conflict changed its registered photo, direction or original binding "
                             f"for member {member.record_ordinal}, edge {claim.observation_id}")


def _validate_original_protection(proof, guarded, divider):
    from x5crop.detection.photo_geometry.template_phase_output import registered_opposite_support
    from x5crop.detection.photo_geometry.template_feasible_geometry import project_format_placement
    from x5crop.detection.photo_geometry.template_output import _output_footprint_from_geometry, joint_placement_envelope

    original_rows, actual_rows = [], []
    for member in proof.members:
        context = member.cross_context
        raster = getattr(member, 'raster_protection', None)
        original_placement = None
        if raster is not None:
            if not raster.matches_source(divider, member.placement):
                raise ValueError('member raster protection lost its measured photo sequence or stock contacts')
            raster.verify_charge(member, divider)
            originals = raster.original_outputs
        elif getattr(member, 'short_end_protection', None) is not None:
            if divider is None or member.short_end_protection.domain != divider.short_end_domain:
                raise ValueError('short terminal changed its independent scan measurement')
            originals = member.output_footprints
        elif getattr(member, 'strip_protection', None) is not None:
            from x5crop.detection.photo_geometry.template_strip_output import (
                alternative_obligations, distant_cross_extrapolations, strip_original_placement, strip_scan,
            )

            scan = strip_scan(divider)
            originals = member.optical_original_outputs
            if not originals or scan is None or scan != member.strip_protection.scan or member.placement is None:
                raise ValueError("ordered strip lost its original placement or measured scan")
            original_placement = strip_original_placement(scan, member.placement, context)
            if (alternative_obligations(scan, original_placement, originals, context,
                                        intervals=member.guarded_optical_intervals)
                    != member.strip_protection.alternate_mandatory
                    or distant_cross_extrapolations(scan, context, member.strip_protection.alternate_mandatory)
                    != member.strip_protection.distant_cross_ordinals):
                raise ValueError("ordered strip lost its own alternate fixed placement or unmodified budget")
        elif getattr(member, 'bracketed_protection', None) is not None:
            from x5crop.detection.photo_geometry.template_bracketed_output import partition_protection
            if (member.bracketed_protection != partition_protection(divider)
                    or not member.optical_original_outputs):
                raise ValueError('bracketed member lost its original partition or output')
            originals = member.optical_original_outputs
        elif getattr(member, 'separated_protection', None) is not None:
            if (divider is None or member.separated_protection != divider.separated_protection
                    or not member.optical_original_outputs):
                raise ValueError('separated member lost the original source partition or output')
            originals = member.optical_original_outputs
        else:
            if context is None or context.terminal_protection is None:
                continue
            terminal = context.terminal_protection
            if (guarded is None or member.phase_assessment is None or not terminal.matches_source(guarded)
                    or not terminal.supports_fit(member.phase_assessment.best)
                    or guarded.terminal_exterior.common_width_px is None or guarded.terminal_exterior.aligned_width_px is None
                    or guarded.terminal_exterior.pitch_px != FiniteInterval(
                        context.cross_input.template.pitch_px.minimum, context.cross_input.template.pitch_px.maximum)):
                raise ValueError('terminal protection lost its original scanner and frame identities')
            originals = member.optical_original_outputs
        if not originals:
            continue
        placement = member.placement if original_placement is None else original_placement
        if placement is None or len(originals) != placement.output_slot_count:
            raise ValueError('terminal protection lost an original output')
        limits = ()
        if raster is not None and member.adjacency_propagation is not None:
            from x5crop.detection.photo_geometry.template_phase_output import partition_fit_limits
            refit = member.adjacency_propagation
            limits = partition_fit_limits(divider, refit.input_fit, refit.analysis.relations)
        projection = project_format_placement(placement, measured_cells=limits)
        for original, frame in zip(originals, placement.frames, strict=True):
            expected = _output_footprint_from_geometry(placement, projection, frame=frame,
                measured_opposite=registered_opposite_support(divider, limits, frame.lane_ordinal),
                envelope=joint_placement_envelope(placement, projection, frame.lane_ordinal),
                source_extent=original.source_extent, authority=original.sampling_authority_box,
                authority_profile_id=original.authority_profile_id)
            if original.envelope.placement_id != placement.placement_id:
                raise ValueError('terminal protection changed its original placement')
            original_rows.append(typed_read_model(expected))
            actual_rows.append(typed_read_model(original))
    if original_rows:
        assert_replayed_facts(original_rows, actual_rows)


def validate_guarded_model_scene_sources(proof, guarded, *, width_scale=None, original_edges=(), read_proof=None,
                                         divider=None):
    from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
    from x5crop.detection.photo_geometry.template_phase_output import connected_partition_limits, connected_partition_work

    if divider is not None and divider.roles.connected_scene_sides and divider.roles.scan_end_faces is None:
        for member in proof.members:
            local = member.local_fit
            if local is None or member.phase_assessment is None:
                continue
            final = member.phase_assessment.best.calibrated_nominal_grid_fit_state
            if final is None or not final.optical_compartment_limits:
                continue
            charge = connected_partition_work(divider, local)
            if (member.late_projection is None or member.work.local_partition_work_bound < charge
                    or member.work.peak_temporary_bytes < 8192 + 64 * charge
                    or final.optical_compartment_limits != connected_partition_limits(divider, local)):
                raise ValueError('Grid changed its registered scene limits or omitted the refit charge')

    _validate_opposite_faces(proof, guarded, width_scale, original_edges, read_proof)
    _validate_paired_roles(proof, divider, original_edges, read_proof, width_scale=width_scale)
    with source_identity_scope():
        _validate_original_protection(proof, guarded, divider)
    if guarded is not None:
        faces = guarded.confirmed_divider_faces
        for member in proof.members:
            for conflict in member.compartment_role_conflicts:
                if (not isinstance(conflict, NativeCompartmentRoleRefutation)
                        or conflict.confirmed_face_observation_id is None):
                    continue
                face = faces.get(conflict.role_index)
                if face is None or width_scale is None:
                    raise ValueError("guarded role conflict lost its complete signed wall")
                identity, window, traces = face
                guard = spec.local_window_px(width_scale) // 2
                expected = FiniteInterval(window.minimum - guard, window.maximum + guard)
                native = conflict.native_position
                if (conflict.trace not in traces or conflict.confirmed_face_observation_id != identity
                        or conflict.observation_id == identity or expected != conflict.possible_photo_position
                        or not (native.maximum < expected.minimum or expected.maximum < native.minimum)):
                    raise ValueError("guarded role conflict changed its measured wall or original trace")
    claims = tuple((member, conflict) for member in proof.members for conflict in member.compartment_role_conflicts
                   if isinstance(conflict, (GuardedUnboundRoleRefutation, GuardedBoundRoleRefutation,
                                            RegisteredEntryConflict)))
    if not claims:
        return
    if guarded is None and (divider is None or any(
            isinstance(claim, GuardedUnboundRoleRefutation) for _, claim in claims)):
        raise ValueError("guarded role conflicts require the original independent source")
    owner = guarded if guarded is not None else divider
    roles = owner.ordinal_roles if guarded is not None else divider.bound_scene_roles
    native_rays = frozenset(roles.original_scene_rays)
    original_members = {(scope.scope_id, member.record_ordinal): member
                        for scope in proof.scopes for member in scope.members}
    count = len(owner.partition.compartments)
    wanted = {str(conflict.observation_id) for _, conflict in claims if isinstance(conflict, GuardedBoundRoleRefutation)}
    edges = {row["observation_id"]: read_proof(row, BoundaryEdgeObservation)
             for row in original_edges if row["observation_id"] in wanted}
    optical = None if guarded is not None or divider is None else divider.connected_optical
    material = None if optical is None else optical.terminal_texture
    if material is not None:
        for line in material.material_lines:
            key = str(line.edge.observation_id)
            if key in edges:
                raise ValueError("terminal material reused a direct peak identity")
            edges[key] = line.edge
    for member, conflict in claims:
        source = original_members[member.scope_id, member.record_ordinal]
        if isinstance(conflict, RegisteredEntryConflict):
            if divider is None or guarded is not None or width_scale is None:
                raise ValueError("registered entry conflict lost its original source")
            expected, _ = registered_entry_conflict(divider, _recorded_role_variants(source, member),
                spec.local_window_px(width_scale)//2, member.work.native_compartment_check_work_units)
            if conflict != expected:
                raise ValueError("leading slot conflict changed a phase, measured face or scanner edge")
            continue
        index = conflict.role_index // 2
        ordinal = index + 1 if roles.direction > 0 else count - index
        if (not 0 <= index < count or conflict.direction != roles.direction
                or any(item.scene not in native_rays or item.scene.ordinal != ordinal for item in conflict.witnesses)):
            raise ValueError("guarded role conflict changed its original member or original scene rays")
        if isinstance(conflict, GuardedBoundRoleRefutation):
            binding = source.input_fit.role_bindings[conflict.role_index]
            edge = edges.get(str(conflict.observation_id))
            if (width_scale is None or conflict.guard_px != spec.local_window_px(width_scale) // 2
                    or binding is None or binding.observation_id != conflict.observation_id
                    or binding.line_evidence is None or binding.line_evidence.sequence_connection_constraint is not None
                    or edge is None or edge.measurement_basis != BoundaryEdgeMeasurementBasis.DIRECT_TRACE and (
                        material is None or edge.measurement_basis != BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
                        or any(f.adjacency_relations or len(f.bound_observation_ids) != 1
                               for f in _recorded_role_variants(source, member)))
                    or edge.full_direction_interval_degrees is None or edge.physical_line_region is None
                    or edge.sequence_connection_constraint is not None or edge.transition_ids != conflict.transition_ids):
                raise ValueError("guarded bound role lost its original edge, peaks or guard")
            variants = (_recorded_role_variants(source, member)
                        if material is not None or divider is not None and (
                            divider.roles.reserved_prefix or getattr(divider, 'registered_texture', None) is not None
                            or divider.signed_strip_order is not None or divider.interleaved_scene_order)
                        else (source.input_fit,))
            if conflict.joint_witnesses:
                expected = registered_joint_witnesses(owner, conflict.role_index, variants, edge, conflict.guard_px)
                if expected != (conflict.witnesses, conflict.joint_witnesses):
                    raise ValueError("registered joint line changed a measured cell or allowed tilt")
                continue
            minimum = guarded_bound_role_witnesses(owner, conflict.role_index, variants, edge,
                tuple(item.scene for item in conflict.witnesses), conflict.guard_px)
            if (not minimum or any(stated.projected_role_px.minimum > raw.projected_role_px.minimum
                    or stated.projected_role_px.maximum < raw.projected_role_px.maximum
                    for stated, raw in zip(conflict.witnesses, minimum, strict=True))):
                raise ValueError("guarded bound role narrowed the original physical domain")
        elif (guarded.width_evidence is None or source.input_fit.role_bindings[2*index:2*index+2] != (None, None)
                or not set(source.input_fit.bound_observation_ids).issubset(conflict.anchor_ids)):
            raise ValueError("guarded unbound role conflict changed its original anchors or independent width")


def _check_projection_ledger(members, divider):
    """A hit has to follow a paid, complete projection of exactly these inputs."""
    from x5crop.detection.photo_geometry.template_phase_output import _MemberGeometryMemo, partition_fit_limits

    memo = _MemberGeometryMemo()
    for member in members:
        work = member.work
        raster = member.raster_protection
        short = getattr(member, 'short_end_protection', None)
        originals = (member.output_footprints if short else
                     raster.original_outputs if raster is not None else member.optical_original_outputs)
        eligible = (short is not None or raster is not None or member.separated_protection is not None
                    or getattr(member, 'strip_protection', None) is not None
                    or getattr(member, 'bracketed_protection', None) is not None)
        if not eligible or not originals or member.placement is None:
            if work.reused_projection_count and not member.gaps:
                raise ValueError("reused projection lost its original output")
            continue
        limits = ()
        if raster is not None and member.adjacency_propagation is not None:
            refit = member.adjacency_propagation
            limits = partition_fit_limits(divider, refit.input_fit, refit.analysis.relations)
        if work.projection_comparison_units or work.reused_projection_count:
            hit, charge = memo.lookup(member.placement, limits, memo.remaining+1)
            if (charge != work.projection_comparison_units or bool(hit) != bool(work.reused_projection_count)
                    or hit and len(hit) != len(originals)):
                raise ValueError("projection reuse lost the original inputs, paid parent or comparison charge")
        if not work.reused_projection_count:
            if (work.projection_count != 1 or any(
                    row.envelope.extreme_evaluation_count != work.projection_extreme_count for row in originals)):
                raise ValueError("phase output lost its original projection charge")
            if not member.gaps:
                memo.retain(member.placement, limits, originals)


def _check_common_ledger(proof, *, registration_cost=0):
    """The aggregate total alone cannot verify deleted scopes or undercharged common work."""
    from x5crop.detection.photo_geometry.template_phase_output import _common_window_work

    scopes = tuple(s.scope_id for s in proof.scopes if s.members)
    if (tuple(s.scope_id for s in proof.scope_outputs) != scopes
            or bool(proof.members) != (proof.source_size_proof is not None)):
        raise ValueError("production common output lost an original scope or the complete size proof")
    total = 3*len(proof.members) + 2*len(proof.scopes) + registration_cost
    active = tuple(m for m in proof.members if m.physical_refutation is None)
    for group in proof.scope_outputs:
        minimum = group.source_size_proof.work_units
        if group.common_outputs:
            minimum += _common_window_work(tuple(m for m in active if m.scope_id == group.scope_id))
        if group.work_units < minimum:
            raise ValueError("production phase scope lost size or window work")
        total += group.work_units
    if proof.guarded_enclosing is not None:
        total += proof.guarded_enclosing.work_units
    elif proof.source_size_proof is not None:
        total += proof.source_size_proof.work_units
        if proof.common_outputs:
            total += _common_window_work(active)
    if proof.common_work_units < total:
        raise ValueError("production phase output lost complete membership, size or window work")


def _check_bracketed_widths(proof, divider, edges, bands):
    """Rebuild the prior W, its physical restriction and the width actually sent to Cross."""
    from x5crop.detection.photo_geometry.template_frame_width import calibrate_source_frame_width
    from x5crop.detection.photo_geometry.template_bracketed_output import BracketedProtection, RegisteredEndWidth, partition_protection
    from x5crop.detection.photo_geometry.template_strip_output import TailWidth

    plan = RegisteredEndWidth.from_divider(divider) or TailWidth.from_divider(divider) or partition_protection(divider)
    producers = (p for s in proof.scopes for p in s.members)
    for member, producer in zip(proof.members, producers, strict=True):
        before = member.width_before_partition
        if before is None:
            continue
        phase = member.phase_assessment
        initial = proof.source_size_proof.initial_source_geometry
        source = SourceScanGeometry.create(initial.frame_spec, scale_authority=initial.scale_authority)
        prior_source, prior = calibrate_source_frame_width(source, phase, edges, bands)
        if plan is None or replace(prior, authority_id=before.authority_id) != before:
            raise ValueError("measured partition replaced a different prior width or ignored counterevidence")
        if isinstance(plan, RegisteredEndWidth):
            history = BracketedProtection.history(producer, member.initial_projection, member.local_fit,
                member.projection_snapshot, member.adjacency_propagation, phase.best)
            if not plan.contains_history(history):
                raise ValueError("registered scan missed an original measured corner")
        expected = plan.calibrate(prior_source, phase.best, prior)
        width = member.source_frame_width_authority
        context = member.cross_context
        if (expected is None or before.authority_id == width.authority_id
                or replace(expected[1], authority_id=width.authority_id) != width
                or context is not None and replace(expected[0], geometry_id=context.initial_source_scan_geometry.geometry_id)
                    != context.initial_source_scan_geometry):
            raise ValueError("bracketed width changed the physical source or the original Cross input")


def _check_partition_sizes(proof, divider, edges):
    """Rebuild original width pairs, measured H and every conditional source extent together."""
    from x5crop.detection.photo_geometry.template_common_source_size import (
        CommonSourceSizeGap, DirectFrameHeightObservation, prove_common_source_size, unavailable_common_source_size,
    )
    from x5crop.detection.photo_geometry.template_phase_output import measured_strip_heights, raster_original_widths
    from x5crop.detection.photo_geometry.template_output import common_member_budget_assessment
    from x5crop.detection.photo_geometry.template_strip_output import ProjectedScanProtection, independent_strip_height, strip_scan

    optical = divider.connected_optical
    texture = None if optical is None else optical.raster_texture
    separated = divider.separated_scenes
    measured = separated is not None and separated.measured_width is not None
    bracketed = divider.bracketed_size
    interior = divider.interior_size
    transverse = divider.transverse_size
    registered = divider.registered_scan
    strip = None if optical is None else optical.strip_rim
    if getattr(optical, "profile_stock", None) is not None:
        strip = optical.profile_stock.height
    tapered = getattr(optical, 'tapered_stock', None)
    if tapered is not None and tapered.scan is not None and tapered.scan.protection is not None:
        strip = tapered.rim
    if isinstance(scan := strip_scan(divider), ProjectedScanProtection):
        strip = scan
    if strip is None:
        strip = independent_strip_height(divider)
    if (proof.guarded_enclosing is not None or registered is None and transverse is None and interior is None
            and bracketed is None and not measured and not divider.partition_width_ready
            and divider.short_end_domain is None and strip is None
            and (texture is None or not texture.scene_parents)):
        raise ValueError("phase members lost the complete independent partition")
    rim = (registered.rim if registered is not None else transverse.measured_transverse_rim if transverse is not None else
           interior.rim if interior is not None else bracketed.rim if bracketed is not None else separated.rim if measured else
           strip if strip is not None else
           None if divider.partition_width_ready or divider.short_end_domain is not None else texture.rim_height)
    height = None if rim is None or rim.measured_height_px is None else DirectFrameHeightObservation(
        rim.observation_ids, rim.measured_height_px)
    active = {(m.scope_id, m.record_ordinal): m for m in proof.members if m.physical_refutation is None}
    for group in (proof, *proof.scope_outputs):
        size = group.source_size_proof
        members = tuple(active[key] for key in size.member_keys)
        if proof.bound_exceeded and size.gaps == (CommonSourceSizeGap.WORK_BOUND_EXCEEDED,):
            rebuilt = unavailable_common_source_size(size.initial_source_geometry, size.member_keys, size.placement_ids)
        else:
            rebuilt = prove_common_source_size(size.initial_source_geometry, size.member_keys, size.placement_ids,
                tuple(m.phase_assessment for m in members), tuple(m.cross_context for m in members), edges,
                compartment_width=divider.width_evidence, compartment_height=height,
                original_widths=raster_original_widths(members), strip_heights=measured_strip_heights(members))
        if rebuilt.source_geometry is not None and size.source_geometry is not None:
            rebuilt = replace(rebuilt, source_geometry=replace(rebuilt.source_geometry,
                              geometry_id=size.source_geometry.geometry_id))
        if rebuilt != size or size.initial_source_geometry != proof.source_size_proof.initial_source_geometry:
            raise ValueError("partition phase size changed its original width pairs, height or conditional bounds")
        for output in group.common_outputs:
            for member, native, budget in zip(members, output.members, output.member_budgets, strict=True):
                if budget.assessment != common_member_budget_assessment(member.placement, native,
                        output.requested_source_footprint, geometry_id=output.geometry_id):
                    raise ValueError("partition window lost an original member budget")


def _check_strip_recovery(lane, proof, divider, edges, read_proof):
    from x5crop.detection.photo_geometry.template_strip_end import nested_end_site
    from x5crop.detection.photo_geometry.model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as spec
    from x5crop.detection.photo_geometry.template_direct_role_authority import DirectRoleInputPreparation
    from x5crop.detection.photo_geometry.template_strip_completion import (
        fixed_strip_conflict, strip_recovery_plan, recover_strip_faces, strip_plan_cost, strip_recovery_cost,
    )
    from .native_compartment_validation import _registered_raster_inputs

    claims = [(m, m.stock_band_completion) for m in proof.members
              if (m.stock_band_completion is not None and m.stock_band_completion.next_band_id is not None)
              or any(isinstance(c, RetiredSceneEnd) for c in m.refuted_removed_faces)]
    fixed = [m for m in proof.members if m.work.fixed_anchor_check_work_units]
    if not claims and not fixed:
        return
    if (divider is None or not edges or divider.signed_strip_order is None
            and (claims or not divider.interleaved_scene_order)):
        raise ValueError("recovered frame lost its two original scene sequences")
    data = _registered_raster_inputs(None, lane, read_proof)
    guard = spec.local_window_px(data.query.boundary_axis_scale_px_per_mm.maximum) // 2
    bands = tuple(read_proof(b, SeparatorBandObservation) for b in lane['separator_bands'])
    inputs = SimpleNamespace(observations=edges, separator_bands=bands)
    preparation = DirectRoleInputPreparation(edges, bands, data.polarity_source.measurements, ())
    original = {(s.scope_id, p.record_ordinal): p for s in proof.scopes for p in s.members}
    by_id = {e.observation_id:e for e in edges}
    for member in fixed:
        producer = original[member.scope_id, member.record_ordinal]
        initial = member.initial_projection
        projected = producer.projected_fit if initial is None else initial.projected_fit
        if (initial is not None and (initial.protected_pair is not None or initial.stripe_anchor is not None
                                    or initial.closing_advance is not None)
                or member.work.peak_temporary_bytes < 16384+1024*len(producer.input_fit.role_bindings)):
            raise ValueError("fixed anchor check changed its original scope or storage")
        conflicts, spent = fixed_strip_conflict(producer.input_fit, projected, divider.roles, by_id,
            preparation.intrinsic_bases(), guard, member.work.fixed_anchor_check_work_units)
        if (member.work.fixed_anchor_check_work_units != spent
                or conflicts and (conflicts != member.compartment_role_conflicts or member.local_fit is not None
                    or member.phase_assessment is not None or member.work.native_compartment_check_work_units)
                or not conflicts and member.compartment_role_conflicts
                    and not member.work.native_compartment_check_work_units):
            raise ValueError("fixed anchor changed its original coordinate, physical counterexample or cost")
    for member, step in claims:
        producer = original[member.scope_id, member.record_ordinal]
        first = producer.projection if member.initial_projection is None else member.initial_projection.projection
        propagation = member.adjacency_propagation
        projections = (first, member.late_projection, None if propagation is None else propagation.projection)
        removed = [(row.role_index, row.observation_id) for p in projections if p is not None
                   for row in p.projected_out_bindings]
        fits = _recorded_role_variants(producer, member)
        retired, charge = (), 0
        if removed:
            retired, charge = divider.roles.refute_removed_faces(fits, set(removed), by_id,
                first_scene=divider.connected_optical.first_strip_scene,
                transition_guard_px=guard, work_limit=member.work.native_removed_face_work_units)
        if retired != member.refuted_removed_faces or charge != member.work.native_removed_face_work_units:
            raise ValueError("strip recovery lost its original rejected face")
        if step is None or step.next_band_id is None:
            continue
        if {(r.role_index, r.observation_id) for r in retired} != set(removed):
            raise ValueError("interior recovery did not disprove every removed role")
        first_end = next((c for c in retired if isinstance(c, RetiredSceneEnd)), None)
        fit = step.previous_fit
        link = step.nested_end
        if link is not None:
            site = nested_end_site(fit, divider, bands, retired_first=first_end is not None)
            if site != link:
                raise ValueError("recovered strip pair lost the same registered transition identities")
        plan = strip_recovery_plan(fit, divider, bands, set(removed), nested_end=link, first_end=first_end)
        if plan != ((step.band_id, step.next_band_id), step.recovered_roles):
            raise ValueError("recovered frame changed the original rejected face, band or ordinal")
        visits = member.source_frame_width_authority.evidence_value_visit_bound
        registered, remainder = divmod(member.work.registered_fact_check_bound-visits-len(removed), 5)
        traces = max(len(c.original_trace_bounds) for c in divider.roles.compartments)
        cost, _ = strip_recovery_cost(fit, len(edges), len(bands), registered, traces)
        if (remainder or registered < len(edges)+len(bands)
                or member.work.stock_band_completion_work_units != strip_plan_cost(fit, divider, bands)+cost):
            raise ValueError("recovered frame lost its original registration or refit charge")
        expected = recover_strip_faces(fit, step.recovered_roles, inputs, preparation, divider.roles, guard)
        if expected != step.propagation.input_fit:
            raise ValueError("recovered frame changed the measured local lines or their envelopes")


def _check_paired_advances(members, divider, edge_count, band_count):
    """Rebind each measured interval to the same input, projection and final member."""
    from x5crop.detection.photo_geometry.native_paired_advance import PairedAdvance, paired_grid_advance
    from x5crop.detection.photo_geometry.template_phase_output import partition_fit_cost
    from x5crop.detection.photo_geometry.template_phase_projection import candidate_projection_work_bound

    stock = getattr(getattr(divider, "connected_optical", None), "tapered_stock", None)
    for member in members:
        refit = member.adjacency_propagation
        expected = None
        initial = member.initial_projection
        if initial is not None and initial.closing_advance is not None and initial.projected_fit is not None:
            if stock is None or stock.closing_advance != initial.closing_advance:
                raise ValueError("interior displacement lost its original two measurements")
            expected = stock.closing_advance
            for stage in (initial.projected_fit, member.local_fit):
                if stage is not None and (stage.calibrated_nominal_grid_fit_state is None
                        or stage.calibrated_nominal_grid_fit_state.paired_advance != expected):
                    raise ValueError("interior displacement changed after registration")
        if refit is not None and stock is not None and stock.paired_advance is not None:
            original = refit.input_fit
            charge = partition_fit_cost(divider, original) + candidate_projection_work_bound(
                original, edge_count, band_count)
            if member.work.adjacency_refit_work_bound != charge:
                raise ValueError("paired advances lost their original projection work")
            measured = paired_grid_advance(divider, original, refit.analysis.relations)
            if measured is not None and measured.admits_projection(refit.projection.retained_direct_constraint_rank,
                    refit.projection.input_direct_role_authority.supported_role_indices):
                expected = measured
        for fit in (None if refit is None else refit.output_fit,
                    None if member.phase_assessment is None else member.phase_assessment.best):
            if fit is None:
                continue
            state = fit.calibrated_nominal_grid_fit_state
            if (None if state is None else state.paired_advance) != expected:
                raise ValueError("paired advances changed their source, roles or signed gap")
        association = member.native_grid_association
        if association is not None:
            field = getattr(getattr(stock, 'closing_field', None), 'protection', None)
            if field is not None:
                fit = member.phase_assessment.best
                if (association.native_compartment_bounds != (field.grid_bounds(fit) if association.variable_count else ())
                        or member.work.native_grid_input_scan_bound < 512+130*len(fit.role_bindings)):
                    raise ValueError("inferred end lost the independently continued stock wall or its charge")
            for fact in association.facts:
                projection = fact.stock_projection
                entrance = expected if fact.relation_ordinal == 1 and isinstance(expected, PairedAdvance) else None
                if projection is not None and projection.paired_advance != entrance:
                    raise ValueError("native gap lost the registered entrance projection")


def _check_initial_projections(lane, proof, divider, read_proof, edges):
    from x5crop.detection.photo_geometry.template_initial_projection import (
        closing_grid_candidate, initial_projection_bounds, initial_mapping_allowed, material_pair_candidate, measured_stripe_anchor,
        original_measurement_scope, signed_strip_grid_candidate, signed_strip_grid_work,
    )
    from x5crop.detection.photo_geometry.template_material_pair import measure_material_pair, pair_check_bounds
    from x5crop.detection.photo_geometry.template_phase_output import (
        PhaseMemberOutputGap, partition_fit_cost, partition_fit_limits,
        registered_strip_grid, registered_strip_scope,
    )
    from x5crop.detection.photo_geometry.template_phase_projection import candidate_projection_work_bound

    optical = None if divider is None else divider.connected_optical
    raster = None if optical is None else optical.raster_texture
    closing = getattr(getattr(optical, "tapered_stock", None), "closing_advance", None)
    from x5crop.detection.photo_geometry.template_strip_output import independent_strip_height
    if divider is not None and divider.stripe_width_ready:
        for member, (scope, producer) in zip(proof.members, ((s, p) for s in proof.scopes for p in s.members), strict=True):
            attempt = member.initial_projection
            if member.work.material_pair_work_units:
                raise ValueError("stripe anchor cannot borrow a raster material pair")
            if attempt is None:
                if (member.physical_refutation is None and not member.gaps
                        and measured_stripe_anchor(scope, producer, divider) is not None):
                    raise ValueError("stripe anchor lost its registered projection")
                continue
            if (attempt.stripe_anchor is None or attempt.stripe_anchor != measured_stripe_anchor(scope, producer, divider)
                    or attempt.registered_scope_id != scope.scope_id):
                raise ValueError("stripe anchor changed its measurement source or roles")
            visits, peak = initial_projection_bounds(producer.input_fit, scope, len(edges),
                                                      len(lane['separator_bands']), attempt=attempt)
            if visits != member.work.initial_projection_work_units or member.work.peak_temporary_bytes < peak:
                raise ValueError("stripe anchor lost its projection cost")
        return 0
    if getattr(divider, 'registered_texture', None) is not None:
        current, cost = registered_strip_scope(proof.scopes, lane['current_competition_scope_id'], divider)
        for member, (scope, producer) in zip(proof.members, ((s, p) for s in proof.scopes for p in s.members), strict=True):
            attempt = member.initial_projection
            expected = registered_strip_grid(scope, producer, current, divider)
            if member.work.material_pair_work_units:
                raise ValueError("registered strip cannot borrow an interior material pair")
            if attempt is None:
                if expected is not None and not (PhaseMemberOutputGap.WORK_BOUND_EXCEEDED in member.gaps
                        or PhaseMemberOutputGap.PROJECTION_NOT_EVALUATED in member.gaps and member.local_fit is None):
                    raise ValueError("registered strip lost its original member projection")
                continue
            if (expected is None or attempt.registered_strip_grid != expected
                    or attempt.registered_scope_id != current.scope_id):
                raise ValueError("measured strip changed an original boundary, ordinal or source")
            visits, peak = initial_projection_bounds(producer.input_fit, current, len(edges),
                                                      len(lane['separator_bands']), attempt=attempt)
            if member.work.initial_projection_work_units != visits or member.work.peak_temporary_bytes < peak:
                raise ValueError("registered strip changed its projection work")
            for stage in (member.local_fit, None if member.phase_assessment is None else member.phase_assessment.best):
                if stage is not None and (stage.calibrated_nominal_grid_fit_state is None
                        or stage.calibrated_nominal_grid_fit_state.optical_compartment_limits != expected.limits):
                    raise ValueError("later projection lost the registered strip constraints")
        return cost
    signed = divider is not None and divider.signed_strip_order is not None
    measured = divider is not None and (divider.separated_size_ready or divider.transverse_size is not None
                                        or divider.interleaved_scene_order or signed or independent_strip_height(divider) is not None)
    interior = divider is not None and divider.interior_size is not None
    if not measured and not interior and (raster is None or not raster.scene_parents):
        if any(m.initial_projection is not None or m.work.material_pair_work_units for m in proof.members):
            raise ValueError("historical projection lost the independent raster partition")
        return 0
    current = next((s for s in proof.scopes if s.scope_id == lane['current_competition_scope_id']), None)
    prior, cost = ((None, 0) if measured or interior else
                   original_measurement_scope(proof.scopes, lane['current_competition_scope_id']))
    baseline = bands = None
    if signed:
        bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane['separator_bands'])
        cost = signed_strip_grid_work(proof.scopes, len(bands))
    for member, (scope, producer) in zip(proof.members, ((s, p) for s in proof.scopes for p in s.members), strict=True):
        refit = member.adjacency_propagation
        if refit is not None:
            fit = refit.input_fit
            cost_bound = partition_fit_cost(divider, fit)
            if cost_bound:
                expected_bound = candidate_projection_work_bound(fit, len(edges), len(lane["separator_bands"]))
                if member.work.adjacency_refit_work_bound != expected_bound + cost_bound:
                    raise ValueError("registered compartment refit lost its work bound")
                limits = partition_fit_limits(divider, fit, refit.analysis.relations)
                for stage in (refit.output_fit, None if member.phase_assessment is None else member.phase_assessment.best):
                    if stage is not None:
                        state = stage.calibrated_nominal_grid_fit_state
                        if (() if state is None else state.optical_compartment_limits) != limits:
                            raise ValueError("registered compartment refit changed its original wall limits")
        attempt = member.initial_projection
        registered = prior if initial_mapping_allowed(scope, producer, prior) else current
        expected = initial_mapping_allowed(scope, producer, registered)
        if attempt is not None and attempt.closing_advance is not None:
            if (attempt.closing_advance != closing or not closing_grid_candidate(scope, producer, closing)
                    or scope.source_domain.native_ordinal_roles != divider.roles or member.work.material_pair_work_units):
                raise ValueError("closing advance changed its measurement, scope or original roles")
            attempt.validate_member(scope, producer, scope)
            registered, expected = scope, True
        elif (attempt is None and not member.gaps and member.physical_refutation is None
              and closing_grid_candidate(scope, producer, closing)):
            raise ValueError("closing advance lost its initial projection")
        if signed and expected:
            expected = signed_strip_grid_candidate(producer.input_fit, registered, divider, bands)
        pair = None if attempt is None else attempt.protected_pair
        if member.work.material_pair_work_units:
            if (measured or not material_pair_candidate(scope, producer, registered, interior=interior)
                    or registered.source_domain.native_ordinal_roles != divider.roles):
                raise ValueError("material dispute changed its original producer or measured partition")
            charge, space = pair_check_bounds(registered, len(edges), len(lane["separator_bands"]),
                                              0 if interior else len(raster.confirmed), interior=interior)
            if member.work.material_pair_work_units != charge or member.work.peak_temporary_bytes < space:
                raise ValueError("material dispute lost its source checks")
            if pair is not None:
                if baseline is None:
                    raw = lane["sequence_polarity_views"]["baseline_observations"]
                    baseline = tuple(read_proof(row, BoundaryEdgeObservation) for row in raw)
                    bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane["separator_bands"])
                if pair != measure_material_pair(producer.input_fit, pair.original_authority, divider,
                        edges, bands, registered.source_domain.source_extent, baseline=baseline):
                    raise ValueError("material dispute changed a native edge, band, peak or photo limit")
                expected = True
        if attempt is None:
            if (expected and PhaseMemberOutputGap.WORK_BOUND_EXCEEDED not in member.gaps
                    and not (PhaseMemberOutputGap.PROJECTION_NOT_EVALUATED in member.gaps and member.local_fit is None
                             and member.phase_assessment is None and member.placement is None)):
                raise ValueError("missing initial registered projection for a historical mapping")
            continue
        if (not expected or attempt.registered_scope_id != registered.scope_id
                or registered.source_domain.native_ordinal_roles != divider.roles):
            raise ValueError("historical member changed the registered measurement source")
        visits, peak = initial_projection_bounds(producer.input_fit, registered,
            len(edges), len(lane['separator_bands']), attempt=attempt)
        if visits != member.work.initial_projection_work_units or member.work.peak_temporary_bytes < peak:
            raise ValueError("historical member changed its registered projection charge")
    return cost


def _phase_available(lane, divider, read_proof):
    from x5crop.detection.photo_geometry.template_strip_output import (
        independent_strip_height, has_projected_scan, strip_review_only, strip_scan,
    )
    from x5crop.detection.photo_geometry.template_common_output import CommonHOutput, CommonHOutputAuthority

    if lane["common_h_output"] is None:
        return True
    if strip_scan(divider) is None and not has_projected_scan(divider) and independent_strip_height(divider) is None:
        return False
    with source_identity_scope():
        return strip_review_only(divider, read_proof(lane["common_h_output"], CommonHOutput),
                                 read_proof(lane["common_h_authority"], CommonHOutputAuthority))


def read_common_phase_selection(lane, *, read_proof):
    """Bind a production selection to its full proof and original native ordinals."""
    selection = lane.get("common_phase_selection")
    live = lane.get("complete_phase_live_bytes")
    if live is None:
        if selection is not None:
            raise ValueError("common phase selection lacks its production replay stage")
        return None
    raw_compartments = lane.get("native_aperture_compartments")
    raw_divider = lane.get("native_divider_ordinals")
    raw_guarded = lane.get("guarded_raster_ordinals")
    if (type(live) is not int or live < 0 or lane.get("complete_phase_output") is None
            or lane["phase_status"] in {PhaseFitStatus.RESOLVED.value, PhaseFitStatus.BOUND_EXCEEDED.value}
            or lane["cross_status"] == "bound_exceeded"):
        raise ValueError("complete phase production replay stage is invalid")
    proof = read_proof(lane["complete_phase_output"], CompletePhaseOutputProof)
    peak = lane.get("peak_temporary_bytes")
    if type(peak) is not int or live + proof.peak_temporary_bytes > peak:
        raise ValueError("common phase production stage changed its live parents")
    compartments = None if raw_compartments is None else read_proof(raw_compartments, NativeApertureCompartmentEvidence)
    divider = None if raw_divider is None else read_proof(raw_divider, DividerOrdinalMeasurement)
    if not _phase_available(lane, divider, read_proof):
        raise ValueError("common phase cannot replace an existing height decision")
    _validate_partition_anchors(lane, proof, divider, read_proof)
    with source_identity_scope():
        _check_projection_ledger(proof.members, divider)
    guarded = None if raw_guarded is None else read_proof(raw_guarded, GuardedRasterOrdinalEvidence)
    compartments = phase_output_ordinal_source(compartments, divider, guarded)
    placement_edges = ()
    optical = None if divider is None else divider.connected_optical
    from x5crop.detection.photo_geometry.template_strip_output import ProjectedScanProtection, independent_strip_height, strip_scan
    measured = (divider is not None and (divider.interior_size is not None or divider.transverse_size is not None
                or isinstance(strip_scan(divider), ProjectedScanProtection) or independent_strip_height(divider) is not None
                or getattr(optical, "profile_stock", None) is not None and optical.profile_stock.height is not None
                or getattr(optical, "tapered_stock", None) is not None and any(
                    v is not None and v.protection is not None
                    for v in (optical.tapered_stock.scan, optical.tapered_stock.closing_field))
                or divider.registered_scan is not None or divider.signed_strip_order is not None or divider.interleaved_scene_order
                or divider.bracketed_size is not None or divider.short_end_domain is not None
                or divider.separated_scenes is not None and divider.separated_scenes.measured_width is not None))
    if measured or divider is not None and divider.registered_texture is not None or optical is not None and (divider.partition_width_ready or
            optical.raster_texture is not None and optical.raster_texture.scene_parents):
        from .native_divider_ordinal_validation import raster_placement_edges
        with source_identity_scope():
            placement_edges = raster_placement_edges(lane, divider.roles.direction, read_proof)
    cost = _check_initial_projections(lane, proof, divider, read_proof, placement_edges)
    _check_paired_advances(proof.members, divider, len(placement_edges), len(lane["separator_bands"]))
    with source_identity_scope():
        _check_strip_recovery(lane, proof, divider, placement_edges, read_proof)
    _check_common_ledger(proof, registration_cost=cost)
    if any(member.width_before_partition is not None for member in proof.members):
        with source_identity_scope():
            _check_bracketed_widths(proof, divider, placement_edges,
                                    tuple(read_proof(row, SeparatorBandObservation) for row in lane["separator_bands"]))
    if any(member.width_completion is not None or member.raster_protection is not None for member in proof.members):
        if not placement_edges:
            raise ValueError("member completion lost its native scanner observations")
        parent = lane.get("photo_frame_cross_attempt") is not None
        observed = len(placement_edges)
        bands = len(lane["separator_bands"])
        for member, producer in zip(proof.members, (m for scope in proof.scopes for m in scope.members), strict=True):
            if member.width_completion is not None:
                member.width_completion.verify_charge(member, producer, divider.roles, observed, bands)
            raster = member.raster_protection
            if raster is not None and parent != (raster.unavailable_native is not None):
                raise ValueError("member raster protection lost its native evaluation parent")
    if (measured or divider is not None and divider.partition_width_ready
            or any(m.raster_protection is not None for m in proof.members)):
        with source_identity_scope():
            _check_partition_sizes(proof, divider, placement_edges)
    if compartments is None:
        if guarded is None:
            raise ValueError('complete phase production replay lost its native source')
        if selection is not None:
            raise ValueError("measured ordinal membership granted an aperture window")
        return None
    if compartments.lane_id != lane["lane_id"]:
        raise ValueError("common phase production stage changed its live parents or native lane")
    with source_identity_scope():
        expected = select_proven_phase_output(proof, compartments)
    if expected is None:
        if selection is not None:
            raise ValueError("common phase selection has no qualified complete proof")
        return None
    if (not isinstance(selection, dict) or set(selection) != {
            "placement_id", "output_geometry_ids", "ordinal_witness_counts"}
            or not isinstance(selection["ordinal_witness_counts"], list)
            or any(type(count) is not int for count in selection["ordinal_witness_counts"])
            or selection["placement_id"] != expected.placement_id
            or selection["output_geometry_ids"] != [output.geometry_id for output in expected.output_footprints]
            or selection["ordinal_witness_counts"] != list(expected.ordinal_witness_counts)
            or lane["selected_placement_id"] not in {None, expected.placement_id}):
        raise ValueError("common phase selection changed its native ordinals, outputs or identity")
    return expected


def validate_common_phase_content(selection, lane, production, measurement, *, layout, read_proof):
    """Reapply the normal content veto to the exact shared windows."""
    plan = selection.delivery_composition if production.get("raster_exterior") is None else selection.composition
    if production.get("raster_exterior") is not None:
        from x5crop.detection.photo_geometry.native_raster_exterior import RasterExteriorRead, compose_raster_material

        read = read_proof(production["raster_exterior"], RasterExteriorRead)
        scale = production["source_scan_geometry"]["scale_authority"]["height_axis_px_per_mm"]["maximum"]
        plan = compose_raster_material(plan, selection.output_footprints, read, scale, phase=selection)
    validate_common_content(selection, plan, lane, production, measurement, layout=layout, read_proof=read_proof)


def validate_common_content(selection, plan, lane, production, measurement, *, layout, read_proof):
    from x5crop.detection.photo_geometry.content_topology import build_content_topology_index
    from x5crop.detection.photo_geometry.content_veto import content_veto_assessment

    rows = [row for row in measurement["content_occupancy"] if row["lane_id"] == selection.lane_id]
    if len(rows) != 1:
        raise ValueError("common selection lost its original content observations")
    content = read_proof(rows[0], ContentOccupancyObservationSet)
    footprints = tuple(output.required_source_footprint for output in plan.windows)
    assessment = content_veto_assessment(selection, footprints, build_content_topology_index(content, layout=layout),
                                         joint_plan=plan)
    if (typed_read_model(assessment.facts) != lane["content_veto_facts"]
            or assessment.vetoed and production["selected_placement_id"] == selection.placement_id):
        raise ValueError("common output windows changed their original content protection")


def assert_replayed_facts(expected, actual, *, protected_native_ids=None,
                          additional_allocated_prefixes=(), preserved_ids=()) -> None:
    """Permit only bijective run-local renaming; preserve the physical identity graph."""
    forward, reverse = {}, {}

    def compare(left, right, path):
        if type(left) is dict and type(right) is dict and left.keys() == right.keys():
            if ("direction_id" in left and "selected_observation_ids" in left
                    and any(isinstance(value, str) and value.startswith("template-cross-direction:")
                            for value in (left["direction_id"], right["direction_id"]))):
                for value in (left, right):
                    if value["direction_id"] != cross_direction_id(value["selected_observation_ids"]):
                        raise ValueError(f"complete phase direction identity changed its own members at {path}")
                # Composite IDs are derived from the same ordered physical
                # references, not another freely allocated namespace.
                compare(left["selected_observation_ids"], right["selected_observation_ids"],
                        f"{path}.selected_observation_ids")
                for key in left:
                    if key not in {"direction_id", "selected_observation_ids"}:
                        compare(left[key], right[key], f"{path}.{key}")
                return
            for key in left:
                compare(left[key], right[key], f"{path}.{key}")
        elif type(left) is list and type(right) is list and len(left) == len(right):
            for ordinal, (a, b) in enumerate(zip(left, right, strict=True)):
                compare(a, b, f"{path}[{ordinal}]")
        elif isinstance(left, str) and isinstance(right, str):
            prefix, _, ordinal = left.rpartition(":")
            other, _, index = right.rpartition(":")
            conditional_native = (protected_native_ids is not None
                and prefix in {"format-role-bound-line", "constrained-family-line"}
                and left not in protected_native_ids and right not in protected_native_ids)
            allocated = ((prefix in _ALLOCATED_PREFIXES or prefix in additional_allocated_prefixes
                          or conditional_native) and prefix == other
                         and left not in preserved_ids and right not in preserved_ids
                         and ordinal.isdecimal() and index.isdecimal())
            if allocated:
                if forward.setdefault(left, right) == right and reverse.setdefault(right, left) == left:
                    return
            elif left == right:
                return
            if left != right or allocated:
                raise ValueError(f"complete phase physical facts changed at {path}: {left[:128]!r} != {right[:128]!r}")
        elif left != right:
            raise ValueError(f"complete phase physical facts changed at {path}")

    compare(expected, actual, "proof")


def _registered_replay_identity_context(lane, read_proof, *, native_compartments=None, frame_keys=()):
    names, keys = set(), list(frame_keys)
    def collect(value):
        if isinstance(value, str):
            names.add(value)
        elif isinstance(value, dict):
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)
    # Reserve existing registered facts, never the new member proof's names.
    for field in ("base_cross_registration", "phase_input", "search", "source_scan_geometry", "observations", "cross_registration_work"):
        collect(lane[field])
    for field in ('source_frame_width_authority', 'common_h_output',
                  'photo_frame_cross_attempt', 'photo_frame_registration_stage'):
        if field in lane:
            collect(lane[field])
    if native_compartments is not None:
        collect(native_compartments)
    geometry = read_proof(lane['source_scan_geometry'], SourceScanGeometry)
    if geometry.width_state.observation_ids or geometry.height_state.observation_ids:
        keys.append(('source-scan-geometry', (geometry.frame_spec.identity_fields, geometry.scale_authority,
            geometry.width_state.vertices, geometry.height_state.vertices,
            geometry.width_state.observation_ids, geometry.height_state.observation_ids), geometry.geometry_id))
    raw_lines = list(lane["observations"]["raw_top_bottom_lines"])
    raw_lines.extend(scope["fitted_observation"] for scope in lane["cross_registration_work"]["local_refinement_scopes"]
                     if scope["fitted_observation"] is not None)
    for raw in raw_lines:
        observation = read_proof(raw, PhotoBoundaryObservation)
        prefix, _, _ = str(observation.observation_id).rpartition(":")
        if prefix in {"format-role-bound-line", "constrained-family-line", "membership-proposal-line"}:
            keys.append((prefix, (observation.role.value, *map(str, sorted(observation.transition_ids, key=str))),
                         str(observation.observation_id)))
    for family in lane["base_cross_registration"]["family_resolutions"]:
        prefix, _, _ = family["family_id"].rpartition(":")
        members = tuple(family["member_observation_ids"])
        if prefix in {"cross-boundary-family", "constrained-cross-family"}:
            keys.append((prefix, (family["role"], family["use"], *members), family["family_id"]))
        elif prefix == "membership-proposal-family":
            keys.append((prefix, (family["role"], *members), family["family_id"]))
        for identity, transitions in zip(members, family["member_transition_groups"], strict=True):
            prefix, _, _ = identity.rpartition(":")
            if prefix in {"format-role-bound-line", "constrained-family-line", "membership-proposal-line"}:
                keys.append((prefix, (family["role"], *sorted(transitions)), identity))
    for raw in lane["observations"]["registered_top_bottom_bindings"]:
        binding = read_proof(raw, CrossRoleBinding)
        prefix, _, _ = binding.run_id.rpartition(":")
        if prefix in {"registered-cross-run", "constrained-cross-run", "membership-proposal-run"}:
            keys.append((prefix, (binding.role.value, binding.observation_id), binding.run_id))
        fact, track = binding.coarse_side_fact, binding.coarse_side_track
        if fact is not None and track is not None:
            keys.append(("coarse-enclosing-track", (fact.query.query_id, track.measurement_basis.value,
                track.side.value, *(str(item.transition_id) for item in fact.observations
                                   if item.trace_coordinate_px in track.trace_coordinates_px)),
                str(track.observation_id)))
    for run in lane["search"]["cross_profile"]["runs"]:
        _, _, region_id = run["run_id"].partition(":")
        if region_id.startswith("side-region:"):
            keys.append(("side-region", tuple(sorted(run["transition_ids"])), region_id))
    return source_identity_scope(reserved_ids=names, registered_keys=keys)


def _replay_projection_snapshots(lane, production, inputs, phase, source_lane, queries, read_proof):
    """Recreate capture in the original full-input flow, without a second LP per snapshot."""
    from x5crop.detection.photo_geometry.template_projection_snapshots import (
        PhaseProjectionSnapshotPortfolio, ProjectionSnapshotCapture,
    )
    from x5crop.detection.photo_geometry.projection_snapshot_context import (
        competing_contact_prior_peak, projection_snapshot_plan,
    )
    from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
    from x5crop.detection.photo_geometry.native_divider_ordinal import DividerOrdinalMeasurement
    from x5crop.detection.photo_geometry.native_ordinal_role_evidence import divider_scope_work
    from x5crop.detection.photo_geometry.template_runtime_model import (
        TemplateMeasurementWorkReceipt, combined_measurement_peak,
    )
    from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
    from x5crop.detection.photo_geometry.template_phase import fit_template_phase_candidate_with_adjacency_relations
    raw = lane.get('phase_projection_snapshots')
    if 'phase_projection_snapshots' not in lane or raw != production.get('phase_projection_snapshots'):
        raise ValueError('projection snapshots changed between ordinary and development reports')
    measured = read_proof(lane['measurement_work'], TemplateMeasurementWorkReceipt)
    from x5crop.detection.photo_geometry.aggregate_edge_work import validate_aggregate_edge_work_stages
    validate_aggregate_edge_work_stages(measured.aggregate_edge_work)
    portfolio = None if raw is None else read_proof(raw, PhaseProjectionSnapshotPortfolio)
    if (None if portfolio is None else portfolio.work) != measured.projection_snapshot_work:
        raise ValueError('projection snapshots lost their original source work charge')
    if production.get('projection_snapshot_work') != typed_read_model(measured.projection_snapshot_work):
        raise ValueError('projection snapshot work changed between reports')
    divider_work = measured.native_divider_work
    raw_divider = production.get('native_divider_ordinals')
    divider = None if raw_divider is None else read_proof(raw_divider, DividerOrdinalMeasurement)
    initial = replace(measured, coarse_native_association_work=None, native_continuity_work=None,
        source_width_chain_retained_bytes=0, source_width_chain_value_visit_bound=0,
        coherent_cross_role_work=None, photo_frame_cross_role_value_visit_bound=0,
        projection_snapshot_work=None, native_divider_work=None, optical_topology_work=None,
        pixel_query_count=(sum(item.pixel_query_count for item in measured.coverage_receipts)
            + (0 if measured.exterior_work is None else measured.exterior_work.pixel_query_count)
            + (0 if measured.sequence_connection_work is None else measured.sequence_connection_work.pixel_query_count)),
        peak_temporary_bytes=combined_measurement_peak(measured.coverage_receipts, measured.exterior_work,
            measured.sequence_connection_work, sequence_polarity=measured.sequence_polarity_work,
            aggregate_edge_work=measured.aggregate_edge_work,
            native_separator_core_work=measured.native_separator_core_work,
            contact_material_stage=measured.contact_material_stage,
            native_separator_rail_stage=measured.native_separator_rail_stage,
            native_source_terminal_work=measured.native_source_terminal_work,
            native_compartment_work=measured.native_compartment_work))
    source_domain = inputs.source_domain
    if divider is not None:
        if source_domain is None or source_domain.native_ordinal_roles != divider.roles:
            raise ValueError('phase input changed its measured native divider roles')
        source_domain = replace(source_domain, native_ordinal_roles=None)
    original_inputs = replace(inputs, source_domain=source_domain,
        global_lattice_evidence=replace(inputs.global_lattice_evidence, frame_width_observation_ids=()))
    bounds, _ = _bounds_for_lane(source_lane.domain.work_box, len(queries) + 1, inputs.template.count)
    after_contact_plan = projection_snapshot_plan(original_inputs, initial, bounds)
    if after_contact_plan is None:
        if portfolio is not None:
            raise ValueError('projection snapshot portfolio has no registered topology inputs')
        return None, {}
    plan = after_contact_plan
    if divider_work is not None:
        with_divider = replace(initial, native_divider_work=divider_work,
            peak_temporary_bytes=combined_measurement_peak(initial.coverage_receipts, initial.exterior_work,
                initial.sequence_connection_work, sequence_polarity=initial.sequence_polarity_work,
                aggregate_edge_work=initial.aggregate_edge_work,
                native_separator_core_work=initial.native_separator_core_work,
                contact_material_stage=initial.contact_material_stage,
                native_separator_rail_stage=initial.native_separator_rail_stage,
                native_source_terminal_work=initial.native_source_terminal_work,
                native_compartment_work=initial.native_compartment_work, native_divider_work=divider_work))
        plan = projection_snapshot_plan(original_inputs, with_divider, bounds)
    if portfolio is None or portfolio.plan != plan:
        raise ValueError('projection snapshot plan changed its exact original source allowance')
    contact = initial.contact_material_stage
    initial_plan = after_contact_plan
    recorded_contacts = original_inputs.contact_edge_observations
    if contact is not None:
        before_contact = replace(initial, contact_material_stage=None,
            peak_temporary_bytes=combined_measurement_peak(measured.coverage_receipts, measured.exterior_work,
                measured.sequence_connection_work, sequence_polarity=measured.sequence_polarity_work,
                aggregate_edge_work=measured.aggregate_edge_work,
                native_separator_core_work=measured.native_separator_core_work,
                native_separator_rail_stage=measured.native_separator_rail_stage,
                native_source_terminal_work=measured.native_source_terminal_work,
                native_compartment_work=measured.native_compartment_work))
        initial_plan = projection_snapshot_plan(original_inputs, before_contact, bounds)
        original_inputs = replace(original_inputs, contact_edge_observations=tuple(
            replace(item, interior_refutation=None) for item in recorded_contacts))
    collector = ProjectionSnapshotCapture(initial_plan)
    contact_replayed = False
    divider_replayed = False

    def replay_contact_admission(identities, overlap_edges):
        nonlocal contact_replayed
        if not contact_replayed:
            before = collector.work
            if (identities != contact.competing_contact_ids
                    or overlap_edges != contact.competing_overlap_edge_ids
                    or before.charged_value_visit_bound != contact.prior_snapshot_value_visits
                    or before.peak_retained_byte_bound != contact.prior_snapshot_peak_bytes):
                raise ValueError('contact proof changed its canonical competitors or capture timing')
            collector.reserve_source_measurement(after_contact_plan)
            contact_replayed = True
        return recorded_contacts

    def replay_native_ordinals(record_count):
        nonlocal divider_replayed
        before = collector.work
        prior_peak = competing_contact_prior_peak(
            before.plan.prior_source_peak_bytes, before.plan, before.peak_retained_byte_bound)
        if (divider_replayed
                or max(0, before.plan.maximum_value_visits - before.charged_value_visit_bound)
                != divider_work.available_value_visits
                or prior_peak != divider_work.persistent_input_bytes
                or bounds.max_peak_temporary_bytes != divider_work.maximum_temporary_bytes):
            raise ValueError('divider measurement changed its original competing phase allowance')
        if divider is not None:
            baseline, = (item for item in queries if item.query.purpose == QueryPurpose.SEQUENCE_BASELINE)
            units, temporary = divider_scope_work(
                record_count, len(inputs.observations), inputs.max_observations,
                len(inputs.template.roles), len(baseline.query.trace_positions_px),
                prior_members=sum(len(scope.members) for scope in phase.competition_scopes
                    if scope.input_context is not None and scope.input_context.separator_phase_support_ids))
            last = divider_work.steps[-1]
            if (last.stage != NativeCompartmentStage.SOURCE_MEMBERSHIP or last.value_visit_bound != units
                    or last.live_byte_bound != temporary + divider_work.retained_bytes):
                raise ValueError('divider measurement changed its complete candidate role work')
        collector.reserve_source_measurement(plan)
        divider_replayed = True
        return None if divider is None else divider.roles
    query_ids = tuple(item.query.query_id for item in original_inputs.sequence_measurement_sets)
    original_scopes = tuple(scope for scope in phase.competition_scopes
        if scope.input_context is not None
        and scope.input_context.sequence_measurement_query_ids == query_ids
        and scope.phase_authority_px == original_inputs.phase_authority_px
        and scope.input_context.separator_center_source_ids == original_inputs.separator_center_source_ids
        and scope.input_context.contact_observation_ids == tuple(
            item.observation_id for item in original_inputs.contact_edge_observations)
        and scope.input_context.overlap_observation_ids == tuple(
            item.observation_id for item in original_inputs.overlap_edge_pair_observations))
    replay_scopes = ()
    if original_scopes:
        with source_identity_scope():
            replay = fit_template_phase_candidate_with_adjacency_relations(
                original_inputs, projection_snapshot_capture=collector,
                observe_competing_contacts=None if contact is None else replay_contact_admission,
                observe_native_ordinals=None if divider_work is None else replay_native_ordinals)
        replay_scopes = replay.result.competition_scopes
        if set(scope.scope_id for scope in replay_scopes) != set(scope.scope_id for scope in original_scopes):
            raise ValueError('projection snapshots changed their actual producing scope set')
    expected = collector.finish()
    if (expected != portfolio or contact is not None and not contact_replayed
            or divider_work is not None and not divider_replayed):
        raise ValueError('projection snapshots or paid work cannot replay from registered source inputs')
    return portfolio, {scope.scope_id: scope for scope in replay_scopes}


def validate_separator_phase_source(lane, scopes, measurement_plan, *, read_proof):
    """Verify both original bands and every producer that consumed their phase."""
    template = measurement_plan.template_spec
    if "separator_pitch_input" not in lane:
        raise ValueError("ordinary report lost its source separator pitch input")
    parent = lane["separator_pitch_input"]
    marked = tuple(
        scope for scope in scopes
        if scope.input_context is not None and scope.input_context.separator_phase_support_ids
    )
    if template.count != 3:
        if marked:
            raise ValueError("separator phase support changed its original slot count")
        native_bands = tuple(
            read_proof(item, SeparatorBandObservation) for item in lane["native_separator_rail_bands"]
            if item["native_gap_bound"] is not None
        )
        joint_scopes = tuple(scope for scope in scopes if scope.input_context is not None
                             and scope.input_context.calibrated_nominal_grid_prior is not None
                             and scope.input_context.sequence_measurement_query_ids)
        if template.count < 4 or not native_bands:
            if parent is not None or any(scope.input_context.separator_center_source_ids for scope in joint_scopes):
                raise ValueError("separator center scopes require an original native opening")
            return
        original = read_proof(parent, SeparatorPitchInput)
        if ({band.observation_id: band for band in original.separator_bands if band.native_gap_bound is not None}
                != {band.observation_id: band for band in native_bands}):
            raise ValueError("separator center source lost its replayed native opening")
        prior = measurement_plan.calibrated_nominal_grid_prior
        for scope in joint_scopes:
            expected = compile_separator_pitch(
                template, template, original.endpoint_observations, original.separator_bands,
                holder_span_px=scope.holder_span_px,
                max_lattice_hypotheses=measurement_plan.phase_bounds.max_hypotheses,
                allow_joint_grid=prior.state == EvidenceState.SUPPORTED,
            )
            scoped_prior = scope.input_context.calibrated_nominal_grid_prior
            if replace(scoped_prior, prior_id=prior.prior_id) != prior:
                raise ValueError("separator center scope borrowed its nominal Grid prior")
            if scope.input_context.separator_center_source_ids != expected.separator_center_source_ids:
                raise ValueError("separator center scope changed its complete original material support")
            if expected.separator_center_source_ids and scope.phase_authority_px is not None:
                raise ValueError("separator center scope still imposed scalar absolute phase")
        return
    original = read_proof(parent, SeparatorPitchInput)
    if not scopes:
        return
    provisional = tuple(
        scope for scope in scopes
        if scope.template == template and scope.phase_authority_px is None
        and not scope.adjacency_relations and scope.phase_anchor_authority_ceiling is None
        and scope.input_context is not None
        and not (scope.input_context.sequence_measurement_query_ids
                 or scope.input_context.calibrated_nominal_grid_prior
                 or scope.input_context.contact_observation_ids
                 or scope.input_context.overlap_observation_ids)
    )
    if len(provisional) != 1:
        raise ValueError("separator phase lost its original provisional pass")
    initial = provisional[0]
    if initial.bound_exceeded:
        if marked:
            raise ValueError("bounded-out provisional pass cannot supply separator phase support")
        return
    expected = compile_separator_pitch(
        template, initial.template, original.endpoint_observations, original.separator_bands,
        holder_span_px=initial.holder_span_px,
        max_lattice_hypotheses=measurement_plan.phase_bounds.max_hypotheses,
    )
    if expected.phase_hypothesis_px is None:
        if marked:
            raise ValueError("separator phase support has no original material hypothesis")
        return
    applicable = {
        scope.scope_id for scope in scopes
        if scope.template == expected.template
        and scope.phase_authority_px == expected.phase_hypothesis_px
        and not scope.adjacency_relations and scope.phase_anchor_authority_ceiling is None
        and scope.input_context is not None and scope.input_context.sequence_measurement_query_ids
    }
    if (
        not applicable or applicable != {scope.scope_id for scope in marked}
        or any(scope.input_context.separator_phase_support_ids != expected.direct_separator_ids for scope in marked)
    ):
        raise ValueError("separator phase support changed its original material hypothesis or producing pass")
    current = next((row for row in scopes if row.scope_id == lane.get("current_competition_scope_id")), None)
    if (lane.get("phase_status") == PhaseFitStatus.RESOLVED.value and current is not None
            and current.template == template and current.phase_authority_px is None):
        if len(marked) != 1:
            raise ValueError("broad phase requires a single original separator hypothesis")
        return marked[0], current


def validate_complete_phase_output(lane, production, measurement, *, layout, read_proof,
                                   complete_phase_validation_requested, source_output_count):
    if type(complete_phase_validation_requested) is not bool or not complete_phase_validation_requested:
        raise ValueError("development phase validation must be explicitly requested")
    phase = read_proof(lane["phase_competition"], PhaseFitResult)
    if production.get("phase_competition_scopes") != lane["phase_competition"]["competition_scopes"]:
        raise ValueError("complete phase producer scopes changed between reports")
    value = lane.get("complete_phase_output")
    if "complete_phase_output" not in lane or value != production.get("complete_phase_output"):
        raise ValueError("complete phase output changed between reports")
    # All producer scopes must replay, including unprojected history and the
    # third or lower-ranked member, whether or not output validation is needed.
    inputs = read_proof(lane["phase_input"], TemplatePhaseInput)
    raw_compartments = production.get("native_aperture_compartments")
    compartments = None if raw_compartments is None else read_proof(raw_compartments, NativeApertureCompartmentEvidence)
    raw_guarded = production.get("guarded_raster_ordinals")
    guarded = None if raw_guarded is None else read_proof(raw_guarded, GuardedRasterOrdinalEvidence)
    raw_divider = production.get("native_divider_ordinals")
    divider = None if raw_divider is None else read_proof(raw_divider, DividerOrdinalMeasurement)
    cross = read_proof(lane["cross_competition"], CrossFitCompetition)
    production_live = production.get("complete_phase_live_bytes")
    should_start_production = (len(measurement["source_lanes"]) == 1 and (guarded is not None
        or phase_output_ordinal_source(compartments, divider) is not None)
        and _phase_available(production, divider, read_proof)
        and phase.runner_up is not None and phase.status not in {PhaseFitStatus.RESOLVED, PhaseFitStatus.BOUND_EXCEEDED}
        and cross.status != CrossFitStatus.BOUND_EXCEEDED)
    if should_start_production != (production_live is not None):
        raise ValueError("complete phase replay changed its production applicability")
    expected_pitch_input = reported_separator_pitch_input(inputs.template, inputs.observations, inputs.separator_bands)
    if production["separator_pitch_input"] != typed_read_model(expected_pitch_input):
        raise ValueError("separator phase source changed its complete measured material bands or endpoints")
    source_rows = [item for item in measurement["source_lanes"] if item["domain"]["lane_id"] == lane["lane_id"]]
    if len(source_rows) != 1:
        raise ValueError("complete phase output lost its registered source lane")
    source_lane = read_proof({key: source_rows[0][key] for key in ("domain", "scan_canvas")}, SourceLaneEvidence)
    scales = source_lane.scan_canvas.axis_scales
    observations = lane["observations"]
    for field, registered in (("observations", "sequence_edges"), ("separator_bands", "separator_bands"),
                              ("outer_material_boundaries", "outer_material_boundaries"),
                              ("contact_edge_observations", "contact_edge_observations"),
                              ("overlap_edge_pair_observations", "overlap_edge_pair_observations")):
        if typed_read_model(getattr(inputs, field)) != observations[registered]:
            raise ValueError("complete phase output changed its registered phase facts")
    queries = tuple(read_proof({field.name: row[field.name] for field in fields(PhotoBoundaryMeasurementSet)},
                              PhotoBoundaryMeasurementSet)
                    for row in measurement["queries"] if row["query"]["lane_id"] == lane["lane_id"])
    sequence = tuple(item for item in queries if item.query.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
    if sequence != inputs.sequence_measurement_sets or inputs.scale_px_per_mm != scales.width_axis_px_per_mm:
        raise ValueError("complete phase output changed its registered sequence measurement domain")
    by_query = {item.query.query_id: item for item in sequence}
    snapshots, captured_scopes = _replay_projection_snapshots(
        lane, production, inputs, phase, source_lane, queries, read_proof)
    source_domains = (inputs.source_domain,)
    if inputs.source_domain is not None and inputs.source_domain.native_ordinal_roles is not None:
        source_domains += (replace(inputs.source_domain, native_ordinal_roles=None),)
    for scope in phase.competition_scopes:
        context = scope.input_context
        if (context is None or context.scale_px_per_mm != scales.width_axis_px_per_mm
                or context.max_observations != inputs.max_observations):
            raise ValueError("complete phase producer lost its original inputs")
        if (scope.source_domain not in source_domains or scope.holder_span_px != inputs.holder_span_px
                or any(identity not in by_query for identity in context.sequence_measurement_query_ids)
                or context.calibrated_nominal_grid_prior not in (None, inputs.calibrated_nominal_grid_prior)):
            raise ValueError("complete phase producer borrowed a foreign input domain")
        contact = tuple(item for item in inputs.contact_edge_observations if item.observation_id in context.contact_observation_ids)
        overlap = tuple(item for item in inputs.overlap_edge_pair_observations if item.observation_id in context.overlap_observation_ids)
        if (tuple(item.observation_id for item in contact) != context.contact_observation_ids
                or tuple(item.observation_id for item in overlap) != context.overlap_observation_ids):
            raise ValueError("complete phase producer lost registered topology inputs")
        if scope.scope_id in captured_scopes:
            if captured_scopes[scope.scope_id] != scope:
                raise ValueError('projection snapshot replay changed its complete producer scope')
            continue
        with source_identity_scope():
            replay = fit_template_phase(inputs.observations, scope.template,
                separator_bands=inputs.separator_bands, outer_material_boundaries=inputs.outer_material_boundaries,
                scale_px_per_mm=context.scale_px_per_mm, holder_span_px=scope.holder_span_px,
                source_domain=scope.source_domain, phase_authority_px=scope.phase_authority_px,
                separator_phase_support_ids=context.separator_phase_support_ids,
                separator_center_source_ids=context.separator_center_source_ids,
                adjacency_relations=scope.adjacency_relations, contact_edge_observations=contact,
                overlap_edge_pair_observations=overlap,
                sequence_measurement_sets=tuple(by_query[identity] for identity in context.sequence_measurement_query_ids),
                calibrated_nominal_grid_prior=context.calibrated_nominal_grid_prior,
                phase_anchor_authority_ceiling=scope.phase_anchor_authority_ceiling,
                max_observations=context.max_observations)
        if replay.competition_scopes != (scope,):
            raise ValueError("complete phase producer membership or work is not reproducible")
    if value is None:
        if phase.runner_up is not None and phase.status.value != "resolved":
            raise ValueError("plural unresolved phase lost its complete output proof")
        return
    proof = read_proof(production["complete_phase_output"], CompletePhaseOutputProof)
    if proof.scopes != phase.competition_scopes:
        raise ValueError("complete phase output omitted a producer scope")
    cross_input = read_proof(lane["cross_input"], TemplateCrossInput)
    width_axis = BoundaryAxis.X if layout == "horizontal" else BoundaryAxis.Y
    height_axis = BoundaryAxis.Y if layout == "horizontal" else BoundaryAxis.X
    from x5crop.detection.photo_geometry.corridors import source_lane_box
    lane_box = source_lane_box(source_lane, layout)
    width_authority = axis_interval(lane_box, width_axis)
    height_authority = axis_interval(lane_box, height_axis)
    family_records = lane["observations"].get("cross_boundary_family_resolutions", ())
    if (lane["observations"].get("cross_anchor_competitions")
            or not isinstance(family_records, list)
            or any(not isinstance(item, dict)
                   or item.get("membership_parent_competition_ids")
                   for item in family_records)):
        raise ValueError("phase report carried a native-only alternative-anchor ledger")
    base = read_proof(lane["base_cross_registration"], RegisteredCrossEvidence)
    if (base.anchor_competitions
            or any(item.membership_parent_competition_ids
                   for item in base.family_resolutions)):
        raise ValueError("phase report carried a native-only alternative-anchor parent")
    early_registration = read_photo_frame_registration_stage(lane, read_proof=read_proof)
    validate_photo_frame_membership_initial_state(early_registration, base.membership_receipt)
    initial_visits = MAXIMUM_MEMBERSHIP_VISITS - (
        0 if early_registration is None else early_registration.own_membership_visit_count)
    initial_prefix = 0 if early_registration is None else early_registration.started_retained_byte_bound
    top = next(item for item in queries if item.query.purpose == QueryPurpose.TOP_CORRIDOR)
    bottom = next(item for item in queries if item.query.purpose == QueryPurpose.BOTTOM_CORRIDOR)
    from x5crop.detection.photo_geometry.lane_preparation import _physical_transition_regions
    from x5crop.detection.photo_geometry.profile_adapters import cross_profile_from_regions
    from x5crop.detection.photo_geometry.axis_layout import coordinate_count
    from x5crop.detection.photo_geometry.template_measurement_plan import _bounds_for_lane
    from x5crop.detection.photo_geometry.template_runtime_model import (
        TemplateMeasurementWorkReceipt,
        late_measurement_peak,
    )
    pixel_bounds, _ = _bounds_for_lane(source_lane.domain.work_box, len(queries) + 1, phase.template.count)
    profile = read_proof(lane["search"]["cross_profile"], BasicAxisProfile)
    with _registered_replay_identity_context(lane, read_proof, native_compartments=raw_compartments):
        regions = tuple(_physical_transition_regions((item,), reference_trace_px=width_authority.center,
            boundary_axis_scale_px_per_mm=scales.height_axis_px_per_mm,
            minimum_independent_support_regions=1) for item in (top, bottom))
        replay_profile = cross_profile_from_regions(*regions, coordinate_count=coordinate_count(height_authority),
            transition_by_id={str(transition.transition_id): transition for item in queries for transition in item.transitions})
        if replay_profile != profile:
            raise ValueError("member Cross profile changed its candidate-independent registered transitions")
        if base.coherent_role_work is None:
            replay_registered = register_cross_evidence(
                profile=profile,
                top_measurement=top,
                bottom_measurement=bottom,
                width_axis=width_axis,
                height_axis=height_axis,
                height_scale_px_per_mm=scales.height_axis_px_per_mm,
                lane_reference_trace_px=width_authority.center,
                maximum_runs_per_role=cross_input.maximum_registered_runs_per_role,
                maximum_membership_visits=initial_visits,
                initial_retained_scope_prefix_bytes=initial_prefix,
            )
        else:
            # Production pays the complete pre-membership registration first,
            # then the one global coherent projection, then membership.  The
            # report must derive the remaining allowance from earlier typed
            # receipts rather than trust the proof's self-reported limits.
            replay_base = register_cross_evidence(
                profile=profile,
                top_measurement=top,
                bottom_measurement=bottom,
                width_axis=width_axis,
                height_axis=height_axis,
                height_scale_px_per_mm=scales.height_axis_px_per_mm,
                lane_reference_trace_px=width_authority.center,
                maximum_runs_per_role=cross_input.maximum_registered_runs_per_role,
                maximum_membership_visits=MAXIMUM_MEMBERSHIP_VISITS,
                defer_membership=True,
            )
            measurement_work = read_proof(
                lane["measurement_work"], TemplateMeasurementWorkReceipt
            )
            from x5crop.detection.photo_geometry.aggregate_edge_work import (
                aggregate_edge_value_visit_bound, validate_aggregate_edge_work_stages,
            )
            validate_aggregate_edge_work_stages(measurement_work.aggregate_edge_work)
            if measurement_work.coherent_cross_role_work != base.coherent_role_work:
                raise ValueError("phase replay changed its paid coherent Cross work")
            pre_pixel_queries = (
                sum(item.pixel_query_count for item in measurement_work.coverage_receipts)
                + (0 if measurement_work.exterior_work is None
                   else measurement_work.exterior_work.pixel_query_count)
                + (0 if measurement_work.sequence_connection_work is None
                   else measurement_work.sequence_connection_work.pixel_query_count)
            )
            pre_source_visits = sum(
                item.peak_source_value_visit_bound + item.native_texture_value_visit_bound
                for item in measurement_work.coverage_receipts
            )
            pre_source_visits += (
                0 if measurement_work.sequence_connection_work is None
                else measurement_work.sequence_connection_work.value_visit_bound
            )
            pre_source_visits += (
                0 if measurement_work.sequence_polarity_work is None
                else measurement_work.sequence_polarity_work.value_visit_bound
            )
            pre_source_visits += measurement_work.source_width_chain_value_visit_bound
            pre_source_visits += aggregate_edge_value_visit_bound(
                measurement_work.aggregate_edge_work
            )
            core = measurement_work.native_separator_core_work
            pre_source_visits += 0 if core is None else core.value_visit_bound
            rails = measurement_work.native_separator_rail_stage
            pre_source_visits += 0 if rails is None else rails.value_visit_bound
            terminal = measurement_work.native_source_terminal_work
            pre_source_visits += 0 if terminal is None else terminal.value_visit_bound
            compartment_work = measurement_work.native_compartment_work
            pre_source_visits += 0 if compartment_work is None else compartment_work.value_visit_bound
            divider_work = measurement_work.native_divider_work
            pre_source_visits += 0 if divider_work is None else divider_work.value_visit_bound
            optical_work = measurement_work.optical_topology_work
            pre_source_visits += 0 if optical_work is None else optical_work.value_visit_bound
            contact = measurement_work.contact_material_stage
            pre_source_visits += 0 if contact is None else contact.value_visit_bound
            pre_source_visits += (0 if measurement_work.projection_snapshot_work is None else
                                 measurement_work.projection_snapshot_work.charged_value_visit_bound)
            pre_late_peak = late_measurement_peak(
                measurement_work.coverage_receipts,
                measurement_work.exterior_work,
                measurement_work.sequence_connection_work,
                source_width_chain_retained_bytes=(
                    measurement_work.source_width_chain_retained_bytes
                ),
                sequence_polarity=measurement_work.sequence_polarity_work,
                coherent_cross_role=None,
                projection_snapshot_work=measurement_work.projection_snapshot_work,
                aggregate_edge_work=measurement_work.aggregate_edge_work,
                native_separator_core_work=core,
                contact_material_stage=contact,
                native_separator_rail_stage=rails,
                native_source_terminal_work=terminal,
                native_compartment_work=compartment_work,
                native_divider_work=divider_work,
                optical_topology_work=optical_work,
            )
            stripped_base = replace(
                base,
                top_bindings=tuple(
                    replace(item, coherent_role_support=None)
                    for item in base.top_bindings
                ),
                bottom_bindings=tuple(
                    replace(item, coherent_role_support=None)
                    for item in base.bottom_bindings
                ),
                coherent_role_work=None,
            )
            persistent_input_bytes = (
                pre_late_peak
                + phase.receipt.peak_temporary_bytes
                + cross_registration_retained_byte_bound(
                    stripped_base, before_membership=True
                )
                + cross_membership_storage_bound(
                    stripped_base, top, bottom
                )
            )
            replay_registered = apply_coherent_cross_roles(
                replay_base,
                top_measurement=top,
                bottom_measurement=bottom,
                maximum_value_visits=max(
                    0,
                    pixel_bounds.max_pixel_queries
                    - pre_pixel_queries
                    - pre_source_visits,
                ),
                maximum_temporary_bytes=pixel_bounds.max_peak_temporary_bytes,
                persistent_input_bytes=persistent_input_bytes,
            )
            if (replay_registered.registered_top_run_count
                    <= cross_input.maximum_registered_runs_per_role
                    and replay_registered.registered_bottom_run_count
                    <= cross_input.maximum_registered_runs_per_role):
                replay_registered = register_cross_membership(
                    replay_registered,
                    divider_ordinals=divider,
                    top_measurement=top,
                    bottom_measurement=bottom,
                    width_axis=width_axis,
                    height_axis=height_axis,
                    height_scale_px_per_mm=scales.height_axis_px_per_mm,
                    lane_reference_trace_px=width_authority.center,
                    maximum_runs_per_role=cross_input.maximum_registered_runs_per_role,
                    maximum_membership_visits=initial_visits,
                    initial_retained_scope_prefix_bytes=initial_prefix,
                )
    assert_replayed_facts(typed_read_model(replay_registered), typed_read_model(base))
    if compartments is not None:
        from .native_compartment_validation import validate_native_compartment_inputs
        validate_native_compartment_inputs(compartments, inputs, queries, replay_registered, measurement, observations,
                                           read_proof=read_proof, production_lane=production)
    bounds = SimpleNamespace(**{name: getattr(cross_input, other) for name, other in (
        ("max_registered_runs_per_role", "maximum_registered_runs_per_role"),
        ("max_fitted_observations", "maximum_fitted_observations"),
        ("max_compatible_pairs", "maximum_compatible_pairs"),
        ("max_evaluated_fits", "maximum_evaluated_fits"))})
    from x5crop.detection.photo_geometry.native_trace_continuity import NativeTraceContinuityEvidence
    from .current_output_validation import read_current_output_records
    capture, qualification = read_current_output_records(production, read_proof=read_proof)
    from .native_optical_compartment_validation import read_optical_topology

    views = production.get("sequence_polarity_views")
    prepared = SimpleNamespace(lane=source_lane, layout=layout, phase_input=inputs,
        sequence_polarity_views=(None if views is None else SimpleNamespace(baseline_observations=tuple(
            read_proof(row, BoundaryEdgeObservation) for row in views["baseline_observations"]))),
        phase_projection_snapshots=snapshots,
        cross_input=cross_input,
        native_aperture_compartments=compartments,
        guarded_raster_ordinals=guarded,
        native_divider_ordinals=divider,
        optical_stock_topology=read_optical_topology(production, read_proof),
        initial_cross_source_input=capture, output_slot_count=phase.template.count,
        source_frame_width_authority=read_proof(lane['source_frame_width_authority'],SourceFrameWidthAuthority),
        sequence_edges=inputs.observations,
        phase_competition=phase, source_scan_geometry=read_proof(lane["source_scan_geometry"], SourceScanGeometry),
        base_cross_registration=base, measurement_sets=queries,
        native_continuity=(None if production["native_continuity"] is None else
            read_proof(production["native_continuity"], NativeTraceContinuityEvidence)),
        coarse_native_associations=tuple(read_proof(item, CoarseNativeLineAssociation)
                                        for item in production["coarse_native_associations"]),
        coarse_support=read_proof(lane["search"]["coarse_strip_support"], CoarseStripSupport),
        width_axis=width_axis, height_axis=height_axis, width_authority_px=width_authority,
        height_authority_px=height_authority,
        measurement_plan=SimpleNamespace(cross_bounds=bounds, pixel_bounds=pixel_bounds))
    from x5crop.detection.photo_geometry.template_phase_review import IndependentPhaseReviewPortfolio
    independent = production["independent_phase_review"]
    retained = 0 if independent is None else read_proof(independent, IndependentPhaseReviewPortfolio).peak_temporary_bytes
    from x5crop.detection.photo_geometry.source_native_size_review import SourceNativeSizeReview
    sized=production['source_native_size_review']
    retained += 0 if sized is None else read_proof(sized,SourceNativeSizeReview).own_retained_byte_bound
    from x5crop.detection.photo_geometry.native_member_review import NativeMemberReviewPortfolio
    native_members=production['native_member_review']
    retained += (0 if native_members is None else
        read_proof(native_members,NativeMemberReviewPortfolio).own_retained_byte_bound)
    from x5crop.detection.photo_geometry.fixed_window_center_review import FixedWindowCenterReview
    centered = production['fixed_window_center_review']
    retained += (0 if centered is None else
        read_proof(centered, FixedWindowCenterReview).own_retained_byte_bound)
    from x5crop.detection.photo_geometry.template_global_common_size import GlobalCommonSizeRecovery
    recovery=production['global_common_size_recovery']
    retained += 0 if recovery is None else read_proof(recovery,GlobalCommonSizeRecovery).own_retained_byte_bound
    from x5crop.detection.photo_geometry.template_runtime_model import (
        photo_frame_post_gate_retained_byte_bound, current_output_retained_byte_bound,
        current_output_parent_live_temporary_bytes,
    )
    retained += current_output_retained_byte_bound(prepared, qualification)
    from .photo_frame_report_validation import read_photo_frame_output_records
    batch,attempt=read_photo_frame_output_records(production,
        source_output_count=source_output_count,read_proof=read_proof)
    retained += photo_frame_post_gate_retained_byte_bound(batch,attempt)
    if production_live is not None:
        bindings = tuple(read_proof(item, CrossRoleBinding) for item in observations["registered_top_bottom_bindings"])
        prepared.top_cross_bindings = tuple(item for item in bindings if item.role == BoundaryRole.TOP)
        prepared.bottom_cross_bindings = tuple(item for item in bindings if item.role == BoundaryRole.BOTTOM)
        prepared.raw_cross_observations = tuple(read_proof(item, PhotoBoundaryObservation)
            for item in observations["raw_top_bottom_lines"])
        prepared.cross_boundary_family_resolutions = tuple(read_proof(item, CrossBoundaryFamilyResolution)
            for item in observations["cross_boundary_family_resolutions"])
        prepared.cross_competition = cross
        prepared.cross_registration_work = read_proof(lane["cross_registration_work"], CrossRegistrationWorkReceipt)
        prepared.measurement_work = read_proof(lane["measurement_work"], TemplateMeasurementWorkReceipt)
        prepared.photo_frame_registration_stage = early_registration
        retained = (current_output_parent_live_temporary_bytes(prepared) + qualification.pre_complete_phase_retained_byte_bound
                    + photo_frame_post_gate_retained_byte_bound(batch, attempt))
        if retained != production_live:
            raise ValueError("complete phase production replay changed its actual pre-Gate live parents")
    from x5crop.detection.photo_geometry.template_enclosing_support_aperture import unavailable_center_key
    from x5crop.detection.photo_geometry.template_retained_frame_geometry import retained_frame_parent

    retained_parent = None if production_live is not None else retained_frame_parent(attempt, batch)
    frame_keys = () if retained_parent is None else tuple(
        (*unavailable_center_key(p.cross_fit), p.enclosing_support_aperture_authority.authority_id)
        for p in retained_parent.placements if p.cross_fit.enclosing_support_pair is not None)
    with _registered_replay_identity_context(lane, read_proof, native_compartments=raw_compartments,
                                              frame_keys=frame_keys):
        expected = build_complete_phase_output(prepared, retained_review_bytes=retained,
            native_measurement_parent=batch, source_output_count=source_output_count,
            native_output_parent=attempt if production_live is None else None)
        if production_live is not None:
            expected = recover_guarded_phase_output(prepared, expected, production_live)
    if production_live is None and expected is not None and any(
            m.work.fixed_anchor_check_work_units or any(isinstance(c, RetiredSceneEnd) for c in m.refuted_removed_faces)
            or m.stock_band_completion is not None and m.stock_band_completion.next_band_id is not None
            for m in expected.members):
        with source_identity_scope():
            _check_strip_recovery(production, expected, divider, inputs.observations, read_proof)
    native_ids = {str(observation.observation_id) for observation in base.observations}
    native_ids.update(raw["observation_id"] for raw in lane["observations"]["raw_top_bottom_lines"])
    native_ids.update(scope["fitted_observation"]["observation_id"]
        for scope in lane["cross_registration_work"]["local_refinement_scopes"] if scope["fitted_observation"] is not None)
    preserved = {key[2] for key in frame_keys}
    if retained_parent is not None:
        preserved.update(o.geometry_id for o in retained_parent.output_footprints)
        preserved.update(m.geometry_id for o in retained_parent.output_footprints for m in o.members)
    allocated = () if retained_parent is None else ('common-h-footprint',)
    assert_replayed_facts(typed_read_model(expected), value, protected_native_ids=native_ids,
                          additional_allocated_prefixes=allocated, preserved_ids=preserved)
