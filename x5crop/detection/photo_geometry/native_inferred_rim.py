"""Protect possible picture content at an inferred short edge in Review.

The original paired peaks are a single conservative constraint. They cannot
establish an aperture height, photo order, Cross fit or output eligibility.
"""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, ObservationId
from .measurement_model import PhotoBoundaryMeasurementSet
from .model import BoundaryAxis, BoundaryRole, QueryPurpose
from .output_model import OutputBoundaryUse
from .template_cross_model import CrossHeightInferenceBasis, CrossHeightProjectionBasis
from .template_model import SequenceBindingUse
from .trace_support import PIXEL_CENTER_HALF_EXTENT_PX


@dataclass(frozen=True, slots=True)
class InferredRimReview:
    measurement: PhotoBoundaryMeasurementSet
    # Every registered trace of an affected frame, or no additions for that frame.
    frame_pairs: tuple[tuple[tuple[ObservationId, ObservationId], ...], ...]


def inferred_rim_purpose(placement):
    cross = placement.cross_fit
    if (cross.boundary_use != OutputBoundaryUse.APERTURE_PAIR or not cross.single_side_inferred
            or cross.height_inference_basis != CrossHeightInferenceBasis.APERTURE_ASPECT_RATIO
            or cross.height_projection_basis != CrossHeightProjectionBasis.RETAINED_REVIEW_CANONICAL_HEIGHT
            or len(cross.inferred_bindings) != 1):
        return None
    return {BoundaryRole.BOTTOM: QueryPurpose.BOTTOM_CORRIDOR,
            BoundaryRole.TOP: QueryPurpose.TOP_CORRIDOR}.get(cross.inferred_bindings[0].role)


def _gradient(transition, groups, sign, query, source_id, extent):
    reference = transition.peak_source
    if (reference is None or reference.polarity != sign or transition.polarity != sign
            or transition.query_id != query.query_id):
        return False
    group = groups.get(reference.group_id)
    if (group is None or not group.complete or group.selection_basis != 'gradient'
            or not group.split_gradient_reversals or group.source.source_id != source_id
            or group.source.source_extent != extent or group.source.boundary_axis != query.boundary_axis
            or group.source.trace_coordinate_px != transition.trace_coordinate_px
            or transition.gradient_z < group.source.gradient_z_minimum):
        return False
    # PhotoBoundaryMeasurementSet has checked every reference against all
    # coordinates in its parent partition, including its polarity and cell.
    polarity, coordinates = group.reliable_gradient_partitions[reference.candidate_ordinal]
    return (polarity == sign and len(coordinates) >= 3
            and group.candidate_peak_coordinates_px[reference.candidate_ordinal] == reference.source_coordinate_px)


def _outer_pair(transitions, groups, candidate_count, sign, query, source_id, extent):
    if (len(transitions) < 2 or len(transitions) != candidate_count
            or any(item.peak_source is None for item in transitions)
            or len({(item.peak_source.group_id, item.peak_source.candidate_ordinal)
                    for item in transitions}) != candidate_count):
        return None
    ordered = sorted(transitions, key=lambda item: sign * item.peak_source.source_coordinate_px)
    inner, outer = ordered[-2:]
    if not (_gradient(inner, groups, -sign, query, source_id, extent)
            and _gradient(outer, groups, sign, query, source_id, extent)):
        return None
    a, b = inner.physical_position_interval_px, outer.physical_position_interval_px
    if sign > 0 and a.maximum > b.minimum or sign < 0 and b.maximum > a.minimum:
        return None
    if len(ordered) > 2 and ordered[-3].peak_source.source_coordinate_px == inner.peak_source.source_coordinate_px:
        return None
    ti, to = inner.native_background_texture, outer.native_background_texture
    if (ti is None or to is None or ti.coherent_state != EvidenceState.SUPPORTED
            or to.coherent_background_preference_side != sign):
        return None
    if sign > 0:
        picture, stock, outside = inner.left_tone_mean, outer.left_tone_mean, outer.right_tone_mean
        texture, background = ti.coherent_left_texture_mean, to.coherent_right_texture_mean
    else:
        picture, stock, outside = inner.right_tone_mean, outer.right_tone_mean, outer.left_tone_mean
        texture, background = ti.coherent_right_texture_mean, to.coherent_left_texture_mean
    if not (stock + 1 < picture and picture + 1 < outside and background + 1 < texture):
        return None
    return inner, outer


def rim_cost(measurement, outputs):
    n, t, g = len(outputs), len(measurement.transitions), len(measurement.peak_source_groups)
    r = len(measurement.query.trace_positions_px)
    v = sum(len(output.mandatory_source_footprint) for output in outputs)
    # The query and placement already live in the source ledger. Budget the
    # complete trace index, sorting, protection hulls, budgets and features.
    units = 8192 + (96 + 4 * t.bit_length()) * t + 64 * g + 256 * (n * n + r + v) + 8192 * n
    retained = 4096 + 2048 * (n + r)
    return units, retained + 32768 + 512 * (t + g + v) + 65536 * n, retained


