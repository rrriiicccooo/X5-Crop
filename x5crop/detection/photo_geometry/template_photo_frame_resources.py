"""Native membership admission after the original measured atoms freeze."""

from dataclasses import dataclass
from enum import Enum

from .model import BoundaryRole, MINIMUM_INDEPENDENT_SUPPORT_REGIONS
from .template_family_membership import (
    MAXIMUM_MEMBERSHIP_VISITS, MembershipAnchorPolicy, NativeMembershipFitPrefix,
    _ALTERNATIVE_ANCHOR_CACHE_BYTES, _identity_memory_plan, membership_scratch_forecast,
)
from .template_registration import RegisteredCrossEvidence, cross_membership_parents


class PhotoFrameMembershipResourceFailure(str, Enum):
    MEMORY = 'memory_bound_exceeded'
    SOURCE_VALUE = 'source_value_bound_exceeded'


def _subset_count_bound(variable_count, visit_budget):
    leaves=visit_budget+1
    return min(leaves,1<<variable_count) if variable_count<leaves.bit_length() else leaves


def photo_frame_membership_resource_bounds(registered, raw_count, trace_count, visit_budget,
                                           *, native_fit_prefix=None):
    """Price every actual parent, including legacy fixed-anchor scopes.

    The full native raw and trace counts bound either role's input mappings.
    Original atoms and immutable identity strings are borrowed. These are
    conservative plans, never output qualifications or completed-work counts.
    """
    if (not isinstance(registered,RegisteredCrossEvidence)
            or type(raw_count) is not int or raw_count<0
            or type(trace_count) is not int or trace_count<0
            or type(visit_budget) is not int or not 0<=visit_budget<=MAXIMUM_MEMBERSHIP_VISITS
            or native_fit_prefix is not None and not isinstance(native_fit_prefix,NativeMembershipFitPrefix)):
        raise ValueError('native membership forecast requires its frozen original inputs')
    receipt=registered.membership_receipt
    original=None if receipt is None else frozenset(receipt.original_observation_ids)
    observations={item.observation_id:item for item in registered.observations
                  if original is None or item.observation_id in original}
    parents=cross_membership_parents(registered.family_resolutions,registered.anchor_competitions)
    scratch=scope_headers=atom_total=largest=scope_input_work=0
    group_caps=[];group_sizes=[];group_work=[]
    role_group_caps={BoundaryRole.TOP:0,BoundaryRole.BOTTOM:0}
    group_sort=max(1,(visit_budget+len(parents)).bit_length())
    parent_sort=max(1,len(parents).bit_length())
    for _identity,parent,policy in parents:
        atoms=tuple(observations[identity] for identity in parent.member_observation_ids)
        count=len(atoms)
        anchors=sum(item.independent_support_region_count>=MINIMUM_INDEPENDENT_SUPPORT_REGIONS for item in atoms)
        raw=len(parent.member_transition_ids)
        references=sum(len(group) for group in parent.member_transition_groups)
        plan=_identity_memory_plan(count,anchors,raw_count,references,raw,trace_count,
                                   visit_budget,0,anchor_policy=policy)
        scratch=max(scratch,membership_scratch_forecast(plan,count,trace_count,visit_budget))
        scope_headers+=8192+(_ALTERNATIVE_ANCHOR_CACHE_BYTES
                            if policy==MembershipAnchorPolicy.ALTERNATIVES else 0)
        atom_total+=count;largest=max(largest,count)
        variables=count if policy==MembershipAnchorPolicy.ALTERNATIVES else count-anchors
        groups=0 if not anchors else _subset_count_bound(variables,visit_budget)
        raw_sort=max(1,raw.bit_length())
        # Fixed-all families retain their existing conservative raw/numeric
        # accounting. Alternative families borrow canonical raw groups and
        # share the original numerical cache; no global accounting changes.
        family_size=(8192+384*count+128*raw if policy==MembershipAnchorPolicy.ALTERNATIVES
                     else 8192+384*count+256*raw+64*references)
        group_caps.append(groups);group_sizes.append(family_size)
        role_group_caps[parent.role]+=groups
        group_work.append(32*(references+raw*raw_sort+count*group_sort+count+parent_sort+1)
                          +8*references*raw_sort)
        scope_input_work+=(128*(count+1)*(raw_count+trace_count+count+1)
                           *max(1,(raw_count+trace_count+count+1).bit_length())+64*references)
    groups=min(visit_budget+len(parents),sum(group_caps)) if parents else 0
    family_bytes=min(sum(count*size for count,size in zip(group_caps,group_sizes)),
                     groups*max(group_sizes,default=0))
    metadata=scope_input_work+min(sum(count*work for count,work in zip(group_caps,group_work)),
                                  groups*max(group_work,default=0))
    scope_bytes=(scratch+scope_headers+16*atom_total+groups*(96+8*largest)) if parents else 0
    borrowed_body=0
    if native_fit_prefix is not None:
        extra_units=0
        for role,runs in ((BoundaryRole.TOP,registered.registered_top_run_count),
                          (BoundaryRole.BOTTOM,registered.registered_bottom_run_count)):
            original_families={family.member_transition_ids for family in registered.family_resolutions
                               if family.role==role and not family.membership_parent_ids}
            native_fits=sum(fit.role==role for fit in registered.native_path_fits)
            local_spare=max(0,2*runs-len(original_families)-native_fits)
            extra_units+=min(native_fit_prefix.fit_credit(role),
                             max(0,role_group_caps[role]-local_spare))
        extra_units=min(groups,extra_units)
        # The original 3R reservation still owns the local fit bodies. Credit
        # can create additional observation/binding pairs: reserve their own
        # headers, full raw/trace intervals, <=2P+4 physical vertices and fit
        # scratch before any fit. Family/provenance fan-out is paid above;
        # coherent role proofs keep their separate later reservation.
        runs=registered.registered_top_run_count+registered.registered_bottom_run_count
        borrowed_body=extra_units*(65536+4096*(raw_count+trace_count)+512*runs
                                   +32*len(native_fit_prefix.scope_id))
    return scope_bytes,family_bytes,borrowed_body,metadata


