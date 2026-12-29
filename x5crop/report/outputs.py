from __future__ import annotations

import csv
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from ..app_info import REPORT_JSONL_NAME, SUMMARY_CSV_NAME


_REPORT_JSON = json.JSONEncoder(ensure_ascii=False, check_circular=False, separators=(",", ":"))
_LANE_MEASUREMENT_PATHS = (
    ("sequence_connections", "measurements"),
    ("sequence_polarity_views", "source", "measurements"),
    ("sequence_polarity_views", "source", "normalization_baseline"),
    ("contact_material_stage", "measurements"),
    ("contact_material_stage", "normal_baseline"),
    ("common_h_output", "photo_frame_cross", "scoped_exterior", "original_short_measurements"),
    ("common_h_output", "photo_frame_cross", "scoped_stock_front", "original_short_measurements"),
    ("photo_frame_output_work", "support_connection_evidence", "measurements"),
    ("independent_phase_review", "cross_runner_parent_context", "measurement_work", "contact_material_stage", "measurements"),
    ("independent_phase_review", "cross_runner_parent_context", "measurement_work", "contact_material_stage", "normal_baseline"),
)

# A None inside a schema path matches the entries in that list.
_LANE_PROOF_PATHS = (
    ("output_footprints", None),
    ("complete_phase_output", "common_outputs", None),
    ("complete_phase_output", "members", None, "output_footprints", None),
    ("complete_phase_output", "common_outputs", None, "members", None),
    ("base_cross_registration", "observations", None),
    ("independent_phase_review", "cross_runner_parent_context", "raw_cross_observations", None),
    ("contact_material_stage",),
    ("independent_phase_review", "cross_runner_parent_context", "measurement_work", "contact_material_stage"),
    ("common_h_output", "placements", None, "photo_frame_measurement_scope"),
    ("common_h_output", "placements", None, "photo_frame_measurement_scope", "domain", "lattice_input"),
    ("common_h_output", "placements", None, "sequence_fit"),
    ("common_h_output", "outer_placement", "sequence_fit"),
    ("common_h_output", "photo_frame_cross", "lattice_domain_input"),
    ("common_h_output", "photo_frame_cross", "lattice_domain_input", "fit"),
    ("common_h_output", "photo_frame_cross", "frame_scopes", None),
    ("common_h_output", "photo_frame_cross", "registrations", None),
    ("common_h_output", "photo_frame_cross", "registrations", None, "scope"),
    ("common_h_output", "photo_frame_cross", "assessments", None, "registration"),
    ("common_h_output", "photo_frame_cross", "assessments", None, "cross_input", "photo_frame_measurement_scope"),
    ("fixed_window_center_review", "parent_placement", "sequence_fit"),
    ("retained_adjacency_assessments", None, "fit"),
    ("phase_competition_scopes", None),
    ("phase_competition_scopes", None, "source_domain"),
    ("complete_phase_output", "scopes", None),
    ("complete_phase_output", "scopes", None, "source_domain"),
    ("complete_phase_output", "members", None, "admission", "source_domain"),
    ("complete_phase_output", "members", None, "local_fit"),
    ("complete_phase_output", "members", None, "phase_assessment", "best"),
    ("complete_phase_output", "members", None, "adjacency", "fit"),
    ("complete_phase_output", "members", None, "placement", "sequence_fit"),
    ("complete_phase_output", "members", None, "adjacency_propagation", "input_fit"),
    ("complete_phase_output", "guarded_enclosing", "groups", None, "leaves", None, "placement", "sequence_fit"),
    ("common_h_output", "placements", None, "global_lattice_authority"),
    ("template_alignment", "global_lattice_authority"),
    ("complete_phase_output", "members", None, "placement", "cross_fit"),
    ("complete_phase_output", "guarded_enclosing", "outputs", None),
    ("complete_phase_output", "guarded_enclosing", "outputs", None, "members", None),
    ("complete_phase_output", "guarded_enclosing", "groups", None, "leaves", None, "outputs", None),
    ("complete_phase_output", "guarded_enclosing", "groups", None, "leaves", None, "placement", "cross_fit"),
    ("complete_phase_output", "guarded_enclosing", "groups", None, "vetoes", None, "placement", "cross_fit"),
    ("independent_phase_review", "reviews", None, "cross_input", "top_bindings", None),
    ("independent_phase_review", "reviews", None, "cross_input", "bottom_bindings", None),
    ("independent_phase_review", "reviews", None, "cross_best"),
    ("independent_phase_review", "reviews", None, "placement", "cross_fit"),
    *(("complete_phase_output", "members", None, owner, field, None, "trace_coverage")
      for owner, field in (("phase_assessment", "adjacency_observation_coverage"),
                           ("adjacency", "coverage"))),
)
_MAX_PROOF_LIST_ENTRIES = 8192
_MAX_SHARED_ENCODINGS = 1024
_MAX_SHARED_ENCODING_BYTES = 64 * 1024 * 1024

