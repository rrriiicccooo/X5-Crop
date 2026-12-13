from __future__ import annotations

import csv
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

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


def _encode_shared_measurements(result: dict[str, Any]) -> list[bytes] | None:
    locations: dict[int, list[tuple[str | int, ...]]] = {}
    for path, measurement in _measurement_locations(result):
        locations.setdefault(id(measurement), []).append(path)

    # Split encoding only along paths to a measurement that occurs more than
    # once. All other subtrees still go through the ordinary C JSON encoder.
    paths = {}
    for identity, occurrences in locations.items():
        if len(occurrences) < 2:
            continue
        for path in occurrences:
            branch = paths
            for key in path[:-1]:
                branch = branch.setdefault(key, {})
            branch[path[-1]] = identity
    del locations
    if not paths:
        return None

    encoded_measurements: dict[int, tuple[dict, bytes]] = {}
    chunks: list[bytes] = []

    def encode(value, branch):
        if branch is None:
            chunks.append(_REPORT_JSON.encode(value).encode("utf-8"))
        elif type(branch) is int:
            cached = encoded_measurements.get(branch)
            if cached is None or cached[0] is not value:
                cached = value, _REPORT_JSON.encode(value).encode("utf-8")
                encoded_measurements[branch] = cached
            chunks.append(cached[1])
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

    encode(result, paths)
    return chunks


def _append_report_write_view_jsonl(path: Path, result: dict[str, Any]) -> None:
    chunks = _encode_shared_measurements(result)
    if chunks is None:
        append_report_jsonl(path, result)
        return
    # Finish JSON and UTF-8 encoding before appending any part of this record.
    # Repeated measurement bodies share bytes in memory and are written in full.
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
