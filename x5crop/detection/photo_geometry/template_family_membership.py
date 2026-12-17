"""Bounded, whole-atom interpretations of unresolved Cross families."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, fields
from enum import Enum
import math

from ...domain import FiniteInterval, ObservationId
from .model import BoundaryRole, PHOTO_BOUNDARY_MEASUREMENT_SPEC
from .robust_line_fit import (
    LINE_PREFIX_CACHE_MAXIMUM_ENTRIES, LINE_PREFIX_RAW_INTERVALS, LinePrefixPreparation,
    line_prefix_cache_bound, line_prefix_capacities, physical_line_region,
)
from .template_measurement_plan_model import (
    MAX_CROSS_REGISTERED_RUNS_PER_ROLE,
    MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES,
)


MAXIMUM_MEMBERSHIP_VISITS = 4096
_IDENTITY_WORD_BITS = 30
_ALTERNATIVE_ANCHOR_CACHE_BYTES = 64


class MembershipAnchorPolicy(str, Enum):
    FIXED_ALL = "fixed_all"
    ALTERNATIVES = "alternatives"


def _cache_temporary_bytes(atom_count: int, entry_count: int) -> int:
    return 256 + entry_count * (192 + 8 * ((atom_count + 29) // 30))


def _maximal_working_bytes(atom_count: int, group_count_bound: int) -> int:
    # Original list, sorting list, immutable output tuple and validation set
    # may coexist. Identity strings are borrowed; group tuples are new.
    return 256 + group_count_bound * (256 + 8 * atom_count) if group_count_bound else 0


def _line_prefix_capacity(trace_count, visit_budget):
    if trace_count < LINE_PREFIX_RAW_INTERVALS or visit_budget < 2:
        return 0
    return min(LINE_PREFIX_CACHE_MAXIMUM_ENTRIES, visit_budget)


def _identity_memory_plan(
    atom_count: int, anchor_count: int, transition_count: int, atom_input_count: int,
    raw_count: int, trace_count: int, visit_budget: int, retained_scope_prefix_bytes: int,
    *, anchor_policy: MembershipAnchorPolicy = MembershipAnchorPolicy.FIXED_ALL,
) -> tuple[int, int, int, int, int, int, int]:
    """Conservative working bytes for inputs, DFS, oracle and optional index.

    Input identities/measurements are borrowed. The new dict/set/list slots,
    frozensets and one-limb Python integers are included here. Each 30-bit
    word reserves 40 bytes (a list slot and a Python integer); the original
    A-bit memo keeps its separate, unchanged bound. anchor_count always counts
    the independent candidates; only FIXED_ALL packs them into a fixed base.
    """
    if not isinstance(anchor_policy, MembershipAnchorPolicy):
        raise ValueError("membership anchor policy is invalid")
    fixed_anchor_count = anchor_count if anchor_policy == MembershipAnchorPolicy.FIXED_ALL else 0
    inputs = (8192 + 128 * transition_count + 256 * atom_count
              + 64 * atom_input_count + 64 * (raw_count + trace_count))
    if anchor_policy == MembershipAnchorPolicy.ALTERNATIVES:
        # Extra allowance for the immutable alternative result bit and its
        # candidate-anchor validation set. The fixed-all plan stays unchanged.
        inputs += 512 + 128 * anchor_count
    if not anchor_count:
        return inputs, 0, 0, 0, 0, 0, retained_scope_prefix_bytes + inputs
    # At depth <= A, each suspended search frame retains at most six A-long
    # tuple/list sequences (48 A bytes of references), plus masks, generator
    # state, local scalars and frame overhead. Reserve 64 A^2 + 4096 A.
    search = 64 * atom_count ** 2 + 4096 * atom_count
    # A full raw union retains <= T identities. A non-conflicting physical
    # call has <= S intervals and <= 2S+4 vertices per polygon. Include the
    # selected/inputs containers, new FiniteInterval objects and floats, and
    # old vertices + new list + return tuple coexisting during each clip.
    oracle = 8192 + 128 * raw_count + 1024 * trace_count + 64 * atom_count
    base_working = inputs + search + oracle
    # A complete binary search has <= B+1 <= V+1 leaves. No output prefix
    # can require more temporary group storage before success/exhaustion.
    maximal = _maximal_working_bytes(atom_count, visit_budget + 1)
    words = ((raw_count + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS
             + (trace_count + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS)
    retained = 256 + (atom_count - fixed_anchor_count + 1) * (256 + 40 * words)
    # Raw -> four one-limb positions/bits, plus exact trace -> position/bit.
    # These construction dicts are cleared before any oracle or memo entry.
    build = 512 + 384 * raw_count + 256 * trace_count
    # Include old/new one-limb values during |= and coexisting A-bit mask,
    # negation, selected-bit and XOR scalars, beyond the two scratch lists.
    check = 512 + 40 * words + 32 * ((atom_count + 29) // 30)
    peak = (retained_scope_prefix_bytes + base_working + maximal + retained
            + max(build, check + _cache_temporary_bytes(atom_count, visit_budget)))
    prefix = line_prefix_cache_bound(_line_prefix_capacity(trace_count, visit_budget))
    if peak + prefix > MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES:
        prefix = 0
    return base_working, maximal, retained, build, check, prefix, peak + prefix


def membership_scratch_forecast(plan, atom_count, trace_count, visit_budget):
    # The forecast may have more input traces and less headroom than a later
    # actual scope. Include the maximum optional prefix reservation either way.
    prefix = line_prefix_cache_bound(_line_prefix_capacity(trace_count, visit_budget))
    return sum(plan[:-2]) + prefix + _cache_temporary_bytes(atom_count, visit_budget)


class MembershipState(str, Enum):
    COMPLETE = "complete"
    NO_INDEPENDENT_ANCHOR = "no_independent_anchor"
    SEARCH_BOUND_EXCEEDED = "search_bound_exceeded"
    FIT_BOUND_EXCEEDED = "fit_bound_exceeded"


class MembershipIdentityPrecheckState(str, Enum):
    ENABLED = "enabled"
    NO_INDEPENDENT_ANCHOR = "no_independent_anchor"
    MEMORY_ALLOWANCE_EXCEEDED = "memory_allowance_exceeded"


@dataclass(frozen=True)
class MembershipIdentityPlan:
    state: MembershipIdentityPrecheckState
    input_transition_count: int
    atom_transition_input_count: int
    atom_transition_unique_count: int
    trace_identity_count: int
    visit_budget: int
    retained_scope_prefix_bytes: int
    base_working_temporary_bytes: int
    maximal_planned_working_bytes: int
    index_planned_retained_bytes: int
    index_planned_build_temporary_bytes: int
    precheck_planned_temporary_bytes: int
    polygon_prefix_cache_byte_bound: int
    planned_peak_temporary_bytes: int

    def __post_init__(self) -> None:
        if (not isinstance(self.state, MembershipIdentityPrecheckState)
                or any(type(getattr(self, field.name)) is not int or getattr(self, field.name) < 0
                       for field in fields(self) if field.name != 'state')
                or self.visit_budget > MAXIMUM_MEMBERSHIP_VISITS):
            raise ValueError("membership identity plan is invalid")


@dataclass(frozen=True)
class MembershipAtom:
    observation_id: ObservationId
    transition_ids: tuple[ObservationId, ...]
    independent_support_region_count: int


@dataclass(frozen=True)
class MembershipTransition:
    transition_id: ObservationId
    trace_coordinate_px: float
    physical_position_interval_px: FiniteInterval


@dataclass(frozen=True)
class MembershipWork:
    input_transition_visit_count: int = 0
    input_atom_visit_count: int = 0
    input_raw_visit_count: int = 0
    identity_index_raw_visit_count: int = 0
    identity_index_atom_visit_count: int = 0
    identity_index_raw_input_count: int = 0
    identity_index_bit_build_count: int = 0
    identity_index_zero_word_count: int = 0
    identity_index_word_update_count: int = 0
    identity_precheck_count: int = 0
    identity_precheck_atom_visit_count: int = 0
    identity_precheck_copy_word_count: int = 0
    identity_precheck_or_word_count: int = 0
    identity_precheck_popcount_word_count: int = 0
    identity_word_access_count: int = 0
    identity_precheck_mask_limb_span_count: int = 0
    identity_precheck_mask_control_logical_limb_bound: int = 0
    identity_logical_limb_access_bound: int = 0
    identity_precheck_pass_without_actual_count: int = 0
    initial_identity_reject_count: int = 0
    branch_identity_reject_count: int = 0
    maximality_identity_reject_count: int = 0
    visited_count: int = 0
    anchor_check_count: int = 0
    initial_filter_count: int = 0
    branch_filter_count: int = 0
    search_node_count: int = 0
    search_branch_count: int = 0
    search_maximum_depth: int = 0
    union_lookahead_count: int = 0
    union_lookahead_reuse_count: int = 0
    raw_union_atom_visit_count: int = 0
    raw_union_input_count: int = 0
    raw_identity_check_count: int = 0
    trace_conflict_count: int = 0
    physical_region_count: int = 0
    raw_interval_count: int = 0
    polygon_prefix_lookup_count: int = 0
    polygon_prefix_reuse_count: int = 0
    polygon_prefix_cache_entry_count: int = 0
    polygon_extension_lookup_count: int = 0
    polygon_extension_reuse_count: int = 0
    polygon_extension_cache_entry_count: int = 0
    polygon_clip_count: int = 0
    polygon_vertex_evaluation_count: int = 0
    empty_region_count: int = 0
    feasible_set_count: int = 0
    maximality_variable_visit_count: int = 0
    maximality_extension_check_count: int = 0
    feasibility_lookup_count: int = 0
    cached_feasible_reuse_count: int = 0
    cached_infeasible_reuse_count: int = 0
    initial_filter_reuse_count: int = 0
    branch_filter_reuse_count: int = 0
    maximality_extension_reuse_count: int = 0
    cache_peak_entry_count: int = 0

    @property
    def identity_reject_count(self) -> int:
        return (self.initial_identity_reject_count + self.branch_identity_reject_count
                + self.maximality_identity_reject_count)

    def __post_init__(self) -> None:
        if any(type(getattr(self, field.name)) is not int or getattr(self, field.name) < 0
               for field in fields(self)):
            raise ValueError("membership work must contain nonnegative actual counts")
        if (
            self.visited_count != self.trace_conflict_count + self.physical_region_count
            or self.visited_count != (
                self.anchor_check_count + self.initial_filter_count + self.branch_filter_count
                + self.union_lookahead_count + self.maximality_extension_check_count
            )
            or self.physical_region_count != self.empty_region_count + self.feasible_set_count
            or self.anchor_check_count > 1
            or not (self.union_lookahead_count + self.union_lookahead_reuse_count
                    <= self.search_node_count
                    <= self.union_lookahead_count + self.union_lookahead_reuse_count + 1)
            or self.search_branch_count > self.union_lookahead_count
            or (self.search_node_count and self.search_node_count > 2 * self.search_branch_count + 1)
            or (self.search_node_count == 0) != (self.search_maximum_depth == 0)
            or self.search_maximum_depth > self.search_node_count
            or self.maximality_extension_check_count + self.maximality_extension_reuse_count
            + self.maximality_identity_reject_count
            > self.maximality_variable_visit_count
            or self.maximality_variable_visit_count > (
                self.maximality_extension_check_count
                + self.maximality_extension_reuse_count + self.maximality_identity_reject_count + 1
            )
            or self.feasibility_lookup_count < (
                self.visited_count + self.cached_feasible_reuse_count
                + self.cached_infeasible_reuse_count + self.identity_reject_count
            )
            or self.feasibility_lookup_count > (
                self.visited_count + self.cached_feasible_reuse_count
                + self.cached_infeasible_reuse_count + self.identity_reject_count + 1
            )
            or self.cached_feasible_reuse_count + self.cached_infeasible_reuse_count
            != (
                self.initial_filter_reuse_count + self.branch_filter_reuse_count
                + self.maximality_extension_reuse_count
            )
            or self.cache_peak_entry_count > self.visited_count
            or self.cache_peak_entry_count > MAXIMUM_MEMBERSHIP_VISITS
            or (self.cache_peak_entry_count == 0) != (self.visited_count == 0)
            or self.polygon_clip_count > 2 * self.raw_interval_count
            or not (self.polygon_prefix_reuse_count + self.polygon_prefix_cache_entry_count
                    <= self.polygon_prefix_lookup_count <= self.physical_region_count)
            or not (self.polygon_extension_reuse_count + self.polygon_extension_cache_entry_count
                    <= self.polygon_extension_lookup_count <= self.polygon_prefix_reuse_count)
            or (self.polygon_prefix_lookup_count + self.polygon_extension_lookup_count)
            * LINE_PREFIX_RAW_INTERVALS > self.raw_interval_count
            or self.identity_precheck_pass_without_actual_count > 1
            or self.identity_reject_count > self.identity_precheck_count
            or self.identity_word_access_count != (
                2 * self.identity_index_bit_build_count + self.identity_index_zero_word_count
                + 3 * self.identity_index_word_update_count
                + 2 * self.identity_precheck_copy_word_count
                + 3 * self.identity_precheck_or_word_count
                + self.identity_precheck_popcount_word_count)
            or self.identity_precheck_mask_control_logical_limb_bound != 32 * (
                self.identity_precheck_mask_limb_span_count + self.identity_precheck_atom_visit_count)
            or self.identity_logical_limb_access_bound != (
                self.identity_word_access_count + self.identity_precheck_mask_control_logical_limb_bound)
        ):
            raise ValueError("membership search lost its work ledger")


@dataclass(frozen=True)
class MembershipScope:
    parent_family_id: str
    role: BoundaryRole
    state: MembershipState
    anchor_observation_ids: tuple[ObservationId, ...]
    atom_count: int
    raw_transition_count: int
    query_trace_count: int
    identity_plan: MembershipIdentityPlan
    maximal_member_groups: tuple[tuple[ObservationId, ...], ...]
    work: MembershipWork
    anchor_policy: MembershipAnchorPolicy = MembershipAnchorPolicy.FIXED_ALL
    _only_anchored_groups = False

    @property
    def has_only_anchored_maximal_groups(self) -> bool:
        """Whether a nonempty complete result retains an anchor in every group.

        This is a raw-ledger fact, not a grouping, role or output authority.
        Unanchored alternative groups remain in the ledger when it is false.
        """
        if self.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES:
            return self._only_anchored_groups
        # The fixed-all constructor already requires every group to include
        # every mandatory anchor. No repeated parent traversal is needed.
        return (self.state == MembershipState.COMPLETE and bool(self.maximal_member_groups)
                and bool(self.anchor_observation_ids))

    @property
    def cache_temporary_bytes(self) -> int:
        """Membership working scratch and memo bound for the source memory owner.

        Includes the base input mappings, suspended DFS and physical oracle;
        prior returned receipts and current maximal-list/sort/validation
        storage are included. Later registration plans/fits are outside it.
        """
        plan = self.identity_plan
        memo = (_cache_temporary_bytes(self.atom_count, self.work.cache_peak_entry_count)
                if self.work.feasibility_lookup_count else 0)
        base = (plan.retained_scope_prefix_bytes + plan.base_working_temporary_bytes
                + plan.polygon_prefix_cache_byte_bound
                + _maximal_working_bytes(self.atom_count, self.work.search_branch_count + 1
                                         if self.work.search_node_count else 0))
        if plan.state != MembershipIdentityPrecheckState.ENABLED:
            return base + memo
        return (base + plan.index_planned_retained_bytes
                + max(plan.index_planned_build_temporary_bytes,
                      plan.precheck_planned_temporary_bytes + memo))

    @property
    def retained_bytes(self) -> int:
        """Returned scope/plan/work/group storage, with input identities borrowed."""
        return (8192 + 16 * self.atom_count
                + (_ALTERNATIVE_ANCHOR_CACHE_BYTES
                   if self.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES else 0)
                + sum(96 + 8 * len(group) for group in self.maximal_member_groups))

    def __post_init__(self) -> None:
        if not isinstance(self.anchor_policy, MembershipAnchorPolicy):
            raise ValueError("membership anchor policy is invalid")
        plan = self.identity_plan
        short_slots, long_slots = line_prefix_capacities(
            _line_prefix_capacity(plan.trace_identity_count, plan.visit_budget)
            if plan.polygon_prefix_cache_byte_bound else 0)
        fixed_anchor_count = (len(self.anchor_observation_ids)
                              if self.anchor_policy == MembershipAnchorPolicy.FIXED_ALL else 0)
        variable_count = self.atom_count - fixed_anchor_count
        expected_memory = _identity_memory_plan(
            self.atom_count, len(self.anchor_observation_ids), plan.input_transition_count,
            plan.atom_transition_input_count, self.raw_transition_count,
            plan.trace_identity_count, plan.visit_budget, plan.retained_scope_prefix_bytes,
            anchor_policy=self.anchor_policy)
        has_anchor = bool(self.anchor_observation_ids)
        enabled = plan.state == MembershipIdentityPrecheckState.ENABLED
        candidate_anchors = frozenset(self.anchor_observation_ids)
        only_anchored = self.state == MembershipState.COMPLETE and bool(self.maximal_member_groups)

        def valid_group(group):
            nonlocal only_anchored
            members = set(group)
            if self.anchor_policy == MembershipAnchorPolicy.FIXED_ALL:
                anchored = bool(candidate_anchors) and candidate_anchors.issubset(members)
            else:
                anchored = not candidate_anchors.isdisjoint(members)
            only_anchored = only_anchored and anchored
            return (bool(group) and tuple(sorted(members, key=str)) == group
                    and len(group) <= self.atom_count
                    and (self.anchor_policy != MembershipAnchorPolicy.FIXED_ALL or anchored))
        words = ((self.raw_transition_count + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS
                 + (plan.trace_identity_count + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS)
        index_fields = (
            'identity_index_raw_visit_count', 'identity_index_atom_visit_count',
            'identity_index_raw_input_count', 'identity_index_bit_build_count',
            'identity_index_zero_word_count', 'identity_index_word_update_count',
            'identity_precheck_count', 'identity_precheck_atom_visit_count',
            'identity_precheck_copy_word_count', 'identity_precheck_or_word_count',
            'identity_precheck_popcount_word_count', 'identity_precheck_pass_without_actual_count',
            'identity_word_access_count',
            'identity_precheck_mask_limb_span_count',
            'identity_precheck_mask_control_logical_limb_bound', 'identity_logical_limb_access_bound',
            'initial_identity_reject_count', 'branch_identity_reject_count',
            'maximality_identity_reject_count',
        )
        if (
            not self.parent_family_id or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM)
            or self.state not in (MembershipState.COMPLETE, MembershipState.NO_INDEPENDENT_ANCHOR,
                                  MembershipState.SEARCH_BOUND_EXCEEDED)
            or min(self.atom_count, self.raw_transition_count, self.query_trace_count) < 0
            or tuple(sorted(set(self.anchor_observation_ids), key=str)) != self.anchor_observation_ids
            or len(self.anchor_observation_ids) > self.atom_count
            or (self.state == MembershipState.NO_INDEPENDENT_ANCHOR) != (not self.anchor_observation_ids)
            or (self.state != MembershipState.COMPLETE and self.maximal_member_groups)
            or len(set(self.maximal_member_groups)) != len(self.maximal_member_groups)
            or any(not valid_group(group) for group in self.maximal_member_groups)
            or (self.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES and self.work.anchor_check_count)
            or len(self.maximal_member_groups) > self.work.search_node_count
            or len(self.maximal_member_groups) > (self.work.search_branch_count + 1
                                                  if self.work.search_node_count else 0)
            or self.work.visited_count > MAXIMUM_MEMBERSHIP_VISITS
            or self.work.visited_count > plan.visit_budget
            or plan.input_transition_count < self.raw_transition_count
            or not self.raw_transition_count <= plan.atom_transition_unique_count <= plan.atom_transition_input_count
            or plan.atom_transition_unique_count > self.atom_count * self.raw_transition_count
            or not 0 <= plan.trace_identity_count <= self.raw_transition_count
            or (plan.trace_identity_count == 0) != (self.raw_transition_count == 0)
            or (self.atom_count == 0) != (plan.atom_transition_input_count == 0)
            or tuple(getattr(plan, name) for name in (
                'base_working_temporary_bytes', 'maximal_planned_working_bytes', 'index_planned_retained_bytes',
                'index_planned_build_temporary_bytes', 'precheck_planned_temporary_bytes',
                'polygon_prefix_cache_byte_bound',
                'planned_peak_temporary_bytes')) != expected_memory
            or (plan.state == MembershipIdentityPrecheckState.NO_INDEPENDENT_ANCHOR) != (not has_anchor)
            or (has_anchor and enabled != (
                plan.planned_peak_temporary_bytes <= MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES))
            or self.work.input_transition_visit_count != plan.input_transition_count
            or self.work.input_atom_visit_count != self.atom_count
            or self.work.input_raw_visit_count != (
                plan.atom_transition_input_count + plan.atom_transition_unique_count)
            or (not enabled and any(getattr(self.work, name) for name in index_fields))
            or (enabled and (
                self.work.identity_index_raw_visit_count != self.raw_transition_count
                or self.work.identity_index_atom_visit_count != self.atom_count
                or self.work.identity_index_raw_input_count != plan.atom_transition_unique_count
                or self.work.identity_index_bit_build_count != self.raw_transition_count + plan.trace_identity_count
                or self.work.identity_index_zero_word_count != (
                    variable_count + 1) * words
                or self.work.identity_index_word_update_count != 2 * plan.atom_transition_unique_count
                or self.work.identity_precheck_copy_word_count != self.work.identity_precheck_count * words
                or self.work.identity_precheck_popcount_word_count != self.work.identity_precheck_count * words
                or self.work.identity_precheck_or_word_count != self.work.identity_precheck_atom_visit_count * words
                or self.work.identity_precheck_atom_visit_count > (
                    variable_count) * self.work.identity_precheck_count
                or self.work.identity_precheck_mask_limb_span_count < self.work.identity_precheck_atom_visit_count
                or self.work.identity_precheck_mask_limb_span_count > (
                    (variable_count + 29) // 30
                    * self.work.identity_precheck_atom_visit_count)
                or self.work.identity_precheck_count != (
                    self.work.identity_reject_count + self.work.initial_filter_count
                    + self.work.branch_filter_count + self.work.maximality_extension_check_count
                    + self.work.identity_precheck_pass_without_actual_count)
            ))
            or self.work.initial_filter_count + self.work.initial_filter_reuse_count
            + self.work.initial_identity_reject_count
            > variable_count
            or self.work.branch_filter_count + self.work.branch_filter_reuse_count
            + self.work.branch_identity_reject_count
            > self.atom_count * self.work.search_branch_count
            or self.work.feasibility_lookup_count > (
                1 + self.atom_count + self.atom_count * self.work.search_branch_count
                + self.work.search_node_count
                + self.atom_count * self.work.search_node_count
            )
            or self.work.feasibility_lookup_count != (
                self.work.visited_count
                + self.work.cached_feasible_reuse_count
                + self.work.cached_infeasible_reuse_count
                + self.work.identity_reject_count
                + int(self.state == MembershipState.SEARCH_BOUND_EXCEEDED)
            )
            or self.work.branch_filter_count > self.atom_count * self.work.search_branch_count
            or self.work.search_maximum_depth > self.atom_count
            or self.work.raw_union_atom_visit_count > self.atom_count * self.work.visited_count
            or self.work.raw_union_input_count > self.raw_transition_count * self.work.raw_union_atom_visit_count
            or self.work.raw_identity_check_count > self.raw_transition_count * self.work.visited_count
            or self.work.raw_interval_count > self.query_trace_count * self.work.physical_region_count
            or self.work.polygon_prefix_cache_entry_count != min(short_slots,
                self.work.polygon_prefix_lookup_count - self.work.polygon_prefix_reuse_count)
            or self.work.polygon_extension_cache_entry_count != min(long_slots,
                self.work.polygon_extension_lookup_count - self.work.polygon_extension_reuse_count)
            or (not self.work.polygon_prefix_cache_entry_count and self.work.polygon_prefix_lookup_count)
            or (not self.work.polygon_extension_cache_entry_count and self.work.polygon_extension_lookup_count)
            or self.work.polygon_vertex_evaluation_count > self.work.physical_region_count * (
                4 * self.query_trace_count ** 2 + 10 * self.query_trace_count)
            or self.work.maximality_variable_visit_count > self.atom_count * self.work.search_node_count
            or (self.state == MembershipState.COMPLETE and (
                self.work.search_node_count != (self.work.union_lookahead_count
                                               + self.work.union_lookahead_reuse_count)
                or self.work.maximality_variable_visit_count != (
                    self.work.maximality_extension_check_count
                    + self.work.maximality_extension_reuse_count
                    + self.work.maximality_identity_reject_count
                )
                or self.work.identity_precheck_pass_without_actual_count
            ))
            or (self.state == MembershipState.NO_INDEPENDENT_ANCHOR and any(
                getattr(self.work, field.name) for field in fields(self.work)
                if field.name not in ('input_transition_visit_count', 'input_atom_visit_count', 'input_raw_visit_count')
            ))
        ):
            raise ValueError("membership scope is invalid or exceeds finite work bounds")
        if self.anchor_policy == MembershipAnchorPolicy.ALTERNATIVES:
            object.__setattr__(self, '_only_anchored_groups', only_anchored)


@dataclass(frozen=True)
class NativeMembershipFitPrefix:
    """Already consumed same-role fit allowances before one native Frame.

    Counts are ordered TOP, BOTTOM.  This is a mathematical prefix receipt;
    the native collection owner binds it to the actual preceding Frames.
    Each registered run already paid its canonical fit; constrained attempts
    can only come from the remaining family and membership fit attempts.
    """

    scope_id: str
    frame_ordinal: int
    prior_registered_run_counts: tuple[int, int]
    prior_fit_attempt_counts: tuple[int, int]
    prior_constrained_fit_attempt_counts: tuple[int, int]

    def __post_init__(self) -> None:
        counts = (self.prior_registered_run_counts, self.prior_fit_attempt_counts,
                  self.prior_constrained_fit_attempt_counts)
        if (type(self.scope_id) is not str or not self.scope_id
                or type(self.frame_ordinal) is not int or self.frame_ordinal < 1
                or any(type(values) is not tuple or len(values) != 2
                       or any(type(value) is not int or value < 0 for value in values)
                       for values in counts)):
            raise ValueError('native membership fit prefix requires typed non-negative role counts')
        if (any(runs > MAX_CROSS_REGISTERED_RUNS_PER_ROLE
                or not runs <= fits <= 3 * runs
                or constrained > 2 * runs or constrained > fits - runs
                for runs, fits, constrained in zip(*counts, strict=True))
                or self.frame_ordinal == 1 and any(value for values in counts for value in values)):
            raise ValueError('native membership fit prefix exceeds its original role allowances')

    @staticmethod
    def _role_index(role: BoundaryRole) -> int:
        if not isinstance(role, BoundaryRole) or role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
            raise ValueError('native membership fit prefix requires a Cross role')
        return 0 if role == BoundaryRole.TOP else 1

    def fit_credit(self, role: BoundaryRole) -> int:
        index = self._role_index(role)
        return 3 * self.prior_registered_run_counts[index] - self.prior_fit_attempt_counts[index]

    def constrained_fit_credit(self, role: BoundaryRole) -> int:
        index = self._role_index(role)
        return (2 * self.prior_registered_run_counts[index]
                - self.prior_constrained_fit_attempt_counts[index])


@dataclass(frozen=True)
class MembershipFitBudget:
    role: BoundaryRole
    registered_run_count: int
    original_family_fit_count: int
    original_constrained_fit_count: int
    additional_union_count: int
    native_fit_prefix: NativeMembershipFitPrefix | None = None
    original_native_path_fit_count: int = 0
    indexed_raw_visit_bound: int | None = None

    @property
    def original_fit_count(self) -> int:
        return self.registered_run_count + self.original_family_fit_count + self.original_native_path_fit_count

    @property
    def admits_all(self) -> bool:
        prefix = self.native_fit_prefix
        return (
            self.original_fit_count + self.additional_union_count
            <= 3 * self.registered_run_count + (0 if prefix is None else prefix.fit_credit(self.role))
            and self.original_constrained_fit_count + self.additional_union_count
            <= 2 * self.registered_run_count + (0 if prefix is None else prefix.constrained_fit_credit(self.role))
        )

    def __post_init__(self) -> None:
        if self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM) or any(
            type(value) is not int or value < 0 for value in (
                self.registered_run_count, self.original_family_fit_count,
                self.original_constrained_fit_count, self.additional_union_count,
                self.original_native_path_fit_count)) or (
                    self.original_native_path_fit_count > self.original_constrained_fit_count):
            raise ValueError("membership fit preflight is invalid")
        if self.indexed_raw_visit_bound is not None and (
                type(self.indexed_raw_visit_bound) is not int or self.indexed_raw_visit_bound <= 0
                or not self.additional_union_count or self.native_fit_prefix is not None):
            raise ValueError("indexed membership needs a complete source pool and new unions")
        prefix = self.native_fit_prefix
        if prefix is not None:
            if not isinstance(prefix, NativeMembershipFitPrefix):
                raise ValueError('membership fit preflight requires a typed native prefix')
            index = prefix._role_index(self.role)
            if prefix.prior_registered_run_counts[index] + self.registered_run_count > MAX_CROSS_REGISTERED_RUNS_PER_ROLE:
                raise ValueError('native membership fit preflight exceeds the shared registered-run allowance')


def membership_fit_batch_admitted(budgets, source_raw_pool_sizes):
    if source_raw_pool_sizes is None:
        return all(item.admits_all and item.indexed_raw_visit_bound is None for item in budgets)
    registered = sum(item.registered_run_count for item in budgets)
    original = sum(item.original_fit_count for item in budgets)
    original_constrained = sum(item.original_constrained_fit_count for item in budgets)
    added = sum(item.additional_union_count for item in budgets)
    planned_raw = sum(item.indexed_raw_visit_bound if item.indexed_raw_visit_bound is not None
                      else size * item.additional_union_count
                      for size, item in zip(source_raw_pool_sizes, budgets, strict=True))
    original_raw_allowance = sum(size * (3 * item.registered_run_count - item.original_fit_count)
                                 for size, item in zip(source_raw_pool_sizes, budgets, strict=True))
    return (original + added <= 3 * registered and original_constrained + added <= 2 * registered
            and planned_raw <= original_raw_allowance)


@dataclass(frozen=True, slots=True)
class RimMembershipReduction:
    """Original contacts, scene tiles or the uniform area beyond all photos refute a weak global role."""

    source_id: str
    lane_id: str
    query_id: str
    physical_ordinal: int | None
    rim_ids: tuple[ObservationId, ...]
    collisions: tuple[tuple[ObservationId, tuple[int, ...]], ...]
    projected_groups: tuple[tuple[tuple[ObservationId, ...], ...], ...]
    peak_temporary_bytes: int

    @property
    def retained_bytes(self):
        return (4096 + sum(256 + 8*len(traces) for _, traces in self.collisions)
                + sum(128 + sum(96 + 8*len(group) for group in groups) for groups in self.projected_groups))

    def validate_scopes(self, scopes):
        rejected = {key for key, _ in self.collisions}
        if (not self.source_id or not self.lane_id or not self.query_id
                or (self.physical_ordinal is None and (self.rim_ids or any(len(t) != 2 for _, t in self.collisions)))
                or (self.physical_ordinal is not None and (self.physical_ordinal < 1
                    or len(set(self.rim_ids)) != 2 or len(self.rim_ids) != 2))
                or not rejected or len(rejected) != len(self.collisions)
                or any(len(traces) < 2 or tuple(sorted(set(traces))) != traces for _, traces in self.collisions)
                or not scopes or self.peak_temporary_bytes > max(scope.cache_temporary_bytes for scope in scopes)
                or self.peak_temporary_bytes < self.retained_bytes
                or any(scope.anchor_policy != MembershipAnchorPolicy.FIXED_ALL
                       or scope.state != MembershipState.COMPLETE
                       or rejected.intersection(scope.anchor_observation_ids) for scope in scopes)
                or not rejected.issubset(key for scope in scopes for group in scope.maximal_member_groups for key in group)
                or self.projected_groups != project_rim_groups(scopes, rejected)):
            raise ValueError("rim counterevidence lost its original fixed anchors or maximal groups")


def project_rim_groups(scopes, rejected):
    """Restrict a downward-closed feasible set without another physical oracle."""
    def maxima(scope):
        # Every feasible survivor extends to an original maximum. Removing
        # forbidden atoms there can uncover a new maximum, or a strict subset.
        unique = dict.fromkeys(tuple(i for i in group if i not in rejected)
                               for group in scope.maximal_member_groups)
        by_member = {}
        for index, group in enumerate(unique):
            for identity in group:
                by_member[identity] = by_member.get(identity, 0) | (1 << index)
        for group in unique:
            supersets = by_member[group[0]]
            for identity in group[1:]:
                supersets &= by_member[identity]
            if supersets.bit_count() == 1:
                yield group
    return tuple(tuple(maxima(scope)) for scope in scopes)


@dataclass(frozen=True)
class MembershipReceipt:
    state: MembershipState
    scopes: tuple[MembershipScope, ...]
    fit_budgets: tuple[MembershipFitBudget, ...]
    original_observation_ids: tuple[ObservationId, ...]
    initial_visit_budget: int = MAXIMUM_MEMBERSHIP_VISITS
    initial_retained_scope_prefix_bytes: int = 0
    native_fit_prefix: NativeMembershipFitPrefix | None = None
    source_raw_pool_sizes: tuple[int, int] | None = None
    rim_reduction: RimMembershipReduction | None = None

    def __post_init__(self) -> None:
        if self.rim_reduction is not None:
            if (not isinstance(self.rim_reduction, RimMembershipReduction)
                    or self.source_raw_pool_sizes is None or self.state != MembershipState.COMPLETE):
                raise ValueError("rim counterevidence requires a complete whole-source membership batch")
            self.rim_reduction.validate_scopes(self.scopes)
        exhausted = any(scope.state == MembershipState.SEARCH_BOUND_EXCEEDED for scope in self.scopes)
        if (type(self.initial_visit_budget) is not int or not 0 <= self.initial_visit_budget <= MAXIMUM_MEMBERSHIP_VISITS
                or type(self.initial_retained_scope_prefix_bytes) is not int
                or self.initial_retained_scope_prefix_bytes < 0
                or self.source_raw_pool_sizes is not None and (
                    self.native_fit_prefix is not None or type(self.source_raw_pool_sizes) is not tuple
                    or len(self.source_raw_pool_sizes) != 2
                    or any(type(size) is not int or size < 0 for size in self.source_raw_pool_sizes))
                or self.native_fit_prefix is not None
                    and not isinstance(self.native_fit_prefix, NativeMembershipFitPrefix)):
            raise ValueError('membership receipt lost its shared initial allowance')
        retained_prefix = self.initial_retained_scope_prefix_bytes
        remaining = self.initial_visit_budget
        for scope in self.scopes:
            if (scope.identity_plan.retained_scope_prefix_bytes != retained_prefix
                    or scope.identity_plan.visit_budget != remaining):
                raise ValueError("membership scopes lost retained receipt prefix memory")
            retained_prefix += scope.retained_bytes
            remaining -= scope.work.visited_count
        if (
            self.state not in (MembershipState.COMPLETE, MembershipState.SEARCH_BOUND_EXCEEDED,
                               MembershipState.FIT_BOUND_EXCEEDED)
            or tuple(sorted(set(self.original_observation_ids), key=str)) != self.original_observation_ids
            or sum(scope.work.visited_count for scope in self.scopes) > self.initial_visit_budget
            or len({scope.parent_family_id for scope in self.scopes}) != len(self.scopes)
            or exhausted != (self.state == MembershipState.SEARCH_BOUND_EXCEEDED)
            or (exhausted and self.fit_budgets)
            or (not exhausted and tuple(item.role for item in self.fit_budgets)
                != (BoundaryRole.TOP, BoundaryRole.BOTTOM))
            or (not exhausted and any(item.native_fit_prefix != self.native_fit_prefix
                                      for item in self.fit_budgets))
            or (not exhausted and (self.state == MembershipState.COMPLETE)
                != membership_fit_batch_admitted(self.fit_budgets, self.source_raw_pool_sizes))
        ):
            raise ValueError("membership augmentation lost whole-lane atomicity")


@dataclass(frozen=True)
class MembershipProjectionCoverage:
    """One enumerated interpretation represented in the actual solver input."""

    parent_family_id: str
    role: BoundaryRole
    member_observation_ids: tuple[ObservationId, ...]
    member_transition_ids: tuple[ObservationId, ...]
    solver_observation_ids: tuple[ObservationId, ...]

    def __post_init__(self) -> None:
        if not self.parent_family_id or self.role not in (BoundaryRole.TOP, BoundaryRole.BOTTOM):
            raise ValueError("membership projection requires its parent and role")
        for identities in (self.member_observation_ids, self.member_transition_ids, self.solver_observation_ids):
            if (not isinstance(identities, tuple) or not identities
                    or any(str(left) >= str(right) for left, right in zip(identities, identities[1:]))):
                raise ValueError("membership projection identities are incomplete")


def new_membership_groups(
    scopes: tuple[MembershipScope, ...], atoms: dict[ObservationId, MembershipAtom],
    existing_unions: set[tuple[BoundaryRole, tuple[ObservationId, ...]]],
    reduction: RimMembershipReduction | None = None,
) -> dict[tuple[BoundaryRole, tuple[ObservationId, ...], tuple[ObservationId, ...]], tuple[str, ...]]:
    """Deduplicate geometry without discarding distinct member provenance."""
    groups: dict[tuple[BoundaryRole, tuple[ObservationId, ...], tuple[ObservationId, ...]], set[str]] = {}
    for index, scope in enumerate(scopes):
        interpretations = scope.maximal_member_groups if reduction is None else reduction.projected_groups[index]
        for members in interpretations:
            union = tuple(sorted({identity for member in members for identity in atoms[member].transition_ids}, key=str))
            if len(members) < 2 or (scope.role, union) in existing_unions:
                continue
            groups.setdefault((scope.role, members, union), set()).add(scope.parent_family_id)
    return {key: tuple(sorted(parents)) for key, parents in groups.items()}


def enumerate_membership_scope(
    *, parent_family_id: str, role: BoundaryRole, atoms: tuple[MembershipAtom, ...],
    transitions: tuple[MembershipTransition, ...], query_trace_positions_px: tuple[int, ...],
    scale_px_per_mm: float, remaining_visits: int, retained_scope_prefix_bytes: int = 0,
    anchor_policy: MembershipAnchorPolicy = MembershipAnchorPolicy.FIXED_ALL,
) -> MembershipScope:
    """Enumerate complete maximal sets under the explicit anchor policy.

    FIXED_ALL preserves the original mandatory-anchor problem. ALTERNATIVES
    treats every indivisible atom as a variable, while retaining the complete
    independent-anchor candidate ledger. Unanchored maximal alternatives are
    retained too; the enumeration does not grant them grouping authority.

    Trace conflicts and empty full physical domains are monotone. Include /
    exclude branches preserve all feasible maximal interpretations. A whole
    remaining-union lookahead closes a compatible branch only after checking
    every previously excluded atom for a feasible extension. Every oracle
    checks the complete raw union; pairwise substitution is never used.
    A search node reuses its own exact prior feasibility check when at most
    one pending atom remains; all pending atoms passed the full required-union
    filter. Completed raw feasibility checks are also reused by exact integer
    masks within this scope for the bounded filter and maximality purposes.
    On an eligible memo miss, an optional exact raw/trace bitset precheck
    can reject an identity conflict without an actual visit or memo entry.
    Passing it always continues to the original full oracle. Fixed anchors and
    true whole unions always take that original actual path.
    It never substitutes pairwise compatibility for a larger union. No fit,
    loss, role permission, support ranking, or placement result prunes a set.
    Exhaustion exposes work only, never a purportedly complete prefix.
    """
    if (not isinstance(anchor_policy, MembershipAnchorPolicy)
            or not 0 <= remaining_visits <= MAXIMUM_MEMBERSHIP_VISITS
            or type(retained_scope_prefix_bytes) is not int or retained_scope_prefix_bytes < 0):
        raise ValueError("membership visit budget is invalid")
    work: Counter[str] = Counter()
    raw = {}
    for item in transitions:
        work['input_transition_visit_count'] += 1
        raw[item.transition_id] = item
    members = {}
    scope_raw: set[ObservationId] = set()
    # The identity index needs the trace keys. Reuse the same slots for
    # at most one physical interval per distinct trace in the oracle.
    scope_traces = {}
    atom_input_count = atom_unique_count = 0
    for item in atoms:
        work['input_atom_visit_count'] += 1
        atom_input_count += len(item.transition_ids)
        work['input_raw_visit_count'] += len(item.transition_ids)
        ids = frozenset(item.transition_ids)
        atom_unique_count += len(ids)
        if not ids:
            raise ValueError("membership atom lost original transition identity")
        for identity in ids:
            work['input_raw_visit_count'] += 1
            if identity not in raw:
                raise ValueError("membership atom lost original transition identity")
            scope_raw.add(identity)
            scope_traces[raw[identity].trace_coordinate_px] = None
        members[item.observation_id] = ids
    if len(raw) != len(transitions) or len(members) != len(atoms):
        raise ValueError("membership atom lost original transition identity")
    anchors = tuple(sorted((item.observation_id for item in atoms
                            if item.independent_support_region_count >= 2), key=str))
    fixed_anchors = anchors if anchor_policy == MembershipAnchorPolicy.FIXED_ALL else ()
    variables = tuple(sorted(set(members) - set(fixed_anchors), key=str))
    raw_count = len(scope_raw)
    memory = _identity_memory_plan(len(atoms), len(anchors), len(transitions), atom_input_count,
                                   raw_count, len(scope_traces), remaining_visits, retained_scope_prefix_bytes,
                                   anchor_policy=anchor_policy)
    identity_state = (MembershipIdentityPrecheckState.NO_INDEPENDENT_ANCHOR if not anchors else
                      MembershipIdentityPrecheckState.ENABLED
                      if memory[-1] <= MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES else
                      MembershipIdentityPrecheckState.MEMORY_ALLOWANCE_EXCEEDED)
    identity_plan = MembershipIdentityPlan(identity_state, len(transitions), atom_input_count,
        atom_unique_count, len(scope_traces), remaining_visits, retained_scope_prefix_bytes, *memory)

    def receipt(state: MembershipState, groups: tuple[tuple[ObservationId, ...], ...] = ()) -> MembershipScope:
        work['identity_logical_limb_access_bound'] = (
            work['identity_word_access_count'] + work['identity_precheck_mask_control_logical_limb_bound'])
        return MembershipScope(parent_family_id, role, state, anchors, len(atoms), raw_count,
                               len(query_trace_positions_px), identity_plan, groups, MembershipWork(**work),
                               anchor_policy)

    if not anchors:
        return receipt(MembershipState.NO_INDEPENDENT_ANCHOR)
    # Reserve the complete bounded memo before any entries are allocated.
    # It uses the existing fixed source allowance, not an extra resource pool.
    if _cache_temporary_bytes(len(atoms), remaining_visits) > MAXIMUM_PEAK_TEMPORARY_FIXED_ALLOWANCE_BYTES:
        raise ValueError("membership cache exceeds the fixed source memory allowance")
    if not query_trace_positions_px or not math.isfinite(scale_px_per_mm) or scale_px_per_mm <= 0:
        raise ValueError("membership physical query is invalid")
    feasibility_cache: dict[int, bool] = {}
    cache_read_purposes = {
        'initial_filter_count': 'initial_filter_reuse_count',
        'branch_filter_count': 'branch_filter_reuse_count',
        'maximality_extension_check_count': 'maximality_extension_reuse_count',
    }
    identity_reject_fields = {
        'initial_filter_count': 'initial_identity_reject_count',
        'branch_filter_count': 'branch_identity_reject_count',
        'maximality_extension_check_count': 'maximality_identity_reject_count',
    }
    raw_words = (raw_count + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS
    trace_words = (len(scope_traces) + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS
    anchor_raw_bits: list[int] = []
    anchor_trace_bits: list[int] = []
    variable_bits: list[tuple[list[int], list[int]]] = []
    if identity_state == MembershipIdentityPrecheckState.ENABLED:
        raw_positions = {}
        trace_positions = {}
        try:
            for raw_index, identity in enumerate(scope_raw):
                work['identity_index_raw_visit_count'] += 1
                trace = raw[identity].trace_coordinate_px
                if trace not in trace_positions:
                    trace_index = len(trace_positions)
                    trace_positions[trace] = (trace_index // _IDENTITY_WORD_BITS,
                                              1 << (trace_index % _IDENTITY_WORD_BITS))
                    work['identity_index_bit_build_count'] += 1
                    work['identity_word_access_count'] += 2
                trace_word, trace_bit = trace_positions[trace]
                raw_positions[identity] = (raw_index // _IDENTITY_WORD_BITS,
                    1 << (raw_index % _IDENTITY_WORD_BITS), trace_word, trace_bit)
                work['identity_index_bit_build_count'] += 1
                work['identity_word_access_count'] += 2
            anchor_raw_bits = [0] * raw_words
            anchor_trace_bits = [0] * trace_words
            work['identity_index_zero_word_count'] += raw_words + trace_words
            work['identity_word_access_count'] += raw_words + trace_words
            for atom_index, key in enumerate((*fixed_anchors, *variables)):
                work['identity_index_atom_visit_count'] += 1
                if atom_index < len(fixed_anchors):
                    raw_bits, trace_bits = anchor_raw_bits, anchor_trace_bits
                else:
                    raw_bits, trace_bits = [0] * raw_words, [0] * trace_words
                    work['identity_index_zero_word_count'] += raw_words + trace_words
                    work['identity_word_access_count'] += raw_words + trace_words
                    variable_bits.append((raw_bits, trace_bits))
                for identity in members[key]:
                    work['identity_index_raw_input_count'] += 1
                    raw_word, raw_bit, trace_word, trace_bit = raw_positions[identity]
                    raw_bits[raw_word] |= raw_bit
                    trace_bits[trace_word] |= trace_bit
                    work['identity_index_word_update_count'] += 2
                    work['identity_word_access_count'] += 6
        finally:
            raw_positions.clear()
            trace_positions.clear()

    def identity_possible(mask: int) -> bool:
        # Equal raw and exact-trace cardinalities hold iff no two different
        # raw identities share a trace. Sharing the same raw remains legal.
        # Each list element is one 30-bit limb: the counters below count the
        # actual fixed-width copy/OR/popcount loops, including zero words.
        work['identity_precheck_count'] += 1
        raw_bits, trace_bits = anchor_raw_bits.copy(), anchor_trace_bits.copy()
        work['identity_precheck_copy_word_count'] += raw_words + trace_words
        work['identity_word_access_count'] += 2 * (raw_words + trace_words)
        visited = limb_span = 0
        while mask:
            # Source-level conservative bound, not a CPython instruction or
            # machine-read counter: for L positive mask limbs, 32(L+1)
            # covers unary negation, signed AND conversion/temporaries,
            # bit_length/index arithmetic, XOR and loop bookkeeping. Record
            # the actual width at every selection; a high sparse bit still
            # costs its full width, not one selected-atom visit.
            mask_limbs = (mask.bit_length() + _IDENTITY_WORD_BITS - 1) // _IDENTITY_WORD_BITS
            limb_span += mask_limbs
            bit = mask & -mask
            index = bit.bit_length() - 1
            visited += 1
            atom_raw, atom_trace = variable_bits[index]
            for word_index in range(raw_words):
                raw_bits[word_index] |= atom_raw[word_index]
            for word_index in range(trace_words):
                trace_bits[word_index] |= atom_trace[word_index]
            mask ^= bit
        # Each selected atom visits both complete fixed-length vectors.
        # Account once per mask, including zero words and sparse high bits.
        or_words = visited * (raw_words + trace_words)
        work['identity_precheck_mask_limb_span_count'] += limb_span
        work['identity_precheck_mask_control_logical_limb_bound'] += 32 * (limb_span + visited)
        work['identity_precheck_atom_visit_count'] += visited
        work['identity_precheck_or_word_count'] += or_words
        work['identity_word_access_count'] += 3 * or_words
        raw_cardinality = sum(word.bit_count() for word in raw_bits)
        trace_cardinality = sum(word.bit_count() for word in trace_bits)
        work['identity_precheck_popcount_word_count'] += raw_words + trace_words
        work['identity_word_access_count'] += raw_words + trace_words
        return raw_cardinality == trace_cardinality

    spec = PHOTO_BOUNDARY_MEASUREMENT_SPEC
    allowance = spec.inlier_minimum_threshold_mm * scale_px_per_mm
    cap = math.tan(math.radians(spec.maximum_measurable_line_angle_degrees))
    reference = (query_trace_positions_px[0] + query_trace_positions_px[-1]) / 2
    prefix_preparation = None
    if identity_plan.polygon_prefix_cache_byte_bound:
        prefix_preparation = LinePrefixPreparation(_line_prefix_capacity(len(scope_traces), remaining_visits))
    maximal: list[tuple[ObservationId, ...]] = []

    class Exhausted(Exception):
        pass

    def physical_interval(identity):
        point = raw[identity]
        trace = point.trace_coordinate_px
        prior = scope_traces[trace]
        if prior is not None and prior[0] is point:
            return prior[1]
        # Different peaks can share a trace. A cache hit requires the same
        # original point in this scope and its fixed physical allowance.
        position = point.physical_position_interval_px
        pair = trace, FiniteInterval(position.minimum - allowance, position.maximum + allowance)
        scope_traces[trace] = point, pair
        return pair

    def feasible(mask: int, purpose: str) -> bool:
        work['feasibility_lookup_count'] += 1
        reuse_field = cache_read_purposes.get(purpose)
        if reuse_field is not None and mask in feasibility_cache:
            result = feasibility_cache[mask]
            work[reuse_field] += 1
            work['cached_feasible_reuse_count' if result else 'cached_infeasible_reuse_count'] += 1
            return result
        if (reuse_field is not None and identity_state == MembershipIdentityPrecheckState.ENABLED
                and not identity_possible(mask)):
            work[identity_reject_fields[purpose]] += 1
            return False
        if work['visited_count'] >= remaining_visits:
            if reuse_field is not None and identity_state == MembershipIdentityPrecheckState.ENABLED:
                work['identity_precheck_pass_without_actual_count'] += 1
            raise Exhausted
        work['visited_count'] += 1
        work[purpose] += 1
        cache_key = mask
        selected = list(fixed_anchors)
        while mask:
            bit = mask & -mask
            selected.append(variables[bit.bit_length() - 1])
            mask ^= bit
        inputs = tuple(members[key] for key in selected)
        work['raw_union_atom_visit_count'] += len(inputs)
        # Atoms may share raw identities. Count every actual union input, not
        # only the unique result, with the finite A * T * V scope bound.
        work['raw_union_input_count'] += sum(map(len, inputs))
        identities = frozenset().union(*inputs)
        work['raw_identity_check_count'] += len(identities)
        if len({raw[key].trace_coordinate_px for key in identities}) != len(identities):
            work['trace_conflict_count'] += 1
            feasibility_cache[cache_key] = False
            work['cache_peak_entry_count'] = len(feasibility_cache)
            return False
        intervals = tuple(map(physical_interval, sorted(identities, key=str)))
        work['physical_region_count'] += 1
        work['raw_interval_count'] += len(intervals)
        region = physical_line_region(intervals, cap, reference, work=work, prefix_preparation=prefix_preparation)
        if region is None:
            work['empty_region_count'] += 1
            feasibility_cache[cache_key] = False
            work['cache_peak_entry_count'] = len(feasibility_cache)
            return False
        work['feasible_set_count'] += 1
        feasibility_cache[cache_key] = True
        work['cache_peak_entry_count'] = len(feasibility_cache)
        return True

    def search(required: int, pending: tuple[int, ...], excluded: tuple[int, ...], depth: int) -> None:
        work['search_node_count'] += 1
        work['search_maximum_depth'] = max(work['search_maximum_depth'], depth)
        union = required | sum(1 << index for index in pending)
        # Required is feasible by the anchor check or the parent's filter.
        # With one pending atom its full union was checked by that same
        # filter. Repeating either check spends the shared oracle allowance
        # without adding evidence. Two or more pending atoms still require
        # a joint check, even if every pair was individually feasible.
        known_union = len(pending) <= 1
        if known_union:
            work['union_lookahead_reuse_count'] += 1
        if known_union or feasible(union, 'union_lookahead_count'):
            # With alternative anchors the logical empty root is feasible,
            # but it is never a physical interpretation or an oracle visit.
            if not fixed_anchors and not union:
                return
            for index in excluded:
                work['maximality_variable_visit_count'] += 1
                if feasible(union | (1 << index), 'maximality_extension_check_count'):
                    return
            maximal.append(tuple(sorted((*fixed_anchors, *(variables[index] for index in range(len(variables))
                                                       if union & (1 << index))), key=str)))
            return
        # Every pending atom is individually feasible with required. Thus a
        # failed whole union has a pending atom and both branches are complete.
        work['search_branch_count'] += 1
        selected, *rest = pending
        tail = tuple(rest)
        included = required | (1 << selected)
        next_pending = tuple(index for index in tail
                             if feasible(included | (1 << index), 'branch_filter_count'))
        next_excluded = tuple(index for index in excluded
                              if feasible(included | (1 << index), 'branch_filter_count'))
        search(included, next_pending, next_excluded, depth + 1)
        search(required, tail, (*excluded, selected), depth + 1)

    result: MembershipScope | None = None
    try:
        if anchor_policy == MembershipAnchorPolicy.ALTERNATIVES or feasible(0, 'anchor_check_count'):
            pending = tuple(index for index in range(len(variables))
                            if feasible(1 << index, 'initial_filter_count'))
            search(0, pending, (), 1)
        result = receipt(MembershipState.COMPLETE, tuple(sorted(maximal)))
    except Exhausted:
        result = receipt(MembershipState.SEARCH_BOUND_EXCEEDED)
    finally:
        feasibility_cache.clear()
        if prefix_preparation is not None:
            prefix_preparation.clear()
        anchor_raw_bits.clear()
        anchor_trace_bits.clear()
        for raw_bits, trace_bits in variable_bits:
            raw_bits.clear()
            trace_bits.clear()
        variable_bits.clear()
        raw.clear()
        members.clear()
        scope_raw.clear()
        scope_traces.clear()
        maximal.clear()
        # search captures itself recursively; break that cell explicitly so
        # discarded output prefixes and working containers do not await GC.
        search = None
    assert result is not None
    return result
