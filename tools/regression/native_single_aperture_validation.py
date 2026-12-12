"""Replay an independent aperture from the original registration and pixel reads."""

import numpy as np

from x5crop.detection.evidence.content_occupancy_model import ContentOccupancyObservationSet
from x5crop.detection.photo_geometry.model import BoundaryAxis, PHOTO_BOUNDARY_MEASUREMENT_SPEC as SPEC
from x5crop.detection.photo_geometry.native_aperture_raster import stock_reference_sampling
from x5crop.detection.photo_geometry.native_compartment_work import NativeCompartmentBudget, NativeCompartmentStage
from x5crop.detection.photo_geometry.native_film_material import NativeFilmMaterialCore, paired_stock_color_planes
from x5crop.detection.photo_geometry.native_photo_material_membership import _unpack
from x5crop.detection.photo_geometry.native_scanner_stock_partition import scanner_stock_wall
from x5crop.detection.photo_geometry.native_separator_face_extension import _original_face
from x5crop.detection.photo_geometry.native_single_aperture import (
    earlier_aperture_cannot_be_complete,
    earlier_aperture_width,
    earlier_clearance_work,
    earlier_source_faces,
    opaque_plate_bounds,
    plan_single_aperture,
    reserve_single_aperture_contacts,
    single_aperture_contact_read,
    single_aperture_output_authority,
    _uniform_rows,
)
from x5crop.detection.photo_geometry.native_terminal_exterior_prefix import (
    terminal_exterior_extent,
    terminal_exterior_preflight,
    terminal_exterior_read_interval,
)
from x5crop.detection.photo_geometry.native_terminal_stock_faces import _dense_terminal_stock_color
from x5crop.io.tiff import read_tiff
from x5crop.run_local_identity import source_identity_scope

from .native_compartment_validation import _registered_raster_inputs
from .native_scanner_stock_validation import _raw_rgb


def _verify_earlier_source(evidence, profiles, query, original_edges, original, stock, scanner, template, work):
    plan = evidence.plan.terminal
    _, short = plan.source_shape
    stop = evidence.earlier_stop
    if not work.reserve(NativeCompartmentStage.STOCK_EXTERIOR_PALETTE,
                        *earlier_clearance_work(stop, short, len(query.trace_positions_px))):
        raise ValueError("single aperture earlier source read exceeded its original reserve")
    if not plan.increasing:
        profiles = profiles[::-1]
    intervals = evidence.scanner_intervals
    scale = query.boundary_axis_scale_px_per_mm.maximum
    window = SPEC.local_window_px(scale)
    previous = 0
    for first, last in intervals:
        if (not previous <= first <= last-window or last > stop
                or not np.all(profiles[first:last] == scanner)):
            raise ValueError("single aperture scanner intervals lost their original exact palette")
        previous = last
    plate = evidence.opaque_plate
    if plate is not None:
        first, last = plate.interval
        outside = (next((span for span in reversed(intervals) if span[1] <= first), None),
                   next((span for span in intervals if last <= span[0]), None))
        traces = query.trace_positions_px
        if (outside[0] is None or outside[1] is None or not intervals or intervals[0][0] != 0
                or not 0 <= first < last <= stop or last-first < template.frame_width_px.maximum
                or max(traces[0], short-(traces[-1]+1)) >= template.frame_height_px.minimum
                or not np.all(profiles[first:last] == stock)
                or opaque_plate_bounds(profiles, query, plate.interval, *outside,
                    earlier_source_faces(query, original_edges, original, plan), scanner, stock) != plate):
            raise ValueError("single aperture opaque carrier lost its real scanner contacts")
    width = earlier_aperture_width(stop, intervals, plate)
    if (width != evidence.earlier_possible_photo_width_px
            or not earlier_aperture_cannot_be_complete(width, short, scale, template.frame_width_px)):
        raise ValueError("single aperture left a competing complete photo in the earlier source domain")


