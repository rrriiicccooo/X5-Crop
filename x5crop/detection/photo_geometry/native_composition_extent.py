"""Use measured carrier margins to bound extrapolation in the delivered strip size."""

from dataclasses import replace
import math

from ...domain import FiniteInterval
from .model import BoundaryAxis
from .native_carrier_extent import CarrierExteriorRead, carrier_exterior_plan
from .native_scoped_carrier_extent import (
    HeightContinuation, ScopedCarrierExtentRead, continued_height_trace, scoped_carrier_extent_plan,
)
from .native_strip_height import (
    StripFrameProtection, StripHeightPlan, StripHeightRead, StripSlot, strip_protections, strip_reference,
)
from .template_output import common_h_output_footprint, reprotect_with_carrier
from .template_photo_frame_output_work import common_photo_output_work_bound


def _span(points, axis):
    values = tuple(p[axis] for p in points)
    return FiniteInterval(min(values), max(values))


def _sources(placement):
    for binding in placement.cross_fit.direct_bindings:
        for source in (binding, binding.native_continuity_constraint, binding.coarse_native_constraint,
                       placement.support_connection_for(binding.observation_id),
                       placement.support_protection_for(binding.observation_id)):
            if source is not None:
                yield source


def _contacts(placement, member, normal):
    """The projected frame and all registered raw contacts remain independent obligations."""
    span = _span(member.envelope.feasible_source_footprint, normal)
    lo, hi = span.minimum, span.maximum
    for source in _sources(placement):
        for interval in source.trace_position_intervals_px:
            lo = min(lo, interval.minimum - .5)
            hi = max(hi, interval.maximum + .5)
    return FiniteInterval(lo, hi)


def _rebuild(group, projections, item, carrier, size_proof, normal):
    if not isinstance(carrier, StripFrameProtection) and (
            carrier is None or carrier.top is None or carrier.bottom is None):
        return None
    try:
        drafts = tuple(reprotect_with_carrier(placement, projection, member, carrier,
            retained=_contacts(placement, member, normal))
            for placement, projection, member in zip(group, projections, item.members, strict=True))
        result = common_h_output_footprint(group, drafts, projections=projections,
                                          native_photo_output_size_proof=size_proof)
    except ValueError:
        return None
    return result if result.budget_supported else None


def _composition_cost(group, projections, item, ordinal):
    from .template_common_output import photo_frame_output_storage_bounds

    states = sum(len(p.states_for_frame(ordinal)) for p in projections)
    counts = [len(src.trace_position_intervals_px) for p in group for src in _sources(p)]
    work = 8192 + 1024*states + 256*sum(counts) + common_photo_output_work_bound(group, item.members)
    _, scratch = photo_frame_output_storage_bounds(len(group), 1, max(counts, default=0), 0)
    return work, scratch + 512*states


def _reserve(plan, group, projections, item, ordinal):
    work, scratch = _composition_cost(group, projections, item, ordinal)
    return replace(plan, composition_work=work, composition_scratch_bytes=scratch)


def _narrowed_output(group, projected, item, carrier, size_proof, axis, trace, normal):
    result = _rebuild(group, projected, item, carrier, size_proof, 1-axis)
    if result is None or _span(result.mandatory_source_footprint, axis) != trace:
        return None
    revised = _span(result.mandatory_source_footprint, 1-axis)
    if (revised.minimum <= normal.minimum or revised.maximum >= normal.maximum
            or revised.width < item.fixed_size.frame_height_px):
        return None
    return result


