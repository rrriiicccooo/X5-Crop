"""Reuse a complete scoped numeric problem, rebuilding the caller's H authority.

Only an already frozen same-source Frame assessment can supply numeric facts.
The historical owner must separately prove its native domain and source-W
permissions. This function does not select a phase or authorize any output.
"""

from dataclasses import fields, replace

from .template_aspect_ratio_model import ApertureAspectRatioAuthority
from .template_cross import resolved_cross_aperture_authority
from .template_cross_model import CrossFitStatus, TemplateCrossInput
from .template_cross_numeric_work import frame_cross_replay_work_bound, frame_cross_aperture_authority_work_bound
from .template_member_numeric_work import exact_frozen_value_equal, member_numeric_work_scope
from .template_photo_frame_cross import PhotoFrameCrossAssessment


def exact_aspect_numeric_inputs(first, second, work):
    if not isinstance(first, ApertureAspectRatioAuthority) or not isinstance(second, ApertureAspectRatioAuthority):
        return False
    # This one derived provenance ID is kept on both real authority objects.
    # State, basis, W/H/scale intervals, calibration/raw IDs, consumed/blocks,
    # direct-H and every other field remain exact input to the proof.
    members = tuple(field for field in fields(first) if field.init and field.name != 'authority_id')
    work.charge(len(members))
    return all(exact_frozen_value_equal(getattr(first, field.name), getattr(second, field.name), work)
               for field in members)


def reuse_frame_cross_numbers(parent, current_input, work):
    """Return no result unless every scoped numerical input is exactly equal."""
    if (not isinstance(parent, PhotoFrameCrossAssessment) or not isinstance(current_input, TemplateCrossInput)
            or parent.competition.status != CrossFitStatus.RESOLVED or parent.competition.best is None
            or parent.member_fits is None):
        return None
    previous_input = parent.cross_input
    members = tuple(field for field in fields(previous_input) if field.init)
    work.charge(len(members))
    for field in members:
        first, second = getattr(previous_input, field.name), getattr(current_input, field.name)
        equal = (exact_aspect_numeric_inputs(first, second, work)
                 if field.name == 'aperture_aspect_ratio_authority'
                 else exact_frozen_value_equal(first, second, work))
        if not equal:
            return None
    best = parent.competition.best
    work.charge(frame_cross_aperture_authority_work_bound(
        previous_input.aperture_aspect_ratio_authority,best,work),'materialization')
    previous_authority = resolved_cross_aperture_authority(previous_input.aperture_aspect_ratio_authority, best)
    if not exact_frozen_value_equal(previous_authority, parent.competition.aperture_aspect_ratio_authority, work):
        return None
    work.charge(frame_cross_aperture_authority_work_bound(
        current_input.aperture_aspect_ratio_authority,best,work),'materialization')
    authority = resolved_cross_aperture_authority(current_input.aperture_aspect_ratio_authority, best)
    if not exact_aspect_numeric_inputs(previous_authority, authority, work):
        return None
    # The complete original group/conditional/enclosing set stays intact.
    # Its canonical validator rechecks the retained native direction proofs;
    # the active member budget charges each such replay before it executes.
    work.charge(frame_cross_replay_work_bound(parent,work),'materialization')
    with member_numeric_work_scope(work):
        competition = replace(parent.competition, aperture_aspect_ratio_authority=authority)
        return PhotoFrameCrossAssessment(parent.registration, current_input, competition,
            parent.member_fits, parent.group_member_indices, parent.membership_coverage,
            parent.enclosing_member_indices)