def validate_single_aperture(evidence, lane, measurement, compiled, receipt, *, read_proof):
    data = _registered_raster_inputs(evidence, lane, read_proof)
    query = data.query
    source_id, lane_id = measurement["source_id"], lane["lane_id"]
    extent = measurement["source_extent"]
    shape = ((extent["width"], extent["height"]) if query.boundary_axis == BoundaryAxis.X
             else (extent["height"], extent["width"]))
    occupancy, = (read_proof(row, ContentOccupancyObservationSet)
                  for row in lane["native_raster_content"] if row["lane_id"] == lane_id)
    original, template = data.points, compiled.template_spec
    sequence, broad = data.sequence_edges, data.broad_edges
    edges = {item.observation_id: item for item in (*sequence, *broad)}
    if receipt is None:
        raise ValueError("single aperture has no work from its original source")
    work = NativeCompartmentBudget(source_id, lane_id, available_value_visits=receipt.available_value_visits,
        persistent_input_bytes=receipt.persistent_input_bytes, maximum_temporary_bytes=receipt.maximum_temporary_bytes)
    planned = plan_single_aperture(source_id, shape, query, sequence, broad, data.broad_resolutions,
                                    data.raw_bands, original, occupancy, template, work)
    if planned != (evidence.plan,):
        raise ValueError("single aperture changed its only registered source plan")
    selected, = planned
    plan, box = selected.terminal, selected.scan_box
    normal, short = shape
    traces = query.trace_positions_px
    ray_index = {y:i for i,y in enumerate(traces)}
    pixels = _raw_rgb(evidence.original_trace_rgb_hex, (normal, len(traces)))
    donor = next(item for item in data.raw_bands if item.observation_id == selected.donor_id)
    windows = stock_reference_sampling(shape, donor, edges, original, traces, 0)
    if windows is None or not work.reserve(NativeCompartmentStage.BARRIER_REFERENCE, windows[1], windows[2],
                                          retain=windows[3]):
        raise ValueError("single aperture donor lost its original sampled stock")
    cores = tuple(NativeFilmMaterialCore(left, right, y, (first, past),
        tuple(tuple(map(int, pixel)) for pixel in pixels[first:past, ray_index[y]]))
        for left, right, y, first, past in windows[0])
    stock_colors = {color for core in cores for color in core.transverse_median_rgb}
    if len(stock_colors) != 1 or cores != evidence.reference.cores or evidence.reference.radius_px != 0:
        raise ValueError("single aperture donor color changed from the original stock profile")
    stock, = stock_colors
    planes = paired_stock_color_planes(np.array([pixel for core in cores for pixel in core.transverse_median_rgb], float))
    if planes != evidence.reference.planes:
        raise ValueError("single aperture donor color faces changed from the measured stock")
    lo, hi = plan.outer_read_interval
    cap_profiles = pixels[lo:hi, [ray_index[ray.trace_px] for ray in plan.outer_face.rays]].transpose(1, 0, 2)
    scale = query.boundary_axis_scale_px_per_mm.maximum
    exterior = terminal_exterior_preflight(plan, cap_profiles, scale, work)
    if exterior is None or not work.reserve(NativeCompartmentStage.TERMINAL_FULL_EXTERIOR,
                                            exterior[1], exterior[2], retain=exterior[3]):
        raise ValueError("single aperture exterior lost its original trace preflight")
    interval = exterior[0]
    cap = _raw_rgb(evidence.exterior.original_rgb_hex, (interval[1]-interval[0], short))
    scanner_front = terminal_exterior_extent(plan, edges[plan.outer_face.observation_id], cap, interval, scale)
    if (not np.array_equal(cap[:, traces], pixels[slice(*interval)])
            or scanner_front is None or scanner_front != evidence.exterior.measured_front):
        raise ValueError("single aperture changed its true scanner exterior")
    scanner, position = scanner_front
    if not reserve_single_aperture_contacts(work, selected, len(traces), len(planes)):
        raise ValueError("single aperture contact reads exceeded the original remaining work")
    left, right = selected.divider_interval
    original_divider = _raw_rgb(evidence.divider_raw_hex, (right-left, short))
    wall = scanner_stock_wall(query, shape, selected.divider_interval, original_divider, evidence.reference, scanner)
    if wall is None or not np.array_equal(original_divider[:, traces], pixels[left:right]):
        raise ValueError("single aperture stock divider lost its original complete wall")
    material = _unpack(evidence.material_mask_hex, (box.height, box.width))
    background = _unpack(evidence.scanner_mask_hex, (box.height, box.width))
    profile = pixels[box.top:box.bottom]
    planes = np.asarray(planes)
    for color, outside, raw, count in ((material, background, profile, traces),
            (material[left-box.top:right-box.top], background[left-box.top:right-box.top], original_divider, slice(None)),
            (material[interval[0]-box.top:interval[1]-box.top],
             background[interval[0]-box.top:interval[1]-box.top], cap, slice(None))):
        if (not np.array_equal(color[:, count], _dense_terminal_stock_color(raw, planes))
                or not np.array_equal(outside[:, count], np.all(raw == scanner, axis=2))):
            raise ValueError("single aperture labels contradict their original recorded RGB")
    read = single_aperture_contact_read(selected, query, profile, material, background, wall,
                                        _original_face(edges[selected.opening_id], original))
    if read != (evidence.coherent_terminal, evidence.opening_rays, evidence.earlier_stop):
        raise ValueError("single aperture original contacts do not attach to the same source photo")
    _verify_earlier_source(evidence, pixels, query, edges, original, stock, scanner, template, work)
    with source_identity_scope():
        proofs = single_aperture_output_authority(selected, query, edges, evidence.opening_rays,
                                                  evidence.coherent_terminal, position, template)
    if (proofs != (evidence.role_edges, evidence.protection) or work.work(work.retained_bytes) != receipt):
        raise ValueError("single aperture changed its native role edges or complete work")
    return evidence.protection, tuple(edge.observation_id for edge in evidence.role_edges)