# Only inspect raw readings at known fields. The list traversal is separate
# from proof sharing so a large raster cannot consume that budget.
_OPTICAL = ("native_divider_ordinals", "connected_optical")
_TEXTURE = (*_OPTICAL, "raster_texture")
_GUARDED = ("guarded_raster_ordinals",)
_ORDINALS = ("native_optical_ordinals",)
_SUPPORT = ("photo_frame_output_work", "support_connection_evidence")
_PARENT_WORK = ("independent_phase_review", "cross_runner_parent_context", "measurement_work")
_LANE_RASTER_PATHS = (
    ("raster_exterior", "optical", "prefixes", None),
    ("raster_exterior", "optical", "signed_masks", None),
    (*_OPTICAL, "divider_rgb_hex", None),
    (*_OPTICAL, "raster_stock_pairs", None, "material_hex"),
    ("primary_output_qualification", "scanner_stock_attempt", "proof", "extensions", None, "original_rgb_hex", None),
    (*_OPTICAL, "strip_scan", "entry_hex"),
    (*_OPTICAL, "first_strip_scene", "original_rgb_hex"),
    (*_OPTICAL, "sustained_stock", "original_cells", None),
    (*_OPTICAL, "paired_texture", "original_cells", None),
    (*_OPTICAL, "stripe_medians_hex"),
    (*_OPTICAL, "interior_pair", "additional_medians_hex"),
    (*_OPTICAL, "interior_pair", "scan", "exterior_depths_hex"),
    (*_OPTICAL, "interior_pair", "scan", "terminal_rgb_hex"),
    (*_OPTICAL, "interior_order", "terminals", None, "rgb_hex"),
    (*_OPTICAL, "interior_order", "transverse_end", "original_rgb_hex"),
    (*_OPTICAL, "interior_order", "size", "extra_medians_hex"),
    (*_GUARDED, "terminal_reads", None, "inward_read"),
    (*_GUARDED, "terminal_reads", None, "front", "exterior_mask_hex"),
    (*_GUARDED, "divider_reads", None, "material_mask_hex"),
    (*_GUARDED, "divider_reads", None, "certified_interior_hex"),
    (*_GUARDED, "divider_reads", None, "color_read", "possible_mask_hex"),
    (*_GUARDED, "divider_reads", None, "color_read", "classified_mask_hex"),
    ("contact_material_stage", "photo_span_reads", None, "twice_tiled_median_rgb_hex"),
    *((*rim, "attempts", None, rays, None, side, "original_patch_hex")
      for rim in ((*_OPTICAL, "interior_pair", "rim"), (*_OPTICAL, "strip_rim"),
                  (*_GUARDED, "terminal_rim_height"))
      for rays in ("rays", "original_rays", "supplemental_rays")
      for side in ("top", "bottom")),
    (*_ORDINALS, "strip_terminals", None, "original_rgb_hex"),
    (*_ORDINALS, "wall_reads", None, None, "original_rail_rgb_hex"),
    (*_ORDINALS, "film_registration", "original_median_stripes", None, None),
    (*_ORDINALS, "terminal_interfaces", None, "original_window_rgb_hex"),
    (*_ORDINALS, "interface_photo_edges", None, None, "original_window_rgb_hex"),
    (*_ORDINALS, "stripes_rgb_hex"),
    (*_ORDINALS, "rail_rgb_medians", None, None),
    ("native_divider_ordinals", "registered_strip", "ends", "remaining_rgb_hex", None),
    (*_OPTICAL, "tapered_stock", "original_cells", None),
    *((*_OPTICAL, *band, "borders", None, face, None)
      for band in (("tapered_stock", "closing_field"), ("paired_texture", "projected_band"))
      for face in ("exterior", "interior")),
    *((*batch, "strips", None, field)
      for batch in (("sequence_connections", "signal_batch"), ("sequence_connections", "batch"),
                    (*_SUPPORT, "batch"), (*_SUPPORT, "interior_batch"))
      for field in ("peak_records_hex", "positive_mask_hex", "negative_mask_hex",
                    "credible_mask_hex", "gradient_tail_mask_hex", "localization_widths_hex")),
    (*_PARENT_WORK, "contact_material_stage", "photo_span_reads", None, "twice_tiled_median_rgb_hex"),
    *((*parent, "contact_material_stage", "photo_span_reads", None, field)
      for parent in ((), _PARENT_WORK) for field in ("possible_stock_hex", "stock_mask_hex")),
    *(("common_h_output", "exterior_cross_stage", "reads", None, "observation", side, "non_exterior_mask_hex")
      for side in ("top", "bottom")),
    ("common_h_output", "exterior_cross_stage", "reads", None, "observation", "first_changes_hex"),
    ("raster_exterior", "profiles_hex"),
    ("raster_exterior", "rail_runs_hex"),
    ("native_aperture_compartments", "raster_measurement", "dividers", None, "material_mask_hex"),
    (*_TEXTURE, "ends", "first_end_rgb_hex"),
    (*_TEXTURE, "ends", "opposite_end_rgb_hex"),
    (*_TEXTURE, "edge_rgb_hex"),
    (*_TEXTURE, "neighborhoods", None, "rgb_hex"),
    (*_TEXTURE, "rim_height", "sections", None, "strip_rgb_hex"),
    *((*_TEXTURE, "rim_height", *rays, None, side, "original_patch_hex")
      for rays in (("sections", None, "rays"), ("interior", "attempts", None, "original_rays"),
                   ("interior", "attempts", None, "supplemental_rays"))
      for side in ("top", "bottom")),
    (*_OPTICAL, "strip_scan", "leader_hex"),
    (*_OPTICAL, "strip_scan", "tail_traces_hex"),
    (*_OPTICAL, "strip_scan", "rail_blocks", None, None),
    (*_OPTICAL, "paired_strip", "ribbons", None, "rgb_hex"),
    (*_OPTICAL, "strip_departures", "additional_medians_hex"),
    *((*parent, "contact_material_stage", "boundary_reads", None, "result", "mask_hex")
      for parent in ((), _PARENT_WORK)),
)
_MAX_RASTER_LIST_ENTRIES = 8192
_MAX_RASTER_PATHS = 1024
_MIN_RASTER_LENGTH = 16384


