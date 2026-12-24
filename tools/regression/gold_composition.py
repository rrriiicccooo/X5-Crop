"""Offline composition of exported TIFF cells. No results are inputs to detection."""

from __future__ import annotations

from collections import Counter
import math

import numpy as np

from x5crop.detection.photo_geometry.joint_axis_geometry import _intersect_joint_polygons
from x5crop.detection.photo_geometry.output_model import sampling_authority_bounds
from x5crop.domain import Box, WorkspaceExtent
from x5crop.geometry.affine import AffineCoordinateTransform
from x5crop.geometry.convex import clip_convex_polygon_to_bounds, convex_hull, signed_area

from .gold_boundary_features import intersection
from .gold_geometry import _canonical_gold_geometry, _has_frame_overlap


TARGET = 0.03
AXES = (("sequence_start", "sequence_end"), ("cross_low", "cross_high"))


def _clip(polygon, bounds):
    lo, top, hi, bottom = bounds
    rectangle = ((lo, top), (hi, top), (hi, bottom), (lo, bottom))
    if not polygon or not _has_frame_overlap(rectangle, polygon):
        return ()
    return clip_convex_polygon_to_bounds(polygon, bounds)


def _intersection(left, right):
    if not left or not right or not _has_frame_overlap(left, right):
        return ()
    return _intersect_joint_polygons(left, right)


def _area(polygon):
    return abs(signed_area(polygon)) if polygon else 0.0


def _margins(corners, bounds):
    """Projected gaps at both ends of each physical edge, in the final TIFF axes."""
    sides = {}
    imbalance = {}
    # Corners in physical order: low/start, low/end, high/start, high/end.
    for names, near, far in ((AXES[0], (0, 2), (1, 3)), (AXES[1], (0, 1), (2, 3))):
        delta = tuple(sum(corners[j][k] - corners[i][k] for i, j in zip(near, far)) for k in (0, 1))
        k = int(abs(delta[1]) > abs(delta[0]))
        sign = 1 if delta[k] > 0 else -1
        lengths = tuple(sign*(corners[j][k] - corners[i][k]) for i, j in zip(near, far))
        if min(lengths) <= 0:
            raise ValueError("opposite photo edges cross in the exported axes")
        for name, indices, inward in zip(names, (near, far), (sign, -sign), strict=True):
            side = k if inward > 0 else k+2
            gaps = tuple(inward*(corners[i][k]-bounds[side]) for i in indices)
            ratios = tuple(px/span for px, span in zip(gaps, lengths, strict=True))
            sides[name] = {
                "tiff_side": ("left", "top", "right", "bottom")[side],
                "minimum_px": min(gaps), "maximum_px": max(gaps), "mean_px": sum(gaps)/2,
                "minimum_ratio": min(ratios), "maximum_ratio": max(ratios), "mean_ratio": sum(ratios)/2,
                "within_target": min(gaps) >= 0 and max(ratios) <= TARGET,
            }
        first, second = (sides[name] for name in names)
        imbalance[names[0].split("_")[0]] = {
            unit: abs(first["mean_"+unit]-second["mean_"+unit]) for unit in ("px", "ratio")
        }
    if len({item["tiff_side"] for item in sides.values()}) != 4:
        raise ValueError("photo edges do not map uniquely to the TIFF sides")
    return sides, imbalance


def _neighbor_areas(own, others, area):
    """Count the union once. Separate intrinsic overlap from added neighbor content."""
    overlap = _intersection(*others) if len(others) == 2 else ()
    gross = sum(map(_area, others)) - _area(overlap)
    intrinsic = sum(_area(_intersection(own, other)) for other in others) - _area(_intersection(own, overlap))
    extra = max(0., gross-intrinsic)
    return {"area_px2": gross, "fraction": gross/area, "intrinsic_overlap_px2": intrinsic,
            "extra_area_px2": extra, "extra_fraction": extra/area}