def measure_inferred_rim(placement, scopes, outputs, measurement, source_id):
    query = measurement.query
    fit = placement.sequence_fit
    if (measurement.state != EvidenceState.SUPPORTED or not measurement.coverage.complete
            or not measurement.peak_source_groups or query.purpose != inferred_rim_purpose(placement)
            or query.lane_id != placement.lane_id or query.boundary_axis != placement.height_axis
            or len(outputs) != placement.output_slot_count or len(scopes) != len(outputs)):
        return None
    sign = 1 if query.purpose == QueryPurpose.BOTTOM_CORRIDOR else -1
    roles = tuple(None if b is None else b.observation_id for b in fit.role_bindings)
    anchors = tuple(b.observation_id if b is not None and b.use == SequenceBindingUse.PHASE_ANCHOR
                    else None for b in fit.role_bindings)
    groups = {group.primitive_id: group for group in measurement.peak_source_groups}
    traces = {trace: [] for trace in query.trace_positions_px}
    counts = dict.fromkeys(traces, 0)
    for group in groups.values():
        counts[group.source.trace_coordinate_px] += len(group.candidate_peak_coordinates_px)
    for transition in measurement.transitions:
        index = transition.trace_ordinal
        if (not 0 <= index < len(query.trace_positions_px)
                or transition.trace_coordinate_px != query.trace_positions_px[index]):
            return None
        traces[transition.trace_coordinate_px].append(transition)
    frames, points = [], []
    for ordinal, (scope, output) in enumerate(zip(scopes, outputs, strict=True), 1):
        domain = scope.domain
        parent = scope.original_bottom_query if sign > 0 else scope.original_top_query
        if (parent != query or domain.source_extent != output.source_extent
                or domain.width_axis != placement.width_axis or domain.direction != fit.template.direction
                or domain.frame_ordinal != ordinal or domain.role_observation_ids != roles
                or domain.phase_anchor_observation_ids != anchors
                or domain.integer_slot_offset != fit.phase_lattice_fit.integer_slot_offset
                or output.envelope.placement_id != placement.placement_id
                or output.envelope.lane_ordinal != ordinal or output.native_compartment_protection is not None):
            return None
        pairs = []
        for trace in scope.registered_trace_coordinates_px:
            pair = _outer_pair(traces[trace], groups, counts[trace], sign, query, source_id, domain.source_extent)
            if pair is None:
                break
            pairs.append(pair)
        if len(pairs) != len(scope.registered_trace_coordinates_px) or len(pairs) < 3:
            frames.append(())
            points.append(())
            continue
        frames.append(tuple((inner.transition_id, outer.transition_id) for inner, outer in pairs))
        contacts = []
        for inner, _ in pairs:
            interval = inner.physical_position_interval_px
            half = PIXEL_CENTER_HALF_EXTENT_PX
            for trace in (inner.trace_coordinate_px - half, inner.trace_coordinate_px + half):
                for reach in (interval.minimum - half, interval.maximum + half):
                    contacts.append((trace, reach) if placement.width_axis == BoundaryAxis.X else (reach, trace))
        points.append(tuple(contacts))
    if not any(frames):
        return None
    return InferredRimReview(measurement, tuple(frames)), tuple(points)


def protect_review_outputs(placement, outputs, points):
    from .template_output import protect_review_aperture, template_direct_use_budget_assessment

    updated = tuple(protect_review_aperture(placement, output, contacts) if contacts else output
                    for output, contacts in zip(outputs, points, strict=True))
    budgets = tuple(template_direct_use_budget_assessment(placement, output) for output in updated)
    return updated, budgets


def review_inferred_rim(qualification, proposal, common, attempt, measurements, source_id, *, phase_bytes=0):
    """After selection failed, reuse the measured Frame domains of this same primary."""
    from .template_acceptability_features import build_placement_acceptability_features
    from .template_runtime_model import photo_frame_post_gate_retained_byte_bound

    if (common is None or common.outer_placement is None or common.photo_frame_cross is None
            or attempt is None or attempt.common_output is not common or not common.photo_frame_cross.complete
            or proposal is None or not proposal.output_footprints or qualification.evidence is not None
            or qualification.scanner_stock_attempt is not None or qualification.work.retained_byte_bound
            or common.outer_placement.placement_id != proposal.placement_id):
        return qualification, proposal
    placement = common.outer_placement
    purpose = inferred_rim_purpose(placement)
    if purpose is None:
        return qualification, proposal
    parents = tuple(item for item in measurements if item.query.purpose == purpose)
    if len(parents) != 1:
        return qualification, proposal
    measurement, outputs = parents[0], proposal.output_footprints
    batch = common.photo_frame_cross
    work = qualification.work
    units, temporary, retained = rim_cost(measurement, outputs)
    peak = photo_frame_post_gate_retained_byte_bound(batch, attempt) + temporary + phase_bytes
    if units + work.work_units > work.maximum_work_units or peak > work.maximum_temporary_bytes:
        return qualification, proposal
    work = replace(work, inferred_rim_work_bound=units,
                   peak_temporary_byte_bound=max(work.peak_temporary_byte_bound, peak))
    measured = measure_inferred_rim(placement, batch.frame_scopes, outputs, measurement, source_id)
    if measured is None:
        return replace(qualification, work=work), proposal
    proof, points = measured
    updated, budgets = protect_review_outputs(placement, outputs, points)
    features = build_placement_acceptability_features(placement, updated, budgets)
    return (replace(qualification, work=replace(work, retained_byte_bound=retained), inferred_rim_review=proof),
            replace(proposal, output_footprints=updated, direct_use_budget_assessments=budgets,
                    acceptability_features=features))