def append_report_jsonl(path: Path, result: dict[str, Any]) -> None:
    if not result:
        raise ValueError("Current report record is missing")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        # The record builder has already traversed the normalized JSON tree.
        # Invalid recursive input still fails before a record is appended.
        f.write(json.dumps(result, ensure_ascii=False, check_circular=False, separators=(',', ':')))
        f.write("\n")


def _measurement_locations(
    result: dict[str, Any],
) -> Iterator[tuple[tuple[str | int, ...], dict[str, Any]]]:
    if type(result) is not dict:
        return
    geometry = result.get("photo_geometry")
    lanes = geometry.get("lanes") if type(geometry) is dict else None
    if type(lanes) is not list:
        return
    for index, lane in enumerate(lanes):
        for fields in _LANE_MEASUREMENT_PATHS:
            current = lane
            for field in fields:
                if type(current) is not dict:
                    break
                current = current.get(field)
            else:
                path = ("photo_geometry", "lanes", index, *fields)
                if type(current) is list:
                    for ordinal, measurement in enumerate(current):
                        if type(measurement) is dict:
                            yield (*path, ordinal), measurement
                elif type(current) is dict:
                    yield path, current


def _proof_locations(
    result: dict[str, Any], *, raster: bool = False,
) -> Iterator[tuple[tuple[str | int, ...], dict[str, Any] | list[Any] | str]]:
    if type(result) is not dict:
        return
    geometry = result.get("photo_geometry")
    lanes = geometry.get("lanes") if type(geometry) is dict else None
    if type(lanes) is not list:
        return

    remaining_list_entries = _MAX_RASTER_LIST_ENTRIES if raster else _MAX_PROOF_LIST_ENTRIES

    def visit(value, fields, index, path):
        nonlocal remaining_list_entries
        if index == len(fields):
            if raster:
                if type(value) is str and len(value) >= _MIN_RASTER_LENGTH and value.isascii():
                    yield path, value
            elif type(value) is dict or (fields[-1] == "trace_coverage" and type(value) is list and value):
                yield path, value
            return
        field = fields[index]
        if field is None:
            if type(value) is list:
                for ordinal in range(len(value)):
                    if remaining_list_entries == 0:
                        break
                    remaining_list_entries -= 1
                    yield from visit(value[ordinal], fields, index + 1, (*path, ordinal))
        elif type(value) is dict:
            yield from visit(value.get(field), fields, index + 1, (*path, field))

    try:
        if not raster:
            yield from visit(result, ("output", "finalization", "output_footprints", None), 0, ())
        for index, lane in enumerate(lanes):
            for fields in (_LANE_RASTER_PATHS if raster else _LANE_PROOF_PATHS):
                yield from visit(lane, fields, 0, ("photo_geometry", "lanes", index))
    finally:
        del visit


