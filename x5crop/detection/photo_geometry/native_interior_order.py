"""Preserve one unobserved position inside an otherwise measured photographic sequence."""

from dataclasses import dataclass, replace
import math

from ...domain import FiniteInterval
from .native_compartment_work import NativeCompartmentStage as Stage
from .native_guarded_scene_rays import GuardedSceneRay
from .native_neighboring_stock import StockRailAnchor, measure_stock_chains
from .native_interior_size import InteriorSizeRead, measure_interior_size
from .native_interior_divider import entry_conflict
from .native_interior_terminal import InteriorEndRead, interior_end_conflict, measure_interior_end
from .native_interior_field import InteriorFieldRead, measure_interior_field
from .native_tapered_terminal import StockEndRead, exterior_conflict, measure_stock_ends


@dataclass(frozen=True, slots=True)
class InteriorProbePlan:
    ordinal: int
    runs: tuple[tuple[int, int], ...]
    spans: tuple[tuple[int, int], ...]
    cores: tuple[tuple[int, int], ...]
    maximum_gap_px: float
    maximum_width_px: float

    def __post_init__(self):
        i = self.ordinal-2
        if (type(self.ordinal) is not int or not 0 < i < len(self.runs)-1 or len(self.spans) != len(self.runs)+1
                or len(self.cores) != len(self.spans) or not 0 < self.maximum_gap_px < self.maximum_width_px
                or not math.isfinite(self.maximum_width_px)
                or self.spans[:i] != self.runs[:i] or self.spans[i+2:] != self.runs[i+1:]
                or (self.spans[i][0], self.spans[i+1][1]) != self.runs[i]
                or self.spans[i][1]-self.spans[i][0] != self.spans[i+1][1]-self.spans[i+1][0]
                or any((b-a > self.maximum_gap_px) != (j == i) for j, (a, b) in enumerate(self.runs))
                or any(b >= c for (_, b), (c, _) in zip(self.spans, self.spans[1:]))
                or any(not a < x < y < b for (a, b), (x, y) in zip(self.spans, self.cores, strict=True))):
            raise ValueError("interior order lost the complete runs or the measured stock probes")

    def applies_to(self, fits):
        from .template_model import SeparatorRelation
        return bool(fits) and all(f.template.direction == 1 and f.template.count == len(self.spans)+1
            and (f.calibrated_nominal_grid_fit_state is None or f.calibrated_nominal_grid_fit_state.paired_advance is None)
            and max(f.template.frame_width_px.maximum, f.pitch_fit.frame_width_px.maximum) <= self.maximum_width_px
            and max(f.template.gap_prior_px.maximum, f.pitch_fit.gap_interval_px.maximum) <= self.maximum_gap_px
            and f.template.pitch_px.maximum-f.template.frame_width_px.minimum <= self.maximum_gap_px
            and all(not isinstance(r, SeparatorRelation) or not r.is_measured
                    or r.signed_gap_interval_px.maximum <= self.maximum_gap_px for r in f.adjacency_relations)
            for f in fits)

    def observed_neighbors(self, ordinal):
        """Only complete runs with photos on both sides constrain an original assignment."""
        if ordinal == self.ordinal:
            return None, None
        left = self.spans[ordinal-2][0]-.5 if ordinal > 1 and ordinal-1 != self.ordinal else None
        right = self.spans[ordinal-1][1]-.5 if ordinal <= len(self.spans) and ordinal+1 != self.ordinal else None
        return left, right

    @property
    def width_controls(self):
        # Use two measured, successive interior photos before the reserve.
        # Never let late, shared contacts select another pair by its result.
        return ((2, 0), (3, 1)) if self.ordinal > 3 else ()

    @property
    def complete_runs(self):
        # The two probes carry the same full uncertainty, not two cuts.
        i = self.ordinal-2
        return (*self.runs[:i], self.runs[i], *self.runs[i:])


