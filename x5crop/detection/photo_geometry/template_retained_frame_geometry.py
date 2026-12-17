"""Reuse only raw slot footprints of an exactly reconstructed measured Frame batch."""

from dataclasses import fields

from .template_member_numeric_work import exact_frozen_value_equal
from .template_model import LatticeParameterFitBasis
from .template_output import _source_canvas_extent, _source_lane_authority, rebind_output_footprints
from .template_photo_frame_collection import PhotoFrameInterpretationScope
from .template_photo_frame_output_work import _source_validate


def _same_record(a, b, skip, work):
    if type(a) is not type(b):
        return False
    members = fields(a)
    work.charge(1+len(members))
    return all(exact_frozen_value_equal(getattr(a, f.name), getattr(b, f.name), work, signed_zero=True)
               for f in members if f.init and f.name not in skip)


def _same_sequence(a, b, original_width_id, member_width_id, work):
    # The two least-squares lineages can result in identical measurements.
    # Their solve history stays on the original fits. Neither the projection
    # nor the protection kernel uses it to select geometry.
    direct = (LatticeParameterFitBasis.DIRECT_LEAST_SQUARES,
              LatticeParameterFitBasis.BOUNDED_DIRECT_LEAST_SQUARES)
    if (a.lattice_parameter_fit_basis != b.lattice_parameter_fit_basis and
            (a.lattice_parameter_fit_basis not in direct or b.lattice_parameter_fit_basis not in direct)):
        return False
    if not _same_record(a, b, ('lattice_parameter_fit_basis', 'frame_width_inference'), work):
        return False
    x, y = a.frame_width_inference, b.frame_width_inference
    if x is None or y is None:
        return x is y
    return (x.authority_id == original_width_id and y.authority_id == member_width_id
            and _same_record(x, y, ('authority_id',), work))


def retained_frame_parent(attempt, batch):
    if (batch is None or attempt is None or attempt.common_output is None or attempt.failure is not None
            or attempt.partial_contact_stage is not None or attempt.support_connection_evidence is not None):
        return None
    common = attempt.common_output
    if (common.photo_frame_cross is not batch or common.failure is not None or common.exterior_cross_stage is not None
            or batch.interpretation_scope != PhotoFrameInterpretationScope.RETAINED_BEST_REVIEW):
        return None
    return common


def matching_frame_leaves(common, placements, indices, width_ids, lane, layout, work):
    """Every position, role, protection and physical input must match in the original slot order."""
    work.charge(4096+128*len(placements))
    if (len(common.placements) != len(placements) or common.frame_member_indices != tuple(indices)
            or len(common.output_footprints) != len(indices)):
        return ()
    extent = _source_canvas_extent(lane, layout)
    authority = _source_lane_authority(lane, layout)
    result = []
    for ordinal, (group, output) in enumerate(zip(indices, common.output_footprints, strict=True), 1):
        if len(output.members) != len(group):
            return ()
        for i, original in zip(group, output.members, strict=True):
            previous, current = common.placements[i], placements[i]
            if (i != len(result) or original.envelope.placement_id != previous.placement_id
                    or original.lane_ordinal != ordinal or original.source_extent != extent
                    or original.sampling_authority_box != authority
                    or original.authority_profile_id != lane.domain.authority_profile_id
                    or original.balanced_review_width or original.compartment_window is not None
                    or original.native_compartment_protection is not None or original.raster_axis_long_start_px is not None
                    or not _same_sequence(previous.sequence_fit, current.sequence_fit, *width_ids, work)
                    or not _same_record(previous, current, ('placement_id', 'sequence_fit'), work)):
                return ()
            result.append(original)
    return tuple(result)


def rebind_frame_leaf(original, placement, projection, work):
    # Each historical owner computes its own joint projection. Only the
    # deterministic residuals and polygon construction are shared.
    parent = original.envelope
    work.charge(4096 + _source_validate(len(original.mandatory_source_footprint))
                + 64*len(parent.global_lattice_constraint_ids), 'materialization')
    if (parent.extreme_evaluation_count != projection.extreme_evaluation_count
            or parent.sequence_constraint_basis != projection.sequence_constraint_basis
            or parent.global_lattice_constraint_ids != projection.global_lattice_constraint_ids):
        raise ValueError("repeated Frame projection changed the original constraints")
    output, = rebind_output_footprints((original,), placement)
    if output.envelope.projection_id != projection.projection_id:
        raise ValueError("repeated Frame projection changed its owning scope")
    return output
