"""Replay a native leading-side role refutation from its original parents."""

from types import SimpleNamespace

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_leading_role_front import (
    leading_front_groups, leading_front_occupied_cells, leading_front_plans, replay_leading_front_scene,
    replay_leading_signed_front,
    reserve_leading_front_plans, reserve_leading_front_scene, reserve_leading_signed_front,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis, SeparatorBandObservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof

from .native_compartment_validation import _replay_stock_work


def validate_leading_role_summary(stage, native_work, lane, measurement, extent, *, read_proof):
    polarity = read_proof(lane['sequence_polarity_views'], SequencePolarityProof)
    source = polarity.source
    if source is None or source.normalization_baseline is None:
        raise ValueError('leading photo role lost its original native polarity queries')
    query = source.normalization_baseline.query
    if ((stage.source_id, stage.lane_id, stage.source_extent, stage.query_id) !=
            (measurement['source_id'], lane['lane_id'], extent, query.query_id)):
        raise ValueError('leading photo role borrowed another source, lane or native query')
    content, = tuple(read_proof(row, ContentOccupancyObservationSet) for row in lane['native_leading_role_content']
                     if row['lane_id'] == stage.lane_id)
    native = (polarity.coherent_role_projection if polarity.coherent_role_projection is not None else
              (*polarity.baseline_observations, *(row.observation for row in polarity.edge_assessments
                                                if row.observation is not None)))
    edges = {edge.observation_id: edge for edge in native}
    points = {point.transition_id: point for parent in source.measurements if parent.coverage.complete
              for point in parent.transitions}
    bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane['separator_bands']
                  if row['measurement_basis'] == SeparatorBandMeasurementBasis.DIRECT_TRACE.value)
    dimensions = ((extent.width, extent.height) if query.boundary_axis == BoundaryAxis.X else
                  (extent.height, extent.width))
    proof_start, = (index for index, step in enumerate(native_work.steps)
                    if step.stage == NativeCompartmentStage.LEADING_ROLE_FRONT_PLAN)
    work = NativeCompartmentBudget(native_work.source_id, native_work.lane_id,
        available_value_visits=native_work.available_value_visits,
        persistent_input_bytes=native_work.persistent_input_bytes,
        maximum_temporary_bytes=native_work.maximum_temporary_bytes)
    for step in native_work.steps[:proof_start]:
        if not work.reserve(step.stage, step.value_visit_bound, step.live_byte_bound - work.retained_bytes,
                            retain=step.new_retained_byte_bound):
            raise ValueError('leading photo role changed its earlier native source work')
    groups = leading_front_groups(edges, query.trace_positions_px)
    if not groups or not reserve_leading_front_plans(work, edges, bands, points, len(query.trace_positions_px), groups):
        raise ValueError('leading photo role exceeded its original planning allowance')
    donor, plans = leading_front_plans(dimensions, query, edges, bands, points, groups)
    if donor is None or stage.donor_band_id != donor.observation_id:
        raise ValueError('leading photo role borrowed a different original film band')
    donor_input = SimpleNamespace(query=query, source_edges=edges, points=points)
    donor_source = SimpleNamespace(source_shape=dimensions)
    records = iter(stage.reads)
    for plan in plans:
        cells = leading_front_occupied_cells(work, plan, query, content)
        if work.exhausted:
            break
        if not cells:
            continue
        if not reserve_leading_signed_front(work, plan):
            break
        current = next(records, None)
        if current is None or current.plan != plan:
            raise ValueError('leading photo role lost its ordered native probes')
        signed = replay_leading_signed_front(current)
        if signed is not None:
            _replay_stock_work(donor, current.stock_reference, 0, donor_source, donor_input, work,
                               NativeCompartmentStage.BARRIER_REFERENCE)
        if (signed is None or work.exhausted) and current.stock_reference is not None:
            raise ValueError('leading photo role has a film reference without a complete original read')
        measured_scene = (current.stock_reference is not None and reserve_leading_front_scene(
            work, plan, len(current.stock_reference.planes), len(cells)))
        if measured_scene != (current.material_mask_hex is not None) or not measured_scene and current.conflict_is_inside:
            raise ValueError('leading photo role used a scene without its original measurement')
        if measured_scene:
            replay_leading_front_scene(current, signed, cells)
        if work.exhausted:
            break
    if next(records, None) is not None or work.work(work.retained_bytes) != native_work:
        raise ValueError('leading photo role changed its complete original work or source reads')
