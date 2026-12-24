"""Use measured carrier margins to bound extrapolation in the delivered strip size."""

from dataclasses import replace

from ...domain import FiniteInterval
from .model import BoundaryAxis
from .native_carrier_extent import CarrierExteriorRead, carrier_exterior_plan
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
    if carrier is None or carrier.top is None or carrier.bottom is None:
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


def _reserve(plan, group, projections, item, ordinal):
    from .template_common_output import photo_frame_output_storage_bounds

    states = sum(len(p.states_for_frame(ordinal)) for p in projections)
    counts = [len(src.trace_position_intervals_px) for p in group for src in _sources(p)]
    work = 8192 + 1024*states + 256*sum(counts) + common_photo_output_work_bound(group, item.members)
    _, scratch = photo_frame_output_storage_bounds(len(group), 1, max(counts, default=0), 0)
    return replace(plan, composition_work=work, composition_scratch_bytes=scratch + 512*states)


def refine_common_height(batch, placements, projections, frame_indices, outputs, size_proof,
                         visits, memory, observe):
    """Measure the tallest excesses first. A failed read cannot change another photo."""
    from .direct_composition import inferred_cycle, raster_target
    from .template_photo_frame_collection import PhotoFrameInterpretationScope

    reads, applied = [], set()
    if (batch.interpretation_scope != PhotoFrameInterpretationScope.RESOLVED_PHASE
            or any(o.enclosing_veto_indices or o.compartment_window is not None for o in outputs)):
        return reads, applied
    first = outputs[0]
    axis = int(first.width_axis == BoundaryAxis.Y)
    extent, size = first.source_extent, first.fixed_size
    dims = (extent.height, extent.width)[::1-2*axis]
    spans = [_span(o.mandatory_source_footprint, axis) for o in outputs]
    normals = [_span(o.mandatory_source_footprint, 1-axis) for o in outputs]
    if any(not -.5 <= span.minimum < span.maximum <= length-.5
           for length, bounds in zip(dims, (normals, spans), strict=True) for span in bounds):
        return reads, applied
    cycle = inferred_cycle(placements[0].sequence_fit)
    target = raster_target(first)
    if (max(cycle, max(v.width for v in spans)) > size.maximum_width_px
            or max(v.width for v in normals) > size.maximum_height_px):
        return reads, applied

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
    return reads, applied