def _continue_height(batch, placements, projections, frame_indices, outputs, size_proof, visits, memory,
                     observe, reads, applied, dims, spans, normals):
    """Only extend already verified bodies into adjacent, previously unmeasured slots."""
    donors = {r.frame_ordinal: r.observation for r in reads if isinstance(r, ScopedCarrierExtentRead)
              and r.frame_ordinal in applied and r.observation.protected_normal_interval_px is not None}
    attempted = applied.union(r.frame_ordinal for r in reads)
    first = outputs[0]
    size, axis = first.fixed_size, int(first.width_axis == BoundaryAxis.Y)
    for i in sorted(range(len(outputs)), key=lambda i: -normals[i].width):
        ordinal = i + 1
        if normals[i].width <= size.output_height_px:
            break
        if ordinal in attempted or outputs[i].fixed_size != size or outputs[i].width_axis != first.width_axis:
            continue
        anchor = next((j for j in (ordinal-1, ordinal+1) if j in donors), None)
        if anchor is None:
            continue
        prior = donors[anchor]
        target = continued_height_trace(spans[i], size, prior)
        if target.minimum < -.5 or target.maximum > dims[1]-.5:
            continue
        plan = scoped_carrier_extent_plan(dims, target, batch.assessments[i], batch.scoped_exterior,
                                         neighbor=batch.assessments[anchor-1], prior=prior)
        if plan is None:
            continue
        group = tuple(placements[j] for j in frame_indices[i])
        if any(p.photo_frame_measurement_scope != batch.frame_scopes[i] for p in group):
            continue
        projected = tuple(projections[j] for j in frame_indices[i])
        cost = _composition_cost(group, projected, outputs[i], ordinal)
        plan = replace(plan, preserve_all_non_exterior=True,
                       height_continuation=HeightContinuation(normals[i], *cost))
        if plan.value_visit_bound > visits or plan.temporary_byte_bound > memory:
            continue
        observed = observe(first.width_axis, ordinal, anchor, plan, prior=prior)
        read = ScopedCarrierExtentRead(ordinal, anchor, plan, observed)
        reads.append(read)
        visits -= plan.value_visit_bound
        memory -= read.retained_byte_bound
        if observed.protected_normal_interval_px is None:
            continue
        carrier = StripFrameProtection(spans[i], observed.protected_normal_interval_px)
        result = _narrowed_output(group, projected, outputs[i], carrier, size_proof, axis, spans[i], normals[i])
        if result is not None:
            outputs[i] = result
            applied.add(ordinal)


def _refine_strip(batch, placements, projections, frame_indices, outputs, size_proof, visits, memory,
                  observe, reads, applied, dims, spans, normals):
    """A paid two-sided carrier locates the rails, never the other photos' limits."""
    donor = next((r for r in reads if r.frame_ordinal in applied), None)
    if donor is None:
        return
    reference = strip_reference(donor.observation)
    if reference is None:
        return
    rgb, depths, gap = reference
    first = outputs[0]
    size = first.fixed_size
    start, stop = donor.plan.source_trace_interval
    groups, slots = {}, []
    work = scratch = 0
    attempted = {r.frame_ordinal for r in reads}
    for ordinal, (indices, item, span, normal) in enumerate(zip(
            frame_indices, outputs, spans, normals, strict=True), 1):
        if ordinal in attempted or normal.width <= size.output_height_px:
            continue
        group = tuple(placements[j] for j in indices)
        projected = tuple(projections[j] for j in indices)
        scope = batch.frame_scopes[ordinal-1]
        if (item.fixed_size != size or item.width_axis != first.width_axis
                or any(p.photo_frame_measurement_scope != scope for p in group)):
            continue
        # Cover every legal long-axis position, including the full uncertainty
        # of the source column and the measured transition on either side.
        extra = size.maximum_width_px - span.width + gap
        a, b = math.floor(span.minimum - extra - .5), math.ceil(span.maximum + extra + .5) + 1
        if a < 0 or b > dims[1]:
            continue
        start, stop = min(a, start), max(b, stop)
        slots.append(StripSlot(ordinal, span, normal, (a, b)))
        groups[ordinal] = group, projected
        cost, peak = _composition_cost(group, projected, item, ordinal)
        work += cost
        scratch = max(scratch, peak)
    if not slots:
        return
    plan = StripHeightPlan(dims[0], (start, stop), rgb, depths, gap, tuple(slots), work, scratch)
    if plan.value_visit_bound > visits or plan.temporary_byte_bound > memory:
        return
    anchor = donor.frame_ordinal
    measurement = observe(first.width_axis, anchor, anchor, plan)
    used = []
    axis = int(first.width_axis == BoundaryAxis.Y)
    for slot, carrier in strip_protections(plan, measurement):
        i = slot.ordinal - 1
        result = _narrowed_output(*groups[slot.ordinal], outputs[i], carrier, size_proof, axis,
                                  slot.trace, slot.original_normal)
        if result is None:
            continue
        outputs[i] = result
        used.append(slot.ordinal)
    reads.append(StripHeightRead(anchor, anchor, plan, measurement, tuple(used)))
    applied.update(used)


