"""Strict report-boundary replay for coherent Cross role witnesses.

The production owner creates this witness from the complete pre-membership
Cross registration. Report consumers must therefore replay that same batch;
the serialized positive count is never sufficient evidence.
"""

from __future__ import annotations

from dataclasses import replace

from x5crop.detection.photo_geometry.coherent_cross_roles import (
    CoherentCrossRoleWork,
    project_coherent_cross_roles,
)
from x5crop.detection.photo_geometry.model import BoundaryRole, QueryPurpose
from x5crop.detection.photo_geometry.template_cross_model import CrossRoleBinding


def _original_cross_batch(observations, bindings, work, membership=None):
    """Return the exact pre-membership batch from the complete base ledger."""

    if not isinstance(work, CoherentCrossRoleWork):
        raise ValueError("coherent Cross work is not typed")
    observations = tuple(observations)
    bindings = tuple(bindings)
    observation_by_id = {item.observation_id: item for item in observations}
    if len(observation_by_id) != len(observations):
        raise ValueError("coherent Cross observations repeat an identity")
    work_ids = tuple(work.input_observation_ids)
    if len(set(work_ids)) != len(work_ids):
        raise ValueError("coherent Cross work repeats an original observation")
    binding_by_id = {item.observation_id: item for item in bindings}
    if len(binding_by_id) != len(bindings):
        raise ValueError("coherent Cross bindings repeat an identity")

    # The base registration is retained after membership and can therefore
    # contain derived members.  Membership's original ID ledger is the
    # independent complete-set anchor; the coherent work receipt is checked
    # against it, never used as an arbitrary favorable subset.
    if membership is not None:
        original_ids = tuple(membership.original_observation_ids)
        if len(set(original_ids)) != len(original_ids):
            raise ValueError("Cross membership repeats an original observation")
        if work.planning_complete and set(work_ids) != set(original_ids):
            raise ValueError("coherent Cross work changed its membership original set")
        if not work.planning_complete and work_ids:
            raise ValueError("bounded coherent Cross work retained a partial input prefix")
    else:
        original_ids = tuple(item.observation_id for item in observations)
        if work.planning_complete and set(work_ids) != set(original_ids):
            raise ValueError("coherent Cross work changed its complete base set")
        if not work.planning_complete and work_ids:
            raise ValueError("bounded coherent Cross work retained a partial input prefix")
    original_id_set = set(original_ids)
    if not original_id_set.issubset(observation_by_id):
        raise ValueError("coherent Cross membership omitted an original observation")
    filtered_observations = tuple(
        item for item in observations if item.observation_id in original_id_set
    )
    filtered_bindings = tuple(
        item for item in bindings if item.observation_id in original_id_set
    )
    if (
        set(item.observation_id for item in filtered_observations) != original_id_set
        or set(item.observation_id for item in filtered_bindings) != original_id_set
    ):
        raise ValueError("coherent Cross base omitted an original observation or binding")

    # A complete successful work receipt records observation order, while the
    # registration tuple is conventionally grouped TOP then BOTTOM.  Keep
    # those two orders intact for replay; only the identity sets are compared.
    if work.planning_complete:
        if work_ids != tuple(item.observation_id for item in filtered_observations):
            raise ValueError("coherent Cross work changed original observation order")
    elif work.bound_exceeded and not work_ids:
        # Planning-bound receipts deliberately retain no input prefix.  The
        # report still has to replay the complete registered batch rather than
        # accepting an empty/favorable subset.
        pass
    else:
        raise ValueError("coherent Cross work omitted its complete original batch")
    original_observations = filtered_observations
    original_bindings = filtered_bindings
    if any(not isinstance(item, CrossRoleBinding) for item in original_bindings):
        raise ValueError("coherent Cross original bindings are not typed")
    if any(item.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
           for item in original_bindings + original_observations):
        raise ValueError("coherent Cross original batch contains an invalid role")
    for original_binding in original_bindings:
        original_observation = observation_by_id.get(original_binding.observation_id)
        if original_observation is None or original_observation.role != original_binding.role:
            raise ValueError("coherent Cross original role changed between observation and binding")
    return original_observations, original_bindings


def validate_coherent_cross_registration(
    *,
    observations,
    bindings,
    measurements,
    work,
    membership=None,
    base_work=None,
):
    """Replay one complete original Cross projection and compare every field.

    ``observations`` and ``bindings`` must already be the complete original
    registration (not a favorable subset). Later coarse/native/local or
    conditional bindings are intentionally rejected by the exact batch check.
    The returned pair is the independently projected binding tuple and work;
    callers may use it to continue their existing replay.
    """

    if work is None:
        if base_work is not None:
            raise ValueError("base Cross has coherent work but lane work does not")
        if any(item.coherent_role_support is not None for item in bindings):
            raise ValueError("Cross binding carries coherent proof without coherent work")
        return None, None
    if not isinstance(work, CoherentCrossRoleWork):
        raise ValueError("Cross registration work is not typed")
    if base_work is not None and work != base_work:
        raise ValueError("measurement and base Cross coherent work disagree")

    measurements = tuple(measurements)
    if len(measurements) != 2:
        raise ValueError("coherent Cross replay requires exactly two measurements")
    purposes = tuple(item.query.purpose for item in measurements)
    if purposes != (QueryPurpose.TOP_CORRIDOR, QueryPurpose.BOTTOM_CORRIDOR):
        raise ValueError("coherent Cross replay lost its TOP/BOTTOM query order")
    query_ids = tuple(item.query.query_id for item in measurements)
    if len(set(query_ids)) != 2 or query_ids != work.query_ids:
        raise ValueError("coherent Cross work changed its original query identities")
    for measurement in measurements:
        if any(point.query_id != measurement.query.query_id
               for point in measurement.transitions):
            raise ValueError("coherent Cross measurement borrowed a transition query")
        transition_ids = tuple(point.transition_id for point in measurement.transitions)
        if len(set(transition_ids)) != len(transition_ids):
            raise ValueError("coherent Cross measurement repeats a transition identity")

    original_observations, original_bindings = _original_cross_batch(
        tuple(observations), tuple(bindings), work, membership
    )
    original_id_set = {
        item.observation_id for item in original_observations
    }
    if any(item.coherent_role_support is not None
           and item.observation_id not in original_id_set
           for item in bindings):
        raise ValueError("coherent Cross proof was attached to a derived binding")
    if membership is not None and work.planning_complete:
        if set(work.input_observation_ids) != set(membership.original_observation_ids):
            raise ValueError("coherent Cross work is not bound to the complete membership ledger")

    # Existing serialized witnesses are never passed into the projector. This
    # makes an altered positive or negative field observable in the comparison.
    stripped = tuple(replace(item, coherent_role_support=None)
                     for item in original_bindings)
    projected, replayed_work = project_coherent_cross_roles(
        original_observations,
        stripped,
        measurements,
        maximum_value_visits=work.maximum_value_visits,
        maximum_temporary_bytes=work.maximum_temporary_bytes,
        persistent_input_bytes=work.persistent_input_bytes,
    )
    if replayed_work != work:
        raise ValueError("coherent Cross work is not reproducible from complete originals")
    projected_by_id = {item.observation_id: item for item in projected}
    actual_by_id = {item.observation_id: item for item in original_bindings}
    if set(projected_by_id) != set(actual_by_id):
        raise ValueError("coherent Cross projection changed its original binding set")
    for identity, actual in actual_by_id.items():
        expected = projected_by_id[identity]
        if expected.coherent_role_support != actual.coherent_role_support:
            raise ValueError("coherent Cross proof changed its original positive or negative witness")
    return projected, replayed_work