def photo_composition(record: dict, report: dict) -> list[dict]:
    """Consume a validated report. Keep the physical ordinal even for a blank exposure."""
    if report["decision"]["status"] != "approved_auto":
        return []
    final = report["output"]["finalization"]
    if not final["frame_export_performed"]:
        return []
    gold = _canonical_gold_geometry(record["confirmed_geometry"])
    slots = gold["slots"]
    if final["official_tiff_count"] != len(slots):
        raise ValueError("composition requires one exported TIFF for each slot")
    affine = final["deskew_assessment"]["transform"]
    transform = AffineCoordinateTransform(
        tuple(tuple(row) for row in affine["matrix"]),
        WorkspaceExtent(**affine["source_extent"]), WorkspaceExtent(**affine["output_extent"]),
    )
    pool = {line["line_id"]: line for line in gold["boundary_pool"]}
    polygons = {frame["frame_index"]: convex_hull(tuple(map(tuple, frame["polygon_source_pixel_center_coordinates"])))
                for frame in gold["frames"]}
    corners = {}
    rows = []
    for i, (slot, box) in enumerate(zip(slots, final["final_boxes"], strict=True), 1):
        if slot["ordinal"] != i:
            raise ValueError("composition requires ordered gold slots")
        kind = slot["slot_kind"]
        row = {"frame_index": i, "slot_kind": kind, "final_box": box,
               "unavailable_reason": None, "neighbors": None}
        rows.append(row)
        ref = slot["reference_geometry"]
        if kind != "image":
            row["unavailable_reason"] = kind
            continue
        if ref["kind"] != "boundary_pair" or i not in polygons:
            raise ValueError("image slot has no corresponding gold polygon")
        pair = tuple(pool[ref[key]] for key in ("start_boundary_id", "end_boundary_id"))
        row["boundary_ids"] = [line["line_id"] for line in pair]
        lines = (*pair, *gold["shared_edges"])
        if any(line["review_basis"] != "directly_visible" for line in lines):
            row["unavailable_reason"] = "non_direct_edges"
            row["review_bases"] = [line["review_basis"] for line in lines]
            continue
        corners[i] = tuple(transform.map_point(*map(float, intersection(h, w))) for h in gold["shared_edges"] for w in pair)

    for row, footprint in zip(rows, final["output_footprints"], strict=True):
        i = row["frame_index"]
        if i not in corners:
            continue
        box = Box(**row["final_box"])
        bounds = tuple(v-.5 for v in (box.left, box.top, box.right, box.bottom))
        authority = sampling_authority_bounds(Box(**footprint["sampling_authority_box"]), transform.source_extent)
        area = box.width*box.height

        def visible(ordinal):
            original = _clip(polygons[ordinal], authority)
            return _clip(tuple(transform.map_point(*p) for p in original), bounds)

        own = visible(i)
        sides, imbalance = _margins(corners[i], bounds)
        full = _area(tuple(transform.map_point(*p) for p in polygons[i]))
        equivalent = (math.sqrt(area/full)-1)/2
        cropped = any(item["minimum_px"] < 0 for item in sides.values()) or any(
            not (authority[0] <= x <= authority[2] and authority[1] <= y <= authority[3])
            for x, y in polygons[i])
        reasons = [name for name, side in sides.items() if side["maximum_ratio"] > TARGET]
        if cropped:
            reasons.append("cropped")
        row.update(sides=sides, imbalance=imbalance, photo_area_fraction=_area(own)/area,
                   area_equivalent_margin_ratio=equivalent,
                   area_equivalent_within_target=not cropped and area <= full*(1+2*TARGET)**2,
                   four_sides_within_target=not reasons, outside_target_reasons=reasons)
        # Never hop across a blank or an unmeasurable neighbor to find a better match.
        adjacent = [j for j in (i-1, i+1) if 1 <= j <= len(rows) and rows[j-1]["slot_kind"] != "blank_exposure"]
        if adjacent and all(j in corners for j in adjacent):
            row["neighbors"] = _neighbor_areas(own, [visible(j) for j in adjacent], area)
        else:
            row["neighbor_unavailable_reason"] = "unmeasured_neighbor" if adjacent else "no_adjacent_photo"
    return rows


def _distribution(values):
    samples = tuple(values)
    if not samples:
        return {"count": 0}
    return {"count": len(samples), "minimum": min(samples), "maximum": max(samples),
            "p50": float(np.median(samples)), "p90": float(np.percentile(samples, 90))}


def summarize_composition(records) -> dict:
    """Count actual exported slots, not proposal rectangles or unique source photos."""
    tasks = [r for r in records if r.get("photo_composition")]
    rows = [row for task in tasks for row in task["photo_composition"]]
    measured = [r for r in rows if r["unavailable_reason"] is None]
    neighbors = [r["neighbors"] for r in measured if r["neighbors"] is not None]
    # Area alone can conceal a wide single edge. Map back to TIFF axes
    # before comparing opposite sides, including reversed vertical strips.
    by_side = [{s["tiff_side"]: s["mean_ratio"] for s in r["sides"].values()} for r in measured]
    outside = [(1.-r["photo_area_fraction"]) * box.width * box.height for r in measured
               for box in (Box(**r["final_box"]),)]
    return {
        "target_margin_ratio": TARGET,
        "exported_task_count": len(tasks),
        "exported_source_count": len({r["source_sha256"] for r in tasks}),
        "output_slot_count": len(rows),
        "measurable_photo_count": len(measured),
        "unavailable_reasons": dict(Counter(r["unavailable_reason"] for r in rows if r["unavailable_reason"])),
        "four_sides_within_target_count": sum(r["four_sides_within_target"] for r in measured),
        "area_equivalent_within_target_count": sum(r["area_equivalent_within_target"] for r in measured),
        "outside_target_reasons": dict(Counter(reason for r in measured for reason in r["outside_target_reasons"])),
        "photo_area_fraction": _distribution(r["photo_area_fraction"] for r in measured),
        "outside_photo_area_px2": _distribution(outside),
        "outside_photo_area_sum_px2": math.fsum(outside),
        "widest_side_mean_ratio": _distribution(max(s.values()) for s in by_side),
        "widest_side_endpoint_ratio": _distribution(max(s["maximum_ratio"] for s in r["sides"].values())
                                                   for r in measured),
        "tiff_imbalance_ratio": {key: _distribution(abs(s[a]-s[b]) for s in by_side)
                                 for key, a, b in (("horizontal", "left", "right"), ("vertical", "top", "bottom"))},
        "area_equivalent_margin_ratio": _distribution(r["area_equivalent_margin_ratio"] for r in measured),
        "sides": {name: {"maximum_ratio": _distribution(r["sides"][name]["maximum_ratio"] for r in measured),
                         "within_target_count": sum(r["sides"][name]["within_target"] for r in measured)}
                  for pair in AXES for name in pair},
        "imbalance_ratio": {k: _distribution(r["imbalance"][k]["ratio"] for r in measured)
                            for k in ("sequence", "cross")},
        "neighbor_comparable_count": len(neighbors),
        "neighbor_area_at_least_one_percent_count": sum(n["fraction"] >= .01 for n in neighbors),
        "neighbor_extra_at_least_one_percent_count": sum(n["extra_fraction"] >= .01 for n in neighbors),
        "neighbor_area": {k: _distribution(n[k] for n in neighbors)
                          for k in ("area_px2", "fraction", "intrinsic_overlap_px2", "extra_area_px2", "extra_fraction")},
    }