@dataclass(frozen=True)
class PhotoFrameMembershipAdmission:
    scope_id: str
    initial_visit_budget: int
    initial_retained_scope_prefix_bytes: int
    scope_storage_byte_bound: int
    family_storage_byte_bound: int
    borrowed_fit_storage_byte_bound: int
    metadata_visit_bound: int
    available_temporary_bytes: int
    available_metadata_visits: int
    native_fit_prefix: NativeMembershipFitPrefix | None = None

    def __post_init__(self):
        if (not isinstance(self.scope_id,str) or not self.scope_id
                or any(type(value) is not int or value<0 for value in (
                    self.initial_visit_budget,self.initial_retained_scope_prefix_bytes,
                    self.scope_storage_byte_bound,self.family_storage_byte_bound,
                    self.borrowed_fit_storage_byte_bound,
                    self.metadata_visit_bound,self.available_temporary_bytes,self.available_metadata_visits))
                or self.initial_visit_budget>MAXIMUM_MEMBERSHIP_VISITS
                or self.native_fit_prefix is not None and (
                    not isinstance(self.native_fit_prefix,NativeMembershipFitPrefix)
                    or self.native_fit_prefix.scope_id!=self.scope_id)):
            raise ValueError('native membership admission lost its original shared allowance')

    @property
    def retained_byte_bound(self):
        return self.scope_storage_byte_bound+self.family_storage_byte_bound+self.borrowed_fit_storage_byte_bound

    @property
    def temporary_byte_bound(self):
        return (2*self.retained_byte_bound
                +(self.initial_retained_scope_prefix_bytes if self.scope_storage_byte_bound else 0))

    @property
    def failure_kind(self):
        if self.temporary_byte_bound>self.available_temporary_bytes:
            return PhotoFrameMembershipResourceFailure.MEMORY
        if self.metadata_visit_bound>self.available_metadata_visits:
            return PhotoFrameMembershipResourceFailure.SOURCE_VALUE
        return None

    @property
    def admitted(self):
        return self.failure_kind is None

    def validate_registration(self, registered, raw_count, trace_count):
        expected=photo_frame_membership_resource_bounds(
            registered,raw_count,trace_count,self.initial_visit_budget,native_fit_prefix=self.native_fit_prefix)
        if expected!=(self.scope_storage_byte_bound,self.family_storage_byte_bound,
                      self.borrowed_fit_storage_byte_bound,self.metadata_visit_bound):
            raise ValueError('native membership admission changed its frozen whole-parent forecast')
        receipt=registered.membership_receipt
        if self.admitted:
            if (receipt is None or receipt.initial_visit_budget!=self.initial_visit_budget
                    or receipt.initial_retained_scope_prefix_bytes!=self.initial_retained_scope_prefix_bytes
                    or receipt.native_fit_prefix!=self.native_fit_prefix):
                raise ValueError('admitted native membership lost its exact search allowance')
        elif receipt is not None or registered.coherent_role_work is not None:
            raise ValueError('refused native membership emitted a search or role-proof prefix')
