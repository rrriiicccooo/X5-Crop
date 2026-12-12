"""Replay positive-width separator evidence and its exact source work."""

import numpy as np

from x5crop.detection.photo_geometry.native_contact_separator import (
    _both_rails_reach_exterior, _distinct_scene_faces, _same_stock_full_core,
    admit_contact_separator_read, native_contact_separator_plans, reserve_contact_separator_plan,
    reserve_contact_separator_read, reserve_contact_stock_color,
)
from x5crop.detection.photo_geometry.native_contact_separator_model import NativeContactSeparatorRefutation
from x5crop.detection.photo_geometry.native_contact_source_faces import source_contact_scenes, verify_source_contact_face
from x5crop.detection.photo_geometry.native_material_direct_rails import (
    guarded_color_filter_facets, guarded_color_stripes, guarded_stock_color_masks,
    reserve_guarded_color_boundary, reserve_guarded_color_filter,
)
from x5crop.detection.photo_geometry.native_photo_material_membership import _unpack

from .guarded_raster_ordinal_validation import _GuardedReadReplay


def _original_codes(encoded, dtype, shape):
    size = int(np.prod(shape)) * np.dtype(dtype).itemsize
    if len(encoded) != 2 * size or encoded.strip("0123456789abcdef"):
        raise ValueError("contact separator changed its original RGB block")
    return np.frombuffer(bytes.fromhex(encoded), dtype=dtype).reshape(shape)


def _replay_local_color(saved, shape, planes, work, held):
    possible = _unpack(saved.possible_mask_hex, shape)
    classified = _unpack(saved.classified_mask_hex, shape)
    if np.any(classified & ~possible):
        raise ValueError("contact separator classification leaves its necessary original color mask")
    length, width = shape
    facets = len(planes)
    reserve_guarded_color_filter(work, length, width, facets, len(guarded_color_filter_facets(planes)), held_bytes=held)
    stripes = guarded_color_stripes(possible)
    live = reserve_contact_stock_color(work, length, width, facets, stripes, held)
    active_widths = {low: high - low for low, high, active in stripes if active.any()}
    columns = saved.numerical_boundary_columns
    if columns != tuple(sorted(set(columns))) or any(low not in active_widths for low in columns):
        raise ValueError("contact separator changed its paid numerical-boundary read")
    for low in columns:
        reserve_guarded_color_boundary(work, length, active_widths[low], facets, live)
    return classified


def _replay_read(read, plan, planes, work, held, maximum_gap):
    box = plan.source_box
    if read.local_stock_color is None:
        raise ValueError("contact separator omitted its original local classification")
    local = _replay_local_color(read.local_stock_color, (box.height, box.width), planes, work, held)
    if plan.measure_source_faces:
        if read.original_face_medians_hex:
            raise ValueError("contact separator stored fitted medians for original face sample evidence")
        measured = read.source_face_samples
        joined = None
        if measured is not None:
            connected = source_contact_scenes(plan, local)
            if connected is None:
                raise ValueError("original face samples lost their measured stock and scenes")
            stock, scenes, scene_ids, witnesses = connected
            if not all(verify_source_contact_face(plan, stock, scenes, scene, side, maximum_gap, samples)
                       for side, scene, samples in zip((-1, 1), scene_ids, measured, strict=True)):
                raise ValueError("contact separator changed an original signed face or scene connection")
            joined = stock, witnesses
    else:
        if read.source_face_samples is not None:
            raise ValueError("contact separator used original face samples outside its planned evidence")
        median_codes = _original_codes(read.original_face_medians_hex, "<u4",
                                       (box.height, box.width // plan.stride, 3))
        if np.any(median_codes > 2 * 65535):
            raise ValueError("contact separator omitted its original medians")
        joined = _distinct_scene_faces(plan, median_codes / 2.0, local)
    if joined is None:
        if read.core_stock_color is not None or read.original_rail_rgb_hex or read.refutation is not None:
            raise ValueError("contact separator read outside its independently supported faces")
        return None

    stock, scenes = joined
    lo, hi = plan.core_interval
    original = _original_codes(read.original_rail_rgb_hex, "<u2", (hi - lo, plan.source_shape[1], 3))
    saved = read.core_stock_color
    if saved is None:
        raise ValueError("contact separator omitted its original rail color measurement")
    possible, classified, columns = guarded_stock_color_masks(original, planes, work_budget=work, held_bytes=held,
        reserve_raster=lambda height, width, facets, stripes:
            reserve_contact_stock_color(work, height, width, facets, stripes, held))
    shape = original.shape[:2]
    if (not np.array_equal(possible, _unpack(saved.possible_mask_hex, shape))
            or not np.array_equal(classified, _unpack(saved.classified_mask_hex, shape))
            or columns != saved.numerical_boundary_columns):
        raise ValueError("contact separator changed its original rail color measurement")
    component = _same_stock_full_core(plan, stock, classified)
    continuation = None if component is None else _both_rails_reach_exterior(plan, original, component)
    if continuation is None:
        return None
    interval, anchor = continuation
    return NativeContactSeparatorRefutation(plan.source_id, plan.lane_id, plan.query_id, plan.contact_id,
        plan.shared_face.observation_id, tuple(face.observation_id for face in plan.left_faces),
        tuple(face.observation_id for face in plan.right_faces), interval, scenes, anchor)


def replay_native_contact_separators(ordered_shape, query, contacts, sequence_edges, broad_edges, measurements,
                                     occupancy, reference, maximum_gap, reads, work, *, minimum_photo_width=0):
    """Return only independently replayed refutations tied to original Contact IDs."""
    if not contacts or not broad_edges:
        if reads or work.next is not None:
            raise ValueError("contact separator retained work without an original scope")
        return {}
    parents = tuple(item for item in measurements if item.coverage.complete)
    if not reserve_contact_separator_plan(_GuardedReadReplay(work), query, contacts,
                                          sequence_edges, broad_edges, parents, occupancy):
        if reads or work.next is not None:
            raise ValueError("contact separator retained work after denied planning")
        return {}
    raw = {point.transition_id: point for parent in parents
           for point in (*parent.transitions, *parent.broad_material_transitions)}
    plans = native_contact_separator_plans(work.budget.source_id, query, ordered_shape, contacts,
        {edge.observation_id: edge for edge in sequence_edges}, broad_edges, raw, occupancy, maximum_gap,
        minimum_photo_width)
    planes = np.asarray(reference.planes)
    records = iter(reads)
    proofs = {}
    for proposed in plans:
        plan = admit_contact_separator_read(work.budget, proposed, planes, query, occupancy, minimum_photo_width)
        if plan is None:
            if proposed.measure_source_faces:
                continue
            break
        read = next(records, None)
        if read is None or read.plan != plan or read.reference != reference:
            raise ValueError("contact separator changed its complete original plans and stock reference")
        held = reserve_contact_separator_read(work, plan)
        proof = _replay_read(read, plan, planes, work, held, maximum_gap)
        if read.refutation != proof:
            raise ValueError("contact separator changed its original two-scene or exterior proof")
        if proof is not None:
            proofs[plan.contact_id] = proof
    if next(records, None) is not None or work.next is not None:
        raise ValueError("contact separator retained unregistered reads or unconsumed work")
    return proofs
