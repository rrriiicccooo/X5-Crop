"""Measure a registered original face where the independent stock guard closes."""

from dataclasses import dataclass
from functools import cached_property
from itertools import groupby
from types import SimpleNamespace

import numpy as np

from ...domain import ObservationId
from .model import BoundaryRole
from .native_compartment_work import NativeCompartmentStage
from .native_film_material import NativeFilmMaterialReference
from .native_material_direct_rails import extend_measured_material_at_traces
from .native_material_face_connection import NativeMaterialFaceConnection, observe_native_material_face_connection
from .native_photo_material_membership import _unpack
from .observation_types import BoundaryEdgeMeasurementBasis
from .physical_identity import physical_fact_id


@dataclass(frozen=True, slots=True)
class GuardedMaterialFacePlan:
    divider_ordinal: int
    increasing_side_dark: bool
    original_edge_id: ObservationId
    broad_edge_id: ObservationId

    def role_index(self, count, direction):
        divider = self.divider_ordinal if direction > 0 else count - self.divider_ordinal
        end = self.increasing_side_dark == (direction > 0)
        return 2 * divider - int(end)


@dataclass(frozen=True, slots=True)
class GuardedDividerFaceAttempt:
    divider_ordinal: int
    core_connected: bool
    observations: tuple[NativeMaterialFaceConnection | None, ...]


@dataclass(frozen=True)
class GuardedMaterialFaceRead:
    plans: tuple[GuardedMaterialFacePlan, ...]
    references: tuple[NativeFilmMaterialReference | None, NativeFilmMaterialReference | None]
    divider_attempts: tuple[GuardedDividerFaceAttempt, ...]

    @cached_property
    def connected_faces(self):
        by_divider = {attempt.divider_ordinal: attempt.observations for attempt in self.divider_attempts}
        result = []
        for ordinal, plans in groupby(self.plans, key=lambda plan: plan.divider_ordinal):
            for plan, observation in zip(plans, by_divider.get(ordinal, ())):
                if observation is not None:
                    result.append((plan, observation))
        return tuple(result)

    def roles(self, count, direction):
        positions = {}
        for plan in self.plans:
            positions.setdefault(plan.original_edge_id, set()).add(plan.role_index(count, direction))
        return frozenset((plan.role_index(count, direction), plan.original_edge_id)
            for plan, _ in self.connected_faces if len(positions[plan.original_edge_id]) == 1)

    def role_face_ids(self, count, direction):
        own_roles = self.roles(count, direction)
        faces = {}
        for plan, observation in self.connected_faces:
            key = (plan.role_index(count, direction), plan.original_edge_id)
            if key in own_roles:
                identity = ObservationId(physical_fact_id("guarded-material-face", observation.material_group_id,
                    plan.original_edge_id, plan.broad_edge_id, plan.increasing_side_dark))
                faces.setdefault(key, set()).add(identity)
        return {key: tuple(sorted(ids)) for key, ids in faces.items()}


def guarded_face_identity(query, divider):
    return ObservationId(physical_fact_id("guarded-raster-material", query.query_id, divider.plan))