def _encode_shared_report_sections(result: dict[str, Any]) -> list[bytes] | None:
    locations: dict[int, list[tuple[str | int, ...]]] = {}
    for path, measurement in _measurement_locations(result):
        locations.setdefault(id(measurement), []).append(path)
    for path, proof in _proof_locations(result):
        locations.setdefault(id(proof), []).append(path)

    paths = {}
    for identity, occurrences in locations.items():
        if len(occurrences) < 2:
            continue
        for path in occurrences:
            branch = paths
            for key in path:
                branch = branch.setdefault(key, {})
            # A measurement may have its own encoding underneath a shared
            # enclosing proof. None cannot be a path coordinate.
            branch[None] = identity
    del locations
    for index, (path, _) in enumerate(_proof_locations(result, raster=True)):
        if index >= _MAX_RASTER_PATHS:
            break
        branch = paths
        for key in path:
            branch = branch.setdefault(key, {})
    if not paths:
        return None

    encoded: dict[int, tuple[object, tuple[bytes, ...]]] = {}
    retained_bytes = 0
    chunks: list[bytes] = []

    def encode(value, branch):
        nonlocal retained_bytes
        if branch is not None and type(value) is str:
            # The path walk proved exact, nonempty ASCII. Check the entire
            # byte sequence for JSON escapes without another raster copy.
            raw = value.encode("ascii")
            if b'"' not in raw and b"\\" not in raw and np.frombuffer(raw, np.uint8).min() >= 32:
                chunks.extend((b'"', raw, b'"'))
                return
            branch = None
        if branch is None:
            chunks.append(_REPORT_JSON.encode(value).encode("utf-8"))
            return
        identity = branch.get(None)
        if identity is not None:
            cached = encoded.get(identity)
            if cached is not None and cached[0] is value:
                chunks.extend(cached[1])
                return
            if len(encoded) < _MAX_SHARED_ENCODINGS and retained_bytes < _MAX_SHARED_ENCODING_BYTES:
                start = len(chunks)
                encode_children(value, branch)
                # The record already owns these byte chunks. Cache them by
                # reference and charge their logical size and pointer slots.
                saved = chunks[start:]
                byte_charge = sum(map(len, saved)) + 128 + 8 * len(saved)
                if (len(encoded) < _MAX_SHARED_ENCODINGS
                        and retained_bytes + byte_charge <= _MAX_SHARED_ENCODING_BYTES):
                    encoded[identity] = value, tuple(saved)
                    retained_bytes += byte_charge
                return
        encode_children(value, branch)

    def encode_children(value, branch):
        if len(branch) == 1 and None in branch:
            chunks.append(_REPORT_JSON.encode(value).encode("utf-8"))
        elif type(value) is dict:
            if any(type(key) is not str for key in value):
                chunks.append(_REPORT_JSON.encode(value).encode("utf-8"))
                return
            chunks.append(b"{")
            for index, (key, child) in enumerate(value.items()):
                if index:
                    chunks.append(b",")
                chunks.append(_REPORT_JSON.encode(key).encode("utf-8"))
                chunks.append(b":")
                encode(child, branch.get(key))
            chunks.append(b"}")
        else:
            chunks.append(b"[")
            for index, child in enumerate(value):
                if index:
                    chunks.append(b",")
                encode(child, branch.get(index))
            chunks.append(b"]")

    try:
        encode(result, paths)
        return chunks
    finally:
        # The mutually recursive functions close over the encoded proof
        # cache and the exact byte chunks, which may span many megabytes.
        del encode, encode_children