@dataclass(frozen=True, slots=True)
class InteriorOrderRead:
    plan: InteriorProbePlan
    anchors: tuple[StockRailAnchor, ...]
    original_cells: tuple[str, ...]
    chains: tuple[tuple[GuardedSceneRay, ...], ...]
    reverse: tuple[tuple[GuardedSceneRay, ...], ...]
    size: InteriorSizeRead | None = None
    terminals: tuple[StockEndRead, ...] = ()
    transverse_end: InteriorEndRead | None = None
    field: InteriorFieldRead | None = None

    @property
    def local_limit(self):
        return None if self.transverse_end is None else self.transverse_end.local_limit

    def __post_init__(self):
        n = len(self.plan.spans)+1
        expected = tuple(i for i in range(1, n+1) if i != self.plan.ordinal)
        orders = self.chains+self.reverse
        sites = tuple(r for row in orders for r in row)
        if self.field is not None:
            scan = self.field.protection
            if (self.local_limit is None or len(self.terminals) != 1 or self.terminals[0].face is None
                    or self.size is None or not self.size.complete
                    or scan is not None and (scan.reserved != self.plan.ordinal or len(scan.intervals) != n
                        or scan.terminals != (self.terminals[0].edge_id, self.local_limit.edge_id)
                        or scan.height != self.size.height.measured_height_px
                        or scan.height_ids != self.size.height.observation_ids)):
                raise ValueError("measured scan changed its original order, ends or height")
            if scan is not None:
                first, past = self.plan.runs[self.plan.ordinal-2]
                length = scan.intervals[self.plan.ordinal-1][0]
                if length.minimum > first-.5 or length.maximum < past-.5:
                    raise ValueError("an unobserved position must keep the complete measured dark run")
        if self.transverse_end is not None and (len(self.terminals) != 1 or self.terminals[0].face is None
                or self.terminals[0].high == self.transverse_end.high):
            raise ValueError("a transverse terminal needs a separate signed proof at the opposite end")
        if self.terminals and (self.size is None or not self.size.complete
                or tuple(t.high for t in self.terminals) != tuple(sorted({t.high for t in self.terminals}))
                or any(t.face is not None and t.face.photo_contact is not None for t in self.terminals)):
            raise ValueError("a scanner end cannot supply an inferred photo edge")
        if (self.size is not None and not self.plan.width_controls
                or len(self.anchors) != n-1 or len(self.chains) != 2 or len(self.reverse) != 2
                or len(self.original_cells) < len(sites)
                or any(tuple(r.ordinal for r in row) != expected for row in orders)
                or any(not r.separate_from_stock for r in sites)
                or len({r.scene_parent_id for r in sites}) != len(sites)
                or len({r.cell for r in sites}) != len(sites)
                or any(a.trace == b.trace or not (a.cell.right <= b.cell.left or b.cell.right <= a.cell.left
                        or a.cell.bottom <= b.cell.top or b.cell.bottom <= a.cell.top)
                       for pair in (self.chains, self.reverse) for a, b in zip(*pair, strict=True))):
            raise ValueError("reserved interior needs independent orders from both ends and no invented picture")


def interior_probe_plan(runs, windows, template, shape, short, work):
    """Use the donor length only to locate two probes. Neither probe is a photo boundary."""
    if template.direction != 1 or template.count < 5 or len(runs) != template.count-2 or not windows:
        return None
    cost = 4096+128*len(runs)*(1+len(windows))
    if not work.reserve(Stage.STOCK_STRIPE_PLAN, cost, 2*cost, retain=cost):
        return None
    width = template.frame_width_px
    maximum = max(template.gap_prior_px.maximum, template.pitch_px.maximum-width.minimum)
    donors = [(a, b) for a, b in runs if all(a <= x < y <= b for _, x, y in windows)]
    long = [i for i, (a, b) in enumerate(runs) if b-a > maximum]
    if (not 0 < maximum < width.maximum or len(long) != 1 or not 0 < long[0] < len(runs)-1 or len(donors) != 1
            or any(b >= c for (_, b), (c, _) in zip(runs, runs[1:]))
            or runs[0][0] < width.minimum or runs[-1][1] > shape[0]-width.minimum):
        return None
    i = long[0]
    first, past = runs[i]
    size = donors[0][1]-donors[0][0]
    if (not 4*short <= size <= maximum or not width.minimum+2*size <= past-first <= width.maximum+2*maximum
            or any(b-a < 4*short for a, b in runs)):
        return None
    spans = (*runs[:i], (first, first+size), (past-size, past), *runs[i+1:])
    cores = tuple((a+short, b-short) for a, b in spans)
    if not any(all(a <= x < y <= b for _, x, y in windows) for a, b in cores):
        return None
    return InteriorProbePlan(i+2, runs, spans, cores, maximum, width.maximum)


