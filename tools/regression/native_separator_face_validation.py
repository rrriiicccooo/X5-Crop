"""Replay the complete raw inputs used to extend an observed separator face."""

from x5crop.detection.photo_geometry.model import QueryPurpose
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentStage
from x5crop.detection.photo_geometry.native_separator_face_extension import (
    certified_separator_face_extensions,
    plan_original_separator_faces,
    replay_separator_face_extension,
    reserve_separator_face_group,
)
from x5crop.detection.photo_geometry.native_stock_partition import (
    reserve_stock_exterior_palettes, stock_exterior_palettes_supported,
)

from .native_compartment_validation import _RasterWorkReplay, _replay_stock_work


def replay_separator_face_stage(stage, stock, original_work, inputs, *, source_id, lane_id, source_shape):
    query = inputs.query
    if (original_work is None or stage.source_id != source_id or stage.lane_id != lane_id
            or stage.baseline_query_id != query.query_id or stage.source_shape != source_shape
            or stock.source_id != source_id or stock.lane_id != lane_id or stock.query_id != query.query_id
            or stock.source_shape != source_shape or stock.stock_reference != stage.reference):
        raise ValueError("separator face read left its original source, material or lane")
    work = _RasterWorkReplay(original_work)
    while work.next is not None and work.next.stage != NativeCompartmentStage.STOCK_EXTERIOR_PALETTE:
        earlier = work.next
        if earlier.stage in (NativeCompartmentStage.SEPARATOR_FACE_EXTENSION_PLAN,
                             NativeCompartmentStage.SEPARATOR_FACE_EXTENSION_READ,
                             NativeCompartmentStage.STOCK_STRIPE_PLAN):
            raise ValueError("separator face began outside its original work order")
        work.reserve(earlier.stage, earlier.value_visit_bound,
                     earlier.live_byte_bound - work.budget.retained_bytes, retain=earlier.new_retained_byte_bound)
    palettes = tuple((end.exterior.rgb_minimum, end.exterior.rgb_maximum) for end in stock.terminal_reads)
    if (palettes != stage.exterior_palettes or not stock_exterior_palettes_supported(palettes)
            or not reserve_stock_exterior_palettes(source_shape, query, work)):
        raise ValueError("separator faces lost their measured stock terminal palette preflight")
    measures = tuple(item for item in inputs.measurements if item.query.purpose == QueryPurpose.SEQUENCE_ANCHOR_WINDOW)
    prepared = plan_original_separator_faces(source_id, query, source_shape, inputs.sequence_edges,
                                             inputs.bands, measures, work, donor_budget=work.budget)
    if prepared is None:
        raise ValueError("separator face lost its admitted complete raw plan")
    donor, _, _, groups = prepared
    if stage.donor_band_id != donor.observation_id:
        raise ValueError("separator face changed its original stock donor")
    _replay_stock_work(donor, stage.reference, 0, stock, inputs, work, NativeCompartmentStage.BARRIER_REFERENCE)
    if tuple(read.plan for read in stage.reads) != tuple(plan for group in groups for plan in group):
        raise ValueError("separator face lost an original side or alternate ray")
    reads = iter(stage.reads)
    for group in groups:
        reserve_separator_face_group(group, stage.reference, work)
        batch = tuple(next(reads) for _ in group)
        shared = {(read.twice_median_rgb_hex, read.material_mask_hex) for read in batch}
        if len(shared) != 1:
            raise ValueError("opposite separator faces changed their common original source read")
        for read in batch:
            replay_separator_face_extension(read)
    installed = tuple(extension for band in inputs.bands for extension in band.native_face_extensions)
    expected = certified_separator_face_extensions(stage, stock)
    if not expected or installed != expected:
        raise ValueError("separator face qualification lost its exact independently measured divider")
    return work
