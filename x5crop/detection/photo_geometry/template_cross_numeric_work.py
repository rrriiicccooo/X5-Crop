"""Prepay the canonical constructors used by exact native Cross reuse."""

from .template_member_numeric_work import frozen_equality_work_bound


def _sort(n):
    return n*max(1,n.bit_length())


def _canonical_ids(n):
    return 3*n+_sort(n)


def _fit_key(fit):
    return fit.direct_pair,fit.bound_observation_ids,fit.measurement_scope_id,fit.boundary_use


def frame_cross_aperture_authority_work_bound(authority, best, work):
    """Reconcile/consume checks and the fresh aspect authority's ID ledger."""
    work.charge(1+len(best.direct_bindings))
    families=sum(len(binding.conditional_family_ids) for binding in best.direct_bindings)
    return 2+len(best.direct_bindings)+_canonical_ids(families)+2*len(authority.width_observation_ids)


def frame_cross_input_work_bound(parent, coarse_bindings, work):
    """Project frozen registered lines and validate one complete scoped input."""
    registration=parent.registration
    registered=registration.registered
    P=len(registered.top_bindings)+len(registered.bottom_bindings)
    C=len(coarse_bindings)
    work.charge(1+P+C)
    bindings=(*registered.top_bindings,*registered.bottom_bindings)
    B=P+C
    T=len(registration.scope.registered_trace_coordinates_px)
    R=len(registration.scope.domain.role_observation_ids)
    work.reserve_temporary_bytes(65536+64*(B+T))
    U=sum(len(binding.effective_trace_coordinates_px) for binding in bindings)
    # Projection/filter; coarse validation/partition; six binding ledgers;
    # registered trace set, canonical tuple, per-photo role/trace checks.
    structure=1+P+3*C+6*B+T+U+_canonical_ids(T)+B*(R+3)+4+1
    traces=frozen_equality_work_bound(registration.scope.registered_trace_coordinates_px,work)
    return structure+2*traces


def _membership_work_bound(parent, work):
    registration=parent.registration.registered
    receipt=registration.membership_receipt
    observations=registration.observations
    B=len(parent.cross_input.top_bindings)+len(parent.cross_input.bottom_bindings)
    work.charge(1+2*len(observations)+B+len(receipt.scopes))
    work.reserve_temporary_bytes(65536+512*(len(observations)+B+len(receipt.scopes)))
    bindings=(*parent.cross_input.top_bindings,*parent.cross_input.bottom_bindings)
    raw_sizes={item.observation_id:len(item.transition_ids) for item in observations}
    total_raw=sum(raw_sizes.values())
    work.charge(len(parent.membership_coverage))
    coverage_ids=sum(len(item.member_observation_ids)+len(item.member_transition_ids)
        +len(item.solver_observation_ids) for item in parent.membership_coverage)
    work.reserve_temporary_bytes(65536+512*(len(observations)+B+len(receipt.scopes))
        +64*(coverage_ids+total_raw))
    total=1+len(receipt.scopes)+len(observations)
    for binding in bindings:
        raw=raw_sizes.get(binding.observation_id,0)
        total+=2+_canonical_ids(raw)+raw
    for scope in receipt.scopes:
        work.charge(len(scope.maximal_member_groups))
        for members in scope.maximal_member_groups:
            work.charge(len(members))
            inputs=sum(raw_sizes[identity] for identity in members)
            union=min(total_raw,inputs)
            total+=(len(members)+inputs+union+_sort(union)+union+B+_sort(B)+1
                +_canonical_ids(len(members))+_canonical_ids(union)+_canonical_ids(B))
    return total