def measure_interior_order(source, shape, query, occupancy, template, stock, plan, walls, blocks,
                           inventory, kernels, work, replay, *, partition, cross_traces, hull,
                           stripe_intervals, stripe_medians, minimum_length, edges, raw, fields):
    guard = kernels[0]//2
    windows = tuple((a+guard, b-guard) for a, b in zip(
        (0, *(y for _, y in plan.cores)), (*(x for x, _ in plan.cores), shape[0]), strict=True))
    measured = measure_stock_chains(source, shape, query, occupancy, template, stock, plan.cores, walls, blocks,
        inventory, kernels, work, replay, windows, interior=plan)
    if measured is None:
        return None
    size = measure_interior_size(source, shape, query, template, stock, plan, walls, fields, partition, inventory,
        kernels, measured.rail_limits, cross_traces, hull, stripe_intervals, stripe_medians, minimum_length, work,
        None if replay is None else replay.size, edges=edges, raw=raw)
    order = InteriorOrderRead(plan, measured.anchors, measured.samples, measured.chains, measured.reverse, size)
    ends = measure_stock_ends(source, shape, query, template.frame_width_px.minimum, edges, raw, stock,
        measured.rail_limits, kernels, order.chains, work, replay, interior=order)
    if not ends:
        return order
    order = replace(order, terminals=ends)
    transverse = measure_interior_end(source, shape, query, order, edges, raw, stock, measured.rail_limits,
        kernels, work, None if replay is None else replay.transverse_end)
    if transverse is None:
        return order
    order = replace(order, transverse_end=transverse)
    field = measure_interior_field(source, shape, query, template, order, walls, partition, cross_traces,
                                  kernels, work, None if replay is None else replay.field)
    if source is None and (replay is None or field != replay.field):
        raise ValueError("measured scan changed a wall connection, border or visible extent")
    return replace(order, field=field) if field is not None else order


def refute_observed_wall(order, roles, fits, edges, guard, limit, length):
    """A persistent anchor must not cross a fully observed neighboring stock band."""
    from .native_material_compartments import refute_material_compartment_role
    from .template_model import SequenceBindingUse

    plan = order.plan
    conflict, spent = entry_conflict(order, roles, fits, edges, guard, limit)
    if conflict is not None:
        return conflict, spent
    conflict, charge = interior_end_conflict(order.transverse_end, roles, fits, edges, guard, limit-spent, length)
    spent += charge
    if conflict is not None:
        return conflict, spent
    for read in order.terminals:
        index = len(fits[0].role_bindings)-1 if read.high else 0
        edge = edges.get(read.edge_id)
        if read.face is None or edge is None or edge.physical_line_region is None:
            continue
        cost = (256+32*len(edge.physical_line_region.vertices))*(2+len(fits))
        if spent+cost > limit:
            return None, spent
        spent += cost
        fact = exterior_conflict((read.face,), roles.compartments, index, edge,
            tuple(f.role_bindings[index] for f in fits), guard, fits)
        if fact is not None:
            return fact, spent
    for index, binding in enumerate(fits[0].role_bindings):
        if binding is None:
            continue
        ordinal = index//2+1
        left, right = plan.observed_neighbors(ordinal)
        if left is None and right is None:
            continue
        # Both positions are outer edges of *whole* measured runs. The
        # retained wall contacts can only expand the permitted domain.
        span = binding.full_position_interval_px
        if not (left is not None and span.maximum < left-guard
                or right is not None and span.minimum > right+guard):
            continue
        edge = edges.get(binding.observation_id)
        if edge is None or edge.physical_line_region is None:
            continue
        traces = roles.compartments[ordinal-1].original_trace_bounds
        cost = 64*(1+len(traces)+len(edge.transition_ids))*(2+len(fits))
        if spent+cost > limit:
            break
        spent += cost
        variants = tuple(f.role_bindings[index] for f in fits)
        if (edge.observation_id != binding.observation_id
                or len(edge.transition_ids) != len(edge.trace_coordinates_px)
                or any((site := roles.positions_by_transition.get(k)) is None or site[0] != t
                       for k, t in zip(edge.transition_ids, edge.trace_coordinates_px, strict=True))
                or any(
                not b or b.use != SequenceBindingUse.PHASE_ANCHOR or b.observation_id != binding.observation_id
                for b in variants)):
            continue
        # Never constrain the side next to an unobserved slot.
        limits = {t: FiniteInterval(min(bounds.minimum, -.5 if left is None else left),
                                    max(bounds.maximum, length-.5 if right is None else right))
                  for t, bounds in traces}
        fact = refute_material_compartment_role(roles.compartments, 1, index, edge,
            roles.raw_positions_for(edge), variants, native_transition_guard_px=guard,
            wall_limits=limits, model_positions=tuple(f.model_full_role_intervals_px[index] for f in fits),
            require_wall_limits=True)
        if fact is not None and (left is not None and fact.native_position.maximum < left-guard
                                 or right is not None and fact.native_position.minimum > right+guard):
            return fact, spent
    return None, spent