def guarded_material_face_plans(dividers, edges, resolutions, direction, *, budget, allow_cross_material=False):
    """Measure only a unique original alias on the same closed material guard."""
    if not resolutions:
        return ()
    count = len(resolutions) + sum(len(guard.plan.left_ids) + len(guard.plan.right_ids) for guard in dividers)
    storage = 4096 + 512 * count
    if not budget.reserve(NativeCompartmentStage.MATERIAL_FACE_PLAN, 256 * count, storage, retain=storage):
        return ()
    direct = (BoundaryEdgeMeasurementBasis.DIRECT_TRACE, BoundaryEdgeMeasurementBasis.DIRECT_WITH_AGGREGATE)
    parents = {item.support_observation_id: item.final_edge_observation_id for item in resolutions
               if item.final_edge_observation_id is not None
               and item.compatible_existing_edge_ids == (item.final_edge_observation_id,)}
    results = []
    for ordinal, divider in enumerate(dividers, 1):
        for increasing, side in ((True, divider.plan.left_ids), (False, divider.plan.right_ids)):
            role = BoundaryRole.END if increasing == (direction > 0) else BoundaryRole.START
            polarity = -1 if increasing else 1
            own = frozenset(side)
            for peer_id in side:
                parent = parents.get(peer_id)
                if parent not in own:
                    continue
                original, peer = edges[parent], edges[peer_id]
                same_role = role in original.qualified_anchor_roles and role in peer.qualified_anchor_roles
                cross_material = (peer.measurement_basis == BoundaryEdgeMeasurementBasis.CROSS_HEIGHT_AGGREGATE
                    and (allow_cross_material or same_role and any(
                        trace not in original.trace_coordinates_px for trace in peer.trace_coordinates_px)))
                # A completed native read can determine which photo borders this
                # stock. Raw polarity labels alone cannot correct an earlier role.
                broad_material = (peer.measurement_basis == BoundaryEdgeMeasurementBasis.BROAD_MATERIAL_TRACE
                                  and same_role)
                if (original.measurement_basis in direct
                        and (cross_material or broad_material)
                        and original.polarity == peer.polarity == polarity
                        and all(edge.physical_line_region is not None
                            and edge.full_direction_interval_degrees is not None for edge in (original, peer))):
                    results.append(GuardedMaterialFacePlan(ordinal, increasing, parent, peer_id))
    return tuple(results)


def guarded_face_core_inputs(divider, planned, edges, width, *, budget):
    first, past = divider.plan.read_interval
    sites = (past - first) * width
    # Budget the mask unpack and every family used to bound the local extension.
    identities = tuple(dict.fromkeys(identity for plan in planned
                                    for identity in (plan.original_edge_id, plan.broad_edge_id)))
    if not budget.reserve(NativeCompartmentStage.GUARDED_MATERIAL_FACE_MASK,
                          8 * sites + 256 * len(identities), 8 * sites + 4096, retain=sites):
        return None
    parent = SimpleNamespace(first=first, material=_unpack(divider.material_mask_hex, (past-first, width)))
    return parent, tuple(edges[identity] for identity in identities)


def observe_guarded_material_faces(pixels, query, dividers, donor, stock_reference, edges, raw, resolutions,
                                   *, direction, budget, allow_cross_material=False):
    from .native_aperture_raster import _read_face_references

    plans = guarded_material_face_plans(dividers, edges, resolutions, direction, budget=budget,
                                        allow_cross_material=allow_cross_material)
    if not plans:
        return None
    radii, references = _read_face_references(pixels, query, donor, edges, raw, budget)
    attempts = []
    if all(reference is not None for reference in references) and radii[0] < radii[1]:
        traces = query.trace_positions_px
        planes = np.asarray(stock_reference.planes)
        for ordinal, planned in groupby(plans, key=lambda plan: plan.divider_ordinal):
            if budget.exhausted:
                break
            planned = tuple(planned)
            divider = dividers[ordinal - 1]
            inputs = guarded_face_core_inputs(divider, planned, edges, pixels.shape[1], budget=budget)
            if inputs is None:
                break
            parent, families = inputs
            core = extend_measured_material_at_traces(pixels, parent, families, planes,
                traces, radius=radii[0], work_budget=budget)
            observations = []
            if core is not None:
                group = guarded_face_identity(query, divider)
                for plan in planned:
                    if budget.exhausted:
                        break
                    observation = observe_native_material_face_connection(pixels, core, group,
                        edges[plan.original_edge_id], edges[plan.broad_edge_id], raw, references, query,
                        increasing_side_dark=plan.increasing_side_dark, work_budget=budget, guarded_divider=parent)
                    observations.append(observation)
            attempts.append(GuardedDividerFaceAttempt(ordinal, core is not None, tuple(observations)))
    return GuardedMaterialFaceRead(plans, references, tuple(attempts))
