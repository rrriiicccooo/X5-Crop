"""Replay a native leading-side role refutation from its original parents."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import BoundaryAxis
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_contact_separator import (
    _both_rails_reach_exterior, _complete_stock_core, reserve_spectral_contact_core, reserve_spectral_contact_local,
    spectral_contact_core_preflight, spectral_contact_local_preflight,
)
from x5crop.detection.photo_geometry.native_interior_separator import (
    interior_separator_bands, interior_separator_occupied_cells, interior_start_witness,
    reserve_interior_separator_plan, select_interior_separator_plan,
)
from x5crop.detection.photo_geometry.native_leading_role_front import (
    leading_front_groups, leading_front_occupied_cells, leading_front_plans, replay_leading_front_scene,
    replay_leading_signed_front,
    reserve_leading_front_plans, reserve_leading_front_scene, reserve_leading_signed_front,
)
from x5crop.detection.photo_geometry.observation_types import SeparatorBandMeasurementBasis, SeparatorBandObservation
from x5crop.detection.photo_geometry.sequence_polarity_model import SequencePolarityProof

from .native_compartment_validation import _replay_stock_work
from .native_contact_separator_validation import _replay_core_color, _replay_spectral_color


def _replay_earlier_work(native_work, entry_stage):
    proof_start, = (index for index, step in enumerate(native_work.steps) if step.stage == entry_stage)
    work = NativeCompartmentBudget(native_work.source_id, native_work.lane_id,
        available_value_visits=native_work.available_value_visits,
        persistent_input_bytes=native_work.persistent_input_bytes,
        maximum_temporary_bytes=native_work.maximum_temporary_bytes)
    for step in native_work.steps[:proof_start]:
        if not work.reserve(step.stage, step.value_visit_bound, step.live_byte_bound - work.retained_bytes,
                            retain=step.new_retained_byte_bound):
            raise ValueError('leading photo role changed its earlier native source work')
    return work


def _validate_interior_separator(stage, native_work, lane, query, dimensions, edges, points, content, read_proof):
    raw = tuple(read_proof(band, SeparatorBandObservation) for band in lane['native_leading_role_raw_bands'])
    eligible = interior_separator_bands(raw, edges)
    work = _replay_earlier_work(native_work, NativeCompartmentStage.INTERIOR_SEPARATOR_PLAN)
    if not reserve_interior_separator_plan(work, edges, eligible, points, len(query.trace_positions_px)):
        raise ValueError("interior separator exceeded the original source reserve")
    selected = select_interior_separator_plan(dimensions, query, edges, eligible, points, work)
    if selected is None:
        raise ValueError("interior separator changed its original partial band")
    plan, donor = selected
    if donor.observation_id != stage.donor_band_id or len(stage.reads) != 1:
        raise ValueError("interior separator changed its original independent donor")
    read = stage.interior_separator_read
    inputs = SimpleNamespace(query=query, source_edges=edges, points=points)
    _replay_stock_work(donor, read.reference, 0, SimpleNamespace(source_shape=dimensions), inputs, work,
                       NativeCompartmentStage.BARRIER_REFERENCE)
    witness = None
    local_started = core_started = False
    if read.reference is not None:
        planes = np.asarray(read.reference.planes)
        cells = (interior_separator_occupied_cells(plan, query, content, work)
                 if spectral_contact_core_preflight(plan, planes, work) else None)
        if cells is not None and spectral_contact_core_preflight(plan, planes, work):
            plan = replace(plan, scene_cells=cells)
            core_started = True
            held = reserve_spectral_contact_core(plan, work)
            rgb, classified = _replay_core_color(read, plan, planes, work, held)
            core = _complete_stock_core(plan, classified)
            exterior = None if core is None else _both_rails_reach_exterior(plan, rgb, core)
            if exterior is not None and spectral_contact_local_preflight(plan, planes, work):
                local_started = True
                held = reserve_spectral_contact_local(plan, work)
                local = _replay_spectral_color(read.local_stock_color, plan, planes, core, work, held)
                witness = interior_start_witness(plan, core, exterior, local)
    if (read.plan != plan or read.witness != witness
            or not core_started and (read.core_stock_color is not None or read.original_rail_rgb_hex)
            or not local_started and read.local_stock_color is not None
            or work.work(work.retained_bytes) != native_work):
        raise ValueError("interior separator changed its native stock, scene, or source work")
    active_ids = {band["observation_id"] for band in lane["separator_bands"]}
    if stage.rejected_separator_band_ids.intersection(active_ids):
        raise ValueError("active phase topology reused a refuted separator band")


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
    dimensions = ((extent.width, extent.height) if query.boundary_axis == BoundaryAxis.X else
                  (extent.height, extent.width))
    if stage.interior_separator_read is not None:
        _validate_interior_separator(stage, native_work, lane, query, dimensions, edges, points, content, read_proof)
        return
    bands = tuple(read_proof(row, SeparatorBandObservation) for row in lane['separator_bands']
                  if row['measurement_basis'] == SeparatorBandMeasurementBasis.DIRECT_TRACE.value)
    work = _replay_earlier_work(native_work, NativeCompartmentStage.LEADING_ROLE_FRONT_PLAN)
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
