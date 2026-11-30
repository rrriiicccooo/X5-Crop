"""Conservative native feature enclosures; no peak, role or template choice."""
import math

import numpy as np

from ...domain import FiniteInterval
from .model import PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from .native_trace_bridge_measurement import decode_gradient_tail_mask
from .sequence_connection_model import SequenceConnectionBasis, SequenceConnectionConstraint
from .robust_line_fit import LINE_REGION_ARITHMETIC_EPSILON_PX


def _runs(mask):
    padded = np.empty(mask.size+2,dtype=np.uint8)
    padded[0] = padded[-1] = 0
    padded[1:-1] = mask
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    return changes[::2],changes[1::2]


def _row_enclosure(label_row,credible,tail,component,coordinate_start,projected,original):
    """Keep complete groups; only impossible whole groups may be excluded."""
    starts,stops = _runs(credible)
    prefix = np.empty(label_row.size+1,dtype=np.int64)
    prefix[0] = 0
    np.cumsum(label_row == component,out=prefix[1:])
    touched = prefix[stops] > prefix[starts]
    if np.any(touched & ((starts == 0) | (stops == label_row.size))):
        return None,None,'dense_group_unavailable'
    # The exact original group must survive at every registered point. A
    # larger hull must not hide a changed or cropped source measurement.
    for point in original:
        column = point.peak_source.source_coordinate_px-coordinate_start
        index = int(np.searchsorted(stops,column,side='right'))
        if (not 0 <= column < credible.size or not credible[column] or index >= starts.size
                or starts[index] > column or not touched[index]
                or point.physical_position_interval_px != FiniteInterval(
                    coordinate_start+int(starts[index])-.5,coordinate_start+int(stops[index])-.5)):
            return None,None,'source_context_conflict'
    lows = starts+coordinate_start-.5
    highs = stops+coordinate_start-.5
    compatible = (touched
        & (highs-projected.minimum >= -LINE_REGION_ARITHMETIC_EPSILON_PX)
        & (lows-projected.maximum <= LINE_REGION_ARITHMETIC_EPSILON_PX))
    selected = np.flatnonzero(compatible)
    if not selected.size:
        return None,None,'physical_domain_unavailable'
    first,last = int(selected[0]),int(selected[-1])
    physical = FiniteInterval(float(lows[first]),float(highs[last]))
    tail_starts,tail_stops = _runs(tail)
    overlapping = ((tail_starts < stops[last]) & (tail_stops > starts[first]))
    local = np.flatnonzero(overlapping)
    if not local.size:
        return None,None,'dense_localization_unavailable'
    if np.any(overlapping & ((tail_starts == 0) | (tail_stops == tail.size))):
        return None,None,'dense_localization_unavailable'
    # Includes every possible gradient half-height lobe, including observed
    # below-OR-threshold tails. No group or localization is clipped to the
    # parent's domain, and no maximum is selected inside these envelopes.
    localization = FiniteInterval(
        min(physical.minimum,coordinate_start+int(tail_starts[local[0]])-.5),
        max(physical.maximum,coordinate_start+int(tail_stops[local[-1]])-.5))
    return physical,localization,None


def enclosure_from_context(parent,request,measurements,batch,context):
    """Compute a complete conditional enclosure of one already-owned edge."""
    from .sequence_connections import SequenceConnectionAssessment
    failure,labels,credible,strips,starts,original,component,coordinate_start = context
    if failure is not None:
        return SequenceConnectionAssessment(parent.observation_id,failure,None)
    if parent.canonical_direction_degrees is None:
        return SequenceConnectionAssessment(parent.observation_id,'original_direction_unavailable',None)
    if any(not p.record_gradient_tail for p in batch.plans):
        raise ValueError('signal enclosure requires its independently measured gradient tails')
    low,high = request.trace_interval_px
    tails = np.concatenate(tuple(decode_gradient_tail_mask(strip,
        trace_interval_px=(max(low,strip.trace_start_px),min(high,strip.trace_stop_px))) for strip in strips),axis=0)
    by_trace = {}
    for point in original:
        by_trace.setdefault(point.trace_coordinate_px,[]).append(point)
    physical_rows,local_rows = [],[]
    slope = -math.tan(math.radians(parent.canonical_direction_degrees))
    radius = 0.
    for row,trace in enumerate(range(low,high)):
        physical,local,missing = _row_enclosure(labels[row],credible[row],tails[row],component,
            coordinate_start,parent.physical_line_region.project(float(trace)),by_trace.get(trace,()))
        failure = failure or missing
        if missing is not None:
            continue
        physical_rows.append(physical)
        local_rows.append(local)
        predicted = parent.canonical_position_px+slope*(trace-parent.reference_trace_px)
        radius = max(radius,abs(local.minimum-predicted),abs(local.maximum-predicted))
    if failure is not None:
        return SequenceConnectionAssessment(parent.observation_id,failure,None)
    measured = next(m for m in measurements if m.query.query_id == request.query_id)
    radius += SPEC.line_connection_allowance_px(measured.query.boundary_axis_scale_px_per_mm.maximum)
    constraint = SequenceConnectionConstraint(parent.observation_id,request.query_id,parent.transition_ids,
        parent.physical_line_region,tuple(range(low,high)),tuple(physical_rows),
        FiniteInterval(parent.canonical_position_px-radius,parent.canonical_position_px+radius),
        basis=SequenceConnectionBasis.CONNECTED_SIGNAL_ENCLOSURE,
        localization_enclosure_intervals_px=tuple(local_rows))
    try:
        constraint.physical_line_region
    except ValueError:
        return SequenceConnectionAssessment(parent.observation_id,'physical_domain_unavailable',None)
    return SequenceConnectionAssessment(parent.observation_id,None,constraint)