def validate_single_aperture_source_pixels(source, lane, *, read_proof):
    """Compare compact dense certificates against the same actual source TIFF."""
    from x5crop.detection.photo_geometry.native_single_aperture import SingleApertureEvidence

    evidence = read_proof(lane["native_single_aperture"], SingleApertureEvidence)
    plan, box = evidence.plan.terminal, evidence.plan.scan_box
    raw, _, _ = read_tiff(source)
    ordered = raw if plan.width_axis == BoundaryAxis.Y else raw.transpose(1, 0, 2)
    if ordered.dtype != np.uint16 or ordered.shape != (*plan.source_shape, 3):
        raise ValueError("single aperture original TIFF shape or sample type changed")
    query = lane["sequence_polarity_views"]["source"]["normalization_baseline"]["query"]
    traces = tuple(query["trace_positions_px"])
    if not np.array_equal(ordered[:, traces], _raw_rgb(evidence.original_trace_rgb_hex, (len(ordered), len(traces)))):
        raise ValueError("single aperture recorded traces differ from the original TIFF")
    exterior = terminal_exterior_read_interval(plan, query["boundary_axis_scale_px_per_mm"]["maximum"])
    for interval, encoded in ((exterior, evidence.exterior.original_rgb_hex),
                              (evidence.plan.divider_interval, evidence.divider_raw_hex)):
        original = ordered[slice(*interval)]
        if not np.array_equal(original, _raw_rgb(encoded, original.shape[:2])):
            raise ValueError("single aperture recorded exterior or divider differs from the original TIFF")
    profile = ordered[box.top:box.bottom, box.left:box.right]
    material = _unpack(evidence.material_mask_hex, (box.height, box.width))
    background = _unpack(evidence.scanner_mask_hex, (box.height, box.width))
    scanner, _ = evidence.exterior.measured_front
    if (not np.array_equal(material, _dense_terminal_stock_color(profile, np.asarray(evidence.reference.planes)))
            or not np.array_equal(background, np.all(profile == scanner, axis=2))):
        raise ValueError("single aperture dense masks differ from the original TIFF")
    prefix = ordered if plan.increasing else ordered[::-1]
    if any(not _uniform_rows(prefix, first, past, 0, prefix.shape[1], scanner).all()
           for first, past in evidence.scanner_intervals):
        raise ValueError("single aperture prior scanner intervals differ from the original TIFF")
    plate = evidence.opaque_plate
    if plate is not None and not _uniform_rows(prefix, *plate.interval, traces[0], traces[-1]+1,
                                              evidence.reference.cores[0].transverse_median_rgb[0]).all():
        raise ValueError("single aperture opaque carrier differs from the original TIFF")