def _append_report_write_view_jsonl(path: Path, result: dict[str, Any]) -> None:
    chunks = _encode_shared_report_sections(result)
    if chunks is None:
        append_report_jsonl(path, result)
        return
    # Finish JSON and UTF-8 encoding before appending any part of this record.
    # Repeated proof bodies share bytes in memory and are written in full.
    chunks.append(os.linesep.encode("ascii"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as f:
        f.writelines(chunks)


def append_summary_csv(path: Path, result: dict[str, Any]) -> None:
    if not result:
        raise ValueError("Current report record is missing")
    record = result
    script_version = record["script_version"]
    output_files = record["output"]["output_files"]
    decision = record["decision"]
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "source",
        "script_version",
        "configuration_id",
        "status",
        "format_id",
        "layout",
        "requested_count",
        "selected_scan_canvas_profile_id",
        "lane_output_slot_counts",
        "output_slot_count",
        "candidate_gate_gaps",
        "final_review_reasons",
        "output_count",
    ]
    exists = path.exists()
    with path.open("a", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        if not exists:
            writer.writeheader()
        writer.writerow(
            {
                "source": record["source"],
                "script_version": script_version,
                "configuration_id": record["configuration"]["configuration_id"],
                "status": decision["status"],
                "format_id": record["configuration"]["format_id"],
                "layout": record["runtime_identity"][
                    "runtime_configuration"
                ]["layout"],
                "requested_count": record["configuration"][
                    "slot_count_request"
                ]["user_count"],
                "selected_scan_canvas_profile_id": record[
                    "photo_geometry"
                ]["selected_scan_canvas_profile_id"],
                "lane_output_slot_counts": ";".join(
                    str(value)
                    for value in (
                        []
                        if record["photo_geometry"][
                            "resolved_output_slots"
                        ]
                        is None
                        else record["photo_geometry"][
                            "resolved_output_slots"
                        ]["lane_output_slot_counts"]
                    )
                ),
                "output_slot_count": record["photo_geometry"][
                    "output_slot_count"
                ],
                "candidate_gate_gaps": ";".join(
                    check["gap"]
                    for check in record["candidate_gate"]["checks"]
                    if check["gap"] is not None
                ),
                "final_review_reasons": ";".join(
                    decision["final_review_reasons"]
                ),
                "output_count": len(output_files),
            }
        )


def write_report_outputs_for_result(
    result: dict[str, Any],
    output_dir: Path,
) -> None:
    append_summary_csv(output_dir / SUMMARY_CSV_NAME, result)
    _append_report_write_view_jsonl(output_dir / REPORT_JSONL_NAME, result)
