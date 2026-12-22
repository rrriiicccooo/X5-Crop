"""Separate a copied unbound search range from a directly observed photo coordinate."""

from dataclasses import dataclass, replace

from ...domain import EvidenceState, FiniteInterval, ObservationId
from .model import PositionSource
from .template_model import (
    SequenceBindingUse, adjacency_prefix_intervals, adjacency_relation_evidence_identity, template_role_interval,
)
from .template_native_grid_association import NativeGridConstraintKind
from .template_phase_model import PhaseCandidateProjectionBasis


@dataclass(frozen=True, slots=True)
class LocalCoordinateProof:
    role_index: int
    observation_id: ObservationId
    original_prediction: FiniteInterval
    propagated_prediction: FiniteInterval
    stock_guard: FiniteInterval | None = None

    def __post_init__(self):
        if (type(self.role_index) is not int or self.role_index < 0
                or not isinstance(self.observation_id, ObservationId)
                or not isinstance(self.original_prediction, FiniteInterval)
                or not isinstance(self.propagated_prediction, FiniteInterval)
                or self.stock_guard is not None and not isinstance(self.stock_guard, FiniteInterval)):
            raise ValueError("invalid local coordinate identity or search range")

    def matches_placement(self, placement):
        if self.role_index >= 2*len(placement.frames):
            return False
        frame = placement.frames[self.role_index//2]
        side = frame.end if self.role_index % 2 else frame.start
        binding = placement.sequence_fit.role_bindings[self.role_index]
        return (binding is not None and binding.use == SequenceBindingUse.LOCAL_REFINEMENT
                and binding.observation_id == self.observation_id
                and side.position_source == PositionSource.OBSERVED_TRANSITION
                and side.position_observation_ids == (self.observation_id,)
                and side.canonical_position_px == binding.canonical_position_px
                and side.full_position_interval_px == binding.full_position_interval_px)


def _hull(prediction, observed, representative):
    return FiniteInterval(min(prediction.minimum, observed.minimum, representative),
                          max(prediction.maximum, observed.maximum, representative))


def _copied(fit, index, binding, full, narrow):
    """Require exact reconstruction of BOTH stored ranges. No tolerance for extra protection."""
    x = fit.model_role_positions_px[index]
    return (fit.role_bindings[index] == binding
            and fit.model_full_role_intervals_px[index] == _hull(full, binding.full_position_interval_px, x)
            and fit.model_role_intervals_px[index] == _hull(narrow, binding.fit_position_interval_px, x))


def _prediction(fit, role, prefixes):
    return template_role_interval(role, phase=fit.phase_lattice_fit.absolute_phase_interval_px,
        width=fit.pitch_fit.frame_width_px, pitch=fit.pitch_fit.pitch_interval_px,
        direction=fit.template.direction, prefixes=prefixes)


def local_coordinate_proofs(history, propagation, phase, width, association):
    """Only local coordinates preserved through the same registered refit and W consumption.

    The raw variable is independent of the model variable in the joint system.
    A lattice anchor, an inferred side or an earlier physical alternative cannot
    be explained by a copied range, even if it uses the same numerical center.
    """
    if (not history or propagation is None or propagation.output_fit is None
            or propagation.projection.basis != PhaseCandidateProjectionBasis.CALIBRATED_NOMINAL_GRID
            or propagation.projection.input_direct_role_authority is None
            or association is None or association.state != EvidenceState.SUPPORTED
            or width is None or width.state != EvidenceState.SUPPORTED or not association.matches_inputs(phase, width)):
        return ()
    original, final = history[0], history[-1]
    local, grid = propagation.input_fit, propagation.output_fit
    state = grid.calibrated_nominal_grid_fit_state
    inference = final.frame_width_inference
    authority = phase.global_lattice_authority
    if (original is None or original.calibrated_nominal_grid_fit_state is not None
            or state is None or state.terminal_limit is not None or state.optical_compartment_limits
            or inference is None or inference.state != EvidenceState.SUPPORTED
            or inference.authority_id != width.authority_id or not width.matches_placement(final)
            or phase.best != final or not set(original.bound_observation_ids).issubset(local.bound_observation_ids)
            or authority is None or authority.state != EvidenceState.SUPPORTED
            or phase.direct_role_binding_authority is None
            or original.phase_lattice_fit != local.phase_lattice_fit or original.pitch_fit != local.pitch_fit
            or original.model_role_positions_px != local.model_role_positions_px
            or original.adjacency_relations != local.adjacency_relations
            or grid.role_bindings != final.role_bindings or grid.phase_lattice_fit != final.phase_lattice_fit
            or state != final.calibrated_nominal_grid_fit_state
            or grid.pitch_fit.canonical_frame_width_px != final.pitch_fit.canonical_frame_width_px
            or grid.pitch_fit.pitch_interval_px != final.pitch_fit.pitch_interval_px
            or grid.pitch_fit.canonical_pitch_px != final.pitch_fit.canonical_pitch_px
            or tuple(map(adjacency_relation_evidence_identity, grid.adjacency_relations))
               != tuple(map(adjacency_relation_evidence_identity, final.adjacency_relations))
            or any(f is not None and f.template != final.template for f in history)):
        return ()
    registered = {c.role_index for c in authority.constraints} | set(state.phase_anchor_role_indices)
    anchors = {key for c in authority.constraints for key in c.observation_ids} | set(state.phase_anchor_observation_ids)
    variables = set(association.native_variable_observation_ids)
    paired = {(index, key) for c in association.independent_constraints
              if c.kind == NativeGridConstraintKind.MEASURED_RELATION
              for index, key in zip((c.first_role_index, c.second_role_index), c.observation_ids, strict=True)}
    for direct in (phase.direct_role_binding_authority, propagation.projection.input_direct_role_authority):
        paired.intersection_update((f.role_index, f.observation_id) for f in direct.facts
                                   if f.has_unconditional_coordinate_authority)
    prefixes = adjacency_prefix_intervals(grid.adjacency_relations, final.template.count)
    original_prefixes = adjacency_prefix_intervals(original.adjacency_relations, final.template.count)
    other = tuple(f for f in history[:-1] if f is not None and f != local and f != grid)
    prior_ids = {key for f in other for key in f.bound_observation_ids} | anchors
    bindings = {}
    for fit in (local, final):
        for i, b in enumerate(fit.role_bindings):
            if b is not None:
                bindings.setdefault(b.observation_id, set()).add(i)
    roles = final.template.roles
    proofs = []
    for i, b in enumerate(final.role_bindings):
        if (b is None or b.use != SequenceBindingUse.LOCAL_REFINEMENT or b.observation_id not in variables
                or i in registered or i in inference.inferred_role_indices or (i, b.observation_id) not in paired
                or original.role_bindings[i] is not None or b.observation_id in prior_ids
                or bindings[b.observation_id] != {i}):
            continue
        prior = _prediction(original, roles[i], original_prefixes)
        projected = _prediction(grid, roles[i], prefixes)
        point = FiniteInterval.exact(final.model_role_positions_px[i])
        if (original.model_full_role_intervals_px[i] != prior or original.model_role_intervals_px[i] != prior
                or not _copied(local, i, b, prior, prior)
                or not _copied(grid, i, b, projected, projected)
                or not _copied(final, i, b, point, point)):
            continue
        # A different intermediate binding or marginal is itself an
        # obligation. Never let it inherit this receipt.
        if all(f.role_bindings[i] is None for f in other):
            proofs.append(LocalCoordinateProof(i, b.observation_id, prior, projected))
    return tuple(proofs)


def stock_prediction_guards(scan, proofs, local, grid):
    """Only the copied pre-registration center can have a synthetic guard inside a proven wall."""
    from .template_model import SeparatorRelation

    proved = {p.role_index: p.observation_id for p in proofs}
    result = []
    for proof in proofs:
        i = proof.role_index
        ordinal = (i+1)//2
        if not 0 < ordinal < len(scan.intervals) or ordinal > len(grid.adjacency_relations):
            result.append(proof)
            continue
        wall = scan.through_stock[ordinal-1]
        row = grid.adjacency_relations[ordinal-1]
        left, right = local.role_bindings[2*ordinal-1:2*ordinal+1]
        x = local.model_role_positions_px[i]
        if (wall is not None and local.calibrated_nominal_grid_fit_state is None
                and isinstance(row, SeparatorRelation) and row.is_measured
                and row.relation_ordinal == ordinal and row.signed_gap_interval_px.minimum > 0
                and left is not None and right is not None
                and proved.get(2*ordinal-1) == row.end_edge_observation_id == left.observation_id
                and proved.get(2*ordinal) == row.next_start_edge_observation_id == right.observation_id
                and all(b.line_evidence is not None and b.line_evidence.sequence_connection_constraint is None
                        and b.line_evidence.reference_trace_px == (scan.source_shape[1]-1)*.5 for b in (left, right))
                and max(scan.intervals[ordinal-1][0].maximum, left.full_position_interval_px.maximum) < x-scan.guard
                and min(scan.intervals[ordinal][0].minimum, right.full_position_interval_px.minimum) > x+scan.guard):
            guard = wall.prediction_guard(x, scan.guard, bool(i%2))
            if guard is not None:
                proof = replace(proof, stock_guard=guard)
        result.append(proof)
    return tuple(result)


def observed_extent(fit, index):
    """Keep this version's actual representative and the whole native interval."""
    b = fit.role_bindings[index]
    x = fit.model_role_positions_px[index]
    return FiniteInterval(min(b.full_position_interval_px.minimum, x),
                          max(b.full_position_interval_px.maximum, x))
