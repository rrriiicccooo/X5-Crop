"""External real-TIFF and production Orientation validation for platform receipts."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
import tifffile

from x5crop.domain import Box, WorkspaceExtent
from x5crop.geometry.affine import AffineCoordinateTransform
from x5crop.image.transforms import sample_affine_roi
from x5crop.io.orientation import canonicalize_orientation
from x5crop.io.tiff import read_tiff, read_tiff_profile, tiff_write_kwargs, validate_written_tiff_header
from .report_validation import validate_current_report_record

from .cohort_count import validate_cohort_counts
from .file_identity import is_sha256, sha256_file


PROJECT_ROOT = Path(__file__).resolve().parents[2]
COHORT_PATH = Path(__file__).with_name("cohorts") / "platform_validation.jsonl"
COHORT_SCHEMA = "x5crop_platform_validation_cohort_v4"
PLATFORM_IO_RESULT_SCHEMA = "x5crop_platform_io_result_v2"
EXPECTED_SAMPLE_IDS = ("S027", "S046", "S062", "S094", "S098", "S101")


def cohort_sha256() -> str:
    return sha256_file(COHORT_PATH)


@dataclass(frozen=True)
class PlatformSource:
    sample_id: str
    role: str
    source_path: Path
    source_sha256: str
    format_id: str
    count: int
    expected_orientation: int
    expected_compression: str
    expected_icc_bytes: int
    expected_resolution: tuple[float, float]
    expected_resolution_unit: int

    def expected_metadata(self) -> dict[str, object]:
        return {
            "sample_id": self.sample_id,
            "role": self.role,
            "source_sha256": self.source_sha256,
            "format_id": self.format_id,
            "count": self.count,
            "orientation": self.expected_orientation,
            "compression": self.expected_compression,
            "icc_bytes": self.expected_icc_bytes,
            "resolution": list(self.expected_resolution),
            "resolution_unit": self.expected_resolution_unit,
        }


def load_platform_sources(*, verify_files: bool) -> tuple[PlatformSource, ...]:
    validate_cohort_counts()
    records = tuple(
        json.loads(line)
        for line in COHORT_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    )
    expected_keys = {
        "cohort_schema",
        "sample_id",
        "role",
        "source_relative_path",
        "source_sha256",
        "format_id",
        "count",
        "expected_orientation",
        "expected_compression",
        "expected_icc_bytes",
        "expected_resolution",
        "expected_resolution_unit",
    }
    if (
        tuple(record.get("sample_id") for record in records) != EXPECTED_SAMPLE_IDS
        or any(set(record) != expected_keys for record in records)
    ):
        raise ValueError("platform cohort is incomplete or out of order")
    sources: list[PlatformSource] = []
    for record in records:
        relative = Path(str(record["source_relative_path"]))
        source = (PROJECT_ROOT / relative).resolve()
        expected_sha = str(record["source_sha256"])
        if (
            record["cohort_schema"] != COHORT_SCHEMA
            or record["role"] not in {"user_path", "io_only"}
            or relative.is_absolute()
            or not source.is_relative_to(PROJECT_ROOT)
            or not is_sha256(expected_sha)
            or not _valid_resolution(record["expected_resolution"])
            or type(record["expected_resolution_unit"]) is not int
            or record["expected_resolution_unit"] not in (1, 2, 3)
            or (
                verify_files
                and (
                    not source.is_file()
                    or sha256_file(source) != expected_sha
                )
            )
        ):
            raise ValueError(f"platform source identity is invalid: {record['sample_id']}")
        sources.append(
            PlatformSource(
                sample_id=str(record["sample_id"]),
                role=str(record["role"]),
                source_path=source,
                source_sha256=expected_sha,
                format_id=str(record["format_id"]),
                count=int(record["count"]),
                expected_orientation=int(record["expected_orientation"]),
                expected_compression=str(record["expected_compression"]),
                expected_icc_bytes=int(record["expected_icc_bytes"]),
                expected_resolution=tuple(record["expected_resolution"]),
                expected_resolution_unit=record["expected_resolution_unit"],
            )
        )
    return tuple(sources)


def _production_command(source: PlatformSource, path: Path, output: Path) -> list[str]:
    command = [
        sys.executable,
        str(PROJECT_ROOT / "X5_Crop.py"),
        str(path),
        "--output",
        str(output),
        "--format",
        source.format_id,
        "--count",
        str(source.count),
        "--jobs",
        "1",
    ]
    return command


def _run_cli(source: PlatformSource, path: Path, output: Path) -> dict[str, Any]:
    completed = subprocess.run(
        _production_command(source, path, output),
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if completed.returncode != 0:
        raise ValueError(
            f"{source.sample_id} production CLI failed:\n{completed.stdout[-4000:]}"
        )
    rows = tuple(
        json.loads(line)
        for line in (output / "x5_crop_report.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    )
    if len(rows) != 1:
        raise ValueError(f"{source.sample_id} lacks one production report")
    validate_current_report_record(rows[0])
    return rows[0]


def _valid_resolution(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 2
            and all(type(n) in (int, float) and 0 < n < math.inf for n in value))


def _validate_source_metadata(source: PlatformSource) -> dict[str, object]:
    profile, _warnings = read_tiff_profile(source.source_path)
    actual_icc = 0 if profile.icc_profile is None else len(profile.icc_profile)
    if (
        profile.orientation.original_tag != source.expected_orientation
        or profile.compression.upper() != source.expected_compression
        or actual_icc != source.expected_icc_bytes
        or profile.resolution != source.expected_resolution
        or profile.resolution_unit != source.expected_resolution_unit
    ):
        raise ValueError(f"{source.sample_id} TIFF metadata responsibility changed")
    return source.expected_metadata()


def raw_raster_for_orientation(canonical: np.ndarray, tag: int) -> np.ndarray:
    if tag == 3:
        raw = np.flip(canonical, axis=(0, 1))
    elif tag == 8:
        raw = np.rot90(canonical, k=3, axes=(0, 1))
    else:
        raise ValueError("derived production Orientation is limited to tags 3 and 8")
    restored, _mapping = canonicalize_orientation(raw, "YXS", tag)
    if not np.array_equal(restored, canonical):
        raise ValueError("derived raw raster does not invert the Orientation mapping")
    return np.ascontiguousarray(raw)


def _write_orientation_fixture(
    source: PlatformSource,
    canonical: np.ndarray,
    profile,
    tag: int,
    path: Path,
) -> None:
    raw = raw_raster_for_orientation(canonical, tag)
    kwargs = tiff_write_kwargs(profile)
    kwargs["extratags"] = (
        (274, "H", 1, tag, False),
        *tuple(item for item in kwargs.get("extratags", ()) if item[0] != 274),
    )
    tifffile.imwrite(path, raw, **kwargs)
    reread, reread_profile, _warnings = read_tiff(path)
    if (
        reread_profile.orientation.original_tag != tag
        or not np.array_equal(reread, canonical)
    ):
        raise ValueError(f"derived Orientation {tag} fixture failed canonical readback")


def _official_outputs(output: Path, report: dict[str, Any]) -> tuple[Path, ...]:
    return tuple(output / value for value in report["output"]["output_files"])


def _verify_outputs(source: PlatformSource, output: Path, report: dict[str, Any]) -> dict[str, object]:
    """Recompute every sample from the original raster and the approved integer boxes."""
    status = report["decision"]["status"]
    files = _official_outputs(output, report)
    actual = set(output.rglob("*.tif"))
    if status == "needs_review":
        copy = output / report["output"]["review_copy"]
        if (files or actual != {copy} or copy.parent != output / "needs_review"
                or sha256_file(copy) != source.source_sha256):
            raise ValueError(f"{source.sample_id} Review copy or publication mismatch")
        return {"review_copy_sha256": source.source_sha256}
    if (status != "approved_auto" or len(files) != source.count or len(actual) != len(files)
            or set(files) != actual or any(f.parent != output for f in files)):
        raise ValueError(f"{source.sample_id} incomplete or unexpected TIFF set")
    final = report["output"]["finalization"]
    raw = final["deskew_assessment"]["transform"]
    transform = AffineCoordinateTransform(
        tuple(map(tuple, raw["matrix"])), WorkspaceExtent(**raw["source_extent"]),
        WorkspaceExtent(**raw["output_extent"]),
    )
    raster, profile, _ = read_tiff(source.source_path)
    digests = []
    for path, box, window in zip(files, final["final_boxes"], final["output_footprints"], strict=True):
        expected = sample_affine_roi(
            raster, transform, Box(**box), sampling_authority_box=Box(**window["sampling_authority_box"]),
        )
        validate_written_tiff_header(path, expected.shape, expected.dtype, profile)
        with tifffile.TiffFile(path) as tif:
            if len(tif.pages) != 1:
                raise ValueError(f"{path.name} is not a single-photo TIFF")
            pixels = tif.pages[0].asarray()
        if pixels.dtype != expected.dtype or not np.array_equal(pixels, expected):
            raise ValueError(f"{path.name} decoded pixels differ from source sampling")
        digests.append(hashlib.sha256(np.ascontiguousarray(pixels)).hexdigest())
        del expected, pixels
    return {"pixels_and_metadata_match": True, "decoded_pixel_sha256s": digests}


def _validate_orientation_integrations(
    source: PlatformSource,
    root: Path,
    original_output: Path,
    original_report: dict[str, Any],
) -> tuple[dict[str, object], ...]:
    canonical, profile, _warnings = read_tiff(source.source_path)
    if original_report["decision"]["status"] != "approved_auto":
        raise ValueError(
            f"{source.sample_id} must be approved for Orientation integration"
        )
    original_files = _official_outputs(original_output, original_report)
    results: list[dict[str, object]] = []
    for tag in (3, 8):
        fixture = root / f"{source.sample_id}-derived-orientation-{tag}.tif"
        _write_orientation_fixture(source, canonical, profile, tag, fixture)
        output = root / f"orientation-{tag}-output"
        report = _run_cli(source, fixture, output)
        files = _official_outputs(output, report)
        if (
            report["decision"]["status"] != "approved_auto"
            or len(files) != len(original_files)
            or report["photo_geometry"]["slot_identities"]
            != original_report["photo_geometry"]["slot_identities"]
        ):
            raise ValueError(f"Orientation {tag} changed production ordinals or status")
        for original, candidate in zip(original_files, files, strict=True):
            original_pixels = tifffile.imread(original)
            candidate_pixels = tifffile.imread(candidate)
            candidate_profile, _warnings = read_tiff_profile(candidate)
            if (
                not np.array_equal(original_pixels, candidate_pixels)
                or original_pixels.dtype != candidate_pixels.dtype
                or candidate_profile.orientation.original_tag != 1
                or candidate_profile.icc_profile != profile.icc_profile
                or candidate_profile.resolution != profile.resolution
                or candidate_profile.resolution_unit != profile.resolution_unit
                or candidate_profile.compression != profile.compression
            ):
                raise ValueError(f"Orientation {tag} changed formal TIFF output")
        results.append(_orientation_result(source, tag))
    return tuple(results)


def _orientation_result(source: PlatformSource, tag: int) -> dict[str, object]:
    return {
        "derived_from": source.sample_id,
        "orientation": tag,
        "status": "approved_auto",
        "output_tiff_count": source.count,
        "output_orientation": 1,
        "canonical_pixels_match": True,
    }


def validate_platform_io(result: object, sources: tuple[PlatformSource, ...]) -> None:
    """Verify ordered tasks and both derived rasters without requiring remote TIFFs."""
    if (not isinstance(result, dict)
            or set(result) != {"schema", "cohort_sha256", "sources", "orientation_integrations", "accuracy_verdict"}
            or result["schema"] != PLATFORM_IO_RESULT_SCHEMA or result["cohort_sha256"] != cohort_sha256()
            or result["accuracy_verdict"] != "not_assessed" or not isinstance(result["sources"], list)
            or len(result["sources"]) != len(sources)):
        raise ValueError("platform I/O result is incomplete")
    orientation_source = None
    for source, row in zip(sources, result["sources"], strict=True):
        expected = source.expected_metadata()
        if (not isinstance(row, dict) or any(row.get(k) != v for k, v in expected.items())
                or any(type(row[k]) is not int for k in ("count", "orientation", "icc_bytes", "resolution_unit"))
                or not _valid_resolution(row["resolution"]) or type(row.get("official_tiff_count")) is not int):
            raise ValueError(f"{source.sample_id} platform I/O identity or metadata changed")
        keys = expected.keys() | {"terminal_status", "official_tiff_count"}
        status = row.get("terminal_status")
        if status == "needs_review":
            if (set(row) != keys | {"review_copy_sha256"} or row["official_tiff_count"] != 0
                    or row["review_copy_sha256"] != source.source_sha256):
                raise ValueError(f"{source.sample_id} invalid Review copy evidence")
            continue
        hashes = row.get("decoded_pixel_sha256s")
        if (status != "approved_auto" or row["official_tiff_count"] != source.count
                or set(row) != keys | {"pixels_and_metadata_match", "decoded_pixel_sha256s"}
                or row["pixels_and_metadata_match"] is not True or not isinstance(hashes, list)
                or len(hashes) != source.count or not all(is_sha256(d) for d in hashes)):
            raise ValueError(f"{source.sample_id} incomplete TIFF readback")
        if source.role == "user_path" and orientation_source is None:
            orientation_source = source
    orientations = result["orientation_integrations"]
    if (orientation_source is None or not isinstance(orientations, list) or len(orientations) != 2
            or any(row != _orientation_result(orientation_source, tag)
                   or row["canonical_pixels_match"] is not True
                   or any(type(row[k]) is not int for k in ("orientation", "output_orientation", "output_tiff_count"))
                   for tag, row in zip((3, 8), orientations, strict=True))):
        raise ValueError("platform Orientation 3 and 8 pixel evidence is incomplete")


def run_platform_io_validation() -> dict[str, Any]:
    sources = load_platform_sources(verify_files=True)
    source_results: list[dict[str, object]] = []
    orientation_results = None
    with TemporaryDirectory(prefix="x5crop-platform-io-") as temporary:
        root = Path(temporary)
        for source in sources:
            metadata = _validate_source_metadata(source)
            output = root / f"{source.sample_id}-output"
            report = _run_cli(source, source.source_path, output)
            metadata["terminal_status"] = report["decision"]["status"]
            metadata["official_tiff_count"] = len(
                report["output"]["output_files"]
            )
            metadata.update(_verify_outputs(source, output, report))
            source_results.append(metadata)
            if (
                orientation_results is None
                and source.role == "user_path"
                and metadata["terminal_status"] == "approved_auto"
            ):
                orientation_results = _validate_orientation_integrations(source, root, output, report)
            print(f"platform I/O {source.sample_id}: {metadata['terminal_status']}")
        if orientation_results is None:
            raise ValueError(
                "Orientation integration requires an approved user-path source"
            )
    return {
        "schema": PLATFORM_IO_RESULT_SCHEMA,
        "cohort_sha256": cohort_sha256(),
        "sources": source_results,
        "orientation_integrations": list(orientation_results),
        "accuracy_verdict": "not_assessed",
    }