def frame_cross_replay_work_bound(parent, work):
    """Competition and Assessment validators, excluding metered directions.

    The full-value collision bound follows the canonical first-seen buckets.
    Explicit V traversals pay for forecasting before any constructor starts;
    all built-in equality bounds include both complete frozen value shapes.
    """
    cross=parent.competition
    G=len(cross.fit_groups)+len(cross.conditional_fit_groups)
    C=G+len(cross.enclosing_support_fits)
    work.charge(1+G+C+len(parent.member_fits))
    work.reserve_temporary_bytes(65536+512*(C+len(parent.member_fits)))
    groups=(*cross.fit_groups,*cross.conditional_fit_groups)
    occurrences=tuple(group.fit for group in groups)+cross.enclosing_support_fits
    sizes={}
    member_total=0
    for fit in parent.member_fits:
        size=frozen_equality_work_bound(fit,work)
        work.charge(1+len(fit.direct_bindings)+len(fit.bound_observation_ids))
        key=_fit_key(fit)
        sizes[key]=max(sizes.get(key,0),size)
        member_total+=size
    counts={}
    metadata=0
    for fit in occurrences:
        work.charge(1+len(fit.direct_bindings)+len(fit.bound_observation_ids))
        key=_fit_key(fit)
        counts[key]=counts.get(key,0)+1
        metadata+=1+5*len(fit.direct_bindings)+1+len(fit.direct_bindings)+len(fit.bound_observation_ids)
    work.charge(len(counts))
    collisions=sum(count*count*2*sizes[key] for key,count in counts.items())
    if cross.best is not None:
        work.charge(1+len(cross.best.direct_bindings)+len(cross.best.bound_observation_ids))
        key=_fit_key(cross.best)
        collisions+=counts[key]*2*sizes[key]
        metadata+=1+len(cross.best.direct_bindings)+len(cross.best.bound_observation_ids)
    # Expected/actual complete member, group, coverage and enclosing mapping.
    work.charge(1+len(parent.group_member_indices)+len(parent.enclosing_member_indices))
    coverage=frozen_equality_work_bound(parent.membership_coverage,work)
    mapping=3+sum(map(len,parent.group_member_indices))
    expected=1+(1+member_total)+mapping+coverage+(1+len(parent.enclosing_member_indices))
    scope=frozen_equality_work_bound(parent.registration.scope,work)
    # Competition support-ledger equality and all family/key metadata scans.
    work.charge(len(cross.enclosing_support_fits))
    support=frozen_equality_work_bound(tuple(fit.direct_bindings for fit in cross.enclosing_support_fits),work)
    family=0
    work.charge(len(cross.fit_groups))
    family_fits=tuple(group.fit for group in cross.fit_groups)
    family_fits+=(() if cross.best is None else (cross.best,))
    family_fits+=(() if cross.conditional_proposal is None else (cross.conditional_proposal,))
    work.charge(len(family_fits))
    for fit in family_fits:
        work.charge(len(fit.direct_bindings))
        n=sum(len(binding.conditional_family_ids) for binding in fit.direct_bindings)
        family+=1+len(fit.direct_bindings)+_canonical_ids(n)
    work.charge(len(groups))
    competition=(1+2*len(cross.support_pair_bindings)+2*len(groups)+2*support+family
        +sum(1+len(group.fit.bound_observation_ids) for group in groups)
        +(0 if cross.best is None else len(cross.best.direct_bindings)))
    return (_membership_work_bound(parent,work)+2*scope+collisions+metadata
        +len(occurrences)+1+2*expected+competition)


def frame_cross_collection_work_bound(parent, work):
    """Prepay all registration-ledger, checkpoint and complete batch checks."""
    registrations=parent.registrations
    F=len(registrations)
    work.charge(1+4*F)
    scopes=sum(len(item.registered.membership_receipt.scopes) for item in registrations)
    bindings=sum(len(item.registered.top_bindings)+len(item.registered.bottom_bindings)
                 for item in registrations)
    raw=tuple(len(item.original_transition_ids) for item in registrations)
    work.charge(F)
    work.reserve_temporary_bytes(65536+512*F+128*sum(raw))
    ownership=scope_equality=registration_equality=0
    for item in registrations:
        scope=item.scope
        domain=scope.domain
        ownership+=2*frozen_equality_work_bound((domain.source_extent,domain.width_axis,domain.direction,
            domain.role_observation_ids,domain.phase_anchor_observation_ids,domain.integer_slot_offset,
            scope.original_top_query,scope.original_bottom_query),work)
        scope_equality+=2*frozen_equality_work_bound(scope,work)
        registration_equality+=2*frozen_equality_work_bound(item,work)
    work.charge(F+2*F*(F-1)//2+2*F)
    intersections=sum(min(left,right) for index,left in enumerate(raw) for right in raw[index+1:])
    # Types/ordinals/unique scopes, complete query ownership and interiors;
    # membership prefix accounting, raw disjointness, memory prefix sums;
    # tracking, both role counts and projected solver observations.
    ledger=(1+5*F+ownership+scope_equality+scopes+sum(raw)+intersections+F*(F-1)//2
        +6*F+F*(F+1)//2+scopes+3*F+bindings+512*F)
    checkpoint=parent.registration_checkpoint
    if checkpoint is not None:
        ledger+=(1 if checkpoint.resolved_grid_domain_completion else ledger+F)
    # Collection repeats role/observation/membership counts, chronological
    # allowance checks and all three final complete-member traversals.
    collection=(1+2*F+bindings+scopes+F+registration_equality+3*F+512*F
        +sum(len(item.member_fits) for item in parent.assessments))
    if checkpoint is not None:
        collection+=10+scopes+F
    return ledger+collection