def refine_common_height(batch, placements, projections, frame_indices, outputs, size_proof,
                         visits, memory, observe, reads, applied):
    """Measure the tallest excesses first. A failed read cannot change another photo."""
    from .direct_composition import inferred_cycle, raster_target
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    if (batch.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
            or any(o.enclosing_veto_indices or o.compartment_window is not None for o in outputs)):
        return
    first = outputs[0]
    axis = int(first.width_axis == BoundaryAxis.Y)
    extent, size = first.source_extent, first.fixed_size
    dims = (extent.height, extent.width)[::1-2*axis]
    spans = [_span(o.mandatory_source_footprint, axis) for o in outputs]
    normals = [_span(o.mandatory_source_footprint, 1-axis) for o in outputs]
    if any(not -.5 <= span.minimum < span.maximum <= length-.5
           for length, bounds in zip(dims, (normals, spans), strict=True) for span in bounds):
        return
    cycle = inferred_cycle(placements[0].sequence_fit)
    target = raster_target(first)
    if (max(cycle, max(v.width for v in spans)) > size.maximum_width_px
            or max(v.width for v in normals) > size.maximum_height_px):
        return
    if reads:
        _continue_height(batch, placements, projections, frame_indices, outputs, size_proof, visits, memory,
                         observe, reads, applied, dims, spans, normals)
        return

    for i in sorted(range(len(outputs)), key=lambda i: -normals[i].width):
        if normals[i].width <= target[1]:
            break
        indices = frame_indices[i]
        group = tuple(placements[j] for j in indices)
        projected = tuple(projections[j] for j in indices)
        scope = batch.frame_scopes[i]
        if any(p.photo_frame_measurement_scope != scope for p in group):
            continue
        adjacent = (batch.frame_scopes[i-1], batch.frame_scopes[i+1]) if 0 < i < len(outputs)-1 else ()
        plan = carrier_exterior_plan(dims, spans[i], normals[i], scope, adjoining=adjacent)
        if plan is None:
            continue
        plan = _reserve(plan, group, projected, outputs[i], i+1)
        if plan.value_visit_bound > visits or plan.temporary_byte_bound > memory:
            _refine_strip(batch, placements, projections, frame_indices, outputs, size_proof, visits, memory,
                          observe, reads, applied, dims, spans, normals)
            break
        observation = observe(first.width_axis, i+1, i+1, plan)
        read = CarrierExteriorRead(i+1, i+1, plan, observation)
        reads.append(read)
        visits -= plan.value_visit_bound
        memory -= read.retained_byte_bound
        rebuilt = _rebuild(group, projected, outputs[i], observation, size_proof, 1-axis)
        if rebuilt is None or _span(rebuilt.mandatory_source_footprint, axis) != spans[i]:
            continue
        refined = _span(rebuilt.mandatory_source_footprint, 1-axis)
        if (refined.width >= normals[i].width or refined.minimum < normals[i].minimum
                or refined.maximum > normals[i].maximum):
            continue
        outputs[i] = rebuilt
        applied.add(i+1)
